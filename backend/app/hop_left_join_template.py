"""P3-06 bounded two-source LEFT JOIN synthetic Hop probe.

Both source bytes are parsed before XML construction. The fixed MergeJoin
template has no database connection, arbitrary SQL or product execution path.
"""
import re
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree as ET

from app.capability_compiler import PLAN_VERSION, registered_templates
from app.contracts import DomainError, digest
from app.design_contract import LeftJoin, Target
from app.hop_basic_transform import _transform
from app.hop_linear_renderer import HOP_IMAGE_SHA256, _finish, _hop, _udjc_fields
from app.hop_sort_transform import _sort_transform
from app.hop_source_template import _set, source_probe_hpl
from app.hop_typed_source import _decoder_source
from app.source_contracts import ContractInput, FieldInput
from app.source_csv import inspect_csv
from app.source_xlsx import inspect_xlsx

_TEMPLATE = Path(__file__).with_name('hop_templates') / 'merge-join-basic.hpl'
_TEMPLATE_SHA256 = '64b96d64464dd20c758a450e374bf0033a71a4bc2925dfb543f2d562b7881fb5'
_SAFE_NAME = re.compile(r'^[A-Za-z_][A-Za-z0-9_]{0,127}$')


def _merge_transform():
    raw = _TEMPLATE.read_bytes()
    if sha256(raw).hexdigest() != _TEMPLATE_SHA256:
        raise DomainError(409, 'HOP_TEMPLATE_INTEGRITY', '固定 LEFT JOIN 範本完整性待核對。')
    matches = [item for item in ET.fromstring(raw).findall('transform')
               if item.findtext('type') == 'MergeJoin'
               and item.findtext('join_type') == 'LEFT OUTER']
    if len(matches) != 1:
        raise DomainError(409, 'HOP_TEMPLATE_SHAPE', '固定 LEFT JOIN 範本結構待核對。')
    return deepcopy(matches[0])


def _source_branch(plan, node, source_bytes, side):
    if not isinstance(source_bytes, bytes) or len(source_bytes) > 32 * 1024 * 1024:
        raise DomainError(422, 'HOP_JOIN_SOURCE_BINDING', 'JOIN 原檔 bytes 待核對。')
    contract = ContractInput.model_validate(node['parameters']['contract'])
    if len(contract.fields) > 32:
        raise DomainError(422, 'HOP_JOIN_FIELD_LIMIT', 'JOIN 每側最多 32 個欄位。')
    projected = deepcopy(plan)
    projected['nodes'] = [node]
    projected['output'] = node['id']
    projected['plan_digest'] = digest({k: v for k, v in projected.items() if k != 'plan_digest'})
    root = ET.fromstring(source_probe_hpl(projected, node['id']))
    transform = root.find('transform')
    _set(transform, 'name', f'Read {side} source')
    for element in transform.iter():
        if element.text and '${SOURCE_FILE}' in element.text:
            element.text = element.text.replace('${SOURCE_FILE}',
                                                '${' + side.upper() + '_SOURCE_FILE}')
    parameter = root.find('info/parameters/parameter')
    _set(parameter, 'name', side.upper() + '_SOURCE_FILE')
    stream = BytesIO(source_bytes)
    if contract.format == 'CSV':
        receipt = inspect_csv(stream, contract.fields, preview_limit=0)
    else:
        receipt = inspect_xlsx(stream, contract.fields, sheet_name=contract.sheet_name,
                               header_row=contract.header_row, last_row=contract.last_row,
                               preview_limit=0)
    source_sha = sha256(source_bytes).hexdigest()
    if receipt['digest'] != source_sha or receipt['row_count'] > 10000:
        raise DomainError(422, 'HOP_JOIN_SOURCE_LIMIT', 'JOIN 來源解析或列數待核對。')
    return transform, parameter, contract, {'source_id': node['parameters']['source_id'],
                                            'contract_revision_id': node['parameters']['contract_revision_id'],
                                            'contract_digest': node['parameters']['contract_digest'],
                                            'source_sha256': source_sha,
                                            'source_row_count': receipt['row_count']}


def _join_key_source(fields, key_names, side):
    indexes = {field.name: index for index, field in enumerate(fields)}
    nulls = ' || '.join(f'row[{indexes[name]}]==null' for name in key_names)
    parts = ''.join(
        f' String text{position}=String.valueOf(row[{indexes[name]}]);\n'
        f' String encoded{position}=java.util.Base64.getUrlEncoder().withoutPadding()'
        f'.encodeToString(text{position}.getBytes(java.nio.charset.StandardCharsets.UTF_8));\n'
        f' key.append(String.format(java.util.Locale.ROOT,"%06d",encoded{position}.length()))'
        f'.append(":").append(encoded{position});\n'
        for position, name in enumerate(key_names))
    prefix = 'L' if side == 'left' else 'R'
    return (
        'private long sequence=0;\n'
        'public boolean processRow() throws HopException {\n'
        ' Object[] row=getRow(); if(row==null){setOutputDone();return false;}\n'
        ' Object[] out=java.util.Arrays.copyOf(row,row.length+2);\n'
        f' if({nulls}) out[row.length]="{prefix}"+String.format('
        'java.util.Locale.ROOT,"%020d",sequence);\n'
        ' else {StringBuilder key=new StringBuilder("V");\n'
        f'{parts}'
        ' out[row.length]=key.toString();}\n'
        ' out[row.length+1]=Long.valueOf(sequence++);\n'
        ' putRow(data.outputRowMeta,out); return true;\n'
        '}\n')


def _branch(root, source_transform, contract, side, prefix, key_names, unique):
    read = f'Read {side} source'
    root.append(source_transform)
    decoder = _transform('decode')
    _set(decoder, 'name', f'Decode {side} typed source')
    _set(decoder, 'clear_result_fields', 'Y')
    decoder.find('definitions/definition/class_source').text = _decoder_source(contract.fields)
    _udjc_fields(decoder, contract.fields)
    root.append(decoder)
    _hop(root, read, f'Decode {side} typed source')
    renamed = _transform('select')
    _set(renamed, 'name', f'Prefix {side} fields')
    fields_tag = renamed.find('fields')
    fields_tag.clear()
    for field in contract.fields:
        item = ET.SubElement(fields_tag, 'field')
        _set(item, 'name', field.name)
        _set(item, 'rename', prefix + field.name)
    _set(fields_tag, 'select_unspecified', 'N')
    root.append(renamed)
    _hop(root, f'Decode {side} typed source', f'Prefix {side} fields')
    prefixed = [field.model_copy(update={'name': prefix + field.name})
                for field in contract.fields]
    helper = f'__p3_join_{side}_key__'
    sequence = f'__p3_join_{side}_seq__'
    builder = _transform('decode')
    _set(builder, 'name', f'Build {side} join key')
    _set(builder, 'clear_result_fields', 'N')
    builder.find('fields').clear()
    for name, kind in ((helper, 'String'), (sequence, 'Integer')):
        item = ET.SubElement(builder.find('fields'), 'field')
        for key, value in {'field_name': name, 'field_type': kind,
                           'field_length': '-1', 'field_precision': '-1'}.items():
            _set(item, key, value)
    builder.find('definitions/definition/class_source').text = _join_key_source(
        prefixed, [prefix + name for name in key_names], side)
    root.append(builder)
    _hop(root, f'Prefix {side} fields', f'Build {side} join key')
    sorter = _sort_transform()
    _set(sorter, 'name', f'Sort {side} join keys')
    _set(sorter, 'directory', '${java.io.tmpdir}')
    _set(sorter, 'unique_rows', 'N')
    sorter.find('fields').clear()
    for name in (helper, sequence):
        item = ET.SubElement(sorter.find('fields'), 'field')
        for key, value in {'name': name, 'ascending': 'Y',
                           'case_sensitive': 'Y', 'collator_enabled': 'N',
                           'collator_strength': '0', 'presorted': 'N'}.items():
            _set(item, key, value)
    root.append(sorter)
    _hop(root, f'Build {side} join key', f'Sort {side} join keys')
    before = f'Sort {side} join keys'
    if unique:
        guard = _transform('decode')
        _set(guard, 'name', f'Check {side} join cardinality')
        _set(guard, 'clear_result_fields', 'N')
        guard.find('fields').clear()
        error = 'JOIN_LEFT_NOT_UNIQUE' if side == 'left' else 'JOIN_RIGHT_NOT_UNIQUE'
        guard.find('definitions/definition/class_source').text = (
            'private String previous=null;\n'
            'public boolean processRow() throws HopException {\n'
            ' Object[] row=getRow(); if(row==null){setOutputDone();return false;}\n'
            f' String key=(String)row[{len(prefixed)}];\n'
            f' if(key.startsWith("V") && key.equals(previous)) throw new HopException("{error}");\n'
            ' previous=key; putRow(getInputRowMeta(),row); return true;\n'
            '}\n')
        root.append(guard)
        _hop(root, before, f'Check {side} join cardinality')
        before = f'Check {side} join cardinality'
    return before, prefixed, helper, sequence


def left_join_probe(plan: dict, sources: dict[str, bytes]) -> tuple[bytes, dict]:
    """Render two bound sources and fixed LEFT OUTER MergeJoin for synthetic QA."""
    if (plan.get('plan_version') != PLAN_VERSION or plan.get('execution_ready') is not False
            or plan.get('artifact_status') != 'NOT_RENDERED'
            or digest({k: v for k, v in plan.items() if k != 'plan_digest'}) != plan.get('plan_digest')):
        raise DomainError(409, 'COMPILER_PLAN_INTEGRITY', '編譯計畫完整性待核對。')
    nodes = plan.get('nodes', [])
    if (len(nodes) != 3 or any(node['capability_id'] not in {'SOURCE_CSV', 'SOURCE_XLSX'}
                               for node in nodes[:2])
            or nodes[2]['capability_id'] != 'LEFT_JOIN'
            or nodes[2]['inputs'] != [nodes[0]['id'], nodes[1]['id']]
            or plan['output'] != nodes[2]['id']
            or not isinstance(sources, dict)
            or set(sources) != {nodes[0]['id'], nodes[1]['id']}):
        raise DomainError(422, 'HOP_JOIN_SCOPE', '目前只接受兩個來源直接等值 LEFT JOIN。')
    join = nodes[2]
    manifests = {item['capability_id']: item for item in registered_templates()}
    if join['template_digest'] != digest(manifests['LEFT_JOIN']):
        raise DomainError(409, 'HOP_TEMPLATE_VERSION_CHANGED', 'JOIN 能力版本已改變。')
    rule = LeftJoin.model_validate(join['parameters']['rule'])
    if (join['parameters']['rule_digest'] != digest(rule.model_dump())
            or rule.id != join['id'] or rule.input != nodes[0]['id']
            or rule.right != nodes[1]['id'] or len(rule.keys) > 4
            or len({key.left for key in rule.keys}) != len(rule.keys)
            or len({key.right for key in rule.keys}) != len(rule.keys)):
        raise DomainError(409, 'HOP_JOIN_RULE_INTEGRITY', 'JOIN 規則或輸入待核對。')
    left_fields = [FieldInput.model_validate(item) for item in nodes[0]['fields']]
    right_fields = [FieldInput.model_validate(item) for item in nodes[1]['fields']]
    left_map = {field.name: field for field in left_fields}
    right_map = {field.name: field for field in right_fields}
    if any(key.left not in left_map or key.right not in right_map
           or left_map[key.left].model_dump(exclude={'name', 'nullable', 'length', 'byte_length'})
           != right_map[key.right].model_dump(exclude={'name', 'nullable', 'length', 'byte_length'})
           for key in rule.keys):
        raise DomainError(422, 'HOP_JOIN_KEY_TYPE', 'JOIN 鍵型別待核對。')
    output_fields = [field.model_copy(update={'name': rule.left_prefix + field.name})
                     for field in left_fields]
    output_fields += [field.model_copy(update={'name': rule.right_prefix + field.name,
                                               'nullable': True}) for field in right_fields]
    if (len({field.name for field in output_fields}) != len(output_fields)
            or any(not _SAFE_NAME.fullmatch(field.name) for field in output_fields)
            or join['fields'] != [field.model_dump() for field in output_fields]
            or join['fields_digest'] != digest(join['fields'])):
        raise DomainError(409, 'HOP_JOIN_FIELDS', 'JOIN 輸出欄位與 prefix 待核對。')
    target = Target.model_validate(plan['target']['spec'])
    if (target.model_dump() != plan['target']['spec']
            or plan['target']['target_digest'] != digest(target.model_dump())
            or [field.name for field in target.fields] != [field.name for field in output_fields]
            or [field.type for field in target.fields] != [field.type for field in output_fields]):
        raise DomainError(409, 'HOP_JOIN_TARGET', 'JOIN 目標契約待核對。')
    left, lp, lc, lm = _source_branch(plan, nodes[0], sources[nodes[0]['id']], 'left')
    right, rp, rc, rm = _source_branch(plan, nodes[1], sources[nodes[1]['id']], 'right')
    root = ET.Element('pipeline')
    info = ET.SubElement(root, 'info')
    _set(info, 'name', 'etl_left_join_synthetic_probe')
    _set(info, 'pipeline_type', 'Normal')
    parameters = ET.SubElement(info, 'parameters')
    parameters.extend([lp, rp])
    ET.SubElement(root, 'notepads')
    ET.SubElement(root, 'order')
    left_before, _left_prefixed, left_key, left_seq = _branch(
        root, left, lc, 'left', rule.left_prefix, [item.left for item in rule.keys],
        rule.cardinality in {'ONE_TO_ONE', 'ONE_TO_MANY'})
    right_before, _right_prefixed, right_key, right_seq = _branch(
        root, right, rc, 'right', rule.right_prefix, [item.right for item in rule.keys],
        rule.cardinality in {'ONE_TO_ONE', 'MANY_TO_ONE'})
    merge = _merge_transform()
    _set(merge, 'name', 'P3 controlled LEFT JOIN')
    _set(merge, 'join_type', 'LEFT OUTER')
    _set(merge, 'transform1', left_before)
    _set(merge, 'transform2', right_before)
    for container, key in ((merge.find('keys_1'), left_key),
                           (merge.find('keys_2'), right_key)):
        container.clear()
        _set(container, 'key', key)
    root.append(merge)
    _hop(root, left_before, 'P3 controlled LEFT JOIN')
    _hop(root, right_before, 'P3 controlled LEFT JOIN')
    keep = _transform('select')
    _set(keep, 'name', 'Keep prefixed joined fields')
    fields_tag = keep.find('fields')
    fields_tag.clear()
    trace_fields = [FieldInput(name=left_seq, type='INT64', nullable=False),
                    FieldInput(name=right_seq, type='INT64', nullable=True)]
    for field in output_fields + trace_fields:
        item = ET.SubElement(fields_tag, 'field')
        _set(item, 'name', field.name)
        _set(item, 'rename', field.name)
    _set(fields_tag, 'select_unspecified', 'N')
    root.append(keep)
    _hop(root, 'P3 controlled LEFT JOIN', 'Keep prefixed joined fields')
    _finish(root, output_fields + trace_fields, 'Keep prefixed joined fields')
    ET.SubElement(root, 'transform_error_handling')
    ET.SubElement(root, 'attributes')
    ET.indent(root)
    rendered = ET.tostring(root, encoding='utf-8', xml_declaration=True)
    body = {'kind': 'P3_LEFT_JOIN_SYNTHETIC_PROBE', 'plan_digest': plan['plan_digest'],
            'design_digest': plan['design_digest'], 'left': lm, 'right': rm,
            'join_rule_digest': join['parameters']['rule_digest'],
            'trace_fields': {'left': left_seq, 'right': right_seq},
            'merge_template_sha256': _TEMPLATE_SHA256,
            'hop_image_sha256': HOP_IMAGE_SHA256,
            'hpl_sha256': sha256(rendered).hexdigest(), 'execution_ready': False}
    return rendered, {**body, 'manifest_digest': digest(body)}
