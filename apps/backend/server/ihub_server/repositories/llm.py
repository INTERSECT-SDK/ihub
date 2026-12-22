"""Repository helpers for LLM CRUD operations."""

from collections.abc import Sequence
from typing import cast
from uuid import UUID

from sqlmodel import Session, or_, select

from ihub_server.models import LLM, LLMCreate, LLMUpdate


def list_llms(
    session: Session,
    offset: int,
    limit: int,
    project_id: UUID | None = None,
    visible_project_ids: Sequence[UUID] = (),
) -> list[LLM]:
    """List global servers plus the servers of the given scope.

    With ``project_id``, that project's servers. Without it, the servers of
    every project in ``visible_project_ids``.
    """
    project_ids = [project_id] if project_id is not None else list(visible_project_ids)
    statement = select(LLM).where(
        or_(
            LLM.project_id.is_(None),  # type: ignore[union-attr]
            LLM.project_id.in_(project_ids),  # type: ignore[union-attr]
        )
    )
    return cast(list[LLM], session.exec(statement.offset(offset).limit(limit)).all())


def get_llm(session: Session, llm_id: int) -> LLM | None:
    return session.get(LLM, llm_id)


def create_llm(session: Session, llm: LLMCreate, owner_id: UUID | None = None) -> LLM:
    db_llm = LLM.model_validate(llm, update={"owner_id": owner_id})
    session.add(db_llm)
    session.commit()
    session.refresh(db_llm)
    return db_llm


def update_llm(session: Session, llm: LLM, updates: LLMUpdate) -> LLM:
    llm_data = updates.model_dump(exclude_unset=True)
    llm.sqlmodel_update(llm_data)
    session.add(llm)
    session.commit()
    session.refresh(llm)
    return llm


def delete_llm(session: Session, llm: LLM) -> None:
    session.delete(llm)
    session.commit()
