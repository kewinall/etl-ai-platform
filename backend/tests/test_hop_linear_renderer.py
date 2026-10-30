from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest
from app.capability_compiler import plan, render
from app.contracts import DomainError, digest
from app.design_contract import Design
from app.hop_linear_renderer import HOP_IMAGE_SHA256, linear_probe
from hop_scenario import cast_matrix_scenario, typed_source_scenario

FIXTURES = Path(__file__).parent / 'fixtures/hop'


def csv_design():
    raw, contracts = cast_matrix_scenario()
    selected, casted = raw['rules']
    raw['rules'] = [
        {'id': 'pre', 'op': 'FILTER', 'input': 'typed', 'requirement_ids': ['R1'],
         'predicates': [{'field': 'row_id', 'comparison': 'NE', 'value': '0'}]},
        {**selected, 'input': 'pre'},
        {'id': 'firstsort', 'op': 'SORT', 'input': 'selected', 'requirement_ids': ['R1'],
         'order': [{'field': 'row_id', 'direction': 'ASC'}]},
        {**casted, 'input': 'firstsort'},
        {'id': 'post', 'op': 'FILTER', 'input': 'casted', 'requirement_ids': ['R1'],
         'predicates': [{'field': 'row_id', 'comparison': 'NE', 'value': '-1'}]},
        {'id': 'lastsort', 'op': 'SORT', 'input': 'post', 'requirement_ids': ['R1'],
         'order': [{'field': 'row_id', 'direction': 'DESC'}]},
    ]
    raw['output'] = 'lastsort'
    return raw, contracts, (FIXTURES / 'cast_matrix_positive.csv').read_bytes()


def csv_chain():
    raw, contracts, source = csv_design()
    return plan(Design.model_validate(raw), contracts), source


def xlsx_design():
    raw, contracts = typed_source_scenario('XLSX')
    raw['rules'] += [
        {'id': 'filtered', 'op': 'FILTER', 'input': 'selected',
         'requirement_ids': ['R1'], 'predicates': [
             {'field': 'event_time', 'comparison': 'IS_NOT_NULL'}]},
        {'id': 'sorted', 'op': 'SORT', 'input': 'filtered',
         'requirement_ids': ['R1'], 'order': [
             {'field': 'row_id', 'direction': 'DESC'}]},
    ]
    raw['output'] = 'sorted'
    return raw, contracts, (FIXTURES / 'typed_mixed.xlsx').read_bytes()


def xlsx_chain():
    raw, contracts, source = xlsx_design()
    return plan(Design.model_validate(raw), contracts), source


@pytest.mark.parametrize('prepared,format_name,rows', [
    (csv_chain, 'CSVInput', 2), (xlsx_chain, 'ExcelInput', 4),
])
def test_linear_renderer_binds_real_parser_receipt_and_fixed_chain(prepared, format_name, rows):
    compiled, source = prepared()
    hpl, manifest = linear_probe(compiled, source)
    assert linear_probe(compiled, source) == (hpl, manifest)
    assert manifest['source_sha256'] == sha256(source).hexdigest()
    assert manifest['source_row_count'] == rows
    assert manifest['hpl_sha256'] == sha256(hpl).hexdigest()
    assert manifest['hop_image_sha256'] == HOP_IMAGE_SHA256
    assert manifest['manifest_digest'] == digest({k: v for k, v in manifest.items()
                                                  if k != 'manifest_digest'})
    assert manifest['execution_ready'] is False
    root = ET.fromstring(hpl)
    names = [item.findtext('name') for item in root.findall('transform')]
    assert names[0] == 'Read source' and names[1] == 'Decode typed source'
    assert len(names) == len(set(names))
    assert root.find('transform/type').text == format_name
    assert 'TableOutput' not in hpl.decode()
    assert len(root.findall('order/hop')) == len(names) - 1
    with pytest.raises(DomainError) as error:
        render(compiled)
    assert error.value.code == 'COMPILER_RENDERER_NOT_READY'


def test_repeated_ops_and_arbitrary_legal_order():
    compiled, source = csv_chain()
    hpl, _ = linear_probe(compiled, source)
    names = [item.findtext('name') for item in ET.fromstring(hpl).findall('transform')]
    assert names[2:12] == [
        'P3 001 FILTER 1', 'P3 002 SELECT 1',
        'P3 003 SORT 1', 'P3 003 SORT 2', 'P3 003 SORT 3',
        'P3 004 CAST 1', 'P3 005 FILTER 1',
        'P3 006 SORT 1', 'P3 006 SORT 2', 'P3 006 SORT 3']


def test_select_can_copy_one_typed_field_twice():
    raw, contracts = typed_source_scenario()
    raw['rules'].append({'id': 'again', 'op': 'SELECT', 'input': 'selected',
                         'requirement_ids': ['R1'], 'columns': [
                             {'source': 'row_id', 'target': 'first'},
                             {'source': 'row_id', 'target': 'second'}]})
    raw['output'] = 'again'
    raw['target']['fields'] = [
        {'name': 'first', 'type': 'STRING', 'nullable': False},
        {'name': 'second', 'type': 'STRING', 'nullable': False}]
    compiled = plan(Design.model_validate(raw), contracts)
    hpl, _ = linear_probe(compiled, (FIXTURES / 'typed_mixed.csv').read_bytes())
    assert b'new Object[]{row[0],row[0]}' in hpl


@pytest.mark.parametrize('change', ['plan', 'source', 'rule', 'fields', 'target', 'template',
                                     'topology'])
def test_linear_renderer_rejects_forged_or_unsupported_plan(change):
    compiled, source = csv_chain()
    altered = deepcopy(compiled)
    if change == 'plan':
        altered['plan_digest'] = '0' * 64
    elif change == 'source':
        altered['nodes'][0]['parameters']['contract']['fields'][0]['name'] = 'wrong'
    elif change == 'rule':
        altered['nodes'][1]['parameters']['rule']['predicates'][0]['value'] = '1'
    elif change == 'fields':
        altered['nodes'][4]['fields'][0]['name'] = 'wrong'
    elif change == 'target':
        altered['target']['target_digest'] = '0' * 64
    elif change == 'template':
        altered['nodes'][2]['template_digest'] = '0' * 64
    else:
        altered['nodes'][2]['inputs'] = ['typed']
    if change != 'plan':
        altered['plan_digest'] = digest({k: v for k, v in altered.items()
                                         if k != 'plan_digest'})
    with pytest.raises(DomainError):
        linear_probe(altered, source)


def test_linear_renderer_rejects_source_parser_failure():
    compiled, _ = csv_chain()
    with pytest.raises(DomainError):
        linear_probe(compiled, b'wrong,header\n1,2\n')
    with pytest.raises(DomainError) as error:
        linear_probe(compiled, 'not bytes')
    assert error.value.code == 'HOP_SOURCE_BINDING'


def test_linear_renderer_rejects_duplicate_select_output_even_with_rehashed_plan():
    compiled, source = xlsx_chain()
    altered = deepcopy(compiled)
    select = altered['nodes'][1]
    select['parameters']['rule']['columns'][1]['target'] = 'row_id'
    select['parameters']['rule_digest'] = digest(select['parameters']['rule'])
    select['fields'][1]['name'] = 'row_id'
    select['fields_digest'] = digest(select['fields'])
    altered['plan_digest'] = digest({k: v for k, v in altered.items()
                                     if k != 'plan_digest'})
    with pytest.raises(DomainError) as error:
        linear_probe(altered, source)
    assert error.value.code == 'HOP_LINEAR_SELECT_FIELDS'
