"""Generate fixed numeric CAST HPLs, cross-checking the P2 typed oracle."""
from pathlib import Path

from app.capability_compiler import plan
from app.contracts import DomainError
from app.design_contract import Design
from app.design_evaluation import evaluate
from app.hop_numeric_cast import numeric_cast_probe_hpl
from app.source_contracts import ContractInput
from app.source_csv import inspect_csv
from hop_scenario import numeric_cast_scenario

cases = {
    'half_up': ('cast_numeric', 'HALF_UP', None),
    'half_even': ('cast_numeric', 'HALF_EVEN', None),
    'rounding_error': ('cast_numeric', 'ERROR', 'DECIMAL_ROUNDING_REQUIRED'),
    'null_rejected': ('cast_numeric', 'HALF_UP', 'DESIGN_NULL_NOT_ALLOWED'),
    'decimal_overflow': ('cast_overflow', 'HALF_UP', 'DECIMAL_OVERFLOW'),
    'integer_overflow': ('cast_integer_overflow', 'HALF_UP', 'INTEGER_OVERFLOW'),
    'integer_invalid': ('cast_integer_invalid', 'HALF_UP', 'INTEGER_INVALID'),
    'decimal_invalid': ('cast_invalid', 'HALF_UP', 'DECIMAL_INVALID'),
    'decimal_empty': ('cast_empty', 'HALF_UP', 'DECIMAL_INVALID'),
}
maximum = '123456789012345678901234567890123456.78'
for name, (fixture_name, rounding, error_code) in cases.items():
    raw, contracts = numeric_cast_scenario(rounding)
    if name == 'null_rejected':
        raw['rules'][-1]['conversions'][0]['field']['nullable'] = False
        raw['target']['fields'][1]['nullable'] = False
    design = Design.model_validate(raw)
    source_id = next(iter(contracts))
    fields = ContractInput.model_validate(contracts[source_id]['contract']).fields
    with (Path('/work/backend/tests/fixtures/hop') / f'{fixture_name}.csv').open('rb') as stream:
        parsed = inspect_csv(stream, fields)
    expected_count = 5 if fixture_name == 'cast_numeric' else 1
    if parsed['row_count'] != expected_count:
        raise SystemExit(f'CAST {name} source count mismatch')
    try:
        result = evaluate(design, contracts, {source_id: parsed['preview']})
    except DomainError as error:
        if error.code != error_code:
            raise SystemExit(f'CAST {name} oracle rejection mismatch: {error.code}') from error
    else:
        if error_code is not None:
            raise SystemExit(f'CAST {name} oracle failed to reject')
        amounts = [maximum, '0.00', '10.26', None,
                   '10.25' if name == 'half_up' else '10.24']
        integers = ['9223372036854775807', '-9223372036854775808', '2', None, '0']
        expected = [{'row_id': str(index), 'amount': amount, 'n': integer}
                    for index, (amount, integer) in enumerate(zip(amounts, integers, strict=True), 1)]
        if result['rows'] != expected:
            raise SystemExit(f'CAST {name} oracle values changed: {result["rows"]!r}')
    compiled = plan(design, contracts)
    Path(f'/out/cast_{name}.hpl').write_bytes(numeric_cast_probe_hpl(compiled))
