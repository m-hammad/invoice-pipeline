"""The Ollama extractor against a fake Ollama server (no model, no network)."""

import json

import httpx
import pytest

from invoices.documents import SourceDocument
from invoices.extractors.base import TransientExtractionError
from invoices.extractors.local import OllamaExtractor
from invoices.synth.generate import load_records


@pytest.fixture
def pdf(settings):
    record = next(r for r in load_records(settings.dataset_dir) if r.kind == "clean_pdf")
    return record, SourceDocument.from_path(settings.dataset_dir / record.file, record.doc_id)


def extractor(settings, handler):
    return OllamaExtractor(settings, transport=httpx.MockTransport(handler))


def test_answer_is_parsed_and_request_is_constrained(settings, pdf):
    record, doc = pdf
    sent = []

    def handler(request):
        sent.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "message": {
                    "role": "assistant",
                    "content": record.invoice.to_extracted().model_dump_json(),
                },
                "done_reason": "stop",
                "prompt_eval_count": 1500,
                "eval_count": 400,
            },
        )

    result = extractor(settings, handler).extract(doc)
    assert result.ok and result.extracted == record.invoice.to_extracted()
    assert result.cost_usd == 0 and result.usage["input_tokens"] == 1500
    body = sent[0]
    assert body["format"]["type"] == "object" and body["think"] is False
    assert body["options"]["temperature"] == 0
    assert record.invoice.invoice_number in body["messages"][1]["content"]  # PDF text layer


def test_failures(settings, pdf):
    _, doc = pdf
    responses = iter(
        [
            httpx.Response(404, json={"error": "model not found"}),
            httpx.Response(200, json={"message": {"content": "not json"}, "done_reason": "stop"}),
            httpx.Response(200, json={"message": {"content": "{"}, "done_reason": "length"}),
        ]
    )
    ex = extractor(settings, lambda request: next(responses))
    assert ex.extract(doc).error_kind == "model_missing"
    assert ex.extract(doc).error_kind == "invalid_output"
    assert ex.extract(doc).error_kind == "max_tokens"

    def down(request):
        raise httpx.ConnectError("refused")

    with pytest.raises(TransientExtractionError):
        extractor(settings, down).extract(doc)
