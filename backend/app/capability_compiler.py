"""Deterministic, non-executing compiler plan for the approved R1 capability set.

P3-04 registers fixed template contracts. Renderers and Hop artifacts are added
in P3-05/06; this module must never turn a plan into an executable by itself.
"""
from dataclasses import dataclass

from app.contracts import DomainError, digest
from app.design_contract import Design, preview
from app.source_contracts import ContractInput

PLAN_VERSION = 'p3-compiler-plan-v1'


@dataclass(frozen=True)
class CapabilityTemplate:
    capability_id: str
    operation: str
    template_version: int
    stage: str
    runtime_checks: tuple[str, ...] = ()

    def manifest(self):
        return {
            'capability_id': self.capability_id,
            'operation': self.operation,
            'template_version': self.template_version,
            'stage': self.stage,
            'runtime_checks': list(self.runtime_checks),
            'renderer_ready': False,
        }


# This is the complete R1 allowlist. A template contract is not a renderer.
_TEMPLATES = {
    'SOURCE_CSV': CapabilityTemplate('SOURCE_CSV', 'SOURCE', 1, 'P3-05'),
    'SOURCE_XLSX': CapabilityTemplate('SOURCE_XLSX', 'SOURCE', 1, 'P3-05'),
    'SELECT': CapabilityTemplate('SELECT', 'SELECT', 1, 'P3-05'),
    'CAST': CapabilityTemplate('CAST', 'CAST', 1, 'P3-05', ('NUMERIC_OVERFLOW',)),
    'FILTER': CapabilityTemplate('FILTER', 'FILTER', 1, 'P3-05'),
    'SORT': CapabilityTemplate('SORT', 'SORT', 1, 'P3-05'),
    'DEDUPLICATE': CapabilityTemplate('DEDUPLICATE', 'DEDUPLICATE', 1, 'P3-06', ('DEDUP_TIES',)),
    'AGGREGATE': CapabilityTemplate('AGGREGATE', 'AGGREGATE', 1, 'P3-06', ('NUMERIC_OVERFLOW',)),
    'LEFT_JOIN': CapabilityTemplate('LEFT_JOIN', 'LEFT_JOIN', 1, 'P3-06', ('JOIN_CARDINALITY',)),
    'TARGET_APPEND': CapabilityTemplate('TARGET_APPEND', 'TARGET', 1, 'P4-01',
                                        ('NULLABILITY', 'TARGET_CAPACITY', 'NUMERIC_OVERFLOW')),
}


def registered_templates():
    """Return a fresh serializable manifest, never a mutable registry reference."""
    return [_TEMPLATES[key].manifest() for key in sorted(_TEMPLATES)]


def _template(key, node):
    template = _TEMPLATES.get(key)
    if template is None:
        raise DomainError(422, 'COMPILER_CAPABILITY_UNSUPPORTED',
                          '此設計包含未核定的編譯能力。', node=node)
    return template


def plan(design: Design, contracts: dict[str, dict]):
    """Build a content-addressed plan from a fully validated design and sources.

    `contracts` must be resolved for the caller's project by the authorized
    caller. No user-supplied template path, expression, SQL or executable enters
    this API. Source bytes and row samples are not included in the plan.
    """
    static = preview(design, contracts)
    bindings = {source.id: source.source_id for source in design.sources}
    nodes = []
    for node in static['nodes']:
        if node['op'] == 'SOURCE':
            source = ContractInput.model_validate(contracts[bindings[node['id']]]['contract']).model_dump()
            key = 'SOURCE_' + source['format']
            parameters = {
                'source_id': node['source_id'],
                'contract_revision_id': node['contract_revision_id'],
                'contract_digest': node['contract_digest'],
                'contract': source,
            }
            inputs = []
        else:
            key = node['op']
            parameters = {'rule_digest': digest(node['rule']), 'rule': node['rule']}
            inputs = node['inputs']
        template = _template(key, node['id'])
        nodes.append({
            'id': node['id'],
            'inputs': inputs,
            'capability_id': template.capability_id,
            'template_digest': digest(template.manifest()),
            'parameters': parameters,
            'fields_digest': digest(node['fields']),
            'fields': node['fields'],
        })
    target = _template('TARGET_APPEND', 'target')
    body = {
        'plan_version': PLAN_VERSION,
        'design_digest': static['design_digest'],
        'preview_digest': static['preview_digest'],
        'nodes': nodes,
        'output': design.output,
        'target': {
            'capability_id': target.capability_id,
            'template_digest': digest(target.manifest()),
            'target_digest': digest(static['target']),
            'spec': static['target'],
            'runtime_checks': static['runtime_checks'],
        },
        'artifact_status': 'NOT_RENDERED',
        'execution_ready': False,
    }
    return {**body, 'plan_digest': digest(body)}


def render(_plan):
    """Fail closed until fixed Hop renderers and artifact checks are implemented."""
    raise DomainError(409, 'COMPILER_RENDERER_NOT_READY',
                      '固定 Hop 範本尚未完成驗證，不能產生可執行檔。')
