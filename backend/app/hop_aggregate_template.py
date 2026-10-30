"""P3-06 fixed, source-bound aggregate probe with a synthetic CSV sink.

This probe is never an executable product artifact. It has no database metadata.
"""
import re
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from xml.etree import ElementTree as ET

from app.capability_compiler import PLAN_VERSION, registered_templates
from app.contracts import DomainError, digest
from app.design_contract import Aggregate, Target
from app.hop_basic_transform import _transform
from app.hop_linear_renderer import (
    HOP_IMAGE_SHA256,
    _finish,
    _hop,
    _udjc_fields,
    linear_probe,
)
from app.hop_source_template import _set
from app.source_contracts import FieldInput

_TEMPLATE = Path(__file__).with_name('hop_templates') / 'memory-group-by-p0.hpl'
_TEMPLATE_SHA256 = '88a7a4859a77a555ad1251d4146023b67bcb56a6f477597a2ba75a0ee8e4a7b5'
_METRIC = {'COUNT_ROWS': 'COUNT_ANY', 'COUNT_NON_NULL': 'COUNT_ALL',
           'SUM': 'SUM', 'MIN': 'MIN', 'MAX': 'MAX'}
_SAFE_NAME = re.compile(r'^[A-Za-z_][A-Za-z0-9_]{0,127}$')


def _group_transform():
    raw = _TEMPLATE.read_bytes()
    if sha256(raw).hexdigest() != _TEMPLATE_SHA256:
        raise DomainError(409, 'HOP_TEMPLATE_INTEGRITY', '固定聚合範本完整性待核對。')
    matches = [item for item in ET.fromstring(raw).findall('transform')
               if item.findtext('type') == 'MemoryGroupBy']
    if len(matches) != 1:
        raise DomainError(409, 'HOP_TEMPLATE_SHAPE', '固定聚合範本結構待核對。')
    return deepcopy(matches[0])


def _upstream_probe(plan, source_bytes):
    nodes = plan['nodes']
    if (len(nodes) < 2 or nodes[-1]['capability_id'] != 'AGGREGATE'
            or nodes[-1]['inputs'] != [nodes[-2]['id']]
            or plan['output'] != nodes[-1]['id']):
        raise DomainError(422, 'HOP_AGGREGATE_SCOPE', '目前聚合只接受單來源線性資料流末端。')
    projected = deepcopy(plan)
    projected['nodes'] = nodes[:-1]
    projected['output'] = nodes[-2]['id']
    projected['target']['spec']['fields'] = nodes[-2]['fields']
    projected['target']['target_digest'] = digest(projected['target']['spec'])
    projected['plan_digest'] = digest({k: v for k, v in projected.items() if k != 'plan_digest'})
    return linear_probe(projected, source_bytes)


def aggregate_probe(plan: dict, source_bytes: bytes) -> tuple[bytes, dict]:
    """Render one fixed MemoryGroupBy after a verified P3-05 linear chain."""
    if (plan.get('plan_version') != PLAN_VERSION or plan.get('execution_ready') is not False
            or plan.get('artifact_status') != 'NOT_RENDERED'
            or digest({k: v for k, v in plan.items() if k != 'plan_digest'}) != plan.get('plan_digest')):
        raise DomainError(409, 'COMPILER_PLAN_INTEGRITY', '編譯計畫完整性待核對。')
    if len(plan.get('nodes', [])) < 2:
        raise DomainError(422, 'HOP_AGGREGATE_SCOPE', '聚合需要已核定的上游來源。')
    node = plan['nodes'][-1]
    manifest = next(item for item in registered_templates()
                    if item['capability_id'] == 'AGGREGATE')
    if node['template_digest'] != digest(manifest):
        raise DomainError(409, 'HOP_TEMPLATE_VERSION_CHANGED', '聚合能力版本已改變。')
    rule = Aggregate.model_validate(node['parameters']['rule'])
    if (node['parameters']['rule_digest'] != digest(rule.model_dump())
            or rule.id != node['id'] or rule.input != node['inputs'][0]
            or len(rule.groups) > 16 or len(rule.metrics) > 32):
        raise DomainError(409, 'HOP_AGGREGATE_RULE_INTEGRITY', '聚合規則待核對。')
    before_fields = [FieldInput.model_validate(item) for item in plan['nodes'][-2]['fields']]
    by_name = {field.name: field for field in before_fields}
    if (len(set(rule.groups)) != len(rule.groups)
            or any(name not in by_name for name in rule.groups)
            or any(metric.source not in by_name for metric in rule.metrics
                   if metric.op != 'COUNT_ROWS')
            or any(metric.source is not None for metric in rule.metrics
                   if metric.op == 'COUNT_ROWS')):
        raise DomainError(422, 'HOP_AGGREGATE_FIELDS', '聚合來源欄位待核對。')
    for metric in rule.metrics:
        output = metric.output
        source = by_name.get(metric.source) if metric.source is not None else None
        if metric.op in {'COUNT_ROWS', 'COUNT_NON_NULL'}:
            valid = output.type == 'INT64' and not output.nullable
        elif metric.op == 'SUM':
            valid = (source is not None and source.type in {'INT64', 'DECIMAL'}
                     and output.type == source.type and output.nullable)
        else:
            valid = (source is not None and output.nullable
                     and output.model_dump(exclude={'name', 'nullable'})
                     == source.model_dump(exclude={'name', 'nullable'}))
        if not valid:
            raise DomainError(422, 'HOP_AGGREGATE_METRIC_TYPE', '聚合量值型別待核對。')
    after_fields = [by_name[name] for name in rule.groups]
    after_fields += [metric.output for metric in rule.metrics]
    if len({field.name for field in after_fields}) != len(after_fields):
        raise DomainError(422, 'HOP_AGGREGATE_DUPLICATE_FIELD', '聚合輸出欄位重複。')
    if any(not _SAFE_NAME.fullmatch(field.name) for field in after_fields):
        raise DomainError(422, 'HOP_AGGREGATE_IDENTIFIER', '聚合輸出欄位需使用受控名稱。')
    if (node['fields'] != [field.model_dump() for field in after_fields]
            or node['fields_digest'] != digest(node['fields'])):
        raise DomainError(409, 'HOP_AGGREGATE_FIELDS_CHANGED', '聚合欄位流與計畫不一致。')
    target = Target.model_validate(plan['target']['spec'])
    if (target.model_dump() != plan['target']['spec']
            or plan['target']['target_digest'] != digest(target.model_dump())
            or [field.name for field in target.fields] != [field.name for field in after_fields]
            or [field.type for field in target.fields] != [field.type for field in after_fields]):
        raise DomainError(409, 'HOP_AGGREGATE_TARGET', '聚合目標契約待核對。')
    hpl, upstream = _upstream_probe(plan, source_bytes)
    root = ET.fromstring(hpl)
    output = next(t for t in root.findall('transform') if t.findtext('name') == 'Probe output')
    serializer = next(t for t in root.findall('transform')
                      if t.findtext('name') == 'Verify typed output')
    hops = root.find('order')
    parents = [h.findtext('from') for h in hops.findall('hop')
               if h.findtext('to') == 'Verify typed output']
    if len(parents) != 1:
        raise DomainError(409, 'HOP_AGGREGATE_FLOW', '聚合上游連線待核對。')
    for hop in list(hops.findall('hop')):
        if hop.findtext('to') in {'Verify typed output', 'Probe output'}:
            hops.remove(hop)
    root.remove(output)
    root.remove(serializer)
    parameters = root.find('info/parameters')
    for parameter in list(parameters.findall('parameter')):
        if parameter.findtext('name') == 'OUTPUT_BASE':
            parameters.remove(parameter)
    group = _group_transform()
    _set(group, 'name', 'P3 aggregate')
    _set(group, 'copies', '1')
    group.find('group').clear()
    for name in rule.groups:
        item = ET.SubElement(group.find('group'), 'field')
        _set(item, 'name', name)
    group.find('fields').clear()
    subject_any = before_fields[0].name
    for metric in rule.metrics:
        item = ET.SubElement(group.find('fields'), 'field')
        for key, value in {'aggregate': metric.output.name,
                           'subject': metric.source or subject_any,
                           'type': _METRIC[metric.op], 'valuefield': ''}.items():
            _set(item, key, value)
    root.append(group)
    _hop(root, parents[0], 'P3 aggregate')
    after = 'P3 aggregate'
    if not rule.groups:
        empty = _transform('decode')
        _set(empty, 'name', 'P3 empty aggregate identity')
        _set(empty, 'clear_result_fields', 'Y')
        _udjc_fields(empty, after_fields)
        defaults = ','.join('Long.valueOf(0)' if metric.op.startswith('COUNT_') else 'null'
                            for metric in rule.metrics)
        meta_types = {'STRING': 'ValueMetaString', 'INT64': 'ValueMetaInteger',
                      'DECIMAL': 'ValueMetaBigNumber', 'BOOLEAN': 'ValueMetaBoolean',
                      'DATE': 'ValueMetaString', 'DATETIME': 'ValueMetaString'}
        meta = ''.join(
            '  built.addValueMeta(new org.apache.hop.core.row.value.'
            f'{meta_types[field.type]}("{field.name}"));\n'
            for field in after_fields)
        empty.find('definitions/definition/class_source').text = (
            'private boolean seen=false;\n'
            'public boolean processRow() throws HopException {\n'
            ' Object[] row=getRow();\n'
            ' if(row==null){\n'
            '  if(!seen){\n'
            '   org.apache.hop.core.row.RowMeta built=new org.apache.hop.core.row.RowMeta();\n'
            f'{meta}'
            '   data.outputRowMeta=built;\n'
            f'   putRow(built,new Object[]{{{defaults}}});\n'
            '  }\n'
            '  setOutputDone(); return false;\n'
            ' }\n'
            ' seen=true; putRow(data.outputRowMeta,row); return true;\n'
            '}\n')
        root.append(empty)
        _hop(root, after, 'P3 empty aggregate identity')
        after = 'P3 empty aggregate identity'
    validator = _transform('decode')
    _set(validator, 'name', 'Validate aggregate capacity')
    _set(validator, 'clear_result_fields', 'N')
    validator.find('fields').clear()
    checks = []
    for index, field in enumerate(after_fields):
        if not field.nullable:
            checks.append(f'if(row[{index}]==null) throw new HopException('
                          f'"AGG_NULL_NOT_ALLOWED field_index={index}");')
        if field.type == 'DECIMAL':
            checks.append(f'if(row[{index}]!=null){{')
            checks.append(f' if(!(row[{index}] instanceof java.math.BigDecimal)) '
                          f'throw new HopException("AGG_TYPE_MISMATCH field_index={index}");')
            checks.append(f' java.math.BigDecimal number=(java.math.BigDecimal)row[{index}];')
            checks.append(f' try{{number=number.setScale({field.scale},'
                          'java.math.RoundingMode.UNNECESSARY);}'
                          f'catch(ArithmeticException e){{throw new HopException('
                          f'"AGG_DECIMAL_SCALE field_index={index}");}}')
            checks.append(f' if(number.abs().compareTo(java.math.BigDecimal.TEN.pow('
                          f'{field.precision-field.scale}))>=0) throw new HopException('
                          f'"AGG_DECIMAL_OVERFLOW field_index={index}");')
            checks.append(f' row[{index}]=number; }}')
        elif field.type == 'INT64':
            checks.append(f'if(row[{index}]!=null && '
                          f'!(row[{index}] instanceof java.lang.Long)) '
                          f'throw new HopException("AGG_TYPE_MISMATCH field_index={index}");')
    validator.find('definitions/definition/class_source').text = (
        'public boolean processRow() throws HopException {\n'
        ' Object[] row=getRow(); if(row==null){setOutputDone();return false;}\n '
        + '\n '.join(checks) + '\n putRow(getInputRowMeta(),row); return true;\n}\n')
    root.append(validator)
    _hop(root, after, 'Validate aggregate capacity')
    after = 'Validate aggregate capacity'
    _finish(root, after_fields, after)
    _set(root.find('info'), 'name', 'etl_aggregate_synthetic_probe')
    ET.indent(root)
    rendered = ET.tostring(root, encoding='utf-8', xml_declaration=True)
    body = {'kind': 'P3_AGGREGATE_SYNTHETIC_PROBE', 'plan_digest': plan['plan_digest'],
            'design_digest': plan['design_digest'],
            'source_id': upstream['source_id'],
            'contract_revision_id': upstream['contract_revision_id'],
            'contract_digest': upstream['contract_digest'],
            'source_sha256': upstream['source_sha256'],
            'source_row_count': upstream['source_row_count'],
            'group_template_sha256': _TEMPLATE_SHA256,
            'hop_image_sha256': HOP_IMAGE_SHA256,
            'hpl_sha256': sha256(rendered).hexdigest(),
            'execution_ready': False}
    return rendered, {**body, 'manifest_digest': digest(body)}
