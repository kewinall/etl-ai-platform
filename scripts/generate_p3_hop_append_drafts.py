"""Create fixed P3-05 unbound APPEND drafts for native Hop parser checks."""
import json
from pathlib import Path

from app.hop_append_template import append_draft
from test_hop_linear_renderer import csv_chain, xlsx_chain

for name, prepared in [('csv', csv_chain), ('xlsx', xlsx_chain)]:
    compiled, source = prepared()
    hpl, manifest = append_draft(compiled, source)
    Path(f'/out/{name}.hpl').write_bytes(hpl)
    Path(f'/out/{name}.json').write_text(json.dumps(manifest, sort_keys=True))
    Path(f'/out/{name}.source').write_bytes(source)
    print(json.dumps({'case': name, 'kind': manifest['kind'],
                      'fields': len(manifest['target_spec']['fields']),
                      'hpl_sha256': manifest['hpl_sha256'],
                      'execution_ready': manifest['execution_ready']}))

compiled, _ = csv_chain()
source = Path('/work/backend/tests/fixtures/hop/cast_matrix_integer_overflow.csv').read_bytes()
hpl, manifest = append_draft(compiled, source)
Path('/out/bad_type.hpl').write_bytes(hpl)
Path('/out/bad_type.json').write_text(json.dumps(manifest, sort_keys=True))
Path('/out/bad_type.source').write_bytes(source)
print(json.dumps({'case': 'bad_type', 'kind': manifest['kind'],
                  'fields': len(manifest['target_spec']['fields']),
                  'hpl_sha256': manifest['hpl_sha256'],
                  'execution_ready': manifest['execution_ready']}))
