"""Generate bounded two-source LEFT JOIN probes with exact source digests."""
import json
from pathlib import Path

from app.hop_left_join_template import left_join_probe
from test_hop_left_join_template import (
    LEFT,
    LEFT_EMPTY,
    LEFT_UNIQUE,
    RIGHT,
    RIGHT_DUP,
    RIGHT_EMPTY,
    prepared,
)

cases = [('many_to_one', LEFT, RIGHT, 'MANY_TO_ONE'),
         ('one_to_many', LEFT_UNIQUE, RIGHT_DUP, 'ONE_TO_MANY'),
         ('one_to_one', LEFT_UNIQUE, RIGHT, 'ONE_TO_ONE'),
         ('right_duplicate', LEFT, RIGHT_DUP, 'MANY_TO_ONE'),
         ('left_duplicate', LEFT, RIGHT, 'ONE_TO_MANY'),
         ('left_empty', LEFT_EMPTY, RIGHT, 'MANY_TO_ONE'),
         ('right_empty', LEFT, RIGHT_EMPTY, 'MANY_TO_ONE')]
for name, left, right, cardinality in cases:
    compiled, sources = prepared(left, right, cardinality)
    hpl, manifest = left_join_probe(compiled, sources)
    Path(f'/out/{name}.hpl').write_bytes(hpl)
    Path(f'/out/{name}.json').write_text(json.dumps(manifest, sort_keys=True))
    Path(f'/out/{name}.left').write_bytes(left)
    Path(f'/out/{name}.right').write_bytes(right)
    print(json.dumps({'case': name, 'hpl_sha256': manifest['hpl_sha256'],
                      'left_rows': manifest['left']['source_row_count'],
                      'right_rows': manifest['right']['source_row_count']}))
