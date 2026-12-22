"""Service layer for MCP server CRUD operations.

Access rules (the same as for LLM servers):
    * A server in a project follows that project: viewing needs access to the
      project and modifying needs edit access.
    * A global server (no project) is visible to every user, but only its
      creator may modify it. Rows created before owners were recorded have no
      owner and cannot be modified through the API.
"""

from uuid import UUID

from sqlmodel import Session

from ihub_server.models import MCPServer, MCPServerCreate, MCPServerUpdate
from ihub_server.repositories import mcp_servers as mcp_repository
from ihub_server.services.errors import BadRequestError, ForbiddenError, NotFoundError
from ihub_server.services.projects import ProjectService


class MCPServerService:
    def __init__(self, session: Session) -> None:
        self._session = session
        self._projects = ProjectService(session)

    # --- Access control ---

    def _require_view(self, mcp: MCPServer, user_id: UUID) -> None:
        if mcp.project_id is not None:
            self._projects.get_project(mcp.project_id, user_id)

    def _require_modify(self, mcp: MCPServer, user_id: UUID) -> None:
        if mcp.project_id is not None:
            self._projects.require_edit_access(mcp.project_id, user_id)
        elif mcp.owner_id != user_id:
            msg = "Only the creator can modify a global MCP server."
            raise ForbiddenError(msg)

    # --- Queries ---

    def list_mcp_servers(
        self, offset: int, limit: int, user_id: UUID, project_id: UUID | None = None
    ) -> list[MCPServer]:
        """List global servers plus project servers the user can view."""
        if project_id is not None:
            self._projects.get_project(project_id, user_id)
            return mcp_repository.list_mcp_servers(self._session, offset, limit, project_id)
        visible = [project.id for project in self._projects.list_projects(user_id)]
        return mcp_repository.list_mcp_servers(self._session, offset, limit, None, visible)

    def get_mcp_server(self, mcp_id: int) -> MCPServer:
        """Fetch a server without an access check, for server-side use such as chat tools."""
        mcp = mcp_repository.get_mcp_server(self._session, mcp_id)
        if not mcp:
            msg = "MCP server not found"
            raise NotFoundError(msg)
        return mcp

    def get_mcp_server_for_user(self, mcp_id: int, user_id: UUID) -> MCPServer:
        """Return a server the user can view; others look the same as missing ones."""
        mcp = self.get_mcp_server(mcp_id)
        try:
            self._require_view(mcp, user_id)
        except ForbiddenError:
            msg = "MCP server not found"
            raise NotFoundError(msg) from None
        return mcp

    # --- Commands ---

    def create_mcp_server(self, mcp_server: MCPServerCreate, user_id: UUID) -> MCPServer:
        if mcp_server.project_id is not None:
            self._projects.require_edit_access(mcp_server.project_id, user_id)
        return mcp_repository.create_mcp_server(self._session, mcp_server, owner_id=user_id)

    def update_mcp_server(self, mcp_id: int, updates: MCPServerUpdate, user_id: UUID) -> MCPServer:
        mcp = self.get_mcp_server_for_user(mcp_id, user_id)
        self._require_modify(mcp, user_id)

        if "project_id" in updates.model_fields_set and updates.project_id != mcp.project_id:
            if updates.project_id is None:
                # Going global exposes the resource to every user, so only its creator may.
                if mcp.owner_id != user_id:
                    msg = "Only the creator can make a project MCP server global."
                    raise ForbiddenError(msg)
            else:
                self._projects.require_edit_access(updates.project_id, user_id)

        self._require_token_reentered(mcp, updates)
        return mcp_repository.update_mcp_server(self._session, mcp, updates)

    @staticmethod
    def _require_token_reentered(mcp: MCPServer, updates: MCPServerUpdate) -> None:
        """Stop the stored token from being sent to a different destination."""
        url_changed = updates.url is not None and updates.url.strip() != mcp.url.strip()
        if url_changed and mcp.token and not (updates.token or "").strip():
            msg = "Enter the token again when changing the URL."
            raise BadRequestError(msg)

    def delete_mcp_server(self, mcp_id: int, user_id: UUID) -> None:
        mcp = self.get_mcp_server_for_user(mcp_id, user_id)
        self._require_modify(mcp, user_id)
        mcp_repository.delete_mcp_server(self._session, mcp)
