"""Versioned R1 design contract and deterministic static field-flow preview.

This module neither executes user expressions nor grants execution/review rights.
"""
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, model_validator

from app.contracts import DomainError, canonical, digest
from app.source_contracts import ContractInput, FieldInput, StrictInput
from app.source_types import SourceField, parse_cell

Name=Annotated[str,Field(min_length=1,max_length=200)]
NodeId=Annotated[str,Field(pattern=r'^[A-Za-z][A-Za-z0-9_-]{0,63}$')]


class Requirement(StrictInput):
    id: NodeId
    text: str = Field(min_length=1,max_length=8000)
    acceptance: str = Field(min_length=1,max_length=4000)


class SourceBinding(StrictInput):
    id: NodeId
    source_id: str = Field(pattern=r'^[0-9a-f-]{36}$')
    contract_revision_id: str = Field(pattern=r'^[0-9a-f-]{36}$')

    @model_validator(mode='after')
    def valid_identifiers(self):
        for value in (self.source_id, self.contract_revision_id):
            parsed = UUID(value)
            if str(parsed) != value or parsed.int == 0:
                raise ValueError('Expected a lowercase canonical non-zero UUID')
        UUID(self.source_id)
        UUID(self.contract_revision_id)
        return self


class Rule(StrictInput):
    id: NodeId
    input: NodeId
    requirement_ids: list[NodeId] = Field(min_length=1)


class Mapping(StrictInput):
    source: Name
    target: Name


class Select(Rule):
    op: Literal['SELECT']
    columns: list[Mapping] = Field(min_length=1)


class Conversion(StrictInput):
    field: FieldInput
    rounding: Literal['ERROR','HALF_UP','HALF_EVEN'] = 'ERROR'


class Cast(Rule):
    op: Literal['CAST']
    conversions: list[Conversion] = Field(min_length=1)


class Predicate(StrictInput):
    field: Name
    comparison: Literal['EQ','NE','LT','LE','GT','GE','IS_NULL','IS_NOT_NULL']
    value: str | bool | None = None


class Filter(Rule):
    op: Literal['FILTER']
    predicates: list[Predicate] = Field(min_length=1)


class Order(StrictInput):
    field: Name
    direction: Literal['ASC','DESC']
    nulls: Literal['FIRST','LAST'] = 'LAST'


class Sort(Rule):
    op: Literal['SORT']
    order: list[Order] = Field(min_length=1)


class Deduplicate(Rule):
    op: Literal['DEDUPLICATE']
    keys: list[Name] = Field(min_length=1)
    order: list[Order] = Field(min_length=1)
    null_keys: Literal['REJECT','GROUP']
    ties: Literal['REJECT'] = 'REJECT'


class Metric(StrictInput):
    op: Literal['COUNT_ROWS','COUNT_NON_NULL','SUM','MIN','MAX']
    source: Name | None = None
    output: FieldInput


class Aggregate(Rule):
    op: Literal['AGGREGATE']
    groups: list[Name]
    metrics: list[Metric] = Field(min_length=1)


class JoinKey(StrictInput):
    left: Name
    right: Name


class LeftJoin(Rule):
    op: Literal['LEFT_JOIN']
    right: NodeId
    keys: list[JoinKey] = Field(min_length=1)
    cardinality: Literal['ONE_TO_ONE','MANY_TO_ONE','ONE_TO_MANY']
    left_prefix: Name
    right_prefix: Name


Operation=Annotated[Select | Cast | Filter | Sort | Deduplicate | Aggregate | LeftJoin,Field(discriminator='op')]


class Target(StrictInput):
    connection_ref: NodeId
    schema_name: str = Field(pattern=r'^[A-Za-z_][A-Za-z0-9_]{0,127}$')
    table_name: str = Field(pattern=r'^[A-Za-z_][A-Za-z0-9_]{0,127}$')
    mode: Literal['APPEND'] = 'APPEND'
    fields: list[FieldInput] = Field(min_length=1)
    error_policy: Literal['REJECT_BATCH'] = 'REJECT_BATCH'


class Design(StrictInput):
    schema_version: Literal[1] = 1
    requirements: list[Requirement] = Field(min_length=1)
    sources: list[SourceBinding] = Field(min_length=1,max_length=2)
    rules: list[Operation] = Field(min_length=1)
    output: NodeId
    target: Target

    @model_validator(mode='after')
    def identifiers(self):
        for values in ([r.id for r in self.requirements], [s.id for s in self.sources]+[r.id for r in self.rules],
                       [f.name for f in self.target.fields], [s.source_id for s in self.sources]):
            if len(values)!=len(set(values)):
                raise ValueError('duplicate identifiers')
        return self


def fail(code,node,field=None):
    raise DomainError(422,code,'設計規格不符合共同資料契約。',node=node,field=field)


def logical_value(value,field):
    """Internal JSON is already decoded. Preserve empty strings and literal markers."""
    if value is None:
        if not field.nullable:
            fail('DESIGN_NULL_NOT_ALLOWED','literal',field.name)
        return None
    if field.type=='BOOLEAN':
        if type(value) is not bool:
            fail('DESIGN_LITERAL_TYPE','literal',field.name)
        raw='true' if value else 'false'
    else:
        if not isinstance(value,str):
            fail('DESIGN_LITERAL_TYPE','literal',field.name)
        raw='\\E' if value=='' else ('\\'+value if value.startswith('\\') else value)
    return parse_cell(raw,SourceField(**field.model_dump()))


def preview(design: Design, contracts: dict[str,dict]):
    """Contracts must be resolved by the authorized caller, keyed by source UUID.

    No rows are parsed here. Runtime cardinality/ties/null/overflow checks remain
    mandatory even after static validation. Every declared node must reach output.
    """
    class Nodes(list):
        size=0

        def append(self,node):
            self.size+=len(canonical(node))
            if self.size>2*1024*1024:
                raise DomainError(413,'DESIGN_PREVIEW_SIZE_LIMIT','靜態設計預覽上限為 2 MiB。')
            super().append(node)

    fields={}; parents={}; origins={}; nodes=Nodes(); coverage={r.id:[] for r in design.requirements}
    for binding in design.sources:
        bound=contracts.get(binding.source_id)
        if not bound or bound['revision_id']!=binding.contract_revision_id:
            fail('DESIGN_SOURCE_REVISION',binding.id)
        contract=ContractInput.model_validate(bound['contract'])
        fields[binding.id]=contract.fields
        parents[binding.id]=[]
        origins[binding.id]={binding.source_id}
        nodes.append({'id':binding.id,'op':'SOURCE','fields':[f.model_dump() for f in contract.fields],
                      'source_id':binding.source_id,'contract_revision_id':binding.contract_revision_id,
                      'contract_digest':digest(contract.model_dump())})
    joins=0
    for rule in design.rules:
        if rule.input not in fields:
            fail('DESIGN_INPUT_ORDER',rule.id,rule.input)
        for requirement in rule.requirement_ids:
            if requirement not in coverage:
                fail('DESIGN_UNKNOWN_REQUIREMENT',rule.id,requirement)
            coverage[requirement].append(rule.id)
        incoming=fields[rule.input]; by_name={f.name:f for f in incoming}
        def need(name,available=by_name,node=rule.id):
            if name not in available:
                fail('DESIGN_FIELD_MISSING',node,name)
            return available[name]
        result=list(incoming); parents[rule.id]=[rule.input]
        origins[rule.id]=set(origins[rule.input])
        if isinstance(rule,Select):
            result=[need(m.source).model_copy(update={'name':m.target}) for m in rule.columns]
        elif isinstance(rule,Cast):
            converted={}
            for conversion in rule.conversions:
                output=conversion.field; need(output.name)
                if output.name in converted:
                    fail('DESIGN_DUPLICATE_FIELD',rule.id,output.name)
                if output.type!='DECIMAL' and conversion.rounding!='ERROR':
                    fail('DESIGN_ROUNDING_TYPE',rule.id,output.name)
                converted[output.name]=output
            result=[converted.get(f.name,f) for f in incoming]
        elif isinstance(rule,Filter):
            for predicate in rule.predicates:
                f=need(predicate.field)
                if predicate.comparison in {'IS_NULL','IS_NOT_NULL'}:
                    if predicate.value is not None:
                        fail('DESIGN_NULL_PREDICATE',rule.id,f.name)
                elif predicate.value is None:
                    fail('DESIGN_NULL_COMPARISON',rule.id,f.name)
                else:
                    logical_value(predicate.value,f)
        elif isinstance(rule,(Sort,Deduplicate)):
            if len({o.field for o in rule.order})!=len(rule.order):
                fail('DESIGN_DUPLICATE_ORDER',rule.id)
            for order in rule.order:
                need(order.field)
            if isinstance(rule,Deduplicate):
                for key in rule.keys:
                    need(key)
                if len(set(rule.keys))!=len(rule.keys) or not any(o.field not in rule.keys for o in rule.order):
                    fail('DESIGN_DEDUP_TIE_RULE',rule.id)
        elif isinstance(rule,Aggregate):
            result=[need(name) for name in rule.groups]
            for metric in rule.metrics:
                output=metric.output
                source=need(metric.source) if metric.source is not None else None
                if metric.op=='COUNT_ROWS':
                    if source is not None:
                        fail('DESIGN_COUNT_ROWS_SOURCE',rule.id)
                elif source is None:
                    fail('DESIGN_AGGREGATE_SOURCE',rule.id)
                if metric.op in {'COUNT_ROWS','COUNT_NON_NULL'}:
                    if output.type!='INT64' or output.nullable:
                        fail('DESIGN_COUNT_TYPE',rule.id,output.name)
                elif metric.op=='SUM':
                    if source.type not in {'INT64','DECIMAL'} or output.type!=source.type or not output.nullable:
                        fail('DESIGN_SUM_TYPE',rule.id,output.name)
                elif output.model_dump(exclude={'name','nullable'})!=source.model_dump(exclude={'name','nullable'}) or not output.nullable:
                    fail('DESIGN_AGGREGATE_TYPE',rule.id,output.name)
                result.append(output)
        elif isinstance(rule,LeftJoin):
            joins+=1
            if joins>1 or rule.right not in fields or rule.right==rule.input:
                fail('DESIGN_JOIN_SCOPE',rule.id)
            if origins[rule.input] & origins[rule.right]:
                fail('DESIGN_JOIN_SCOPE',rule.id)
            origins[rule.id].update(origins[rule.right])
            right={f.name:f for f in fields[rule.right]}
            for key in rule.keys:
                left=need(key.left); other=right.get(key.right)
                if not other or left.model_dump(exclude={'name','nullable','length','byte_length'})!=other.model_dump(exclude={'name','nullable','length','byte_length'}):
                    fail('DESIGN_JOIN_KEY_TYPE',rule.id,key.left)
            parents[rule.id].append(rule.right)
            result=[f.model_copy(update={'name':rule.left_prefix+f.name}) for f in incoming]
            result += [f.model_copy(update={'name':rule.right_prefix+f.name,'nullable':True}) for f in right.values()]
        names=[f.name for f in result]
        if len(set(names))!=len(names):
            fail('DESIGN_DUPLICATE_FIELD',rule.id)
        # Revalidate generated names/types, including prefixed join field limits.
        fields[rule.id]=[FieldInput.model_validate(f.model_dump()) for f in result]
        nodes.append({'id':rule.id,'op':rule.op,'inputs':parents[rule.id],
                      'fields':[f.model_dump() for f in fields[rule.id]],'rule':rule.model_dump()})
    if design.output not in fields:
        fail('DESIGN_OUTPUT_MISSING',design.output)
    visited=set(); pending=[design.output]
    while pending:
        node=pending.pop()
        if node in visited:
            continue
        visited.add(node)
        pending.extend(parents[node])
    if visited!=set(fields):
        fail('DESIGN_UNUSED_NODE',design.output)
    if any(not rules for rules in coverage.values()):
        fail('DESIGN_REQUIREMENT_UNCOVERED',design.output)
    actual=fields[design.output]
    if [f.name for f in actual]!=[f.name for f in design.target.fields]:
        fail('DESIGN_TARGET_FIELDS',design.output)
    for supplied,target in zip(actual,design.target.fields,strict=True):
        if supplied.type!=target.type:
            fail('DESIGN_TARGET_TYPE',design.output,target.name)
    result={'schema_version':1,'design_digest':digest(design.model_dump()),'nodes':nodes,
            'coverage':coverage,'target':design.target.model_dump(),'execution_ready':False,
            'runtime_checks':['JOIN_CARDINALITY','DEDUP_TIES','NULLABILITY','TARGET_CAPACITY','NUMERIC_OVERFLOW']}
    return {**result,'preview_digest':digest(result)}
