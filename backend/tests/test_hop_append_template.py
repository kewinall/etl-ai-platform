from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest
from app.capability_compiler import plan
from app.contracts import DomainError, digest
from app.design_contract import Design
from app.hop_append_template import append_draft
from hop_scenario import typed_source_scenario
from test_hop_linear_renderer import csv_chain, xlsx_chain


@pytest.mark.parametrize('prepared,expected_count', [(csv_chain, 21), (xlsx_chain, 7)])
def test_append_draft_is_unbound_typed_and_exact(prepared, expected_count):
    compiled, source = prepared()
    hpl, manifest = append_draft(compiled, source)
    assert append_draft(compiled, source) == (hpl, manifest)
    assert manifest['hpl_sha256'] == sha256(hpl).hexdigest()
    assert manifest['source_sha256'] == sha256(source).hexdigest()
    assert manifest['target_digest'] == compiled['target']['target_digest']
    assert [item['node_id'] for item in manifest['field_lineage']] == [
        item['id'] for item in compiled['nodes']]
    assert manifest['field_lineage'][-1]['fields'] == compiled['nodes'][-1]['fields']
    assert manifest['manifest_digest'] == digest({k: v for k, v in manifest.items()
                                                  if k != 'manifest_digest'})
    assert manifest['connection_binding'] == 'UNBOUND'
    assert manifest['batch_binding'] == 'UNBOUND'
    assert manifest['execution_ready'] is False
    root = ET.fromstring(hpl)
    table = next(item for item in root.findall('transform')
                 if item.findtext('type') == 'TableOutput')
    assert len(table.findall('fields/field')) == expected_count
    assert table.findtext('connection') == '__P4_STAGING_CONNECTION_UNBOUND__'
    assert table.findtext('schema') == '__P4_STAGING_SCHEMA_UNBOUND__'
    assert table.findtext('table') == '__P4_STAGING_TABLE_UNBOUND__'
    assert table.findtext('truncate') == 'N'
    assert table.findtext('ignore_errors') == 'N'
    assert table.findtext('specify_fields') == 'Y'
    assert table.findtext('use_batch') == 'N'
    assert not any(item.findtext('type') == 'TextFileOutput'
                   for item in root.findall('transform'))
    assert 'OUTPUT_BASE' not in hpl.decode()
    assert '/home/' not in hpl.decode() and '/tmp/' not in hpl.decode()
    assert not root.findall('.//sql')


def test_bad_cast_source_still_produces_parseable_unbound_template():
    compiled, _ = csv_chain()
    source = (Path(__file__).parent / 'fixtures/hop/cast_matrix_integer_overflow.csv').read_bytes()
    hpl, manifest = append_draft(compiled, source)
    root = ET.fromstring(hpl)
    assert any(item.findtext('type') == 'TableOutput' for item in root.findall('transform'))
    assert manifest['source_row_count'] == 1
    assert manifest['execution_ready'] is False


def test_append_rejects_tampered_mapping_or_target():
    compiled, source = csv_chain()
    altered = deepcopy(compiled)
    altered['target']['spec']['mode'] = 'UPSERT'
    altered['target']['target_digest'] = digest(altered['target']['spec'])
    altered['plan_digest'] = digest({k: v for k, v in altered.items()
                                     if k != 'plan_digest'})
    with pytest.raises((DomainError, ValueError)):
        append_draft(altered, source)


def test_fixed_table_template_digest_is_pinned(monkeypatch, tmp_path):
    from app import hop_append_template

    compiled, source = xlsx_chain()
    changed = tmp_path / 'tableoutput-basic.hpl'
    changed.write_bytes(hop_append_template._TEMPLATE.read_bytes() + b' ')
    monkeypatch.setattr(hop_append_template, '_TEMPLATE', changed)
    with pytest.raises(DomainError) as error:
        append_draft(compiled, source)
    assert error.value.code == 'HOP_TEMPLATE_INTEGRITY'


def test_append_rejects_target_column_with_sql_or_machine_path():
    raw, contracts = typed_source_scenario()
    raw['rules'][0]['columns'][0]['target'] = 'x;DROP TABLE users'
    raw['target']['fields'][0]['name'] = 'x;DROP TABLE users'
    compiled = plan(Design.model_validate(raw), contracts)
    source = (Path(__file__).parent / 'fixtures/hop/typed_mixed.csv').read_bytes()
    with pytest.raises(DomainError) as error:
        append_draft(compiled, source)
    assert error.value.code == 'HOP_APPEND_IDENTIFIER'
