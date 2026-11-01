"""Pin the P0 five-row customer source before any P4 physical publication."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from uuid import uuid4
from xml.etree import ElementTree as ET

import pytest
from app.capability_compiler import plan
from app.contracts import DomainError, digest
from app.design_contract import Design
from app.p3_fixed_drafts import fixed_append_draft
from app.p4_staging_bind import RUNTIME_STAGING_SCHEMA, bind_staging
from hop_scenario import scenario

FIXTURES = Path(__file__).parent / 'fixtures' / 'hop'
SOURCE_SHA = {
    'CSV': '47e92cd7ef5f51774e1eb11006e654dcf98505495495334c8b1f59252d6659af',
    'XLSX': '15ea35286f4664063b6fb0df655c7b96578285e9d9b03e3cd074f93ff48b1641',
}


def customer_spec(fmt):
    design, contracts = scenario(fmt)
    design['requirements'] = [{
        'id': 'R1', 'text': '計算各地區有效客戶',
        'acceptance': '北區一筆、南區兩筆，空客戶代碼不計。'}]
    design['rules'] = [
        {'id': 'active', 'op': 'FILTER', 'input': 'customers',
         'requirement_ids': ['R1'], 'predicates': [
             {'field': 'status', 'comparison': 'EQ', 'value': 'ACTIVE'},
             {'field': 'customer_id', 'comparison': 'IS_NOT_NULL'}]},
        {'id': 'counts', 'op': 'AGGREGATE', 'input': 'active',
         'requirement_ids': ['R1'], 'groups': ['region'],
         'metrics': [{'op': 'COUNT_ROWS', 'output': {
             'name': 'n_customers', 'type': 'INT64', 'nullable': False}}]},
    ]
    design['output'] = 'counts'
    design['target'] = {
        'connection_ref': 'aiserver_trial', 'schema_name': 'etl_ai_p4_customer',
        'table_name': 'region_counts',
        'fields': [{'name': 'region', 'type': 'STRING', 'nullable': False},
                   {'name': 'n_customers', 'type': 'INT64', 'nullable': False}]}
    source = (FIXTURES / f'customer.{fmt.lower()}').read_bytes()
    assert sha256(source).hexdigest() == SOURCE_SHA[fmt]
    source_id = design['sources'][0]['source_id']
    return design, contracts[source_id]['contract'], source


def customer_case(fmt):
    design, contract, raw = customer_spec(fmt)
    source = design['sources'][0]
    contracts = {source['source_id']: {
        'revision_id': source['contract_revision_id'], 'contract': contract}}
    return plan(Design.model_validate(design), contracts), raw


@pytest.mark.parametrize('fmt', ['CSV', 'XLSX'])
def test_p0_customer_candidate_binds_five_rows_to_single_runtime_stage(fmt):
    compiled, source = customer_case(fmt)
    node = compiled['nodes'][0]
    candidate, manifest = fixed_append_draft(compiled, {node['id']: source})
    run_id = uuid4()
    bound_hpl, bound = bind_staging(
        compiled, {node['id']: source}, candidate, manifest, run_id,
        staging_schema=RUNTIME_STAGING_SCHEMA)
    assert manifest['source_bindings'][0]['source_row_count'] == 5
    assert bound['source_bindings'][0]['source_row_count'] == 5
    assert bound['source_bindings'][0]['source_sha256'] == SOURCE_SHA[fmt]
    assert bound['target_spec'] == manifest['target_spec']
    assert bound['target_digest'] == digest(bound['target_spec'])
    assert bound['staging_columns'] == [
        {'position': 1, 'stream_name': 'region', 'staging_column': 'c0001'},
        {'position': 2, 'stream_name': 'n_customers', 'staging_column': 'c0002'},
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


@pytest.mark.parametrize('fmt', ['CSV', 'XLSX'])
def test_p0_customer_binding_rejects_source_and_target_changes(fmt):
    compiled, source = customer_case(fmt)
    node = compiled['nodes'][0]
    candidate, manifest = fixed_append_draft(compiled, {node['id']: source})
    changed_source = (source.replace(b'C1,', b'Z1,') if fmt == 'CSV'
                      else source + b'changed')
    with pytest.raises(DomainError) as source_error:
        bind_staging(compiled, {node['id']: changed_source}, candidate,
                     manifest, uuid4(), staging_schema=RUNTIME_STAGING_SCHEMA)
    assert source_error.value.code == 'P4_CANDIDATE_INTEGRITY'
    altered = deepcopy(manifest)
    altered['target_spec']['table_name'] = 'wrong'
    with pytest.raises(DomainError) as target_error:
        bind_staging(compiled, {node['id']: source}, candidate,
                     altered, uuid4(), staging_schema=RUNTIME_STAGING_SCHEMA)
    assert target_error.value.code == 'P4_CANDIDATE_INTEGRITY'
