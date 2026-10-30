"""Isolated STRING SORT probe from pinned Hop 2.12 templates.

Generated keys preserve Unicode scalar order, explicit NULL placement and
input order for equal keys. This is synthetic QA, not a production renderer.
"""
import base64
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from xml.etree import ElementTree as ET

from app.capability_compiler import PLAN_VERSION, registered_templates
from app.contracts import DomainError, digest
from app.design_contract import Sort
from app.hop_basic_transform import _transform, select_probe_hpl
from app.hop_source_template import _set

_SORT_TEMPLATE = Path(__file__).with_name('hop_templates') / 'sort-rows-basic.hpl'
_SORT_SHA256 = 'de82456b94f2bb706b6bb54254fe5a0844a89d24d1450fb0175d14c555c710e6'
_RESERVED = '__p3_sort_'


def _sort_transform():
    content = _SORT_TEMPLATE.read_bytes()
    if sha256(content).hexdigest() != _SORT_SHA256:
        raise DomainError(409, 'HOP_TEMPLATE_INTEGRITY', '固定 Hop SortRows 範本完整性待核對。')
    matches = [item for item in ET.fromstring(content).findall('transform')
               if item.findtext('type') == 'SortRows'
               and item.findtext('name') == 'Sort by author, title, genre, publisher']
    if len(matches) != 1:
        raise DomainError(409, 'HOP_TEMPLATE_SHAPE', '固定 Hop SortRows 結構待核對。')
    return deepcopy(matches[0])


def _java_source(order):
    names = ','.join('new String(java.util.Base64.getDecoder().decode("' +
                     base64.b64encode(item.field.encode('utf-8')).decode('ascii') +
                     '"),java.nio.charset.StandardCharsets.UTF_8)' for item in order)
    lines = []
    for index, item in enumerate(order):
        null_rank = ('0' if item.nulls == 'FIRST' else '1')
        nonnull_rank = ('1' if item.nulls == 'FIRST' else '0')
        lines += [
            f'String value{index}=get(Fields.In,names[{index}]).getString(row);',
            f'out[row.length+{index*2}]=value{index}==null?"{null_rank}":"{nonnull_rank}";',
            f'out[row.length+{index*2+1}]=value{index}==null?"":key(value{index});',
        ]
    count = len(order)
    return (r'''
private long sequence=0;
private String[] names=new String[]{'''+names+r'''};
private String key(String value) {
 StringBuilder result=new StringBuilder();
 for(int offset=0;offset<value.length();) {
   int cp=value.codePointAt(offset);
   result.append(String.format(java.util.Locale.ROOT,"%06X",cp));
   offset+=java.lang.Character.charCount(cp);
 }
 return result.toString();
}
public boolean processRow() throws HopException {
 Object[] row=getRow(); if(row==null){setOutputDone();return false;}
 Object[] out=java.util.Arrays.copyOf(row,row.length+'''+str(2*count+1)+r''');
 '''+'\n '.join(lines)+f'''
 out[row.length+{2*count}]=String.format(java.util.Locale.ROOT,"%020d",sequence++);
 putRow(data.outputRowMeta,out); return true;
}}
''')


def sort_probe_hpl(plan: dict) -> bytes:
    """Render one source -> SELECT -> SORT test pipeline, STRING only."""
    if (plan.get('plan_version') != PLAN_VERSION or plan.get('execution_ready') is not False
            or plan.get('artifact_status') != 'NOT_RENDERED'
            or digest({k: v for k, v in plan.items() if k != 'plan_digest'}) != plan.get('plan_digest')):
        raise DomainError(409, 'COMPILER_PLAN_INTEGRITY', '編譯計畫完整性待核對。')
    nodes = plan['nodes']
    if (len(nodes) != 3 or nodes[0]['capability_id'] not in {'SOURCE_CSV', 'SOURCE_XLSX'}
            or nodes[1]['capability_id'] != 'SELECT' or nodes[2]['capability_id'] != 'SORT'
            or plan['output'] != nodes[2]['id']):
        raise DomainError(422, 'HOP_SORT_PROBE_SCOPE', '此批只驗證單一來源、SELECT、SORT。')
    source, selected, sorted_node = nodes
    rule = Sort.model_validate(sorted_node['parameters']['rule'])
    manifests = {item['capability_id']: item for item in registered_templates()}
    if (sorted_node['template_digest'] != digest(manifests['SORT'])
            or sorted_node['parameters']['rule_digest'] != digest(rule.model_dump())
            or sorted_node['inputs'] != [selected['id']]
            or rule.input != selected['id'] or rule.id != sorted_node['id']
            or sorted_node['fields'] != selected['fields']
            or sorted_node['fields_digest'] != digest(sorted_node['fields'])):
        raise DomainError(409, 'HOP_SORT_PLAN_INTEGRITY', 'SORT 規則與欄位綁定待核對。')
    if any(field['type'] != 'STRING' for field in selected['fields']):
        raise DomainError(422, 'HOP_STRING_PROBE_SCOPE', '此批僅驗證文字欄位。')
    names = [field['name'] for field in selected['fields']]
    if (any(name.startswith(_RESERVED) for name in names)
            or len({item.field for item in rule.order}) != len(rule.order)
            or any(item.field not in names for item in rule.order)):
        raise DomainError(422, 'HOP_SORT_FIELD_SCOPE', 'SORT 欄位與保留名稱待核對。')
    projected = deepcopy(plan)
    projected['nodes'] = [source, selected]
    projected['output'] = selected['id']
    projected['plan_digest'] = digest({k: v for k, v in projected.items() if k != 'plan_digest'})
    root = ET.fromstring(select_probe_hpl(projected))
    generator = _transform('decode')
    _set(generator, 'name', 'Build sort keys')
    _set(generator, 'clear_result_fields', 'N')
    generator.find('definitions/definition/class_source').text = _java_source(rule.order)
    fields = generator.find('fields')
    fields.clear()
    sort = _sort_transform()
    _set(sort, 'name', 'Sort rows')
    _set(sort, 'directory', '${java.io.tmpdir}')
    _set(sort, 'unique_rows', 'N')
    sort_fields = sort.find('fields')
    sort_fields.clear()
    for index, item in enumerate(rule.order):
        for suffix, ascending in (('null', 'Y'), ('key', 'Y' if item.direction == 'ASC' else 'N')):
            name = f'{_RESERVED}{suffix}_{index}__'
            output = ET.SubElement(fields, 'field')
            for key, value in {'field_name': name, 'field_type': 'String',
                               'field_length': '-1', 'field_precision': '-1'}.items():
                _set(output, key, value)
            criterion = ET.SubElement(sort_fields, 'field')
            for key, value in {'name': name, 'ascending': ascending,
                               'case_sensitive': 'Y', 'collator_enabled': 'N',
                               'collator_strength': '0', 'presorted': 'N'}.items():
                _set(criterion, key, value)
    name = f'{_RESERVED}sequence__'
    output = ET.SubElement(fields, 'field')
    for key, value in {'field_name': name, 'field_type': 'String',
                       'field_length': '-1', 'field_precision': '-1'}.items():
        _set(output, key, value)
    criterion = ET.SubElement(sort_fields, 'field')
    for key, value in {'name': name, 'ascending': 'Y', 'case_sensitive': 'Y',
                       'collator_enabled': 'N', 'collator_strength': '0', 'presorted': 'N'}.items():
        _set(criterion, key, value)
    final = _transform('select')
    _set(final, 'name', 'Keep result fields')
    final_fields = final.find('fields')
    final_fields.clear()
    for name in names:
        field = ET.SubElement(final_fields, 'field')
        _set(field, 'name', name)
        _set(field, 'rename', name)
    _set(final_fields, 'select_unspecified', 'N')
    order = root.find('order')
    for hop in order.findall('hop'):
        if hop.findtext('from') == 'Select fields' and hop.findtext('to') == 'Probe output':
            order.remove(hop)
            break
    for before, after in [('Select fields', 'Build sort keys'),
                          ('Build sort keys', 'Sort rows'),
                          ('Sort rows', 'Keep result fields'),
                          ('Keep result fields', 'Probe output')]:
        hop = ET.SubElement(order, 'hop')
        _set(hop, 'from', before)
        _set(hop, 'to', after)
        _set(hop, 'enabled', 'Y')
    root.extend([generator, sort, final])
    _set(root.find('info'), 'name', 'etl_sort_probe')
    ET.indent(root)
    return ET.tostring(root, encoding='utf-8', xml_declaration=True)
