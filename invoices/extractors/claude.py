"""Extractor A: Claude reads the PDF (document block) or photo (image block) directly and answers
through structured outputs.

The request uses `client.beta.messages.parse` with the `ExtractedInvoice` Pydantic model, an
explicit effort level, and server-side refusal fallbacks. The raw response is read first, so
`stop_reason` is checked before the answer is used, and usage is logged for every call, failed
ones included.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from invoices.config import Settings
from invoices.documents import SourceDocument, claude_content
from invoices.extractors.base import ExtractionResult, TransientExtractionError
from invoices.extractors.pricing import load_prices, price_for, usage_cost
from invoices.extractors.prompts import load_prompt
from invoices.schema import ExtractedInvoice

log = logging.getLogger(__name__)

# Server-side refusal fallbacks are a beta feature; "default" lets the API pick the fallback
# model for the refusal category.
FALLBACK_BETA = "server-side-fallback-2026-07-01"
TRANSIENT_STATUS = {408, 409, 429}


def usage_from_body(body: dict[str, Any]) -> dict[str, Any]:
    usage = body.get("usage") or {}
    keys = (
        "input_tokens",
        "output_tokens",
        "cache_creation_input_tokens",
        "cache_read_input_tokens",
    )
    result: dict[str, Any] = {key: usage.get(key) or 0 for key in keys}
    iterations = usage.get("iterations") or []
    if iterations:
        result["iterations"] = [
            {"type": it.get("type"), "model": it.get("model"), **{k: it.get(k) or 0 for k in keys}}
            for it in iterations
        ]
    return result


def interpret(
    body: dict[str, Any],
    *,
    latency_s: float,
    requested_model: str,
    prices: dict,
    parse: Callable[[], ExtractedInvoice | None],
) -> ExtractionResult:
    """Turn a Messages API response body into an ExtractionResult. Shared by the live extractor
    and the replay of recorded responses."""
    usage = usage_from_body(body)
    served = body.get("model") or requested_model
    fallback_used = any(it.get("type") == "fallback_message" for it in usage.get("iterations", []))
    common: dict[str, Any] = {
        "latency_s": latency_s,
        "usage": usage,
        "cost_usd": usage_cost(usage, requested_model, prices, served),
        "model": served,
        "details": {
            "stop_reason": body.get("stop_reason"),
            "message_id": body.get("id"),
            "fallback_used": fallback_used,
        },
    }
    log.info(
        "claude call: model=%s stop=%s in=%s out=%s cost=$%.4f %.1fs",
        served,
        body.get("stop_reason"),
        usage["input_tokens"],
        usage["output_tokens"],
        common["cost_usd"],
        latency_s,
    )
    stop_reason = body.get("stop_reason")
    if stop_reason == "refusal":
        category = (body.get("stop_details") or {}).get("category")
        return ExtractionResult.failure(
            "refusal", f"the model declined (category: {category or 'none given'})", **common
        )
    if stop_reason == "max_tokens":
        return ExtractionResult.failure(
            "max_tokens", "the answer was cut off at max_tokens", **common
        )
    try:
        extracted = parse()
    except ValidationError:
        return ExtractionResult.failure(
            "invalid_output", "the answer did not match the schema", **common
        )
    if extracted is None:
        return ExtractionResult.failure("invalid_output", "the answer had no JSON", **common)
    return ExtractionResult(extracted=extracted, **common)


def parse_recorded(body: dict[str, Any]) -> ExtractedInvoice | None:
    """What `messages.parse` does with the text: validate it against the schema."""
    for block in body.get("content") or []:
        if block.get("type") == "text":
            return ExtractedInvoice.model_validate_json(block["text"])
    return None


class ClaudeExtractor:
    name = "claude"

    def __init__(
        self,
        settings: Settings,
        *,
        model: str | None = None,
        effort: str | None = None,
        prompt_version: str | None = None,
        client: Any = None,
        record_dir: Path | None = None,
    ) -> None:
        self.settings = settings
        self.model = model or settings.claude_model
        self.effort = effort or settings.claude_effort
        self.prompt = load_prompt(
            settings.prompts_dir, "claude", prompt_version or settings.claude_prompt_version
        )
        self.prices = load_prices(settings.prices_path)
        price_for(self.prices, self.model)  # fail before any call if the price is unknown
        self._client = client
        self.record_dir = record_dir

    @property
    def client(self) -> Any:
        if self._client is None:
            import anthropic

            # No key passed: the SDK reads ANTHROPIC_API_KEY (Docker) or the `ant auth login`
            # profile (local scripts). It retries 429/5xx/connection errors with backoff.
            self._client = anthropic.Anthropic(
                max_retries=self.settings.claude_max_retries,
                timeout=self.settings.claude_timeout_s,
            )
        return self._client

    def info(self) -> dict[str, Any]:
        return {
            "extractor": self.name,
            "model": self.model,
            "effort": self.effort,
            "prompt_version": self.prompt.version,
            "prompt_sha256": self.prompt.sha256,
            "fallbacks": self.settings.claude_fallbacks,
            "max_tokens": self.settings.claude_max_tokens,
            "image_max_edge": self.settings.image_max_edge,
        }

    def request(self, doc: SourceDocument) -> dict[str, Any]:
        """The keyword arguments for `client.beta.messages.parse`."""
        content = claude_content(doc, self.settings.image_max_edge)
        content.append({"type": "text", "text": self.prompt.user})
        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.settings.claude_max_tokens,
            "system": self.prompt.system,
            "messages": [{"role": "user", "content": content}],
            "thinking": {"type": "adaptive"},
            "output_config": {"effort": self.effort},
            "output_format": ExtractedInvoice,
        }
        if self.settings.claude_fallbacks == "default":
            kwargs["betas"] = [FALLBACK_BETA]
            kwargs["fallbacks"] = "default"
        return kwargs

    def extract(self, doc: SourceDocument) -> ExtractionResult:
        import anthropic

        kwargs = self.request(doc)
        started = time.perf_counter()
        try:
            raw = self.client.beta.messages.with_raw_response.parse(**kwargs)
        except (
            anthropic.RateLimitError,
            anthropic.APIConnectionError,
            anthropic.APITimeoutError,
            anthropic.InternalServerError,
        ) as exc:
            raise TransientExtractionError(type(exc).__name__) from exc
        except anthropic.APIStatusError as exc:
            if exc.status_code in TRANSIENT_STATUS or exc.status_code >= 500:
                raise TransientExtractionError(f"HTTP {exc.status_code}") from exc
            return ExtractionResult.failure(
                "api_error",
                f"HTTP {exc.status_code} ({type(exc).__name__})",
                latency_s=time.perf_counter() - started,
            )
        latency = time.perf_counter() - started
        body = raw.json()
        if self.record_dir is not None:
            self._record(doc, body, latency)
        return interpret(
            body,
            latency_s=latency,
            requested_model=self.model,
            prices=self.prices,
            parse=lambda: raw.parse().parsed_output,
        )

    def _record(self, doc: SourceDocument, body: dict[str, Any], latency: float) -> None:
        assert self.record_dir is not None
        self.record_dir.mkdir(parents=True, exist_ok=True)
        recording = {
            "doc_sha256": doc.sha256,
            **self.info(),
            "latency_s": latency,
            "response": body,
        }
        (self.record_dir / f"{doc.sha256}.json").write_text(
            json.dumps(recording, indent=1), encoding="utf-8"
        )
