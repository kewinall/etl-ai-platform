"""Isolated six-type source/SELECT probe from pinned Hop 2.12 samples.

Numeric and boolean values use Hop metadata. DATE/DATETIME are validated and
canonicalized as ISO strings so their offset is retained without JVM defaults.
Only a synthetic tmpfs CSV sink is emitted; the product renderer stays closed.
"""
import base64
from xml.etree import ElementTree as ET

from app.capability_compiler import registered_templates
from app.contracts import DomainError, digest
from app.design_contract import Select
from app.hop_basic_transform import _java_names, _transform
from app.hop_source_template import _set, source_probe_hpl
from app.source_contracts import ContractInput

_HOP_TYPES = {'STRING': 'String', 'INT64': 'Integer', 'DECIMAL': 'BigNumber',
              'BOOLEAN': 'Boolean', 'DATE': 'String', 'DATETIME': 'String'}


def _zone_literal(value):
    return base64.b64encode(value.encode('utf-8')).decode('ascii')


def _decoder_source(fields):
    names = _java_names(fields)
    statements = []
    for index, field in enumerate(fields):
        statements.append(f'String v{index}=decodeMarker(get(Fields.In,names[{index}]).getString(row),{index});')
        if not field.nullable:
            statements.append(f'if(v{index}==null) throw new HopException('
                              f'"SOURCE_NULL_NOT_ALLOWED row="+inputRow+" field_index={index}");')
        if field.type == 'STRING':
            if field.length is not None:
                statements.append(f'if(v{index}!=null && v{index}.codePointCount(0,v{index}.length())>{field.length}) '
                                  f'throw new HopException("SOURCE_LENGTH_EXCEEDED row="+inputRow+" field_index={index}");')
            if field.byte_length is not None:
                statements.append(f'if(v{index}!=null && v{index}.getBytes(java.nio.charset.StandardCharsets.UTF_8).length>{field.byte_length}) '
                                  f'throw new HopException("SOURCE_BYTES_EXCEEDED row="+inputRow+" field_index={index}");')
            expression = f'v{index}'
        elif field.type == 'INT64':
            expression = f'toLong(v{index},{index})'
        elif field.type == 'DECIMAL':
            expression = f'toDecimal(v{index},{field.precision},{field.scale},{index})'
        elif field.type == 'BOOLEAN':
            expression = f'toBoolean(v{index},{index})'
        elif field.type == 'DATE':
            expression = f'toDate(v{index},{index})'
        else:
            expression = f'toDateTime(v{index},decodeZone("{_zone_literal(field.timezone)}"),{index})'
        statements.append(f'out[{index}]={expression};')
    return (r'''
private long inputRow=0;
private String[] names=new String[]{'''+names+r'''};
private String decodeZone(String encoded) {
 return new String(java.util.Base64.getDecoder().decode(encoded),java.nio.charset.StandardCharsets.UTF_8);
}
private String decodeMarker(String value,int fieldIndex) throws HopException {
 if(value==null || value.length()==0 || value.equals("\\N")) return null;
 if(value.startsWith("\\\\")) return value.substring(1);
 if(value.equals("\\E")) return "";
 if(value.startsWith("\\")) throw new HopException("SOURCE_ESCAPE_INVALID row="+inputRow+" field_index="+fieldIndex);
 return value;
}
private Long toLong(String value,int fieldIndex) throws HopException {
 if(value==null) return null;
 if(!value.matches("[+-]?[0-9]{1,19}")) throw new HopException("SOURCE_INTEGER_INVALID row="+inputRow+" field_index="+fieldIndex);
 try {return Long.valueOf(value);}
 catch(NumberFormatException e) {throw new HopException("SOURCE_INTEGER_OVERFLOW row="+inputRow+" field_index="+fieldIndex);}
}
private java.math.BigDecimal toDecimal(String value,int precision,int scale,int fieldIndex) throws HopException {
 if(value==null) return null;
 if(value.length()>128 || !value.matches("[+-]?[0-9]+(\\.[0-9]+)?"))
   throw new HopException("SOURCE_DECIMAL_INVALID row="+inputRow+" field_index="+fieldIndex);
 java.math.BigDecimal number;
 try {number=new java.math.BigDecimal(value).setScale(scale,java.math.RoundingMode.UNNECESSARY);}
 catch(ArithmeticException e) {throw new HopException("SOURCE_DECIMAL_ROUNDING_REQUIRED row="+inputRow+" field_index="+fieldIndex);}
 if(number.abs().compareTo(java.math.BigDecimal.TEN.pow(precision-scale))>=0)
   throw new HopException("SOURCE_DECIMAL_OVERFLOW row="+inputRow+" field_index="+fieldIndex);
 return number.signum()==0?number.abs():number;
}
private Boolean toBoolean(String value,int fieldIndex) throws HopException {
 if(value==null) return null;
 if(!value.equals("true") && !value.equals("false"))
   throw new HopException("SOURCE_BOOLEAN_INVALID row="+inputRow+" field_index="+fieldIndex);
 return Boolean.valueOf(value);
}
private String toDate(String value,int fieldIndex) throws HopException {
 if(value==null) return null;
 if(!value.matches("[0-9]{4}-[0-9]{2}-[0-9]{2}"))
   throw new HopException("SOURCE_DATE_INVALID row="+inputRow+" field_index="+fieldIndex);
 try {
   java.time.LocalDate day=java.time.LocalDate.parse(value);
   if(day.getYear()<1 || day.getYear()>9999) throw new IllegalArgumentException();
   return day.toString();
 } catch(RuntimeException e) {throw new HopException("SOURCE_DATE_INVALID row="+inputRow+" field_index="+fieldIndex);}
}
private String canonicalTime(java.time.LocalDateTime local,java.time.ZoneOffset offset) {
 String result=String.format(java.util.Locale.ROOT,"%04d-%02d-%02dT%02d:%02d:%02d",
   local.getYear(),local.getMonthValue(),local.getDayOfMonth(),local.getHour(),local.getMinute(),local.getSecond());
 if(local.getNano()!=0) result+=String.format(java.util.Locale.ROOT,".%06d",local.getNano()/1000);
 int seconds=offset.getTotalSeconds(); int magnitude=Math.abs(seconds);
 return result+String.format(java.util.Locale.ROOT,"%s%02d:%02d",seconds<0?"-":"+",magnitude/3600,(magnitude%3600)/60);
}
private String toDateTime(String value,String zoneName,int fieldIndex) throws HopException {
 if(value==null) return null;
 if(!value.matches("[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\\.[0-9]{1,6})?(Z|[+-][0-9]{2}:[0-9]{2})?"))
   throw new HopException("SOURCE_DATETIME_INVALID row="+inputRow+" field_index="+fieldIndex);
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
   return canonicalTime(local,offset);
 } catch(RuntimeException e) {throw new HopException("SOURCE_DATETIME_INVALID row="+inputRow+" field_index="+fieldIndex);}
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
        if field.type == 'DECIMAL':
            kind, expression = 'java.math.BigDecimal', f'((java.math.BigDecimal)row[{index}]).toPlainString()'
        elif field.type == 'INT64':
            kind, expression = 'java.lang.Long', f'((java.lang.Long)row[{index}]).toString()'
        elif field.type == 'BOOLEAN':
            kind, expression = 'java.lang.Boolean', f'((java.lang.Boolean)row[{index}]).toString()'
        else:
            kind, expression = 'java.lang.String', f'(String)row[{index}]'
        statements.append(f'if(row[{index}]!=null && !(row[{index}] instanceof {kind})) '
                          f'throw new HopException("SOURCE_TYPE_MISMATCH field_index={index}");')
        statements.append(f'out[{index}]=row[{index}]==null?null:{expression};')
    return (r'''
public boolean processRow() throws HopException {
 Object[] row=getRow(); if(row==null){setOutputDone();return false;}
 Object[] out=new Object[row.length];
 '''+'\n '.join(statements)+r'''
 putRow(data.outputRowMeta,out); return true;
}
''')


def typed_source_select_probe_hpl(plan: dict) -> bytes:
    """Render one source -> typed decode -> SELECT -> typed QA serializer."""
    nodes = plan.get('nodes', [])
    if (len(nodes) != 2 or nodes[0].get('capability_id') not in {'SOURCE_CSV', 'SOURCE_XLSX'}
            or nodes[1].get('capability_id') != 'SELECT' or plan.get('output') != nodes[1].get('id')):
        raise DomainError(422, 'HOP_TYPED_PROBE_SCOPE', '此批只驗證單一來源與 SELECT。')
    source, selected = nodes
    root = ET.fromstring(source_probe_hpl(plan, source['id']))
    manifests = {item['capability_id']: item for item in registered_templates()}
    rule = Select.model_validate(selected['parameters']['rule'])
    if (selected['template_digest'] != digest(manifests['SELECT'])
            or selected['parameters']['rule_digest'] != digest(rule.model_dump())
            or selected['inputs'] != [source['id']]
            or rule.input != source['id'] or rule.id != selected['id']
            or plan['target']['target_digest'] != digest(plan['target']['spec'])
            or plan['target']['template_digest'] != digest(manifests['TARGET_APPEND'])):
        raise DomainError(409, 'HOP_TYPED_PLAN_INTEGRITY', '來源、SELECT 或目標綁定待核對。')
    contract = ContractInput.model_validate(source['parameters']['contract'])
    originals = {field.name: field for field in contract.fields}
    if len({item.source for item in rule.columns}) != len(rule.columns):
        raise DomainError(422, 'HOP_TYPED_SELECT_SCOPE', '此批不複製相同來源欄位。')
    if any(item.source not in originals for item in rule.columns):
        raise DomainError(409, 'HOP_TYPED_FIELDS_CHANGED', 'SELECT 來源欄位待核對。')
    expected = [originals[item.source].model_copy(update={'name': item.target}) for item in rule.columns]
    if (selected['fields'] != [field.model_dump() for field in expected]
            or selected['fields_digest'] != digest(selected['fields'])):
        raise DomainError(409, 'HOP_TYPED_FIELDS_CHANGED', 'SELECT 輸出欄位待核對。')
    decoder = _transform('decode')
    _set(decoder, 'name', 'Decode typed source')
    _set(decoder, 'clear_result_fields', 'Y')
    decoder.find('definitions/definition/class_source').text = _decoder_source(contract.fields)
    decoder_fields = decoder.find('fields')
    decoder_fields.clear()
    for field in contract.fields:
        item = ET.SubElement(decoder_fields, 'field')
        for key, value in {'field_name': field.name, 'field_type': _HOP_TYPES[field.type],
                           'field_length': '-1',
                           'field_precision': field.scale if field.type == 'DECIMAL' else '-1'}.items():
            _set(item, key, value)
    select = _transform('select')
    _set(select, 'name', 'Select typed fields')
    select_fields = select.find('fields')
    select_fields.clear()
    for column in rule.columns:
        item = ET.SubElement(select_fields, 'field')
        _set(item, 'name', column.source)
        _set(item, 'rename', column.target)
    _set(select_fields, 'select_unspecified', 'N')
    serializer = _transform('decode')
    _set(serializer, 'name', 'Verify typed source')
    _set(serializer, 'clear_result_fields', 'Y')
    serializer.find('definitions/definition/class_source').text = _serializer_source(expected)
    serial_fields = serializer.find('fields')
    serial_fields.clear()
    for field in expected:
        item = ET.SubElement(serial_fields, 'field')
        for key, value in {'field_name': field.name, 'field_type': 'String',
                           'field_length': '-1', 'field_precision': '-1'}.items():
            _set(item, key, value)
    output = _transform('output')
    _set(output, 'name', 'Probe output')
    for key, value in {'separator': ',', 'enclosure': '"', 'enclosure_forced': 'Y',
                       'header': 'Y', 'footer': 'N', 'format': 'UNIX', 'encoding': 'UTF-8',
                       'create_parent_folder': 'N', 'add_to_result_filenames': 'N'}.items():
        _set(output, key, value)
    _set(output.find('file'), 'name', '${OUTPUT_BASE}')
    output_fields = output.find('fields')
    output_fields.clear()
    for field in expected:
        item = ET.SubElement(output_fields, 'field')
        for key, value in {'name': field.name, 'type': 'String', 'format': '',
                           'currency': '', 'decimal': '', 'group': '',
                           'nullif': '__P3_NULL__', 'trim_type': 'none',
                           'length': '-1', 'precision': '-1'}.items():
            _set(item, key, value)
    info = root.find('info')
    _set(info, 'name', 'etl_typed_source_probe')
    parameter = ET.SubElement(info.find('parameters'), 'parameter')
    for key, value in {'name': 'OUTPUT_BASE', 'default_value': '',
                       'description': 'Bound synthetic probe output'}.items():
        _set(parameter, key, value)
    order = root.find('order')
    for before, after in [('Read source', 'Decode typed source'),
                          ('Decode typed source', 'Select typed fields'),
                          ('Select typed fields', 'Verify typed source'),
                          ('Verify typed source', 'Probe output')]:
        hop = ET.SubElement(order, 'hop')
        for key, value in {'from': before, 'to': after, 'enabled': 'Y'}.items():
            _set(hop, key, value)
    root.extend([decoder, select, serializer, output])
    ET.indent(root)
    return ET.tostring(root, encoding='utf-8', xml_declaration=True)
