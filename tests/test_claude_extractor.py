"""The Claude extractor against a fake HTTP server: checks the request it sends and how it
handles answers, refusals, cut-off answers and overloads. No network, no cost."""

from __future__ import annotations

import json

import anthropic
import httpx2
import pytest

from invoices.documents import SourceDocument
from invoices.extractors.base import TransientExtractionError
from invoices.extractors.claude import FALLBACK_BETA, ClaudeExtractor
from invoices.synth.generate import load_records

USAGE = {
    "input_tokens": 3000,
    "output_tokens": 900,
    "cache_creation_input_tokens": 0,
    "cache_read_input_tokens": 0,
}


def body(content, stop="end_turn", usage=None, **extra):
    return {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-5",
        "content": content,
        "stop_reason": stop,
        "stop_sequence": None,
        "usage": usage or USAGE,
        **extra,
    }


def fake_client(responses, captured):
    def handler(request: httpx2.Request) -> httpx2.Response:
        captured.append({"headers": dict(request.headers), "json": json.loads(request.content)})
        status, payload = responses.pop(0)
        return httpx2.Response(status, json=payload)

    return anthropic.Anthropic(
        api_key="test-key",
        max_retries=0,
        http_client=httpx2.Client(transport=httpx2.MockTransport(handler)),
    )


@pytest.fixture
def docs(settings):
    records = load_records(settings.dataset_dir)
    pdf = next(r for r in records if r.kind == "clean_pdf")
    photo = next(r for r in records if r.media_type == "image/jpeg")
    return {
        "pdf": (pdf, SourceDocument.from_path(settings.dataset_dir / pdf.file, pdf.doc_id)),
        "photo": (photo, SourceDocument.from_path(settings.dataset_dir / photo.file, photo.doc_id)),
    }


def test_request_shape_and_answer(settings, docs):
    record, doc = docs["pdf"]
    answer = record.invoice.to_extracted().model_dump_json()
    captured: list = []
    client = fake_client([(200, body([{"type": "text", "text": answer}]))], captured)
    result = ClaudeExtractor(settings, effort="low", client=client).extract(doc)

    assert result.ok
    assert result.extracted == record.invoice.to_extracted()
    sent = captured[0]["json"]
    assert sent["model"] == "claude-opus-5-5"
    assert sent["thinking"] == {"type": "adaptive"}
    assert sent["output_config"]["effort"] == "low"
    assert sent["output_config"]["format"]["type"] == "json_schema"
    assert sent["fallbacks"] == "default"
    assert FALLBACK_BETA in captured[0]["headers"]["anthropic-beta"]
    assert sent["messages"][0]["content"][0]["type"] == "document"
    # 3000 input tokens at $4/M + 900 output at $20/M
    assert result.cost_usd == pytest.approx(0.012 + 0.018)


def test_photo_is_sent_as_resized_image(settings, docs):
    record, doc = docs["photo"]
    captured: list = []
    answer = record.invoice.to_extracted().model_dump_json()
    client = fake_client([(200, body([{"type": "text", "text": answer}]))], captured)
    ClaudeExtractor(settings, client=client).extract(doc)
    block = captured[0]["json"]["messages"][0]["content"][0]
    assert block["type"] == "image"
    assert block["source"]["media_type"] == "image/jpeg"


def test_refusal_and_cutoff_are_failures_with_cost(settings, docs):
    _, doc = docs["pdf"]
    captured: list = []
    client = fake_client(
        [
            (200, body([], stop="refusal", stop_details={"type": "refusal", "category": None})),
            (200, body([{"type": "text", "text": '{"supplier_name": "Hal'}], stop="max_tokens")),
        ],
        captured,
    )
    extractor = ClaudeExtractor(settings, client=client)
    refused = extractor.extract(doc)
    cut = extractor.extract(doc)
    assert (refused.error_kind, cut.error_kind) == ("refusal", "max_tokens")
    assert refused.cost_usd > 0 and cut.cost_usd > 0


def test_fallback_iterations_are_priced_per_model(settings, docs):
    record, doc = docs["pdf"]
    usage = {
        **USAGE,
        "iterations": [
            {
                "type": "message",
                "model": "claude-opus-5-5",
                "input_tokens": 1000,
                "output_tokens": 0,
            },
            {
                "type": "fallback_message",
                "model": "claude-opus-4-8",
                "input_tokens": 1000,
                "output_tokens": 1000,
            },
        ],
    }
    answer = record.invoice.to_extracted().model_dump_json()
    client = fake_client([(200, body([{"type": "text", "text": answer}], usage=usage))], [])
    result = ClaudeExtractor(settings, client=client).extract(doc)
    assert result.details["fallback_used"]
    # 1000 in at $4/M (Opus 5.5) + 1000 in at $5/M and 1000 out at $25/M (Opus 4.8)
    assert result.cost_usd == pytest.approx(0.004 + 0.005 + 0.025)


def test_mid_output_fallback_without_streaming_parses(settings, docs):
    """Without streaming, a decline mid-answer leaves no partial answer behind: the fallback
    block comes first (docs: Refusals and fallback, "Non-streaming responses")."""
    record, doc = docs["pdf"]
    usage = {
        **USAGE,
        "iterations": [
            {
                "type": "message",
                "model": "claude-opus-5-5",
                "input_tokens": 1000,
                "output_tokens": 300,
            },
            {
                "type": "fallback_message",
                "model": "claude-opus-4-8",
                "input_tokens": 1000,
                "output_tokens": 1000,
            },
        ],
    }
    switch = {
        "type": "fallback",
        "from": {"model": "claude-opus-5-5"},
        "to": {"model": "claude-opus-4-8"},
        "trigger": {"type": "refusal", "category": None},
    }
    answer = {"type": "text", "text": record.invoice.to_extracted().model_dump_json()}
    reply = body([switch, answer], usage=usage, model="claude-opus-4-8")
    result = ClaudeExtractor(settings, client=fake_client([(200, reply)], [])).extract(doc)
    assert result.ok and result.details["fallback_used"]
    assert result.extracted.total == record.invoice.to_extracted().total
    # The declined attempt is billed too: 1000 in and 300 out on Opus 5.5, then Opus 4.8's.
    assert result.cost_usd == pytest.approx(0.004 + 0.006 + 0.005 + 0.025)


def test_overload_is_temporary_and_bad_request_is_not(settings, docs):
    _, doc = docs["pdf"]
    error = {"type": "error", "error": {"type": "overloaded_error", "message": "busy"}}
    bad = {"type": "error", "error": {"type": "invalid_request_error", "message": "bad"}}
    client = fake_client([(529, error), (400, bad)], [])
    extractor = ClaudeExtractor(settings, client=client)
    with pytest.raises(TransientExtractionError):
        extractor.extract(doc)
    assert extractor.extract(doc).error_kind == "api_error"


def test_recording_replays_identically(settings, docs, tmp_path):
    from invoices.extractors.replay import ReplayExtractor

    record, doc = docs["pdf"]
    answer = record.invoice.to_extracted().model_dump_json()
    client = fake_client([(200, body([{"type": "text", "text": answer}]))], [])
    live = ClaudeExtractor(settings, client=client, record_dir=tmp_path).extract(doc)
    replayed = ReplayExtractor(tmp_path, settings.prices_path).extract(doc)
    assert replayed.extracted == live.extracted
    assert replayed.cost_usd == pytest.approx(live.cost_usd)
