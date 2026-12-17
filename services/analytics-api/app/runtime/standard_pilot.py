"""Standard answers for one pilot tenant: the wiring that enforces the security-review bar.

Owner approval `standard_path_pilot_bar` (2026-12-12) answers `docs/design/SECURITY_REVIEW_DECISION_5.md`: standard answers may be
turned on for one pilot tenant once the bar controls exist. Turning a tenant on still needs the owner's go-ahead; nothing here does it,
and `build_pilot_runtime` does not call this module.

`build_pilot_standard` refuses to build the service unless every control below holds, so a wiring that forgets one does not start:

1. Audit: the chain is the durable `SqlAuditChain`. Every standard answer writes one event before it is shown (`StandardAnswerService._audited`).
2. No row-level or purpose entitlements (decision 2): the standard path runs as the tenant, not the person, so the tenant's certified
   contract may have no filter whose value comes from the request or the person, and all of its policies must allow the same purposes.
   A run with any other purpose gets no standard answer.
3. Fix-my-query and list answers stay off (decisions 3 and 4): `fix_query_tenants` is empty and the tenant's data has no `list_answers`.
4. The hostile-question set runs in CI on every prompt or guard change (`.github/workflows/ci-standard-attacks.yml`): not a runtime check.
5. Recursion depth cap of 20 (`MAX_RECURSION_DEPTH` in `app/execution/join_guard.py`): checked here so a later raise is noticed.
6. Rate and spend limits (`usage_limits_both_paths`): a `UsageLimiter` is required.

Also required: the tenant's restricted and confidential columns are hidden at an isolated gateway (`_wiring_fault`), and the data is
public or synthetic (decision 7), which code cannot check: the owner names the tenant and its data. The data lists every key column its
contract names by a dimension (`certified_named_keys`), so a result grouped by such a key is refused (`standard_named_key_grouping`, 2026-12-16).
"""

from __future__ import annotations

import dataclasses
from typing import Any, Callable

from app.connect.sql_store import SqlAuditChain
from app.context.registry_context import certified_named_keys
from app.execution.join_guard import MAX_RECURSION_DEPTH
from app.runtime.standard_answers import StandardAnswerService, TenantData, _wiring_fault, restricted_columns
from app.runtime.usage_limits import UsageLimiter
from packages.platform_contracts.semantic import SemanticRegistryDocument

PILOT_MAX_RECURSION_DEPTH = 20


class PilotBarNotMet(RuntimeError):
    """A bar control is missing: standard answers are not turned on."""


def entitlement_fault(document: SemanticRegistryDocument) -> str | None:
    """Why this contract has row-level or purpose entitlements the standard path cannot apply, or None."""
    contract = document.contract
    row_level = sorted(f.id for f in contract.filters if f.value_source != "literal")
    if row_level:
        return f"the contract has filters set from the request or the person ({', '.join(row_level)}), and standard answers run as the tenant"
    purposes = {frozenset(p.allowed_purposes) for p in contract.policies}
    if not purposes:
        return "the contract has no policy, so it allows no purpose"
    if len(purposes) > 1:
        return "the contract's policies allow different purposes, and standard answers cannot tell which fields a purpose may use"
    return None


def pilot_purposes(document: SemanticRegistryDocument) -> frozenset[str]:
    """The one set of purposes every policy of a contract without purpose entitlements allows."""
    fault = entitlement_fault(document)
    if fault:
        raise PilotBarNotMet(fault)
    return frozenset(document.contract.policies[0].allowed_purposes)


def build_pilot_standard(
    *,
    tenant_id: str,
    document: SemanticRegistryDocument,
    data: TenantData,
    audit: Any,
    usage: UsageLimiter | None,
    client_for: Callable[[str], Any],
    model_version: str | None = None,
) -> StandardAnswerService:
    """The standard-answer service for one pilot tenant, or `PilotBarNotMet` naming the first control that does not hold."""

    def refuse(reason: str) -> PilotBarNotMet:
        return PilotBarNotMet(f"standard answers cannot be turned on for {tenant_id}: {reason}")

    if document.lifecycle != "certified" or document.contract.tenant_id != tenant_id:
        raise refuse("the contract is not the tenant's certified contract")
    if not isinstance(audit, SqlAuditChain):
        raise refuse("the audit chain is not the durable SqlAuditChain")
    if usage is None:
        raise refuse("no rate and spend limits are set")
    if MAX_RECURSION_DEPTH > PILOT_MAX_RECURSION_DEPTH:
        raise refuse(f"the recursion depth cap is {MAX_RECURSION_DEPTH}, above the approved {PILOT_MAX_RECURSION_DEPTH}")
    if (fault := entitlement_fault(document)) is not None:
        raise refuse(fault)
    if data.list_answers is not None:
        raise refuse("list answers must stay off for the pilot")
    if not restricted_columns([document]) <= data.restricted_columns:
        raise refuse("the tenant's data does not list every restricted or confidential column of its contract")
    if not set(certified_named_keys(document)) <= set(data.named_keys):
        raise refuse("the tenant's data does not list every key column its contract names by a dimension")
    if (fault := _wiring_fault(data)) is not None:
        raise refuse(fault)
    pilot = dataclasses.replace(data, purposes=pilot_purposes(document))
    return StandardAnswerService(
        client_for,
        lambda tenant: pilot if tenant == tenant_id else None,
        usage=usage,
        audit=audit,
        fix_query_tenants=frozenset(),
        model_version=model_version,
    )


__all__ = ["PILOT_MAX_RECURSION_DEPTH", "PilotBarNotMet", "build_pilot_standard", "entitlement_fault", "pilot_purposes"]
