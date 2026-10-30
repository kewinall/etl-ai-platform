"""Generate bounded P3-06 aggregate probes and exact source bindings."""
import json
from pathlib import Path

from app.hop_aggregate_template import aggregate_probe
from test_hop_aggregate_template import ALL_NULL, CSV, EMPTY, scenario

overflow = b'group_id,amount,tag\nA,9999999999.99,x\nA,0.01,y\n'
for name, groups, source, precision in [('grouped', ['group_id'], CSV, 14),
                                        ('empty_ungrouped', [], EMPTY, 14),
                                        ('empty_grouped', ['group_id'], EMPTY, 14),
                                        ('all_null_group', ['group_id'], ALL_NULL, 14),
                                        ('overflow', ['group_id'], overflow, 12)]:
    compiled, source = scenario(groups, source, precision)
    hpl, manifest = aggregate_probe(compiled, source)
    Path(f'/out/{name}.hpl').write_bytes(hpl)
    Path(f'/out/{name}.json').write_text(json.dumps(manifest, sort_keys=True))
    Path(f'/out/{name}.source').write_bytes(source)
    print(json.dumps({'case': name, 'hpl_sha256': manifest['hpl_sha256'],
                      'source_rows': manifest['source_row_count']}))
