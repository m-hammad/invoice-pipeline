"""The Claude Code extractor against a fake `claude` CLI (no model call, no plan usage)."""

import json
import subprocess

import pytest

from invoices.documents import SourceDocument
from invoices.extractors.base import TransientExtractionError
from invoices.extractors.claude_code import ClaudeCodeExtractor, ClaudeCodeUnavailableError
from invoices.synth.generate import load_records

PLAN_LOGIN = {"loggedIn": True, "authMethod": "claude.ai", "subscriptionType": "pro"}


def stream(
    result: dict, rate_status: str = "allowed", api_key_source: str = "none", five_hour=0.08
) -> str:
    messages = [
        {"type": "system", "subtype": "init", "apiKeySource": api_key_source},
        {
            "type": "rate_limit_event",
            "rate_limit_info": {
                "status": rate_status,
                "unifiedWindows": {
                    "five_hour": {"utilization": five_hour},
                    "seven_day": {"utilization": 0.27},
                },
            },
        },
        {"type": "result", "subtype": "success", "num_turns": 2, **result},
    ]
    return "\n".join(json.dumps(m) for m in messages) + "\n"


def usage(model="claude-opus-5-5", inp=3000, out=1000) -> dict:
    return {"modelUsage": {model: {"inputTokens": inp, "outputTokens": out}}}


class FakeCli:
    def __init__(self, answers, login=PLAN_LOGIN):
        self.answers = list(answers)
        self.login = login
        self.calls = []

    def __call__(self, command, stdin, env, cwd, timeout):
        self.calls.append((command, stdin, env, cwd))
        if command[1:] == ["auth", "status"]:
            out = json.dumps(self.login)
        elif command[1:] == ["--version"]:
            out = "2.1.312 (Claude Code)"
        else:
            answer = self.answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            out = answer
        return subprocess.CompletedProcess(command, 0, stdout=out, stderr="")


@pytest.fixture
def pdf(settings):
    record = next(r for r in load_records(settings.dataset_dir) if r.kind == "clean_pdf")
    return record, SourceDocument.from_path(settings.dataset_dir / record.file, record.doc_id)


def test_refuses_to_start_without_a_plan_sign_in(settings):
    api_login = {"loggedIn": True, "authMethod": "console_api_key"}
    with pytest.raises(ClaudeCodeUnavailableError):
        ClaudeCodeExtractor(settings, runner=FakeCli([], login=api_login), cli="claude")
    with pytest.raises(ClaudeCodeUnavailableError):
        ClaudeCodeExtractor(settings, runner=FakeCli([], login={"loggedIn": False}), cli="claude")


def test_extracts_with_the_api_extractors_inputs(settings, pdf, monkeypatch):
    record, doc = pdf
    monkeypatch.setenv("ANTHROPIC_API_KEY", "must-not-reach-the-cli")
    answer = record.invoice.to_extracted().model_dump(mode="json")
    fake = FakeCli([stream({"structured_output": answer, "stop_reason": "tool_use", **usage()})])
    ex = ClaudeCodeExtractor(settings, runner=fake, cli="claude", effort="low")
    result = ex.extract(doc)

    assert result.ok and result.extracted == record.invoice.to_extracted()
    assert result.usage["input_tokens"] == 3000 and result.usage["output_tokens"] == 1000
    assert result.cost_usd == pytest.approx(3000 * 4 / 1e6 + 1000 * 20 / 1e6)  # prices.toml
    assert result.details["plan_windows"]["seven_day_used"] == 0.27
    assert ex.info()["billing"].startswith("Claude pro plan")

    command, stdin, env, cwd = fake.calls[-1]
    for flag in (
        "--json-schema",
        "--system-prompt-file",
        "--strict-mcp-config",
        "--no-session-persistence",
    ):
        assert flag in command
    assert command[command.index("--effort") + 1] == "low"
    assert command[command.index("--tools") + 1] == ""
    assert not any(k.startswith(("ANTHROPIC_", "CLAUDE")) for k in env)
    assert env["DISABLE_PROMPT_CACHING"] == "1"
    assert not (cwd / "CLAUDE.md").exists()
    content = json.loads(stdin)["message"]["content"]
    assert content[0]["type"] == "document" and content[-1]["text"] == ex.prompt.user


def test_failures(settings, pdf):
    _, doc = pdf
    fake = FakeCli(
        [
            stream({"structured_output": None, "stop_reason": "refusal", **usage()}),
            stream({"structured_output": {"total": "not a number"}, **usage()}),
            stream({"structured_output": None, "is_error": True, **usage()}),
        ]
    )
    ex = ClaudeCodeExtractor(settings, runner=fake, cli="claude")
    assert ex.extract(doc).error_kind == "refusal"
    assert ex.extract(doc).error_kind == "invalid_output"
    assert ex.extract(doc).error_kind == "cli_error"


def test_usage_limit_and_timeouts_can_be_resumed(settings, pdf):
    _, doc = pdf
    fake = FakeCli(
        [
            stream({"structured_output": None}, rate_status="rejected"),
            subprocess.TimeoutExpired("claude", 300),
            "",  # the CLI died without a result
        ]
    )
    ex = ClaudeCodeExtractor(settings, runner=fake, cli="claude")
    for _ in range(3):
        with pytest.raises(TransientExtractionError):
            ex.extract(doc)


def test_stops_before_the_plan_is_full(settings, pdf):
    record, doc = pdf
    answer = record.invoice.to_extracted().model_dump(mode="json")
    fake = FakeCli([stream({"structured_output": answer, **usage()}, five_hour=0.9)])
    ex = ClaudeCodeExtractor(settings, runner=fake, cli="claude")
    assert ex.extract(doc).ok  # this call reports the 5-hour window at 90%
    calls = len(fake.calls)
    with pytest.raises(TransientExtractionError, match="90%"):
        ex.extract(doc)
    assert len(fake.calls) == calls  # refused without calling the CLI
