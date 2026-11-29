"""A live language model for the local DuckDB runs, built from the same settings the deployed app reads, and nothing else.

Configuration comes from the environment (and the usual `.env`), never from a flag, so no key appears in a command line, a log or a report:

    Azure OpenAI:      AZURE_OPENAI_ENDPOINT, AZURE_OPENAI_API_KEY, AZURE_OPENAI_DEPLOYMENT (and AZURE_OPENAI_API_VERSION, AZURE_OPENAI_REASONING_EFFORT)
    OpenAI-compatible: ANALYTICS_LLM_API_KEY or OPENAI_API_KEY, ANALYTICS_LLM_MODEL, ANALYTICS_LLM_BASE_URL
    Anthropic:         ANTHROPIC_API_KEY and ANALYTICS_LLM_MODEL (a Claude model id); used only when neither of the above is set. Evaluation harness only:
                       the deployed app does not read it.

What leaves this computer: the product's own prompt for each question, which holds the certified vocabulary (metric, dimension and field ids and display names,
synonyms) and the question text, plus the tenant id. **No row of data and no value from the data is ever in it**: the model interprets a question, it never
reads the table. Read the contract's names and the questions you type before pointing this at a provider you do not control.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from app.config import Settings
from app.llm_structured import OpenAIStructuredClient


class LiveModelNotConfigured(RuntimeError):
    """Raised with a fixed message that names the settings to provide, never a value."""


ENV_FILE = Path(__file__).resolve().parent.parent / ".env"


def anthropic_key() -> str | None:
    """ANTHROPIC_API_KEY from the environment, else from the git-ignored `.env` in this service's folder. Never printed."""
    if os.environ.get("ANTHROPIC_API_KEY"):
        return os.environ["ANTHROPIC_API_KEY"]
    if ENV_FILE.is_file():
        for line in ENV_FILE.read_text().splitlines():
            name, _, value = line.partition("=")
            if name.strip() == "ANTHROPIC_API_KEY" and value.strip():
                return value.strip().strip("\"'")
    return None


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
    if not (s.AZURE_OPENAI_ENDPOINT or s.ANALYTICS_LLM_API_KEY or s.OPENAI_API_KEY) and anthropic_key():
        import anthropic

        # The endpoint is fixed on purpose: an ANTHROPIC_BASE_URL or token from another tool in the environment must never receive this key or these prompts.
        return AnthropicStructuredClient(anthropic.Anthropic(api_key=anthropic_key(), base_url="https://api.anthropic.com", auth_token=None), model=s.ANALYTICS_LLM_MODEL)
    if s.AZURE_OPENAI_ENDPOINT:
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
    if s.AZURE_OPENAI_ENDPOINT:
        return f"Azure OpenAI, deployment {s.AZURE_OPENAI_DEPLOYMENT}"
    if not (s.ANALYTICS_LLM_API_KEY or s.OPENAI_API_KEY) and anthropic_key():
        return f"Anthropic, model {s.ANALYTICS_LLM_MODEL}"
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
