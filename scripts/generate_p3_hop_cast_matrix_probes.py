"""Compile all-pair CAST probes after exact P2 parser and design oracle checks."""
from pathlib import Path

from app.capability_compiler import plan
from app.contracts import DomainError
from app.design_contract import Design
from app.design_evaluation import evaluate
from app.hop_cast_matrix import cast_matrix_probe_hpl
from app.source_contracts import ContractInput
from app.source_csv import inspect_csv
from hop_scenario import cast_matrix_scenario

cases = {
    'positive': ('HALF_UP', 'Asia/Taipei', False, None),
    'half_even': ('HALF_EVEN', 'Asia/Taipei', False, None),
    'integer_rounding': ('HALF_UP', 'Asia/Taipei', False, 'INTEGER_ROUNDING_REQUIRED'),
    'integer_overflow': ('HALF_UP', 'Asia/Taipei', False, 'INTEGER_OVERFLOW'),
    'decimal_overflow': ('HALF_UP', 'Asia/Taipei', False, 'DECIMAL_OVERFLOW'),
    'string_length': ('HALF_UP', 'Asia/Taipei', False, 'STRING_LENGTH_EXCEEDED'),
    'string_bytes': ('HALF_UP', 'Asia/Taipei', False, 'STRING_BYTES_EXCEEDED'),
    'boolean_invalid': ('HALF_UP', 'Asia/Taipei', False, 'BOOLEAN_INVALID'),
    'date_invalid': ('HALF_UP', 'Asia/Taipei', False, 'DATE_INVALID'),
    'datetime_ambiguous': ('HALF_UP', 'America/New_York', False, 'DATETIME_INVALID'),
    'decimal_rounding': ('ERROR', 'Asia/Taipei', False, 'DECIMAL_ROUNDING_REQUIRED'),
    'null_required': ('HALF_UP', 'Asia/Taipei', True, 'DESIGN_NULL_NOT_ALLOWED'),
}
maximum = '123456789012345678901234567890123456.78'
expected = {
    'row_id': '1',
    'string_to_string': 'abc', 'string_to_int64': '-42',
    'string_to_decimal': maximum, 'string_to_boolean': True,
    'string_to_date': '2024-02-29',
    'string_to_datetime': '2026-10-30T12:00:00+08:00',
    'int64_to_string': '9223372036854775807',
    'int64_to_int64': '-9223372036854775808',
    'int64_to_decimal': '42.00',
    'decimal_to_string': '123.40', 'decimal_to_int64': '42',
    'decimal_to_decimal': '10.3',
    'boolean_to_string': 'false', 'boolean_to_boolean': True,
    'date_to_string': '2024-02-29', 'date_to_date': '2026-10-30',
    'date_to_datetime': '2026-10-30T00:00:00+08:00',
    'datetime_to_string': '2026-10-30T23:30:00-04:00',
    'datetime_to_date': '2026-10-30',
    'datetime_to_datetime': '2026-10-31T11:30:00+08:00',
}
for name, (rounding, zone, required, error_code) in cases.items():
    raw, contracts = cast_matrix_scenario(rounding, zone, required)
    design = Design.model_validate(raw)
    source_id = next(iter(contracts))
    fields = ContractInput.model_validate(contracts[source_id]['contract']).fields
    with Path(f'/work/backend/tests/fixtures/hop/cast_matrix_{name}.csv').open('rb') as stream:
        parsed = inspect_csv(stream, fields)
    if parsed['row_count'] != (2 if name in {'positive', 'half_even'} else 1):
        raise SystemExit(f'{name} source count changed')
    try:
        result = evaluate(design, contracts, {source_id: parsed['preview']})
    except DomainError as error:
        if error.code != error_code:
            raise SystemExit(f'{name} P2 oracle rejection mismatch: {error.code}') from error
    else:
        wanted = {**expected, 'decimal_to_decimal': '10.2'} if name == 'half_even' else expected
        if error_code or result['rows'] != [wanted, {'row_id': '2', **dict.fromkeys(expected.keys() - {'row_id'})}]:
            raise SystemExit(f'{name} P2 oracle values changed: {result["rows"]!r}')
    Path(f'/out/cast_matrix_{name}.hpl').write_bytes(cast_matrix_probe_hpl(plan(design, contracts)))
