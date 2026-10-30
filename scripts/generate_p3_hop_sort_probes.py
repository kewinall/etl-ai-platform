"""Generate synthetic Unicode and stable-tie Hop SORT probes."""
from pathlib import Path

from app.capability_compiler import plan
from app.design_contract import Design
from app.hop_sort_transform import sort_probe_hpl
from hop_scenario import scenario, semantics_scenario

cases = {
    'asc_last': ('ASC', 'LAST'),
    'desc_first': ('DESC', 'FIRST'),
    'desc_last': ('DESC', 'LAST'),
}
for name, (direction, nulls) in cases.items():
    raw, contracts = semantics_scenario()
    raw['rules'].append({'id': 'sorted', 'op': 'SORT', 'input': 'selected',
                         'requirement_ids': ['R1'],
                         'order': [{'field': 'text', 'direction': direction, 'nulls': nulls}]})
    raw['output'] = 'sorted'
    Path(f'/out/sort_{name}.hpl').write_bytes(sort_probe_hpl(plan(Design.model_validate(raw), contracts)))

raw, contracts = scenario()
raw['rules'].append({'id': 'sorted', 'op': 'SORT', 'input': 'selected',
                     'requirement_ids': ['R1'],
                     'order': [{'field': 'area', 'direction': 'ASC'}]})
raw['output'] = 'sorted'
Path('/out/sort_tie_customer.hpl').write_bytes(sort_probe_hpl(plan(Design.model_validate(raw), contracts)))
