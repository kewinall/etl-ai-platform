from hashlib import sha256
from xml.etree import ElementTree as ET

import pytest
from app.contracts import DomainError
from app.p3_candidate_validator import validate_unbound_append
from app.p3_fixed_drafts import fixed_append_draft
from test_hop_aggregate_template import scenario as aggregate_scenario
from test_hop_dedup_template import scenario as dedup_scenario
from test_hop_left_join_template import prepared as join_prepared
from test_hop_linear_renderer import csv_chain


@pytest.mark.parametrize('scenario,terminal', [
    (aggregate_scenario, 'AGGREGATE'), (dedup_scenario, 'DEDUPLICATE'),
    (join_prepared, 'LEFT_JOIN'), (csv_chain, 'SORT'),
])
def test_fixed_draft_has_exact_target_and_no_runtime_binding(scenario, terminal):
    plan, raw = scenario()
    sources = raw if isinstance(raw, dict) else {plan['nodes'][0]['id']: raw}
    hpl, manifest = fixed_append_draft(plan, sources)
    assert fixed_append_draft(plan, sources) == (hpl, manifest)
    assert manifest['hpl_sha256'] == sha256(hpl).hexdigest()
    assert manifest['plan_digest'] == plan['plan_digest']
    assert manifest['connection_binding'] == 'UNBOUND'
    assert manifest['execution_ready'] is False
    assert plan['nodes'][-1]['capability_id'] == terminal
    root = ET.fromstring(hpl)
    table = [item for item in root.findall('transform')
             if item.findtext('type') == 'TableOutput']
    assert len(table) == 1
    assert table[0].findtext('connection') == '__P4_STAGING_CONNECTION_UNBOUND__'
    assert [field.findtext('stream_name') for field in table[0].findall('fields/field')] == [
        field['name'] for field in plan['target']['spec']['fields']]
    assert not root.findall('.//sql')
    assert '/home/' not in hpl.decode() and '/tmp/' not in hpl.decode()
    if terminal == 'LEFT_JOIN':
        assert len(manifest['source_bindings']) == 2
        assert any(item.findtext('name') == 'Drop synthetic JOIN trace'
                   for item in root.findall('transform'))


def test_draft_rejects_missing_source_and_non_matching_bytes():
    plan, sources = join_prepared()
    with pytest.raises(DomainError) as error:
        fixed_append_draft(plan, {'customers': sources['customers']})
    assert error.value.code == 'HOP_DRAFT_SOURCE_SCOPE'
    with pytest.raises(DomainError):
        fixed_append_draft(plan, {**sources, 'regions': b'bad,header\n'})


def test_join_internal_reference_must_match_two_incoming_hops():
    plan, sources = join_prepared()
    hpl, manifest = fixed_append_draft(plan, sources)
    root = ET.fromstring(hpl)
    merge = next(item for item in root.findall('transform')
                 if item.findtext('type') == 'MergeJoin')
    merge.find('transform1').text = 'missing left branch'
    with pytest.raises(DomainError) as error:
        validate_unbound_append(ET.tostring(root), manifest, plan)
    assert error.value.code == 'HOP_CANDIDATE_REFERENCE'
    assert error.value.details['node'] == 'P3 controlled LEFT JOIN'
