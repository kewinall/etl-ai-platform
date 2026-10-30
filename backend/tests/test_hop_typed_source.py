from copy import deepcopy
from xml.etree import ElementTree as ET

import pytest
from app.capability_compiler import plan
from app.contracts import DomainError, digest
from app.design_contract import Design
from app.hop_typed_source import typed_source_select_probe_hpl
from hop_scenario import typed_source_scenario


def prepared(fmt='CSV'):
    raw, contracts = typed_source_scenario(fmt)
    return plan(Design.model_validate(raw), contracts)


@pytest.mark.parametrize('fmt,kind', [('CSV', 'CSVInput'), ('XLSX', 'ExcelInput')])
def test_typed_source_probe_uses_pinned_typed_chain(fmt, kind):
    xml = typed_source_select_probe_hpl(prepared(fmt))
    root = ET.fromstring(xml)
    transforms = root.findall('transform')
    assert [t.findtext('type') for t in transforms] == [
        kind, 'UserDefinedJavaClass', 'SelectValues',
        'UserDefinedJavaClass', 'TextFileOutput']
    assert [f.findtext('field_type') for f in transforms[1].findall('fields/field')] == [
        'String', 'Integer', 'BigNumber', 'Boolean', 'String', 'String', 'String']
    assert transforms[1].findtext('clear_result_fields') == 'Y'
    assert [f.findtext('rename') for f in transforms[2].findall('fields/field')][-2:] == [
        'event_time', 'memo']
    java = transforms[1].findtext('definitions/definition/class_source')
    assert 'Asia/Taipei' not in java and '"at"' not in java
    assert 'Base64.getDecoder()' in java and 'getValidOffsets(local)' in java
    assert 'SOURCE_DATETIME_INVALID' in java and 'SOURCE_ESCAPE_INVALID' in java
    verify = transforms[3].findtext('definitions/definition/class_source')
    assert 'instanceof java.math.BigDecimal' in verify
    assert 'instanceof java.lang.Boolean' in verify
    assert 'toPlainString()' in verify
    assert 'TableOutput' not in xml.decode()


@pytest.mark.parametrize('tamper', ['plan', 'rule', 'source', 'fields', 'target'])
def test_typed_source_probe_rejects_tampering(tamper):
    compiled = deepcopy(prepared())
    if tamper == 'plan':
        compiled['plan_digest'] = '0' * 64
    elif tamper == 'rule':
        compiled['nodes'][1]['parameters']['rule']['columns'][-1]['target'] = 'wrong'
    elif tamper == 'source':
        compiled['nodes'][0]['parameters']['contract']['fields'][3]['type'] = 'STRING'
    elif tamper == 'fields':
        compiled['nodes'][1]['fields'][-1]['name'] = 'wrong'
    else:
        compiled['target']['target_digest'] = '0' * 64
    if tamper != 'plan':
        compiled['plan_digest'] = digest({k: v for k, v in compiled.items() if k != 'plan_digest'})
    with pytest.raises(DomainError):
        typed_source_select_probe_hpl(compiled)


def test_typed_source_probe_rejects_extra_operation():
    compiled = deepcopy(prepared())
    compiled['nodes'].append(compiled['nodes'][-1])
    compiled['plan_digest'] = digest({k: v for k, v in compiled.items() if k != 'plan_digest'})
    with pytest.raises(DomainError) as error:
        typed_source_select_probe_hpl(compiled)
    assert error.value.code == 'HOP_TYPED_PROBE_SCOPE'
