"""Fixed P0 customer-count profile for the first multi-row runtime gate."""
import hashlib
import json

SYNTHETIC = 'P4_RUN_SYNTHETIC_V1'
CUSTOMER = 'P4_RUN_CUSTOMER_COUNT_V1'
SOURCE_SHA = frozenset({
    '47e92cd7ef5f51774e1eb11006e654dcf98505495495334c8b1f59252d6659af',
    '15ea35286f4664063b6fb0df655c7b96578285e9d9b03e3cd074f93ff48b1641',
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
}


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
    if not isinstance(fields, list) or len(fields) != 2:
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
    raise ValueError('P4 runtime target not allowlisted')
