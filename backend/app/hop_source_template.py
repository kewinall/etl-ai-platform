"""Hop 2.12 source-transform probe from pinned ASF sample templates.

This renders a source-only HPL for isolated synthetic verification. It is not
an ETL candidate, has no target, and never receives a database connection.
"""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from xml.etree import ElementTree as ET

from app.capability_compiler import PLAN_VERSION, registered_templates
from app.contracts import DomainError, digest
from app.source_contracts import ContractInput

_TEMPLATE_DIR = Path(__file__).with_name('hop_templates')
_PINNED = {
    'SOURCE_CSV': ('csvinput-basic.hpl', 'CSVInput',
                   'a01a2bb0f8cdc89216dabfa4797866b0a06ef503f8eec66a96ab0939229b66b8'),
    'SOURCE_XLSX': ('read_transactions.hpl', 'ExcelInput',
                    '53de473acb1c9640be8f86abc3d8c62626d5b6e35b6b7cd5f7456c2ed81042c8'),
}
_ROW_FIELD = '__etl_source_row__'


def _set(node, name, value):
    child = node.find(name)
    if child is None:
        child = ET.SubElement(node, name)
    child.text = str(value)
    return child


def _source_transform(capability):
    filename, transform_type, expected = _PINNED[capability]
    content = (_TEMPLATE_DIR / filename).read_bytes()
    if sha256(content).hexdigest() != expected:
        raise DomainError(409, 'HOP_TEMPLATE_INTEGRITY', '固定 Hop 範本完整性待核對。')
    root = ET.fromstring(content)
    matches = [item for item in root.findall('transform')
               if item.findtext('type') == transform_type]
    if len(matches) != 1:
        raise DomainError(409, 'HOP_TEMPLATE_SHAPE', '固定 Hop 範本結構待核對。')
    return deepcopy(matches[0])


def source_probe_hpl(plan: dict, source_node_id: str) -> bytes:
    """Render one source-only probe; later stages supply transformations/target.

    The caller must supply a plan produced by the trusted compiler. A forged or
    mutated plan is rejected; this function has no API or queue entry point.
    """
    if (plan.get('plan_version') != PLAN_VERSION or plan.get('execution_ready') is not False
            or plan.get('artifact_status') != 'NOT_RENDERED'
            or digest({k: v for k, v in plan.items() if k != 'plan_digest'}) != plan.get('plan_digest')):
        raise DomainError(409, 'COMPILER_PLAN_INTEGRITY', '編譯計畫完整性待核對。')
    nodes = [node for node in plan['nodes'] if node['id'] == source_node_id]
    if len(nodes) != 1 or nodes[0]['capability_id'] not in _PINNED or nodes[0]['inputs']:
        raise DomainError(422, 'HOP_PROBE_SOURCE_REQUIRED', '來源探測只接受已核定的單一來源節點。')
    node = nodes[0]
    manifest = next(item for item in registered_templates()
                    if item['capability_id'] == node['capability_id'])
    if node['template_digest'] != digest(manifest):
        raise DomainError(409, 'HOP_TEMPLATE_VERSION_CHANGED', '來源範本版本已改變。')
    contract = ContractInput.model_validate(node['parameters']['contract'])
    fields = [field.model_dump() for field in contract.fields]
    if (node['parameters']['contract_digest'] != digest(contract.model_dump())
            or node['fields'] != fields or node['fields_digest'] != digest(fields)
            or node['capability_id'] != 'SOURCE_' + contract.format):
        raise DomainError(409, 'HOP_SOURCE_CONTRACT_INTEGRITY', '來源契約與編譯計畫不一致。')
    if _ROW_FIELD in {field.name for field in contract.fields}:
        raise DomainError(422, 'HOP_ROW_FIELD_COLLISION', '來源欄位與保留列定位名稱衝突。')
    if contract.format == 'XLSX' and (not contract.sheet_name or contract.header_row != 1
                                      or contract.last_row is not None):
        raise DomainError(422, 'HOP_XLSX_PROBE_SCOPE',
                          '目前 XLSX 探測需指定工作表、首列標題且不限定最後列。')
    transform = _source_transform(node['capability_id'])
    _set(transform, 'name', 'Read source')
    if contract.format == 'CSV':
        for name, value in {'filename': '${SOURCE_FILE}', 'rownum_field': _ROW_FIELD,
                            'header': 'Y', 'encoding': 'UTF-8', 'separator': ',',
                            'enclosure': '"', 'newline_possible': 'Y', 'parallel': 'N',
                            'add_filename_result': 'N'}.items():
            _set(transform, name, value)
    else:
        file = transform.find('file')
        file.clear()
        for name, value in {'name': '${SOURCE_FILE}', 'filemask': '',
                            'exclude_filemask': '', 'file_required': 'Y',
                            'include_subfolders': 'N'}.items():
            _set(file, name, value)
        sheets = transform.find('sheets')
        sheets.clear()
        sheet = ET.SubElement(sheets, 'sheet')
        for name, value in {'name': contract.sheet_name, 'startrow': '0', 'startcol': '0'}.items():
            _set(sheet, name, value)
        for name, value in {'sheetrownumfield': _ROW_FIELD, 'header': 'Y',
                            'noempty': 'N', 'spreadsheet_type': 'SAX_POI',
                            'add_to_result_filenames': 'N'}.items():
            _set(transform, name, value)
    columns = transform.find('fields')
    columns.clear()
    for field in contract.fields:
        column = ET.SubElement(columns, 'field')
        for name, value in {'name': field.name, 'type': 'String', 'length': '-1',
                            'precision': '-1', 'trim_type': 'none', 'repeat': 'N',
                            'format': '', 'decimal': '.', 'group': '', 'currency': ''}.items():
            _set(column, name, value)
    pipeline = ET.Element('pipeline')
    info = ET.SubElement(pipeline, 'info')
    _set(info, 'name', 'etl_source_probe')
    _set(info, 'pipeline_type', 'Normal')
    parameters = ET.SubElement(info, 'parameters')
    parameter = ET.SubElement(parameters, 'parameter')
    for name, value in {'name': 'SOURCE_FILE', 'default_value': '',
                        'description': 'Bound synthetic source path'}.items():
        _set(parameter, name, value)
    ET.SubElement(pipeline, 'notepads')
    ET.SubElement(pipeline, 'order')
    pipeline.append(transform)
    ET.SubElement(pipeline, 'transform_error_handling')
    ET.SubElement(pipeline, 'attributes')
    ET.indent(pipeline)
    return ET.tostring(pipeline, encoding='utf-8', xml_declaration=True)
