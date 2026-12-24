"""Request rate limits and a model-spend cap for every question that calls the model (pilot bar, OWASP LLM10 "unbounded consumption").

Owner decision `standard_path_pilot_bar` (2026-12-12, "Yes, adopt all") added these to the standard-path pilot bar. They apply to anything
that calls the model per question: a governed question (its intent step), a standard answer, fix-my-query and list answers.

Three limits, each in a fixed window that starts again on its own:

- questions per person, per hour (the person is the hashed requester tag, never the raw user id);
- questions per tenant, per hour;
- model calls and estimated model tokens per tenant, per day (the spend cap). The token count is an upper bound worked out before the
  call: the prompt's characters / 4 plus the reply's token cap. Nothing waits for the provider's bill.

Going over a limit raises `UsageLimitExceeded`: a stable code, plain words for the person, and when to try again. It never fails silently.
A refused question uses up nothing. A question is counted when it starts, before any model call.

Deployed wiring keeps the counts in the control database (`app.runtime.usage_store.SqlUsageStore`), so a restart or a second process does not
reset them. `InMemoryUsageStore` is for tests and local use. A `UsageStore` has to check and add every charge of one request in one atomic
step.
"""

from __future__ import annotations

import json
import math
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, fields, replace
from typing import Any, Protocol

RATE_LIMITED_PERSON = "rate_limited_person"
RATE_LIMITED_TENANT = "rate_limited_tenant"
MODEL_SPEND_EXHAUSTED = "model_spend_exhausted"


@dataclass(frozen=True)
class UsageLimits:
    """One tenant's limits. The defaults are deliberately low for a pilot on public data; a tenant can be given its own."""

    questions_per_person: int = 20
    questions_per_tenant: int = 100
    question_window_seconds: int = 3_600
    model_calls_per_tenant: int = 500
    model_tokens_per_tenant: int = 2_000_000
    spend_window_seconds: int = 86_400

    def __post_init__(self) -> None:
        for f in fields(self):
            value = getattr(self, f.name)
            if not isinstance(value, int) or isinstance(value, bool) or value < 1:
                raise ValueError(f"usage limit {f.name} must be a positive whole number")


@dataclass(frozen=True)
class Charge:
    """Add `amount` to the count under `key` in the current `window_seconds` window, unless that would take it over `limit`."""

    key: str
    window_seconds: int
    limit: int
    amount: int = 1


class UsageStore(Protocol):
    def try_consume(self, charges: Sequence[Charge], now: float) -> Charge | None:
        """Atomically: if every charge fits, add them all and return None; otherwise add nothing and return the first that does not fit."""
        ...

    def used(self, key: str, window_seconds: int, now: float) -> int:
        """The count under `key` in the current window."""
        ...


class InMemoryUsageStore:
    """Fixed-window counters in this process. Lost on restart; one process only. Deployments use `SqlUsageStore`."""

    def __init__(self) -> None:
        self._counts: dict[tuple[str, int], tuple[int, int]] = {}  # (key, window length) -> (window index, count)
        self._lock = threading.Lock()

    def _current(self, key: str, window_seconds: int, now: float) -> int:
        index = int(now // window_seconds)
        stored = self._counts.get((key, window_seconds))
        return stored[1] if stored is not None and stored[0] == index else 0

    def try_consume(self, charges: Sequence[Charge], now: float) -> Charge | None:
        with self._lock:
            for charge in charges:
                if self._current(charge.key, charge.window_seconds, now) + charge.amount > charge.limit:
                    return charge
            for charge in charges:
                total = self._current(charge.key, charge.window_seconds, now) + charge.amount
                self._counts[(charge.key, charge.window_seconds)] = (int(now // charge.window_seconds), total)
            return None

    def used(self, key: str, window_seconds: int, now: float) -> int:
        with self._lock:
            return self._current(key, window_seconds, now)


class UsageLimitExceeded(Exception):
    """A typed refusal: `code` is stable, `message` is plain words for the person, `retry_after_seconds` is when the window starts again."""

    def __init__(self, code: str, message: str, retry_after_seconds: int) -> None:
        self.code, self.message, self.retry_after_seconds = code, message, retry_after_seconds
        super().__init__(code)


def _wait(seconds: int) -> str:
    if seconds < 60:
        return "under a minute"
    minutes = math.ceil(seconds / 60)
    if minutes < 120:
        return f"{minutes} minute{'s' if minutes != 1 else ''}"
    hours = math.ceil(minutes / 60)
    return f"{hours} hours"


def _questions(n: int) -> str:
    return f"{n} question{'s' if n != 1 else ''}"


def _window(seconds: int) -> str:
    return {3_600: "hour", 86_400: "day"}.get(seconds, f"{_wait(seconds)}")


@dataclass
class UsageLimiter:
    """Checks and counts questions and model calls against each tenant's `UsageLimits`."""

    store: UsageStore = field(default_factory=InMemoryUsageStore)
    defaults: UsageLimits = field(default_factory=UsageLimits)
    tenants: Mapping[str, UsageLimits] = field(default_factory=dict)
    clock: Callable[[], float] = time.time

    def limits_for(self, tenant_id: str) -> UsageLimits:
        return self.tenants.get(tenant_id, self.defaults)

    def _retry_after(self, window_seconds: int, now: float) -> int:
        return max(1, math.ceil(window_seconds - now % window_seconds))

    def admit_question(self, tenant_id: str, person: str) -> None:
        """Count one question for this person and tenant, or raise `UsageLimitExceeded`. Also refuses when the tenant's model spend for
        the day is used up, so a question that could not reach the model is not started."""
        limits, now = self.limits_for(tenant_id), self.clock()
        spend = self._spend_left(tenant_id, limits, now, calls=1, tokens=1)
        if spend is not None:
            raise spend
        person_key = f"q:p:{tenant_id}:{person}"
        refused = self.store.try_consume(
            (
                Charge(person_key, limits.question_window_seconds, limits.questions_per_person),
                Charge(f"q:t:{tenant_id}", limits.question_window_seconds, limits.questions_per_tenant),
            ),
            now,
        )
        if refused is None:
            return
        wait = self._retry_after(limits.question_window_seconds, now)
        per = _window(limits.question_window_seconds)
        if refused.key == person_key:
            raise UsageLimitExceeded(
                RATE_LIMITED_PERSON,
                f"You have asked {_questions(limits.questions_per_person)} this {per}, the most allowed. Please try again in {_wait(wait)}.",
                wait,
            )
        raise UsageLimitExceeded(
            RATE_LIMITED_TENANT,
            f"Your workspace has reached its limit of {_questions(limits.questions_per_tenant)} this {per}. Please try again in {_wait(wait)}.",
            wait,
        )

    def charge_model_call(self, tenant_id: str, tokens: int) -> None:
        """Count one model call and its estimated tokens against the tenant's spend cap, or raise `UsageLimitExceeded` before the call."""
        limits, now = self.limits_for(tenant_id), self.clock()
        refused = self.store.try_consume(
            (
                Charge(f"m:calls:{tenant_id}", limits.spend_window_seconds, limits.model_calls_per_tenant),
                Charge(f"m:tokens:{tenant_id}", limits.spend_window_seconds, limits.model_tokens_per_tenant, max(1, tokens)),
            ),
            now,
        )
        if refused is not None:
            raise self._spent(limits, now)

    def _spend_left(self, tenant_id: str, limits: UsageLimits, now: float, *, calls: int, tokens: int) -> UsageLimitExceeded | None:
        window = limits.spend_window_seconds
        if (self.store.used(f"m:calls:{tenant_id}", window, now) + calls > limits.model_calls_per_tenant
                or self.store.used(f"m:tokens:{tenant_id}", window, now) + tokens > limits.model_tokens_per_tenant):
            return self._spent(limits, now)
        return None

    def _spent(self, limits: UsageLimits, now: float) -> UsageLimitExceeded:
        wait = self._retry_after(limits.spend_window_seconds, now)
        return UsageLimitExceeded(
            MODEL_SPEND_EXHAUSTED,
            f"Your workspace has used its model allowance for this {_window(limits.spend_window_seconds)}. "
            f"Questions can be asked again in {_wait(wait)}.",
            wait,
        )


def estimate_tokens(prompt: str, max_tokens: int) -> int:
    """An upper-bound estimate of one call's tokens: about four characters per prompt token, plus the reply's cap."""
    return math.ceil(len(prompt) / 4) + max(0, int(max_tokens))


class MeteredModelClient:
    """Wraps a structured-output client: each `complete_json` is charged to the tenant's spend cap before it is sent."""

    def __init__(self, inner: Any, limiter: UsageLimiter, tenant_id: str) -> None:
        self._inner, self._limiter, self._tenant_id = inner, limiter, tenant_id

    def complete_json(self, *, prompt: str, schema: dict, max_tokens: int) -> Any:
        self._limiter.charge_model_call(self._tenant_id, estimate_tokens(prompt, max_tokens))
        return self._inner.complete_json(prompt=prompt, schema=schema, max_tokens=max_tokens)


def metered(client: Any, limiter: UsageLimiter | None, tenant_id: str) -> Any:
    return client if limiter is None else MeteredModelClient(client, limiter, tenant_id)


def limiter_from_settings(raw: str | None, *, store: UsageStore | None = None) -> UsageLimiter:
    """A limiter from `ANALYTICS_USAGE_LIMITS`: empty for the defaults, or JSON
    `{"default": {<UsageLimits field>: n, ...}, "tenants": {"<tenant>": {...}}}`. A tenant's entry starts from the default. Anything
    unknown or not a positive whole number fails start-up rather than running without a limit."""
    config = json.loads(raw) if raw and raw.strip() else {}
    if not isinstance(config, dict) or set(config) - {"default", "tenants"}:
        raise ValueError("ANALYTICS_USAGE_LIMITS must be an object with only 'default' and 'tenants'")
    names = {f.name for f in fields(UsageLimits)}

    def build(base: UsageLimits, entry: Any) -> UsageLimits:
        if not isinstance(entry, dict) or set(entry) - names:
            raise ValueError(f"ANALYTICS_USAGE_LIMITS entries may set only: {', '.join(sorted(names))}")
        return replace(base, **entry)

    defaults = build(UsageLimits(), config.get("default", {}))
    tenants_raw = config.get("tenants", {})
    if not isinstance(tenants_raw, dict):
        raise ValueError("ANALYTICS_USAGE_LIMITS 'tenants' must be an object")
    tenants = {str(t): build(defaults, entry) for t, entry in tenants_raw.items()}
    return UsageLimiter(store=store or InMemoryUsageStore(), defaults=defaults, tenants=tenants)
