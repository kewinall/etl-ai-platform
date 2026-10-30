"""Immutable, approved P3 Hop candidates. No runtime binding or dispatch."""
from hashlib import sha256
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from app import (
    active_sources,
    capability_compiler,
    design_versions,
    reviews,
    service,
    uploads,
)
from app.access import authorize_data
from app.contracts import DomainError, digest
from app.design_contract import Design
from app.events import emit
from app.p3_candidate_validator import validate_unbound_append
from app.p3_fixed_drafts import fixed_append_draft

_SOURCE_BYTES_LIMIT = 32 * 1024 * 1024


def _environment_access(conn, actor, project_id, environment_id):
    grant = conn.execute('''SELECT g.actions FROM environment_grants g
        WHERE g.project_id=%s AND g.environment_id=%s AND g.user_id=%s FOR SHARE''',
        (project_id, environment_id, actor.id)).fetchone()
    if not grant or not set(grant['actions']) & {'review', 'execute'}:
        raise DomainError(403, 'ENVIRONMENT_ACCESS_DENIED',
                          '沒有此環境的候選產物存取權限。')


def _approved_context(conn, project_id, job_id, design_id, environment_id,
                      business_date, batch_code):
    current = service.job(conn, project_id, job_id, lock=True)
    design = design_versions.get(conn, project_id, job_id, design_id)
    if (current['head_design_id'] != design['id']
            or current['head_revision_id'] != design['requirement_revision_id']
            or design_versions.binding_status(conn, design)):
        raise DomainError(409, 'CANDIDATE_DESIGN_STALE',
                          '目前設計、需求或來源契約已改變。')
    approved = conn.execute('''SELECT a.id approval_id,a.fingerprint,r.snapshot
        FROM approvals a JOIN review_items r ON r.id=a.review_id
        LEFT JOIN approval_invalidations i ON i.approval_id=a.id
        WHERE a.project_id=%s AND r.project_id=%s AND r.job_id=%s
          AND r.revision_id=%s AND r.environment_id=%s AND r.stage=3
          AND r.status='APPROVED' AND r.snapshot->>'design_revision_id'=%s
          AND i.approval_id IS NULL AND a.fingerprint=r.fingerprint
        ORDER BY a.created_at DESC,a.id DESC LIMIT 1''',
        (project_id, project_id, job_id, current['head_revision_id'],
         environment_id, str(design_id))).fetchone()
    if not approved:
        raise DomainError(409, 'CANDIDATE_S3_APPROVAL_REQUIRED',
                          '目前設計在此環境尚無有效 S3 核准。')
    latest = reviews.snapshot(conn, project_id, job_id, current['head_revision_id'],
                              environment_id, 3, [], design_id)
    if digest(latest) != approved['fingerprint'] or latest != approved['snapshot']:
        raise DomainError(409, 'CANDIDATE_APPROVAL_STALE',
                          'S3 核准依據已改變，請重新審核。')
    contracts = {str(row['source_id']): {
        'revision_id': str(row['source_revision_id']), 'contract': row['contract']}
        for row in conn.execute('''SELECT b.source_id,b.source_revision_id,r.contract
            FROM design_source_bindings b JOIN source_revisions r
              ON r.id=b.source_revision_id AND r.project_id=b.project_id
            WHERE b.project_id=%s AND b.design_revision_id=%s''',
            (project_id, design_id))}
    compiled = capability_compiler.plan(Design.model_validate(design['design']), contracts)
    if (compiled['design_digest'] != design['design_digest']
            or compiled['preview_digest'] != design['preview_digest']):
        raise DomainError(409, 'CANDIDATE_PLAN_CHANGED',
                          '目前設計與固定編譯計畫不一致。')
    readiness = active_sources.readiness(conn, project_id, job_id,
                                         business_date, batch_code)
    if readiness['status'] != 'READY_FOR_MANUAL_START':
        raise DomainError(409, 'CANDIDATE_SOURCES_NOT_READY',
                          '目前批次的來源尚未選用並確認。',
                          source_status=readiness['status'])
    selected = {item['source_id']: item for item in readiness['dataset']['sources']}
    source_nodes = [node for node in compiled['nodes']
                    if node['capability_id'] in {'SOURCE_CSV', 'SOURCE_XLSX'}]
    if (not source_nodes or any(node['parameters']['source_id'] not in selected
                                for node in source_nodes)):
        raise DomainError(409, 'CANDIDATE_SOURCES_NOT_READY',
                          '設計所需的來源未全部選用。')
    return current, design, approved, compiled, readiness, selected, source_nodes


def _source_bytes(conn, project_id, selected, source_nodes):
    raw = {}
    for node in source_nodes:
        source_id = node['parameters']['source_id']
        binding = selected[source_id]
        if (binding['contract_revision_id'] != node['parameters']['contract_revision_id']
                or binding['contract_digest'] != node['parameters']['contract_digest']
                or binding['bytes'] > _SOURCE_BYTES_LIMIT):
            raise DomainError(409, 'CANDIDATE_SOURCE_CHANGED',
                              '來源契約、大小或選用版本不符。', source_id=source_id)
        upload = uploads.get(conn, project_id, UUID(binding['upload_id']))
        if (upload['status'] != 'VALID' or upload['source_id'] != UUID(source_id)
                or upload['original_id'] is None):
            raise DomainError(409, 'CANDIDATE_SOURCE_CHANGED',
                              '來源原檔不再是已驗證版本。', source_id=source_id)
        try:
            content = uploads.path(upload, upload['original_id']).read_bytes()
        except OSError:
            raise DomainError(409, 'CANDIDATE_SOURCE_UNAVAILABLE',
                              '來源原檔無法讀取。', source_id=source_id) from None
        if len(content) != binding['bytes'] or sha256(content).hexdigest() != binding['digest']:
            raise DomainError(409, 'CANDIDATE_SOURCE_INTEGRITY',
                              '來源原檔與選用摘要不符。', source_id=source_id)
        raw[node['id']] = content
    return raw


def _manifest_sources(manifest, source_nodes):
    if 'source_bindings' in manifest:
        return manifest['source_bindings']
    if len(source_nodes) != 1:
        raise DomainError(409, 'CANDIDATE_SOURCE_INTEGRITY', '來源產物摘要不完整。')
    return [manifest]


def create(conn, actor, project_id, job_id, data):
    design_id = UUID(str(data['design_revision_id']))
    environment_id = UUID(str(data['environment_id']))
    _environment_access(conn, actor, project_id, environment_id)
    current, design, approved, compiled, readiness, selected, nodes = _approved_context(
        conn, project_id, job_id, design_id, environment_id,
        data['business_date'], data['batch_code'])
    raw = _source_bytes(conn, project_id, selected, nodes)
    hpl, manifest = fixed_append_draft(compiled, raw)
    validate_unbound_append(hpl, manifest, compiled)
    for node, rendered in zip(nodes, _manifest_sources(manifest, nodes), strict=True):
        chosen = selected[node['parameters']['source_id']]
        if (rendered['source_id'] != node['parameters']['source_id']
                or rendered['contract_revision_id'] != chosen['contract_revision_id']
                or rendered['contract_digest'] != chosen['contract_digest']
                or rendered['source_sha256'] != chosen['digest']):
            raise DomainError(409, 'CANDIDATE_SOURCE_INTEGRITY',
                              '固定範本來源摘要與選用版本不符。')
    candidate_id = uuid4()
    row = conn.execute('''INSERT INTO generated_candidates
        (id,project_id,job_id,requirement_revision_id,design_revision_id,
         environment_id,approval_id,approval_fingerprint,design_digest,
         dataset_digest,dataset_snapshot,plan_digest,manifest,manifest_digest,
         hpl_sha256,hpl_bytes,created_by)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        RETURNING id,project_id,job_id,requirement_revision_id,design_revision_id,
                  environment_id,approval_id,approval_fingerprint,design_digest,
                  dataset_digest,plan_digest,manifest_digest,hpl_sha256,created_at''',
        (candidate_id, project_id, job_id, current['head_revision_id'],
         design_id, environment_id, approved['approval_id'],
         approved['fingerprint'], design['design_digest'],
         readiness['dataset_digest'], Jsonb(readiness['dataset']),
         compiled['plan_digest'], Jsonb(manifest), manifest['manifest_digest'],
         manifest['hpl_sha256'], hpl, actor.id)).fetchone()
    emit(conn, actor.id, project_id, 'candidate_created', candidate_id,
         {'job_id': str(job_id), 'design_revision_id': str(design_id),
          'hpl_sha256': manifest['hpl_sha256'], 'execution_ready': False})
    return {**row, 'execution_ready': False}, 201


def get(conn, actor, project_id, job_id, candidate_id):
    authorize_data(conn, actor, project_id)
    service.job(conn, project_id, job_id)
    row = conn.execute('''SELECT * FROM generated_candidates
        WHERE project_id=%s AND job_id=%s AND id=%s''',
        (project_id, job_id, candidate_id)).fetchone()
    if not row:
        raise DomainError(404, 'CANDIDATE_NOT_FOUND',
                          '找不到此專案作業的候選產物。')
    _environment_access(conn, actor, project_id, row['environment_id'])
    return row


def status(conn, row):
    if (sha256(row['hpl_bytes']).hexdigest() != row['hpl_sha256']
            or digest({k: v for k, v in row['manifest'].items()
                       if k != 'manifest_digest'}) != row['manifest_digest']
            or row['manifest'].get('manifest_digest') != row['manifest_digest']
            or row['manifest'].get('hpl_sha256') != row['hpl_sha256']):
        raise DomainError(409, 'CANDIDATE_INTEGRITY',
                          '候選產物 bytes 或摘要不一致。')
    dataset = row['dataset_snapshot']
    if digest(dataset) != row['dataset_digest']:
        raise DomainError(409, 'CANDIDATE_INTEGRITY',
                          '候選產物來源快照摘要不一致。')
    try:
        _, design, approved, compiled, readiness, _, _ = _approved_context(
            conn, row['project_id'], row['job_id'], row['design_revision_id'],
            row['environment_id'], dataset['business_date'], dataset['batch_code'])
        current = (design['design_digest'] == row['design_digest']
                   and approved['approval_id'] == row['approval_id']
                   and approved['fingerprint'] == row['approval_fingerprint']
                   and compiled['plan_digest'] == row['plan_digest']
                   and readiness['dataset_digest'] == row['dataset_digest'])
        reason = None if current else 'CANDIDATE_BASIS_CHANGED'
        if current:
            validate_unbound_append(row['hpl_bytes'], row['manifest'], compiled)
    except DomainError as error:
        current, reason = False, error.code
    return {'id': row['id'], 'project_id': row['project_id'],
            'job_id': row['job_id'], 'design_revision_id': row['design_revision_id'],
            'environment_id': row['environment_id'],
            'approval_id': row['approval_id'], 'hpl_sha256': row['hpl_sha256'],
            'manifest_digest': row['manifest_digest'],
            'basis_current': current, 'blocking_reason': reason,
            'execution_ready': False, 'created_at': row['created_at']}
