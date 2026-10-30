"""P3-05 controlled APPEND transform draft, intentionally unbound to a database.

The P4 staging connection and batch identity are mandatory before execution.
No product API, queue, or runtime binder may accept this draft as ready.
"""
import re
from hashlib import sha256
from pathlib import Path
from xml.etree import ElementTree as ET

from app.contracts import DomainError, digest
from app.hop_linear_renderer import linear_probe
from app.hop_source_template import _set
from app.p3_candidate_validator import validate_unbound_append

_TEMPLATE = Path(__file__).with_name('hop_templates') / 'tableoutput-basic.hpl'
_TEMPLATE_SHA256 = '667293956bc6cd64242a1d20ba496fa6b9e9dc3f0f55409d7c19b08d173a1cd3'
_CONNECTION = '__P4_STAGING_CONNECTION_UNBOUND__'
_SCHEMA = '__P4_STAGING_SCHEMA_UNBOUND__'
_TABLE = '__P4_STAGING_TABLE_UNBOUND__'
_SQL_IDENTIFIER = re.compile(r'^[A-Za-z_][A-Za-z0-9_]{0,127}$')


def _table_output():
    raw = _TEMPLATE.read_bytes()
    if sha256(raw).hexdigest() != _TEMPLATE_SHA256:
        raise DomainError(409, 'HOP_TEMPLATE_INTEGRITY', '固定 APPEND 範本完整性待核對。')
    matches = [item for item in ET.fromstring(raw).findall('transform')
               if item.findtext('type') == 'TableOutput'
               and item.findtext('name') == 'Table output']
    if len(matches) != 1:
        raise DomainError(409, 'HOP_TEMPLATE_SHAPE', '固定 APPEND 範本結構待核對。')
    return matches[0]


def _verify_draft(root, fields):
    transforms = root.findall('transform')
    names = [item.findtext('name') for item in transforms]
    table = [item for item in transforms if item.findtext('type') == 'TableOutput']
    if (len(table) != 1 or names.count('P3 controlled APPEND draft') != 1
            or any(item.findtext('type') == 'TextFileOutput' for item in transforms)
            or any(item.findtext('type') in {'TableInput', 'ExecSQL', 'Shell', 'RunConfiguration'}
                   for item in transforms)):
        raise DomainError(409, 'HOP_APPEND_DRAFT_SHAPE', 'APPEND 範本含未核定的輸出或元件。')
    output = table[0]
    expected = {'connection': _CONNECTION, 'schema': _SCHEMA, 'table': _TABLE,
                'truncate': 'N', 'ignore_errors': 'N', 'specify_fields': 'Y',
                'tablename_in_field': 'N', 'tablename_in_table': 'Y',
                'use_batch': 'N', 'return_keys': 'N', 'copies': '1',
                'partitioning_daily': 'N', 'partitioning_monthly': 'N',
                'partitioning_enabled': 'N'}
    if any(output.findtext(key) != value for key, value in expected.items()):
        raise DomainError(409, 'HOP_APPEND_DRAFT_POLICY', 'APPEND 安全設定待核對。')
    mapping = [(item.findtext('stream_name'), item.findtext('column_name'))
               for item in output.findall('fields/field')]
    if mapping != [(field['name'], field['name']) for field in fields]:
        raise DomainError(409, 'HOP_APPEND_DRAFT_MAPPING', 'APPEND 欄位對應待核對。')
    hops = [(hop.findtext('from'), hop.findtext('to')) for hop in root.findall('order/hop')]
    if (len(hops) != len(transforms) - 1 or hops[-1][1] != 'P3 controlled APPEND draft'
            or len(set(names)) != len(names) or root.findall('.//sql')):
        raise DomainError(409, 'HOP_APPEND_DRAFT_FLOW', 'APPEND 流程或 SQL 待核對。')


def append_draft(plan: dict, source_bytes: bytes) -> tuple[bytes, dict]:
    """Build a parseable, source-bound APPEND draft with no connection metadata."""
    qa_hpl, qa_manifest = linear_probe(plan, source_bytes)
    target_fields = plan['target']['spec']['fields']
    if any(not _SQL_IDENTIFIER.fullmatch(field['name']) for field in target_fields):
        raise DomainError(422, 'HOP_APPEND_IDENTIFIER',
                          'APPEND 目標欄位需使用受控 SQL 識別名稱。')
    root = ET.fromstring(qa_hpl)
    serializer = [item for item in root.findall('transform')
                  if item.findtext('name') == 'Verify typed output']
    output = [item for item in root.findall('transform')
              if item.findtext('name') == 'Probe output']
    if len(serializer) != 1 or len(output) != 1:
        raise DomainError(409, 'HOP_APPEND_DRAFT_SHAPE', '驗證輸出結構待核對。')
    order = root.find('order')
    before = [hop.findtext('from') for hop in order.findall('hop')
              if hop.findtext('to') == 'Verify typed output']
    if len(before) != 1:
        raise DomainError(409, 'HOP_APPEND_DRAFT_FLOW', '輸出資料流待核對。')
    for hop in list(order.findall('hop')):
        if hop.findtext('to') in {'Verify typed output', 'Probe output'}:
            order.remove(hop)
    root.remove(serializer[0])
    root.remove(output[0])
    parameters = root.find('info/parameters')
    for parameter in list(parameters.findall('parameter')):
        if parameter.findtext('name') == 'OUTPUT_BASE':
            parameters.remove(parameter)
    table = _table_output()
    _set(table, 'name', 'P3 controlled APPEND draft')
    for key, value in {'connection': _CONNECTION, 'schema': _SCHEMA, 'table': _TABLE,
                       'truncate': 'N', 'ignore_errors': 'N', 'specify_fields': 'Y',
                       'tablename_in_field': 'N', 'tablename_in_table': 'Y',
                       'use_batch': 'N', 'return_keys': 'N', 'copies': '1',
                       'distribute': 'N', 'partitioning_daily': 'N',
                       'partitioning_monthly': 'N', 'partitioning_enabled': 'N'}.items():
        _set(table, key, value)
    mapping = table.find('fields')
    mapping.clear()
    for field in target_fields:
        item = ET.SubElement(mapping, 'field')
        _set(item, 'column_name', field['name'])
        _set(item, 'stream_name', field['name'])
    root.append(table)
    hop = ET.SubElement(order, 'hop')
    for key, value in {'from': before[0], 'to': 'P3 controlled APPEND draft',
                       'enabled': 'Y'}.items():
        _set(hop, key, value)
    _set(root.find('info'), 'name', 'etl_unbound_append_draft')
    _verify_draft(root, target_fields)
    ET.indent(root)
    hpl = ET.tostring(root, encoding='utf-8', xml_declaration=True)
    lineage = [{'node_id': node['id'], 'capability_id': node['capability_id'],
                'inputs': node['inputs'], 'fields': node['fields'],
                'fields_digest': node['fields_digest'],
                'rule': node['parameters'].get('rule'),
                'rule_digest': node['parameters'].get('rule_digest')}
               for node in plan['nodes']]
    body = {'kind': 'P3_UNBOUND_APPEND_DRAFT', 'plan_digest': plan['plan_digest'],
            'design_digest': plan['design_digest'],
            'source_id': qa_manifest['source_id'],
            'contract_revision_id': qa_manifest['contract_revision_id'],
            'contract_digest': qa_manifest['contract_digest'],
            'source_sha256': qa_manifest['source_sha256'],
            'source_row_count': qa_manifest['source_row_count'],
            'target_digest': plan['target']['target_digest'],
            'target_spec': plan['target']['spec'],
            'field_lineage': lineage,
            'hop_image_sha256': qa_manifest['hop_image_sha256'],
            'tableoutput_template_sha256': _TEMPLATE_SHA256,
            'hpl_sha256': sha256(hpl).hexdigest(),
            'connection_binding': 'UNBOUND', 'batch_binding': 'UNBOUND',
            'execution_ready': False}
    manifest = {**body, 'manifest_digest': digest(body)}
    validate_unbound_append(hpl, manifest, plan)
    return hpl, manifest
