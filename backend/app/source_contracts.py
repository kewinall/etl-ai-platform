"""Versioned, project-bound source contracts. Caller holds project authorization."""
from typing import Literal
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app import service
from app.contracts import DomainError, digest
from app.events import emit
from app.source_types import SourceField


class StrictInput(BaseModel):
    model_config = ConfigDict(extra='forbid',strict=True)


class FieldInput(StrictInput):
    name: str = Field(min_length=1,max_length=200)
    type: Literal['STRING','INT64','DECIMAL','BOOLEAN','DATE','DATETIME']
    classification: Literal['PUBLIC','INTERNAL','CONFIDENTIAL','RESTRICTED'] = 'INTERNAL'
    nullable: bool = True
    length: int | None = Field(default=None,ge=1,le=1048576)
    byte_length: int | None = Field(default=None,ge=1,le=1048576)
    precision: int | None = Field(default=None,ge=1,le=38)
    scale: int | None = Field(default=None,ge=0,le=38)
    timezone: str | None = Field(default=None,max_length=100)
    format: str | None = Field(default=None,max_length=32)

    @model_validator(mode='after')
    def validate_semantics(self):
        SourceField(**self.model_dump())
        if self.type!='STRING' and (self.length is not None or self.byte_length is not None):
            raise ValueError('length applies to STRING only')
        if self.type!='DECIMAL' and (self.precision is not None or self.scale is not None):
            raise ValueError('precision/scale applies to DECIMAL only')
        if self.type!='DATETIME' and self.timezone is not None:
            raise ValueError('timezone applies to DATETIME only')
        if self.type=='DATE' and self.format not in (None,'YYYY-MM-DD'):
            raise ValueError('DATE uses YYYY-MM-DD')
        if self.type not in ('DATE','DATETIME') and self.format is not None:
            raise ValueError('format applies to date types only')
        return self


class ContractInput(StrictInput):
    name: str = Field(min_length=1,max_length=200)
    description: str = Field(default='',max_length=4000)
    data_nature: str = Field(min_length=1,max_length=200)
    owner_user_id: str | None = Field(default=None,max_length=36)
    required: bool = True
    format: Literal['CSV','XLSX']
    fields: list[FieldInput] = Field(min_length=1,max_length=16384)
    sheet_name: str | None = Field(default=None,min_length=1,max_length=31)
    header_row: int = Field(default=1,ge=1,le=1048576)
    last_row: int | None = Field(default=None,ge=1,le=1048576)

    @model_validator(mode='after')
    def validate_contract(self):
        if any(not s.strip() or '\x00' in s for s in (self.name,self.data_nature)):
            raise ValueError('source name and data nature are required')
        if '\x00' in self.description or (self.sheet_name is not None and '\x00' in self.sheet_name):
            raise ValueError('NUL is not supported in metadata')
        if self.owner_user_id is not None:
            try:
                if str(UUID(self.owner_user_id))!=self.owner_user_id:
                    raise ValueError('noncanonical owner id')
            except (ValueError,TypeError):
                raise ValueError('owner_user_id must be a canonical UUID') from None
        if self.format == 'XLSX' and self.sheet_name is not None:
            sheet_name = self.sheet_name
            if not sheet_name.strip() or sheet_name.startswith("'") or sheet_name.endswith("'"):
                raise ValueError('XLSX sheet_name must not be blank or begin or end with an apostrophe')
        names=[f.name for f in self.fields]
        if len(set(names))!=len(names):
            raise ValueError('duplicate fields')
        if self.format=='CSV' and (len(names)>1024 or self.sheet_name is not None or self.header_row!=1 or self.last_row is not None):
            raise ValueError('CSV requires header row1, all rows, at most1024 fields')
        if self.last_row is not None and self.last_row<self.header_row:
            raise ValueError('last row precedes header')
        if self.format=='XLSX' and self.last_row is not None and (self.last_row-self.header_row+1)*len(names)>2_000_000:
            raise ValueError('rectangle exceeds cell limit')
        return self


def get_source(conn,project_id,source_id,lock=False):
    row=conn.execute('SELECT * FROM sources WHERE project_id=%s AND id=%s'+(' FOR UPDATE' if lock else ''),
                     (project_id,source_id)).fetchone()
    if not row:
        raise DomainError(404,'SOURCE_NOT_FOUND','找不到此專案來源。')
    return row


def save(conn,actor,project_id,source_id,etag,contract):
    source=get_source(conn,project_id,source_id)
    current_job=service.job(conn,project_id,source['job_id'],lock=True)
    source=get_source(conn,project_id,source_id,lock=True)
    if etag is None:
        raise DomainError(428,'IF_MATCH_REQUIRED','保存來源契約必須附帶版本。')
    if etag!=f'"{source["version"]}"':
        draft=service.save_draft(conn,actor,project_id,source['job_id'],etag,
            {'source_id':str(source_id),'source_contract':contract},'conflict')
        return {'error':{'code':'SOURCE_VERSION_CONFLICT','message':'來源契約已有新版本，草稿已保存。',
                        'details':{'source_id':str(source_id),'current_version':source['version'],'draft_id':str(draft['id'])}}},409
    owner=contract.get('owner_user_id')
    if owner and not conn.execute('''SELECT 1 FROM users u JOIN memberships m ON m.user_id=u.id
        WHERE u.id=%s AND m.project_id=%s AND u.active
        AND 'source_owner'=ANY(u.eligible_roles) AND 'source_owner'=ANY(m.roles)
        FOR SHARE OF u,m''',(owner,project_id)).fetchone():
        raise DomainError(422,'SOURCE_OWNER_INVALID','資料負責人須是此專案有效的資料提供者。')
    row=conn.execute('''INSERT INTO source_revisions(id,project_id,job_id,source_id,number,contract,digest,created_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *''',
        (uuid4(),project_id,source['job_id'],source_id,source['version']+1,Jsonb(contract),digest(contract),actor.id)).fetchone()
    conn.execute('UPDATE sources SET version=version+1,head_revision_id=%s WHERE id=%s',(row['id'],source_id))
    if current_job['head_revision_id']:
        from app.reviews import invalidate_revision
        invalidate_revision(conn,actor,project_id,source['job_id'],current_job['head_revision_id'],{},
                            {'sources':str(row['id'])},reason='SOURCE_CONTRACT_CHANGED')
        # Approved historical items remain inspectable but cannot block a fresh review.
        conn.execute("UPDATE review_items SET status='SUPERSEDED',version=version+1 WHERE project_id=%s AND job_id=%s AND status='APPROVED'",
                     (project_id,source['job_id']))
    emit(conn,actor.id,project_id,'source_contract_saved',row['id'],
         {'source_id':str(source_id),'job_id':str(source['job_id']),'number':row['number'],'digest':row['digest']})
    return row,201


def create(conn,actor,project_id,job_id,contract):
    service.job(conn,project_id,job_id,lock=True)
    source_id=uuid4()
    conn.execute('INSERT INTO sources(id,project_id,job_id,created_by) VALUES (%s,%s,%s,%s)',
                 (source_id,project_id,job_id,actor.id))
    return save(conn,actor,project_id,source_id,'"0"',contract)
