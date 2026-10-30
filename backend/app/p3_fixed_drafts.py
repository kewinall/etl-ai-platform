"""P3 fixed unbound APPEND drafts for the bounded P3-06 operation shapes."""
from hashlib import sha256
from xml.etree import ElementTree as ET

from app.contracts import DomainError, digest
from app.hop_aggregate_template import aggregate_probe
from app.hop_append_template import (
    _CONNECTION,
    _SCHEMA,
    _SQL_IDENTIFIER,
    _TABLE,
    _TEMPLATE_SHA256,
    _table_output,
    _verify_draft,
    append_draft,
)
from app.hop_basic_transform import _transform
from app.hop_dedup_template import dedup_probe
from app.hop_left_join_template import left_join_probe
from app.hop_source_template import _set
from app.p3_candidate_validator import validate_unbound_append


def _source_nodes(plan):
    return [node for node in plan.get('nodes', [])
            if node.get('capability_id') in {'SOURCE_CSV', 'SOURCE_XLSX'}]


def fixed_append_draft(plan: dict, sources: dict[str, bytes]) -> tuple[bytes, dict]:
    """Render only the already tested bounded shapes; never bind a DB or batch."""
    nodes = _source_nodes(plan)
    if (not isinstance(sources, dict) or not nodes
            or set(sources) != {node['id'] for node in nodes}):
        raise DomainError(422, 'HOP_DRAFT_SOURCE_SCOPE',
                          '需提供目前計畫中每個來源的原檔 bytes。')
    terminal = plan['nodes'][-1]['capability_id']
    if terminal in {'SELECT', 'CAST', 'FILTER', 'SORT'}:
        if len(nodes) != 1:
            raise DomainError(422, 'HOP_DRAFT_SCOPE', '線性草稿只接受單一來源。')
        return append_draft(plan, sources[nodes[0]['id']])
    if terminal not in {'AGGREGATE', 'DEDUPLICATE', 'LEFT_JOIN'}:
        raise DomainError(422, 'HOP_DRAFT_SCOPE', '目前沒有此設計形狀的固定 APPEND 範本。')
    if terminal == 'LEFT_JOIN':
        qa_hpl, qa_manifest = left_join_probe(plan, sources)
    else:
        if len(nodes) != 1:
            raise DomainError(422, 'HOP_DRAFT_SCOPE', '此草稿只接受單一來源。')
        qa_hpl, qa_manifest = (
            aggregate_probe if terminal == 'AGGREGATE' else dedup_probe
        )(plan, sources[nodes[0]['id']])
    target_fields = plan['target']['spec']['fields']
    if any(not _SQL_IDENTIFIER.fullmatch(field['name']) for field in target_fields):
        raise DomainError(422, 'HOP_APPEND_IDENTIFIER',
                          'APPEND 目標欄位需使用受控 SQL 識別名稱。')
    root = ET.fromstring(qa_hpl)
    by_name = {item.findtext('name'): item for item in root.findall('transform')}
    if ('Probe output' not in by_name or 'Verify typed output' not in by_name):
        raise DomainError(409, 'HOP_DRAFT_PROBE_SHAPE', '來源探測輸出結構待核對。')
    order = root.find('order')
    incoming = [hop.findtext('from') for hop in order.findall('hop')
                if hop.findtext('to') == 'Verify typed output']
    if len(incoming) != 1:
        raise DomainError(409, 'HOP_DRAFT_PROBE_FLOW', '來源探測輸出連線待核對。')
    for hop in list(order.findall('hop')):
        if hop.findtext('to') in {'Verify typed output', 'Probe output'}:
            order.remove(hop)
    root.remove(by_name['Verify typed output'])
    root.remove(by_name['Probe output'])
    for parameter in list(root.findall('info/parameters/parameter')):
        if parameter.findtext('name') == 'OUTPUT_BASE':
            root.find('info/parameters').remove(parameter)
    before = incoming[0]
    if terminal == 'LEFT_JOIN':
        # Synthetic trace fields are retained in the manifest only, not sent
        # to the business target. Pinned SelectValues keeps exact output fields.
        selector = _transform('select')
        _set(selector, 'name', 'Drop synthetic JOIN trace')
        fields_tag = selector.find('fields')
        fields_tag.clear()
        _set(fields_tag, 'select_unspecified', 'N')
        for field in target_fields:
            item = ET.SubElement(fields_tag, 'field')
            _set(item, 'name', field['name'])
            _set(item, 'rename', field['name'])
        root.append(selector)
        hop = ET.SubElement(order, 'hop')
        for key, value in {'from': before, 'to': 'Drop synthetic JOIN trace',
                           'enabled': 'Y'}.items():
            _set(hop, key, value)
        before = 'Drop synthetic JOIN trace'
    table = _table_output()
    _set(table, 'name', 'P3 controlled APPEND draft')
    for key, value in {'connection': _CONNECTION, 'schema': _SCHEMA,
                       'table': _TABLE, 'truncate': 'N', 'ignore_errors': 'N',
                       'specify_fields': 'Y', 'tablename_in_field': 'N',
                       'tablename_in_table': 'Y', 'use_batch': 'N',
                       'return_keys': 'N', 'copies': '1', 'distribute': 'N',
                       'partitioning_daily': 'N', 'partitioning_monthly': 'N',
                       'partitioning_enabled': 'N'}.items():
        _set(table, key, value)
    table.find('fields').clear()
    for field in target_fields:
        item = ET.SubElement(table.find('fields'), 'field')
        _set(item, 'column_name', field['name'])
        _set(item, 'stream_name', field['name'])
    root.append(table)
    hop = ET.SubElement(order, 'hop')
    for key, value in {'from': before, 'to': 'P3 controlled APPEND draft',
                       'enabled': 'Y'}.items():
        _set(hop, key, value)
    _set(root.find('info'), 'name', 'etl_unbound_append_draft')
    _verify_draft(root, target_fields)
    ET.indent(root)
    hpl = ET.tostring(root, encoding='utf-8', xml_declaration=True)
    body = {
        'kind': 'P3_UNBOUND_APPEND_DRAFT',
        'plan_digest': plan['plan_digest'],
        'design_digest': plan['design_digest'],
        'target_digest': plan['target']['target_digest'],
        'target_spec': plan['target']['spec'],
        'field_lineage': [{'node_id': node['id'],
                           'capability_id': node['capability_id'],
                           'inputs': node['inputs'],
                           'fields_digest': node['fields_digest']}
                          for node in plan['nodes']],
        'source_bindings': ([qa_manifest['left'], qa_manifest['right']]
                            if terminal == 'LEFT_JOIN' else [{
                                key: qa_manifest[key] for key in (
                                    'source_id', 'contract_revision_id',
                                    'contract_digest', 'source_sha256',
                                    'source_row_count')}]),
        'probe_manifest_digest': qa_manifest['manifest_digest'],
        'hop_image_sha256': qa_manifest['hop_image_sha256'],
        'tableoutput_template_sha256': _TEMPLATE_SHA256,
        'hpl_sha256': sha256(hpl).hexdigest(),
        'connection_binding': 'UNBOUND', 'batch_binding': 'UNBOUND',
        'execution_ready': False,
    }
    manifest = {**body, 'manifest_digest': digest(body)}
    validate_unbound_append(hpl, manifest, plan)
    return hpl, manifest
