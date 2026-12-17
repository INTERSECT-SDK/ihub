"""Repository helpers for Agent CRUD operations."""

from typing import Any, cast
from uuid import UUID

from sqlmodel import Session, and_, or_, select

from ihub_server.models import Agent, AgentCreate, AgentUpdate
from ihub_server.models.agent import AgentVisibility
from ihub_server.repositories.projects import accessible_project_ids


def _visible_to_user(user_id: UUID) -> Any:
    """Build the filter for agents a user may see.

    * Global agents (no project) are visible to everyone when public, and to their
      owner otherwise.
    * Agents in a project the user can access are visible unless they are private to
      another owner (access is lost with the project).
    """
    return or_(
        and_(
            Agent.project_id.is_(None),  # type: ignore[union-attr]
            or_(Agent.visibility == AgentVisibility.PUBLIC, Agent.owner_id == user_id),
        ),
        and_(
            Agent.project_id.in_(accessible_project_ids(user_id)),  # type: ignore[union-attr]
            or_(Agent.visibility != AgentVisibility.PRIVATE, Agent.owner_id == user_id),
        ),
    )


def list_agents_for_user(
    session: Session,
    user_id: UUID,
    offset: int,
    limit: int,
    project_id: UUID | None = None,
) -> list[Agent]:
    """List agents visible to the user.

    With ``project_id``, that project's agents plus public global agents, which
    appear in every project.
    """
    statement = select(Agent).where(_visible_to_user(user_id))
    if project_id is not None:
        statement = statement.where(
            or_(
                Agent.project_id == project_id,
                and_(
                    Agent.project_id.is_(None),  # type: ignore[union-attr]
                    Agent.visibility == AgentVisibility.PUBLIC,
                ),
            )
        )
    return cast(list[Agent], session.exec(statement.offset(offset).limit(limit)).all())


def get_agent_visible_to_user(session: Session, agent_id: UUID, user_id: UUID) -> Agent | None:
    """Return the agent only if the user is allowed to see it."""
    statement = select(Agent).where(Agent.id == agent_id, _visible_to_user(user_id))
    return session.exec(statement).first()


def get_agent(session: Session, agent_id) -> Agent | None:
    return session.get(Agent, agent_id)


def create_agent(session: Session, agent: AgentCreate) -> Agent:
    db_agent = Agent.model_validate(agent)
    session.add(db_agent)
    session.commit()
    session.refresh(db_agent)
    return db_agent


def update_agent(session: Session, agent: Agent, updates: AgentUpdate) -> Agent:
    agent_data = updates.model_dump(exclude_unset=True)
    agent.sqlmodel_update(agent_data)
    session.add(agent)
    session.commit()
    session.refresh(agent)
    return agent


def delete_agent(session: Session, agent: Agent) -> None:
    session.delete(agent)
    session.commit()
