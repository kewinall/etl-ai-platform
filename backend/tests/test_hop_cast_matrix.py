from copy import deepcopy
from xml.etree import ElementTree as ET

import pytest
from app.capability_compiler import plan
from app.contracts import DomainError, digest
from app.design_contract import Design
from app.hop_cast_matrix import _ALLOWED, cast_matrix_probe_hpl
from hop_scenario import cast_matrix_scenario


def prepared(rounding='HALF_UP'):
    raw, contracts = cast_matrix_scenario(rounding)
    return plan(Design.model_validate(raw), contracts)


def test_cast_matrix_covers_all_p2_type_pairs_with_pinned_chain():
    assert sum(map(len, _ALLOWED.values())) == 20
    xml = cast_matrix_probe_hpl(prepared())
    root = ET.fromstring(xml)
    transforms = root.findall('transform')
    assert [t.findtext('type') for t in transforms] == [
        'CSVInput', 'UserDefinedJavaClass', 'SelectValues',
        'TextFileOutput', 'UserDefinedJavaClass', 'UserDefinedJavaClass']
    assert [t.findtext('name') for t in transforms][-2:] == [
        'Cast matrix fields', 'Verify cast matrix']
    assert len(transforms[-2].findall('fields/field')) == 21
    java = transforms[-2].findtext('definitions/definition/class_source')
    assert 'decimalToLong' in java and 'longValueExact' in java
    assert 'toPlainString()' in java and 'RoundingMode.HALF_UP' in java
    assert 'getValidOffsets(local)' in java and 'atZoneSameInstant' in java
    assert 'CAST_STRING_BYTES_EXCEEDED' in java
    assert 'string_to_boolean' not in java and 'America/New_York' not in java
    assert 'TableOutput' not in xml.decode()
    hops = [(h.findtext('from'), h.findtext('to')) for h in root.findall('order/hop')]
    assert ('Select typed fields', 'Cast matrix fields') in hops
    assert ('Cast matrix fields', 'Verify cast matrix') in hops
    assert not any('Verify typed source' in pair for pair in hops)


@pytest.mark.parametrize('tamper', ['plan', 'rule', 'source', 'fields', 'target'])
def test_cast_matrix_rejects_tampering(tamper):
    compiled = deepcopy(prepared())
    if tamper == 'plan':
        compiled['plan_digest'] = '0' * 64
    elif tamper == 'rule':
        compiled['nodes'][-1]['parameters']['rule']['conversions'][0]['field']['length'] = 4
    elif tamper == 'source':
        compiled['nodes'][0]['parameters']['contract']['fields'][0]['name'] = 'wrong'
    elif tamper == 'fields':
        compiled['nodes'][-1]['fields'][0]['name'] = 'wrong'
    else:
        compiled['target']['target_digest'] = '0' * 64
    if tamper != 'plan':
        compiled['plan_digest'] = digest({k: v for k, v in compiled.items() if k != 'plan_digest'})
    with pytest.raises(DomainError):
        cast_matrix_probe_hpl(compiled)


def test_cast_matrix_rejects_unsupported_pair():
    raw, contracts = cast_matrix_scenario()
    replacement = {'name': 'boolean_to_boolean', 'type': 'DECIMAL',
                   'precision': 3, 'scale': 0}
    raw['rules'][1]['conversions'][13]['field'] = replacement
    raw['target']['fields'][14] = replacement
    with pytest.raises(DomainError) as error:
        cast_matrix_probe_hpl(plan(Design.model_validate(raw), contracts))
    assert error.value.code == 'HOP_CAST_MATRIX_TYPE_SCOPE'


def test_cast_matrix_rejects_extra_operation():
    compiled = deepcopy(prepared())
    compiled['nodes'].append(compiled['nodes'][-1])
    compiled['plan_digest'] = digest({k: v for k, v in compiled.items() if k != 'plan_digest'})
    with pytest.raises(DomainError) as error:
        cast_matrix_probe_hpl(compiled)
    assert error.value.code == 'HOP_CAST_MATRIX_SCOPE'
