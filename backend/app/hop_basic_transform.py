"""Bounded Hop 2.12 STRING decode + SELECT probe from pinned templates.

This is an isolated synthetic probe, not an executable ETL candidate. It has
no database metadata and its only sink is a controlled test CSV file.
"""
import base64
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from xml.etree import ElementTree as ET

from app.capability_compiler import registered_templates
from app.contracts import DomainError, digest
from app.design_contract import Select
from app.hop_source_template import _set, source_probe_hpl
from app.source_contracts import ContractInput

_TEMPLATE_DIR = Path(__file__).with_name('hop_templates')
_PINNED = {
    'decode': ('user-defined-java-class-variables.hpl', 'UserDefinedJavaClass',
               'UDJC: get variable sample',
               '23db0d8348d3e925c3147480925ae0be00621048ae5e935cbcb9c275f405f639'),
    'select': ('select-values-basic.hpl', 'SelectValues',
               'Rename, reorder fields',
               'ff4bd62dc9691f7a5c491520676255aba3e181f0ec4347bf15420fa9b44f7c21'),
    'output': ('textfileoutput-tiny-file.hpl', 'TextFileOutput',
               'Write books file',
               '2b62f14e683a79652e32e45935f262abc1d4aff01993a38b171adf37df6e0b18'),
}


def _transform(kind):
    filename, transform_type, name, expected = _PINNED[kind]
    content = (_TEMPLATE_DIR / filename).read_bytes()
    if sha256(content).hexdigest() != expected:
        raise DomainError(409, 'HOP_TEMPLATE_INTEGRITY', '固定 Hop 範本完整性待核對。')
    matches = [item for item in ET.fromstring(content).findall('transform')
               if item.findtext('type') == transform_type and item.findtext('name') == name]
    if len(matches) != 1:
        raise DomainError(409, 'HOP_TEMPLATE_SHAPE', '固定 Hop 範本結構待核對。')
    return deepcopy(matches[0])


def _java_names(fields):
    # User-controlled field names never appear directly in Java source.
    return ','.join('new String(java.util.Base64.getDecoder().decode("' +
                    base64.b64encode(field.name.encode('utf-8')).decode('ascii') +
                    '"),java.nio.charset.StandardCharsets.UTF_8)' for field in fields)


def _decoder_source(fields):
    names = _java_names(fields)
    validations = []
    for index, field in enumerate(fields):
        if not field.nullable:
            validations.append(f'if(v[{index}]==null) throw new HopException("SOURCE_NULL_NOT_ALLOWED row="+inputRow+" field_index={index}");')
        if field.length is not None:
            validations.append(f'if(v[{index}]!=null && v[{index}].codePointCount(0,v[{index}].length())>{field.length}) '
                               f'throw new HopException("SOURCE_LENGTH_EXCEEDED row="+inputRow+" field_index={index}");')
        if field.byte_length is not None:
            validations.append(f'if(v[{index}]!=null && v[{index}].getBytes(java.nio.charset.StandardCharsets.UTF_8).length>{field.byte_length}) '
                               f'throw new HopException("SOURCE_BYTES_EXCEEDED row="+inputRow+" field_index={index}");')
    return (r'''
private long inputRow=0;
private String[] names=new String[]{'''+names+r'''};
private String decode(String v) throws HopException {
 if(v==null || v.length()==0 || v.equals("\\N")) return null;
 if(v.startsWith("\\\\")) return v.substring(1);
 if(v.equals("\\E")) return "";
 if(v.startsWith("\\")) throw new HopException("SOURCE_ESCAPE_INVALID row="+inputRow);
 return v;
}
public boolean processRow() throws HopException {
 Object[] r=getRow(); if(r==null){setOutputDone();return false;}
 inputRow++; String[] v=new String[names.length];
 for(int i=0;i<names.length;i++) {
   try {v[i]=decode(get(Fields.In,names[i]).getString(r));}
   catch(HopException e){throw new HopException("SOURCE_REJECT row="+inputRow+" field_index="+i+" code=SOURCE_ESCAPE_OR_PARSE_INVALID");}
 }
 '''+'\n'.join(validations)+r'''
 Object[] out=new Object[names.length];
 for(int i=0;i<names.length;i++) out[i]=v[i];
 putRow(data.outputRowMeta,out); return true;
}
''')


def select_probe_hpl(plan: dict) -> bytes:
    """Render a one-source, one-SELECT synthetic probe with explicit output."""
    sources = [node for node in plan.get('nodes', [])
               if node.get('capability_id') in {'SOURCE_CSV', 'SOURCE_XLSX'}]
    rules = [node for node in plan.get('nodes', [])
             if node.get('capability_id') not in {'SOURCE_CSV', 'SOURCE_XLSX'}]
    if len(sources) != 1 or len(rules) != 1 or rules[0]['capability_id'] != 'SELECT':
        raise DomainError(422, 'HOP_SELECT_PROBE_SCOPE', '此批只驗證單一來源的 SELECT。')
    source, node = sources[0], rules[0]
    root = ET.fromstring(source_probe_hpl(plan, source['id']))
    rule = Select.model_validate(node['parameters']['rule'])
    manifests = {item['capability_id']: item for item in registered_templates()}
    if (node['template_digest'] != digest(manifests['SELECT'])
            or plan['target']['target_digest'] != digest(plan['target']['spec'])
            or plan['target']['template_digest'] != digest(manifests['TARGET_APPEND'])):
        raise DomainError(409, 'HOP_SELECT_TEMPLATE_INTEGRITY', 'SELECT 範本或目標版本待核對。')
    if (node['parameters']['rule_digest'] != digest(rule.model_dump())
            or node['inputs'] != [source['id']] or plan['output'] != node['id']
            or rule.input != source['id'] or rule.id != node['id']
            or node['fields_digest'] != digest(node['fields'])):
        raise DomainError(409, 'HOP_SELECT_PLAN_INTEGRITY', 'SELECT 計畫與來源綁定不一致。')
    contract = ContractInput.model_validate(source['parameters']['contract'])
    if any(field.type != 'STRING' for field in contract.fields):
        raise DomainError(422, 'HOP_STRING_PROBE_SCOPE', '此批僅驗證文字來源的解碼與選欄。')
    if len({item.source for item in rule.columns}) != len(rule.columns):
        raise DomainError(422, 'HOP_SELECT_DUPLICATE_SOURCE', '此範本尚不能複製同一來源欄位。')
    if [field['name'] for field in node['fields']] != [item.target for item in rule.columns]:
        raise DomainError(409, 'HOP_SELECT_FIELDS_CHANGED', 'SELECT 輸出欄位待核對。')
    decoder = _transform('decode')
    _set(decoder, 'name', 'Decode source')
    _set(decoder, 'clear_result_fields', 'Y')
    decoder.find('definitions/definition/class_source').text = _decoder_source(contract.fields)
    decoder_fields = decoder.find('fields')
    decoder_fields.clear()
    for field in contract.fields:
        item = ET.SubElement(decoder_fields, 'field')
        for key, value in {'field_name': field.name, 'field_type': 'String',
                           'field_length': '-1', 'field_precision': '-1'}.items():
            _set(item, key, value)
    selected = _transform('select')
    _set(selected, 'name', 'Select fields')
    selected_fields = selected.find('fields')
    selected_fields.clear()
    for column in rule.columns:
        item = ET.SubElement(selected_fields, 'field')
        _set(item, 'name', column.source)
        _set(item, 'rename', column.target)
    _set(selected_fields, 'select_unspecified', 'N')
    output = _transform('output')
    _set(output, 'name', 'Probe output')
    for key, value in {'separator': ',', 'enclosure': '"', 'enclosure_forced': 'Y',
                       'header': 'Y', 'footer': 'N', 'format': 'UNIX',
                       'encoding': 'UTF-8', 'create_parent_folder': 'N',
                       'add_to_result_filenames': 'N'}.items():
        _set(output, key, value)
    _set(output.find('file'), 'name', '${OUTPUT_BASE}')
    output_fields = output.find('fields')
    output_fields.clear()
    for column in rule.columns:
        item = ET.SubElement(output_fields, 'field')
        for key, value in {'name': column.target, 'type': 'String',
                           'format': '', 'currency': '', 'decimal': '', 'group': '',
                           'nullif': '__P3_NULL__', 'trim_type': 'none',
                           'length': '-1', 'precision': '-1'}.items():
            _set(item, key, value)
    info = root.find('info')
    _set(info, 'name', 'etl_select_probe')
    parameter = ET.SubElement(info.find('parameters'), 'parameter')
    for key, value in {'name': 'OUTPUT_BASE', 'default_value': '',
                       'description': 'Bound synthetic probe output'}.items():
        _set(parameter, key, value)
    order = root.find('order')
    for before, after in [('Read source', 'Decode source'),
                          ('Decode source', 'Select fields'),
                          ('Select fields', 'Probe output')]:
        hop = ET.SubElement(order, 'hop')
        for key, value in {'from': before, 'to': after, 'enabled': 'Y'}.items():
            _set(hop, key, value)
    root.extend([decoder, selected, output])
    ET.indent(root)
    return ET.tostring(root, encoding='utf-8', xml_declaration=True)
