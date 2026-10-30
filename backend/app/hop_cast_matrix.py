"""Bounded full six-type CAST matrix probe using pinned Hop 2.12 transforms.

All 20 meaningful P2 type pairs are supported, without arbitrary expressions.
Only synthetic tmpfs output is produced; the product renderer remains closed.
"""
from copy import deepcopy
from xml.etree import ElementTree as ET

from app.capability_compiler import PLAN_VERSION, registered_templates
from app.contracts import DomainError, digest
from app.design_contract import Cast
from app.hop_basic_transform import _transform
from app.hop_source_template import _set
from app.hop_typed_source import (
    _serializer_source,
    _zone_literal,
    typed_source_select_probe_hpl,
)
from app.source_contracts import FieldInput

_ALLOWED = {
    'STRING': {'STRING', 'INT64', 'DECIMAL', 'BOOLEAN', 'DATE', 'DATETIME'},
    'INT64': {'STRING', 'INT64', 'DECIMAL'},
    'DECIMAL': {'STRING', 'INT64', 'DECIMAL'},
    'BOOLEAN': {'STRING', 'BOOLEAN'},
    'DATE': {'STRING', 'DATE', 'DATETIME'},
    'DATETIME': {'STRING', 'DATE', 'DATETIME'},
}
_HOP_TYPES = {'STRING': 'String', 'INT64': 'Integer', 'DECIMAL': 'BigNumber',
              'BOOLEAN': 'Boolean', 'DATE': 'String', 'DATETIME': 'String'}
_JAVA_TYPES = {'STRING': 'java.lang.String', 'INT64': 'java.lang.Long',
               'DECIMAL': 'java.math.BigDecimal', 'BOOLEAN': 'java.lang.Boolean',
               'DATE': 'java.lang.String', 'DATETIME': 'java.lang.String'}


def _expression(source, target, index, rounding):
    value = f'value{index}'
    if target.type == 'STRING':
        length = target.length if target.length is not None else -1
        byte_length = target.byte_length if target.byte_length is not None else -1
        return f'toStringValue({value},"{source.type}",{length},{byte_length},{index})'
    if target.type == 'INT64':
        if source.type == 'STRING':
            return f'toLong((String){value},{index})'
        if source.type == 'DECIMAL':
            return f'decimalToLong((java.math.BigDecimal){value},{index})'
        return value
    if target.type == 'DECIMAL':
        mode = {'ERROR': 'UNNECESSARY', 'HALF_UP': 'HALF_UP',
                'HALF_EVEN': 'HALF_EVEN'}[rounding]
        return (f'toDecimal({value},"{source.type}",{target.precision},{target.scale},'
                f'java.math.RoundingMode.{mode},{index})')
    if target.type == 'BOOLEAN':
        return f'toBoolean((String){value},{index})' if source.type == 'STRING' else value
    if target.type == 'DATE':
        if source.type == 'STRING':
            return f'toDate((String){value},{index})'
        if source.type == 'DATETIME':
            zone = _zone_literal(source.timezone)
            return f'dateTimeToDate((String){value},zone("{zone}"),{index})'
        return value
    zone = _zone_literal(target.timezone)
    if source.type == 'STRING':
        return f'toDateTime((String){value},zone("{zone}"),{index})'
    if source.type == 'DATE':
        return f'dateToDateTime((String){value},zone("{zone}"),{index})'
    return f'dateTimeToZone((String){value},zone("{zone}"),{index})'


def _java_source(fields, conversions):
    statements = []
    for index, source in enumerate(fields):
        conversion = conversions.get(source.name)
        target = conversion.field if conversion else source
        statements.append(f'Object value{index}=row[{index}];')
        statements.append(f'if(value{index}!=null && !(value{index} instanceof {_JAVA_TYPES[source.type]})) '
                          f'throw new HopException("CAST_SOURCE_TYPE_MISMATCH field_index={index}");')
        if not target.nullable:
            statements.append(f'if(value{index}==null) throw new HopException('
                              f'"CAST_NULL_NOT_ALLOWED row="+inputRow+" field_index={index}");')
        expression = (_expression(source, target, index, conversion.rounding) if conversion else
                      f'value{index}')
        statements.append(f'out[{index}]=value{index}==null?null:{expression};')
    return (r'''
private long inputRow=0;
private String zone(String encoded) {
 return new String(java.util.Base64.getDecoder().decode(encoded),java.nio.charset.StandardCharsets.UTF_8);
}
private String toStringValue(Object value,String sourceType,int length,int bytes,int fieldIndex) throws HopException {
 String text=sourceType.equals("DECIMAL")?((java.math.BigDecimal)value).toPlainString():value.toString();
 if(length>=0 && text.codePointCount(0,text.length())>length)
   throw new HopException("CAST_STRING_LENGTH_EXCEEDED row="+inputRow+" field_index="+fieldIndex);
 if(bytes>=0 && text.getBytes(java.nio.charset.StandardCharsets.UTF_8).length>bytes)
   throw new HopException("CAST_STRING_BYTES_EXCEEDED row="+inputRow+" field_index="+fieldIndex);
 return text;
}
private Long toLong(String text,int fieldIndex) throws HopException {
 if(!text.matches("[+-]?[0-9]{1,19}"))
   throw new HopException("CAST_INTEGER_INVALID row="+inputRow+" field_index="+fieldIndex);
 try {return Long.valueOf(text);}
 catch(NumberFormatException e) {throw new HopException("CAST_INTEGER_OVERFLOW row="+inputRow+" field_index="+fieldIndex);}
}
private Long decimalToLong(java.math.BigDecimal number,int fieldIndex) throws HopException {
 if(number.stripTrailingZeros().scale()>0)
   throw new HopException("CAST_INTEGER_ROUNDING_REQUIRED row="+inputRow+" field_index="+fieldIndex);
 try {return number.longValueExact();}
 catch(ArithmeticException e) {throw new HopException("CAST_INTEGER_OVERFLOW row="+inputRow+" field_index="+fieldIndex);}
}
private java.math.BigDecimal toDecimal(Object value,String sourceType,int precision,int scale,
 java.math.RoundingMode rounding,int fieldIndex) throws HopException {
 java.math.BigDecimal number;
 if(sourceType.equals("STRING")) {
   String text=(String)value;
   if(text.length()>128 || !text.matches("[+-]?[0-9]+(\\.[0-9]+)?"))
     throw new HopException("CAST_DECIMAL_INVALID row="+inputRow+" field_index="+fieldIndex);
   number=new java.math.BigDecimal(text);
 } else if(sourceType.equals("INT64")) {
   number=java.math.BigDecimal.valueOf(((Long)value).longValue());
 } else {
   number=(java.math.BigDecimal)value;
 }
 try {number=number.setScale(scale,rounding);}
 catch(ArithmeticException e) {throw new HopException("CAST_DECIMAL_ROUNDING_REQUIRED row="+inputRow+" field_index="+fieldIndex);}
 if(number.abs().compareTo(java.math.BigDecimal.TEN.pow(precision-scale))>=0)
   throw new HopException("CAST_DECIMAL_OVERFLOW row="+inputRow+" field_index="+fieldIndex);
 return number.signum()==0?number.abs():number;
}
private Boolean toBoolean(String value,int fieldIndex) throws HopException {
 if(!value.equals("true") && !value.equals("false"))
   throw new HopException("CAST_BOOLEAN_INVALID row="+inputRow+" field_index="+fieldIndex);
 return Boolean.valueOf(value);
}
private String toDate(String value,int fieldIndex) throws HopException {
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
 return toDateTime(value+"T00:00:00",zoneName,fieldIndex);
}
private String dateTimeToDate(String value,String zoneName,int fieldIndex) throws HopException {
 try {return java.time.OffsetDateTime.parse(value).atZoneSameInstant(java.time.ZoneId.of(zoneName))
   .toLocalDate().toString();}
 catch(RuntimeException e) {throw new HopException("CAST_DATETIME_INVALID row="+inputRow+" field_index="+fieldIndex);}
}
private String dateTimeToZone(String value,String zoneName,int fieldIndex) throws HopException {
 try {
   java.time.ZonedDateTime shifted=java.time.OffsetDateTime.parse(value)
     .atZoneSameInstant(java.time.ZoneId.of(zoneName));
   return canonical(shifted.toLocalDateTime(),shifted.getOffset());
 } catch(RuntimeException e) {throw new HopException("CAST_DATETIME_INVALID row="+inputRow+" field_index="+fieldIndex);}
}
public boolean processRow() throws HopException {
 Object[] row=getRow(); if(row==null){setOutputDone();return false;}
 inputRow++; Object[] out=new Object[row.length];
 '''+'\n '.join(statements)+r'''
 putRow(data.outputRowMeta,out); return true;
}
''')


def cast_matrix_probe_hpl(plan: dict) -> bytes:
    """Render a typed source -> SELECT -> all-pair CAST synthetic QA HPL."""
    if (plan.get('plan_version') != PLAN_VERSION or plan.get('execution_ready') is not False
            or plan.get('artifact_status') != 'NOT_RENDERED'
            or digest({k: v for k, v in plan.items() if k != 'plan_digest'}) != plan.get('plan_digest')):
        raise DomainError(409, 'COMPILER_PLAN_INTEGRITY', '編譯計畫完整性待核對。')
    nodes = plan.get('nodes', [])
    if (len(nodes) != 3 or nodes[0].get('capability_id') not in {'SOURCE_CSV', 'SOURCE_XLSX'}
            or nodes[1].get('capability_id') != 'SELECT'
            or nodes[2].get('capability_id') != 'CAST'
            or plan.get('output') != nodes[2].get('id')):
        raise DomainError(422, 'HOP_CAST_MATRIX_SCOPE', '此批只驗證單一型別來源、SELECT、CAST。')
    source, selected, cast_node = nodes
    rule = Cast.model_validate(cast_node['parameters']['rule'])
    manifests = {item['capability_id']: item for item in registered_templates()}
    if (cast_node['template_digest'] != digest(manifests['CAST'])
            or cast_node['parameters']['rule_digest'] != digest(rule.model_dump())
            or cast_node['inputs'] != [selected['id']]
            or rule.input != selected['id'] or rule.id != cast_node['id']
            or cast_node['fields_digest'] != digest(cast_node['fields'])):
        raise DomainError(409, 'HOP_CAST_MATRIX_PLAN_INTEGRITY', 'CAST 規則與欄位綁定待核對。')
    fields = [FieldInput.model_validate(item) for item in selected['fields']]
    originals = {field.name: field for field in fields}
    conversions = {item.field.name: item for item in rule.conversions}
    if (len(conversions) != len(rule.conversions) or len(conversions) > 32
            or any(name not in originals or conversion.field.type not in _ALLOWED[originals[name].type]
                   or (conversion.field.type != 'DECIMAL' and conversion.rounding != 'ERROR')
                   for name, conversion in conversions.items())):
        raise DomainError(422, 'HOP_CAST_MATRIX_TYPE_SCOPE', 'CAST 型別組合待核對。')
    expected = [conversions[field.name].field if field.name in conversions else field for field in fields]
    if cast_node['fields'] != [field.model_dump() for field in expected]:
        raise DomainError(409, 'HOP_CAST_MATRIX_FIELDS_CHANGED', 'CAST 輸出欄位待核對。')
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
    cast = _transform('decode')
    _set(cast, 'name', 'Cast matrix fields')
    _set(cast, 'clear_result_fields', 'Y')
    cast.find('definitions/definition/class_source').text = _java_source(fields, conversions)
    output_fields = cast.find('fields')
    output_fields.clear()
    for field in expected:
        item = ET.SubElement(output_fields, 'field')
        for key, value in {'field_name': field.name, 'field_type': _HOP_TYPES[field.type],
                           'field_length': '-1',
                           'field_precision': field.scale if field.type == 'DECIMAL' else '-1'}.items():
            _set(item, key, value)
    serializer = _transform('decode')
    _set(serializer, 'name', 'Verify cast matrix')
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
    for before, after in [('Select typed fields', 'Cast matrix fields'),
                          ('Cast matrix fields', 'Verify cast matrix'),
                          ('Verify cast matrix', 'Probe output')]:
        hop = ET.SubElement(order, 'hop')
        for key, value in {'from': before, 'to': after, 'enabled': 'Y'}.items():
            _set(hop, key, value)
    root.extend([cast, serializer])
    _set(root.find('info'), 'name', 'etl_cast_matrix_probe')
    ET.indent(root)
    return ET.tostring(root, encoding='utf-8', xml_declaration=True)
