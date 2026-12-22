"""Extractor B: Tesseract OCR (or the PDF's own text), then a local model through Ollama.

Nothing leaves the machine. The answer is constrained by Ollama's structured outputs (the
`format` field takes the same JSON schema as Claude's) and validated with Pydantic. The
local model never sees the image, only the text, so OCR errors become extraction errors.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any

import httpx
from pydantic import ValidationError

from invoices.config import Settings
from invoices.documents import SourceDocument
from invoices.extractors.base import ExtractionResult, TransientExtractionError
from invoices.extractors.prompts import load_prompt
from invoices.ocr import OcrUnavailableError, document_text
from invoices.schema import ExtractedInvoice

log = logging.getLogger(__name__)
MAX_TEXT_CHARS = 20000  # about 6,000 tokens: leaves room in an 8K context for the answer


class OllamaExtractor:
    name = "ollama"

    def __init__(
        self,
        settings: Settings,
        *,
        model: str | None = None,
        prompt_version: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.settings = settings
        self.model = model or settings.ollama_model
        self.prompt = load_prompt(
            settings.prompts_dir, "ollama", prompt_version or settings.ollama_prompt_version
        )
        self.transport = transport
        self.schema = ExtractedInvoice.model_json_schema()

    def info(self) -> dict[str, Any]:
        return {
            "extractor": self.name,
            "model": self.model,
            "prompt_version": self.prompt.version,
            "prompt_sha256": self.prompt.sha256,
            "num_ctx": self.settings.ollama_num_ctx,
            "ocr_dpi": self.settings.ocr_dpi,
        }

    def request(self, text: str) -> dict[str, Any]:
        return {
            "model": self.model,
            "stream": False,
            "think": False,  # thinking models would spend minutes per invoice on a CPU
            "format": self.schema,
            "options": {"temperature": 0, "num_ctx": self.settings.ollama_num_ctx},
            "messages": [
                {"role": "system", "content": self.prompt.system},
                {
                    "role": "user",
                    "content": self.prompt.user.replace("{document_text}", text[:MAX_TEXT_CHARS]),
                },
            ],
        }

    def extract(self, doc: SourceDocument) -> ExtractionResult:
        started = time.perf_counter()
        try:
            text = document_text(
                doc,
                lang=self.settings.ocr_lang,
                dpi=self.settings.ocr_dpi,
                command=self.settings.tesseract_cmd,
            )
        except OcrUnavailableError as exc:
            return ExtractionResult.failure("ocr_unavailable", str(exc))
        ocr_s = time.perf_counter() - started
        try:
            with httpx.Client(
                base_url=self.settings.ollama_url,
                timeout=self.settings.ollama_timeout_s,
                transport=self.transport,
            ) as client:
                response = client.post("/api/chat", json=self.request(text.text))
        except httpx.HTTPError as exc:
            raise TransientExtractionError(f"Ollama unreachable ({type(exc).__name__})") from exc
        latency = time.perf_counter() - started
        if response.status_code == 404:
            return ExtractionResult.failure(
                "model_missing",
                f"model {self.model} is not pulled (ollama pull {self.model})",
                latency_s=latency,
            )
        if response.status_code >= 500:
            raise TransientExtractionError(f"Ollama HTTP {response.status_code}")
        if response.status_code >= 400:
            return ExtractionResult.failure(
                "api_error", f"Ollama HTTP {response.status_code}", latency_s=latency
            )
        body = response.json()
        usage = {
            "input_tokens": body.get("prompt_eval_count") or 0,
            "output_tokens": body.get("eval_count") or 0,
        }
        common: dict[str, Any] = {
            "latency_s": latency,
            "usage": usage,
            "cost_usd": 0.0,
            "model": self.model,
            "details": {
                "text_source": text.source,
                "ocr_s": round(ocr_s, 2),
                "done_reason": body.get("done_reason"),
            },
        }
        log.info(
            "ollama call: model=%s in=%s out=%s %.1fs (text %.1fs)",
            self.model,
            usage["input_tokens"],
            usage["output_tokens"],
            latency,
            ocr_s,
        )
        if body.get("done_reason") == "length":
            return ExtractionResult.failure("max_tokens", "the answer was cut off", **common)
        content = (body.get("message") or {}).get("content") or ""
        try:
            extracted = ExtractedInvoice.model_validate_json(content)
        except (ValidationError, json.JSONDecodeError):
            return ExtractionResult.failure(
                "invalid_output", "the answer did not match the schema", **common
            )
        return ExtractionResult(extracted=extracted, **common)
