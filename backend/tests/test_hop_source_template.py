from copy import deepcopy
from xml.etree import ElementTree as ET

import pytest
from app.capability_compiler import plan
from app.contracts import DomainError, digest
from app.design_contract import Design
from app.hop_source_template import source_probe_hpl
from test_capability_compiler import scenario


def source_plan(fmt='CSV'):
    raw, contracts = scenario()
    source = next(iter(contracts.values()))['contract']
    source['format'] = fmt
    if fmt == 'XLSX':
        source['sheet_name'] = 'Data'
    return plan(Design.model_validate(raw), contracts)


@pytest.mark.parametrize('fmt,kind', [('CSV', 'CSVInput'), ('XLSX', 'ExcelInput')])
def test_pinned_source_probe_uses_only_bound_file_and_string_input(fmt, kind):
    compiled = source_plan(fmt)
    xml = source_probe_hpl(compiled, 'customers')
    root = ET.fromstring(xml)
    assert [item.findtext('type') for item in root.findall('transform')] == [kind]
    assert root.findtext('info/name') == 'etl_source_probe'
    assert root.findtext('info/parameters/parameter/name') == 'SOURCE_FILE'
    assert root.find('order/hop') is None
    source = root.find('transform')
    assert (source.findtext('filename') if fmt == 'CSV' else
            source.findtext('file/name')) == '${SOURCE_FILE}'
    assert [item.findtext('name') for item in source.findall('fields/field')] == [
        'region', 'customer_id', 'status']
    assert all(item.findtext('type') == 'String' for item in source.findall('fields/field'))
    assert 'TableOutput' not in xml.decode() and 'p0_lab' not in xml.decode()
    assert 'CUSTOMER' not in xml.decode()


def test_tampered_plan_or_contract_is_rejected_before_xml_generation():
    compiled = source_plan()
    changed = deepcopy(compiled)
    changed['nodes'][0]['parameters']['contract']['fields'][0]['name'] = 'other'
    with pytest.raises(DomainError) as error:
        source_probe_hpl(changed, 'customers')
    assert error.value.code == 'COMPILER_PLAN_INTEGRITY'
    changed['plan_digest'] = digest({k: v for k, v in changed.items() if k != 'plan_digest'})
    with pytest.raises(DomainError) as error:
        source_probe_hpl(changed, 'customers')
    assert error.value.code == 'HOP_SOURCE_CONTRACT_INTEGRITY'


def test_unsupported_xlsx_range_and_reserved_row_name_are_blocked():
    raw, contracts = scenario()
    contract = next(iter(contracts.values()))['contract']
    contract.update(format='XLSX', sheet_name='Data', header_row=2)
    compiled = plan(Design.model_validate(raw), contracts)
    with pytest.raises(DomainError) as error:
        source_probe_hpl(compiled, 'customers')
    assert error.value.code == 'HOP_XLSX_PROBE_SCOPE'
    contract['header_row'] = 1
    contract['fields'][0]['name'] = '__etl_source_row__'
    raw['target']['fields'][0]['name'] = '__etl_source_row__'
    raw['rules'][1]['groups'] = ['__etl_source_row__']
    raw['rules'][0]['predicates'][0]['field'] = 'status'
    compiled = plan(Design.model_validate(raw), contracts)
    with pytest.raises(DomainError) as error:
        source_probe_hpl(compiled, 'customers')
    assert error.value.code == 'HOP_ROW_FIELD_COLLISION'
