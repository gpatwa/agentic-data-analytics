"""A live language model for the local DuckDB runs, built from the same settings the deployed app reads, and nothing else.

Configuration comes from the environment (and the usual `.env`), never from a flag, so no key appears in a command line, a log or a report.
`ANALYTICS_LLM_PROVIDER` picks one: `claude_cli`, `anthropic_api`, `azure_openai` or `openai`. Unset (or `auto`), the Claude Code CLI is used
when `claude` is installed, otherwise the first provider below that is configured.

    Claude Code CLI:   the `claude` program, signed in with the owner's Claude subscription (`claude auth login`, or for long unattended
                       runs `claude setup-token` with CLAUDE_CODE_OAUTH_TOKEN in the `.env`); ANALYTICS_CLI_MODEL, else a
                       Claude ANALYTICS_LLM_MODEL, else claude-sonnet-5-5. The default for the owner's own evaluations and demo runs on public
                       and simulated data. **Never for the deployed product or a customer**: products use API keys (Anthropic does not allow
                       third-party products to offer claude.ai login); `app/` never imports this module.
    Azure OpenAI:      AZURE_OPENAI_ENDPOINT, AZURE_OPENAI_API_KEY, AZURE_OPENAI_DEPLOYMENT (and AZURE_OPENAI_API_VERSION, AZURE_OPENAI_REASONING_EFFORT)
    OpenAI-compatible: ANALYTICS_LLM_API_KEY or OPENAI_API_KEY, ANALYTICS_LLM_MODEL, ANALYTICS_LLM_BASE_URL
    Anthropic API:     ANTHROPIC_API_KEY and ANALYTICS_LLM_MODEL (a Claude model id); in auto, used only when neither of the above is set.
                       Evaluation harness only: the deployed app does not read it. Use it for CI, scheduled and large repeated runs.

What leaves this computer: the product's own prompt for each question, which holds the certified vocabulary (metric, dimension and field ids and display names,
synonyms) and the question text, plus the tenant id. **No row of data and no value from the data is ever in it**: the model interprets a question, it never
reads the table. Read the contract's names and the questions you type before pointing this at a provider you do not control.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from app.config import Settings
from app.llm_structured import OpenAIStructuredClient


class LiveModelNotConfigured(RuntimeError):
    """Raised with a fixed message that names the settings to provide, never a value."""


ENV_FILE = Path(__file__).resolve().parent.parent / ".env"


class UsageLimitReached(RuntimeError):
    """The subscription's usage window is used up. Not a refusal and not a timeout: a runner stops and scores nothing after it."""


PROVIDERS = ("claude_cli", "anthropic_api", "azure_openai", "openai")
CLI_DEFAULT_MODEL = "claude-sonnet-5-5"


def _setting(name: str) -> str | None:
    """A value from the environment, else from the git-ignored `.env` in this service's folder. Never printed."""
    if os.environ.get(name):
        return os.environ[name]
    if ENV_FILE.is_file():
        for line in ENV_FILE.read_text().splitlines():
            key, _, value = line.partition("=")
            if key.strip() == name and value.strip():
                return value.strip().strip("\"'")
    return None


def anthropic_key() -> str | None:
    """ANTHROPIC_API_KEY from the environment, else from the `.env`. Never printed."""
    return _setting("ANTHROPIC_API_KEY")


def claude_executable() -> str | None:
    return shutil.which("claude")


def provider(settings: Settings | None = None) -> str:
    """The provider this run uses: ANALYTICS_LLM_PROVIDER when set, else the Claude Code CLI when installed, else the first configured."""
    chosen = (_setting("ANALYTICS_LLM_PROVIDER") or "auto").strip().lower()
    if chosen != "auto":
        if chosen not in PROVIDERS:
            raise LiveModelNotConfigured(f"ANALYTICS_LLM_PROVIDER must be one of {', '.join(PROVIDERS)} or auto")
        return chosen
    if claude_executable():
        return "claude_cli"
    s = settings or Settings()
    if not (s.AZURE_OPENAI_ENDPOINT or s.ANALYTICS_LLM_API_KEY or s.OPENAI_API_KEY) and anthropic_key():
        return "anthropic_api"
    return "azure_openai" if s.AZURE_OPENAI_ENDPOINT else "openai"


def cli_model(settings: Settings | None = None) -> str:
    s = settings or Settings()
    configured = _setting("ANALYTICS_CLI_MODEL") or (s.ANALYTICS_LLM_MODEL if (s.ANALYTICS_LLM_MODEL or "").startswith("claude-") else None)
    return configured or CLI_DEFAULT_MODEL


# Names that would send a CLI call somewhere other than the owner's subscription: an API key always wins over the login in `claude -p`, and a
# base URL or another cloud would take the prompts elsewhere. The child process gets none of them.
_CLI_DROPPED_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "ANTHROPIC_PROFILE", "CLAUDE_CODE_USE_BEDROCK",
                    "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY", "ANTHROPIC_MODEL", "ANTHROPIC_CUSTOM_HEADERS")
_CLI_SYSTEM = "You answer one request. Reply only with the JSON object the given schema describes."
_MARKER = '"unsupported_request": true'  # the reply the product's intent prompt invites for a request its vocabulary does not cover


def _allow_marker(schema: dict) -> dict:
    """The intent schema with the product's "not covered" reply allowed. The CLI enforces its schema as a tool input and refuses a top-level
    anyOf, so the reply `{"unsupported_request": true}` the prompt asks for could not be sent: the model wrote prose instead, which the
    product reads as a malformed reply (no fallback to the standard path). Here the marker is one more optional field and the required list
    moves into the description; the product still validates every reply against the full model, so nothing is accepted that was not."""
    widened = dict(schema)
    required = widened.pop("required", [])
    widened["properties"] = {**schema.get("properties", {}), "unsupported_request": {
        "type": "boolean", "description": "true only when the request needs something the certified vocabulary does not list; then send no other field"}}
    widened["description"] = (str(schema.get("description") or "") + f" Unless unsupported_request is true, include every one of: {', '.join(required)}.").strip()
    return widened


class ClaudeCliStructuredClient:
    """The same `complete_json` contract over the Claude Code CLI in print mode, on the owner's subscription.

    Kept as close as the CLI allows to a plain model call, so a figure from it says something about the product's call: the product's prompt
    on stdin, a one-line system prompt in place of Claude Code's own, no tools, no skills or slash commands, no MCP servers, no settings
    files (so no hooks), nothing saved, and an empty working folder (no project notes). The reply is checked against the schema by the CLI
    (`--json-schema`). A used-up usage window raises `UsageLimitReached`, never a refusal."""

    RETRY_PAUSES = (10.0, 30.0)  # seconds before the second and third try of a call that failed for another reason than sign-in or a usage limit

    def __init__(self, *, model: str, executable: str, timeout_seconds: float = 180.0, runner: Any = subprocess.run, sleep: Any = time.sleep) -> None:
        self._model, self._exe, self._timeout, self._run, self._sleep = model, executable, timeout_seconds, runner, sleep
        self.usage: list[dict[str, float]] = []
        self.retries = 0

    def command(self, schema: dict) -> list[str]:
        return [self._exe, "-p", "--output-format", "json", "--json-schema", json.dumps(schema), "--system-prompt", _CLI_SYSTEM,
                "--tools", "", "--disable-slash-commands", "--strict-mcp-config", "--setting-sources", "", "--no-session-persistence",
                "--model", self._model]

    def complete_json(self, *, prompt: str, schema: dict, max_tokens: int) -> Any:
        marker = _MARKER in prompt and isinstance(schema.get("properties"), dict)
        if marker:
            schema = _allow_marker(schema)
        for attempt in range(len(self.RETRY_PAUSES) + 1):
            try:
                reply = self._once(prompt, schema)
                break
            except (ConnectionError, TimeoutError):
                if attempt == len(self.RETRY_PAUSES):
                    raise
                self.retries += 1
                self._sleep(self.RETRY_PAUSES[attempt])
        if marker and isinstance(reply, dict):
            if reply.get("unsupported_request") is True:
                return {"unsupported_request": True}
            reply = {k: v for k, v in reply.items() if k != "unsupported_request"}
        return reply

    def _once(self, prompt: str, schema: dict) -> Any:
        env = {name: value for name, value in os.environ.items() if name not in _CLI_DROPPED_ENV}
        token = _setting("CLAUDE_CODE_OAUTH_TOKEN")  # from `claude setup-token`: a long-lived sign-in to the subscription, kept in the `.env`
        if token:
            env["CLAUDE_CODE_OAUTH_TOKEN"] = token
        started = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="cli-model-") as folder:
            try:
                done = self._run(self.command(schema), input=prompt, capture_output=True, text=True, timeout=self._timeout, cwd=folder, env=env)
            except subprocess.TimeoutExpired as exc:
                raise TimeoutError("model timed out") from exc
        try:
            out = json.loads(done.stdout or "{}")
        except json.JSONDecodeError:
            out = {}
        message = str(out.get("result") or done.stderr or "")
        failed = done.returncode != 0 or bool(out.get("is_error"))
        if failed and "limit" in message.lower() and ("hit your" in message.lower() or "usage" in message.lower()):
            raise UsageLimitReached("the Claude subscription's usage limit is reached; the rest is not scored")
        if failed and ("authenticate" in message.lower() or "login" in message.lower()):
            raise LiveModelNotConfigured("the claude program is not signed in: run `claude auth login`, or `claude setup-token` and put "
                                         "CLAUDE_CODE_OAUTH_TOKEN in the .env")
        if failed:
            raise ConnectionError(f"claude CLI failed: {message[:160]}")
        used = out.get("usage") or {}
        self.usage.append({"input_tokens": (used.get("input_tokens") or 0) + (used.get("cache_read_input_tokens") or 0)
                           + (used.get("cache_creation_input_tokens") or 0), "output_tokens": used.get("output_tokens") or 0,
                           "seconds": round(time.monotonic() - started, 3)})
        reply = out.get("structured_output")
        if reply is None:  # no schema-valid object came back: treated as malformed, as an unparseable API reply is
            return message
        return reply


class AnthropicStructuredClient:
    """The same `complete_json` contract as the product's client, over the Anthropic Messages API (the schema in the system prompt, a JSON object back, as the OpenAI client does; no sampling parameter and no forced tool call, current models accept neither)."""

    def __init__(self, client: Any, *, model: str, timeout_seconds: float = 120.0) -> None:
        self._client, self._model, self._timeout = client, model, timeout_seconds
        self.usage: list[dict[str, float]] = []  # one entry per call: input and output tokens and the seconds it took (the model's own thinking counts as output)

    def complete_json(self, *, prompt: str, schema: dict, max_tokens: int) -> Any:
        import anthropic

        started = time.monotonic()
        try:
            response = self._client.messages.create(
                model=self._model, max_tokens=max_tokens + 8000, timeout=self._timeout, messages=[{"role": "user", "content": prompt}],
                system="Reply with one JSON object that follows this JSON schema, and nothing else: " + json.dumps(schema),
            )
        except anthropic.APITimeoutError as exc:
            raise TimeoutError("model timed out") from exc
        except (anthropic.APIConnectionError, anthropic.RateLimitError, anthropic.InternalServerError) as exc:
            raise ConnectionError(type(exc).__name__) from exc
        used = getattr(response, "usage", None)
        self.usage.append({"input_tokens": getattr(used, "input_tokens", 0) or 0, "output_tokens": getattr(used, "output_tokens", 0) or 0, "seconds": round(time.monotonic() - started, 3)})
        text = "".join(getattr(b, "text", "") for b in response.content).strip()
        if text.startswith("```"):
            text = text.strip("`").removeprefix("json").strip()
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text  # the intent node treats unparseable output as malformed; it is never retried


def build_client(settings: Settings | None = None) -> Any:
    s = settings or Settings()
    chosen = provider(s)
    if chosen == "claude_cli":
        exe = claude_executable()
        if not exe:
            raise LiveModelNotConfigured("ANALYTICS_LLM_PROVIDER is claude_cli but the claude program is not installed")
        return ClaudeCliStructuredClient(model=cli_model(s), executable=exe)
    if chosen == "anthropic_api":
        if not anthropic_key():
            raise LiveModelNotConfigured("ANALYTICS_LLM_PROVIDER is anthropic_api but ANTHROPIC_API_KEY is not set")
        import anthropic

        # The endpoint is fixed on purpose: an ANTHROPIC_BASE_URL or token from another tool in the environment must never receive this key or these prompts.
        return AnthropicStructuredClient(anthropic.Anthropic(api_key=anthropic_key(), base_url="https://api.anthropic.com", auth_token=None), model=s.ANALYTICS_LLM_MODEL)
    if chosen == "azure_openai":
        if not s.AZURE_OPENAI_ENDPOINT:
            raise LiveModelNotConfigured("ANALYTICS_LLM_PROVIDER is azure_openai but AZURE_OPENAI_ENDPOINT is not set")
        if not s.AZURE_OPENAI_API_KEY:
            raise LiveModelNotConfigured("AZURE_OPENAI_ENDPOINT is set but AZURE_OPENAI_API_KEY is not")
        return OpenAIStructuredClient.azure(endpoint=s.AZURE_OPENAI_ENDPOINT, api_key=s.AZURE_OPENAI_API_KEY, api_version=s.AZURE_OPENAI_API_VERSION,
                                            deployment=s.AZURE_OPENAI_DEPLOYMENT, reasoning_effort=s.AZURE_OPENAI_REASONING_EFFORT)
    key = s.ANALYTICS_LLM_API_KEY or s.OPENAI_API_KEY
    if not key:
        raise LiveModelNotConfigured("set AZURE_OPENAI_ENDPOINT and AZURE_OPENAI_API_KEY, or ANALYTICS_LLM_API_KEY (or OPENAI_API_KEY), to use a live model")
    return OpenAIStructuredClient.openai_compatible(api_key=key, model=s.ANALYTICS_LLM_MODEL, base_url=s.ANALYTICS_LLM_BASE_URL)


def describe(settings: Settings | None = None) -> str:
    """Which provider and model, with no key."""
    s = settings or Settings()
    chosen = provider(s)
    if chosen == "claude_cli":
        return f"Claude Code CLI on the owner's subscription, model {cli_model(s)}"
    if chosen == "anthropic_api":
        return f"Anthropic API, model {s.ANALYTICS_LLM_MODEL}"
    if chosen == "azure_openai":
        return f"Azure OpenAI, deployment {s.AZURE_OPENAI_DEPLOYMENT}"
    return f"an OpenAI-compatible endpoint, model {s.ANALYTICS_LLM_MODEL}"


def record_replies(client: Any, prompts: dict[str, dict[str, str]], *, max_tokens: int = 1_024) -> dict[str, Any]:
    """Ask the model each captured product prompt and keep its reply as a recorded reply (a typed intent, or the unsupported marker)."""
    from packages.platform_contracts.analytics_intent import AnalyticalIntent

    schema = AnalyticalIntent.model_json_schema()
    replies: dict[str, Any] = {}
    for case_id, item in prompts.items():
        try:
            reply = client.complete_json(prompt=item["prompt"], schema=schema, max_tokens=max_tokens)
        except (TimeoutError, ConnectionError):
            reply = {"unsupported_request": True, "_note": "the model did not answer"}
        replies[case_id] = reply if isinstance(reply, dict) else {"unsupported_request": True, "_note": "the reply was not an object"}
    return replies


def summarize_usage(usage: list[dict[str, float]], *, price_in_per_mtok: float | None = None, price_out_per_mtok: float | None = None) -> dict[str, Any]:
    """Tokens and response time over a list of calls. Cost only when the caller supplies the prices (USD per million tokens): this code never assumes one."""
    n = len(usage)
    if not n:
        return {"calls": 0}
    secs = sorted(u["seconds"] for u in usage)
    tin, tout = sum(u["input_tokens"] for u in usage), sum(u["output_tokens"] for u in usage)
    out: dict[str, Any] = {"calls": n, "input_tokens": tin, "output_tokens": tout, "mean_input_tokens": round(tin / n, 1), "mean_output_tokens": round(tout / n, 1),
                           "seconds_median": secs[n // 2], "seconds_p95": secs[min(n - 1, int(n * 0.95))], "seconds_max": secs[-1]}
    if price_in_per_mtok is not None and price_out_per_mtok is not None:
        out["cost_usd"] = round(tin / 1e6 * price_in_per_mtok + tout / 1e6 * price_out_per_mtok, 4)
        out["cost_usd_per_question"] = round(out["cost_usd"] / n, 5)
    return out
