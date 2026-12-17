"""Service layer for Agent CRUD operations with access control and timestamp updates."""

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlmodel import Session

from ihub_server.agent_utils.mcp_tools import parse_mcp_tool_id
from ihub_server.models import Agent, AgentCreate, AgentUpdate
from ihub_server.repositories import agents as agent_repository
from ihub_server.services.errors import ForbiddenError, NotFoundError
from ihub_server.services.llm import LLMService
from ihub_server.services.mcp_servers import MCPServerService
from ihub_server.services.projects import ProjectService


class AgentService:
    """Agent operations. Methods ending in ``_for_user`` enforce per-user access."""

    def __init__(self, session: Session) -> None:
        self._session = session
        self._project_service = ProjectService(session)

    # --- Access-controlled operations (use these from API handlers) ---

    def list_agents_for_user(
        self, user_id: UUID, offset: int, limit: int, project_id: UUID | None = None
    ) -> list[Agent]:
        """List agents the user may see; a given project must be accessible to them."""
        if project_id is not None:
            self._project_service.require_access(project_id, user_id)
        return agent_repository.list_agents_for_user(
            self._session, user_id, offset, limit, project_id
        )

    def get_agent_for_user(self, agent_id: UUID, user_id: UUID) -> Agent:
        """Return the agent, treating agents the user cannot see as not found."""
        agent = agent_repository.get_agent_visible_to_user(self._session, agent_id, user_id)
        if not agent:
            msg = "Agent not found."
            raise NotFoundError(msg)
        return agent

    def create_agent_for_user(self, agent: AgentCreate, user_id: UUID) -> Agent:
        """Create an agent owned by the caller, who needs edit access to its project."""
        if agent.project_id is not None:
            self._project_service.require_edit_access(agent.project_id, user_id)
        self._require_visible_runtime_refs(agent.runtime_config, user_id)
        self._require_usable_resources(agent.model_id, agent.tool_ids, user_id)
        owned = AgentCreate.model_validate({**agent.model_dump(), "owner_id": user_id})
        return agent_repository.create_agent(self._session, owned)

    def update_agent_for_user(self, agent_id: UUID, updates: AgentUpdate, user_id: UUID) -> Agent:
        """Update an agent the caller can modify; ownership cannot be reassigned."""
        agent = self.get_agent_for_user(agent_id, user_id)
        self._require_write_access(agent, user_id)
        update_data = updates.model_dump(exclude_unset=True)
        update_data.pop("owner_id", None)
        if "project_id" in update_data:
            self._require_project_move_allowed(agent, update_data["project_id"], user_id)
        if update_data.get("runtime_config") is not None:
            self._require_visible_runtime_refs(update_data["runtime_config"], user_id)
        self._require_usable_resources(
            update_data.get("model_id"), update_data.get("tool_ids"), user_id
        )
        update_data["updated_at"] = datetime.now(UTC)
        return agent_repository.update_agent(
            self._session, agent, AgentUpdate.model_validate(update_data)
        )

    def delete_agent_for_user(self, agent_id: UUID, user_id: UUID) -> None:
        agent = self.get_agent_for_user(agent_id, user_id)
        self._require_write_access(agent, user_id)
        agent_repository.delete_agent(self._session, agent)

    # --- Unscoped operations (internal callers only) ---

    def get_agent(self, agent_id: UUID) -> Agent:
        agent = agent_repository.get_agent(self._session, agent_id)
        if not agent:
            msg = "Agent not found."
            raise NotFoundError(msg)
        return agent

    def _require_project_move_allowed(
        self, agent: Agent, new_project_id: UUID | None, user_id: UUID
    ) -> None:
        """Moving into a project needs edit access there; detaching is owner-only."""
        if new_project_id == agent.project_id:
            return
        if new_project_id is None:
            if agent.owner_id != user_id:
                msg = "Only the agent owner can detach an agent from its project."
                raise ForbiddenError(msg)
            return
        self._project_service.require_edit_access(new_project_id, user_id)

    def _require_usable_resources(
        self, model_id: int | None, tool_ids: list[str] | None, user_id: UUID
    ) -> None:
        """Require that the LLM and MCP servers an agent uses are visible to the saver.

        Chat runs with the agent's stored LLM key and MCP tokens, so an agent must not
        be able to point at a server its author cannot see. Only values being saved are
        checked, so editing an agent never fails over resources left untouched.
        """
        if model_id is not None:
            LLMService(self._session).get_llm_for_user(model_id, user_id)
        mcp_service = MCPServerService(self._session)
        for tool_id in tool_ids or []:
            mcp_ref = parse_mcp_tool_id(tool_id)
            if mcp_ref is not None:
                mcp_service.get_mcp_server_for_user(mcp_ref[0], user_id)

    def _require_visible_runtime_refs(
        self, runtime_config: dict[str, Any] | None, user_id: UUID
    ) -> None:
        """Require that agents referenced by a supervisor config are visible to the caller.

        The agent factory loads these ids without user scoping at chat time, so they
        are validated when the config is stored.
        """
        if not runtime_config:
            return
        referenced = [
            runtime_config.get("supervisor_agent_id"),
            *(runtime_config.get("participant_agent_ids") or []),
        ]
        for raw_id in referenced:
            if not raw_id:
                continue
            try:
                agent_id = UUID(str(raw_id))
            except ValueError:
                msg = "Agent not found."
                raise NotFoundError(msg) from None
            self.get_agent_for_user(agent_id, user_id)

    def _require_write_access(self, agent: Agent, user_id: UUID) -> None:
        """Allow the agent owner, or anyone with edit access to the agent's project."""
        if agent.owner_id == user_id:
            return
        if agent.project_id is None:
            msg = "Only the agent owner can modify this agent."
            raise ForbiddenError(msg)
        self._project_service.require_edit_access(agent.project_id, user_id)
