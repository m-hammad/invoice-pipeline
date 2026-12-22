"""Application settings, read from environment variables (see .env.example).

Every tunable number lives here, so it can be explained and changed in one place.
"""

from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent

Effort = Literal["low", "medium", "high", "xhigh", "max"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- Files ---------------------------------------------------------------------------------
    # The synthetic data set (generated, git-ignored): documents, ground truth and manifest.
    dataset_dir: Path = PROJECT_ROOT / "data" / "synthetic"
    # Corrections from the review screen, turned into extra test cases (git-ignored: these are
    # uploaded documents and may contain personal data).
    feedback_dir: Path = PROJECT_ROOT / "data" / "feedback"
    reports_dir: Path = PROJECT_ROOT / "reports"
    prompts_dir: Path = PROJECT_ROOT / "prompts"
    # Per-model prices in USD per million tokens. Update them from the official pricing page.
    prices_path: Path = PROJECT_ROOT / "config" / "prices.toml"
    # Recorded API responses for the replay extractor (tests, CI and demos without paid calls).
    recordings_dir: Path = PROJECT_ROOT / "tests" / "fixtures" / "recordings"
    # The confidence tables and threshold chosen on `dev` in Phase 3. Without this file every
    # invoice goes to review.
    calibration_path: Path = PROJECT_ROOT / "reports" / "phase3" / "calibration.json"
    # OCR output of evaluation documents, so repeated runs don't redo OCR (git-ignored).
    ocr_cache_dir: Path = PROJECT_ROOT / "data" / "ocr-cache"
    # Uploaded documents (a Docker volume in Compose).
    upload_dir: Path = PROJECT_ROOT / "data" / "uploads"

    # --- Synthetic invoices (Phase 1) -----------------------------------------------------------
    n_documents: int = 300
    seed: int = 42
    # 60% of documents go to `dev` (tuning) and 40% to `test` (held out, final runs only).
    dev_share: float = 0.6
    # Share of documents that are phone photos (or photographed multi-page PDFs).
    photo_share: float = 0.45

    # --- Extraction ------------------------------------------------------------------------------
    # Which extractor the pipeline uses: claude (hosted), ollama (local model) or replay
    # (recorded responses; no model, no cost).
    extractor: Literal["claude", "ollama", "replay"] = "claude"

    # Claude (Phase 2). The model, effort and prompt version are recorded with every result.
    claude_model: str = "claude-opus-5-5"
    claude_effort: Effort = "medium"
    claude_prompt_version: str = "v1"
    # Thinking counts towards max_tokens, so leave room beyond the JSON itself.
    claude_max_tokens: int = 16000
    # "default": the API retries a policy refusal on the model Anthropic recommends.
    # "none": no fallback (needed for the Message Batches API, which rejects the parameter).
    claude_fallbacks: Literal["default", "none"] = "default"
    # The SDK retries rate limits, overloads and connection errors with backoff this many times.
    claude_max_retries: int = 3
    claude_timeout_s: float = 300.0
    # Photos are resized so their long edge is at most this many pixels before sending:
    # smaller uploads and fewer image tokens, still sharp enough to read.
    image_max_edge: int = 1568
    # claude-code extractor: stop before either Claude plan window (5-hour, weekly) is this full
    claude_code_max_plan_use: float = 0.85

    # Local model (Phase 5) through Ollama, with Tesseract OCR first.
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "qwen3.5:4b"
    ollama_prompt_version: str = "v1"
    ollama_num_ctx: int = 8192
    ollama_timeout_s: float = 1800.0

    # OCR (Tesseract). PDF pages without a text layer are rendered at this resolution first.
    tesseract_cmd: str | None = None
    ocr_dpi: int = 300
    ocr_lang: str = "eng"

    # --- Validation, confidence and routing (Phase 3) -------------------------------------------
    # Amounts may differ by this much (in the invoice currency) and still "add up".
    amount_tolerance: Decimal = Decimal("1.00")
    # The routing threshold is chosen on `dev` so that at most this share of fields is wrong
    # among auto-approved invoices.
    target_field_error_rate: float = 0.01
    # A text value "appears in the document" when its fuzzy match score reaches this (0-100).
    text_match_min_score: int = 90

    # --- Pipeline (Phase 4) ----------------------------------------------------------------------
    # Docker Compose points this at PostgreSQL; the local default is a SQLite file.
    database_url: str = f"sqlite:///{(PROJECT_ROOT / 'data' / 'pipeline.db').as_posix()}"
    redis_url: str = "redis://localhost:6379/0"
    queue_name: str = "invoices"
    max_upload_mb: float = 10.0
    # Temporary errors (rate limits, overloads, timeouts) are retried after these delays.
    job_retry_intervals_s: list[int] = Field(default_factory=lambda: [30, 120, 600])
    erp_url: str = "http://localhost:8003"
    # Shared secret between the pipeline and the internal ERP API (init-env generates it).
    erp_api_token: str = "change-me"
    log_level: str = "INFO"

    @model_validator(mode="after")
    def _check(self) -> Settings:
        if not 0 < self.dev_share < 1:
            raise ValueError("DEV_SHARE must be between 0 and 1.")
        if not 0 <= self.photo_share <= 1:
            raise ValueError("PHOTO_SHARE must be between 0 and 1.")
        if not 0 < self.target_field_error_rate < 1:
            raise ValueError("TARGET_FIELD_ERROR_RATE must be between 0 and 1.")
        return self

    @property
    def max_upload_bytes(self) -> int:
        return int(self.max_upload_mb * 1024 * 1024)


@lru_cache
def get_settings() -> Settings:
    return Settings()
