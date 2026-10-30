"""Generate two synthetic source-only Hop probes for isolated runtime checks."""
from pathlib import Path

from app.capability_compiler import plan
from app.design_contract import Design
from app.hop_source_template import source_probe_hpl
from test_capability_compiler import scenario

output = Path('/out')
for fmt in ('CSV', 'XLSX'):
    raw, contracts = scenario()
    source = next(iter(contracts.values()))['contract']
    source['format'] = fmt
    if fmt == 'XLSX':
        source['sheet_name'] = 'Data'
    compiled = plan(Design.model_validate(raw), contracts)
    (output / f'customer_{fmt.lower()}.hpl').write_bytes(
        source_probe_hpl(compiled, 'customers'))
