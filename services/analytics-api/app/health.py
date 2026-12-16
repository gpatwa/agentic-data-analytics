"""Inputs for /health: what is configured, and whether the context index is ready."""

from app.config import Settings
from app.context import ContextBootstrap


class HealthInputs:
    def __init__(self, config: Settings):
        self.config = config
        self.context_bootstrap = ContextBootstrap(config)

    @property
    def database_configured(self) -> bool:
        return bool(self.config.database_url)

    @property
    def llm_configured(self) -> bool:
        # Azure OpenAI (endpoint + key) or an OpenAI-compatible key: either one means a model is reachable.
        azure = bool(self.config.AZURE_OPENAI_ENDPOINT and self.config.AZURE_OPENAI_API_KEY)
        return azure or bool(self.config.llm_api_key)

    @property
    def context_index_ready(self) -> bool:
        return not self.context_bootstrap.state.configured or self.context_bootstrap.state.ready

    def start(self) -> None:
        self.context_bootstrap.start()

    def close(self) -> None:
        self.context_bootstrap.close()
