"""Generate pinned, synthetic source/decode/SELECT probes for isolated Hop QA."""
from pathlib import Path

from app.capability_compiler import plan
from app.design_contract import Design
from app.hop_basic_transform import select_probe_hpl
from app.source_contracts import ContractInput
from app.source_csv import inspect_csv
from app.source_xlsx import inspect_xlsx
from hop_scenario import scenario, semantics_scenario

output = Path('/out')
fixtures = Path('/work/backend/tests/fixtures/hop')
for fmt in ('CSV', 'XLSX'):
    raw, contracts = scenario(fmt)
    contract = next(iter(contracts.values()))['contract']
    fields = [item for item in Design.model_validate(raw).target.fields]
    source_fields = ContractInput.model_validate(contract).fields
    with (fixtures / f'customer.{fmt.lower()}').open('rb') as stream:
        parsed = (inspect_csv(stream, source_fields) if fmt == 'CSV' else
                  inspect_xlsx(stream, source_fields, sheet_name='Data'))
    if parsed['row_count'] != 5 or parsed['preview'][1]['customer_id'] is not None:
        raise SystemExit('synthetic source row gate failed')
    if [field.name for field in fields] != ['area', 'customer_id']:
        raise SystemExit('unexpected target test schema')
    compiled = plan(Design.model_validate(raw), contracts)
    (output / f'select_{fmt.lower()}.hpl').write_bytes(select_probe_hpl(compiled))

raw, contracts = semantics_scenario()
contract = next(iter(contracts.values()))['contract']
with (fixtures / 'semantics.csv').open('rb') as stream:
    parsed = inspect_csv(stream, ContractInput.model_validate(contract).fields)
if parsed['row_count'] != 9 or parsed['preview'][0]['value'] is not None or parsed['preview'][1]['value'] != '':
    raise SystemExit('synthetic semantic preflight failed')
compiled = plan(Design.model_validate(raw), contracts)
(output / 'select_semantics.hpl').write_bytes(select_probe_hpl(compiled))
