from copy import deepcopy
from xml.etree import ElementTree as ET

import pytest
from app.capability_compiler import plan
from app.contracts import DomainError, digest
from app.design_contract import Design
from app.hop_sort_transform import sort_probe_hpl
from hop_scenario import semantics_scenario


def prepared(direction='ASC', nulls='LAST'):
    raw, contracts = semantics_scenario()
    raw['rules'].append({'id': 'sorted', 'op': 'SORT', 'input': 'selected',
                         'requirement_ids': ['R1'],
                         'order': [{'field': 'text', 'direction': direction, 'nulls': nulls}]})
    raw['output'] = 'sorted'
    return plan(Design.model_validate(raw), contracts)


def test_sort_probe_fixed_chain_and_explicit_keys():
    xml = sort_probe_hpl(prepared('DESC', 'FIRST'))
    root = ET.fromstring(xml)
    transforms = root.findall('transform')
    assert [t.findtext('type') for t in transforms] == [
        'CSVInput', 'UserDefinedJavaClass', 'SelectValues', 'TextFileOutput',
        'UserDefinedJavaClass', 'SortRows', 'SelectValues']
    assert [(h.findtext('from'), h.findtext('to')) for h in root.findall('order/hop')][-4:] == [
        ('Select fields', 'Build sort keys'), ('Build sort keys', 'Sort rows'),
        ('Sort rows', 'Keep result fields'), ('Keep result fields', 'Probe output')]
    java = transforms[4].findtext('definitions/definition/class_source')
    assert 'text' not in java and 'codePointAt(offset)' in java and '%06X' in java
    assert 'sequence++' in java and 'Base64.getDecoder()' in java
    assert [f.findtext('name') for f in transforms[5].findall('fields/field')] == [
        '__p3_sort_null_0__', '__p3_sort_key_0__', '__p3_sort_sequence__']
    assert [f.findtext('ascending') for f in transforms[5].findall('fields/field')] == ['Y', 'N', 'Y']
    assert [f.findtext('name') for f in transforms[6].findall('fields/field')] == ['id', 'text']
    assert 'TableOutput' not in xml.decode()


@pytest.mark.parametrize('tamper', ['digest', 'rule', 'fields', 'target'])
def test_sort_probe_rejects_tampering(tamper):
    compiled = deepcopy(prepared())
    if tamper == 'digest':
        compiled['plan_digest'] = '0' * 64
    elif tamper == 'rule':
        compiled['nodes'][-1]['parameters']['rule']['order'][0]['direction'] = 'DESC'
    elif tamper == 'fields':
        compiled['nodes'][-1]['fields'][0]['name'] = 'wrong'
    else:
        compiled['target']['target_digest'] = '0' * 64
    if tamper != 'digest':
        compiled['plan_digest'] = digest({k: v for k, v in compiled.items() if k != 'plan_digest'})
    with pytest.raises(DomainError):
        sort_probe_hpl(compiled)


def test_sort_probe_rejects_unsupported_scope():
    compiled = prepared()
    compiled['nodes'].pop(1)
    compiled['plan_digest'] = digest({k: v for k, v in compiled.items() if k != 'plan_digest'})
    with pytest.raises(DomainError) as error:
        sort_probe_hpl(compiled)
    assert error.value.code == 'HOP_SORT_PROBE_SCOPE'
