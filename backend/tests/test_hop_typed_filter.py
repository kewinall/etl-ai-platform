from copy import deepcopy
from xml.etree import ElementTree as ET

import pytest
from app.capability_compiler import plan
from app.contracts import DomainError, digest
from app.design_contract import Design
from app.hop_typed_filter import typed_filter_probe_hpl
from hop_scenario import typed_filter_scenario


def prepared(predicates=None):
    raw, contracts = typed_filter_scenario(predicates or [
        {'field': 'amount', 'comparison': 'GT', 'value': '10.24'}])
    return plan(Design.model_validate(raw), contracts)


def test_typed_filter_uses_pinned_chain_and_exact_comparators():
    xml = typed_filter_probe_hpl(prepared([
        {'field': 'amount', 'comparison': 'GT', 'value': '10.24'},
        {'field': 'flag', 'comparison': 'EQ', 'value': True},
        {'field': 'event_time', 'comparison': 'LE',
         'value': '2026-10-29T08:00:00+08:00'},
        {'field': 'row_id', 'comparison': 'NE', 'value': '"; throw new Error();'},
    ]))
    root = ET.fromstring(xml)
    assert [t.findtext('type') for t in root.findall('transform')] == [
        'CSVInput', 'UserDefinedJavaClass', 'SelectValues',
        'UserDefinedJavaClass', 'TextFileOutput', 'UserDefinedJavaClass']
    java = root.findall('transform')[-1].findtext('definitions/definition/class_source')
    assert '"; throw new Error();' not in java
    assert 'java.math.BigDecimal' in java and 'Long.valueOf' in java
    assert 'OffsetDateTime.parse' in java and 'toInstant()' in java
    assert 'Base64.getDecoder()' in java and 'codePoints().toArray()' in java
    assert 'TableOutput' not in xml.decode()
    hops = [(h.findtext('from'), h.findtext('to')) for h in root.findall('order/hop')]
    assert ('Select typed fields', 'Filter typed rows') in hops
    assert ('Filter typed rows', 'Verify typed source') in hops


@pytest.mark.parametrize('tamper', ['digest', 'rule', 'source', 'fields', 'target'])
def test_typed_filter_rejects_tampering(tamper):
    compiled = deepcopy(prepared())
    if tamper == 'digest':
        compiled['plan_digest'] = '0' * 64
    elif tamper == 'rule':
        compiled['nodes'][-1]['parameters']['rule']['predicates'][0]['comparison'] = 'LT'
    elif tamper == 'source':
        compiled['nodes'][0]['parameters']['contract']['fields'][0]['name'] = 'wrong'
    elif tamper == 'fields':
        compiled['nodes'][-1]['fields'][0]['name'] = 'wrong'
    else:
        compiled['target']['target_digest'] = '0' * 64
    if tamper != 'digest':
        compiled['plan_digest'] = digest({k: v for k, v in compiled.items() if k != 'plan_digest'})
    with pytest.raises(DomainError):
        typed_filter_probe_hpl(compiled)


def test_typed_filter_rejects_invalid_literal():
    raw, contracts = typed_filter_scenario([
        {'field': 'amount', 'comparison': 'EQ', 'value': '1e10'}])
    with pytest.raises(DomainError) as error:
        typed_filter_probe_hpl(plan(Design.model_validate(raw), contracts))
    assert error.value.code == 'DECIMAL_INVALID'


def test_typed_filter_rejects_excess_predicates():
    compiled = prepared()
    predicates = compiled['nodes'][-1]['parameters']['rule']['predicates'] * 17
    compiled['nodes'][-1]['parameters']['rule']['predicates'] = predicates
    compiled['nodes'][-1]['parameters']['rule_digest'] = digest(
        compiled['nodes'][-1]['parameters']['rule'])
    compiled['plan_digest'] = digest({k: v for k, v in compiled.items() if k != 'plan_digest'})
    with pytest.raises(DomainError) as error:
        typed_filter_probe_hpl(compiled)
    assert error.value.code == 'HOP_TYPED_FILTER_PREDICATE_SCOPE'


def test_typed_filter_rejects_extra_operation():
    compiled = deepcopy(prepared())
    compiled['nodes'].append(compiled['nodes'][-1])
    compiled['plan_digest'] = digest({k: v for k, v in compiled.items() if k != 'plan_digest'})
    with pytest.raises(DomainError) as error:
        typed_filter_probe_hpl(compiled)
    assert error.value.code == 'HOP_TYPED_FILTER_SCOPE'
