"""Pin the complete P0 decimal source before runtime staging or publication."""
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from uuid import uuid4
from xml.etree import ElementTree as ET

import pytest
from app.capability_compiler import plan
from app.contracts import DomainError, digest
from app.design_contract import Design
from app.p3_fixed_drafts import fixed_append_draft
from app.p4_staging_bind import RUNTIME_STAGING_SCHEMA, bind_staging
from app.source_contracts import ContractInput
from app.source_csv import inspect_csv
from app.source_xlsx import inspect_xlsx

FIXTURES = Path(__file__).parent / 'fixtures' / 'hop'
SOURCE_SHA = {
    'CSV': 'bd17ab22f8effe5254b6b888ef8d42a489d447e03c448b8c6f11a6905a74cad4',
    'XLSX': 'b15e9aa6465f5925ecb0cc00d8553dc01813621ccd8693d2d5797fbf05c12384',
}
ZERO_SOURCE_SHA = '97258ae4b9351525ae63f10a0482c4991fea0d4fa8b95e1d137b4fae65076dc8'
FIELDS = [
    {'name': 'row_id', 'type': 'STRING', 'nullable': False},
    {'name': 'group_id', 'type': 'STRING'},
    {'name': 'amount', 'type': 'DECIMAL', 'precision': 18, 'scale': 2},
    {'name': 'quantity', 'type': 'INT64', 'nullable': False},
]


def decimal_spec(fmt, variant='five'):
    """Return the four-column raw-row contract, including the nullable group."""
    if fmt not in SOURCE_SHA or variant not in {'five', 'zero'} or (variant == 'zero' and fmt != 'CSV'):
        raise ValueError('P0 decimal format invalid')
    source_id, revision_id = str(uuid4()), str(uuid4())
    design = {
        'requirements': [{'id': 'R1',
                          'text': ('確認 P0 零列來源不產生輸出' if variant == 'zero'
                                   else '保留 P0 五筆小數原列'),
                          'acceptance': ('來源為零列時，結果與帳本均不可新增。'
                                         if variant == 'zero' else
                                         '逐列驗證精確小數、NULL 與數量，不截欄位。')}],
        'sources': [{'id': 'decimal', 'source_id': source_id,
                     'contract_revision_id': revision_id}],
        'rules': [{'id': 'selected', 'op': 'SELECT', 'input': 'decimal',
                   'requirement_ids': ['R1'],
                   'columns': [{'source': field['name'], 'target': field['name']}
                               for field in FIELDS]}],
        'output': 'selected',
        'target': {'connection_ref': 'aiserver_trial',
                   'schema_name': 'etl_ai_p4_decimal', 'table_name': 'raw_rows',
                   'mode': 'APPEND', 'error_policy': 'REJECT_BATCH',
                   'fields': deepcopy(FIELDS)},
    }
    contract = {'name': 'p0_decimal_raw', 'data_nature': 'synthetic',
                'format': fmt, 'fields': deepcopy(FIELDS)}
    if fmt == 'XLSX':
        contract['sheet_name'] = 'Data'
    filename = ('p0_decimal_empty.csv' if variant == 'zero' else
                f'p0_decimal.{fmt.lower()}')
    raw = (FIXTURES / filename).read_bytes()
    assert sha256(raw).hexdigest() == (ZERO_SOURCE_SHA if variant == 'zero' else SOURCE_SHA[fmt])
    return design, contract, raw


def decimal_case(fmt, variant='five'):
    design, contract, raw = decimal_spec(fmt, variant)
    source = design['sources'][0]
    contracts = {source['source_id']: {
        'revision_id': source['contract_revision_id'], 'contract': contract}}
    return plan(Design.model_validate(design), contracts), raw


@pytest.mark.parametrize('fmt', ['CSV', 'XLSX'])
def test_p0_decimal_source_exact_five_row_oracle(fmt):
    _, contract, raw = decimal_spec(fmt)
    fields = ContractInput.model_validate(contract).fields
    parsed = (inspect_csv(BytesIO(raw), fields) if fmt == 'CSV' else
              inspect_xlsx(BytesIO(raw), fields, sheet_name='Data'))
    assert parsed['row_count'] == 5
    assert parsed['preview'] == [
        {'row_id': 'A1', 'group_id': 'G1', 'amount': '10.25', 'quantity': '2'},
        {'row_id': 'A2', 'group_id': 'G1', 'amount': None, 'quantity': '1'},
        {'row_id': 'A3', 'group_id': 'G2', 'amount': '0.00', 'quantity': '0'},
        {'row_id': 'A4', 'group_id': 'G2', 'amount': '-3.50', 'quantity': '3'},
        {'row_id': 'A5', 'group_id': None, 'amount': '100.00', 'quantity': '1'},
    ]


def test_p0_zero_decimal_source_is_exact_header_only_and_binds_once():
    compiled, raw = decimal_case('CSV', 'zero')
    assert sha256(raw).hexdigest() == ZERO_SOURCE_SHA
    _, contract, _ = decimal_spec('CSV', 'zero')
    parsed = inspect_csv(BytesIO(raw), ContractInput.model_validate(contract).fields)
    assert parsed['row_count'] == 0 and parsed['preview'] == []
    node = compiled['nodes'][0]
    candidate, manifest = fixed_append_draft(compiled, {node['id']: raw})
    bound_hpl, bound = bind_staging(
        compiled, {node['id']: raw}, candidate, manifest, uuid4(),
        staging_schema=RUNTIME_STAGING_SCHEMA)
    assert manifest['source_row_count'] == 0
    assert bound['source_bindings'][0]['source_row_count'] == 0
    assert bound['source_bindings'][0]['source_sha256'] == ZERO_SOURCE_SHA
    assert bound['staging_only'] is True
    assert bound['final_write_authorized'] is False
    assert sha256(bound_hpl).hexdigest() == bound['bound_hpl_sha256']
    with pytest.raises(DomainError):
        bind_staging(compiled, {node['id']: raw + b'A1,G1,1.00,1\n'},
                     candidate, manifest, uuid4(),
                     staging_schema=RUNTIME_STAGING_SCHEMA)


@pytest.mark.parametrize('fmt', ['CSV', 'XLSX'])
def test_p0_decimal_candidate_preserves_four_columns_and_five_rows(fmt):
    compiled, source = decimal_case(fmt)
    node = compiled['nodes'][0]
    candidate, manifest = fixed_append_draft(compiled, {node['id']: source})
    run_id = uuid4()
    bound_hpl, bound = bind_staging(
        compiled, {node['id']: source}, candidate, manifest, run_id,
        staging_schema=RUNTIME_STAGING_SCHEMA)
    assert manifest['source_row_count'] == 5
    assert bound['source_bindings'][0]['source_row_count'] == 5
    assert bound['source_bindings'][0]['source_sha256'] == SOURCE_SHA[fmt]
    assert bound['target_spec'] == manifest['target_spec']
    assert bound['target_digest'] == digest(bound['target_spec'])
    assert bound['staging_columns'] == [
        {'position': position, 'stream_name': field['name'],
         'staging_column': f'c{position:04d}'}
        for position, field in enumerate(FIELDS, 1)
    ]
    assert bound['staging_schema'] == RUNTIME_STAGING_SCHEMA
    assert bound['staging_table'] == 'stg_' + run_id.hex
    assert bound['staging_only'] is True
    assert bound['final_write_authorized'] is False
    assert bound['candidate_hpl_sha256'] == sha256(candidate).hexdigest()
    assert bound['bound_hpl_sha256'] == sha256(bound_hpl).hexdigest()
    assert bound['manifest_digest'] == digest({
        key: value for key, value in bound.items() if key != 'manifest_digest'})
    outputs = [item for item in ET.fromstring(bound_hpl).findall('transform')
               if item.findtext('type') == 'TableOutput']
    assert len(outputs) == 1
    assert [outputs[0].findtext(key) for key in ('schema', 'table')] == [
        RUNTIME_STAGING_SCHEMA, 'stg_' + run_id.hex]
    assert [(f.findtext('stream_name'), f.findtext('column_name'))
            for f in outputs[0].findall('fields/field')] == [
                (field['name'], f'c{position:04d}')
                for position, field in enumerate(FIELDS, 1)]


@pytest.mark.parametrize('fmt', ['CSV', 'XLSX'])
def test_p0_decimal_binding_rejects_changed_source_or_target(fmt):
    compiled, source = decimal_case(fmt)
    node = compiled['nodes'][0]
    candidate, manifest = fixed_append_draft(compiled, {node['id']: source})
    changed = source.replace(b'A1,', b'Z1,') if fmt == 'CSV' else source + b'changed'
    with pytest.raises(DomainError) as source_error:
        bind_staging(compiled, {node['id']: changed}, candidate,
                     manifest, uuid4(), staging_schema=RUNTIME_STAGING_SCHEMA)
    assert source_error.value.code == 'P4_CANDIDATE_INTEGRITY'
    altered = deepcopy(manifest)
    altered['target_spec']['table_name'] = 'wrong'
    with pytest.raises(DomainError) as target_error:
        bind_staging(compiled, {node['id']: source}, candidate,
                     altered, uuid4(), staging_schema=RUNTIME_STAGING_SCHEMA)
    assert target_error.value.code == 'P4_CANDIDATE_INTEGRITY'
