"""Generate typed SORT probes after exact P2 parser and stable-sort oracle checks."""
from pathlib import Path

from app.capability_compiler import plan
from app.design_contract import Design
from app.design_evaluation import evaluate
from app.hop_typed_sort import typed_sort_probe_hpl
from app.source_contracts import ContractInput
from app.source_csv import inspect_csv
from hop_scenario import typed_sort_scenario


def criterion(field, direction='ASC', nulls='LAST'):
    return {'field': field, 'direction': direction, 'nulls': nulls}


cases = {
    'decimal_asc_last': ([criterion('amount')], list('edhcgabf')),
    'decimal_desc_first': ([criterion('amount', 'DESC', 'FIRST')], list('fabcghde')),
    'int_asc_last': ([criterion('n')], list('cedhgbaf')),
    'boolean_asc_last': ([criterion('flag')], list('cegabdhf')),
    'date_desc_first': ([criterion('day', 'DESC', 'FIRST')], list('fab hdecg'.replace(' ', ''))),
    'datetime_asc_last': ([criterion('event_time')], list('hedcgabf')),
    'datetime_desc_first': ([criterion('event_time', 'DESC', 'FIRST')], list('fbacgdeh')),
    'multi': ([criterion('amount'), criterion('n', 'DESC')], list('edhgcabf')),
    'unicode': ([criterion('memo', 'ASC', 'FIRST')], list('efdgc bha'.replace(' ', ''))),
}
for name, (order, expected_ids) in cases.items():
    raw, contracts = typed_sort_scenario(order)
    design = Design.model_validate(raw)
    source_id = next(iter(contracts))
    fields = ContractInput.model_validate(contracts[source_id]['contract']).fields
    with Path('/work/backend/tests/fixtures/hop/typed_sort.csv').open('rb') as stream:
        parsed = inspect_csv(stream, fields)
    if parsed['row_count'] != 8:
        raise SystemExit(f'{name} source count changed')
    evaluated = evaluate(design, contracts, {source_id: parsed['preview']})
    if [row['row_id'] for row in evaluated['rows']] != expected_ids:
        raise SystemExit(f'{name} P2 oracle order changed: {evaluated["rows"]!r}')
    Path(f'/out/typed_sort_{name}.hpl').write_bytes(typed_sort_probe_hpl(plan(design, contracts)))
