from copy import deepcopy
from xml.etree import ElementTree as ET

import pytest
from app.capability_compiler import plan
from app.contracts import DomainError, digest
from app.design_contract import Design
from app.hop_filter_transform import filter_probe_hpl
from hop_scenario import semantics_scenario


def prepared(predicates=None):
    raw, contracts = semantics_scenario()
    raw['rules'].append({'id': 'filtered', 'op': 'FILTER', 'input': 'selected',
                         'requirement_ids': ['R1'],
                         'predicates': predicates or [{'field': 'text', 'comparison': 'IS_NULL'}]})
    raw['output'] = 'filtered'
    return plan(Design.model_validate(raw), contracts)


def test_filter_probe_fixed_chain_and_no_embedded_user_text():
    compiled = prepared([{'field': 'text', 'comparison': 'EQ', 'value': '"; throw new Error();'}])
    root = ET.fromstring(filter_probe_hpl(compiled))
    assert [t.findtext('type') for t in root.findall('transform')] == [
        'CSVInput', 'UserDefinedJavaClass', 'SelectValues',
        'TextFileOutput', 'UserDefinedJavaClass']
    assert [(h.findtext('from'), h.findtext('to')) for h in root.findall('order/hop')] == [
        ('Read source', 'Decode source'), ('Decode source', 'Select fields'),
        ('Select fields', 'Filter rows'), ('Filter rows', 'Probe output')]
    java = root.findall('transform')[-1].findtext('definitions/definition/class_source')
    assert '"; throw new Error();' not in java
    assert 'java.util.Base64.getDecoder()' in java
    assert 'codePoints().toArray()' in java
    assert root.findall('transform')[-1].findtext('clear_result_fields') == 'N'
    assert 'TableOutput' not in filter_probe_hpl(compiled).decode()


@pytest.mark.parametrize('tamper', ['digest', 'rule', 'fields', 'target'])
def test_filter_probe_rejects_tampering(tamper):
    compiled = deepcopy(prepared())
    if tamper == 'digest':
        compiled['plan_digest'] = '0' * 64
    elif tamper == 'rule':
        compiled['nodes'][-1]['parameters']['rule']['predicates'][0]['comparison'] = 'IS_NOT_NULL'
    elif tamper == 'fields':
        compiled['nodes'][-1]['fields'][0]['name'] = 'changed'
    else:
        compiled['target']['target_digest'] = '0' * 64
    if tamper != 'digest':
        compiled['plan_digest'] = digest({k: v for k, v in compiled.items() if k != 'plan_digest'})
    with pytest.raises(DomainError):
        filter_probe_hpl(compiled)


def test_filter_probe_rejects_unsupported_scope():
    compiled = prepared()
    compiled['nodes'].pop(1)
    compiled['plan_digest'] = digest({k: v for k, v in compiled.items() if k != 'plan_digest'})
    with pytest.raises(DomainError) as error:
        filter_probe_hpl(compiled)
    assert error.value.code == 'HOP_FILTER_PROBE_SCOPE'
