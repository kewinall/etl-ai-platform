"""Build the fixed synthetic publication contract from immutable P4 receipts.

This module does not issue SQL or authorize a write. The final writer must
recheck the live lease and persist its one attempt before using this contract.
"""
from uuid import UUID

from app.contracts import DomainError, digest
from app.design_contract import Target
from app.p4_staging_verification import (
    CUSTOMER_PROFILE,
    CUSTOMER_SOURCE_SHA,
    DECIMAL_PROFILE,
    DECIMAL_SOURCE_SHA,
    PROFILE,
    validate,
)
from app.source_contracts import FieldInput

DESTINATIONS = {
    'etl_ai_p4_trial': ('synthetic', 'copied'),
    'etl_ai_p4_stage': ('etl_ai_p4_synthetic', 'copied'),
}
CUSTOMER_DESTINATION = ('etl_ai_p4_customer', 'region_counts')
DECIMAL_DESTINATION = ('etl_ai_p4_decimal', 'raw_rows')


def destination_for(stage_schema, profile):
    if stage_schema == 'etl_ai_p4_stage' and profile == CUSTOMER_PROFILE:
        return CUSTOMER_DESTINATION
    if stage_schema == 'etl_ai_p4_stage' and profile == DECIMAL_PROFILE:
        return DECIMAL_DESTINATION
    return DESTINATIONS.get(stage_schema) if profile == PROFILE else None


def _deny():
    raise DomainError(409, 'P4_PUBLICATION_CONTRACT_INVALID',
                      '發布範圍與已核對的 staging 證據不一致。')


def _uuid(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except (ValueError, TypeError, AttributeError):
        return False


def publication_contract(plan: dict, attempt: dict, verification: dict) -> dict:
    """Pin one of the two fixed P4 oracles to one physical batch.

    All arguments are read from PostgreSQL by the publication boundary.
    The returned values are data, never SQL assembled from user input.
    """
    try:
        snapshot = plan['snapshot']
        stage_schema = snapshot['staging_schema']
        selected_profile = verification['verifier_profile']
        destination = destination_for(stage_schema, selected_profile)
        if destination is None:
            _deny()
        target_schema, target_table = destination
        scope = snapshot['scope']
        manifest = attempt['staging_manifest']
        evidence = verification['evidence']
        target = Target.model_validate(snapshot['target_spec'])
        run_id = str(plan['run_id'])
        intent_id = str(plan['intent_id'])
        project_id = str(plan['project_id'])
        task_id = str(verification['task_id'])
        epoch = verification['epoch']
        columns = manifest['staging_columns']
        fields = [field.model_dump() for field in target.fields]
        expected_fields = ([FieldInput(name='row_id', type='STRING', nullable=False).model_dump(),
                            FieldInput(name='group_id', type='STRING', nullable=True).model_dump(),
                            FieldInput(name='amount', type='DECIMAL', nullable=True,
                                       precision=18, scale=2).model_dump(),
                            FieldInput(name='quantity', type='INT64', nullable=False).model_dump()]
                           if selected_profile == DECIMAL_PROFILE else
                           [FieldInput(name='region', type='STRING',
                                       nullable=False).model_dump(),
                            FieldInput(name='n_customers', type='INT64',
                                       nullable=False).model_dump()]
                           if selected_profile == CUSTOMER_PROFILE else
                           [FieldInput(name='id', type='STRING').model_dump(),
                            FieldInput(name='amount', type='DECIMAL', precision=18,
                                        scale=2).model_dump()])
        source_bindings = snapshot.get('source_bindings')
        pinned_binding = (selected_profile not in {CUSTOMER_PROFILE, DECIMAL_PROFILE} or
                            isinstance(source_bindings, list) and
                            len(source_bindings) == 1 and
                            isinstance(source_bindings[0], dict) and
                            source_bindings[0].get('source_row_count') == 5 and
                            source_bindings[0].get('source_sha256') in
                            (CUSTOMER_SOURCE_SHA if selected_profile == CUSTOMER_PROFILE
                             else DECIMAL_SOURCE_SHA) and
                            manifest.get('source_bindings') == source_bindings and
                            manifest.get('target_spec') == snapshot['target_spec'])
        expected_scope = {
            'engine': 'VERTICA', 'host': 'vertica-lab', 'port': 5433,
            'database': 'AIServer', 'schema': target.schema_name.lower(),
            'table': target.table_name.lower(),
            'business_date': scope['business_date'],
            'batch_code': scope['batch_code'],
        }
    except (KeyError, TypeError, ValueError, AttributeError):
        _deny()
    try:
        validate(evidence, UUID(task_id), epoch, stage_schema)
    except DomainError:
        _deny()
    if (not all(_uuid(value) for value in (run_id, intent_id, project_id, task_id))
            or type(epoch) is not int or epoch < 1
            or plan['scope_digest'] != digest(scope)
            or plan['snapshot_digest'] != digest(snapshot)
            or scope != expected_scope
            or target.schema_name != target_schema
            or target.table_name != target_table
            or target.mode != 'APPEND' or target.error_policy != 'REJECT_BATCH'
            or fields != expected_fields or not pinned_binding
            or len(columns) != len(expected_fields)
            or columns != [
                {'position': i, 'stream_name': field['name'],
                 'staging_column': f'c{i:04d}'}
                for i, field in enumerate(fields, 1)]
            or str(attempt['run_id']) != run_id
            or str(attempt['intent_id']) != intent_id
            or str(attempt['project_id']) != project_id
            or manifest['run_id'] != run_id
            or manifest['staging_schema'] != stage_schema
            or manifest['staging_table'] != 'stg_' + UUID(run_id).hex
            or manifest['staging_only'] is not True
            or manifest['final_write_authorized'] is not False
            or manifest['manifest_digest'] != digest({
                key: value for key, value in manifest.items()
                if key != 'manifest_digest'})
            or attempt['staging_manifest_digest'] != manifest['manifest_digest']
            or attempt['bound_hpl_sha256'] != manifest['bound_hpl_sha256']
            or snapshot['candidate_hpl_sha256'] != manifest['candidate_hpl_sha256']
            or snapshot['candidate_manifest_digest'] != manifest['candidate_manifest_digest']
            or manifest['target_digest'] != digest(snapshot['target_spec'])
            or verification['verdict'] != 'PASS'
            or str(verification['run_id']) != run_id
            or str(verification['intent_id']) != intent_id
            or str(verification['project_id']) != project_id
            or verification['verifier_profile'] != selected_profile
            or verification['staging_manifest_digest'] != manifest['manifest_digest']
            or verification['bound_hpl_sha256'] != manifest['bound_hpl_sha256']
            or verification['evidence_digest'] != digest(evidence)
            or verification['verifier_image_sha256'] != evidence['verifier_image_sha256']
            or verification['verifier_program_sha256'] != evidence['verifier_program_sha256']
            or evidence['run_id'] != run_id
            or evidence['intent_id'] != intent_id
            or evidence['task_id'] != task_id
            or evidence['epoch'] != epoch
            or evidence['profile'] != selected_profile
            or evidence['staging_table'] != manifest['staging_table']
            or evidence['value_oracle'] != 'PASS'
            or evidence['read_only'] is not True
            or evidence['final_write'] is not False
            or type(verification['verifier_rows']) is not int
            or verification['verifier_rows'] != evidence['verifier_rows']
            or verification['verifier_rows'] != evidence['hop_output_rows']
            or verification['verifier_rows'] != (
                5 if selected_profile == DECIMAL_PROFILE else
                2 if selected_profile == CUSTOMER_PROFILE else 1)):
        _deny()
    return {
        'profile': selected_profile, 'project_id': project_id,
        'run_id': run_id, 'intent_id': intent_id,
        'task_id': task_id, 'epoch': epoch,
        'staging_schema': stage_schema,
        'staging_table': manifest['staging_table'],
        'target_schema': target_schema, 'target_table': target_table,
        'batch_key': run_id, 'scope_key': plan['scope_digest'],
        'expected_rows': verification['verifier_rows'],
        'staging_evidence_digest': verification['evidence_digest'],
        'publication_plan_digest': plan['snapshot_digest'],
    }


def synthetic_contract(plan: dict, attempt: dict, verification: dict) -> dict:
    """Compatibility entrypoint for the fixed synthetic oracle."""
    if verification.get('verifier_profile') != PROFILE:
        _deny()
    return publication_contract(plan, attempt, verification)
