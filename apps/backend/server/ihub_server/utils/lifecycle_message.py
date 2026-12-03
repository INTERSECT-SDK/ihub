"""Utility funciton for broker messages"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from dateutil import parser  # type: ignore[import-untyped]

from ihub_server.models.service import Hierarchy

if TYPE_CHECKING:
    from datetime import datetime

    from intersect_sdk_common.control_plane.messages.lifecycle import LifecycleMessageHeaders


@dataclass
class ParsedBrokerMessage:
    message_id: str
    broker_id: int | None
    endpoints_schema: dict[str, Any] = field(init=False)
    created_at: datetime
    hierarchy: Hierarchy
    sdk_capability_name: str = field(init=False)
    endpoint_names: str = field(init=False)

    # Flat accessors so LifecycleMessage.model_validate(parsed_message) keeps working.
    @property
    def organization(self) -> str:
        return self.hierarchy.organization

    @property
    def facility(self) -> str:
        return self.hierarchy.facility

    @property
    def system(self) -> str:
        return self.hierarchy.system

    @property
    def subsystem(self) -> str:
        return self.hierarchy.subsystem

    @property
    def service(self) -> str:
        return self.hierarchy.service


@dataclass(frozen=True)
class LifecycleMessageIdentity:
    """Minimal context needed to attribute an advertisement ingest failure."""

    message_id: str
    broker_id: int
    hierarchy: Hierarchy
    sdk_capability_name: str


def _user_capability_names(capabilities: dict[str, Any]) -> list[str]:
    """Return the advertised capability names, skipping the SDK base capability.

    The INTERSECT SDK always advertises its own core capability first; every
    entry after it is a capability implemented by the service.
    """
    return list(capabilities)[1:]


def extract_lifecycle_identities(
    msg_headers: LifecycleMessageHeaders,
    msg_payload: dict[str, Any],
    broker_id: int,
) -> list[LifecycleMessageIdentity]:
    """Extract one identity per advertised capability without validating endpoints.

    Returns an empty list when the message lacks the context needed to attribute
    an ingest failure to a capability.
    """
    source = getattr(msg_headers, "source", None)
    if not isinstance(source, str):
        return []

    hierarchy_parts = source.split(".")
    if len(hierarchy_parts) != 5 or any(not part for part in hierarchy_parts):
        return []

    if not isinstance(msg_payload, dict):
        return []
    schema = msg_payload.get("schema")
    if not isinstance(schema, dict):
        return []
    capabilities = schema.get("capabilities")
    if not isinstance(capabilities, dict):
        return []

    hierarchy = Hierarchy(
        organization=hierarchy_parts[0],
        facility=hierarchy_parts[1],
        system=hierarchy_parts[2],
        subsystem=hierarchy_parts[3],
        service=hierarchy_parts[4],
    )
    message_id = str(getattr(msg_headers, "message_id", ""))
    return [
        LifecycleMessageIdentity(
            message_id=message_id,
            broker_id=broker_id,
            hierarchy=hierarchy,
            sdk_capability_name=name,
        )
        for name in _user_capability_names(capabilities)
        if isinstance(name, str) and name
    ]


def _capability_endpoints_schema(
    capability: Any,
    components: dict[str, Any] | None,
) -> dict[str, Any]:
    if not isinstance(capability, dict):
        msg = "Lifecycle advertisement capability definition must be an object"
        raise TypeError(msg)

    if not isinstance(capability.get("endpoints"), dict):
        msg = "Lifecycle advertisement capability endpoints must be an object"
        raise TypeError(msg)

    endpoints_schema = deepcopy(capability)
    if components is not None:
        endpoints_schema["components"] = deepcopy(components)
    return endpoints_schema


def parse_broker_messages(
    msg_headers: LifecycleMessageHeaders, msg_payload: dict[str, Any], broker_id: int | None = None
) -> list[ParsedBrokerMessage]:
    """Parse a lifecycle advertisement into one message per service capability.

    Returns an empty list for lifecycle messages that carry no schema. Raises
    when any advertised capability is malformed, so a service's advertisement is
    applied all-or-nothing.
    """
    if not isinstance(msg_payload, dict) or "schema" not in msg_payload:
        # May parse other types of messages in the future.
        return []

    schema = msg_payload["schema"]
    if not isinstance(schema, dict):
        msg = "Lifecycle advertisement schema must be an object"
        raise TypeError(msg)

    capabilities = schema.get("capabilities")
    if not isinstance(capabilities, dict) or len(_user_capability_names(capabilities)) == 0:
        msg = "Lifecycle advertisement capabilities must contain a capability definition"
        raise ValueError(msg)

    components = schema.get("components")
    if components is not None and not isinstance(components, dict):
        msg = "Lifecycle advertisement components must be an object"
        raise TypeError(msg)

    organization, facility, system, subsystem, service = msg_headers.source.split(".")
    hierarchy = Hierarchy(
        organization=organization,
        facility=facility,
        system=system,
        subsystem=subsystem,
        service=service,
    )
    message_id = str(msg_headers.message_id)
    created_at = parser.parse(msg_headers.created_at.isoformat())

    parsed_messages = []
    for name in _user_capability_names(capabilities):
        if not isinstance(name, str) or not name:
            msg = "Lifecycle advertisement capability name must be a non-empty string"
            raise TypeError(msg)
        capability = capabilities[name]
        info = ParsedBrokerMessage(message_id, broker_id, created_at, hierarchy)
        info.endpoints_schema = _capability_endpoints_schema(capability, components)
        info.sdk_capability_name = name
        info.endpoint_names = ", ".join(capability["endpoints"])
        parsed_messages.append(info)
    return parsed_messages
