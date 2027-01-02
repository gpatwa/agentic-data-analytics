# The API image plus one partner's certified contract. The repository is public, so the contract (the partner's table names and
# definitions) is never committed here: build with the partner's private contract repository as the context, holding contracts/.
ARG BASE
FROM ${BASE}
COPY --chown=appuser:appuser contracts /workspace/partner_registry/contracts
