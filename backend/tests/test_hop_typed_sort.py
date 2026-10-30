from copy import deepcopy
from xml.etree import ElementTree as ET

import pytest
from app.capability_compiler import plan
from app.contracts import DomainError, digest
from app.design_contract import Design
from app.hop_typed_sort import typed_sort_probe_hpl
from hop_scenario import typed_sort_scenario


def prepared(order=None):
    raw, contracts = typed_sort_scenario(order or [
        {'field': 'amount', 'direction': 'ASC', 'nulls': 'LAST'}])
    return plan(Design.model_validate(raw), contracts)


def test_typed_sort_uses_pinned_chain_explicit_keys_and_stable_tie():
    xml = typed_sort_probe_hpl(prepared([
        {'field': 'event_time', 'direction': 'DESC', 'nulls': 'FIRST'},
        {'field': 'amount', 'direction': 'ASC', 'nulls': 'LAST'},
    ]))
    root = ET.fromstring(xml)
    transforms = root.findall('transform')
    assert [t.findtext('type') for t in transforms] == [
        'CSVInput', 'UserDefinedJavaClass', 'SelectValues',
        'UserDefinedJavaClass', 'TextFileOutput',
        'UserDefinedJavaClass', 'SortRows', 'SelectValues']
    java = transforms[5].findtext('definitions/definition/class_source')
    assert 'event_time' not in java and 'amount' not in java
    assert 'java.math.BigInteger.TEN.pow(38)' in java
    assert 'Long.MIN_VALUE' in java and 'toInstant()' in java
    assert 'codePointAt(offset)' in java and 'sequence++' in java
    assert [f.findtext('name') for f in transforms[6].findall('fields/field')] == [
        '__p3_sort_null_0__', '__p3_sort_key_0__',
        '__p3_sort_null_1__', '__p3_sort_key_1__', '__p3_sort_sequence__']
    assert [f.findtext('ascending') for f in transforms[6].findall('fields/field')] == [
        'Y', 'N', 'Y', 'Y', 'Y']
    assert 'TableOutput' not in xml.decode()
    hops = [(h.findtext('from'), h.findtext('to')) for h in root.findall('order/hop')]
    assert hops[-4:] == [
        ('Select typed fields', 'Build typed sort keys'),
        ('Build typed sort keys', 'Sort typed rows'),
        ('Sort typed rows', 'Keep typed result fields'),
        ('Keep typed result fields', 'Verify typed source')]


@pytest.mark.parametrize('tamper', ['digest', 'rule', 'source', 'fields', 'target'])
def test_typed_sort_rejects_tampering(tamper):
    compiled = deepcopy(prepared())
    if tamper == 'digest':
        compiled['plan_digest'] = '0' * 64
    elif tamper == 'rule':
        compiled['nodes'][-1]['parameters']['rule']['order'][0]['direction'] = 'DESC'
    elif tamper == 'source':
        compiled['nodes'][0]['parameters']['contract']['fields'][0]['name'] = 'wrong'
    elif tamper == 'fields':
        compiled['nodes'][-1]['fields'][0]['name'] = 'wrong'
    else:
        compiled['target']['target_digest'] = '0' * 64
    if tamper != 'digest':
        compiled['plan_digest'] = digest({k: v for k, v in compiled.items() if k != 'plan_digest'})
    with pytest.raises(DomainError):
        typed_sort_probe_hpl(compiled)


def test_typed_sort_rejects_reserved_name():
    raw, contracts = typed_sort_scenario([
        {'field': 'amount', 'direction': 'ASC'}])
    raw['rules'][0]['columns'][0]['target'] = '__p3_sort_collision__'
    raw['target']['fields'][0]['name'] = '__p3_sort_collision__'
    with pytest.raises(DomainError) as error:
        typed_sort_probe_hpl(plan(Design.model_validate(raw), contracts))
    assert error.value.code == 'HOP_TYPED_SORT_FIELD_SCOPE'


def test_typed_sort_rejects_extra_operation():
    compiled = deepcopy(prepared())
    compiled['nodes'].append(compiled['nodes'][-1])
    compiled['plan_digest'] = digest({k: v for k, v in compiled.items() if k != 'plan_digest'})
    with pytest.raises(DomainError) as error:
        typed_sort_probe_hpl(compiled)
    assert error.value.code == 'HOP_TYPED_SORT_SCOPE'
