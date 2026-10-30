from copy import deepcopy
from uuid import uuid4

import pytest
from app.capability_compiler import plan, registered_templates, render
from app.contracts import DomainError, digest
from app.design_contract import Design
from app.source_contracts import ContractInput
from pydantic import ValidationError


def scenario():
    source_id, revision_id = str(uuid4()), str(uuid4())
    field = lambda name, kind='STRING', **options: {'name': name, 'type': kind, **options}
    contract = {
        'name': 'synthetic_customers', 'data_nature': 'synthetic', 'format': 'CSV',
        'fields': [field('region'), field('customer_id'), field('status')],
    }
    design = {
        'requirements': [{'id': 'R1', 'text': '依地區統計有效客戶', 'acceptance': '北區 1'}],
        'sources': [{'id': 'customers', 'source_id': source_id,
                     'contract_revision_id': revision_id}],
        'rules': [
            {'id': 'active', 'op': 'FILTER', 'input': 'customers',
             'requirement_ids': ['R1'],
             'predicates': [{'field': 'status', 'comparison': 'EQ', 'value': 'ACTIVE'}]},
            {'id': 'counts', 'op': 'AGGREGATE', 'input': 'active',
             'requirement_ids': ['R1'], 'groups': ['region'],
             'metrics': [{'op': 'COUNT_NON_NULL', 'source': 'customer_id',
                          'output': field('customer_count', 'INT64', nullable=False)}]},
        ],
        'output': 'counts',
        'target': {'connection_ref': 'trial', 'schema_name': 'synthetic',
                   'table_name': 'counts', 'fields': [field('region'),
                   field('customer_count', 'INT64', nullable=False)]},
    }
    return design, {source_id: {'revision_id': revision_id, 'contract': contract}}


def test_plan_is_deterministic_content_addressed_and_never_executable():
    raw, contracts = scenario()
    original = deepcopy((raw, contracts))
    first = plan(Design.model_validate(raw), contracts)
    assert first == plan(Design.model_validate(raw), contracts)
    assert (raw, contracts) == original
    assert [node['capability_id'] for node in first['nodes']] == [
        'SOURCE_CSV', 'FILTER', 'AGGREGATE']
    assert first['nodes'][0]['parameters']['contract']['format'] == 'CSV'
    assert first['nodes'][1]['parameters']['rule']['op'] == 'FILTER'
    assert first['nodes'][2]['fields'][1]['type'] == 'INT64'
    assert first['target']['spec']['mode'] == 'APPEND'
    assert first['nodes'][0]['parameters']['contract_digest'] == digest(
        ContractInput.model_validate(contracts[next(iter(contracts))]['contract']).model_dump())
    assert first['target']['capability_id'] == 'TARGET_APPEND'
    assert first['artifact_status'] == 'NOT_RENDERED'
    assert first['execution_ready'] is False
    assert first['plan_digest'] == digest({key: value for key, value in first.items()
                                         if key != 'plan_digest'})
    with pytest.raises(DomainError) as error:
        render(first)
    assert error.value.code == 'COMPILER_RENDERER_NOT_READY'


def test_plan_changes_with_bound_contract_and_rule_and_fails_closed_on_invalid_binding():
    raw, contracts = scenario()
    baseline = plan(Design.model_validate(raw), contracts)
    changed = deepcopy(raw)
    changed['rules'][0]['predicates'][0]['value'] = 'PENDING'
    assert plan(Design.model_validate(changed), contracts)['plan_digest'] != baseline['plan_digest']
    changed_contracts = deepcopy(contracts)
    changed_contracts[next(iter(contracts))]['contract']['fields'][0]['length'] = 60
    assert plan(Design.model_validate(raw), changed_contracts)['plan_digest'] != baseline['plan_digest']
    changed_contracts[next(iter(contracts))]['revision_id'] = str(uuid4())
    with pytest.raises(DomainError) as error:
        plan(Design.model_validate(raw), changed_contracts)
    assert error.value.code == 'DESIGN_SOURCE_REVISION'


def test_template_registry_cannot_be_extended_by_candidate_content():
    raw, contracts = scenario()
    raw['rules'][0]['op'] = 'EXEC_SQL'
    with pytest.raises(ValidationError):
        plan(Design.model_validate(raw), contracts)
    manifests = registered_templates()
    manifests[0]['renderer_ready'] = True
    assert all(not item['renderer_ready'] for item in registered_templates())
