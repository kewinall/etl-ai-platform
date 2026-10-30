"""Isolated exact INT64/DECIMAL CAST probe using pinned Hop 2.12 UDJC.

It accepts a bounded compiler plan and produces only synthetic test output.
The product renderer remains closed until every P3/P4 gate is satisfied.
"""
from copy import deepcopy
from xml.etree import ElementTree as ET

from app.capability_compiler import PLAN_VERSION, registered_templates
from app.contracts import DomainError, digest
from app.design_contract import Cast
from app.hop_basic_transform import _java_names, _transform, select_probe_hpl
from app.hop_source_template import _set
from app.source_contracts import FieldInput


def _java_source(fields, conversions):
    names = _java_names(fields)
    statements = []
    for index, field in enumerate(fields):
        conversion = conversions.get(field.name)
        if conversion is None:
            expression = f'value{index}'
        elif conversion.field.type == 'INT64':
            expression = f'toLong(value{index},{index})'
        else:
            target = conversion.field
            rounding = {'ERROR': 'UNNECESSARY', 'HALF_UP': 'HALF_UP',
                        'HALF_EVEN': 'HALF_EVEN'}[conversion.rounding]
            expression = (f'toDecimal(value{index},{target.precision},{target.scale},'
                          f'java.math.RoundingMode.{rounding},{index})')
        statements.append(f'String value{index}=get(Fields.In,names[{index}]).getString(row);')
        if not (conversion.field.nullable if conversion else field.nullable):
            statements.append(f'if(value{index}==null) throw new HopException('
                              f'"CAST_NULL_NOT_ALLOWED row="+inputRow+" field_index={index}");')
        statements.append(f'out[{index}]={expression};')
    return (r'''
private long inputRow=0;
private String[] names=new String[]{'''+names+r'''};
private Long toLong(String value,int fieldIndex) throws HopException {
 if(value==null) return null;
 if(!value.matches("[+-]?[0-9]{1,19}")) throw new HopException("CAST_INTEGER_INVALID row="+inputRow+" field_index="+fieldIndex);
 try {return Long.valueOf(value);}
 catch(NumberFormatException e) {throw new HopException("CAST_INTEGER_OVERFLOW row="+inputRow+" field_index="+fieldIndex);}
}
private java.math.BigDecimal toDecimal(String value,int precision,int scale,java.math.RoundingMode rounding,int fieldIndex) throws HopException {
 if(value==null) return null;
 if(value.length()>128 || !value.matches("[+-]?[0-9]+(\\.[0-9]+)?"))
   throw new HopException("CAST_DECIMAL_INVALID row="+inputRow+" field_index="+fieldIndex);
 java.math.BigDecimal number;
 try {number=new java.math.BigDecimal(value).setScale(scale,rounding);}
 catch(ArithmeticException e) {throw new HopException("CAST_DECIMAL_ROUNDING_REQUIRED row="+inputRow+" field_index="+fieldIndex);}
 if(number.abs().compareTo(java.math.BigDecimal.TEN.pow(precision-scale))>=0)
   throw new HopException("CAST_DECIMAL_OVERFLOW row="+inputRow+" field_index="+fieldIndex);
 if(number.signum()==0) number=number.abs();
 return number;
}
public boolean processRow() throws HopException {
 Object[] row=getRow(); if(row==null){setOutputDone();return false;}
 inputRow++; Object[] out=new Object[names.length];
 '''+'\n '.join(statements)+r'''
 putRow(data.outputRowMeta,out); return true;
}
''')


def _serializer_source(fields):
    statements = []
    for index, field in enumerate(fields):
        kind = field['type']
        if kind == 'DECIMAL':
            expected_type = 'java.math.BigDecimal'
            conversion = f'((java.math.BigDecimal)row[{index}]).toPlainString()'
        elif kind == 'INT64':
            expected_type = 'java.lang.Long'
            conversion = f'((java.lang.Long)row[{index}]).toString()'
        else:
            expected_type = 'java.lang.String'
            conversion = f'(String)row[{index}]'
        statements.append(f'if(row[{index}]!=null && !(row[{index}] instanceof {expected_type})) '
                          f'throw new HopException("CAST_TYPE_MISMATCH field_index={index}");')
        statements.append(f'out[{index}]=row[{index}]==null?null:{conversion};')
    return (r'''
public boolean processRow() throws HopException {
 Object[] row=getRow(); if(row==null){setOutputDone();return false;}
 Object[] out=new Object[row.length];
 '''+'\n '.join(statements)+r'''
 putRow(data.outputRowMeta,out); return true;
}
''')


def numeric_cast_probe_hpl(plan: dict) -> bytes:
    """Render one STRING source -> SELECT -> exact numeric CAST test pipeline."""
    if (plan.get('plan_version') != PLAN_VERSION or plan.get('execution_ready') is not False
            or plan.get('artifact_status') != 'NOT_RENDERED'
            or digest({k: v for k, v in plan.items() if k != 'plan_digest'}) != plan.get('plan_digest')):
        raise DomainError(409, 'COMPILER_PLAN_INTEGRITY', '編譯計畫完整性待核對。')
    nodes = plan['nodes']
    if (len(nodes) != 3 or nodes[0]['capability_id'] not in {'SOURCE_CSV', 'SOURCE_XLSX'}
            or nodes[1]['capability_id'] != 'SELECT' or nodes[2]['capability_id'] != 'CAST'
            or plan['output'] != nodes[2]['id']):
        raise DomainError(422, 'HOP_CAST_PROBE_SCOPE', '此批只驗證單一文字來源、SELECT、數值 CAST。')
    source, selected, cast_node = nodes
    rule = Cast.model_validate(cast_node['parameters']['rule'])
    manifests = {item['capability_id']: item for item in registered_templates()}
    if (cast_node['template_digest'] != digest(manifests['CAST'])
            or cast_node['parameters']['rule_digest'] != digest(rule.model_dump())
            or cast_node['inputs'] != [selected['id']]
            or rule.input != selected['id'] or rule.id != cast_node['id']
            or cast_node['fields_digest'] != digest(cast_node['fields'])):
        raise DomainError(409, 'HOP_CAST_PLAN_INTEGRITY', 'CAST 規則與欄位綁定待核對。')
    fields = [FieldInput.model_validate(item) for item in selected['fields']]
    if any(field.type != 'STRING' for field in fields):
        raise DomainError(422, 'HOP_STRING_PROBE_SCOPE', '此批僅驗證文字來源的數值 CAST。')
    names = [field.name for field in fields]
    conversions = {item.field.name: item for item in rule.conversions}
    if (len(conversions) != len(rule.conversions)
            or any(name not in names or conversion.field.type not in {'INT64', 'DECIMAL'}
                   or (conversion.field.type == 'INT64' and conversion.rounding != 'ERROR')
                   for name, conversion in conversions.items())):
        raise DomainError(422, 'HOP_CAST_TYPE_SCOPE', '此批僅驗證文字轉精確整數或小數。')
    expected = [conversions.get(field.name).field.model_dump() if field.name in conversions
                else field.model_dump() for field in fields]
    if cast_node['fields'] != expected:
        raise DomainError(409, 'HOP_CAST_FIELDS_CHANGED', 'CAST 輸出欄位待核對。')
    projected = deepcopy(plan)
    projected['nodes'] = [source, selected]
    projected['output'] = selected['id']
    projected['plan_digest'] = digest({k: v for k, v in projected.items() if k != 'plan_digest'})
    root = ET.fromstring(select_probe_hpl(projected))
    transform = _transform('decode')
    _set(transform, 'name', 'Cast numeric fields')
    _set(transform, 'clear_result_fields', 'Y')
    transform.find('definitions/definition/class_source').text = _java_source(fields, conversions)
    output_fields = transform.find('fields')
    output_fields.clear()
    for field in expected:
        item = ET.SubElement(output_fields, 'field')
        hop_type = {'STRING': 'String', 'INT64': 'Integer', 'DECIMAL': 'BigNumber'}[field['type']]
        for key, value in {'field_name': field['name'], 'field_type': hop_type,
                           'field_length': '-1',
                           'field_precision': field['scale'] if field['type'] == 'DECIMAL' else '-1'}.items():
            _set(item, key, value)
    serializer = _transform('decode')
    _set(serializer, 'name', 'Verify typed values')
    _set(serializer, 'clear_result_fields', 'Y')
    serializer.find('definitions/definition/class_source').text = _serializer_source(expected)
    serial_fields = serializer.find('fields')
    serial_fields.clear()
    for field in expected:
        item = ET.SubElement(serial_fields, 'field')
        for key, value in {'field_name': field['name'], 'field_type': 'String',
                           'field_length': '-1', 'field_precision': '-1'}.items():
            _set(item, key, value)
    order = root.find('order')
    for hop in order.findall('hop'):
        if hop.findtext('from') == 'Select fields' and hop.findtext('to') == 'Probe output':
            order.remove(hop)
            break
    for before, after in [('Select fields', 'Cast numeric fields'),
                          ('Cast numeric fields', 'Verify typed values'),
                          ('Verify typed values', 'Probe output')]:
        hop = ET.SubElement(order, 'hop')
        _set(hop, 'from', before)
        _set(hop, 'to', after)
        _set(hop, 'enabled', 'Y')
    root.extend([transform, serializer])
    _set(root.find('info'), 'name', 'etl_numeric_cast_probe')
    ET.indent(root)
    return ET.tostring(root, encoding='utf-8', xml_declaration=True)
