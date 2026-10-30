"""Compile typed FILTER probes only after P2 parser and evaluator agreement."""
from pathlib import Path

from app.capability_compiler import plan
from app.design_contract import Design
from app.design_evaluation import evaluate
from app.hop_typed_filter import typed_filter_probe_hpl
from app.source_contracts import ContractInput
from app.source_csv import inspect_csv
from hop_scenario import typed_filter_scenario

cases = {
    'decimal_gt': ([{'field': 'amount', 'comparison': 'GT', 'value': '10.24'}], ['1', '4']),
    'int_le': ([{'field': 'n', 'comparison': 'LE', 'value': '2'}], ['2', '4']),
    'int_eq_min': ([{'field': 'n', 'comparison': 'EQ', 'value': '-9223372036854775808'}], ['2']),
    'decimal_eq_max': ([{'field': 'amount', 'comparison': 'EQ',
                         'value': '123456789012345678901234567890123456.78'}], ['1']),
    'boolean_eq': ([{'field': 'flag', 'comparison': 'EQ', 'value': True}], ['1', '4']),
    'boolean_false': ([{'field': 'flag', 'comparison': 'EQ', 'value': False}], ['2']),
    'date_ge': ([{'field': 'day', 'comparison': 'GE', 'value': '2026-01-01'}], ['2', '4']),
    'datetime_le': ([{'field': 'event_time', 'comparison': 'LE',
                      'value': '2026-10-29T08:00:00+08:00'}], ['1', '2']),
    'datetime_gt_micro': ([{'field': 'event_time', 'comparison': 'GT',
                            'value': '2026-10-29T08:00:00.100000+08:00'}], ['4']),
    'is_null': ([{'field': 'amount', 'comparison': 'IS_NULL'}], ['3']),
    'not_null': ([{'field': 'memo', 'comparison': 'IS_NOT_NULL'}], ['1', '2', '4']),
    'and': ([{'field': 'flag', 'comparison': 'EQ', 'value': True},
             {'field': 'amount', 'comparison': 'GT', 'value': '10.24'},
             {'field': 'day', 'comparison': 'GE', 'value': '2026-01-01'}], ['4']),
    'unicode': ([{'field': 'memo', 'comparison': 'EQ', 'value': '北區'}], ['4']),
}
for name, (predicates, expected_ids) in cases.items():
    raw, contracts = typed_filter_scenario(predicates)
    design = Design.model_validate(raw)
    source_id = next(iter(contracts))
    fields = ContractInput.model_validate(contracts[source_id]['contract']).fields
    with Path('/work/backend/tests/fixtures/hop/typed_mixed.csv').open('rb') as stream:
        parsed = inspect_csv(stream, fields)
    if parsed['row_count'] != 4:
        raise SystemExit(f'{name} source count changed')
    evaluated = evaluate(design, contracts, {source_id: parsed['preview']})
    if [row['row_id'] for row in evaluated['rows']] != expected_ids:
        raise SystemExit(f'{name} P2 oracle output changed: {evaluated["rows"]!r}')
    Path(f'/out/typed_filter_{name}.hpl').write_bytes(typed_filter_probe_hpl(plan(design, contracts)))
