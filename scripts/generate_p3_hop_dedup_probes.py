"""Generate deterministic P3-06 dedup probes and exact source bindings."""
import json
from pathlib import Path

from app.hop_dedup_template import dedup_probe
from test_hop_dedup_template import EMPTY, MULTI, NORMAL, NULL_KEY, TIE, scenario

cases = [('normal', NORMAL, 'REJECT', ['customer_id'], 'ASC'),
         ('descending', NORMAL, 'REJECT', ['customer_id'], 'DESC'),
         ('multi_key', MULTI, 'REJECT', ['customer_id', 'payload'], 'ASC'),
         ('tie', TIE, 'REJECT', ['customer_id'], 'ASC'),
         ('null_reject', NULL_KEY, 'REJECT', ['customer_id'], 'ASC'),
         ('null_group', NULL_KEY, 'GROUP', ['customer_id'], 'ASC'),
         ('empty', EMPTY, 'REJECT', ['customer_id'], 'ASC')]
for name, source, null_keys, keys, direction in cases:
    compiled, source = scenario(source, null_keys, keys, direction)
    hpl, manifest = dedup_probe(compiled, source)
    Path(f'/out/{name}.hpl').write_bytes(hpl)
    Path(f'/out/{name}.json').write_text(json.dumps(manifest, sort_keys=True))
    Path(f'/out/{name}.source').write_bytes(source)
    print(json.dumps({'case': name, 'hpl_sha256': manifest['hpl_sha256'],
                      'source_rows': manifest['source_row_count']}))
