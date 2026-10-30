from copy import deepcopy
from xml.etree import ElementTree as ET

import pytest
from app.capability_compiler import plan
from app.contracts import DomainError, digest
from app.design_contract import Design
from app.hop_basic_transform import select_probe_hpl
from hop_scenario import scenario


@pytest.mark.parametrize('fmt', ['CSV', 'XLSX'])
def test_select_probe_has_pinned_decode_select_and_test_sink(fmt):
    raw, contracts = scenario(fmt)
    compiled = plan(Design.model_validate(raw), contracts)
    xml = select_probe_hpl(compiled)
    root = ET.fromstring(xml)
    transforms = root.findall('transform')
    assert [item.findtext('type') for item in transforms] == [
        'CSVInput' if fmt == 'CSV' else 'ExcelInput',
        'UserDefinedJavaClass', 'SelectValues', 'TextFileOutput']
    assert [item.findtext('name') for item in transforms] == [
        'Read source', 'Decode source', 'Select fields', 'Probe output']
    assert len(root.findall('order/hop')) == 3
    code = transforms[1].findtext('definitions/definition/class_source')
    assert 'row_id' not in code and 'customer_id' not in code
    assert 'java.util.Base64.getDecoder()' in code
    assert 'SOURCE_NULL_NOT_ALLOWED' in code
    assert 'SOURCE_ESCAPE_INVALID' in code
    assert transforms[1].findtext('clear_result_fields') == 'Y'
    assert [item.findtext('name') for item in transforms[2].findall('fields/field')] == [
        'region', 'customer_id']
    assert [item.findtext('rename') for item in transforms[2].findall('fields/field')] == [
        'area', 'customer_id']
    assert transforms[2].findtext('fields/select_unspecified') == 'N'
    assert transforms[3].findtext('file/name') == '${OUTPUT_BASE}'
    assert 'TableOutput' not in xml.decode() and 'p0_lab' not in xml.decode()


def test_select_probe_rejects_changed_rule_even_if_plan_digest_recomputed():
    raw, contracts = scenario()
    compiled = plan(Design.model_validate(raw), contracts)
    changed = deepcopy(compiled)
    changed['nodes'][1]['parameters']['rule']['columns'][0]['target'] = 'wrong'
    changed['plan_digest'] = digest({key: value for key, value in changed.items()
                                     if key != 'plan_digest'})
    with pytest.raises(DomainError) as error:
        select_probe_hpl(changed)
    assert error.value.code == 'HOP_SELECT_PLAN_INTEGRITY'


def test_select_probe_fails_closed_for_non_string_and_unimplemented_operation():
    raw, contracts = scenario()
    contract = next(iter(contracts.values()))['contract']
    contract['fields'][2]['type'] = 'INT64'
    raw['target']['fields'][1]['type'] = 'INT64'
    compiled = plan(Design.model_validate(raw), contracts)
    with pytest.raises(DomainError) as error:
        select_probe_hpl(compiled)
    assert error.value.code == 'HOP_STRING_PROBE_SCOPE'
    raw, contracts = scenario()
    raw['rules'][0] = {'id': 'active', 'op': 'FILTER', 'input': 'customers',
                       'requirement_ids': ['R1'],
                       'predicates': [{'field': 'status', 'comparison': 'EQ',
                                       'value': 'ACTIVE'}]}
    raw['output'] = 'active'
    raw['target']['fields'] = next(iter(contracts.values()))['contract']['fields']
    with pytest.raises(DomainError) as error:
        select_probe_hpl(plan(Design.model_validate(raw), contracts))
    assert error.value.code == 'HOP_SELECT_PROBE_SCOPE'


def test_select_template_and_target_digest_changes_are_rejected():
    raw, contracts = scenario()
    compiled = plan(Design.model_validate(raw), contracts)
    for key in ('template', 'target'):
        changed = deepcopy(compiled)
        if key == 'template':
            changed['nodes'][1]['template_digest'] = '0' * 64
        else:
            changed['target']['target_digest'] = '0' * 64
        changed['plan_digest'] = digest({name: value for name, value in changed.items()
                                         if name != 'plan_digest'})
        with pytest.raises(DomainError) as error:
            select_probe_hpl(changed)
        assert error.value.code == 'HOP_SELECT_TEMPLATE_INTEGRITY'
