"""P3-06 deterministic, typed deduplication synthetic Hop probe.

The fixed sort key builder and winner selector never accept user Java or SQL.
This module has no product API, queue, connection metadata or write target.
"""
from copy import deepcopy
from hashlib import sha256
from types import SimpleNamespace
from xml.etree import ElementTree as ET

from app.capability_compiler import PLAN_VERSION, registered_templates
from app.contracts import DomainError, digest
from app.design_contract import Deduplicate, Order, Target
from app.hop_basic_transform import _transform
from app.hop_composed_candidate import _sort_chain
from app.hop_linear_renderer import (
    HOP_IMAGE_SHA256,
    _finish,
    _hop,
    _udjc_fields,
    linear_probe,
)
from app.hop_sort_transform import _RESERVED
from app.hop_source_template import _set
from app.source_contracts import FieldInput


def _upstream_probe(plan, source_bytes):
    nodes = plan['nodes']
    if (len(nodes) < 3 or nodes[-1]['capability_id'] != 'DEDUPLICATE'
            or nodes[-1]['inputs'] != [nodes[-2]['id']]
            or plan['output'] != nodes[-1]['id']):
        raise DomainError(422, 'HOP_DEDUP_SCOPE', '目前去重只接受單來源線性資料流末端。')
    projected = deepcopy(plan)
    projected['nodes'] = nodes[:-1]
    projected['output'] = nodes[-2]['id']
    projected['target']['spec']['fields'] = nodes[-2]['fields']
    projected['target']['target_digest'] = digest(projected['target']['spec'])
    projected['plan_digest'] = digest({k: v for k, v in projected.items() if k != 'plan_digest'})
    return linear_probe(projected, source_bytes)


def _winner_source(rule, fields, sort_order):
    count = len(fields)
    keys = len(rule.keys)
    def expression(indexes):
        parts = [f'(String)row[{count+2*index}]' for index in indexes]
        parts += [f'(String)row[{count+2*index+1}]' for index in indexes]
        return ' + "|" + '.join(parts)
    key_expr = expression(range(keys))
    order_expr = expression(range(keys, len(sort_order)))
    null_checks = ' || '.join(f'row[{next(i for i,f in enumerate(fields) if f.name==key)}]==null'
                              for key in rule.keys)
    reject_null = (f'if({null_checks}) throw new HopException("DEDUP_NULL_KEY");\n'
                   if rule.null_keys == 'REJECT' else '')
    return (
        'private boolean first=true;\n'
        'private String previousKey=null;\n'
        'private String previousOrder=null;\n'
        'public boolean processRow() throws HopException {\n'
        ' Object[] row=getRow(); if(row==null){setOutputDone();return false;}\n'
        f' {reject_null}'
        f' String key={key_expr};\n'
        f' String order={order_expr};\n'
        ' if(first || !key.equals(previousKey)){\n'
        '  first=false; previousKey=key; previousOrder=order;\n'
        f'  putRow(data.outputRowMeta,java.util.Arrays.copyOf(row,{count})); return true;\n'
        ' }\n'
        ' if(order.equals(previousOrder)) throw new HopException("DEDUP_UNRESOLVED_TIE");\n'
        ' previousOrder=order; return true;\n'
        '}\n')


def dedup_probe(plan: dict, source_bytes: bytes) -> tuple[bytes, dict]:
    """Render a deterministic sort and one winner per key, rejecting all ties."""
    if (plan.get('plan_version') != PLAN_VERSION or plan.get('execution_ready') is not False
            or plan.get('artifact_status') != 'NOT_RENDERED'
            or digest({k: v for k, v in plan.items() if k != 'plan_digest'}) != plan.get('plan_digest')):
        raise DomainError(409, 'COMPILER_PLAN_INTEGRITY', '編譯計畫完整性待核對。')
    if len(plan.get('nodes', [])) < 3:
        raise DomainError(422, 'HOP_DEDUP_SCOPE', '去重需要已核定的上游來源。')
    node = plan['nodes'][-1]
    manifest = next(item for item in registered_templates()
                    if item['capability_id'] == 'DEDUPLICATE')
    if node['template_digest'] != digest(manifest):
        raise DomainError(409, 'HOP_TEMPLATE_VERSION_CHANGED', '去重能力版本已改變。')
    rule = Deduplicate.model_validate(node['parameters']['rule'])
    if (node['parameters']['rule_digest'] != digest(rule.model_dump())
            or rule.id != node['id'] or rule.input != node['inputs'][0]
            or len(rule.keys) > 8 or len(rule.order) > 8
            or len(set(rule.keys)) != len(rule.keys)
            or len({item.field for item in rule.order}) != len(rule.order)
            or not any(item.field not in rule.keys for item in rule.order)):
        raise DomainError(409, 'HOP_DEDUP_RULE_INTEGRITY', '去重鍵與排序規則待核對。')
    fields = [FieldInput.model_validate(item) for item in plan['nodes'][-2]['fields']]
    names = {field.name for field in fields}
    if (any(field.name.startswith(_RESERVED) for field in fields)
            or any(key not in names for key in rule.keys)
            or any(item.field not in names for item in rule.order)
            or node['fields'] != [field.model_dump() for field in fields]
            or node['fields_digest'] != digest(node['fields'])):
        raise DomainError(409, 'HOP_DEDUP_FIELDS', '去重欄位流待核對。')
    target = Target.model_validate(plan['target']['spec'])
    if (target.model_dump() != plan['target']['spec']
            or plan['target']['target_digest'] != digest(target.model_dump())
            or [field.name for field in target.fields] != [field.name for field in fields]
            or [field.type for field in target.fields] != [field.type for field in fields]):
        raise DomainError(409, 'HOP_DEDUP_TARGET', '去重目標契約待核對。')
    hpl, upstream = _upstream_probe(plan, source_bytes)
    root = ET.fromstring(hpl)
    output = next(t for t in root.findall('transform') if t.findtext('name') == 'Probe output')
    serializer = next(t for t in root.findall('transform')
                      if t.findtext('name') == 'Verify typed output')
    hops = root.find('order')
    parents = [h.findtext('from') for h in hops.findall('hop')
               if h.findtext('to') == 'Verify typed output']
    if len(parents) != 1:
        raise DomainError(409, 'HOP_DEDUP_FLOW', '去重上游連線待核對。')
    for hop in list(hops.findall('hop')):
        if hop.findtext('to') in {'Verify typed output', 'Probe output'}:
            hops.remove(hop)
    root.remove(output)
    root.remove(serializer)
    for parameter in list(root.findall('info/parameters/parameter')):
        if parameter.findtext('name') == 'OUTPUT_BASE':
            root.find('info/parameters').remove(parameter)
    sort_order = [Order(field=key, direction='ASC', nulls='FIRST') for key in rule.keys]
    sort_order += [item for item in rule.order if item.field not in rule.keys]
    generator, sorting, _ = _sort_chain(SimpleNamespace(order=sort_order), fields)
    _set(generator, 'name', 'Build dedup sort keys')
    _set(sorting, 'name', 'Sort dedup candidates')
    selector = _transform('decode')
    _set(selector, 'name', 'Select deterministic winner')
    _set(selector, 'clear_result_fields', 'Y')
    _udjc_fields(selector, fields)
    selector.find('definitions/definition/class_source').text = _winner_source(
        rule, fields, sort_order)
    root.extend([generator, sorting, selector])
    for before, after in [(parents[0], 'Build dedup sort keys'),
                          ('Build dedup sort keys', 'Sort dedup candidates'),
                          ('Sort dedup candidates', 'Select deterministic winner')]:
        _hop(root, before, after)
    _finish(root, fields, 'Select deterministic winner')
    _set(root.find('info'), 'name', 'etl_dedup_synthetic_probe')
    ET.indent(root)
    rendered = ET.tostring(root, encoding='utf-8', xml_declaration=True)
    body = {'kind': 'P3_DEDUP_SYNTHETIC_PROBE', 'plan_digest': plan['plan_digest'],
            'design_digest': plan['design_digest'],
            'source_id': upstream['source_id'],
            'contract_revision_id': upstream['contract_revision_id'],
            'contract_digest': upstream['contract_digest'],
            'source_sha256': upstream['source_sha256'],
            'source_row_count': upstream['source_row_count'],
            'hop_image_sha256': HOP_IMAGE_SHA256,
            'hpl_sha256': sha256(rendered).hexdigest(),
            'execution_ready': False}
    return rendered, {**body, 'manifest_digest': digest(body)}
