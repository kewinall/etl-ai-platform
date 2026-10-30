"""Build bounded FILTER HPLs from the nine-row synthetic CSV contract."""
from pathlib import Path

from app.capability_compiler import plan
from app.design_contract import Design
from app.hop_filter_transform import filter_probe_hpl
from hop_scenario import semantics_scenario

CASES = {
    'null': [{'field': 'text', 'comparison': 'IS_NULL'}],
    'not_null': [{'field': 'text', 'comparison': 'IS_NOT_NULL'}],
    'empty': [{'field': 'text', 'comparison': 'EQ', 'value': ''}],
    'le': [{'field': 'text', 'comparison': 'LE', 'value': 'A'}],
    'gt': [{'field': 'text', 'comparison': 'GT', 'value': 'A'}],
    'and': [{'field': 'text', 'comparison': 'GE', 'value': 'A'},
            {'field': 'text', 'comparison': 'LT', 'value': 'B'}],
    'unicode': [{'field': 'text', 'comparison': 'GT', 'value': '\ue000'}],
    'ne': [{'field': 'text', 'comparison': 'NE', 'value': 'A'}],
}
for name, predicates in CASES.items():
    raw, contracts = semantics_scenario()
    raw['rules'].append({'id': 'filtered', 'op': 'FILTER', 'input': 'selected',
                         'requirement_ids': ['R1'], 'predicates': predicates})
    raw['output'] = 'filtered'
    compiled = plan(Design.model_validate(raw), contracts)
    Path(f'/out/filter_{name}.hpl').write_bytes(filter_probe_hpl(compiled))
