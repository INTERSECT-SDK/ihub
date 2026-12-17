import os
from types import SimpleNamespace

import pytest
from langchain_ollama import ChatOllama
from langchain_openai import AzureChatOpenAI, ChatOpenAI

from ihub_server.agent_utils.llm_providers import NO_API_KEY_PLACEHOLDER, build_chat_model


def _config(**overrides):
    values = {
        "provider": "ollama",
        "url": "http://localhost:11434",
        "model": "llama3",
        "api_key": None,
        "api_version": None,
        "deployment_name": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_build_ollama():
    client = build_chat_model(_config())

    assert isinstance(client, ChatOllama)
    assert client.model == "llama3"
    assert client.base_url == "http://localhost:11434"


def test_build_openai_compatible_passes_url_and_key_explicitly():
    client = build_chat_model(
        _config(provider="openai_compatible", url="http://host:8000/v1\n", api_key=" secret ")
    )

    assert isinstance(client, ChatOpenAI)
    assert client.openai_api_base == "http://host:8000/v1"
    assert client.openai_api_key.get_secret_value() == "secret"


def test_build_openai_compatible_uses_placeholder_without_key():
    client = build_chat_model(_config(provider="openai_compatible", url="http://host:8000/v1"))

    assert client.openai_api_key.get_secret_value() == NO_API_KEY_PLACEHOLDER


def test_build_azure_does_not_touch_environment(monkeypatch):
    for name in ("AZURE_OPENAI_API_KEY", "AZURE_OPENAI_ENDPOINT", "OPENAI_API_VERSION"):
        monkeypatch.delenv(name, raising=False)

    client = build_chat_model(
        _config(
            provider="azure",
            url="https://res.openai.azure.com",
            model="gpt-4o",
            api_key="k",
            api_version="2024-06-01",
            deployment_name="dep",
        )
    )

    assert isinstance(client, AzureChatOpenAI)
    assert client.deployment_name == "dep"
    assert "AZURE_OPENAI_API_KEY" not in os.environ
    assert "AZURE_OPENAI_ENDPOINT" not in os.environ
    assert "OPENAI_API_VERSION" not in os.environ


def test_build_rejects_unsupported_provider():
    with pytest.raises(ValueError, match="not supported"):
        build_chat_model(_config(provider="bogus"))


def test_build_rejects_missing_required_setting():
    with pytest.raises(ValueError, match="API Key"):
        build_chat_model(
            _config(provider="azure", api_version="v", deployment_name="d", url="https://x")
        )
