"""P3-05 composed, synthetic-only Hop candidate from fixed validated transforms.

This internal probe has no product execution entry point or database sink.
"""
from copy import deepcopy
from hashlib import sha256
from xml.etree import ElementTree as ET

from app.capability_compiler import PLAN_VERSION, registered_templates
from app.contracts import DomainError, digest
from app.design_contract import Filter, Sort, logical_value
from app.hop_basic_transform import _transform
from app.hop_cast_matrix import cast_matrix_probe_hpl
from app.hop_sort_transform import _RESERVED, _sort_transform
from app.hop_source_template import _set
from app.hop_typed_filter import _SUPPORTED
from app.hop_typed_filter import _java_source as filter_java
from app.hop_typed_sort import _TYPES
from app.hop_typed_sort import _java_source as sort_java
from app.source_contracts import FieldInput


def _hop(order, before, after):
    item = ET.SubElement(order, 'hop')
    for key, value in {'from': before, 'to': after, 'enabled': 'Y'}.items():
        _set(item, key, value)


def _sort_chain(rule, fields):
    names = [field.name for field in fields]
    if (any(field.type not in _TYPES or field.name.startswith(_RESERVED) for field in fields)
            or len(rule.order) > 16
            or len({item.field for item in rule.order}) != len(rule.order)
            or any(item.field not in names for item in rule.order)):
        raise DomainError(422, 'HOP_TYPED_SORT_FIELD_SCOPE', 'SORT 欄位、順序及保留名稱待核對。')
    generator = _transform('decode')
    _set(generator, 'name', 'Build typed sort keys')
    _set(generator, 'clear_result_fields', 'N')
    generator.find('definitions/definition/class_source').text = sort_java(rule.order, fields)
    generated = generator.find('fields')
    generated.clear()
    sort = _sort_transform()
    _set(sort, 'name', 'Sort typed rows')
    _set(sort, 'directory', '${java.io.tmpdir}')
    _set(sort, 'unique_rows', 'N')
    criteria = sort.find('fields')
    criteria.clear()
    for index, item in enumerate(rule.order):
        for suffix, ascending in (('null', 'Y'), ('key', 'Y' if item.direction == 'ASC' else 'N')):
            name = f'{_RESERVED}{suffix}_{index}__'
            output = ET.SubElement(generated, 'field')
            for key, value in {'field_name': name, 'field_type': 'String',
                               'field_length': '-1', 'field_precision': '-1'}.items():
                _set(output, key, value)
            criterion = ET.SubElement(criteria, 'field')
            for key, value in {'name': name, 'ascending': ascending,
                               'case_sensitive': 'Y', 'collator_enabled': 'N',
                               'collator_strength': '0', 'presorted': 'N'}.items():
                _set(criterion, key, value)
    sequence_name = f'{_RESERVED}sequence__'
    sequence = ET.SubElement(generated, 'field')
    for key, value in {'field_name': sequence_name, 'field_type': 'String',
                       'field_length': '-1', 'field_precision': '-1'}.items():
        _set(sequence, key, value)
    criterion = ET.SubElement(criteria, 'field')
    for key, value in {'name': sequence_name, 'ascending': 'Y',
                       'case_sensitive': 'Y', 'collator_enabled': 'N',
                       'collator_strength': '0', 'presorted': 'N'}.items():
        _set(criterion, key, value)
    final = _transform('select')
    _set(final, 'name', 'Keep typed result fields')
    final_fields = final.find('fields')
    final_fields.clear()
    for name in names:
        item = ET.SubElement(final_fields, 'field')
        _set(item, 'name', name)
        _set(item, 'rename', name)
    _set(final_fields, 'select_unspecified', 'N')
    return generator, sort, final


def composed_probe(plan: dict, source_bytes: bytes) -> tuple[bytes, dict]:
    """Compose SOURCE/SELECT/CAST/FILTER/SORT and bind exact source bytes.

    Only a single linear chain is accepted. P3-06 handles later operations;
    P3-07 supplies durable candidate storage and review binding.
    """
    if (plan.get('plan_version') != PLAN_VERSION or plan.get('execution_ready') is not False
            or plan.get('artifact_status') != 'NOT_RENDERED'
            or digest({k: v for k, v in plan.items() if k != 'plan_digest'}) != plan.get('plan_digest')):
        raise DomainError(409, 'COMPILER_PLAN_INTEGRITY', '編譯計畫完整性待核對。')
    nodes = plan.get('nodes', [])
    if (len(nodes) != 5 or [node.get('capability_id') for node in nodes[1:]] !=
            ['SELECT', 'CAST', 'FILTER', 'SORT']
            or nodes[0].get('capability_id') not in {'SOURCE_CSV', 'SOURCE_XLSX'}
            or plan.get('output') != nodes[-1].get('id')
            or any(node.get('inputs') != [nodes[index - 1]['id']]
                   for index, node in enumerate(nodes[1:], 1))):
        raise DomainError(422, 'HOP_COMPOSE_SCOPE', '目前僅驗證單來源線性組合。')
    if not isinstance(source_bytes, bytes) or len(source_bytes) > 32 * 1024 * 1024:
        raise DomainError(422, 'HOP_SOURCE_BINDING', '來源 bytes 超出驗證範圍。')
    manifests = {item['capability_id']: item for item in registered_templates()}
    for node in nodes:
        if node['template_digest'] != digest(manifests[node['capability_id']]):
            raise DomainError(409, 'HOP_TEMPLATE_VERSION_CHANGED', '固定範本版本已變更。')
    projected = deepcopy(plan)
    projected['nodes'] = nodes[:3]
    projected['output'] = nodes[2]['id']
    projected['plan_digest'] = digest({k: v for k, v in projected.items() if k != 'plan_digest'})
    root = ET.fromstring(cast_matrix_probe_hpl(projected))
    fields = [FieldInput.model_validate(item) for item in nodes[2]['fields']]
    filtered, sorted_node = nodes[3:]
    filter_rule = Filter.model_validate(filtered['parameters']['rule'])
    sort_rule = Sort.model_validate(sorted_node['parameters']['rule'])
    for node, rule in ((filtered, filter_rule), (sorted_node, sort_rule)):
        if (node['parameters']['rule_digest'] != digest(rule.model_dump())
                or rule.id != node['id'] or rule.input != node['inputs'][0]
                or node['fields'] != nodes[2]['fields']
                or node['fields_digest'] != digest(node['fields'])):
            raise DomainError(409, 'HOP_COMPOSE_PLAN_INTEGRITY', '組合規則或欄位綁定待核對。')
    available = {field.name: field for field in fields}
    if (len(filter_rule.predicates) > 16
            or any(item.field not in available or available[item.field].type not in _SUPPORTED
                   or (item.comparison in {'IS_NULL', 'IS_NOT_NULL'} and item.value is not None)
                   or (item.comparison not in {'IS_NULL', 'IS_NOT_NULL'} and item.value is None)
                   for item in filter_rule.predicates)):
        raise DomainError(422, 'HOP_TYPED_FILTER_PREDICATE_SCOPE', 'FILTER 比較值待核對。')
    # Check literals before constructing Java. The generator performs the same parsing.
    for item in filter_rule.predicates:
        if item.value is not None:
            logical_value(item.value, available[item.field])
    filtering = _transform('decode')
    _set(filtering, 'name', 'Filter typed rows')
    _set(filtering, 'clear_result_fields', 'N')
    filtering.find('fields').clear()
    filtering.find('definitions/definition/class_source').text = filter_java(filter_rule, fields)
    generator, sort, final = _sort_chain(sort_rule, fields)
    order = root.find('order')
    for hop in order.findall('hop'):
        if hop.findtext('from') == 'Cast matrix fields' and hop.findtext('to') == 'Verify cast matrix':
            order.remove(hop)
            break
    else:
        raise DomainError(409, 'HOP_COMPOSE_TEMPLATE_SHAPE', '固定 Hop 管線連線待核對。')
    for before, after in [('Cast matrix fields', 'Filter typed rows'),
                          ('Filter typed rows', 'Build typed sort keys'),
                          ('Build typed sort keys', 'Sort typed rows'),
                          ('Sort typed rows', 'Keep typed result fields'),
                          ('Keep typed result fields', 'Verify cast matrix')]:
        _hop(order, before, after)
    root.extend([filtering, generator, sort, final])
    _set(root.find('info'), 'name', 'etl_composed_synthetic_probe')
    ET.indent(root)
    hpl = ET.tostring(root, encoding='utf-8', xml_declaration=True)
    body = {'kind': 'P3_COMPOSED_SYNTHETIC_PROBE', 'plan_digest': plan['plan_digest'],
            'design_digest': plan['design_digest'], 'source_id': nodes[0]['parameters']['source_id'],
            'contract_revision_id': nodes[0]['parameters']['contract_revision_id'],
            'contract_digest': nodes[0]['parameters']['contract_digest'],
            'source_sha256': sha256(source_bytes).hexdigest(), 'hpl_sha256': sha256(hpl).hexdigest(),
            'execution_ready': False}
    return hpl, {**body, 'manifest_digest': digest(body)}
