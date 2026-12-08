"""The Claude Code CLI provider for the owner's evaluations (reference_stack/live_model.py): what it runs, what it keeps out of the child
process, how it fails, how the provider is chosen, and that the product never uses it. No real `claude` call is made here."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from reference_stack import e2e_standard_live as live
from reference_stack import live_model

SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}


class FakeRun:
    def __init__(self, stdout: dict | str, returncode: int = 0, stderr: str = "") -> None:
        self.stdout = stdout if isinstance(stdout, str) else json.dumps(stdout)
        self.returncode, self.stderr, self.calls = returncode, stderr, []

    def __call__(self, cmd, **kwargs):
        self.calls.append((cmd, kwargs))
        return SimpleNamespace(stdout=self.stdout, returncode=self.returncode, stderr=self.stderr)


def client(run: FakeRun) -> live_model.ClaudeCliStructuredClient:
    return live_model.ClaudeCliStructuredClient(model="claude-sonnet-5-5", executable="/bin/claude", runner=run)


def test_the_call_is_a_plain_model_call_on_the_subscription(monkeypatch, tmp_path):
    monkeypatch.setattr(live_model, "ENV_FILE", tmp_path / "no.env")
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK"):
        monkeypatch.setenv(name, "must-not-reach-the-child")
    run = FakeRun({"result": "", "structured_output": {"ok": True}, "usage": {"input_tokens": 10, "cache_read_input_tokens": 5, "output_tokens": 3}})
    assert client(run).complete_json(prompt="the product prompt", schema=SCHEMA, max_tokens=20) == {"ok": True}
    cmd, kwargs = run.calls[0]
    pairs = {cmd[i]: cmd[i + 1] for i in range(1, len(cmd) - 1) if cmd[i].startswith("--")}
    assert cmd[:2] == ["/bin/claude", "-p"] and json.loads(pairs["--json-schema"]) == SCHEMA
    assert pairs["--tools"] == "" and pairs["--setting-sources"] == "" and pairs["--model"] == "claude-sonnet-5-5"
    assert pairs["--output-format"] == "json" and "Claude Code" not in pairs["--system-prompt"]
    assert {"--no-session-persistence", "--strict-mcp-config", "--disable-slash-commands"} <= set(cmd)
    assert kwargs["input"] == "the product prompt" and not any(p.startswith("the product") for p in cmd)  # on stdin, never in argv
    assert not list(Path(kwargs["cwd"]).parent.glob(Path(kwargs["cwd"]).name))  # an empty folder, removed after the call
    assert not {"ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK"} & set(kwargs["env"])


def test_a_long_lived_token_from_the_env_file_is_passed_to_the_child(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("CLAUDE_CODE_OAUTH_TOKEN=tok-1\n")
    monkeypatch.setattr(live_model, "ENV_FILE", env_file)
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    run = FakeRun({"structured_output": {"ok": True}})
    client(run).complete_json(prompt="p", schema=SCHEMA, max_tokens=20)
    assert run.calls[0][1]["env"]["CLAUDE_CODE_OAUTH_TOKEN"] == "tok-1"


def test_failures_are_told_apart():
    with pytest.raises(live_model.UsageLimitReached):
        client(FakeRun({"is_error": True, "result": "You've hit your session limit · resets 3pm"}, 1)).complete_json(prompt="p", schema=SCHEMA, max_tokens=9)
    with pytest.raises(live_model.LiveModelNotConfigured, match="claude auth login"):
        client(FakeRun({"is_error": True, "result": "Failed to authenticate: this login reached its time limit"}, 1)).complete_json(prompt="p", schema=SCHEMA, max_tokens=9)
    with pytest.raises(ConnectionError):
        client(FakeRun("", 1, "network down")).complete_json(prompt="p", schema=SCHEMA, max_tokens=9)
    # A reply that mentions limits is still a reply; no schema-valid object is treated as malformed, as an unparseable API reply is.
    ok = client(FakeRun({"result": "hit your usage limit", "structured_output": {"ok": False}}))
    assert ok.complete_json(prompt="p", schema=SCHEMA, max_tokens=9) == {"ok": False}
    assert isinstance(client(FakeRun({"result": "free text"})).complete_json(prompt="p", schema=SCHEMA, max_tokens=9), str)


def test_a_timeout_is_a_timeout():
    def slow(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, 1)
    with pytest.raises(TimeoutError):
        live_model.ClaudeCliStructuredClient(model="m", executable="/bin/claude", runner=slow).complete_json(prompt="p", schema=SCHEMA, max_tokens=9)


def test_the_provider_choice(monkeypatch, tmp_path):
    from app.config import Settings

    monkeypatch.setattr(live_model, "ENV_FILE", tmp_path / "no.env")
    for name in ("ANALYTICS_LLM_PROVIDER", "ANTHROPIC_API_KEY", "ANALYTICS_CLI_MODEL"):
        monkeypatch.delenv(name, raising=False)
    bare = Settings(_env_file=None, ANALYTICS_LLM_MODEL="gpt-x")
    monkeypatch.setattr(live_model, "claude_executable", lambda: "/bin/claude")
    assert live_model.provider(bare) == "claude_cli"  # the default when the program is installed
    assert live_model.cli_model(bare) == live_model.CLI_DEFAULT_MODEL  # a non-Claude model id is not passed to the CLI
    assert "subscription" in live_model.describe(bare)
    monkeypatch.setenv("ANALYTICS_LLM_PROVIDER", "anthropic_api")
    assert live_model.provider(bare) == "anthropic_api"
    with pytest.raises(live_model.LiveModelNotConfigured, match="ANTHROPIC_API_KEY"):
        live_model.build_client(bare)
    monkeypatch.setenv("ANALYTICS_LLM_PROVIDER", "something")
    with pytest.raises(live_model.LiveModelNotConfigured):
        live_model.provider(bare)
    monkeypatch.setenv("ANALYTICS_LLM_PROVIDER", "claude_cli")
    monkeypatch.setattr(live_model, "claude_executable", lambda: None)
    with pytest.raises(live_model.LiveModelNotConfigured, match="not installed"):
        live_model.build_client(bare)


def test_the_product_never_uses_the_evaluation_providers():
    app = Path(__file__).resolve().parents[1] / "app"
    offenders = [p for p in app.rglob("*.py") if "live_model" in p.read_text() or "claude_cli" in p.read_text()]
    assert offenders == []


class Model:
    def __init__(self, limit_after: int | None = None) -> None:
        self.n, self.limit_after = 0, limit_after

    def complete_json(self, *, prompt, schema, max_tokens):
        if self.limit_after is not None and self.n >= self.limit_after:
            raise live_model.UsageLimitReached("limit")
        self.n += 1
        return {"answer": prompt, "n": self.n}


def test_a_stopped_run_resumes_from_its_saved_replies(tmp_path):
    saved = tmp_path / "replies.json"
    first = live.Counting(Model(limit_after=2), saved=saved)
    assert first.complete_json(prompt="a", schema=SCHEMA, max_tokens=9)["n"] == 1
    assert first.complete_json(prompt="a", schema=SCHEMA, max_tokens=9)["n"] == 2  # the same prompt asked again is a separate reply
    with pytest.raises(live_model.UsageLimitReached):
        first.complete_json(prompt="b", schema=SCHEMA, max_tokens=9)
    assert first.stopped
    with pytest.raises(live_model.UsageLimitReached):  # nothing more is asked once stopped
        first.complete_json(prompt="c", schema=SCHEMA, max_tokens=9)
    model = Model()
    again = live.Counting(model, saved=saved)
    assert [again.complete_json(prompt=p, schema=SCHEMA, max_tokens=9)["n"] for p in ("a", "a", "b")] == [1, 2, 1]
    assert again.replayed == 2 and model.n == 1
