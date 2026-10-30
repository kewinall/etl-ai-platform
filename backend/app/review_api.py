from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, Field, field_validator

from app import design_reviews, execution_reviews, reviews, service
from app.access import Actor, authorize, current_actor
from app.db import connect

router = APIRouter(prefix='/api/projects/{project_id}')
Identity = Annotated[Actor,Depends(current_actor)]
Key = Annotated[str | None,Header(alias='Idempotency-Key')]
ETag = Annotated[str | None,Header(alias='If-Match')]


class EvidenceInput(BaseModel):
    artifact_id: UUID
    kind: Literal['requirements','design','test_plan','verified_run','quality','fixed_release']


class SubmitInput(BaseModel):
    revision_id: UUID
    environment_id: UUID
    stage: int = Field(ge=2,le=7)
    evidence: list[EvidenceInput] = Field(max_length=20)
    reviewer_id: UUID
    due_at: datetime | None = None
    design_revision_id: UUID | None = None
    candidate_id: UUID | None = None
    evaluation_receipt_id: UUID | None = None
    connection_id: UUID | None = None


class DecisionInput(BaseModel):
    fingerprint: str = Field(pattern='^[0-9a-f]{64}$')


class ReassignInput(BaseModel):
    reviewer_id: UUID
    reason: str = Field(min_length=1,max_length=2000,pattern=r'\S')


class ReturnInput(DecisionInput):
    reason: str = Field(min_length=1,max_length=2000)
    items: list[str] = Field(min_length=1,max_length=50)
    assignee_id: UUID
    due_at: datetime | None = None

    @field_validator('reason','items')
    @classmethod
    def nonblank(cls,value):
        values = value if isinstance(value,list) else [value]
        if any(not item.strip() or len(item)>2000 for item in values):
            raise ValueError('reason/items must be nonblank and bounded')
        return value


@router.post('/jobs/{job_id}/reviews',status_code=201)
def submit(project_id: UUID, job_id: UUID, data: SubmitInput, actor: Identity, key: Key=None):
    optional={'design_revision_id','candidate_id','evaluation_receipt_id','connection_id'}
    omitted={field for field in optional if getattr(data,field) is None}
    execution_context={field:getattr(data,field) for field in
                       ('candidate_id','evaluation_receipt_id','connection_id')}
    return service.control_command(actor,key,{'operation':'submit_review','project_id':str(project_id),'job_id':str(job_id),**data.model_dump(mode='json',exclude=omitted)},
        lambda c: authorize(c,actor,project_id,write=True),
        lambda c: reviews.submit(c,actor,project_id,job_id,data.revision_id,data.environment_id,data.stage,
                                 [e.model_dump() for e in data.evidence],data.reviewer_id,data.due_at,
                                 data.design_revision_id,execution_context))


@router.get('/reviews')
def review_list(project_id: UUID, actor: Identity):
    with connect() as conn:
        authorize(conn,actor,project_id)
        return conn.execute('''SELECT r.*,a.id approval_id,i.reason invalidation_reason,t.reason return_reason,
            t.items return_items,t.assignee_id return_assignee_id,t.due_at return_due_at
            FROM review_items r LEFT JOIN approvals a ON a.review_id=r.id
            LEFT JOIN approval_invalidations i ON i.approval_id=a.id LEFT JOIN review_returns t ON t.review_id=r.id
            WHERE r.project_id=%s ORDER BY r.created_at DESC,r.id LIMIT 100''',(project_id,)).fetchall()


@router.get('/jobs/{job_id}/stages')
def stages(project_id: UUID, job_id: UUID, actor: Identity, environment_id: UUID | None=None):
    with connect() as conn:
        authorize(conn,actor,project_id)
        current = service.job(conn,project_id,job_id)
        rows = conn.execute('SELECT * FROM review_items WHERE project_id=%s AND job_id=%s ORDER BY created_at DESC',
                            (project_id,job_id)).fetchall()
        design_state=design_reviews.context(conn,project_id,job_id,environment_id)
        revision=conn.execute('''SELECT spec FROM revisions WHERE project_id=%s AND job_id=%s AND id=%s''',
                              (project_id,job_id,current['head_revision_id'])).fetchone() if current['head_revision_id'] else None
        requirements_state=reviews.requirements_completeness(revision['spec'] if revision else {})
        return {'revision_id':current['head_revision_id'],'stages':[
            {'stage':f'S{stage}','name':name,
             'ready':stage==1 or (stage==2 and requirements_state['ready']) or (stage==3 and design_state['ready']),
             'blocking_reason':'CAPABILITY_NOT_READY' if stage>=5 else 'EXECUTION_CONTEXT_REQUIRED' if stage==4 else design_state['blocking_reason'] if stage==3 else 'SPEC_INCOMPLETE' if stage==2 and not requirements_state['ready'] else None,
             'reviews':[r for r in rows if r['stage']==stage and r['revision_id']==current['head_revision_id']]}
            for stage,(name,_) in reviews.STAGES.items()]}


@router.get('/jobs/{job_id}/requirements-completeness')
def requirements_completeness(project_id: UUID,job_id: UUID,actor: Identity):
    with connect() as conn:
        authorize(conn,actor,project_id)
        current=service.job(conn,project_id,job_id)
        revision=conn.execute('''SELECT id,digest,spec FROM revisions
            WHERE project_id=%s AND job_id=%s AND id=%s''',
            (project_id,job_id,current['head_revision_id'])).fetchone() if current['head_revision_id'] else None
        return {'revision_id':revision['id'] if revision else None,
                'revision_digest':revision['digest'] if revision else None,
                **reviews.requirements_completeness(revision['spec'] if revision else {})}


@router.post('/reviews/{review_id}/approve')
def approve(project_id: UUID, review_id: UUID, data: DecisionInput, actor: Identity, key: Key=None, etag: ETag=None):
    return service.control_command(actor,key,{'operation':'approve','project_id':str(project_id),'review_id':str(review_id),'etag':etag,**data.model_dump()},
        lambda c: reviews.review_access(c,actor,project_id,review_id),
        lambda c: reviews.approve(c,actor,project_id,review_id,etag,data.fingerprint))


@router.post('/reviews/{review_id}/return')
def return_review(project_id: UUID, review_id: UUID, data: ReturnInput, actor: Identity, key: Key=None, etag: ETag=None):
    return service.control_command(actor,key,{'operation':'return','project_id':str(project_id),'review_id':str(review_id),'etag':etag,**data.model_dump(mode='json')},
        lambda c: reviews.review_access(c,actor,project_id,review_id),
        lambda c: reviews.return_review(c,actor,project_id,review_id,etag,data.fingerprint,data.reason,data.items,data.assignee_id,data.due_at))


@router.post('/reviews/{review_id}/reassign')
def reassign(project_id: UUID, review_id: UUID, data: ReassignInput, actor: Identity, key: Key=None, etag: ETag=None):
    return service.control_command(actor,key,{'operation':'reassign_review','project_id':str(project_id),'review_id':str(review_id),'etag':etag,**data.model_dump(mode='json')},
        lambda c: authorize(c,actor,project_id,roles={'project_admin'}),
        lambda c: reviews.reassign(c,actor,project_id,review_id,etag,data.reviewer_id,data.reason))


@router.get('/jobs/{job_id}/design-review-context')
def design_review_context(project_id: UUID,job_id: UUID,environment_id: UUID,actor: Identity):
    with connect() as conn:
        authorize(conn,actor,project_id)
        return design_reviews.context(conn,project_id,job_id,environment_id)


@router.get('/jobs/{job_id}/execution-review-context')
def execution_review_context(project_id: UUID, job_id: UUID, environment_id: UUID,
                             candidate_id: UUID, evaluation_receipt_id: UUID,
                             connection_id: UUID, actor: Identity):
    with connect() as conn:
        authorize(conn,actor,project_id)
        current=service.job(conn,project_id,job_id)
        return execution_reviews.context(conn,project_id,job_id,
            current['head_revision_id'],environment_id,candidate_id,
            evaluation_receipt_id,connection_id)
