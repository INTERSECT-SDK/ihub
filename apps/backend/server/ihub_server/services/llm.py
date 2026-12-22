"""Service layer for LLM CRUD operations.

Access rules:
    * A server in a project follows that project: viewing needs access to the
      project and modifying needs edit access.
    * A global server (no project) is visible to every user, but only its
      creator may modify it. Rows created before owners were recorded have no
      owner and cannot be modified through the API.
"""

from urllib.parse import urlparse
from uuid import UUID

from sqlmodel import Session

from ihub_server.models import LLM, LLMCreate, LLMUpdate
from ihub_server.models.llm_providers import (
    PROVIDER_FIELD_NAMES,
    get_provider,
    sanitize_setting,
    unused_fields,
)
from ihub_server.repositories import llm as llm_repository
from ihub_server.services.errors import BadRequestError, ForbiddenError, NotFoundError
from ihub_server.services.llm_status import LLMStatus, probe_llm_cached
from ihub_server.services.projects import ProjectService


def _require_provider_fields(provider: str, values: dict[str, str | None]) -> None:
    """Raise if ``values`` lacks a field the provider requires.

    Checked here, not in a pydantic validator, so the error never echoes the
    request body (which holds the API key) back to the caller.
    """
    try:
        spec = get_provider(provider)
    except ValueError:
        return  # legacy row with an unknown provider; nothing to check against
    missing = spec.missing_required(values)
    if missing:
        labels = ", ".join(field.label for field in missing)
        msg = f"Missing required fields for {spec.label}: {labels}"
        raise BadRequestError(msg)


def _require_http_url(url: str) -> None:
    parsed = urlparse(sanitize_setting(url))
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        msg = "The URL must start with http:// or https://"
        raise BadRequestError(msg)


def _provider_uses_api_key(provider: str) -> bool:
    try:
        return "api_key" not in unused_fields(provider)
    except ValueError:
        return False


class LLMService:
    def __init__(self, session: Session) -> None:
        self._session = session
        self._projects = ProjectService(session)

    # --- Access control ---

    def _require_view(self, llm: LLM, user_id: UUID) -> None:
        if llm.project_id is not None:
            self._projects.get_project(llm.project_id, user_id)

    def _require_modify(self, llm: LLM, user_id: UUID) -> None:
        if llm.project_id is not None:
            self._projects.require_edit_access(llm.project_id, user_id)
        elif llm.owner_id != user_id:
            msg = "Only the creator can modify a global LLM server."
            raise ForbiddenError(msg)

    # --- Queries ---

    def list_llms(
        self, offset: int, limit: int, user_id: UUID, project_id: UUID | None = None
    ) -> list[LLM]:
        """List global servers plus project servers the user can view.

        With ``project_id``, only that project's servers (the user must be able
        to view it); otherwise those of every project the user can view.
        """
        if project_id is not None:
            self._projects.get_project(project_id, user_id)
            return llm_repository.list_llms(self._session, offset, limit, project_id)
        visible = [project.id for project in self._projects.list_projects(user_id)]
        return llm_repository.list_llms(self._session, offset, limit, None, visible)

    def get_llm(self, llm_id: int) -> LLM:
        """Fetch a server without an access check, for server-side use such as building agents."""
        llm = llm_repository.get_llm(self._session, llm_id)
        if not llm:
            msg = "LLM not found."
            raise NotFoundError(msg)
        return llm

    def get_llm_for_user(self, llm_id: int, user_id: UUID) -> LLM:
        """Return a server the user can view; others look the same as missing ones."""
        llm = self.get_llm(llm_id)
        try:
            self._require_view(llm, user_id)
        except ForbiddenError:
            msg = "LLM not found."
            raise NotFoundError(msg) from None
        return llm

    def get_llm_status(self, llm_id: int, user_id: UUID) -> LLMStatus:
        """Probe a server the user can view."""
        llm = self.get_llm(llm_id)
        self._require_view(llm, user_id)
        return probe_llm_cached(llm)

    # --- Commands ---

    def create_llm(self, llm: LLMCreate, user_id: UUID) -> LLM:
        if llm.project_id is not None:
            self._projects.require_edit_access(llm.project_id, user_id)
        # Drop values for fields the provider does not use so stale form data is not stored.
        unused = {name: None for name in unused_fields(llm.provider)}
        cleaned = llm.model_copy(update=unused)
        _require_http_url(cleaned.url)
        _require_provider_fields(cleaned.provider, cleaned.model_dump())
        return llm_repository.create_llm(self._session, cleaned, owner_id=user_id)

    def update_llm(self, llm_id: int, updates: LLMUpdate, user_id: UUID) -> LLM:
        llm = self.get_llm(llm_id)
        self._require_modify(llm, user_id)

        if "project_id" in updates.model_fields_set and updates.project_id != llm.project_id:
            if updates.project_id is None:
                # Going global exposes the resource to every user, so only its creator may.
                if llm.owner_id != user_id:
                    msg = "Only the creator can make a project LLM server global."
                    raise ForbiddenError(msg)
            else:
                self._projects.require_edit_access(updates.project_id, user_id)

        if updates.provider is not None and updates.provider != llm.provider:
            # Switching provider: clear fields the new provider does not use.
            unused = {name: None for name in unused_fields(updates.provider)}
            updates = updates.model_copy(update=unused)
        if updates.url is not None:
            _require_http_url(updates.url)
        self._require_api_key_reentered(llm, updates)
        merged = {
            name: getattr(llm, name, None) for name in PROVIDER_FIELD_NAMES
        } | updates.model_dump(exclude_unset=True)
        _require_provider_fields(updates.provider or llm.provider, merged)
        return llm_repository.update_llm(self._session, llm, updates)

    @staticmethod
    def _require_api_key_reentered(llm: LLM, updates: LLMUpdate) -> None:
        """Stop a stored key from being sent to a different destination.

        Blank secrets are preserved on edit, so an editor could otherwise point
        the URL at a host they control and have the stored key sent there.
        """
        url_changed = updates.url is not None and sanitize_setting(updates.url) != sanitize_setting(
            llm.url
        )
        provider_changed = updates.provider is not None and updates.provider != llm.provider
        provider = updates.provider or llm.provider
        if (
            (url_changed or provider_changed)
            and llm.api_key
            and _provider_uses_api_key(provider)
            and not (updates.api_key or "").strip()
        ):
            msg = "Enter the API key again when changing the URL or provider."
            raise BadRequestError(msg)

    def delete_llm(self, llm_id: int, user_id: UUID) -> None:
        llm = self.get_llm(llm_id)
        self._require_modify(llm, user_id)
        llm_repository.delete_llm(self._session, llm)
