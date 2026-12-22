"""Claude through the Claude Code CLI, on the signed-in Claude plan (for example Pro) instead of
API credits: a way to test the extraction without paying per call.

Each document is one headless `claude -p` call with the same model, effort, prompt, document
blocks and JSON schema as the API extractor (`claude.py`). What differs, so its results are
reported apart from the API extractor's:
- Claude Code returns the JSON through its own StructuredOutput tool, not the API's
  structured outputs, and adds a little context of its own to each request;
- there is no server-side refusal fallback;
- nothing is charged per call. The cost recorded is what the same tokens would cost on the API
  (config/prices.toml), and each call records how full the plan's usage windows were.

Safety: before any call the CLI must be signed in with a Claude plan (claude.ai), and it runs
without API-key or parent-session environment variables, so it can never bill an API key.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from invoices.config import Settings
from invoices.documents import SourceDocument, claude_content
from invoices.extractors.base import ExtractionResult, TransientExtractionError
from invoices.extractors.pricing import load_prices, usage_cost
from invoices.extractors.prompts import load_prompt
from invoices.schema import ExtractedInvoice

log = logging.getLogger(__name__)

Runner = Callable[[list[str], str, dict[str, str], Path, float], subprocess.CompletedProcess]
TOKEN_KEYS = (
    "input_tokens",
    "output_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
)


class ClaudeCodeUnavailableError(RuntimeError):
    """The CLI is missing, or not signed in with a Claude plan."""


def cli_environment() -> dict[str, str]:
    """No API keys and no variables of a parent Claude Code session: the CLI then uses its own
    claude.ai sign-in. Prompt caching is off because every invoice is different, so a cache
    would only add cache-write tokens."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ANTHROPIC_", "CLAUDE"))}
    env["DISABLE_PROMPT_CACHING"] = "1"
    return env


def run_cli(
    command: list[str], stdin: str, env: dict[str, str], cwd: Path, timeout: float
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        cwd=cwd,
        timeout=timeout,
        check=False,
    )


def parse_stream(stdout: str) -> list[dict[str, Any]]:
    """The CLI's stream-json output: one JSON message per line."""
    messages = []
    for line in stdout.splitlines():
        if line.strip().startswith("{"):
            try:
                messages.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return messages


def usage_by_model(result: dict[str, Any]) -> dict[str, dict[str, int]]:
    """Token counts per model for the whole call, from the result's `modelUsage`."""
    names = {
        "input_tokens": "inputTokens",
        "output_tokens": "outputTokens",
        "cache_creation_input_tokens": "cacheCreationInputTokens",
        "cache_read_input_tokens": "cacheReadInputTokens",
    }
    return {
        model: {key: int(counts.get(name) or 0) for key, name in names.items()}
        for model, counts in (result.get("modelUsage") or {}).items()
    }


def plan_windows(messages: list[dict[str, Any]]) -> dict[str, Any]:
    """How full the plan's usage windows were (0-1), from the last rate-limit event."""
    events = [m for m in messages if m.get("type") == "rate_limit_event"]
    if not events:
        return {}
    info = events[-1].get("rate_limit_info") or {}
    windows = info.get("unifiedWindows") or {}
    return {
        "status": info.get("status"),
        **{f"{name}_used": w.get("utilization") for name, w in windows.items()},
    }


class ClaudeCodeExtractor:
    name = "claude-code"

    def __init__(
        self,
        settings: Settings,
        *,
        model: str | None = None,
        effort: str | None = None,
        prompt_version: str | None = None,
        runner: Runner | None = None,
        cli: str | None = None,
    ) -> None:
        self.settings = settings
        self.model = model or settings.claude_model
        self.effort = effort or settings.claude_effort
        self.prompt = load_prompt(
            settings.prompts_dir, "claude", prompt_version or settings.claude_prompt_version
        )
        self.prices = load_prices(settings.prices_path)
        self.runner = runner or run_cli
        self.cli = cli or shutil.which("claude") or "claude"
        # An empty folder: no project CLAUDE.md or memory is loaded into the requests.
        self.workdir = Path(tempfile.mkdtemp(prefix="invoices-claude-code-"))
        self.prompt_file = self.workdir / "system.md"
        self.prompt_file.write_text(self.prompt.system, encoding="utf-8")
        self.version = self.preflight()
        self.max_plan_use = settings.claude_code_max_plan_use
        self.plan_use: dict[str, Any] = {}  # the plan's windows as the last call reported them

    def preflight(self) -> str:
        """Refuse to start unless the CLI is signed in with a Claude plan (no model call)."""
        try:
            status = self.runner(
                [self.cli, "auth", "status"], "", cli_environment(), self.workdir, 60
            )
            version = self.runner([self.cli, "--version"], "", cli_environment(), self.workdir, 60)
        except FileNotFoundError as exc:
            raise ClaudeCodeUnavailableError(
                "The `claude` command was not found. Install Claude Code first."
            ) from exc
        try:
            auth = json.loads(status.stdout)
        except json.JSONDecodeError as exc:
            raise ClaudeCodeUnavailableError("Could not read `claude auth status`.") from exc
        if not auth.get("loggedIn") or auth.get("authMethod") != "claude.ai":
            raise ClaudeCodeUnavailableError(
                "The Claude CLI is not signed in with a Claude plan (claude.ai), so it could "
                "bill an API key instead. Run `claude auth login` and choose your Claude plan."
            )
        self.plan = auth.get("subscriptionType")
        return version.stdout.strip()

    def info(self) -> dict[str, Any]:
        return {
            "extractor": self.name,
            "model": self.model,
            "effort": self.effort,
            "prompt_version": self.prompt.version,
            "prompt_sha256": self.prompt.sha256,
            "billing": f"Claude {self.plan} plan through Claude Code (no API charges)",
            "cli_version": self.version,
        }

    def command(self) -> list[str]:
        return [
            self.cli,
            "-p",
            "--input-format", "stream-json",
            "--output-format", "stream-json",
            "--verbose",
            "--model", self.model,
            "--effort", self.effort,
            "--system-prompt-file", str(self.prompt_file),
            "--json-schema", json.dumps(ExtractedInvoice.model_json_schema()),
            "--tools", "",  # no tools: the document is in the message
            "--strict-mcp-config",  # and no MCP servers
            "--no-session-persistence",
        ]  # fmt: skip

    def message(self, doc: SourceDocument) -> str:
        content = claude_content(doc, self.settings.image_max_edge)
        content.append({"type": "text", "text": self.prompt.user})
        return json.dumps({"type": "user", "message": {"role": "user", "content": content}}) + "\n"

    def extract(self, doc: SourceDocument) -> ExtractionResult:
        fullest = max(
            (v for k, v in self.plan_use.items() if k.endswith("_used") and v is not None),
            default=0.0,
        )
        if fullest >= self.max_plan_use:  # leave the rest of the plan to its owner
            raise TransientExtractionError(
                f"Claude plan usage at {fullest:.0%} (this run stops at {self.max_plan_use:.0%}); "
                "resume after the window resets"
            )
        started = time.perf_counter()
        try:
            proc = self.runner(
                self.command(),
                self.message(doc),
                cli_environment(),
                self.workdir,
                self.settings.claude_timeout_s,
            )
        except subprocess.TimeoutExpired as exc:
            raise TransientExtractionError("Claude Code timed out") from exc
        latency = time.perf_counter() - started
        messages = parse_stream(proc.stdout)
        windows = plan_windows(messages)
        if windows:
            self.plan_use = windows
        if windows.get("status") == "rejected":
            raise TransientExtractionError("Claude plan usage limit reached; resume after reset")
        result = next((m for m in reversed(messages) if m.get("type") == "result"), None)
        if result is None:
            raise TransientExtractionError(f"Claude Code exited with code {proc.returncode}")
        if (result.get("api_error_status") or 0) in (408, 409, 429) or (
            result.get("api_error_status") or 0
        ) >= 500:
            raise TransientExtractionError(f"HTTP {result['api_error_status']}")

        per_model = usage_by_model(result)
        usage = {key: sum(u[key] for u in per_model.values()) for key in TOKEN_KEYS}
        cost = sum(
            usage_cost(u, self.model, self.prices, served_model=m) for m, u in per_model.items()
        )
        stop = result.get("stop_reason")
        common: dict[str, Any] = {
            "latency_s": latency,
            "usage": usage,
            "cost_usd": cost,
            "model": next(iter(per_model), self.model),
            "details": {
                "api_equivalent_cost": True,
                "plan_windows": windows,
                "stop_reason": stop,
                "turns": result.get("num_turns"),
            },
        }
        log.info(
            "claude-code call: model=%s stop=%s in=%d out=%d api-equivalent=$%.4f %.1fs week=%s",
            common["model"],
            stop,
            usage["input_tokens"],
            usage["output_tokens"],
            cost,
            latency,
            windows.get("seven_day_used"),
        )
        output = result.get("structured_output")
        if output is None:
            if stop == "refusal" or result.get("safety_stops"):
                return ExtractionResult.failure("refusal", "the model declined", **common)
            if stop == "max_tokens":
                return ExtractionResult.failure("max_tokens", "the answer was cut off", **common)
            kind = "cli_error" if result.get("is_error") else "invalid_output"
            return ExtractionResult.failure(
                kind, f"no JSON answer ({result.get('subtype')})", **common
            )
        try:
            extracted = ExtractedInvoice.model_validate(output)
        except ValidationError:
            return ExtractionResult.failure(
                "invalid_output", "the answer did not match the schema", **common
            )
        return ExtractionResult(extracted=extracted, **common)
