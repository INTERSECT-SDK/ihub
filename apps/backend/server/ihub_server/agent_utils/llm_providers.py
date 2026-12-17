"""Build LangChain chat clients for the providers in the LLM registry.

Credentials and endpoints are always passed to the client explicitly. Nothing
here writes to ``os.environ``, which is process-global and would leak one
server's key into another's client.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from langchain_ollama import ChatOllama
from langchain_openai import AzureChatOpenAI, ChatOpenAI
from pydantic import SecretStr

from ihub_server.models.llm_providers import (
    PROVIDER_FIELD_NAMES,
    LLMProvider,
    get_provider,
    sanitize_setting,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from langchain_core.language_models.chat_models import BaseChatModel

    from ihub_server.models import LLM

# ``ChatOpenAI`` rejects an empty key, but many OpenAI-compatible servers
# (vLLM, llama.cpp, LM Studio) do not need one.
NO_API_KEY_PLACEHOLDER = "none"


def _build_ollama(settings: dict[str, str]) -> BaseChatModel:
    return ChatOllama(
        model=settings["model"],
        base_url=settings["url"],
        temperature=0.0,
    )


def _build_azure(settings: dict[str, str]) -> BaseChatModel:
    return AzureChatOpenAI(
        model=settings["model"],
        azure_endpoint=settings["url"],
        azure_deployment=settings["deployment_name"],
        api_version=settings["api_version"],
        api_key=SecretStr(settings["api_key"]),
        temperature=0,
    )


def _build_openai_compatible(settings: dict[str, str]) -> BaseChatModel:
    return ChatOpenAI(
        model=settings["model"],
        base_url=settings["url"],
        api_key=SecretStr(settings["api_key"] or NO_API_KEY_PLACEHOLDER),
        temperature=0,
    )


_BUILDERS: dict[LLMProvider, Callable[[dict[str, str]], BaseChatModel]] = {
    LLMProvider.OLLAMA: _build_ollama,
    LLMProvider.AZURE: _build_azure,
    LLMProvider.OPENAI_COMPATIBLE: _build_openai_compatible,
}


def build_chat_model(llm_config: LLM) -> BaseChatModel:
    """Build the chat client described by a stored LLM row.

    Raises:
        ValueError: If the provider is unsupported or a required field is blank.
    """
    spec = get_provider(llm_config.provider)
    settings = {name: sanitize_setting(getattr(llm_config, name)) for name in PROVIDER_FIELD_NAMES}

    missing = spec.missing_required(settings)
    if missing:
        labels = ", ".join(field.label for field in missing)
        msg = f"Missing {spec.label} setting(s): {labels}"
        raise ValueError(msg)

    return _BUILDERS[spec.id](settings)
