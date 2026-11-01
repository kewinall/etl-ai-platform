"""Bind an approved, byte-identical P3 draft to a single-run staging table.

This module has no database connection, worker grant or public API. A future
runner must prove the consumed intent before handing its output to Hop.
"""
from hashlib import sha256
from io import BytesIO
from uuid import UUID
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

from app.contracts import DomainError, digest
from app.hop_append_template import _CONNECTION, _SCHEMA, _TABLE
from app.p3_candidate_validator import validate_unbound_append
from app.p3_fixed_drafts import fixed_append_draft
from app.source_xlsx import NS, package_check, workbook

STAGING_CONNECTION = 'p4_staging'
STAGING_SCHEMA = 'etl_ai_p4_trial'
RUNTIME_STAGING_SCHEMA = 'etl_ai_p4_stage'
ALLOWED_STAGING_SCHEMAS = frozenset({STAGING_SCHEMA, RUNTIME_STAGING_SCHEMA})
_SOURCE_KINDS = {'SOURCE_CSV', 'SOURCE_XLSX'}


def _xlsx_dimension(source: bytes, sheet_name: str, expected_rows: int):
    """SAX_POI needs an explicit rectangle; CLI exit 0 is insufficient."""
    namespace = '{' + NS + '}'
    reference = None
    row_count = 0
    last_row = 0
    max_column = 0
    root = None
    tail = b''
    try:
        with ZipFile(BytesIO(source)) as archive:
            parts, types = package_check(archive)
            _, sheet, _ = workbook(archive, parts, types, sheet_name)
            parser = ET.XMLPullParser(events=('start', 'end'))
            with archive.open(sheet) as stream:
                while chunk := stream.read(65536):
                    marker = (tail + chunk).upper()
                    if b'<!DOCTYPE' in marker or b'<!ENTITY' in marker:
                        raise DomainError(409, 'P4_XLSX_DIMENSION_INVALID',
                                          'Excel 工作表含未核定的 XML 宣告。')
                    tail = marker[-16:]
                    parser.feed(chunk)
                    for event, element in parser.read_events():
                        if root is None and event == 'start':
                            root = element
                        if event == 'end' and element.tag == namespace + 'dimension':
                            reference = element.get('ref')
                        if event == 'end' and element.tag == namespace + 'row':
                            try:
                                position = int(element.get('r', ''))
                            except (TypeError, ValueError) as error:
                                raise DomainError(409, 'P4_XLSX_DIMENSION_INVALID',
                                                  'Excel 列定位不完整。') from error
                            row_count += 1
                            if position != row_count:
                                raise DomainError(409, 'P4_XLSX_DIMENSION_INVALID',
                                                  'Excel 列定位與來源列數不一致。')
                            last_row = position
                            for cell in element.findall(namespace + 'c'):
                                max_column = max(max_column, _column_index(cell.get('r')))
                            if root is not None:
                                root.clear()
            parser.close()
    except (BadZipFile, KeyError, OSError, ValueError, ET.ParseError) as error:
        raise DomainError(409, 'P4_XLSX_DIMENSION_INVALID',
                          'Excel 來源的工作表結構不完整。') from error
    if not row_count or reference is None or expected_rows < 1 or max_column < 1:
        raise DomainError(409, 'P4_XLSX_DIMENSION_INVALID',
                          'Excel 必須有明確的資料矩形。')
    if (reference != f'A1:{_column_name(max_column)}{last_row}'
            or row_count - 1 != expected_rows):
        raise DomainError(409, 'P4_XLSX_DIMENSION_INVALID',
                          'Excel dimension 與實際來源列數不一致。')


def _column_index(reference: str | None) -> int:
    if not reference:
        raise DomainError(409, 'P4_XLSX_DIMENSION_INVALID',
                          'Excel 欄位定位不完整。')
    name = reference.rstrip('0123456789')
    if not name or len(name) > 3 or not name.isalpha() or not name.isupper():
        raise DomainError(409, 'P4_XLSX_DIMENSION_INVALID',
                          'Excel 欄位定位不完整。')
    result = 0
    for char in name:
        result = result * 26 + ord(char) - 64
    return result


def _column_name(index: int) -> str:
    if not 1 <= index <= 16384:
        raise DomainError(409, 'P4_XLSX_DIMENSION_INVALID',
                          'Excel 欄位超出支援範圍。')
    name = ''
    while index:
        index, remainder = divmod(index - 1, 26)
        name = chr(65 + remainder) + name
    return name


def bind_staging(plan: dict, sources: dict[str, bytes], candidate_hpl: bytes,
                 candidate_manifest: dict, run_id: UUID, *,
                 staging_schema: str = STAGING_SCHEMA):
    """Return a staging-only HPL after rerendering every approved input."""
    if not isinstance(run_id, UUID) or run_id.version not in {1, 4, 7}:
        raise DomainError(422, 'P4_RUN_ID_INVALID', 'Run 識別不正確。')
    if not isinstance(staging_schema, str) or staging_schema not in ALLOWED_STAGING_SCHEMAS:
        raise DomainError(422, 'P4_STAGING_SCHEMA_INVALID',
                          'staging 目的地不在固定範圍。')
    expected_hpl, expected_manifest = fixed_append_draft(plan, sources)
    if candidate_hpl != expected_hpl or candidate_manifest != expected_manifest:
        raise DomainError(409, 'P4_CANDIDATE_INTEGRITY',
                          '候選產物與目前來源、設計或固定範本不一致。')
    validate_unbound_append(candidate_hpl, candidate_manifest, plan)
    nodes = [node for node in plan['nodes']
             if node['capability_id'] in _SOURCE_KINDS]
    bindings = candidate_manifest.get('source_bindings')
    if bindings is None:
        bindings = [candidate_manifest]
    by_source = {item['source_id']: item for item in bindings}
    if len(nodes) != len(bindings) or len(by_source) != len(bindings):
        raise DomainError(409, 'P4_SOURCE_BINDING_INVALID',
                          '來源綁定數量不一致。')
    for node in nodes:
        source_id = node['parameters']['source_id']
        binding = by_source.get(source_id)
        raw = sources[node['id']]
        if not binding or binding['source_sha256'] != sha256(raw).hexdigest():
            raise DomainError(409, 'P4_SOURCE_BINDING_INVALID',
                              '來源原檔摘要不一致。')
        if node['capability_id'] == 'SOURCE_XLSX':
            _xlsx_dimension(raw, node['parameters']['contract']['sheet_name'],
                            binding['source_row_count'])
    stage_table = 'stg_' + run_id.hex
    root = ET.fromstring(candidate_hpl)
    outputs = [item for item in root.findall('transform')
               if item.findtext('type') == 'TableOutput']
    if len(outputs) != 1:
        raise DomainError(409, 'P4_STAGING_SINK_INVALID',
                          '候選產物必須只有一個 staging 輸出。')
    output = outputs[0]
    for name, before, after in (
            ('connection', _CONNECTION, STAGING_CONNECTION),
            ('schema', _SCHEMA, staging_schema),
            ('table', _TABLE, stage_table)):
        item = output.find(name)
        if item is None or item.text != before:
            raise DomainError(409, 'P4_STAGING_SINK_INVALID',
                              '候選產物輸出綁定已改變。')
        item.text = after
    fields = output.findall('fields/field')
    expected_names = [field['name'] for field in plan['target']['spec']['fields']]
    if [field.findtext('stream_name') for field in fields] != expected_names:
        raise DomainError(409, 'P4_STAGING_MAPPING_INVALID',
                          'staging 欄位對應與核准目標不一致。')
    columns = []
    for position, field in enumerate(fields, 1):
        physical = f'c{position:04d}'
        field.find('column_name').text = physical
        columns.append({'position': position, 'stream_name': expected_names[position - 1],
                        'staging_column': physical})
    ET.indent(root)
    bound_hpl = ET.tostring(root, encoding='utf-8', xml_declaration=True)
    body = {'kind': 'P4_STAGING_ONLY', 'run_id': str(run_id),
            'staging_connection': STAGING_CONNECTION,
            'staging_schema': staging_schema, 'staging_table': stage_table,
            'candidate_hpl_sha256': candidate_manifest['hpl_sha256'],
            'candidate_manifest_digest': candidate_manifest['manifest_digest'],
            'bound_hpl_sha256': sha256(bound_hpl).hexdigest(),
            'source_bindings': bindings, 'target_digest': candidate_manifest['target_digest'],
            'target_spec': candidate_manifest['target_spec'],
            'staging_columns': columns,
            'staging_only': True, 'final_write_authorized': False}
    return bound_hpl, {**body, 'manifest_digest': digest(body)}
