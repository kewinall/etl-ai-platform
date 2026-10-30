"""Isolated six-type FILTER probe composed from pinned Hop 2.12 transforms.

The product renderer remains closed. Input values are already typed or validated
by the source boundary; predicates are normalized against the P2 field contract.
"""
import base64
from copy import deepcopy
from xml.etree import ElementTree as ET

from app.capability_compiler import PLAN_VERSION, registered_templates
from app.contracts import DomainError, digest
from app.design_contract import Filter, logical_value
from app.hop_basic_transform import _transform
from app.hop_source_template import _set
from app.hop_typed_source import typed_source_select_probe_hpl
from app.source_contracts import FieldInput

_SUPPORTED = {'STRING', 'INT64', 'DECIMAL', 'BOOLEAN', 'DATE', 'DATETIME'}


def _encoded(value):
    return base64.b64encode(value.encode('utf-8')).decode('ascii')


def _java_source(rule, fields):
    indexes = {field.name: index for index, field in enumerate(fields)}
    checks = []
    for predicate in rule.predicates:
        index = indexes[predicate.field]
        field = fields[index]
        if predicate.comparison == 'IS_NULL':
            test = f'row[{index}]==null'
        elif predicate.comparison == 'IS_NOT_NULL':
            test = f'row[{index}]!=null'
        else:
            literal = logical_value(predicate.value, field)
            encoded = _encoded(str(literal).lower() if isinstance(literal, bool) else literal)
            comparison = {
                'EQ': '==0', 'NE': '!=0', 'LT': '<0', 'LE': '<=0',
                'GT': '>0', 'GE': '>=0',
            }[predicate.comparison]
            test = (f'row[{index}]!=null && compare(row[{index}],"{field.type}",'
                    f'decode("{encoded}"),{index}){comparison}')
        checks.append(f'if(!({test})) return true;')
    return (r'''
private String decode(String encoded) {
 return new String(java.util.Base64.getDecoder().decode(encoded),java.nio.charset.StandardCharsets.UTF_8);
}
private int codepointCompare(String left,String right) {
 int[] a=left.codePoints().toArray(), b=right.codePoints().toArray();
 for(int i=0;i<Math.min(a.length,b.length);i++) if(a[i]!=b[i]) return Integer.compare(a[i],b[i]);
 return Integer.compare(a.length,b.length);
}
private int compare(Object value,String type,String literal,int fieldIndex) throws HopException {
 try {
   switch(type) {
     case "STRING":
       if(!(value instanceof String)) break;
       return codepointCompare((String)value,literal);
     case "INT64":
       if(!(value instanceof Long)) break;
       return ((Long)value).compareTo(Long.valueOf(literal));
     case "DECIMAL":
       if(!(value instanceof java.math.BigDecimal)) break;
       return ((java.math.BigDecimal)value).compareTo(new java.math.BigDecimal(literal));
     case "BOOLEAN":
       if(!(value instanceof Boolean)) break;
       return ((Boolean)value).compareTo(Boolean.valueOf(literal));
     case "DATE":
       if(!(value instanceof String)) break;
       return java.time.LocalDate.parse((String)value).compareTo(java.time.LocalDate.parse(literal));
     case "DATETIME":
       if(!(value instanceof String)) break;
       return java.time.OffsetDateTime.parse((String)value).toInstant()
         .compareTo(java.time.OffsetDateTime.parse(literal).toInstant());
   }
 } catch(RuntimeException e) {
   throw new HopException("FILTER_VALUE_INVALID field_index="+fieldIndex);
 }
 throw new HopException("FILTER_TYPE_MISMATCH field_index="+fieldIndex);
}
public boolean processRow() throws HopException {
 Object[] row=getRow(); if(row==null){setOutputDone();return false;}
 '''+'\n '.join(checks)+r'''
 putRow(data.outputRowMeta,row); return true;
}
''')


def typed_filter_probe_hpl(plan: dict) -> bytes:
    """Render one typed source -> SELECT -> FILTER test pipeline."""
    if (plan.get('plan_version') != PLAN_VERSION or plan.get('execution_ready') is not False
            or plan.get('artifact_status') != 'NOT_RENDERED'
            or digest({k: v for k, v in plan.items() if k != 'plan_digest'}) != plan.get('plan_digest')):
        raise DomainError(409, 'COMPILER_PLAN_INTEGRITY', '編譯計畫完整性待核對。')
    nodes = plan.get('nodes', [])
    if (len(nodes) != 3 or nodes[0].get('capability_id') not in {'SOURCE_CSV', 'SOURCE_XLSX'}
            or nodes[1].get('capability_id') != 'SELECT'
            or nodes[2].get('capability_id') != 'FILTER'
            or plan.get('output') != nodes[2].get('id')):
        raise DomainError(422, 'HOP_TYPED_FILTER_SCOPE', '此批只驗證單一型別來源、SELECT、FILTER。')
    source, selected, filtered = nodes
    rule = Filter.model_validate(filtered['parameters']['rule'])
    manifests = {item['capability_id']: item for item in registered_templates()}
    if (filtered['template_digest'] != digest(manifests['FILTER'])
            or filtered['parameters']['rule_digest'] != digest(rule.model_dump())
            or filtered['inputs'] != [selected['id']]
            or rule.input != selected['id'] or rule.id != filtered['id']
            or filtered['fields'] != selected['fields']
            or filtered['fields_digest'] != digest(filtered['fields'])):
        raise DomainError(409, 'HOP_TYPED_FILTER_PLAN_INTEGRITY', 'FILTER 規則與欄位綁定待核對。')
    fields = [FieldInput.model_validate(item) for item in selected['fields']]
    available = {field.name: field for field in fields}
    if (len(rule.predicates) > 16
            or any(item.field not in available or available[item.field].type not in _SUPPORTED
                   or (item.comparison in {'IS_NULL', 'IS_NOT_NULL'} and item.value is not None)
                   or (item.comparison not in {'IS_NULL', 'IS_NOT_NULL'} and item.value is None)
                   for item in rule.predicates)):
        raise DomainError(422, 'HOP_TYPED_FILTER_PREDICATE_SCOPE', 'FILTER 比較值待核對。')
    projected = deepcopy(plan)
    projected['nodes'] = [source, selected]
    projected['output'] = selected['id']
    projected['plan_digest'] = digest({k: v for k, v in projected.items() if k != 'plan_digest'})
    root = ET.fromstring(typed_source_select_probe_hpl(projected))
    transform = _transform('decode')
    _set(transform, 'name', 'Filter typed rows')
    _set(transform, 'clear_result_fields', 'N')
    transform.find('fields').clear()
    transform.find('definitions/definition/class_source').text = _java_source(rule, fields)
    order = root.find('order')
    for hop in order.findall('hop'):
        if hop.findtext('from') == 'Select typed fields' and hop.findtext('to') == 'Verify typed source':
            order.remove(hop)
            break
    for before, after in [('Select typed fields', 'Filter typed rows'),
                          ('Filter typed rows', 'Verify typed source')]:
        hop = ET.SubElement(order, 'hop')
        for key, value in {'from': before, 'to': after, 'enabled': 'Y'}.items():
            _set(hop, key, value)
    root.append(transform)
    _set(root.find('info'), 'name', 'etl_typed_filter_probe')
    ET.indent(root)
    return ET.tostring(root, encoding='utf-8', xml_declaration=True)
