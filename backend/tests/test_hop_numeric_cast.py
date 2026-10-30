from copy import deepcopy
from xml.etree import ElementTree as ET

import pytest
from app.capability_compiler import plan
from app.contracts import DomainError, digest
from app.design_contract import Design
from app.hop_numeric_cast import numeric_cast_probe_hpl
from hop_scenario import numeric_cast_scenario


def prepared(rounding='HALF_UP'):
    raw, contracts = numeric_cast_scenario(rounding)
    return plan(Design.model_validate(raw), contracts)


def test_numeric_cast_probe_uses_typed_big_number_and_integer_output():
    xml = numeric_cast_probe_hpl(prepared())
    root = ET.fromstring(xml)
    transforms = root.findall('transform')
    assert [t.findtext('type') for t in transforms] == [
        'CSVInput', 'UserDefinedJavaClass', 'SelectValues',
        'TextFileOutput', 'UserDefinedJavaClass', 'UserDefinedJavaClass']
    assert [f.findtext('field_type') for f in transforms[-2].findall('fields/field')] == [
        'String', 'BigNumber', 'Integer']
    assert transforms[-2].findtext('clear_result_fields') == 'Y'
    java = transforms[-2].findtext('definitions/definition/class_source')
    assert 'new java.math.BigDecimal(value)' in java
    assert 'Long.valueOf(value)' in java
    assert 'CAST_DECIMAL_OVERFLOW' in java and 'CAST_INTEGER_OVERFLOW' in java
    assert 'amount' not in java and 'row_id' not in java
    verify = transforms[-1].findtext('definitions/definition/class_source')
    assert 'instanceof java.math.BigDecimal' in verify
    assert 'instanceof java.lang.Long' in verify
    assert 'toPlainString()' in verify
    assert 'TableOutput' not in xml.decode()


@pytest.mark.parametrize('tamper', ['plan', 'rule', 'fields', 'target'])
def test_numeric_cast_rejects_plan_tampering(tamper):
    compiled = deepcopy(prepared())
    if tamper == 'plan':
        compiled['plan_digest'] = '0' * 64
    elif tamper == 'rule':
        compiled['nodes'][-1]['parameters']['rule']['conversions'][0]['rounding'] = 'HALF_EVEN'
    elif tamper == 'fields':
        compiled['nodes'][-1]['fields'][1]['scale'] = 3
    else:
        compiled['target']['target_digest'] = '0' * 64
    if tamper != 'plan':
        compiled['plan_digest'] = digest({k: v for k, v in compiled.items() if k != 'plan_digest'})
    with pytest.raises(DomainError):
        numeric_cast_probe_hpl(compiled)


def test_numeric_cast_rejects_non_numeric_type():
    raw, contracts = numeric_cast_scenario()
    raw['rules'][-1]['conversions'][1]['field'] = {'name': 'n', 'type': 'BOOLEAN'}
    raw['target']['fields'][2] = {'name': 'n', 'type': 'BOOLEAN'}
    with pytest.raises(DomainError) as error:
        numeric_cast_probe_hpl(plan(Design.model_validate(raw), contracts))
    assert error.value.code == 'HOP_CAST_TYPE_SCOPE'
