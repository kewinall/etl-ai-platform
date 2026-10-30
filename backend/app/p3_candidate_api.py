"""Project-scoped P3 candidate creation, status and protected download."""
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import Field, model_validator

from app import p3_candidates, service
from app.access import Actor, authorize_data, current_actor
from app.contracts import DomainError
from app.db import connect
from app.source_contracts import StrictInput

router = APIRouter(prefix='/api/projects/{project_id}/jobs/{job_id}/candidates',
                   tags=['P3 candidates'])
Identity = Annotated[Actor, Depends(current_actor)]
Key = Annotated[str | None, Header(alias='Idempotency-Key')]


class CreateCandidate(StrictInput):
    design_revision_id: str = Field(pattern=r'^[0-9a-fA-F-]{36}$')
    environment_id: str = Field(pattern=r'^[0-9a-fA-F-]{36}$')
    business_date: str = Field(pattern=r'^\d{4}-\d{2}-\d{2}$')
    batch_code: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$')

    @model_validator(mode='after')
    def valid_date(self):
        from datetime import date
        date.fromisoformat(self.business_date)
        self.design_revision_id = str(UUID(self.design_revision_id))
        self.environment_id = str(UUID(self.environment_id))
        return self


class CandidateCreated(StrictInput):
    id: UUID
    project_id: UUID
    job_id: UUID
    requirement_revision_id: UUID
    design_revision_id: UUID
    environment_id: UUID
    approval_id: UUID
    approval_fingerprint: str
    design_digest: str
    dataset_digest: str
    plan_digest: str
    manifest_digest: str
    hpl_sha256: str
    execution_ready: bool
    created_at: datetime


class CandidateStatus(StrictInput):
    id: UUID
    project_id: UUID
    job_id: UUID
    design_revision_id: UUID
    environment_id: UUID
    approval_id: UUID
    hpl_sha256: str
    manifest_digest: str
    basis_current: bool
    blocking_reason: str | None
    execution_ready: bool
    created_at: datetime


@router.post('', status_code=201, response_model=CandidateCreated)
def create(project_id: UUID, job_id: UUID, data: CreateCandidate,
           actor: Identity, key: Key = None):
    payload = data.model_dump(mode='json')
    value, status = service.command(
        actor, project_id, key,
        {'operation': 'create_p3_candidate', 'job_id': str(job_id), **payload},
        lambda conn: p3_candidates.create(conn, actor, project_id, job_id, payload),
        roles={'editor', 'project_admin'}, data=True)
    return JSONResponse(jsonable_encoder(value), status_code=status)


@router.get('', response_model=list[CandidateStatus])
def history(project_id: UUID, job_id: UUID, actor: Identity):
    with connect() as conn:
        authorize_data(conn, actor, project_id)
        service.job(conn, project_id, job_id)
        rows = conn.execute('''SELECT c.* FROM generated_candidates c
            JOIN environment_grants g ON g.project_id=c.project_id
              AND g.environment_id=c.environment_id AND g.user_id=%s
            WHERE c.project_id=%s AND c.job_id=%s
              AND g.actions && ARRAY['review','execute']::text[]
            ORDER BY c.created_at DESC,c.id DESC LIMIT 20''',
            (actor.id, project_id, job_id)).fetchall()
        return [p3_candidates.status(conn, row) for row in rows]


@router.get('/{candidate_id}', response_model=CandidateStatus)
def detail(project_id: UUID, job_id: UUID, candidate_id: UUID, actor: Identity):
    with connect() as conn:
        row = p3_candidates.get(conn, actor, project_id, job_id, candidate_id)
        return p3_candidates.status(conn, row)


@router.get('/{candidate_id}/download')
def download(project_id: UUID, job_id: UUID, candidate_id: UUID, actor: Identity):
    with connect() as conn:
        row = p3_candidates.get(conn, actor, project_id, job_id, candidate_id)
        state = p3_candidates.status(conn, row)
        if not row['hpl_bytes']:
            raise DomainError(409, 'CANDIDATE_INTEGRITY', '候選產物 bytes 不可用。')
        return Response(row['hpl_bytes'], media_type='application/xml', headers={
            'Content-Disposition': 'attachment; filename="candidate-unbound.hpl"',
            'ETag': f'"{row["hpl_sha256"]}"',
            'X-Candidate-Basis-Current': 'true' if state['basis_current'] else 'false',
            'X-Execution-Ready': 'false',
        })
