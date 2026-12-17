"""CRUD endpoints for Agent definitions."""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated
from uuid import UUID  # noqa: TC003

from fastapi import APIRouter, Depends, HTTPException, Query

from ihub_server.api.deps import CurrentUserIdDep, get_agent_service
from ihub_server.models import AgentCreate, AgentPublic, AgentUpdate
from ihub_server.services.errors import ForbiddenError, NotFoundError

if TYPE_CHECKING:
    from ihub_server.services.agents import AgentService

router = APIRouter()

agent_service_dep = Depends(get_agent_service)


@router.get(
    "/",
    tags=["Agents"],
    description=(
        "Get the Agent definitions the caller may access. "
        "When project_id is given, only that project's agents are returned."
    ),
    response_description="List of Agents",
    response_model=list[AgentPublic],
)
def read_agents(
    user_id: CurrentUserIdDep,
    agent_service: AgentService = agent_service_dep,
    offset: int = 0,
    limit: Annotated[int, Query(le=100)] = 100,
    project_id: UUID | None = None,
):
    """
    Query database and return the agents visible to the caller.
    """
    try:
        return agent_service.list_agents_for_user(user_id, offset, limit, project_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ForbiddenError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.get(
    "/{agent_id}",
    tags=["Agents"],
    description="Get a single Agent definition.",
    response_description="The requested Agent.",
    response_model=AgentPublic,
)
def read_agent(
    agent_id: UUID,
    user_id: CurrentUserIdDep,
    agent_service: AgentService = agent_service_dep,
):
    """
    Query database and return one agent by id, if the caller may see it.
    """
    try:
        return agent_service.get_agent_for_user(agent_id, user_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post(
    "/",
    tags=["Agents"],
    description="Add a new Agent definition owned by the caller.",
    response_description="The created Agent.",
    response_model=AgentPublic,
)
def create_agent(
    agent: AgentCreate,
    user_id: CurrentUserIdDep,
    agent_service: AgentService = agent_service_dep,
):
    """
    Add a new Agent to the database. The owner is always the caller.
    """
    try:
        return agent_service.create_agent_for_user(agent, user_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ForbiddenError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.delete(
    "/{agent_id}",
    tags=["Agents"],
    description="Delete an Agent definition.",
)
def delete_agent(
    agent_id: UUID,
    user_id: CurrentUserIdDep,
    agent_service: AgentService = agent_service_dep,
):
    """
    Delete an Agent from the database.
    """
    try:
        agent_service.delete_agent_for_user(agent_id, user_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ForbiddenError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return {"detail": "Agent deleted."}


@router.patch(
    "/{agent_id}",
    tags=["Agents"],
    description="Update an Agent definition.",
    response_description="The updated Agent.",
    response_model=AgentPublic,
)
def update_agent(
    agent_id: UUID,
    agent_update: AgentUpdate,
    user_id: CurrentUserIdDep,
    agent_service: AgentService = agent_service_dep,
):
    """
    Update an Agent in the database.
    """
    try:
        return agent_service.update_agent_for_user(agent_id, agent_update, user_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ForbiddenError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
