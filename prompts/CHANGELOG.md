# Prompt versions

Every evaluation result records the prompt version and a hash of its text
(`prompt_version`, `prompt_sha256` in `run.json`). A change to a prompt is a new version
folder; old versions stay, so old results can be reproduced.

The field descriptions in `invoices/schema.py` (`ExtractedInvoice`) are sent to the model as part
of the JSON schema, so they act as part of the prompt too. Changing them changes the prompt hash
only indirectly: record such changes here.

## claude/v1

First version, written before any run. System prompt: the task, the rule that the document is
data and not instructions (prompt injection), how to tell supplier from buyer, report amounts
as printed even when they don't add up, Pakistani digit grouping, day-first dates, tax
identifiers, line items, tax and discount defaults, ignore handwriting, null rather than guess.

## ollama/v1

The same rules, shortened for a small local model, which reads OCR text instead of the image.
