from copy import deepcopy
from xml.etree import ElementTree as ET

import pytest
from app.capability_compiler import plan
from app.contracts import DomainError, digest
from app.design_contract import Design
from app.hop_temporal_cast import temporal_cast_probe_hpl
from hop_scenario import temporal_cast_scenario


def prepared(timezone='Asia/Taipei'):
    raw, contracts = temporal_cast_scenario(timezone)
    return plan(Design.model_validate(raw), contracts)


def test_temporal_cast_uses_pinned_typed_chain_and_validated_offsets():
    xml = temporal_cast_probe_hpl(prepared())
    root = ET.fromstring(xml)
    transforms = root.findall('transform')
    assert [t.findtext('type') for t in transforms] == [
        'CSVInput', 'UserDefinedJavaClass', 'SelectValues', 'TextFileOutput',
        'UserDefinedJavaClass', 'UserDefinedJavaClass']
    assert [t.findtext('name') for t in transforms][-2:] == [
        'Cast temporal fields', 'Verify cast values']
    assert [f.findtext('field_type') for f in transforms[-2].findall('fields/field')] == [
        'String', 'Boolean', 'String', 'String', 'String', 'String', 'String', 'String']
    java = transforms[-2].findtext('definitions/definition/class_source')
    assert 'Asia/Taipei' not in java and 'America/New_York' not in java
    assert 'Base64.getDecoder()' in java and 'getValidOffsets(local)' in java
    assert 'atZoneSameInstant' in java and 'CAST_DATETIME_INVALID' in java
    assert 'TableOutput' not in xml.decode()
    hops = [(h.findtext('from'), h.findtext('to')) for h in root.findall('order/hop')]
    assert ('Select typed fields', 'Cast temporal fields') in hops
    assert ('Cast temporal fields', 'Verify cast values') in hops
    assert not any('Verify typed source' in pair for pair in hops)


@pytest.mark.parametrize('tamper', ['plan', 'rule', 'source', 'fields', 'target'])
def test_temporal_cast_rejects_tampered_plan(tamper):
    compiled = deepcopy(prepared())
    if tamper == 'plan':
        compiled['plan_digest'] = '0' * 64
    elif tamper == 'rule':
        compiled['nodes'][2]['parameters']['rule']['conversions'][0]['field']['nullable'] = False
    elif tamper == 'source':
        compiled['nodes'][0]['parameters']['contract']['fields'][1]['type'] = 'BOOLEAN'
    elif tamper == 'fields':
        compiled['nodes'][2]['fields'][1]['type'] = 'STRING'
    else:
        compiled['target']['target_digest'] = '0' * 64
    if tamper != 'plan':
        compiled['plan_digest'] = digest({k: v for k, v in compiled.items() if k != 'plan_digest'})
    with pytest.raises(DomainError):
        temporal_cast_probe_hpl(compiled)


def test_temporal_cast_rejects_unsupported_numeric_conversion():
    raw, contracts = temporal_cast_scenario()
    raw['rules'][1]['conversions'][0]['field'] = {'name': 'bool_text', 'type': 'INT64'}
    raw['target']['fields'][1] = {'name': 'bool_text', 'type': 'INT64'}
    with pytest.raises(DomainError) as error:
        temporal_cast_probe_hpl(plan(Design.model_validate(raw), contracts))
    assert error.value.code == 'HOP_TEMPORAL_CAST_TYPE_SCOPE'


def test_temporal_cast_rejects_extra_operation():
    compiled = deepcopy(prepared())
    compiled['nodes'].append(compiled['nodes'][-1])
    compiled['plan_digest'] = digest({k: v for k, v in compiled.items() if k != 'plan_digest'})
    with pytest.raises(DomainError) as error:
        temporal_cast_probe_hpl(compiled)
    assert error.value.code == 'HOP_TEMPORAL_CAST_SCOPE'
