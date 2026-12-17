"""CRUD endpoints for LLM."""

from typing import TYPE_CHECKING, Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from ihub_server.api.deps import CurrentUserIdDep, PrincipalDep, get_llm_service
from ihub_server.models import LLMCreate, LLMPublic, LLMUpdate
from ihub_server.models.llm_providers import PROVIDERS, ProviderSpec
from ihub_server.services.errors import (
    BadRequestError,
    ForbiddenError,
    NotFoundError,
    ServiceError,
)
from ihub_server.services.llm_status import LLMStatus

if TYPE_CHECKING:
    from ihub_server.services.llm import LLMService

router = APIRouter()

llm_service_dep = Depends(get_llm_service)


def _to_http_error(exc: ServiceError) -> HTTPException:
    """Translate a service error into the matching HTTP error."""
    if isinstance(exc, NotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, ForbiddenError):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, BadRequestError):
        return HTTPException(status_code=422, detail=str(exc))
    raise exc


@router.get(
    "/providers",
    tags=["LLM"],
    description="Get the supported LLM providers and the connection fields each uses.",
    response_description="List of LLM providers",
    response_model=list[ProviderSpec],
)
def read_llm_providers(_principal: PrincipalDep):
    """
    Describe the providers an LLM can be configured with.
    """
    return list(PROVIDERS.values())


@router.get(
    "/",
    tags=["LLM"],
    description="Get global LLMs, plus those of the given project.",
    response_description="List of LLMs",
    response_model=list[LLMPublic],
)
def read_llm(
    user_id: CurrentUserIdDep,
    llm_service: "LLMService" = llm_service_dep,
    offset: int = 0,
    limit: Annotated[int, Query(le=100)] = 100,
    project_id: UUID | None = None,
):
    """
    Return the LLMs visible to the user.
    """
    try:
        return llm_service.list_llms(offset, limit, user_id, project_id)
    except ServiceError as exc:
        raise _to_http_error(exc) from exc


@router.post(
    "/",
    tags=["LLM"],
    description="Add a new LLM.",
    response_description="The created LLM.",
    response_model=LLMPublic,
)
def create_llm(
    llm: LLMCreate,
    user_id: CurrentUserIdDep,
    llm_service: "LLMService" = llm_service_dep,
):
    """
    Add a new LLM to the database.
    """
    try:
        return llm_service.create_llm(llm, user_id)
    except ServiceError as exc:
        raise _to_http_error(exc) from exc


@router.get(
    "/{llm_id}/status",
    tags=["LLM"],
    description="Probe an LLM server and report whether it is usable.",
    response_description="Reachability of the LLM server",
    response_model=LLMStatus,
)
def read_llm_status(
    llm_id: int,
    user_id: CurrentUserIdDep,
    llm_service: "LLMService" = llm_service_dep,
):
    """
    Check that the server is reachable, accepts its credentials and lists the model.
    """
    try:
        return llm_service.get_llm_status(llm_id, user_id)
    except ServiceError as exc:
        raise _to_http_error(exc) from exc


@router.delete(
    "/{llm_id}",
    tags=["LLM"],
    description="Delete a LLM.",
)
def delete_llm(
    llm_id: int,
    user_id: CurrentUserIdDep,
    llm_service: "LLMService" = llm_service_dep,
):
    """
    Delete a LLM from the database.
    """
    try:
        llm_service.delete_llm(llm_id, user_id)
    except ServiceError as exc:
        raise _to_http_error(exc) from exc
    return {"detail": "LLM deleted."}


@router.patch(
    "/{llm_id}",
    tags=["LLM"],
    description="Update a LLM.",
    response_description="The updated LLM.",
    response_model=LLMPublic,
)
def update_llm(
    llm_id: int,
    llm_update: LLMUpdate,
    user_id: CurrentUserIdDep,
    llm_service: "LLMService" = llm_service_dep,
):
    """
    Update a LLM in the database.
    """
    try:
        return llm_service.update_llm(llm_id, llm_update, user_id)
    except ServiceError as exc:
        raise _to_http_error(exc) from exc


class ChatFeed(BaseModel):
    """Chat messages to feed to LLM"""

    messages: list[list[str]]  # [[role, message]]
