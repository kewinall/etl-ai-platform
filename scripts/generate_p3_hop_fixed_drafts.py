"""Generate synthetic unbound drafts for native Hop 2.12 parser checks."""
import json
from pathlib import Path

from app.p3_fixed_drafts import fixed_append_draft
from test_hop_aggregate_template import scenario as aggregate_scenario
from test_hop_dedup_template import scenario as dedup_scenario
from test_hop_left_join_template import prepared as join_prepared

for name, prepared in (('aggregate', aggregate_scenario),
                       ('dedup', dedup_scenario), ('join', join_prepared)):
    plan, raw = prepared()
    sources = raw if isinstance(raw, dict) else {plan['nodes'][0]['id']: raw}
    hpl, manifest = fixed_append_draft(plan, sources)
    Path(f'/out/{name}.hpl').write_bytes(hpl)
    Path(f'/out/{name}.json').write_text(json.dumps(manifest, sort_keys=True))
    for node_id, source in sources.items():
        Path(f'/out/{name}.{node_id}.source').write_bytes(source)
    print(json.dumps({'case': name, 'hpl_sha256': manifest['hpl_sha256'],
                      'source_count': len(sources),
                      'execution_ready': manifest['execution_ready']}))
