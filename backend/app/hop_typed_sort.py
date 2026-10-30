"""Isolated six-type SORT probe from pinned Hop 2.12 transforms.

The product renderer stays closed. SortRows receives explicit sortable keys and
an input sequence for deterministic ties; only a synthetic tmpfs sink exists.
"""
from copy import deepcopy
from xml.etree import ElementTree as ET

from app.capability_compiler import PLAN_VERSION, registered_templates
from app.contracts import DomainError, digest
from app.design_contract import Sort
from app.hop_basic_transform import _transform
from app.hop_sort_transform import _RESERVED, _sort_transform
from app.hop_source_template import _set
from app.hop_typed_source import typed_source_select_probe_hpl
from app.source_contracts import FieldInput

_TYPES = {'STRING', 'INT64', 'DECIMAL', 'BOOLEAN', 'DATE', 'DATETIME'}


def _java_source(order, fields):
    indexes = {field.name: index for index, field in enumerate(fields)}
    lines = []
    for position, item in enumerate(order):
        index = indexes[item.field]
        field = fields[index]
        null_rank = '0' if item.nulls == 'FIRST' else '1'
        nonnull_rank = '1' if item.nulls == 'FIRST' else '0'
        scale = field.scale if field.type == 'DECIMAL' else 0
        lines.extend([
            f'out[row.length+{2*position}]=row[{index}]==null?"{null_rank}":"{nonnull_rank}";',
            (f'out[row.length+{2*position+1}]=row[{index}]==null?"":'
             f'key(row[{index}],"{field.type}",{scale},{index});'),
        ])
    return (r'''
private long sequence=0;
private String unicodeKey(String value) {
 StringBuilder result=new StringBuilder();
 for(int offset=0;offset<value.length();) {
   int cp=value.codePointAt(offset);
   result.append(String.format(java.util.Locale.ROOT,"%06X",cp));
   offset+=java.lang.Character.charCount(cp);
 }
 return result.toString();
}
private String key(Object value,String type,int scale,int fieldIndex) throws HopException {
 try {
   switch(type) {
     case "STRING":
       if(!(value instanceof String)) break;
       return unicodeKey((String)value);
     case "INT64":
       if(!(value instanceof Long)) break;
       return String.format(java.util.Locale.ROOT,"%016X",((Long)value).longValue()^Long.MIN_VALUE);
     case "DECIMAL":
       if(!(value instanceof java.math.BigDecimal)) break;
       java.math.BigInteger unscaled=((java.math.BigDecimal)value)
         .setScale(scale,java.math.RoundingMode.UNNECESSARY).unscaledValue();
       java.math.BigInteger shifted=unscaled.add(java.math.BigInteger.TEN.pow(38));
       if(shifted.signum()<0 || shifted.compareTo(java.math.BigInteger.TEN.pow(38).multiply(java.math.BigInteger.valueOf(2)))>=0)
         throw new IllegalArgumentException();
       return String.format(java.util.Locale.ROOT,"%039d",shifted);
     case "BOOLEAN":
       if(!(value instanceof Boolean)) break;
       return ((Boolean)value)?"1":"0";
     case "DATE":
       if(!(value instanceof String)) break;
       java.time.LocalDate day=java.time.LocalDate.parse((String)value);
       return String.format(java.util.Locale.ROOT,"%04d%02d%02d",
         day.getYear(),day.getMonthValue(),day.getDayOfMonth());
     case "DATETIME":
       if(!(value instanceof String)) break;
       java.time.Instant instant=java.time.OffsetDateTime.parse((String)value).toInstant();
       return String.format(java.util.Locale.ROOT,"%016X%09d",
         instant.getEpochSecond()^Long.MIN_VALUE,instant.getNano());
   }
 } catch(RuntimeException e) {
   throw new HopException("SORT_VALUE_INVALID field_index="+fieldIndex);
 }
 throw new HopException("SORT_TYPE_MISMATCH field_index="+fieldIndex);
}
public boolean processRow() throws HopException {
 Object[] row=getRow(); if(row==null){setOutputDone();return false;}
 Object[] out=java.util.Arrays.copyOf(row,row.length+'''+str(2*len(order)+1)+r''');
 '''+'\n '.join(lines)+f'''
 out[row.length+{2*len(order)}]=String.format(java.util.Locale.ROOT,"%020d",sequence++);
 putRow(data.outputRowMeta,out); return true;
}}
''')


def typed_sort_probe_hpl(plan: dict) -> bytes:
    """Render typed source -> SELECT -> stable SORT synthetic QA pipeline."""
    if (plan.get('plan_version') != PLAN_VERSION or plan.get('execution_ready') is not False
            or plan.get('artifact_status') != 'NOT_RENDERED'
            or digest({k: v for k, v in plan.items() if k != 'plan_digest'}) != plan.get('plan_digest')):
        raise DomainError(409, 'COMPILER_PLAN_INTEGRITY', '編譯計畫完整性待核對。')
    nodes = plan.get('nodes', [])
    if (len(nodes) != 3 or nodes[0].get('capability_id') not in {'SOURCE_CSV', 'SOURCE_XLSX'}
            or nodes[1].get('capability_id') != 'SELECT'
            or nodes[2].get('capability_id') != 'SORT'
            or plan.get('output') != nodes[2].get('id')):
        raise DomainError(422, 'HOP_TYPED_SORT_SCOPE', '此批只驗證單一型別來源、SELECT、SORT。')
    source, selected, sorted_node = nodes
    rule = Sort.model_validate(sorted_node['parameters']['rule'])
    manifests = {item['capability_id']: item for item in registered_templates()}
    if (sorted_node['template_digest'] != digest(manifests['SORT'])
            or sorted_node['parameters']['rule_digest'] != digest(rule.model_dump())
            or sorted_node['inputs'] != [selected['id']]
            or rule.input != selected['id'] or rule.id != sorted_node['id']
            or sorted_node['fields'] != selected['fields']
            or sorted_node['fields_digest'] != digest(sorted_node['fields'])):
        raise DomainError(409, 'HOP_TYPED_SORT_PLAN_INTEGRITY', 'SORT 規則與欄位綁定待核對。')
    fields = [FieldInput.model_validate(item) for item in selected['fields']]
    names = [field.name for field in fields]
    if (any(field.type not in _TYPES or field.name.startswith(_RESERVED) for field in fields)
            or len(rule.order) > 16
            or len({item.field for item in rule.order}) != len(rule.order)
            or any(item.field not in names for item in rule.order)):
        raise DomainError(422, 'HOP_TYPED_SORT_FIELD_SCOPE', 'SORT 欄位、順序及保留名稱待核對。')
    projected = deepcopy(plan)
    projected['nodes'] = [source, selected]
    projected['output'] = selected['id']
    projected['plan_digest'] = digest({k: v for k, v in projected.items() if k != 'plan_digest'})
    root = ET.fromstring(typed_source_select_probe_hpl(projected))
    generator = _transform('decode')
    _set(generator, 'name', 'Build typed sort keys')
    _set(generator, 'clear_result_fields', 'N')
    generator.find('definitions/definition/class_source').text = _java_source(rule.order, fields)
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
    order = root.find('order')
    for hop in order.findall('hop'):
        if hop.findtext('from') == 'Select typed fields' and hop.findtext('to') == 'Verify typed source':
            order.remove(hop)
            break
    for before, after in [('Select typed fields', 'Build typed sort keys'),
                          ('Build typed sort keys', 'Sort typed rows'),
                          ('Sort typed rows', 'Keep typed result fields'),
                          ('Keep typed result fields', 'Verify typed source')]:
        hop = ET.SubElement(order, 'hop')
        for key, value in {'from': before, 'to': after, 'enabled': 'Y'}.items():
            _set(hop, key, value)
    root.extend([generator, sort, final])
    _set(root.find('info'), 'name', 'etl_typed_sort_probe')
    ET.indent(root)
    return ET.tostring(root, encoding='utf-8', xml_declaration=True)
