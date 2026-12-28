"""The pipeline end to end, in-process: SQLite, the ERP app through a test client, a fake
queue, and a stub extractor (no model, no network)."""

from __future__ import annotations

import logging
from contextlib import contextmanager
from decimal import Decimal
from html.parser import HTMLParser

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from invoices.confidence import MIN_CELL_EXAMPLES, ConfidenceTables, DocText
from invoices.db.models import (
    AUTO_APPROVED,
    NEEDS_REVIEW,
    Correction,
    Document,
    ErpBill,
    ErpSupplier,
)
from invoices.db.session import session_scope, upgrade_database
from invoices.documents import SourceDocument
from invoices.erp import app as erp_app
from invoices.erp.app import create_app as create_erp_app
from invoices.erp.client import bill_payload
from invoices.extractors.base import ExtractionResult, TransientExtractionError
from invoices.normalize import normalize_invoice
from invoices.pipeline import jobs, uploads
from invoices.pipeline.feedback import export_feedback
from invoices.pipeline.jobs import run_pipeline, send_to_erp
from invoices.pipeline.review import diff, form_to_invoice
from invoices.routing import Calibration
from invoices.schema import ROUTED_FIELDS, Invoice
from invoices.synth.generate import load_records
from invoices.web.app import create_app


class FakeQueue:
    def __init__(self):
        self.jobs = []

    def enqueue(self, func, *args, **kwargs):
        self.jobs.append((func, args))


class Stub:
    name = "stub"

    def __init__(self, answers):
        self.answers = list(answers)

    def info(self):
        return {"extractor": "stub"}

    def extract(self, doc):
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
def env(settings):
    upgrade_database(settings.database_url)
    erp = TestClient(create_erp_app(settings))

    def forward(request: httpx.Request) -> httpx.Response:
        headers = {
            k: v
            for k, v in request.headers.items()
            if k.lower() in ("authorization", "content-type")
        }
        r = erp.request(request.method, request.url.path, content=request.content, headers=headers)
        return httpx.Response(
            r.status_code, content=r.content, headers={"content-type": "application/json"}
        )

    transport = httpx.MockTransport(forward)
    queue = FakeQueue()
    web = TestClient(create_app(settings, queue=queue, erp_transport=transport))
    records = [r for r in load_records(settings.dataset_dir) if r.kind == "clean_pdf"]
    calibration = Calibration({"extractor": "stub"}, seen_tables(), 0.0, 0.01)
    return {
        "web": web,
        "queue": queue,
        "transport": transport,
        "records": records,
        "calibration": calibration,
        "settings": settings,
    }


def upload(env, record):
    data = (env["settings"].dataset_dir / record.file).read_bytes()
    return env["web"].post("/api/documents", files={"file": ("invoice.pdf", data)})


def truth_form(record) -> dict[str, str]:
    """The review form filled in with the ground truth, as a reviewer would."""
    form = {
        name: "" if value is None else str(value)
        for name, value in record.invoice.model_dump(mode="json").items()
        if name != "line_items"
    }
    for i, item in enumerate(record.invoice.line_items):
        for part in ("description", "quantity", "unit_price", "amount"):
            value = getattr(item, part)
            form[f"line-{i}-{part}"] = "" if value is None else str(value)
    return form


class PageForm(HTMLParser):
    """The inputs of a page with their values, as a browser sends them."""

    def __init__(self, page: str) -> None:
        super().__init__()
        self.values: dict[str, str] = {}
        self.feed(page)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        given = dict(attrs)
        if tag == "input" and given.get("name"):
            self.values[given["name"]] = given.get("value") or ""


def commit_and_response_order(monkeypatch, module, app):
    """Wrap `app` to record whether the session committed before the response started."""
    events: list[str] = []
    real = module.session_scope

    @contextmanager
    def recording(url):
        with real(url) as session:
            yield session
        events.append("commit")

    monkeypatch.setattr(module, "session_scope", recording)

    async def spy(scope, receive, send):
        async def spy_send(message):
            if message["type"] == "http.response.start":
                events.append("response")
            await send(message)

        await app(scope, receive, spy_send)

    return events, spy


def seen_tables() -> ConfidenceTables:
    """Tables that have seen every text-layer pattern often enough, always right: the stub's
    answers are auto-approved unless a check fails."""
    cells = [f"text_layer|{t}|{r}" for t in ("yes", "no", "na") for r in ("pass", "fail", "none")]
    obs = [(name, cell, True) for name in ROUTED_FIELDS for cell in cells]
    return ConfidenceTables.fit(obs * MIN_CELL_EXAMPLES)


def erp_client(settings) -> TestClient:
    upgrade_database(settings.database_url)
    client = TestClient(create_erp_app(settings))
    client.headers["Authorization"] = f"Bearer {settings.erp_api_token}"
    return client


def with_ntn(records):
    """The first clean PDF whose supplier shows an NTN."""
    return next(r for r in records if r.kind == "clean_pdf" and r.invoice.supplier_ntn)


def bill_for(record, document_id: int) -> dict:
    return bill_payload(normalize_invoice(record.invoice.to_extracted()), document_id, "auto")


def text_for(source: SourceDocument) -> DocText:
    return DocText(source.text_layer() or "", "text_layer")


def process(env, doc_id, answer):
    return run_pipeline(
        doc_id,
        env["settings"],
        Stub([answer]),
        env["calibration"],
        text_for,
        erp_transport=env["transport"],
    )


def test_upload_checks(env):
    record = env["records"][0]
    first = upload(env, record)
    assert first.status_code == 201 and first.json()["status"] == "queued"
    again = upload(env, record)
    assert again.status_code == 200 and again.json()["duplicate"] is True
    assert len(env["queue"].jobs) == 1  # the same bytes are not processed twice
    bad = env["web"].post("/api/documents", files={"file": ("x.pdf", b"hello")})
    assert bad.status_code == 400
    empty = env["web"].post("/api/documents", files={"file": ("x.pdf", b"")})
    assert empty.status_code == 400


def test_auto_approval_reaches_the_erp(env):
    record = env["records"][0]
    doc_id = upload(env, record).json()["id"]
    status = process(env, doc_id, ExtractionResult(extracted=record.invoice.to_extracted()))
    assert status == "auto_approved"
    with session_scope(env["settings"].database_url) as session:
        doc = session.get(Document, doc_id)
        assert doc.erp_bill_id is not None
        bill = session.get(ErpBill, doc.erp_bill_id)
        assert bill.total == record.invoice.total
        assert bill.approved_by == "auto"


def test_duplicate_invoice_goes_to_review(env):
    first, second = env["records"][0], env["records"][1]
    a = upload(env, first).json()["id"]
    b = upload(env, second).json()["id"]  # a different file...
    process(env, a, ExtractionResult(extracted=first.invoice.to_extracted()))
    # ...that turns out to be the same invoice
    status = process(env, b, ExtractionResult(extracted=first.invoice.to_extracted()))
    assert status == "needs_review"
    reasons = env["web"].get(f"/api/documents/{b}").json()["review_reasons"]
    assert any("not_duplicate" in r for r in reasons)


def test_fields_never_seen_on_dev_go_to_a_person(env):
    record = env["records"][3]
    doc_id = upload(env, record).json()["id"]
    env["calibration"] = Calibration({"extractor": "stub"}, ConfidenceTables(), 0.0, 0.01)
    assert process(env, doc_id, ExtractionResult(extracted=record.invoice.to_extracted())) == (
        "needs_review"
    )
    reasons = env["web"].get(f"/api/documents/{doc_id}").json()["review_reasons"]
    assert any("too few dev examples" in r for r in reasons)
    page = env["web"].get(f"/documents/{doc_id}")
    assert page.status_code == 200 and "too few dev examples" in page.text


def test_review_corrections_are_stored(env, tmp_path):
    record = env["records"][2]
    doc_id = upload(env, record).json()["id"]
    wrong = record.invoice.to_extracted()
    wrong.total = (wrong.total or 0) + 100
    assert process(env, doc_id, ExtractionResult(extracted=wrong)) == "needs_review"
    page = env["web"].get(f"/documents/{doc_id}")
    assert page.status_code == 200 and "totals_add_up" in page.text

    response = env["web"].post(
        f"/documents/{doc_id}/approve", data=truth_form(record), follow_redirects=False
    )
    assert response.status_code == 303
    with session_scope(env["settings"].database_url) as session:
        doc = session.get(Document, doc_id)
        assert doc.status == "approved" and doc.erp_bill_id is not None
        fields = {c.field: (c.old_value, c.new_value) for c in session.query(Correction)}
        assert fields["total"][1] == str(record.invoice.total)

    count = export_feedback(env["settings"], tmp_path / "feedback")
    assert count == 1
    exported = load_records(tmp_path / "feedback")
    assert exported[0].invoice.total == record.invoice.total
    assert exported[0].edge_cases == ["corrected"]


def test_a_review_page_can_be_approved_as_it_is(env):
    """A reviewer who finds nothing wrong changes nothing, so every value the page shows must be
    read back as it was."""
    env["calibration"] = None  # every invoice goes to a person
    for record in env["records"]:
        doc_id = upload(env, record).json()["id"]
        process(env, doc_id, ExtractionResult(extracted=record.invoice.to_extracted()))
        shown = PageForm(env["web"].get(f"/documents/{doc_id}").text).values
        with session_scope(env["settings"].database_url) as session:
            stored = Invoice.model_validate(session.get(Document, doc_id).invoice)
        read_back, problems = form_to_invoice(shown)
        assert (problems, diff(stored, read_back)) == ([], []), record.doc_id

    approved = env["web"].post(f"/documents/{doc_id}/approve", data=shown, follow_redirects=False)
    assert approved.status_code == 303
    with session_scope(env["settings"].database_url) as session:
        doc = session.get(Document, doc_id)
        assert doc.status == "approved" and doc.corrections == []


def test_failures_and_retries(env):
    record = env["records"][0]
    doc_id = upload(env, record).json()["id"]
    with pytest.raises(TransientExtractionError):
        process(env, doc_id, TransientExtractionError("overloaded"))
    # the retry runs the job again and succeeds
    assert process(env, doc_id, ExtractionResult(extracted=record.invoice.to_extracted())) in (
        "auto_approved",
        "needs_review",
    )
    other = upload(env, env["records"][1]).json()["id"]
    refused = ExtractionResult.failure("refusal", "the model declined")
    assert process(env, other, refused) == "failed"
    assert "refusal" in env["web"].get(f"/api/documents/{other}").json()["failure_reason"]


def test_the_same_file_uploaded_at_the_same_moment_is_one_document(env, monkeypatch):
    settings, record = env["settings"], env["records"][0]
    data = (settings.dataset_dir / record.file).read_bytes()
    real = uploads.display_name

    def while_another_upload_finishes(filename):
        monkeypatch.setattr(uploads, "display_name", real)
        with session_scope(settings.database_url) as session:
            uploads.store_upload(session, settings, "other.pdf", data)
        return real(filename)

    monkeypatch.setattr(uploads, "display_name", while_another_upload_finishes)
    reply = upload(env, record)
    assert (reply.status_code, reply.json()["duplicate"]) == (200, True)
    with session_scope(settings.database_url) as session:
        assert len(session.scalars(select(Document)).all()) == 1


def test_an_unexpected_error_while_posting_goes_to_a_person(env, monkeypatch, caplog):
    settings, record = env["settings"], env["records"][0]
    doc_id = upload(env, record).json()["id"]
    with session_scope(settings.database_url) as session:
        doc = session.get(Document, doc_id)
        doc.status, doc.invoice = AUTO_APPROVED, record.invoice.model_dump(mode="json")

    def broken(*args):
        raise RuntimeError(f"cannot use {record.invoice.supplier_name}")

    monkeypatch.setattr(jobs, "post_bill", broken)
    monkeypatch.setattr(jobs, "get_settings", lambda: settings)
    monkeypatch.setattr(jobs, "configure_logging", lambda level: None)
    assert jobs.post_to_erp(doc_id) == NEEDS_REVIEW  # raised, RQ would log the message
    with session_scope(settings.database_url) as session:
        doc = session.get(Document, doc_id)
        assert (doc.status, doc.erp_bill_id) == (NEEDS_REVIEW, None)
        assert "RuntimeError" in doc.review_reasons[-1]
    assert record.invoice.supplier_name not in caplog.text


def test_logs_hold_no_invoice_content(env, caplog):
    record = env["records"][0]
    caplog.set_level(logging.DEBUG)
    doc_id = upload(env, record).json()["id"]
    process(env, doc_id, ExtractionResult(extracted=record.invoice.to_extracted()))
    text = "\n".join(r.getMessage() for r in caplog.records)
    for secret in (
        record.invoice.supplier_name,
        record.invoice.invoice_number,
        str(record.invoice.total),
        "invoice.pdf",
    ):
        assert secret not in text


def test_cross_site_posts_are_refused(env):
    response = env["web"].post(
        "/api/documents",
        files={"file": ("x.pdf", b"%PDF-")},
        headers={"origin": "http://evil.example"},
    )
    assert response.status_code == 403


def test_page_preview_and_pages(env):
    doc_id = upload(env, env["records"][0]).json()["id"]
    image = env["web"].get(f"/documents/{doc_id}/pages/0")
    assert image.status_code == 200 and image.content.startswith(b"\x89PNG")
    assert env["web"].get(f"/documents/{doc_id}/pages/99").status_code == 404
    assert env["web"].get("/").status_code == 200


def test_erp_requires_token(settings):
    upgrade_database(settings.database_url)
    erp = TestClient(create_erp_app(settings))
    assert erp.get("/bills").status_code == 401
    ok = erp.get("/bills", headers={"Authorization": f"Bearer {settings.erp_api_token}"})
    assert ok.status_code == 200


def test_review_waits_for_processing(env):
    record = env["records"][0]
    doc_id = upload(env, record).json()["id"]
    # queued: no approval yet
    early = env["web"].post(f"/documents/{doc_id}/approve", data={}, follow_redirects=False)
    assert early.status_code == 303
    assert env["web"].get(f"/api/documents/{doc_id}").json()["status"] == "queued"
    assert "Still being processed" in env["web"].get(f"/documents/{doc_id}").text


def test_result_not_applied_after_a_reviewer_acted(env):
    record = env["records"][0]
    doc_id = upload(env, record).json()["id"]
    settings = env["settings"]

    class ReviewerActsMeanwhile:
        name = "stub"

        def info(self):
            return {"extractor": "stub"}

        def extract(self, doc):
            with session_scope(settings.database_url) as session:
                session.get(Document, doc_id).status = "approved"
            return ExtractionResult(extracted=record.invoice.to_extracted())

    status = run_pipeline(
        doc_id,
        settings,
        ReviewerActsMeanwhile(),
        env["calibration"],
        text_for,
        erp_transport=env["transport"],
    )
    assert status == "approved"
    with session_scope(settings.database_url) as session:
        doc = session.get(Document, doc_id)
        assert doc.invoice is None and doc.erp_bill_id is None


def test_reviewer_changes_are_saved_before_the_redirect(env, monkeypatch):
    """The browser follows the redirect at once: the approval must already be committed."""
    import invoices.web.app as module

    record = env["records"][2]
    doc_id = upload(env, record).json()["id"]
    wrong = record.invoice.to_extracted()
    wrong.total = (wrong.total or 0) + 100
    assert process(env, doc_id, ExtractionResult(extracted=wrong)) == "needs_review"
    app = create_app(env["settings"], queue=FakeQueue(), erp_transport=env["transport"])
    events, spy = commit_and_response_order(monkeypatch, module, app)
    with TestClient(spy) as client:
        response = client.post(
            f"/documents/{doc_id}/approve", data=truth_form(record), follow_redirects=False
        )
    assert response.status_code == 303
    assert events == ["commit", "response"]


def test_erp_commits_a_bill_before_returning_its_id(env, monkeypatch):
    import invoices.erp.app as module
    from invoices.erp.client import bill_payload

    settings = env["settings"]
    events, spy = commit_and_response_order(monkeypatch, module, create_erp_app(settings))
    payload = bill_payload(env["records"][0].invoice, 1, "reviewer")
    with TestClient(spy) as client:
        response = client.post(
            "/bills", json=payload, headers={"Authorization": f"Bearer {settings.erp_api_token}"}
        )
    assert response.status_code == 201
    assert events == ["commit", "response"]


def test_posting_the_same_document_again_is_safe(settings):
    erp = erp_client(settings)
    record = next(r for r in load_records(settings.dataset_dir) if r.kind == "clean_pdf")
    body = bill_for(record, 7)
    first, again = erp.post("/bills", json=body), erp.post("/bills", json=body)
    assert (first.status_code, again.status_code) == (201, 200)  # e.g. the first reply was lost
    assert again.json()["id"] == first.json()["id"] and len(erp.get("/bills").json()) == 1
    changed = erp.post("/bills", json={**body, "total": str(Decimal(body["total"]) + 1)})
    assert changed.status_code == 409 and "different values" in changed.json()["detail"]
    other = erp.post("/bills", json={**body, "source_document_id": 8})
    assert other.status_code == 409  # the same invoice uploaded again is a duplicate


@pytest.mark.parametrize(
    ("on_file", "on_invoice"),
    [
        ({}, {"ntn": None}),  # matched by name: this invoice shows no NTN
        ({"ntn": None}, {}),  # matched by name: only this invoice shows the NTN
        ({}, {"name": "Another Spelling"}),  # matched by NTN: the name is written differently
    ],
)
def test_a_retry_is_safe_when_the_erp_has_other_supplier_details(settings, on_file, on_invoice):
    erp = erp_client(settings)
    body = bill_for(with_ntn(load_records(settings.dataset_dir)), 1)
    supplier = body["supplier"]
    known = erp.post("/bills", json={**body, "supplier": {**supplier, **on_file}})
    assert known.status_code == 201  # the ERP has the supplier from now on
    bill = {**body, "source_document_id": 2, "invoice_number": "X-2"}
    bill["supplier"] = {**supplier, **on_invoice}
    first, again = erp.post("/bills", json=bill), erp.post("/bills", json=bill)
    assert first.json()["supplier_id"] == known.json()["supplier_id"]
    assert (first.status_code, again.status_code) == (201, 200)
    assert again.json()["id"] == first.json()["id"]


def meanwhile(monkeypatch, step, other_request):
    """Let another request finish right after the ERP's next call of `step`: the two overlap."""
    real, replies = getattr(erp_app, step), []

    def and_then(*args):
        monkeypatch.setattr(erp_app, step, real)  # once
        found = real(*args)
        replies.append(other_request())
        return found

    monkeypatch.setattr(erp_app, step, and_then)
    return replies


@pytest.mark.parametrize("step", ["bill_for_document", "find_supplier"])
def test_a_retry_that_overlaps_the_first_post_gets_its_bill(settings, monkeypatch, step):
    first, retry = erp_client(settings), erp_client(settings)
    body = bill_for(with_ntn(load_records(settings.dataset_dir)), 1)
    replies = meanwhile(monkeypatch, step, lambda: first.post("/bills", json=body))
    again = retry.post("/bills", json=body)
    assert (replies[0].status_code, again.status_code) == (201, 200), again.text
    assert again.json()["id"] == replies[0].json()["id"]


def test_two_invoices_from_a_new_supplier_can_overlap(settings, monkeypatch):
    one, two = erp_client(settings), erp_client(settings)
    body = bill_for(with_ntn(load_records(settings.dataset_dir)), 1)
    other = {**body, "source_document_id": 2, "invoice_number": "X-2"}
    replies = meanwhile(monkeypatch, "find_supplier", lambda: one.post("/bills", json=body))
    second = two.post("/bills", json=other)
    assert (replies[0].status_code, second.status_code) == (201, 201), second.text
    assert second.json()["supplier_id"] == replies[0].json()["supplier_id"]


def test_the_same_document_for_another_supplier_is_refused(settings):
    erp = erp_client(settings)
    body = bill_for(with_ntn(load_records(settings.dataset_dir)), 1)
    assert erp.post("/bills", json=body).status_code == 201
    other = {**body, "supplier": {**body["supplier"], "name": "Other Traders", "ntn": None}}
    refused = erp.post("/bills", json=other)
    assert refused.status_code == 409 and "different values" in refused.json()["detail"]
    with session_scope(settings.database_url) as session:
        assert len(session.scalars(select(ErpSupplier)).all()) == 1  # nothing left behind


def test_a_lost_erp_reply_is_retried_safely(env):
    record = env["records"][0]
    doc_id = upload(env, record).json()["id"]
    replies = []

    def lose_the_first_reply(request: httpx.Request) -> httpx.Response:
        response = env["transport"].handle_request(request)  # the ERP saves the bill
        replies.append(response.status_code)
        if len(replies) == 1:
            raise httpx.ReadTimeout("reply lost", request=request)
        return response

    flaky, retries = httpx.MockTransport(lose_the_first_reply), []
    answer = ExtractionResult(extracted=record.invoice.to_extracted())
    status = run_pipeline(
        doc_id,
        env["settings"],
        Stub([answer]),
        env["calibration"],
        text_for,
        on_erp_unavailable=lambda: retries.append(doc_id),
        erp_transport=flaky,
    )
    assert status == "auto_approved" and retries == [doc_id]  # a retry was scheduled
    assert send_to_erp(doc_id, env["settings"], None, flaky) == "auto_approved"
    assert replies == [201, 200]
    with session_scope(env["settings"].database_url) as session:
        assert session.get(Document, doc_id).erp_bill_id is not None
        assert len(session.scalars(select(ErpBill)).all()) == 1


def test_a_supplier_name_with_another_ntn_is_refused(settings):
    erp = erp_client(settings)
    body = bill_for(with_ntn(load_records(settings.dataset_dir)), 1)
    assert erp.post("/bills", json=body).status_code == 201
    other = {**body, "source_document_id": 2, "invoice_number": "X-1"}
    misread = {**other, "supplier": {**body["supplier"], "ntn": "9999999-9"}}
    refused = erp.post("/bills", json=misread)
    assert refused.status_code == 409 and "another NTN" in refused.json()["detail"]
    no_ntn = {**other, "supplier": {**body["supplier"], "ntn": None}}
    assert erp.post("/bills", json=no_ntn).status_code == 201  # no NTN: matched by name


def test_the_review_page_shows_why_the_erp_refused(env):
    first = with_ntn(env["records"])
    second = next(r for r in env["records"] if r is not first)
    a, b = upload(env, first).json()["id"], upload(env, second).json()["id"]
    known = ExtractionResult(extracted=first.invoice.to_extracted())
    assert process(env, a, known) == "auto_approved"  # the ERP has this supplier from now on
    misread = {"supplier_name": first.invoice.supplier_name, "supplier_ntn": "9999999-9"}
    answer = second.invoice.to_extracted().model_copy(update=misread)
    assert process(env, b, ExtractionResult(extracted=answer)) == "needs_review"
    form = {**truth_form(second), **misread}
    page = env["web"].post(f"/documents/{b}/approve", data=form, follow_redirects=False)
    assert page.status_code == 422 and "another NTN; check the NTN" in page.text
    assert "The ERP refused the bill: supplier" in page.text  # not "it is a duplicate"
