"""Conversation state must not be shared between users that send the same conversation id."""

from uuid import uuid4

import pytest

from ihub_server.services import chat as chat_module
from ihub_server.services.chat import ChatService

AGENT_ID = uuid4()
CONVERSATION_ID = "chat-shared-id"


@pytest.fixture(autouse=True)
def clear_caches():
    chat_module.graph_cache.clear()
    yield
    chat_module.graph_cache.clear()


def _service(user_id=None) -> ChatService:
    service = ChatService(agent_service=None)
    if user_id is not None:
        service.bind_user(user_id)
    return service


def test_cache_keys_differ_per_user_for_same_conversation_id():
    first, second = _service(uuid4()), _service(uuid4())

    assert first._build_cache_key(AGENT_ID, CONVERSATION_ID, None) != second._build_cache_key(
        AGENT_ID, CONVERSATION_ID, None
    )


def test_unbound_service_keeps_unscoped_cache_key():
    key = _service()._build_cache_key(AGENT_ID, CONVERSATION_ID, None)

    assert key.startswith(f"{AGENT_ID}:{CONVERSATION_ID}:")


def test_clearing_a_conversation_only_clears_the_callers_graphs():
    first_id, second_id = uuid4(), uuid4()
    first, second = _service(first_id), _service(second_id)
    chat_module.graph_cache[first._build_cache_key(AGENT_ID, CONVERSATION_ID, None)] = "first"
    chat_module.graph_cache[second._build_cache_key(AGENT_ID, CONVERSATION_ID, None)] = "second"

    first.clear_conversation(AGENT_ID, CONVERSATION_ID)

    assert list(chat_module.graph_cache.values()) == ["second"]


def test_remote_thread_ids_and_contexts_are_scoped_per_user():
    first, second = _service(uuid4()), _service(uuid4())

    assert first._remote_thread_id(CONVERSATION_ID) != second._remote_thread_id(CONVERSATION_ID)
    assert first._a2a_context_key(1, CONVERSATION_ID) != second._a2a_context_key(1, CONVERSATION_ID)
    assert first._agui_context_key(1, CONVERSATION_ID) != second._agui_context_key(
        1, CONVERSATION_ID
    )
