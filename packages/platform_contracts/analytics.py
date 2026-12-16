"""Public API contracts for the analytics product.

The health response is the only model left here; the v1 query models were retired.
"""

from typing import Literal

from pydantic import BaseModel, Field


class AnalyticsHealthResponse(BaseModel):
    service: Literal["analytics-api"] = "analytics-api"
    status: Literal["ready", "degraded"]
    database_configured: bool
    llm_configured: bool
    context_index_configured: bool = False
    context_index_ready: bool = False
    context_documents_indexed: int = 0
    dashboard_configured: bool = False
    dashboard_ready: bool = False
    context_bootstrap_error: str | None = None
    # Short codes for what keeps status at "degraded"; empty when ready. Additive, so the contract stays v1.
    degraded_reasons: list[str] = Field(default_factory=list)
    contract_version: Literal["v1"] = "v1"
