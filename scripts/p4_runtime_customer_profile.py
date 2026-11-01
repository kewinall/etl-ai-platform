"""Pinned synthetic, P0 customer-count and P0 decimal runtime profiles."""
import hashlib
import json

SYNTHETIC = 'P4_RUN_SYNTHETIC_V1'
CUSTOMER = 'P4_RUN_CUSTOMER_COUNT_V1'
DECIMAL = 'P4_RUN_P0_DECIMAL_V1'
DECIMAL_ZERO = 'P4_RUN_P0_DECIMAL_ZERO_V1'
ZERO_SOURCE_SHA = '97258ae4b9351525ae63f10a0482c4991fea0d4fa8b95e1d137b4fae65076dc8'
SOURCE_SHA = frozenset({
    '47e92cd7ef5f51774e1eb11006e654dcf98505495495334c8b1f59252d6659af',
    '15ea35286f4664063b6fb0df655c7b96578285e9d9b03e3cd074f93ff48b1641',
})
DECIMAL_SOURCE_SHA = frozenset({
    'bd17ab22f8effe5254b6b888ef8d42a489d447e03c448b8c6f11a6905a74cad4',
    'b15e9aa6465f5925ecb0cc00d8553dc01813621ccd8693d2d5797fbf05c12384',
})
COLUMNS = {
    SYNTHETIC: [
        {'position': 1, 'stream_name': 'id', 'staging_column': 'c0001'},
        {'position': 2, 'stream_name': 'amount', 'staging_column': 'c0002'},
    ],
    CUSTOMER: [
        {'position': 1, 'stream_name': 'region', 'staging_column': 'c0001'},
        {'position': 2, 'stream_name': 'n_customers', 'staging_column': 'c0002'},
    ],
    DECIMAL: [
        {'position': 1, 'stream_name': 'row_id', 'staging_column': 'c0001'},
        {'position': 2, 'stream_name': 'group_id', 'staging_column': 'c0002'},
        {'position': 3, 'stream_name': 'amount', 'staging_column': 'c0003'},
        {'position': 4, 'stream_name': 'quantity', 'staging_column': 'c0004'},
    ],
}
COLUMNS[DECIMAL_ZERO] = COLUMNS[DECIMAL]


def profile(manifest):
    """Select only a pinned destination and shape; unknown targets fail closed."""
    if not isinstance(manifest, dict):
        raise TypeError('P4 runtime manifest invalid')
    target = manifest.get('target_spec')
    if not isinstance(target, dict):
        raise TypeError('P4 runtime target missing')
    target_digest = hashlib.sha256(json.dumps(
        target, sort_keys=True, separators=(',', ':'), ensure_ascii=False,
        allow_nan=False).encode()).hexdigest()
    if manifest.get('target_digest') != target_digest:
        raise ValueError('P4 runtime target digest mismatch')
    if (target.get('connection_ref') != 'aiserver_trial'
            or target.get('mode') != 'APPEND'
            or target.get('error_policy') != 'REJECT_BATCH'):
        raise ValueError('P4 runtime target policy mismatch')
    fields = target.get('fields')
    if not isinstance(fields, list) or len(fields) not in (2, 4):
        raise ValueError('P4 runtime target fields mismatch')
    names = [(field.get('name'), field.get('type'))
             if isinstance(field, dict) else None for field in fields]
    destination = (target.get('schema_name'), target.get('table_name'))
    if destination == ('etl_ai_p4_synthetic', 'copied'):
        if (names != [('id', 'STRING'), ('amount', 'DECIMAL')]
                or fields[1].get('precision') != 18
                or fields[1].get('scale') != 2):
            raise ValueError('P4 synthetic target shape mismatch')
        return SYNTHETIC
    if destination == ('etl_ai_p4_customer', 'region_counts'):
        bindings = manifest.get('source_bindings')
        if (names != [('region', 'STRING'), ('n_customers', 'INT64')]
                or any(field.get('nullable') is not False for field in fields)
                or not isinstance(bindings, list) or len(bindings) != 1
                or not isinstance(bindings[0], dict)
                or bindings[0].get('source_row_count') != 5
                or bindings[0].get('source_sha256') not in SOURCE_SHA):
            raise ValueError('P4 customer profile scope mismatch')
        return CUSTOMER
    if destination == ('etl_ai_p4_decimal', 'raw_rows'):
        bindings = manifest.get('source_bindings')
        if (names != [('row_id', 'STRING'), ('group_id', 'STRING'),
                      ('amount', 'DECIMAL'), ('quantity', 'INT64')]
                or [field.get('nullable') for field in fields] !=
                [False, True, True, False]
                or fields[2].get('precision') != 18
                or fields[2].get('scale') != 2
                or not isinstance(bindings, list) or len(bindings) != 1
                or not isinstance(bindings[0], dict)
                or (bindings[0].get('source_row_count'),
                    bindings[0].get('source_sha256')) not in
                {(5, sha) for sha in DECIMAL_SOURCE_SHA} |
                {(0, ZERO_SOURCE_SHA)}):
            raise ValueError('P4 decimal profile scope mismatch')
        return (DECIMAL_ZERO if bindings[0]['source_row_count'] == 0 else
                DECIMAL)
    raise ValueError('P4 runtime target not allowlisted')
