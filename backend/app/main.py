import hashlib
from typing import Annotated, Any
from uuid import UUID, uuid4

import psycopg
from fastapi import Depends, FastAPI, Header, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException

from app import service
from app.access import Actor, authorize, current_actor
from app.active_source_api import router as active_source_router
from app.ai_proposal_api import router as ai_proposal_router
from app.auth_api import router as auth_router
from app.contracts import DomainError, domain_error
from app.db import connect
from app.design_api import router as design_router
from app.design_intent_api import router as design_intent_router
from app.evaluation_api import router as evaluation_router
from app.execution_run_api import router as execution_run_router
from app.models import ArtifactView, ErrorEnvelope, JobView, ProjectView, RevisionView
from app.p3_candidate_api import router as p3_candidate_router
from app.p4_connection_api import router as p4_connection_router
from app.parser_api import router as parser_router
from app.queue_api import router as queue_router
from app.review_api import router as review_router
from app.revision_api import router as revision_router
from app.source_api import router as source_router
from app.source_confirmation_api import router as source_confirmation_router
from app.source_intake_api import router as source_intake_router
from app.testset_api import router as testset_router
from app.todos import router as todo_router
from app.upload_api import router as upload_router

app = FastAPI(title="ETL AI Platform", version="0.1.0", responses={
    status: {"model": ErrorEnvelope} for status in (401, 403, 404, 409, 422, 428, 429)
})
app.add_exception_handler(DomainError, domain_error)
app.include_router(auth_router)
app.include_router(active_source_router)
app.include_router(ai_proposal_router)
app.include_router(design_router)
app.include_router(design_intent_router)
app.include_router(evaluation_router)
app.include_router(execution_run_router)
app.include_router(testset_router)
app.include_router(revision_router)
app.include_router(queue_router)
app.include_router(review_router)
app.include_router(todo_router)
app.include_router(source_router)
app.include_router(source_confirmation_router)
app.include_router(source_intake_router)
app.include_router(upload_router)
app.include_router(parser_router)
app.include_router(p3_candidate_router)
app.include_router(p4_connection_router)
Identity = Annotated[Actor, Depends(current_actor)]
Key = Annotated[str | None, Header(alias="Idempotency-Key")]


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    return domain_error(request, DomainError(exc.status_code, "HTTP_ERROR", str(exc.detail)))


@app.exception_handler(Exception)
async def internal_error(request: Request, exc: Exception):
    return domain_error(request, DomainError(500, "INTERNAL_ERROR", "處理失敗，請保留 request_id。"))


@app.middleware("http")
async def request_context(request: Request, call_next):
    request.state.request_id = str(uuid4())
    response = await call_next(request)
    response.headers["X-Request-ID"] = request.state.request_id
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, exc: RequestValidationError):
    return domain_error(request, DomainError(422, "VALIDATION_ERROR", "輸入格式不正確。",
        fields=[{"location": list(e["loc"]), "type": e["type"]} for e in exc.errors()]))


class JobInput(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class RevisionInput(BaseModel):
    spec: dict[str, Any]


class ArtifactInput(BaseModel):
    revision_id: UUID
    filename: str = Field(min_length=1, max_length=200, pattern=r"^[\w .-]+$")
    content: str = Field(max_length=1048576)


def result(value):
    body, status = value
    return JSONResponse(status_code=status, content=jsonable_encoder(body))


@app.get("/api/health/live", tags=["health"])
def liveness() -> dict[str, str]:
    return {"status": "ok"}


@app.get('/api/health/ready',tags=['health'])
def readiness():
    from app.ops_contract import readiness as check
    try:
        return check()
    except (OSError, RuntimeError, KeyError, psycopg.Error):
        raise DomainError(503,'NOT_READY','平台尚未就緒。') from None


@app.get("/api/projects", response_model=list[ProjectView])
def projects(actor: Identity):
    with connect() as conn:
        return conn.execute("""SELECT p.* FROM projects p JOIN memberships m ON p.id=m.project_id
            JOIN users u ON u.id=m.user_id WHERE u.id=%s AND u.active AND m.roles && u.eligible_roles ORDER BY p.name LIMIT 100""",
            (actor.id,)).fetchall()


@app.get("/api/projects/{project_id}/jobs", response_model=list[JobView])
def jobs(project_id: UUID, actor: Identity):
    with connect() as conn:
        authorize(conn, actor, project_id)
        return conn.execute("SELECT * FROM jobs WHERE project_id=%s ORDER BY created_at LIMIT 100",
                            (project_id,)).fetchall()


@app.post("/api/projects/{project_id}/jobs", status_code=201, response_model=JobView)
def new_job(project_id: UUID, data: JobInput, actor: Identity, key: Key = None):
    return result(service.command(actor, project_id, key,
        {"operation": "create_job", **data.model_dump()},
        lambda conn: service.create_job(conn, actor, project_id, data.name)))


@app.get("/api/projects/{project_id}/jobs/{job_id}", response_model=JobView)
def get_job(project_id: UUID, job_id: UUID, actor: Identity, response: Response):
    with connect() as conn:
        authorize(conn, actor, project_id)
        row = service.job(conn, project_id, job_id)
        response.headers["ETag"] = f'"{row["version"]}"'
        return row


@app.post("/api/projects/{project_id}/jobs/{job_id}/revisions",
          status_code=201, response_model=RevisionView)
def save_revision(project_id: UUID, job_id: UUID, data: RevisionInput, actor: Identity,
                  key: Key = None, if_match: Annotated[str | None, Header()] = None):
    return result(service.command(actor, project_id, key,
        {"operation": "save_revision", "job_id": str(job_id), "if_match": if_match,
         **data.model_dump()},
        lambda conn: service.save_revision(conn, actor, project_id, job_id, if_match, data.spec)))


@app.get("/api/projects/{project_id}/jobs/{job_id}/revisions", response_model=list[RevisionView])
def revisions(project_id: UUID, job_id: UUID, actor: Identity):
    with connect() as conn:
        authorize(conn, actor, project_id)
        service.job(conn, project_id, job_id)
        return conn.execute("""SELECT * FROM revisions WHERE project_id=%s AND job_id=%s
            ORDER BY number DESC LIMIT 100""", (project_id, job_id)).fetchall()


@app.post("/api/projects/{project_id}/artifacts", status_code=201, response_model=ArtifactView)
def artifact(project_id: UUID, data: ArtifactInput, actor: Identity, key: Key = None):
    return result(service.command(actor, project_id, key,
        {"operation": "create_artifact", **data.model_dump(mode="json")},
        lambda conn: service.create_artifact(conn, actor, project_id,
            data.revision_id, data.filename, data.content)))


@app.get('/api/projects/{project_id}/artifacts', response_model=list[ArtifactView])
def artifacts(project_id: UUID, revision_id: UUID, actor: Identity):
    with connect() as conn:
        authorize(conn,actor,project_id)
        return conn.execute('SELECT * FROM artifacts WHERE project_id=%s AND revision_id=%s ORDER BY created_at DESC LIMIT 100',
                            (project_id,revision_id)).fetchall()


@app.get("/api/projects/{project_id}/artifacts/{artifact_id}/download")
def download(project_id: UUID, artifact_id: UUID, actor: Identity):
    with connect() as conn:
        authorize(conn, actor, project_id)
        row = conn.execute("SELECT * FROM artifacts WHERE project_id=%s AND id=%s",
                           (project_id, artifact_id)).fetchone()
        if not row:
            raise DomainError(404, "ARTIFACT_NOT_FOUND", "找不到成果。")
        try:
            raw = service.artifact_path(project_id, artifact_id).read_bytes()
        except FileNotFoundError:
            raise DomainError(409, "ARTIFACT_UNAVAILABLE", "成果檔案待復原核對。")
        if hashlib.sha256(raw).hexdigest() != row["digest"]:
            raise DomainError(409, "ARTIFACT_INTEGRITY", "成果完整性檢查失敗。")
        return Response(raw, media_type=row["media_type"], headers={
            "Content-Disposition": 'attachment; filename="artifact.txt"',
            "ETag": f'"{row["digest"]}"'})
