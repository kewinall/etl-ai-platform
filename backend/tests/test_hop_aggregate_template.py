from copy import deepcopy
from hashlib import sha256
from uuid import uuid4
from xml.etree import ElementTree as ET

import pytest
from app.capability_compiler import plan
from app.contracts import DomainError, digest
from app.design_contract import Aggregate, Design
from app.hop_aggregate_template import aggregate_probe

CSV = (b'group_id,amount,tag\nA,1.25,x\nA,2.50,\\N\n'
       b'B,\\N,y\nB,3.75,z\n')
EMPTY = b'group_id,amount,tag\n'
ALL_NULL = b'group_id,amount,tag\nC,\\N,\\N\nC,\\N,\\N\n'


def scenario(groups=None, source=CSV, sum_precision=14):
    if groups is None:
        groups = ['group_id']
    source_id, revision_id = str(uuid4()), str(uuid4())
    fields = [{'name': 'group_id', 'type': 'STRING', 'nullable': False},
              {'name': 'amount', 'type': 'DECIMAL', 'precision': 12, 'scale': 2},
              {'name': 'tag', 'type': 'STRING'}]
    metrics = [
        {'op': 'COUNT_ROWS', 'output': {'name': 'n_rows', 'type': 'INT64', 'nullable': False}},
        {'op': 'COUNT_NON_NULL', 'source': 'tag',
         'output': {'name': 'n_tags', 'type': 'INT64', 'nullable': False}},
        {'op': 'SUM', 'source': 'amount',
         'output': {'name': 'amount_sum', 'type': 'DECIMAL',
                    'precision': sum_precision, 'scale': 2}},
        {'op': 'MIN', 'source': 'amount',
         'output': {'name': 'amount_min', 'type': 'DECIMAL', 'precision': 12, 'scale': 2}},
        {'op': 'MAX', 'source': 'amount',
         'output': {'name': 'amount_max', 'type': 'DECIMAL', 'precision': 12, 'scale': 2}},
    ]
    design = {'requirements': [{'id': 'R1', 'text': '計算精確聚合',
                                'acceptance': '空值與小數精度正確'}],
              'sources': [{'id': 'input', 'source_id': source_id,
                           'contract_revision_id': revision_id}],
              'rules': [
                  {'id': 'selected', 'op': 'SELECT', 'input': 'input',
                   'requirement_ids': ['R1'],
                   'columns': [{'source': f['name'], 'target': f['name']} for f in fields]},
                  {'id': 'summary', 'op': 'AGGREGATE', 'input': 'selected',
                   'requirement_ids': ['R1'], 'groups': groups, 'metrics': metrics}],
              'output': 'summary',
              'target': {'connection_ref': 'trial', 'schema_name': 'synthetic',
                         'table_name': 'aggregate_probe',
                         'fields': [f for f in fields if f['name'] in groups]
                         + [m['output'] for m in metrics]}}
    contract = {'name': 'synthetic_aggregate', 'data_nature': 'synthetic',
                'format': 'CSV', 'fields': fields}
    return plan(Design.model_validate(design),
                {source_id: {'revision_id': revision_id, 'contract': contract}}), source


@pytest.mark.parametrize('groups,source,count', [(['group_id'], CSV, 4),
                                                 ([], EMPTY, 0),
                                                 (['group_id'], EMPTY, 0),
                                                 (['group_id'], ALL_NULL, 2)])
def test_fixed_group_by_template_binds_plan_and_source(groups, source, count):
    compiled, source = scenario(groups, source)
    hpl, manifest = aggregate_probe(compiled, source)
    assert aggregate_probe(compiled, source) == (hpl, manifest)
    assert manifest['source_row_count'] == count
    assert manifest['source_sha256'] == sha256(source).hexdigest()
    assert manifest['hpl_sha256'] == sha256(hpl).hexdigest()
    assert manifest['manifest_digest'] == digest({k: v for k, v in manifest.items()
                                                  if k != 'manifest_digest'})
    assert manifest['execution_ready'] is False
    root = ET.fromstring(hpl)
    transform = [t for t in root.findall('transform')
                 if t.findtext('type') == 'MemoryGroupBy']
    assert len(transform) == 1
    assert [f.findtext('name') for f in transform[0].findall('group/field')] == groups
    assert [f.findtext('type') for f in transform[0].findall('fields/field')] == [
        'COUNT_ANY', 'COUNT_ALL', 'SUM', 'MIN', 'MAX']
    assert not any(t.findtext('type') == 'TableOutput' for t in root.findall('transform'))


def test_forged_aggregate_rule_and_source_are_rejected():
    compiled, source = scenario()
    forged = deepcopy(compiled)
    forged['nodes'][-1]['parameters']['rule']['metrics'][0]['op'] = 'SUM'
    forged['nodes'][-1]['parameters']['rule_digest'] = digest(
        forged['nodes'][-1]['parameters']['rule'])
    forged['plan_digest'] = digest({k: v for k, v in forged.items() if k != 'plan_digest'})
    with pytest.raises(DomainError):
        aggregate_probe(forged, source)
    with pytest.raises(DomainError):
        aggregate_probe(compiled, b'wrong,header\n')


def test_rehashed_forged_metric_type_is_rejected():
    compiled, source = scenario()
    forged = deepcopy(compiled)
    metric = forged['nodes'][-1]['parameters']['rule']['metrics'][2]
    metric['output']['type'] = 'STRING'
    metric['output'].pop('precision')
    metric['output'].pop('scale')
    forged['nodes'][-1]['parameters']['rule'] = Aggregate.model_validate(
        forged['nodes'][-1]['parameters']['rule']).model_dump()
    metric = forged['nodes'][-1]['parameters']['rule']['metrics'][2]
    forged['nodes'][-1]['parameters']['rule_digest'] = digest(
        forged['nodes'][-1]['parameters']['rule'])
    forged['nodes'][-1]['fields'][3] = metric['output']
    forged['nodes'][-1]['fields_digest'] = digest(forged['nodes'][-1]['fields'])
    forged['target']['spec']['fields'][3] = metric['output']
    forged['target']['target_digest'] = digest(forged['target']['spec'])
    forged['plan_digest'] = digest({k: v for k, v in forged.items() if k != 'plan_digest'})
    with pytest.raises(DomainError) as error:
        aggregate_probe(forged, source)
    assert error.value.code == 'HOP_AGGREGATE_METRIC_TYPE'
