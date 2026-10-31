from copy import deepcopy
from hashlib import sha256
from io import BytesIO
from uuid import uuid4
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest
from app.contracts import DomainError, digest
from app.p3_fixed_drafts import fixed_append_draft
from app.p4_staging_bind import (
    STAGING_CONNECTION,
    STAGING_SCHEMA,
    _xlsx_dimension,
    bind_staging,
)
from test_hop_left_join_template import prepared as join_prepared
from test_hop_linear_renderer import csv_chain, xlsx_chain


@pytest.mark.parametrize('scenario', [csv_chain, xlsx_chain, join_prepared])
def test_staging_bind_rerenders_exact_candidate_and_keeps_final_unbound(scenario):
    plan, raw = scenario()
    sources = raw if isinstance(raw, dict) else {plan['nodes'][0]['id']: raw}
    candidate, manifest = fixed_append_draft(plan, sources)
    run_id = uuid4()
    hpl, bound = bind_staging(plan, sources, candidate, manifest, run_id)
    assert bound['candidate_hpl_sha256'] == sha256(candidate).hexdigest()
    assert bound['bound_hpl_sha256'] == sha256(hpl).hexdigest()
    assert bound['manifest_digest'] == digest({k: v for k, v in bound.items()
                                               if k != 'manifest_digest'})
    assert bound['staging_only'] and bound['final_write_authorized'] is False
    assert bound['staging_table'] == 'stg_' + run_id.hex
    root = ET.fromstring(hpl)
    table = [item for item in root.findall('transform')
             if item.findtext('type') == 'TableOutput']
    assert len(table) == 1
    assert [table[0].findtext(key) for key in ('connection', 'schema', 'table')] == [
        STAGING_CONNECTION, STAGING_SCHEMA, 'stg_' + run_id.hex]
    assert table[0].findtext('truncate') == 'N'
    assert table[0].findtext('ignore_errors') == 'N'
    assert [item.findtext('column_name') for item in table[0].findall('fields/field')] == [
        f'c{index:04d}' for index in range(1, len(plan['target']['spec']['fields']) + 1)]
    assert [item['stream_name'] for item in bound['staging_columns']] == [
        field['name'] for field in plan['target']['spec']['fields']]
    assert not root.findall('.//sql')
    assert 'final' not in hpl.decode().lower()


def test_staging_bind_rejects_changed_candidate_source_and_plan():
    plan, source = csv_chain()
    sources = {plan['nodes'][0]['id']: source}
    candidate, manifest = fixed_append_draft(plan, sources)
    with pytest.raises(DomainError) as error:
        bind_staging(plan, sources, candidate + b' ', manifest, uuid4())
    assert error.value.code == 'P4_CANDIDATE_INTEGRITY'
    with pytest.raises(DomainError):
        bind_staging(plan, {**sources, plan['nodes'][0]['id']: source + b'\n'},
                     candidate, manifest, uuid4())
    altered = deepcopy(manifest)
    altered['target_spec']['table_name'] = 'other'
    with pytest.raises(DomainError) as error:
        bind_staging(plan, sources, candidate, altered, uuid4())
    assert error.value.code == 'P4_CANDIDATE_INTEGRITY'
    changed = deepcopy(plan)
    changed['target']['spec']['table_name'] = 'other'
    changed['target']['target_digest'] = digest(changed['target']['spec'])
    changed['plan_digest'] = digest({k: v for k, v in changed.items()
                                    if k != 'plan_digest'})
    with pytest.raises(DomainError):
        bind_staging(changed, sources, candidate, manifest, uuid4())
    with pytest.raises(DomainError) as error:
        bind_staging(plan, sources, candidate, manifest, 'not-a-uuid')
    assert error.value.code == 'P4_RUN_ID_INVALID'


def test_xlsx_dimension_required_for_sax_poi():
    plan, source = xlsx_chain()
    node = plan['nodes'][0]
    sheet = node['parameters']['contract']['sheet_name']
    _, manifest = fixed_append_draft(plan, {node['id']: source})
    _xlsx_dimension(source, sheet, manifest['source_row_count'])
    changed = BytesIO()
    with ZipFile(BytesIO(source)) as original, ZipFile(changed, 'w') as output:
        for item in original.infolist():
            raw = original.read(item.filename)
            if item.filename.startswith('xl/worksheets/') and item.filename.endswith('.xml'):
                root = ET.fromstring(raw)
                dimension = root.find('{http://schemas.openxmlformats.org/spreadsheetml/2006/main}dimension')
                if dimension is not None:
                    root.remove(dimension)
                    raw = ET.tostring(root, encoding='utf-8', xml_declaration=True)
            output.writestr(item, raw)
    with pytest.raises(DomainError) as error:
        _xlsx_dimension(changed.getvalue(), sheet, manifest['source_row_count'])
    assert error.value.code == 'P4_XLSX_DIMENSION_INVALID'
    with pytest.raises(DomainError) as error:
        _xlsx_dimension(source, sheet, manifest['source_row_count'] + 1)
    assert error.value.code == 'P4_XLSX_DIMENSION_INVALID'
