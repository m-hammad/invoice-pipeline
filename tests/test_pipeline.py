"""The pipeline end to end, in-process: SQLite, the ERP app through a test client, a fake
queue, and a stub extractor (no model, no network)."""

from __future__ import annotations

import logging
from contextlib import contextmanager

import httpx
import pytest
from fastapi.testclient import TestClient

from invoices.confidence import ConfidenceTables, DocText
from invoices.db.models import Correction, Document, ErpBill
from invoices.db.session import session_scope, upgrade_database
from invoices.documents import SourceDocument
from invoices.erp.app import create_app as create_erp_app
from invoices.extractors.base import ExtractionResult, TransientExtractionError
from invoices.pipeline.feedback import export_feedback
from invoices.pipeline.jobs import run_pipeline
from invoices.routing import Calibration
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
    calibration = Calibration({"extractor": "stub"}, ConfidenceTables.fit([]), 0.0, 0.01)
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
