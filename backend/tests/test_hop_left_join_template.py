from copy import deepcopy
from hashlib import sha256
from uuid import uuid4
from xml.etree import ElementTree as ET

import pytest
from app.capability_compiler import plan
from app.contracts import DomainError, digest
from app.design_contract import Design
from app.hop_left_join_template import left_join_probe

LEFT = (b'customer_id,region,amount\nC1,A,1.00\nC2,A,2.00\n'
        b'C3,B,3.00\nC4,\\N,4.00\nC5,Z,5.00\n')
RIGHT = b'region,label\nA,Alpha\nB,Beta\n\\N,NullRegion\n'
RIGHT_DUP = b'region,label\nA,Alpha\nA,Alternate\nB,Beta\n'
LEFT_UNIQUE = b'customer_id,region,amount\nC1,A,1.00\nC3,B,3.00\n'
LEFT_EMPTY = b'customer_id,region,amount\n'
RIGHT_EMPTY = b'region,label\n'


def scenario(left=LEFT, right=RIGHT, cardinality='MANY_TO_ONE'):
    left_id, right_id, left_revision, right_revision = [str(uuid4()) for _ in range(4)]
    left_fields = [{'name': 'customer_id', 'type': 'STRING', 'nullable': False},
                   {'name': 'region', 'type': 'STRING'},
                   {'name': 'amount', 'type': 'DECIMAL', 'precision': 8, 'scale': 2}]
    right_fields = [{'name': 'region', 'type': 'STRING'},
                    {'name': 'label', 'type': 'STRING'}]
    output = [{**field, 'name': 'c_' + field['name']} for field in left_fields]
    output += [{**field, 'name': 'r_' + field['name'], 'nullable': True}
               for field in right_fields]
    design = {
        'requirements': [{'id': 'R1', 'text': '依區域連接兩個來源',
                          'acceptance': '未匹配、NULL 與重複鍵受控'}],
        'sources': [{'id': 'customers', 'source_id': left_id,
                     'contract_revision_id': left_revision},
                    {'id': 'regions', 'source_id': right_id,
                     'contract_revision_id': right_revision}],
        'rules': [{'id': 'joined', 'op': 'LEFT_JOIN', 'input': 'customers',
                   'right': 'regions', 'requirement_ids': ['R1'],
                   'keys': [{'left': 'region', 'right': 'region'}],
                   'cardinality': cardinality,
                   'left_prefix': 'c_', 'right_prefix': 'r_'}],
        'output': 'joined',
        'target': {'connection_ref': 'trial', 'schema_name': 'synthetic',
                   'table_name': 'join_probe', 'fields': output},
    }
    contracts = {
        left_id: {'revision_id': left_revision,
                  'contract': {'name': 'synthetic_customers', 'data_nature': 'synthetic',
                               'format': 'CSV', 'fields': left_fields}},
        right_id: {'revision_id': right_revision,
                   'contract': {'name': 'synthetic_regions', 'data_nature': 'synthetic',
                                'format': 'CSV', 'fields': right_fields}},
    }
    return plan(Design.model_validate(design), contracts)


def prepared(left=LEFT, right=RIGHT, cardinality='MANY_TO_ONE'):
    compiled = scenario(left, right, cardinality)
    return compiled, {'customers': left, 'regions': right}


@pytest.mark.parametrize('left,right,cardinality,rows', [
    (LEFT, RIGHT, 'MANY_TO_ONE', (5, 3)),
    (LEFT_UNIQUE, RIGHT_DUP, 'ONE_TO_MANY', (2, 3)),
    (LEFT_EMPTY, RIGHT, 'MANY_TO_ONE', (0, 3)),
    (LEFT, RIGHT_EMPTY, 'MANY_TO_ONE', (5, 0)),
])
def test_join_probe_binds_two_sources(left, right, cardinality, rows):
    compiled, sources = prepared(left, right, cardinality)
    hpl, manifest = left_join_probe(compiled, sources)
    assert left_join_probe(compiled, sources) == (hpl, manifest)
    assert manifest['left']['source_sha256'] == sha256(left).hexdigest()
    assert manifest['right']['source_sha256'] == sha256(right).hexdigest()
    assert (manifest['left']['source_row_count'],
            manifest['right']['source_row_count']) == rows
    assert manifest['hpl_sha256'] == sha256(hpl).hexdigest()
    assert manifest['manifest_digest'] == digest({k: v for k, v in manifest.items()
                                                  if k != 'manifest_digest'})
    assert manifest['execution_ready'] is False
    root = ET.fromstring(hpl)
    merge = [t for t in root.findall('transform') if t.findtext('type') == 'MergeJoin']
    assert len(merge) == 1 and merge[0].findtext('join_type') == 'LEFT OUTER'
    output = next(t for t in root.findall('transform')
                  if t.findtext('name') == 'Probe output')
    names = [field.findtext('name') for field in output.findall('fields/field')]
    assert names[-2:] == [manifest['trace_fields']['left'],
                          manifest['trace_fields']['right']]
    assert len(names) == len(compiled['target']['spec']['fields']) + 2
    assert len({t.findtext('name') for t in root.findall('transform')}) == len(root.findall('transform'))
    assert not any(t.findtext('type') == 'TableOutput' for t in root.findall('transform'))


def test_forged_join_plan_or_missing_source_rejected():
    compiled, sources = prepared()
    forged = deepcopy(compiled)
    forged['nodes'][-1]['inputs'] = ['regions', 'customers']
    forged['plan_digest'] = digest({k: v for k, v in forged.items() if k != 'plan_digest'})
    with pytest.raises(DomainError):
        left_join_probe(forged, sources)
    with pytest.raises(DomainError):
        left_join_probe(compiled, {'customers': sources['customers']})
