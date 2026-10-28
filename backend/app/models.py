from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel


class ErrorDetail(BaseModel):
    code: str
    message: str
    request_id: str
    details: dict[str, Any]


class ErrorEnvelope(BaseModel):
    error: ErrorDetail


class ProjectView(BaseModel):
    id: UUID
    name: str
    created_at: datetime


class JobView(BaseModel):
    id: UUID
    project_id: UUID
    name: str
    created_by: UUID
    version: int
    head_revision_id: UUID | None
    created_at: datetime


class RevisionView(BaseModel):
    id: UUID
    project_id: UUID
    job_id: UUID
    number: int
    spec: dict[str, Any]
    digest: str
    created_by: UUID
    created_at: datetime


class ArtifactView(BaseModel):
    id: UUID
    project_id: UUID
    revision_id: UUID
    filename: str
    media_type: str
    digest: str
    size_bytes: int
    created_by: UUID
    created_at: datetime
