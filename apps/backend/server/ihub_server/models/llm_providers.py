"""Registry describing the LLM providers the server can connect to.

This module is the single source of truth for which providers exist, which
connection fields each one uses and which of those are required. It holds no
client code so models can validate against it without importing LangChain; the
client builders live in ``ihub_server.agent_utils.llm_providers``.
"""

from __future__ import annotations

from enum import StrEnum
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict

if TYPE_CHECKING:
    from collections.abc import Mapping


class LLMProvider(StrEnum):
    """Identifiers persisted in the ``llm.provider`` column."""

    OLLAMA = "ollama"
    AZURE = "azure"
    OPENAI_COMPATIBLE = "openai_compatible"


class ProviderField(BaseModel):
    """A connection field a provider uses."""

    model_config = ConfigDict(frozen=True)

    name: Literal["url", "model", "api_key", "api_version", "deployment_name"]
    label: str
    input_type: Literal["text", "password"] = "text"
    required: bool = False
    hint: str | None = None


class ProviderSpec(BaseModel):
    """Display name and connection fields of one provider."""

    model_config = ConfigDict(frozen=True)

    id: LLMProvider
    label: str
    fields: tuple[ProviderField, ...]

    @property
    def field_names(self) -> frozenset[str]:
        return frozenset(field.name for field in self.fields)

    def missing_required(self, values: Mapping[str, str | None]) -> list[ProviderField]:
        """Return the required fields that are blank in ``values``."""
        return [
            field
            for field in self.fields
            if field.required and not (values.get(field.name) or "").strip()
        ]


_MODEL = ProviderField(name="model", label="Model", required=True)

PROVIDERS: dict[LLMProvider, ProviderSpec] = {
    LLMProvider.OLLAMA: ProviderSpec(
        id=LLMProvider.OLLAMA,
        label="Ollama",
        fields=(
            ProviderField(
                name="url",
                label="URL",
                required=True,
                hint="Ollama server address, e.g. http://localhost:11434",
            ),
            _MODEL,
        ),
    ),
    LLMProvider.AZURE: ProviderSpec(
        id=LLMProvider.AZURE,
        label="Azure OpenAI",
        fields=(
            ProviderField(
                name="url",
                label="Endpoint URL",
                required=True,
                hint="e.g. https://<resource>.openai.azure.com",
            ),
            _MODEL,
            ProviderField(name="api_key", label="API Key", input_type="password", required=True),
            ProviderField(name="api_version", label="API Version", required=True),
            ProviderField(name="deployment_name", label="Deployment Name", required=True),
        ),
    ),
    LLMProvider.OPENAI_COMPATIBLE: ProviderSpec(
        id=LLMProvider.OPENAI_COMPATIBLE,
        label="OpenAI Compatible API",
        fields=(
            ProviderField(
                name="url",
                label="Base URL",
                required=True,
                hint="Full base URL including the version path, e.g. http://host:8000/v1",
            ),
            _MODEL,
            ProviderField(
                name="api_key",
                label="API Key",
                input_type="password",
                hint="Leave blank for servers that do not require a key",
            ),
        ),
    ),
}

PROVIDER_FIELD_NAMES: tuple[str, ...] = (
    "url",
    "model",
    "api_key",
    "api_version",
    "deployment_name",
)

# Optional connection fields that only some providers use. When a server is
# created or switched to a provider, the fields it does not use are cleared.
PROVIDER_SPECIFIC_FIELDS: frozenset[str] = frozenset({"api_key", "api_version", "deployment_name"})


def get_provider(provider: str) -> ProviderSpec:
    """Look up a provider by id.

    Raises:
        ValueError: If the provider is not supported.
    """
    try:
        return PROVIDERS[LLMProvider(provider)]
    except ValueError:
        msg = f"Provider {provider} not supported"
        raise ValueError(msg) from None


def unused_fields(provider: str) -> frozenset[str]:
    """Provider-specific fields that ``provider`` does not use."""
    return PROVIDER_SPECIFIC_FIELDS - get_provider(provider).field_names


def sanitize_setting(value: str | None) -> str:
    """Normalize a persisted setting by removing control characters."""
    if not value:
        return ""

    return str(value).replace("\r", "").replace("\n", "").replace("\t", "").strip()
