from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest
from app.capability_compiler import plan, render
from app.contracts import DomainError, digest
from app.design_contract import Design
from app.hop_composed_candidate import composed_probe
from hop_scenario import cast_matrix_scenario


def prepared():
    raw, contracts = cast_matrix_scenario()
    raw['rules'] += [
        {'id': 'filtered', 'op': 'FILTER', 'input': 'casted',
         'requirement_ids': ['R1'], 'predicates': [
             {'field': 'row_id', 'comparison': 'NE', 'value': '0'}]},
        {'id': 'sorted', 'op': 'SORT', 'input': 'filtered',
         'requirement_ids': ['R1'], 'order': [
             {'field': 'row_id', 'direction': 'DESC', 'nulls': 'LAST'}]},
    ]
    raw['output'] = 'sorted'
    source = Path(__file__).parent / 'fixtures/hop/cast_matrix_positive.csv'
    return plan(Design.model_validate(raw), contracts), source.read_bytes()


def test_composed_bytes_manifest_and_closed_product_gate():
    compiled, source = prepared()
    artifact, manifest = composed_probe(compiled, source)
    again, same = composed_probe(compiled, source)
    assert artifact == again and manifest == same
    assert manifest['source_sha256'] == sha256(source).hexdigest()
    assert manifest['hpl_sha256'] == sha256(artifact).hexdigest()
    assert manifest['plan_digest'] == compiled['plan_digest']
    assert manifest['manifest_digest'] == digest({k: v for k, v in manifest.items()
                                                  if k != 'manifest_digest'})
    assert manifest['execution_ready'] is False
    root = ET.fromstring(artifact)
    assert [item.findtext('name') for item in root.findall('transform')][-4:] == [
        'Filter typed rows', 'Build typed sort keys', 'Sort typed rows',
        'Keep typed result fields']
    assert [(h.findtext('from'), h.findtext('to')) for h in root.findall('order/hop')][-5:] == [
        ('Cast matrix fields', 'Filter typed rows'),
        ('Filter typed rows', 'Build typed sort keys'),
        ('Build typed sort keys', 'Sort typed rows'),
        ('Sort typed rows', 'Keep typed result fields'),
        ('Keep typed result fields', 'Verify cast matrix')]
    assert 'TableOutput' not in artifact.decode()
    with pytest.raises(DomainError) as error:
        render(compiled)
    assert error.value.code == 'COMPILER_RENDERER_NOT_READY'


@pytest.mark.parametrize('change', ['plan', 'source', 'filter', 'sort', 'fields', 'order'])
def test_composed_rejects_modified_plan(change):
    compiled, source = prepared()
    altered = deepcopy(compiled)
    if change == 'plan':
        altered['plan_digest'] = '0' * 64
    elif change == 'source':
        altered['nodes'][0]['parameters']['contract']['fields'][0]['name'] = 'wrong'
    elif change == 'filter':
        altered['nodes'][3]['parameters']['rule']['predicates'][0]['value'] = '1'
    elif change == 'sort':
        altered['nodes'][4]['parameters']['rule']['order'][0]['direction'] = 'ASC'
    elif change == 'fields':
        altered['nodes'][4]['fields'][0]['name'] = 'wrong'
    else:
        altered['nodes'][4]['inputs'] = ['selected']
    if change != 'plan':
        altered['plan_digest'] = digest({k: v for k, v in altered.items()
                                         if k != 'plan_digest'})
    with pytest.raises(DomainError):
        composed_probe(altered, source)


def test_composed_rejects_unbound_source_type_and_scope():
    compiled, source = prepared()
    with pytest.raises(DomainError) as error:
        composed_probe(compiled, 'not bytes')
    assert error.value.code == 'HOP_SOURCE_BINDING'
    altered = deepcopy(compiled)
    altered['nodes'] = altered['nodes'][:-1]
    altered['output'] = altered['nodes'][-1]['id']
    altered['plan_digest'] = digest({k: v for k, v in altered.items()
                                     if k != 'plan_digest'})
    with pytest.raises(DomainError) as error:
        composed_probe(altered, source)
    assert error.value.code == 'HOP_COMPOSE_SCOPE'
