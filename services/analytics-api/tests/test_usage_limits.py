"""Pilot bar (`standard_path_pilot_bar`, 2026-12-12): request rate limits per person and per tenant, and a per-tenant model-spend cap, for
every question that calls the model. Going over gives a typed refusal in plain words; a refused question uses up nothing; windows reset."""

from __future__ import annotations

import json

import pytest
from reference_stack.e2e_duckdb import PURPOSE
from tests.test_list_answers import STREAK_SQL, Model, events, tenant, who
from tests.test_list_answers import folder as folder  # noqa: F401, PLC0414 - a module fixture
from tests.test_m7_pilot_wiring import URL, _client, _local_runtime

from app.execution.duckdb_gateway import DuckDBGateway
from app.runtime import list_answers as la
from app.runtime.analyze_service import ServiceError
from app.runtime.standard_answers import StandardAnswerService, TenantData, describe_parquet
from app.runtime.usage_limits import (
    MODEL_SPEND_EXHAUSTED,
    RATE_LIMITED_PERSON,
    RATE_LIMITED_TENANT,
    MeteredModelClient,
    UsageLimiter,
    UsageLimitExceeded,
    UsageLimits,
    estimate_tokens,
    limiter_from_settings,
)

HOUR, DAY = 3_600, 86_400


class Clock:
    def __init__(self, now: float = 10 * DAY) -> None:  # the start of a day and an hour
        self.now = now

    def __call__(self) -> float:
        return self.now


def limiter(clock=None, **limits) -> UsageLimiter:
    return UsageLimiter(defaults=UsageLimits(**limits), clock=clock or Clock())


def refused(call) -> UsageLimitExceeded:
    with pytest.raises(UsageLimitExceeded) as caught:
        call()
    return caught.value


# ---- the limiter ----


def test_the_defaults_are_set_and_conservative():
    d = UsageLimits()
    assert (d.questions_per_person, d.questions_per_tenant, d.question_window_seconds) == (20, 100, HOUR)
    assert (d.model_calls_per_tenant, d.model_tokens_per_tenant, d.spend_window_seconds) == (500, 2_000_000, DAY)
    assert limiter_from_settings("").defaults == d


def test_a_person_over_their_limit_is_refused_in_plain_words_and_a_colleague_is_not():
    usage = limiter(questions_per_person=2, questions_per_tenant=10)
    usage.admit_question("t1", "ana")
    usage.admit_question("t1", "ana")
    over = refused(lambda: usage.admit_question("t1", "ana"))
    assert over.code == RATE_LIMITED_PERSON and over.retry_after_seconds == HOUR
    assert over.message == "You have asked 2 questions this hour, the most allowed. Please try again in 60 minutes."
    usage.admit_question("t1", "ben")  # the person limit is per person


def test_a_tenant_over_its_limit_refuses_everyone_in_it_and_no_other_tenant():
    usage = limiter(questions_per_person=5, questions_per_tenant=3)
    for person in ("ana", "ben", "cy"):
        usage.admit_question("t1", person)
    over = refused(lambda: usage.admit_question("t1", "dee"))
    assert over.code == RATE_LIMITED_TENANT and "Your workspace has reached its limit of 3 questions this hour" in over.message
    usage.admit_question("t2", "dee")  # another tenant has its own count


def test_a_refused_question_uses_up_nothing():
    usage = limiter(questions_per_person=1, questions_per_tenant=2)
    usage.admit_question("t1", "ana")
    for _ in range(5):
        refused(lambda: usage.admit_question("t1", "ana"))
    usage.admit_question("t1", "ben")  # ana's refused tries did not take the tenant's second slot
    assert refused(lambda: usage.admit_question("t1", "cy")).code == RATE_LIMITED_TENANT


def test_the_question_limit_resets_when_its_window_ends():
    clock = Clock()
    usage = limiter(clock, questions_per_person=1)
    usage.admit_question("t1", "ana")
    clock.now += HOUR - 1
    over = refused(lambda: usage.admit_question("t1", "ana"))
    assert over.retry_after_seconds == 1 and "under a minute" in over.message
    clock.now += 1
    usage.admit_question("t1", "ana")


def test_the_spend_cap_counts_model_calls_and_resets_the_next_day():
    clock = Clock()
    usage = limiter(clock, model_calls_per_tenant=2)
    usage.charge_model_call("t1", 100)
    usage.charge_model_call("t1", 100)
    over = refused(lambda: usage.charge_model_call("t1", 100))
    assert over.code == MODEL_SPEND_EXHAUSTED and over.message.startswith("Your workspace has used its model allowance for this day.")
    assert refused(lambda: usage.admit_question("t1", "ana")).code == MODEL_SPEND_EXHAUSTED  # no question starts once the day's spend is gone
    usage.charge_model_call("t2", 100)  # per tenant
    clock.now += DAY
    usage.charge_model_call("t1", 100)


def test_the_spend_cap_counts_estimated_tokens_too():
    usage = limiter(model_tokens_per_tenant=1_000)
    usage.charge_model_call("t1", 600)
    assert refused(lambda: usage.charge_model_call("t1", 600)).code == MODEL_SPEND_EXHAUSTED
    usage.charge_model_call("t1", 400)  # the refused call took nothing
    assert estimate_tokens("x" * 400, 1_200) == 1_300


def test_a_metered_client_never_calls_the_model_over_the_cap():
    usage, calls = limiter(model_calls_per_tenant=1), []

    class Inner:
        def complete_json(self, **kwargs):
            calls.append(kwargs)
            return {}

    client = MeteredModelClient(Inner(), usage, "t1")
    client.complete_json(prompt="p", schema={}, max_tokens=10)
    refused(lambda: client.complete_json(prompt="p", schema={}, max_tokens=10))
    assert len(calls) == 1


def test_limits_are_configurable_per_tenant_and_bad_settings_fail_start_up():
    raw = json.dumps({"default": {"questions_per_person": 5}, "tenants": {"pilot": {"questions_per_tenant": 7}}})
    usage = limiter_from_settings(raw)
    assert usage.limits_for("pilot").questions_per_person == 5 and usage.limits_for("pilot").questions_per_tenant == 7
    assert usage.limits_for("other") == UsageLimits(questions_per_person=5)
    for bad in ('{"default": {"questions_per_person": 0}}', '{"default": {"questions_per_person": true}}', '{"default": {"unknown": 1}}',
                '{"off": true}', '{"tenants": {"t": {"questions_per_person": -1}}}', '{"tenants": []}', "[]"):
        with pytest.raises(ValueError):
            limiter_from_settings(bad)


# ---- the standard path ----


class Writer:
    def __init__(self) -> None:
        self.calls = 0

    def complete_json(self, *, prompt, schema, max_tokens):
        self.calls += 1
        return {"cannot_answer": True, "reason": "scripted"}


def sessions(folder) -> TenantData:
    path = folder / "lesson_sessions.parquet"
    return TenantData(gateway=DuckDBGateway({"lesson_sessions": path}, allowed_root=folder, isolated=True),
                      tables=describe_parquet({"lesson_sessions": path}))


def test_a_standard_answer_over_the_spend_cap_says_why_and_never_calls_the_model(folder):  # noqa: F811
    writer, usage = Writer(), limiter(model_calls_per_tenant=1)
    usage.charge_model_call("t1", 1)
    service = StandardAnswerService(lambda _rid: writer, lambda _t: None, usage=usage)
    record = service._write_and_run("t:1", "q", sessions(folder), [], tenant_id="t1")
    assert record.status == "failed" and record.reason.startswith("Your workspace has used its model allowance") and writer.calls == 0


def test_fix_my_query_counts_as_a_question_for_the_person(folder):  # noqa: F811
    usage = limiter(questions_per_person=1)
    service = StandardAnswerService(lambda _rid: Writer(), lambda _t: sessions(folder), usage=usage, fix_query_tenants=frozenset({"*"}))
    assert service.fix_query("t1", "q", "SELECT count(*) AS n FROM lesson_sessions", person="ana").status == "answered"
    assert refused(lambda: service.fix_query("t1", "q", "SELECT 1 AS n", person="ana")).code == RATE_LIMITED_PERSON


def test_a_list_request_over_the_limit_is_a_429_that_is_audited_and_asks_no_model(folder):  # noqa: F811
    data_, model, usage = tenant(folder), Model(STREAK_SQL), limiter(questions_per_person=1)
    standard = StandardAnswerService(lambda _rid: model, lambda _t: data_, usage=usage)
    assert la.answer_list(standard, who(), purpose=PURPOSE, question="Who?").status == "answered"
    asked = len(model.prompts)
    with pytest.raises(ServiceError) as caught:
        la.answer_list(standard, who(), purpose=PURPOSE, question="Who?")
    assert (caught.value.status, caught.value.code) == (429, RATE_LIMITED_PERSON) and "Please try again" in caught.value.detail
    assert len(model.prompts) == asked and events(data_)[-1].payload["status"] == "denied"


# ---- end to end through the API ----


def _ask(client, stack, user, key, text="Show monthly revenue"):
    headers = {"Authorization": f"Bearer {stack.token(user)}", "Idempotency-Key": key}
    return client.post(f"{URL}/analyze", json={"request_text": text, "purpose": "analytics"}, headers=headers)


def test_the_api_refuses_a_question_over_the_person_limit_with_a_429_plain_words_and_retry_after(tmp_path):
    runtime, stack = _local_runtime(tmp_path, usage=limiter(questions_per_person=1))
    client = _client(runtime, stack.verifier())
    assert _ask(client, stack, "requester", "limit-key-000001").status_code == 200
    assert _ask(client, stack, "requester", "limit-key-000001").status_code == 200  # replaying the same question is not a new one
    over = _ask(client, stack, "requester", "limit-key-000002")
    assert over.status_code == 429 and over.headers["Retry-After"] == str(HOUR)
    assert over.json()["detail"] == {"code": RATE_LIMITED_PERSON,
                                     "detail": "You have asked 1 question this hour, the most allowed. Please try again in 60 minutes."}
    assert _ask(client, stack, "colleague", "limit-key-000003").status_code == 200


def test_a_question_whose_model_call_would_pass_the_spend_cap_fails_with_plain_words(tmp_path):
    # Starting the question needs one token of allowance; the intent step's estimate is far more, so the call is refused before it is sent.
    runtime, stack = _local_runtime(tmp_path, usage=limiter(model_tokens_per_tenant=10))
    body = _ask(_client(runtime, stack.verifier()), stack, "requester", "spend-key-000001").json()
    out = body["outcome"]
    assert body["state"] == "terminal" and out["outcome"] == "failed" and out["error_code"] == "planner_unavailable"
    assert out["message"].startswith("Your workspace has used its model allowance")


def test_the_runtime_shares_its_limiter_with_the_standard_service(tmp_path):
    usage, standard = limiter(), StandardAnswerService(lambda _rid: Writer(), lambda _t: None)
    runtime, _ = _local_runtime(tmp_path, usage=usage, standard=standard)
    assert standard.usage is usage and runtime.service().usage is usage
