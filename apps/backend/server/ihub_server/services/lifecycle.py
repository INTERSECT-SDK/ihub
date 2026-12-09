"""Services for lifecycle message persistence and ingest processing."""

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from intersect_sdk_common.control_plane.messages.lifecycle import LifecycleMessageHeaders
from sqlmodel import Session

from ihub_server.models import LifecycleMessage
from ihub_server.repositories import brokers as broker_repository
from ihub_server.repositories import lifecycle_messages as lifecycle_repository
from ihub_server.repositories import services as service_repository
from ihub_server.services.capabilities import CapabilityService
from ihub_server.services.services import ServiceService
from ihub_server.utils.lifecycle_message import (
    LifecycleMessageIdentity,
    ParsedBrokerMessage,
    extract_lifecycle_identities,
    parse_broker_messages,
)

_log = logging.getLogger("ihub-server")

LIFECYCLE_PARSING_ERROR = "The lifecycle advertisement could not be parsed."
LIFECYCLE_PERSISTENCE_ERROR = "The lifecycle advertisement could not be saved."


class LifecycleMessageService:
    def __init__(self, session: Session) -> None:
        self._session = session

    def list_messages(
        self, broker_id: int | None, offset: int, limit: int
    ) -> list[LifecycleMessage]:
        return lifecycle_repository.list_lifecycle_messages(self._session, broker_id, offset, limit)

    def create_from_parsed(
        self,
        parsed_message: ParsedBrokerMessage,
        *,
        commit: bool = True,
    ):
        if commit:
            return lifecycle_repository.create_lifecycle_message(
                self._session,
                parsed_message,
            )
        return lifecycle_repository.create_lifecycle_message(
            self._session,
            parsed_message,
            commit=False,
        )

    def create_from_message(
        self,
        message_headers: LifecycleMessageHeaders,
        message_payload: dict[str, Any],
        broker_id: int,
    ) -> list[LifecycleMessage]:
        """Persist one lifecycle row per capability in the advertisement."""
        parsed_messages = parse_broker_messages(message_headers, message_payload, broker_id)
        return [self.create_from_parsed(parsed_message) for parsed_message in parsed_messages]


class LifecycleIngestService:
    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self._session_factory = session_factory

    def handle_lifecycle_message(
        self,
        message_headers: LifecycleMessageHeaders,
        message_payload: dict[str, Any],
        broker_id: int,
    ) -> None:
        identities = extract_lifecycle_identities(message_headers, message_payload, broker_id)
        try:
            parsed_messages = parse_broker_messages(message_headers, message_payload, broker_id)
        except Exception:
            self._record_ingest_errors(identities, LIFECYCLE_PARSING_ERROR)
            raise

        if not parsed_messages:
            return

        try:
            with self._session_factory() as session:
                broker = broker_repository.get_broker(session, broker_id)
                if not broker or broker.status != "connected":
                    _log.info(
                        "Skipping lifecycle message for inactive broker. broker_id=%s status=%s",
                        broker_id,
                        getattr(broker, "status", None),
                    )
                    return

                lifecycle_service = LifecycleMessageService(session)
                service_service = ServiceService(session)
                capability_service = CapabilityService(session)

                # Every parsed message shares the advertising service's hierarchy.
                service = service_service.upsert_from_lifecycle(
                    parsed_messages[0],
                    broker_id,
                    commit=False,
                )
                for parsed_message in parsed_messages:
                    lifecycle_service.create_from_parsed(parsed_message, commit=False)
                    if service and service.id:
                        capability_service.upsert_from_lifecycle(
                            parsed_message,
                            service,
                            commit=False,
                        )
                session.commit()
        except Exception:
            self._record_ingest_errors(identities, LIFECYCLE_PERSISTENCE_ERROR)
            raise

    def _record_ingest_errors(
        self,
        identities: list[LifecycleMessageIdentity],
        error_message: str,
    ) -> None:
        if not identities:
            return

        # All identities belong to the same advertisement and share its service.
        advertisement = identities[0]
        received_at = datetime.now(UTC)
        try:
            with self._session_factory() as session:
                service_repository.lock_lifecycle_service(session, advertisement.hierarchy.service)
                for identity in identities:
                    self._record_ingest_error(session, identity, error_message, received_at)
                session.commit()
        except Exception:  # noqa: BLE001
            _log.exception(
                "Failed to record lifecycle ingest health batch. broker_id=%s message_id=%s source=%s",
                advertisement.broker_id,
                advertisement.message_id,
                advertisement.hierarchy,
            )

    def _record_ingest_error(
        self,
        session: Session,
        identity: LifecycleMessageIdentity,
        error_message: str,
        received_at: datetime,
    ) -> None:
        try:
            with session.begin_nested():
                lifecycle_repository.record_ingest_error(
                    session,
                    identity,
                    error_message,
                    received_at,
                )
        except Exception:  # noqa: BLE001
            _log.exception(
                "Failed to record lifecycle ingest health. "
                "broker_id=%s message_id=%s source=%s capability=%s",
                identity.broker_id,
                identity.message_id,
                identity.hierarchy,
                identity.sdk_capability_name,
            )
