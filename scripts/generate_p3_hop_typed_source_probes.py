"""Generate six-type source probes after P2 parser/oracle acceptance."""
from pathlib import Path

from app.capability_compiler import plan
from app.contracts import DomainError
from app.design_contract import Design
from app.design_evaluation import evaluate
from app.hop_typed_source import typed_source_select_probe_hpl
from app.source_contracts import ContractInput
from app.source_csv import inspect_csv
from app.source_xlsx import inspect_xlsx
from hop_scenario import typed_source_scenario

cases = {
    'positive_csv': ('typed_mixed.csv', 'CSV', 'Asia/Taipei', None),
    'positive_xlsx': ('typed_mixed.xlsx', 'XLSX', 'Asia/Taipei', None),
    'boolean_invalid': ('typed_boolean_invalid.csv', 'CSV', 'Asia/Taipei', 'BOOLEAN_INVALID'),
    'date_invalid': ('typed_date_invalid.csv', 'CSV', 'Asia/Taipei', 'DATE_INVALID'),
    'datetime_ambiguous': ('typed_datetime_ambiguous.csv', 'CSV', 'America/New_York', 'DATETIME_INVALID'),
    'datetime_gap': ('typed_datetime_gap.csv', 'CSV', 'America/New_York', 'DATETIME_INVALID'),
    'datetime_offset': ('typed_datetime_offset.csv', 'CSV', 'America/New_York', 'DATETIME_INVALID'),
    'escape_invalid': ('typed_escape_invalid.csv', 'CSV', 'Asia/Taipei', 'SOURCE_ESCAPE_INVALID'),
    'decimal_rounding': ('typed_decimal_rounding.csv', 'CSV', 'Asia/Taipei', 'DECIMAL_ROUNDING_REQUIRED'),
    'integer_overflow': ('typed_integer_overflow.csv', 'CSV', 'Asia/Taipei', 'INTEGER_OVERFLOW'),
    'decimal_overflow': ('typed_decimal_overflow.csv', 'CSV', 'Asia/Taipei', 'DECIMAL_OVERFLOW'),
    'null_required': ('typed_null_required.csv', 'CSV', 'Asia/Taipei', 'NULL_NOT_ALLOWED'),
    'length': ('typed_length.csv', 'CSV', 'Asia/Taipei', 'STRING_LENGTH_EXCEEDED'),
}
maximum = '123456789012345678901234567890123456.78'
expected = [
    {'row_id': '1', 'n': '9223372036854775807', 'amount': maximum,
     'flag': True, 'day': '2024-02-29', 'event_time': '2026-10-29T08:00:00+08:00', 'memo': r'\N'},
    {'row_id': '2', 'n': '-9223372036854775808', 'amount': '0.00',
     'flag': False, 'day': '2026-10-30', 'event_time': '2026-10-29T08:00:00+08:00', 'memo': ''},
    {'row_id': '3', 'n': None, 'amount': None, 'flag': None, 'day': None,
     'event_time': None, 'memo': None},
    {'row_id': '4', 'n': '2', 'amount': '10.25', 'flag': True, 'day': '2026-01-01',
     'event_time': '2026-10-29T08:00:00.123456+08:00', 'memo': '北區'},
]
fixtures = Path('/work/backend/tests/fixtures/hop')
for name, (filename, fmt, timezone, error_code) in cases.items():
    raw, contracts = typed_source_scenario(fmt, timezone)
    design = Design.model_validate(raw)
    source_id = next(iter(contracts))
    fields = ContractInput.model_validate(contracts[source_id]['contract']).fields
    try:
        with (fixtures / filename).open('rb') as stream:
            parsed = (inspect_csv(stream, fields) if fmt == 'CSV' else
                      inspect_xlsx(stream, fields, sheet_name='Data'))
    except DomainError as error:
        if error.code != error_code:
            raise SystemExit(f'Typed source {name} oracle rejection mismatch: {error.code}') from error
    else:
        if error_code is not None:
            raise SystemExit(f'Typed source {name} oracle did not reject')
        if parsed['row_count'] != 4:
            raise SystemExit(f'Typed source {name} row count mismatch')
        evaluated = evaluate(design, contracts, {source_id: parsed['preview']})
        if evaluated['rows'] != expected:
            raise SystemExit(f'Typed source {name} oracle values changed: {evaluated["rows"]!r}')
    Path(f'/out/typed_{name}.hpl').write_bytes(typed_source_select_probe_hpl(plan(design, contracts)))
