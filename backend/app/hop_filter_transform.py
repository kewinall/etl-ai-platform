"""Isolated STRING FILTER probe, composed from pinned Hop 2.12 templates.

This has no production renderer or queue entry point. The only sink is a
synthetic test CSV on tmpfs. User data is encoded as constants, never Java.
"""
import base64
from copy import deepcopy
from xml.etree import ElementTree as ET

from app.capability_compiler import PLAN_VERSION, registered_templates
from app.contracts import DomainError, digest
from app.design_contract import Filter
from app.hop_basic_transform import _transform, select_probe_hpl
from app.hop_source_template import _set


def _encoded(value: str) -> str:
    return base64.b64encode(value.encode('utf-8')).decode('ascii')


def _java_source(rule: Filter) -> str:
    # The expression is assembled only from enum operators and integer slots.
    names = [_encoded(item.field) for item in rule.predicates]
    values = [_encoded(item.value) if isinstance(item.value, str) else ''
              for item in rule.predicates]
    checks = []
    for index, item in enumerate(rule.predicates):
        op = item.comparison
        if op == 'IS_NULL':
            test = f'a[{index}]==null'
        elif op == 'IS_NOT_NULL':
            test = f'a[{index}]!=null'
        elif op == 'EQ':
            test = f'a[{index}]!=null && a[{index}].equals(v[{index}])'
        elif op == 'NE':
            test = f'a[{index}]!=null && !a[{index}].equals(v[{index}])'
        else:
            comparison = {'LT': '<0', 'LE': '<=0', 'GT': '>0', 'GE': '>=0'}[op]
            test = f'a[{index}]!=null && scalarCompare(a[{index}],v[{index}]){comparison}'
        checks.append(f'if(!({test})) return true;')
    names_java = ','.join('"' + name + '"' for name in names)
    values_java = ','.join('"' + value + '"' for value in values)
    return r'''
private String decode(String value) {
 return new String(java.util.Base64.getDecoder().decode(value),java.nio.charset.StandardCharsets.UTF_8);
}
private String[] fieldNames=new String[]{'''+names_java+r'''};
private String[] literals=new String[]{'''+values_java+r'''};
private int scalarCompare(String left,String right) {
 int[] a=left.codePoints().toArray(), b=right.codePoints().toArray();
 for(int i=0;i<Math.min(a.length,b.length);i++) if(a[i]!=b[i]) return Integer.compare(a[i],b[i]);
 return Integer.compare(a.length,b.length);
}
public boolean processRow() throws HopException {
 Object[] row=getRow(); if(row==null){setOutputDone();return false;}
 String[] a=new String[fieldNames.length], v=new String[literals.length];
 for(int i=0;i<a.length;i++) {
   a[i]=get(Fields.In,decode(fieldNames[i])).getString(row);
   v[i]=decode(literals[i]);
 }
 '''+'\n '.join(checks)+r'''
 putRow(data.outputRowMeta,row); return true;
}
'''


def filter_probe_hpl(plan: dict) -> bytes:
    """Render one source -> SELECT -> FILTER test pipeline, STRING only."""
    if (plan.get('plan_version') != PLAN_VERSION or plan.get('execution_ready') is not False
            or plan.get('artifact_status') != 'NOT_RENDERED'
            or digest({k: v for k, v in plan.items() if k != 'plan_digest'}) != plan.get('plan_digest')):
        raise DomainError(409, 'COMPILER_PLAN_INTEGRITY', '編譯計畫完整性待核對。')
    nodes = plan['nodes']
    if (len(nodes) != 3 or nodes[0]['capability_id'] not in {'SOURCE_CSV', 'SOURCE_XLSX'}
            or nodes[1]['capability_id'] != 'SELECT' or nodes[2]['capability_id'] != 'FILTER'
            or plan['output'] != nodes[2]['id']):
        raise DomainError(422, 'HOP_FILTER_PROBE_SCOPE', '此批只驗證單一來源、SELECT、FILTER。')
    source, selected, filtered = nodes
    rule = Filter.model_validate(filtered['parameters']['rule'])
    manifests = {item['capability_id']: item for item in registered_templates()}
    if (filtered['template_digest'] != digest(manifests['FILTER'])
            or filtered['parameters']['rule_digest'] != digest(rule.model_dump())
            or filtered['inputs'] != [selected['id']]
            or rule.input != selected['id'] or rule.id != filtered['id']
            or filtered['fields'] != selected['fields']
            or filtered['fields_digest'] != digest(filtered['fields'])):
        raise DomainError(409, 'HOP_FILTER_PLAN_INTEGRITY', 'FILTER 規則與欄位綁定待核對。')
    if any(field['type'] != 'STRING' for field in selected['fields']):
        raise DomainError(422, 'HOP_STRING_PROBE_SCOPE', '此批僅驗證文字欄位。')
    available = {field['name'] for field in selected['fields']}
    if any(item.field not in available or
           (item.comparison in {'IS_NULL', 'IS_NOT_NULL'} and item.value is not None) or
           (item.comparison not in {'IS_NULL', 'IS_NOT_NULL'} and not isinstance(item.value, str))
           for item in rule.predicates):
        raise DomainError(422, 'HOP_FILTER_PREDICATE_SCOPE', 'FILTER 比較值待核對。')
    # Internal projection only; original plan is verified above, then the
    # existing SELECT probe validates source, SELECT, target and all digests.
    projected = deepcopy(plan)
    projected['nodes'] = [source, selected]
    projected['output'] = selected['id']
    projected['plan_digest'] = digest({k: v for k, v in projected.items() if k != 'plan_digest'})
    root = ET.fromstring(select_probe_hpl(projected))
    transform = _transform('decode')
    _set(transform, 'name', 'Filter rows')
    _set(transform, 'clear_result_fields', 'N')
    transform.find('fields').clear()
    transform.find('definitions/definition/class_source').text = _java_source(rule)
    order = root.find('order')
    for hop in order.findall('hop'):
        if hop.findtext('from') == 'Select fields' and hop.findtext('to') == 'Probe output':
            order.remove(hop)
            break
    for before, after in [('Select fields', 'Filter rows'), ('Filter rows', 'Probe output')]:
        hop = ET.SubElement(order, 'hop')
        _set(hop, 'from', before)
        _set(hop, 'to', after)
        _set(hop, 'enabled', 'Y')
    root.append(transform)
    _set(root.find('info'), 'name', 'etl_filter_probe')
    ET.indent(root)
    return ET.tostring(root, encoding='utf-8', xml_declaration=True)
