import pytest
from pydantic import ValidationError

from ihub_server.models import LLMCreate, LLMUpdate
from ihub_server.models.llm_providers import PROVIDERS, LLMProvider, get_provider, unused_fields


def test_every_provider_has_a_spec_and_required_url_and_model():
    assert set(PROVIDERS) == set(LLMProvider)
    for spec in PROVIDERS.values():
        required = {field.name for field in spec.fields if field.required}
        assert {"url", "model"} <= required


def test_get_provider_rejects_unknown_provider():
    with pytest.raises(ValueError, match="not supported"):
        get_provider("bogus")


def test_unused_fields_per_provider():
    assert unused_fields("ollama") == {"api_key", "api_version", "deployment_name"}
    assert unused_fields("azure") == set()
    assert unused_fields("openai_compatible") == {"api_version", "deployment_name"}


def test_create_accepts_openai_compatible_without_api_key():
    llm = LLMCreate(url="http://host:8000/v1", provider="openai_compatible", model="m")

    assert llm.api_key is None


def test_create_rejects_unknown_provider():
    with pytest.raises(ValidationError):
        LLMCreate(url="http://x", provider="bogus", model="m")


def test_update_validates_provider_only_when_given():
    assert LLMUpdate().provider is None
    assert LLMUpdate(provider="azure").provider == "azure"
    with pytest.raises(ValidationError):
        LLMUpdate(provider="bogus")


@pytest.mark.parametrize("field", ["provider", "url", "model"])
def test_update_rejects_explicit_null_for_required_columns(field):
    with pytest.raises(ValidationError, match="cannot be null"):
        LLMUpdate(**{field: None})
