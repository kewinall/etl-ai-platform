from copy import deepcopy
from xml.etree import ElementTree as ET

import pytest
from app.contracts import DomainError, digest
from app.hop_append_template import append_draft
from app.p3_candidate_validator import validate_unbound_append
from test_hop_linear_renderer import csv_chain


def _candidate():
    plan, source = csv_chain()
    hpl, manifest = append_draft(plan, source)
    return plan, hpl, manifest


def _mutate(hpl, change):
    root = ET.fromstring(hpl)
    change(root)
    return ET.tostring(root, encoding='utf-8')


def _assert_rejected(plan, hpl, manifest, code):
    with pytest.raises(DomainError) as error:
        validate_unbound_append(hpl, manifest, plan)
    assert error.value.code == code


def test_valid_draft_has_bound_plan_hash_and_remains_unexecutable():
    plan, hpl, manifest = _candidate()
    result = validate_unbound_append(hpl, manifest, plan)
    assert result['hpl_sha256'] == manifest['hpl_sha256']
    assert result['plan_digest'] == plan['plan_digest']
    assert result['execution_ready'] is False
    assert result['transform_count'] > 2


def test_missing_hop_reference_identifies_edge_and_never_opens_candidate():
    plan, hpl, manifest = _candidate()
    broken = _mutate(hpl, lambda root: root.find('order/hop/to').__setattr__('text',
                                                                          'missing source'))
    with pytest.raises(DomainError) as error:
        validate_unbound_append(broken, manifest, plan)
    assert error.value.code == 'HOP_CANDIDATE_REFERENCE'
    assert error.value.details['target'] == 'missing source'


@pytest.mark.parametrize('kind', ['Shell', 'ExecSQL', 'TextFileOutput'])
def test_forbidden_transform_points_to_node(kind):
    plan, hpl, manifest = _candidate()
    def change(root):
        item = root.find('transform')
        item.find('type').text = kind
    broken = _mutate(hpl, change)
    with pytest.raises(DomainError) as error:
        validate_unbound_append(broken, manifest, plan)
    assert error.value.code == 'HOP_CANDIDATE_FORBIDDEN_NODE'
    assert error.value.details['transform_type'] == kind


def test_sensitive_connection_machine_path_and_sql_are_rejected():
    plan, hpl, manifest = _candidate()
    for tag, value, code in (
        ('password', 'secret', 'HOP_CANDIDATE_SENSITIVE'),
        ('sql', 'DELETE FROM t', 'HOP_CANDIDATE_SENSITIVE'),
        ('filename', '/home/user/source.csv', 'HOP_CANDIDATE_PATH'),
        ('connection', 'production', 'HOP_CANDIDATE_CONNECTION'),
    ):
        def change(root, tag=tag, value=value):
            ET.SubElement(root.find('transform'), tag).text = value
        _assert_rejected(plan, _mutate(hpl, change), manifest, code)


def test_changed_approved_plan_or_manifest_cannot_reuse_old_artifact():
    plan, hpl, manifest = _candidate()
    stale = deepcopy(plan)
    stale['design_digest'] = '0' * 64
    stale['plan_digest'] = digest({key: value for key, value in stale.items()
                                  if key != 'plan_digest'})
    _assert_rejected(stale, hpl, manifest, 'HOP_CANDIDATE_BASIS')
    changed_manifest = {**manifest, 'hpl_sha256': '0' * 64}
    changed_manifest['manifest_digest'] = digest({k: v for k, v in changed_manifest.items()
                                                  if k != 'manifest_digest'})
    _assert_rejected(plan, hpl, changed_manifest, 'HOP_CANDIDATE_BASIS')


def test_xml_entity_is_rejected_before_parse():
    plan, hpl, manifest = _candidate()
    _assert_rejected(plan, b'<!DOCTYPE pipeline [<!ENTITY x SYSTEM "file:///etc/passwd">]>' + hpl,
                     manifest, 'HOP_CANDIDATE_XML')
