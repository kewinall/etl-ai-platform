"""Validate a one-shot P4 staging bundle before giving bytes to Hop.

This module uses only the standard library so the trusted host and the
isolated Hop image can apply the same byte and destination checks.
"""
import hashlib
import json
import re
import tarfile
from io import BytesIO
from pathlib import Path
from uuid import UUID
from xml.etree import ElementTree as ET

MAX_SOURCE = 32 * 1024 * 1024
MAX_ARCHIVE = 70 * 1024 * 1024
MAX_HPL = 2 * 1024 * 1024
STAGING_SCHEMA = 'etl_ai_p4_trial'
RUNTIME_STAGING_SCHEMA = 'etl_ai_p4_stage'
ALLOWED_STAGING_SCHEMAS = frozenset({STAGING_SCHEMA, RUNTIME_STAGING_SCHEMA})


def _reject(reason):
    raise ValueError('P4 bundle refused: ' + reason)


def _digest(value):
    encoded = json.dumps(value, sort_keys=True, separators=(',', ':'),
                         ensure_ascii=False, allow_nan=False).encode()
    return hashlib.sha256(encoded).hexdigest()


def _identity(value):
    try:
        result = UUID(value)
    except (TypeError, ValueError, AttributeError):
        _reject('invalid identity')
    if str(result) != value:
        _reject('noncanonical identity')
    return result


def validate_members(members, *, run_id, task_id, epoch,
                     staging_manifest_digest, bound_hpl_sha256,
                     staging_schema=STAGING_SCHEMA):
    """Return checked envelope and members; no file is executed or extracted."""
    if not isinstance(epoch, int) or epoch < 1:
        _reject('invalid epoch')
    if not isinstance(staging_schema, str) or staging_schema not in ALLOWED_STAGING_SCHEMAS:
        _reject('staging schema not fixed')
    run = _identity(run_id)
    _identity(task_id)
    if set(members) not in ({'bundle.json', 'bound.hpl', 'source-01'},
                            {'bundle.json', 'bound.hpl', 'source-01', 'source-02'}):
        _reject('unexpected members')
    if len(members['bundle.json']) > 64 * 1024 or len(members['bound.hpl']) > MAX_HPL:
        _reject('metadata oversized')
    try:
        envelope = json.loads(members['bundle.json'])
    except (UnicodeError, ValueError):
        _reject('invalid metadata')
    if (not isinstance(envelope, dict) or envelope.get('run_id') != run_id
            or envelope.get('task_id') != task_id or envelope.get('epoch') != epoch
            or envelope.get('external_result') != 'UNKNOWN'):
        _reject('task scope mismatch')
    _identity(envelope.get('intent_id'))
    manifest = envelope.get('manifest')
    if not isinstance(manifest, dict):
        _reject('missing manifest')
    expected_table = 'stg_' + run.hex
    if (not isinstance(staging_manifest_digest, str)
            or not isinstance(bound_hpl_sha256, str)
            or not re.fullmatch(r'[0-9a-f]{64}', staging_manifest_digest)
            or not re.fullmatch(r'[0-9a-f]{64}', bound_hpl_sha256)
            or manifest.get('manifest_digest') != staging_manifest_digest
            or manifest.get('bound_hpl_sha256') != bound_hpl_sha256
            or manifest.get('run_id') != run_id
            or manifest.get('staging_connection') != 'p4_staging'
            or manifest.get('staging_schema') != staging_schema
            or manifest.get('staging_table') != expected_table
            or manifest.get('staging_only') is not True
            or manifest.get('final_write_authorized') is not False
            or manifest.get('bound_hpl_sha256') != hashlib.sha256(
                members['bound.hpl']).hexdigest()
            or manifest.get('manifest_digest') != _digest({
                key: value for key, value in manifest.items()
                if key != 'manifest_digest'})):
        _reject('manifest integrity or destination')
    files = envelope.get('source_files')
    bindings = manifest.get('source_bindings')
    if (not isinstance(files, list) or not isinstance(bindings, list)
            or len(files) != len(bindings) or len(files) not in (1, 2)):
        _reject('source scope mismatch')
    for position, (item, binding) in enumerate(zip(files, bindings, strict=True), 1):
        name = f'source-{position:02d}'
        if (not isinstance(item, dict) or not isinstance(binding, dict)
                or item.get('name') != name or not isinstance(item.get('node_id'), str)
                or item.get('source_id') != binding.get('source_id')
                or item.get('sha256') != binding.get('source_sha256')
                or item.get('bytes') != len(members[name])
                or len(members[name]) > MAX_SOURCE
                or item['sha256'] != hashlib.sha256(members[name]).hexdigest()):
            _reject('source integrity')
    if len({item['node_id'] for item in files}) != len(files):
        _reject('duplicate source node')
    hpl = members['bound.hpl']
    if re.search(br'<!\s*(DOCTYPE|ENTITY)', hpl, re.IGNORECASE):
        _reject('unsafe HPL declaration')
    try:
        root = ET.fromstring(hpl)
    except ET.ParseError:
        _reject('invalid HPL')
    outputs = [item for item in root.findall('transform')
               if item.findtext('type') == 'TableOutput']
    if (len(outputs) != 1 or outputs[0].findtext('connection') != 'p4_staging'
            or outputs[0].findtext('schema') != staging_schema
            or outputs[0].findtext('table') != expected_table
            or outputs[0].findtext('truncate') != 'N'
            or outputs[0].findtext('ignore_errors') != 'N'):
        _reject('HPL sink mismatch')
    parameters = {item.findtext('name') for item in
                  root.findall('info/parameters/parameter')}
    expected_parameters = ({'SOURCE_FILE'} if len(files) == 1 else
                           {'LEFT_SOURCE_FILE', 'RIGHT_SOURCE_FILE'})
    if parameters != expected_parameters:
        _reject('source parameter scope')
    return envelope


def read_archive(raw, *, run_id, task_id, epoch,
                 staging_manifest_digest, bound_hpl_sha256,
                 staging_schema=STAGING_SCHEMA):
    """Read only fixed regular tar members, without tar extraction."""
    if not isinstance(raw, bytes) or len(raw) > MAX_ARCHIVE:
        _reject('archive oversized')
    members = {}
    try:
        with tarfile.open(fileobj=BytesIO(raw), mode='r:') as archive:
            for item in archive:
                if (not item.isfile() or item.name in members
                        or item.name not in {'bundle.json', 'bound.hpl',
                                             'source-01', 'source-02'}
                        or item.size > MAX_SOURCE):
                    _reject('unsafe tar member')
                members[item.name] = archive.extractfile(item).read()
    except (tarfile.TarError, OSError, EOFError):
        _reject('malformed archive')
    return validate_members(members, run_id=run_id, task_id=task_id,
                            epoch=epoch,
                            staging_manifest_digest=staging_manifest_digest,
                            bound_hpl_sha256=bound_hpl_sha256,
                            staging_schema=staging_schema), members


def read_directory(path, *, run_id, task_id, epoch,
                   staging_manifest_digest, bound_hpl_sha256,
                   staging_schema=STAGING_SCHEMA):
    """Recheck files inside the isolated worker after host transfer."""
    root = Path(path)
    names = {item.name for item in root.iterdir()}
    if names not in ({'bundle.json', 'bound.hpl', 'source-01'},
                     {'bundle.json', 'bound.hpl', 'source-01', 'source-02'}):
        _reject('unexpected worker files')
    members = {}
    for name in names:
        item = root / name
        if not item.is_file() or item.is_symlink():
            _reject('unsafe worker file')
        ceiling = MAX_HPL if name == 'bound.hpl' else 64 * 1024 if name == 'bundle.json' else MAX_SOURCE
        if item.stat().st_size > ceiling:
            _reject('worker file oversized')
        members[name] = item.read_bytes()
    return validate_members(members, run_id=run_id, task_id=task_id,
                            epoch=epoch,
                            staging_manifest_digest=staging_manifest_digest,
                            bound_hpl_sha256=bound_hpl_sha256,
                            staging_schema=staging_schema)
