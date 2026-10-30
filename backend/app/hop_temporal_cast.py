"""Bounded BOOLEAN/DATE/DATETIME CAST probe using pinned Hop 2.12 transforms.

Only synthetic output is produced. The product renderer remains closed.
DATE/DATETIME stay validated ISO strings to preserve their timezone meaning.
"""
from copy import deepcopy
from xml.etree import ElementTree as ET

from app.capability_compiler import PLAN_VERSION, registered_templates
from app.contracts import DomainError, digest
from app.design_contract import Cast
from app.hop_basic_transform import _java_names, _transform
from app.hop_source_template import _set
from app.hop_typed_source import _zone_literal, typed_source_select_probe_hpl
from app.source_contracts import FieldInput

_SUPPORTED = {
    ('STRING', 'BOOLEAN'), ('STRING', 'DATE'), ('STRING', 'DATETIME'),
    ('DATE', 'DATETIME'), ('DATETIME', 'DATE'), ('DATETIME', 'DATETIME'),
    ('BOOLEAN', 'STRING'),
}
_HOP_TYPES = {'STRING': 'String', 'BOOLEAN': 'Boolean', 'DATE': 'String', 'DATETIME': 'String'}


def _java_source(fields, conversions):
    names = _java_names(fields)
    statements = []
    for index, source in enumerate(fields):
        conversion = conversions.get(source.name)
        target = conversion.field if conversion else source
        name = f'names[{index}]'
        if source.type == 'BOOLEAN':
            original = f'(java.lang.Boolean)get(Fields.In,{name}).getBoolean(row)'
        else:
            original = f'get(Fields.In,{name}).getString(row)'
        statements.append(f'Object value{index}={original};')
        if not target.nullable:
            statements.append(f'if(value{index}==null) throw new HopException('
                              f'"CAST_NULL_NOT_ALLOWED row="+inputRow+" field_index={index}");')
        if conversion is None:
            expression = f'value{index}'
        elif source.type == 'STRING' and target.type == 'BOOLEAN':
            expression = f'toBoolean((String)value{index},{index})'
        elif source.type == 'STRING' and target.type == 'DATE':
            expression = f'toDate((String)value{index},{index})'
        elif source.type == 'STRING' and target.type == 'DATETIME':
            expression = (f'toDateTime((String)value{index},zone("{_zone_literal(target.timezone)}"),'
                          f'{index})')
        elif source.type == 'DATE' and target.type == 'DATETIME':
            expression = (f'dateToDateTime((String)value{index},zone("{_zone_literal(target.timezone)}"),'
                          f'{index})')
        elif source.type == 'DATETIME' and target.type == 'DATE':
            expression = (f'dateTimeToDate((String)value{index},zone("{_zone_literal(source.timezone)}"),'
                          f'{index})')
        elif source.type == 'DATETIME' and target.type == 'DATETIME':
            expression = (f'dateTimeToZone((String)value{index},zone("{_zone_literal(target.timezone)}"),'
                          f'{index})')
        else:
            expression = f'value{index}==null?null:((java.lang.Boolean)value{index}).toString()'
        statements.append(f'out[{index}]={expression};')
    return (r'''
private long inputRow=0;
private String[] names=new String[]{'''+names+r'''};
private String zone(String value) {
 return new String(java.util.Base64.getDecoder().decode(value),java.nio.charset.StandardCharsets.UTF_8);
}
private Boolean toBoolean(String value,int fieldIndex) throws HopException {
 if(value==null) return null;
 if(!value.equals("true") && !value.equals("false"))
   throw new HopException("CAST_BOOLEAN_INVALID row="+inputRow+" field_index="+fieldIndex);
 return Boolean.valueOf(value);
}
private String toDate(String value,int fieldIndex) throws HopException {
 if(value==null) return null;
 if(!value.matches("[0-9]{4}-[0-9]{2}-[0-9]{2}"))
   throw new HopException("CAST_DATE_INVALID row="+inputRow+" field_index="+fieldIndex);
 try {return java.time.LocalDate.parse(value).toString();}
 catch(RuntimeException e) {throw new HopException("CAST_DATE_INVALID row="+inputRow+" field_index="+fieldIndex);}
}
private String canonical(java.time.LocalDateTime local,java.time.ZoneOffset offset) {
 String result=String.format(java.util.Locale.ROOT,"%04d-%02d-%02dT%02d:%02d:%02d",
   local.getYear(),local.getMonthValue(),local.getDayOfMonth(),local.getHour(),local.getMinute(),local.getSecond());
 if(local.getNano()!=0) result+=String.format(java.util.Locale.ROOT,".%06d",local.getNano()/1000);
 int seconds=offset.getTotalSeconds(); int magnitude=Math.abs(seconds);
 return result+String.format(java.util.Locale.ROOT,"%s%02d:%02d",seconds<0?"-":"+",magnitude/3600,(magnitude%3600)/60);
}
private String toDateTime(String value,String zoneName,int fieldIndex) throws HopException {
 if(value==null) return null;
 if(!value.matches("[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\\.[0-9]{1,6})?(Z|[+-][0-9]{2}:[0-9]{2})?"))
   throw new HopException("CAST_DATETIME_INVALID row="+inputRow+" field_index="+fieldIndex);
 try {
   java.time.ZoneId zone=java.time.ZoneId.of(zoneName);
   java.time.LocalDateTime local; java.time.ZoneOffset offset;
   if(value.endsWith("Z") || value.matches(".*[+-][0-9]{2}:[0-9]{2}$")) {
     java.time.OffsetDateTime supplied=java.time.OffsetDateTime.parse(value);
     local=supplied.toLocalDateTime(); offset=supplied.getOffset();
     if(!zone.getRules().getOffset(supplied.toInstant()).equals(offset)) throw new IllegalArgumentException();
   } else {
     local=java.time.LocalDateTime.parse(value);
     java.util.List valid=zone.getRules().getValidOffsets(local);
     if(valid.size()!=1) throw new IllegalArgumentException();
     offset=(java.time.ZoneOffset)valid.get(0);
   }
   if(local.getYear()<1 || local.getYear()>9999 || offset.getTotalSeconds()%60!=0) throw new IllegalArgumentException();
   return canonical(local,offset);
 } catch(RuntimeException e) {throw new HopException("CAST_DATETIME_INVALID row="+inputRow+" field_index="+fieldIndex);}
}
private String dateToDateTime(String value,String zoneName,int fieldIndex) throws HopException {
 if(value==null) return null;
 return toDateTime(value+"T00:00:00",zoneName,fieldIndex);
}
private String dateTimeToDate(String value,String zoneName,int fieldIndex) throws HopException {
 if(value==null) return null;
 try {return java.time.OffsetDateTime.parse(value).atZoneSameInstant(java.time.ZoneId.of(zoneName))
   .toLocalDate().toString();}
 catch(RuntimeException e) {throw new HopException("CAST_DATETIME_INVALID row="+inputRow+" field_index="+fieldIndex);}
}
private String dateTimeToZone(String value,String zoneName,int fieldIndex) throws HopException {
 if(value==null) return null;
 try {
   java.time.ZonedDateTime shifted=java.time.OffsetDateTime.parse(value)
     .atZoneSameInstant(java.time.ZoneId.of(zoneName));
   return canonical(shifted.toLocalDateTime(),shifted.getOffset());
 } catch(RuntimeException e) {throw new HopException("CAST_DATETIME_INVALID row="+inputRow+" field_index="+fieldIndex);}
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
        kind = 'java.lang.Boolean' if field.type == 'BOOLEAN' else 'java.lang.String'
        statements.append(f'if(row[{index}]!=null && !(row[{index}] instanceof {kind})) '
                          f'throw new HopException("CAST_TYPE_MISMATCH field_index={index}");')
        statements.append(f'out[{index}]=row[{index}]==null?null:row[{index}].toString();')
    return (r'''
public boolean processRow() throws HopException {
 Object[] row=getRow(); if(row==null){setOutputDone();return false;}
 Object[] out=new Object[row.length];
 '''+'\n '.join(statements)+r'''
 putRow(data.outputRowMeta,out); return true;
}
''')


def temporal_cast_probe_hpl(plan: dict) -> bytes:
    """Render typed source -> SELECT -> bounded boolean/date CAST QA pipeline."""
    if (plan.get('plan_version') != PLAN_VERSION or plan.get('execution_ready') is not False
            or plan.get('artifact_status') != 'NOT_RENDERED'
            or digest({k: v for k, v in plan.items() if k != 'plan_digest'}) != plan.get('plan_digest')):
        raise DomainError(409, 'COMPILER_PLAN_INTEGRITY', '編譯計畫完整性待核對。')
    nodes = plan.get('nodes', [])
    if (len(nodes) != 3 or nodes[0].get('capability_id') not in {'SOURCE_CSV', 'SOURCE_XLSX'}
            or nodes[1].get('capability_id') != 'SELECT' or nodes[2].get('capability_id') != 'CAST'
            or plan.get('output') != nodes[2].get('id')):
        raise DomainError(422, 'HOP_TEMPORAL_CAST_SCOPE', '此批只驗證單一來源、SELECT、日期及布林 CAST。')
    source, selected, cast_node = nodes
    rule = Cast.model_validate(cast_node['parameters']['rule'])
    manifests = {item['capability_id']: item for item in registered_templates()}
    if (cast_node['template_digest'] != digest(manifests['CAST'])
            or cast_node['parameters']['rule_digest'] != digest(rule.model_dump())
            or cast_node['inputs'] != [selected['id']]
            or rule.input != selected['id'] or rule.id != cast_node['id']
            or cast_node['fields_digest'] != digest(cast_node['fields'])):
        raise DomainError(409, 'HOP_TEMPORAL_PLAN_INTEGRITY', 'CAST 規則與欄位綁定待核對。')
    fields = [FieldInput.model_validate(item) for item in selected['fields']]
    names = [field.name for field in fields]
    conversions = {item.field.name: item for item in rule.conversions}
    if (len(conversions) != len(rule.conversions)
            or any(name not in names or (fields[names.index(name)].type, conversion.field.type) not in _SUPPORTED
                   or conversion.rounding != 'ERROR' for name, conversion in conversions.items())
            or any(field.type not in _HOP_TYPES for field in fields)):
        raise DomainError(422, 'HOP_TEMPORAL_CAST_TYPE_SCOPE', '此批僅驗證固定布林與日期轉型組合。')
    expected = [conversions[field.name].field if field.name in conversions else field for field in fields]
    if cast_node['fields'] != [field.model_dump() for field in expected]:
        raise DomainError(409, 'HOP_TEMPORAL_FIELDS_CHANGED', 'CAST 輸出欄位待核對。')
    projected = deepcopy(plan)
    projected['nodes'] = [source, selected]
    projected['output'] = selected['id']
    projected['plan_digest'] = digest({k: v for k, v in projected.items() if k != 'plan_digest'})
    root = ET.fromstring(typed_source_select_probe_hpl(projected))
    order = root.find('order')
    for hop in order.findall('hop'):
        if hop.findtext('to') == 'Verify typed source' or hop.findtext('from') == 'Verify typed source':
            order.remove(hop)
    for transform in root.findall('transform'):
        if transform.findtext('name') == 'Verify typed source':
            root.remove(transform)
    transform = _transform('decode')
    _set(transform, 'name', 'Cast temporal fields')
    _set(transform, 'clear_result_fields', 'Y')
    transform.find('definitions/definition/class_source').text = _java_source(fields, conversions)
    output_fields = transform.find('fields')
    output_fields.clear()
    for field in expected:
        item = ET.SubElement(output_fields, 'field')
        for key, value in {'field_name': field.name, 'field_type': _HOP_TYPES[field.type],
                           'field_length': '-1', 'field_precision': '-1'}.items():
            _set(item, key, value)
    serializer = _transform('decode')
    _set(serializer, 'name', 'Verify cast values')
    _set(serializer, 'clear_result_fields', 'Y')
    serializer.find('definitions/definition/class_source').text = _serializer_source(expected)
    serial_fields = serializer.find('fields')
    serial_fields.clear()
    for field in expected:
        item = ET.SubElement(serial_fields, 'field')
        for key, value in {'field_name': field.name, 'field_type': 'String',
                           'field_length': '-1', 'field_precision': '-1'}.items():
            _set(item, key, value)
    output = next(item for item in root.findall('transform') if item.findtext('name') == 'Probe output')
    output_fields = output.find('fields')
    output_fields.clear()
    for field in expected:
        item = ET.SubElement(output_fields, 'field')
        for key, value in {'name': field.name, 'type': 'String', 'format': '',
                           'currency': '', 'decimal': '', 'group': '',
                           'nullif': '__P3_NULL__', 'trim_type': 'none',
                           'length': '-1', 'precision': '-1'}.items():
            _set(item, key, value)
    for before, after in [('Select typed fields', 'Cast temporal fields'),
                          ('Cast temporal fields', 'Verify cast values'),
                          ('Verify cast values', 'Probe output')]:
        hop = ET.SubElement(order, 'hop')
        for key, value in {'from': before, 'to': after, 'enabled': 'Y'}.items():
            _set(hop, key, value)
    root.extend([transform, serializer])
    _set(root.find('info'), 'name', 'etl_temporal_cast_probe')
    ET.indent(root)
    return ET.tostring(root, encoding='utf-8', xml_declaration=True)
