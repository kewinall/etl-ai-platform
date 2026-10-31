"""Generate a byte-verified staging-only Hop bundle from fixed P3 fixtures."""
import json
import os
from pathlib import Path
from uuid import uuid4

from app.p3_fixed_drafts import fixed_append_draft
from app.p4_staging_bind import bind_staging
from test_hop_linear_renderer import csv_chain, xlsx_chain

root = Path('/out')
for name, prepared in [('csv', csv_chain), ('xlsx', xlsx_chain)]:
    plan, source = prepared()
    sources = {plan['nodes'][0]['id']: source}
    candidate, manifest = fixed_append_draft(plan, sources)
    bound, binding = bind_staging(plan, sources, candidate, manifest, uuid4())
    folder = root / name
    folder.mkdir(mode=0o755)
    (folder / 'bound.hpl').write_bytes(bound)
    (folder / 'source').write_bytes(source)
    (folder / 'binding.json').write_text(json.dumps({
        **binding, 'source_row_count': manifest['source_row_count'],
        'target_spec': manifest['target_spec'],
        'bound_hpl_sha256': binding['bound_hpl_sha256'],
    }, sort_keys=True))
    print(json.dumps({'case': name, 'staging_only': True,
                      'source_rows': manifest['source_row_count'],
                      'bound_hpl_sha256': binding['bound_hpl_sha256']}))
    for item in folder.iterdir():
        os.chown(item, int(os.environ['P4_OUT_UID']), int(os.environ['P4_OUT_GID']))
    os.chown(folder, int(os.environ['P4_OUT_UID']), int(os.environ['P4_OUT_GID']))

plan, _ = csv_chain()
source = Path('/work/backend/tests/fixtures/hop/cast_matrix_integer_overflow.csv').read_bytes()
sources = {plan['nodes'][0]['id']: source}
candidate, manifest = fixed_append_draft(plan, sources)
bound, binding = bind_staging(plan, sources, candidate, manifest, uuid4())
folder = root / 'bad_type'
folder.mkdir(mode=0o755)
(folder / 'bound.hpl').write_bytes(bound)
(folder / 'source').write_bytes(source)
(folder / 'binding.json').write_text(json.dumps({
    **binding, 'source_row_count': manifest['source_row_count'],
    'target_spec': manifest['target_spec'],
}, sort_keys=True))
for item in folder.iterdir():
    os.chown(item, int(os.environ['P4_OUT_UID']), int(os.environ['P4_OUT_GID']))
os.chown(folder, int(os.environ['P4_OUT_UID']), int(os.environ['P4_OUT_GID']))
print(json.dumps({'case': 'bad_type', 'staging_only': True,
                  'source_rows': manifest['source_row_count'],
                  'bound_hpl_sha256': binding['bound_hpl_sha256']}))
