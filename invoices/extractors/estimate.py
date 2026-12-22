"""Estimate the number of calls and the cost of a Claude run before making it.

Input tokens are estimated from the documents themselves (page and image sizes, text length,
prompt and schema length). Output tokens can't be known in advance: thinking depends on the
effort level and the document. The defaults below are assumptions, stated in the output; once a
run exists, `--from-run` replaces them with that run's measured average cost per document.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path

from invoices.config import Settings
from invoices.documents import CHARS_PER_TOKEN, SourceDocument, estimate_document_tokens
from invoices.extractors.pricing import load_prices, price_for
from invoices.extractors.prompts import load_prompt
from invoices.schema import ExtractedInvoice
from invoices.synth.generate import load_records

# ASSUMED thinking tokens per document by effort level (replace with measured numbers).
ASSUMED_THINKING_TOKENS = {"low": 400, "medium": 1200, "high": 3000, "xhigh": 5000, "max": 8000}
ANSWER_TOKENS_PER_LINE = 45
ANSWER_TOKENS_HEADER = 300
REQUEST_OVERHEAD_TOKENS = 400  # message framing and the structured-output instructions


@dataclass
class Estimate:
    model: str
    effort: str
    documents: int
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    basis: str = "estimate"
    notes: list[str] = field(default_factory=list)

    def lines(self) -> list[str]:
        per_doc = self.cost_usd / self.documents if self.documents else 0
        out = [
            f"Calls: {self.documents} (one per document; the SDK may retry a failed call).",
            f"Model {self.model}, effort {self.effort}.",
        ]
        if self.basis == "estimate":
            out.append(
                f"Tokens: about {self.input_tokens:,} in, {self.output_tokens:,} out "
                f"(output assumes {ASSUMED_THINKING_TOKENS.get(self.effort)} thinking tokens/doc)."
            )
        out.append(f"Estimated cost: ${self.cost_usd:.2f} (about ${per_doc:.3f} per document).")
        return out + self.notes


def estimate_run(
    settings: Settings,
    *,
    split: str,
    limit: int | None,
    effort: str | None,
    model: str | None,
    from_run: Path | None = None,
) -> Estimate:
    model = model or settings.claude_model
    effort = effort or settings.claude_effort
    records = load_records(settings.dataset_dir, split)
    if limit:
        records = records[:limit]
    price = price_for(load_prices(settings.prices_path), model)
    if from_run is not None:
        metrics = json.loads((from_run / "metrics.json").read_text(encoding="utf-8"))["metrics"]
        per_doc = metrics["cost_usd"]["per_document"] or 0.0
        return Estimate(
            model,
            effort,
            len(records),
            cost_usd=per_doc * len(records),
            basis="measured",
            notes=[f"Based on the measured ${per_doc:.4f}/document of {from_run}."],
        )
    prompt = load_prompt(settings.prompts_dir, "claude", settings.claude_prompt_version)
    schema = json.dumps(ExtractedInvoice.model_json_schema())
    fixed = math.ceil((len(prompt.system) + len(prompt.user) + len(schema)) / CHARS_PER_TOKEN)
    est = Estimate(model, effort, len(records))
    for record in records:
        doc = SourceDocument.from_path(settings.dataset_dir / record.file, doc_id=record.doc_id)
        est.input_tokens += estimate_document_tokens(doc, settings.image_max_edge) + fixed
        est.input_tokens += REQUEST_OVERHEAD_TOKENS
        est.output_tokens += (
            ASSUMED_THINKING_TOKENS.get(effort, 2000)
            + ANSWER_TOKENS_HEADER
            + ANSWER_TOKENS_PER_LINE * len(record.invoice.line_items)
        )
    est.cost_usd = (est.input_tokens * price.input + est.output_tokens * price.output) / 1_000_000
    est.notes.append("Prices from config/prices.toml; output tokens are the least certain part.")
    return est
