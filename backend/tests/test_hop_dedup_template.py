from copy import deepcopy
from hashlib import sha256
from uuid import uuid4
from xml.etree import ElementTree as ET

import pytest
from app.capability_compiler import plan
from app.contracts import DomainError, digest
from app.design_contract import Design
from app.hop_dedup_template import dedup_probe

NORMAL = (b'customer_id,priority,payload\nA,2,late\nB,2,two\n'
          b'A,1,early\nB,1,one\n')
TIE = (b'customer_id,priority,payload\nA,1,first\nA,2,later\n'
       b'A,2,another\n')
NULL_KEY = (b'customer_id,priority,payload\n\\N,2,later\n'
            b'\\N,1,first\n')
EMPTY = b'customer_id,priority,payload\n'
MULTI = (b'customer_id,priority,payload\nA,2,x\nA,1,y\n'
         b'B,3,x\nA,1,x\nB,2,x\n')


def scenario(source=NORMAL, null_keys='REJECT', keys=None, direction='ASC'):
    if keys is None:
        keys = ['customer_id']
    source_id, revision_id = str(uuid4()), str(uuid4())
    fields = [{'name': 'customer_id', 'type': 'STRING'},
              {'name': 'priority', 'type': 'INT64', 'nullable': False},
              {'name': 'payload', 'type': 'STRING'}]
    design = {
        'requirements': [{'id': 'R1', 'text': '依指定優先級去重',
                          'acceptance': '同分與 NULL 鍵受控'}],
        'sources': [{'id': 'input', 'source_id': source_id,
                     'contract_revision_id': revision_id}],
        'rules': [
            {'id': 'selected', 'op': 'SELECT', 'input': 'input',
             'requirement_ids': ['R1'],
             'columns': [{'source': f['name'], 'target': f['name']} for f in fields]},
            {'id': 'unique', 'op': 'DEDUPLICATE', 'input': 'selected',
             'requirement_ids': ['R1'], 'keys': keys,
             'order': [{'field': 'priority', 'direction': direction}],
             'null_keys': null_keys, 'ties': 'REJECT'}],
        'output': 'unique',
        'target': {'connection_ref': 'trial', 'schema_name': 'synthetic',
                   'table_name': 'dedup_probe', 'fields': fields},
    }
    contract = {'name': 'synthetic_dedup', 'data_nature': 'synthetic',
                'format': 'CSV', 'fields': fields}
    return plan(Design.model_validate(design),
                {source_id: {'revision_id': revision_id, 'contract': contract}}), source


@pytest.mark.parametrize('source,null_keys,rows', [(NORMAL, 'REJECT', 4),
                                                    (NULL_KEY, 'GROUP', 2),
                                                    (EMPTY, 'REJECT', 0)])
def test_dedup_probe_is_deterministic_and_source_bound(source, null_keys, rows):
    compiled, source = scenario(source, null_keys)
    hpl, manifest = dedup_probe(compiled, source)
    assert dedup_probe(compiled, source) == (hpl, manifest)
    assert manifest['source_row_count'] == rows
    assert manifest['source_sha256'] == sha256(source).hexdigest()
    assert manifest['hpl_sha256'] == sha256(hpl).hexdigest()
    assert manifest['manifest_digest'] == digest({k: v for k, v in manifest.items()
                                                  if k != 'manifest_digest'})
    assert manifest['execution_ready'] is False
    root = ET.fromstring(hpl)
    names = [t.findtext('name') for t in root.findall('transform')]
    assert 'Sort dedup candidates' in names
    assert 'Select deterministic winner' in names
    assert len(names) == len(set(names))
    assert not any(t.findtext('type') == 'TableOutput' for t in root.findall('transform'))


def test_rehashed_forged_dedup_rule_is_rejected():
    compiled, source = scenario()
    forged = deepcopy(compiled)
    forged['nodes'][-1]['parameters']['rule']['order'] = []
    forged['nodes'][-1]['parameters']['rule_digest'] = digest(
        forged['nodes'][-1]['parameters']['rule'])
    forged['plan_digest'] = digest({k: v for k, v in forged.items() if k != 'plan_digest'})
    with pytest.raises((DomainError, ValueError)):
        dedup_probe(forged, source)
    with pytest.raises(DomainError):
        dedup_probe(compiled, b'wrong,header\n')
