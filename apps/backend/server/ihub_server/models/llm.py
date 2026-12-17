"""Schemas for a Large Language Model"""

from __future__ import annotations

from uuid import UUID  # noqa: TC003

from pydantic import ValidationInfo, field_validator
from sqlmodel import Field, SQLModel

from .llm_providers import get_provider


class LLMBase(SQLModel):
    """Base LLM model"""

    label: str | None = Field(default=None, index=True)
    url: str
    provider: str
    model: str
    api_version: str | None = Field(default=None)
    deployment_name: str | None = Field(default=None)
    project_id: UUID | None = Field(default=None, foreign_key="project.id", nullable=True)


class LLM(LLMBase, table=True):
    """Private LLM model"""

    id: int | None = Field(default=None, primary_key=True)
    api_key: str | None = Field(default=None)
    # Creator of the row. Only the owner may modify a global (project-less) server.
    owner_id: UUID | None = Field(
        default=None, foreign_key="authorizeduser.id", nullable=True, ondelete="SET NULL"
    )


class LLMPublic(LLMBase):
    """Public LLM model"""

    id: int


class LLMCreate(LLMBase):
    """Create LLM model"""

    api_key: str | None = None

    @field_validator("provider")
    @classmethod
    def _check_provider(cls, provider: str) -> str:
        get_provider(provider)
        return provider


class LLMUpdate(SQLModel):
    """Update LLM model"""

    label: str | None = None
    url: str | None = None
    provider: str | None = None
    model: str | None = None
    api_key: str | None = None
    api_version: str | None = None
    deployment_name: str | None = None
    project_id: UUID | None = None

    @field_validator("provider", "url", "model")
    @classmethod
    def _reject_null(cls, value: str | None, info: ValidationInfo) -> str | None:
        """Required columns cannot be cleared; omit the field to leave it unchanged."""
        if value is None:
            msg = f"{info.field_name} cannot be null"
            raise ValueError(msg)
        if info.field_name == "provider":
            get_provider(value)
        return value
