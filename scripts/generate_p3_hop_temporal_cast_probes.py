"""Generate bounded BOOLEAN/DATE/DATETIME CAST probes against P2 oracle."""
from pathlib import Path

from app.capability_compiler import plan
from app.contracts import DomainError
from app.design_contract import Design
from app.design_evaluation import evaluate
from app.hop_temporal_cast import temporal_cast_probe_hpl
from app.source_contracts import ContractInput
from app.source_csv import inspect_csv
from hop_scenario import temporal_cast_scenario

cases = {
    'positive': ('Asia/Taipei', False, None),
    'boolean_invalid': ('Asia/Taipei', False, 'BOOLEAN_INVALID'),
    'date_invalid': ('Asia/Taipei', False, 'DATE_INVALID'),
    'datetime_gap': ('America/New_York', False, 'DATETIME_INVALID'),
    'datetime_ambiguous': ('America/New_York', False, 'DATETIME_INVALID'),
    'datetime_offset': ('America/New_York', False, 'DATETIME_INVALID'),
    'null_required': ('Asia/Taipei', True, 'DESIGN_NULL_NOT_ALLOWED'),
}
expected = [
    {'row_id': '1', 'bool_text': True, 'date_text': '2024-02-29',
     'dt_text': '2026-10-30T12:00:00+08:00', 'date_val': '2026-10-30T00:00:00+08:00',
     'dt_val': '2026-10-30', 'dt_shift': '2026-10-31T11:30:00+08:00', 'flag': 'false'},
    {'row_id': '2', 'bool_text': False, 'date_text': '2026-10-30',
     'dt_text': '2026-10-30T12:00:00+08:00', 'date_val': '2024-02-29T00:00:00+08:00',
     'dt_val': '2026-10-30', 'dt_shift': '2026-10-30T12:30:00+08:00', 'flag': 'true'},
    {'row_id': '3', 'bool_text': None, 'date_text': None, 'dt_text': None,
     'date_val': None, 'dt_val': None, 'dt_shift': None, 'flag': None},
]
for name, (timezone, required, error_code) in cases.items():
    raw, contracts = temporal_cast_scenario(timezone, required)
    design = Design.model_validate(raw)
    source_id = next(iter(contracts))
    fields = ContractInput.model_validate(contracts[source_id]['contract']).fields
    with Path(f'/work/backend/tests/fixtures/hop/temporal_{name}.csv').open('rb') as stream:
        parsed = inspect_csv(stream, fields)
    if parsed['row_count'] != (3 if name == 'positive' else 1):
        raise SystemExit(f'{name} source count changed')
    try:
        result = evaluate(design, contracts, {source_id: parsed['preview']})
    except DomainError as error:
        if error.code != error_code:
            raise SystemExit(f'{name} P2 oracle mismatch: {error.code}') from error
    else:
        if error_code or result['rows'] != expected:
            raise SystemExit(f'{name} P2 oracle values changed: {result["rows"]!r}')
    Path(f'/out/temporal_{name}.hpl').write_bytes(temporal_cast_probe_hpl(plan(design, contracts)))
