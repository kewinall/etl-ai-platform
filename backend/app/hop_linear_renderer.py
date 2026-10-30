"""Bounded P3-05 linear Hop composition with a synthetic verification sink.

Only fixed transforms and P2 typed rules are used. No database metadata,
arbitrary Java/SQL, product queue entry point, or target writer is emitted.
"""
from hashlib import sha256
from io import BytesIO
from xml.etree import ElementTree as ET

from app.capability_compiler import PLAN_VERSION, registered_templates
from app.contracts import DomainError, digest
from app.design_contract import Cast, Filter, Select, Sort, Target, logical_value
from app.hop_basic_transform import _transform
from app.hop_cast_matrix import _ALLOWED, _HOP_TYPES
from app.hop_cast_matrix import _java_source as cast_java
from app.hop_composed_candidate import _sort_chain
from app.hop_source_template import _set, source_probe_hpl
from app.hop_typed_filter import _SUPPORTED
from app.hop_typed_filter import _java_source as filter_java
from app.hop_typed_source import _decoder_source, _serializer_source
from app.source_contracts import ContractInput
from app.source_csv import inspect_csv
from app.source_xlsx import inspect_xlsx

HOP_IMAGE_SHA256 = '4c61983c5ff19d52615c2c41b6d28454777687ff2d527a2d12b2ed0125e677c4'
_OPS = {'SELECT': Select, 'CAST': Cast, 'FILTER': Filter, 'SORT': Sort}


def _hop(root, before, after):
    hop = ET.SubElement(root.find('order'), 'hop')
    for key, value in {'from': before, 'to': after, 'enabled': 'Y'}.items():
        _set(hop, key, value)


def _add(root, transform, name, before):
    _set(transform, 'name', name)
    root.append(transform)
    _hop(root, before, name)
    return name


def _udjc_fields(transform, fields, *, string_output=False):
    target = transform.find('fields')
    target.clear()
    for field in fields:
        item = ET.SubElement(target, 'field')
        for key, value in {'field_name': field.name,
                           'field_type': 'String' if string_output else _HOP_TYPES[field.type],
                           'field_length': '-1',
                           'field_precision': '-1' if string_output or field.type != 'DECIMAL'
                                             else field.scale}.items():
            _set(item, key, value)


def _select(fields, rule):
    original = {field.name: field for field in fields}
    if any(column.source not in original for column in rule.columns):
        raise DomainError(409, 'HOP_LINEAR_SELECT_FIELDS', 'SELECT 來源欄位待核對。')
    output = [original[column.source].model_copy(update={'name': column.target})
              for column in rule.columns]
    if len({field.name for field in output}) != len(output):
        raise DomainError(422, 'HOP_LINEAR_SELECT_FIELDS', 'SELECT 輸出欄位重複。')
    indexes = {field.name: index for index, field in enumerate(fields)}
    transform = _transform('decode')
    _set(transform, 'clear_result_fields', 'Y')
    values = ','.join(f'row[{indexes[item.source]}]' for item in rule.columns)
    transform.find('definitions/definition/class_source').text = (
        'public boolean processRow() throws HopException {\n'
        ' Object[] row=getRow(); if(row==null){setOutputDone();return false;}\n'
        f' Object[] out=new Object[]{{{values}}};\n'
        ' putRow(data.outputRowMeta,out); return true;\n}\n')
    _udjc_fields(transform, output)
    return output, [transform]


def _cast(fields, rule):
    original = {field.name: field for field in fields}
    conversions = {item.field.name: item for item in rule.conversions}
    if (len(conversions) != len(rule.conversions) or len(conversions) > 32
            or any(name not in original or item.field.type not in _ALLOWED[original[name].type]
                   or (item.field.type != 'DECIMAL' and item.rounding != 'ERROR')
                   for name, item in conversions.items())):
        raise DomainError(422, 'HOP_CAST_MATRIX_TYPE_SCOPE', 'CAST 型別組合待核對。')
    output = [conversions[field.name].field if field.name in conversions else field
              for field in fields]
    transform = _transform('decode')
    _set(transform, 'clear_result_fields', 'Y')
    transform.find('definitions/definition/class_source').text = cast_java(fields, conversions)
    _udjc_fields(transform, output)
    return output, [transform]


def _filter(fields, rule):
    available = {field.name: field for field in fields}
    if (len(rule.predicates) > 16
            or any(item.field not in available or available[item.field].type not in _SUPPORTED
                   or (item.comparison in {'IS_NULL', 'IS_NOT_NULL'} and item.value is not None)
                   or (item.comparison not in {'IS_NULL', 'IS_NOT_NULL'} and item.value is None)
                   for item in rule.predicates)):
        raise DomainError(422, 'HOP_TYPED_FILTER_PREDICATE_SCOPE', 'FILTER 比較值待核對。')
    for item in rule.predicates:
        if item.value is not None:
            logical_value(item.value, available[item.field])
    transform = _transform('decode')
    _set(transform, 'clear_result_fields', 'N')
    transform.find('fields').clear()
    transform.find('definitions/definition/class_source').text = filter_java(rule, fields)
    return fields, [transform]


def _sort(fields, rule):
    return fields, list(_sort_chain(rule, fields))


def _finish(root, fields, before):
    serializer = _transform('decode')
    _set(serializer, 'clear_result_fields', 'Y')
    serializer.find('definitions/definition/class_source').text = _serializer_source(fields)
    _udjc_fields(serializer, fields, string_output=True)
    before = _add(root, serializer, 'Verify typed output', before)
    output = _transform('output')
    for key, value in {'separator': ',', 'enclosure': '"', 'enclosure_forced': 'Y',
                       'header': 'Y', 'footer': 'N', 'format': 'UNIX', 'encoding': 'UTF-8',
                       'create_parent_folder': 'N', 'add_to_result_filenames': 'N'}.items():
        _set(output, key, value)
    _set(output.find('file'), 'name', '${OUTPUT_BASE}')
    output_fields = output.find('fields')
    output_fields.clear()
    for field in fields:
        item = ET.SubElement(output_fields, 'field')
        for key, value in {'name': field.name, 'type': 'String', 'format': '',
                           'currency': '', 'decimal': '', 'group': '',
                           'nullif': '__P3_NULL__', 'trim_type': 'none',
                           'length': '-1', 'precision': '-1'}.items():
            _set(item, key, value)
    _add(root, output, 'Probe output', before)
    parameter = ET.SubElement(root.find('info/parameters'), 'parameter')
    for key, value in {'name': 'OUTPUT_BASE', 'default_value': '',
                       'description': 'Bound synthetic QA output path'}.items():
        _set(parameter, key, value)


def linear_probe(plan: dict, source_bytes: bytes) -> tuple[bytes, dict]:
    """Render a legal one-source P3-05 chain and bind the exact original bytes."""
    if (plan.get('plan_version') != PLAN_VERSION or plan.get('execution_ready') is not False
            or plan.get('artifact_status') != 'NOT_RENDERED'
            or digest({k: v for k, v in plan.items() if k != 'plan_digest'}) != plan.get('plan_digest')):
        raise DomainError(409, 'COMPILER_PLAN_INTEGRITY', '編譯計畫完整性待核對。')
    nodes = plan.get('nodes', [])
    if (len(nodes) < 2 or len({node.get('id') for node in nodes}) != len(nodes)
            or nodes[0].get('capability_id') not in {'SOURCE_CSV', 'SOURCE_XLSX'}
            or any(node.get('capability_id') not in _OPS for node in nodes[1:])
            or any(node.get('inputs') != [nodes[index - 1]['id']]
                   for index, node in enumerate(nodes[1:], 1))
            or plan.get('output') != nodes[-1].get('id')):
        raise DomainError(422, 'HOP_LINEAR_SCOPE', '目前只接受單來源 P3-05 線性資料流。')
    if not isinstance(source_bytes, bytes):
        raise DomainError(422, 'HOP_SOURCE_BINDING', '來源原檔 bytes 待核對。')
    manifests = {item['capability_id']: item for item in registered_templates()}
    target_spec = Target.model_validate(plan['target']['spec'])
    if (target_spec.model_dump() != plan['target']['spec']
            or plan['target']['target_digest'] != digest(plan['target']['spec'])
            or plan['target']['template_digest'] != digest(manifests['TARGET_APPEND'])):
        raise DomainError(409, 'HOP_LINEAR_TARGET_INTEGRITY', '目標契約待核對。')
    for node in nodes:
        if node['template_digest'] != digest(manifests[node['capability_id']]):
            raise DomainError(409, 'HOP_TEMPLATE_VERSION_CHANGED', '固定範本版本已變更。')
    source = nodes[0]
    contract = ContractInput.model_validate(source['parameters']['contract'])
    stream = BytesIO(source_bytes)
    if contract.format == 'CSV':
        receipt = inspect_csv(stream, contract.fields, preview_limit=0)
    else:
        receipt = inspect_xlsx(stream, contract.fields, sheet_name=contract.sheet_name,
                               header_row=contract.header_row, last_row=contract.last_row,
                               preview_limit=0)
    source_sha256 = sha256(source_bytes).hexdigest()
    if receipt['digest'] != source_sha256:
        raise DomainError(409, 'HOP_SOURCE_BINDING', '來源解析收據與原檔不一致。')
    root = ET.fromstring(source_probe_hpl(plan, source['id']))
    _set(root.find('info'), 'name', 'etl_linear_synthetic_probe')
    decoder = _transform('decode')
    _set(decoder, 'clear_result_fields', 'Y')
    decoder.find('definitions/definition/class_source').text = _decoder_source(contract.fields)
    _udjc_fields(decoder, contract.fields)
    before = _add(root, decoder, 'Decode typed source', 'Read source')
    fields = list(contract.fields)
    for index, node in enumerate(nodes[1:], 1):
        kind = node['capability_id']
        rule = _OPS[kind].model_validate(node['parameters']['rule'])
        if (node['parameters']['rule_digest'] != digest(rule.model_dump())
                or rule.id != node['id'] or rule.input != nodes[index - 1]['id']):
            raise DomainError(409, 'HOP_LINEAR_RULE_INTEGRITY', '規則與連線待核對。')
        fields, transforms = {'SELECT': _select, 'CAST': _cast,
                              'FILTER': _filter, 'SORT': _sort}[kind](fields, rule)
        if (node['fields'] != [field.model_dump() for field in fields]
                or node['fields_digest'] != digest(node['fields'])):
            raise DomainError(409, 'HOP_LINEAR_FIELDS_CHANGED', '欄位流與計畫不一致。')
        for part, transform in enumerate(transforms, 1):
            before = _add(root, transform, f'P3 {index:03d} {kind} {part}', before)
    target = target_spec.fields
    if (len(target) != len(fields)
            or any(item.name != field.name or item.type != field.type
                   for item, field in zip(target, fields, strict=True))):
        raise DomainError(409, 'HOP_LINEAR_TARGET_FIELDS', '輸出與目標欄位不一致。')
    _finish(root, fields, before)
    ET.indent(root)
    hpl = ET.tostring(root, encoding='utf-8', xml_declaration=True)
    body = {'kind': 'P3_LINEAR_SYNTHETIC_PROBE', 'plan_digest': plan['plan_digest'],
            'design_digest': plan['design_digest'], 'source_id': source['parameters']['source_id'],
            'contract_revision_id': source['parameters']['contract_revision_id'],
            'contract_digest': source['parameters']['contract_digest'],
            'source_sha256': source_sha256,
            'source_row_count': receipt['row_count'], 'hpl_sha256': sha256(hpl).hexdigest(),
            'hop_image_sha256': HOP_IMAGE_SHA256, 'execution_ready': False}
    return hpl, {**body, 'manifest_digest': digest(body)}
