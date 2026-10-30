"""Generate P2-oracle checked CSV/XLSX linear Hop synthetic probes."""
import json
from io import BytesIO
from pathlib import Path

from app.capability_compiler import plan
from app.contracts import DomainError
from app.design_contract import Design
from app.design_evaluation import evaluate
from app.hop_linear_renderer import linear_probe
from app.source_contracts import ContractInput
from app.source_csv import inspect_csv
from app.source_xlsx import inspect_xlsx
from hop_scenario import typed_source_scenario
from test_hop_linear_renderer import csv_design, xlsx_design


def duplicate_design():
    raw, contracts = typed_source_scenario()
    raw['rules'].append({'id': 'again', 'op': 'SELECT', 'input': 'selected',
                         'requirement_ids': ['R1'], 'columns': [
                             {'source': 'row_id', 'target': 'first'},
                             {'source': 'row_id', 'target': 'second'}]})
    raw['output'] = 'again'
    raw['target']['fields'] = [
        {'name': 'first', 'type': 'STRING', 'nullable': False},
        {'name': 'second', 'type': 'STRING', 'nullable': False}]
    return raw, contracts, Path('/work/backend/tests/fixtures/hop/typed_mixed.csv').read_bytes()


negative_raw, negative_contracts, _ = csv_design()
cases = {'csv': csv_design(), 'xlsx': xlsx_design(), 'duplicate': duplicate_design(),
         'cast_negative': (negative_raw, negative_contracts,
                           Path('/work/backend/tests/fixtures/hop/cast_matrix_integer_overflow.csv').read_bytes())}
for name, (raw, contracts, source) in cases.items():
    if name == 'csv':
        source += ('0,' + ','.join(['\\N'] * 20) + '\n').encode()
    design = Design.model_validate(raw)
    source_id = next(iter(contracts))
    contract = ContractInput.model_validate(contracts[source_id]['contract'])
    if contract.format == 'CSV':
        parsed = inspect_csv(BytesIO(source), contract.fields)
    else:
        parsed = inspect_xlsx(BytesIO(source), contract.fields,
                              sheet_name=contract.sheet_name,
                              header_row=contract.header_row,
                              last_row=contract.last_row)
    if name == 'cast_negative':
        try:
            evaluate(design, contracts, {source_id: parsed['preview']})
        except DomainError as error:
            if error.code != 'INTEGER_OVERFLOW':
                raise SystemExit(f'{name} P2 oracle rejection changed: {error.code}') from error
        else:
            raise SystemExit(f'{name} P2 oracle accepted invalid CAST')
        oracle_rows = 0
    else:
        oracle = evaluate(design, contracts, {source_id: parsed['preview']})
        expected_ids = {'csv': ['2', '1'], 'xlsx': ['4', '2', '1'],
                        'duplicate': ['1', '2', '3', '4']}[name]
        id_field = 'first' if name == 'duplicate' else 'row_id'
        if [row[id_field] for row in oracle['rows']] != expected_ids:
            raise SystemExit(f'{name} P2 oracle rows changed')
        oracle_rows = len(oracle['rows'])
    hpl, manifest = linear_probe(plan(design, contracts), source)
    Path(f'/out/{name}.hpl').write_bytes(hpl)
    Path(f'/out/{name}.json').write_text(json.dumps(manifest, sort_keys=True))
    Path(f'/out/{name}.source').write_bytes(source)
    print(json.dumps({'case': name, 'source_rows': parsed['row_count'],
                      'oracle_rows': oracle_rows,
                      'hpl_sha256': manifest['hpl_sha256']}))
