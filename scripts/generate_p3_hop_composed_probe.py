"""Generate deterministic P3-05 composed synthetic HPL and source-bound manifest."""
import json
from io import BytesIO
from pathlib import Path

from app.capability_compiler import plan
from app.design_contract import Design
from app.design_evaluation import evaluate
from app.hop_composed_candidate import composed_probe
from app.source_contracts import ContractInput
from app.source_csv import inspect_csv
from hop_scenario import cast_matrix_scenario

raw, contracts = cast_matrix_scenario()
raw['rules'].extend([
    {'id': 'filtered', 'op': 'FILTER', 'input': 'casted',
     'requirement_ids': ['R1'], 'predicates': [
         {'field': 'row_id', 'comparison': 'NE', 'value': '0'}]},
    {'id': 'sorted', 'op': 'SORT', 'input': 'filtered',
     'requirement_ids': ['R1'], 'order': [
         {'field': 'row_id', 'direction': 'DESC', 'nulls': 'LAST'}]},
])
raw['output'] = 'sorted'
design = Design.model_validate(raw)
source_id = next(iter(contracts))
fields = ContractInput.model_validate(contracts[source_id]['contract']).fields
source = Path('/work/backend/tests/fixtures/hop/cast_matrix_positive.csv')
source_bytes = source.read_bytes() + ('0,' + ','.join(['\\N'] * 20) + '\n').encode()
with BytesIO(source_bytes) as stream:
    parsed = inspect_csv(stream, fields)
oracle = evaluate(design, contracts, {source_id: parsed['preview']})
assert [row['row_id'] for row in oracle['rows']] == ['2', '1']
hpl, manifest = composed_probe(plan(design, contracts), source_bytes)
Path('/out/composed.hpl').write_bytes(hpl)
Path('/out/composed_source.csv').write_bytes(source_bytes)
Path('/out/manifest.json').write_text(json.dumps(manifest, sort_keys=True))
print(json.dumps({'source_rows': parsed['row_count'], 'oracle_rows': len(oracle['rows']),
                  'plan_digest': manifest['plan_digest'], 'hpl_sha256': manifest['hpl_sha256']}))
