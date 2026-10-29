"""Deterministic sample-only evaluator. No SQL, scripts, network or write grants.

Full-file ETL is a separate capability. Budget exhaustion rejects this preview;
no truncated prefix is reported as a complete result or trusted oracle.
"""
import re
import time
from collections import Counter, defaultdict
from datetime import date, datetime
from decimal import (
    ROUND_HALF_EVEN,
    ROUND_HALF_UP,
    Decimal,
    InvalidOperation,
    localcontext,
)
from functools import cmp_to_key
from zoneinfo import ZoneInfo

from app.contracts import DomainError, canonical, digest
from app.design_contract import (
    Aggregate,
    Cast,
    Deduplicate,
    Filter,
    LeftJoin,
    Select,
    Sort,
    logical_value,
    preview,
)
from app.source_contracts import FieldInput

MAX_SAMPLE_BYTES=1024*1024
MAX_INTERMEDIATE_BYTES=32*1024*1024
MAX_SECONDS=5


def reject(code,node,field=None,row=None):
    raise DomainError(422,code,'設計樣本預覽未通過，請核對規則或資料。',node=node,field=field,row=row)


def encoded(value,node):
    try:
        return canonical(value)
    except (UnicodeError,ValueError,TypeError,RecursionError):
        reject('PREVIEW_JSON_INVALID',node)


class Budget:
    def __init__(self):
        self.started=time.monotonic()
        self.bytes=0

    def check(self,node):
        if time.monotonic()-self.started>MAX_SECONDS:
            reject('PREVIEW_TIME_LIMIT',node)

    def rows(self,values,node):
        result=[]; size=2
        for row in values:
            self.check(node)
            extra=len(encoded(row,node))+1
            size+=extra; self.bytes+=extra
            if size>MAX_SAMPLE_BYTES or self.bytes>MAX_INTERMEDIATE_BYTES:
                reject('PREVIEW_SIZE_LIMIT',node)
            result.append(row)
        return result


def normalize(rows,fields,node):
    names={f.name for f in fields}
    for number,row in enumerate(rows,1):
        if not isinstance(row,dict) or set(row)!=names:
            reject('PREVIEW_ROW_FIELDS',node,row=number)
        normalized={}
        for field in fields:
            try:
                normalized[field.name]=logical_value(row[field.name],field)
            except DomainError as error:
                reject(error.code,node,field.name,number)
        yield normalized


def scalar(value,field):
    if value is None:
        return None
    if field.type=='INT64': return int(value)
    if field.type=='DECIMAL': return Decimal(value)
    if field.type=='DATE': return date.fromisoformat(value)
    if field.type=='DATETIME': return datetime.fromisoformat(value)
    return value


def key(row,names,fields):
    return tuple(scalar(row[name],fields[name]) for name in names)


def compare_rows(left,right,order,fields):
    for item in order:
        a=scalar(left[item.field],fields[item.field]); b=scalar(right[item.field],fields[item.field])
        if a is None or b is None:
            if a is b: continue
            # Explicit NULL position is independent of ASC/DESC.
            return (-1 if a is None else 1)*(1 if item.nulls=='FIRST' else -1)
        value=(a>b)-(a<b)
        if value:
            return value if item.direction=='ASC' else -value
    return 0


def cast_value(value,source,conversion,node):
    target=conversion.field
    if value is None: return logical_value(None,target)
    raw=value
    if target.type=='STRING':
        raw=('true' if value else 'false') if type(value) is bool else str(value)
    elif target.type=='BOOLEAN' and source.type=='STRING':
        if value not in {'true','false'}: reject('BOOLEAN_INVALID',node,target.name)
        raw=value=='true'
    elif target.type=='INT64' and source.type=='DECIMAL':
        number=Decimal(value)
        if number!=number.to_integral_value(): reject('INTEGER_ROUNDING_REQUIRED',node,target.name)
        raw=str(int(number))
    elif target.type=='DATE' and source.type=='DATETIME':
        raw=datetime.fromisoformat(value).astimezone(ZoneInfo(source.timezone)).date().isoformat()
    elif target.type=='DATETIME' and source.type=='DATE':
        raw=value+'T00:00:00'
    elif target.type=='DATETIME' and source.type=='DATETIME':
        raw=datetime.fromisoformat(value).astimezone(ZoneInfo(target.timezone)).isoformat()
    if target.type=='DECIMAL' and conversion.rounding!='ERROR':
        if not isinstance(raw,str) or len(raw)>128 or not re.fullmatch(r'[+-]?[0-9]+(?:\.[0-9]+)?',raw):
            reject('DECIMAL_INVALID',node,target.name)
        try:
            with localcontext() as context:
                context.prec=160
                raw=format(Decimal(raw).quantize(Decimal(1).scaleb(-target.scale),
                    rounding={'HALF_UP':ROUND_HALF_UP,'HALF_EVEN':ROUND_HALF_EVEN}[conversion.rounding]),'f')
        except InvalidOperation:
            reject('DECIMAL_OVERFLOW',node,target.name)
    try:
        return logical_value(raw,target)
    except DomainError as error:
        reject(error.code,node,target.name)


def filter_rows(rows,rule,fields):
    literals=[None if p.value is None else scalar(logical_value(p.value,fields[p.field]),fields[p.field]) for p in rule.predicates]
    for row in rows:
        include=True
        for predicate,right in zip(rule.predicates,literals,strict=True):
            left=scalar(row[predicate.field],fields[predicate.field]); op=predicate.comparison
            if op=='IS_NULL': passed=left is None
            elif op=='IS_NOT_NULL': passed=left is not None
            elif left is None or right is None: passed=False
            elif op=='EQ': passed=left==right
            elif op=='NE': passed=left!=right
            elif op=='LT': passed=left<right
            elif op=='LE': passed=left<=right
            elif op=='GT': passed=left>right
            else: passed=left>=right
            if not passed:
                include=False; break
        if include: yield row


def aggregate_rows(rows,rule,fields,budget):
    groups={}
    # An ungrouped empty aggregate emits one row; grouped empty input emits none.
    if not rule.groups: groups[()]=[]
    for row in rows:
        budget.check(rule.id)
        groups.setdefault(key(row,rule.groups,fields),[]).append(row)
    for members in groups.values():
        output={name:members[0][name] for name in rule.groups}
        for metric in rule.metrics:
            values=[] if metric.source is None else [scalar(r[metric.source],fields[metric.source]) for r in members if r[metric.source] is not None]
            if metric.op=='COUNT_ROWS': value=str(len(members))
            elif metric.op=='COUNT_NON_NULL': value=str(len(values))
            elif not values: value=None
            elif metric.op=='SUM':
                with localcontext() as context:
                    context.prec=160
                    value=format(sum(values),'f') if metric.output.type=='DECIMAL' else str(sum(values))
            else:
                chosen=(min if metric.op=='MIN' else max)(values)
                # Preserve the canonical JSON representation, including dates.
                value=next(r[metric.source] for r in members if r[metric.source] is not None and scalar(r[metric.source],fields[metric.source])==chosen)
            try:
                output[metric.output.name]=logical_value(value,metric.output)
            except DomainError as error:
                reject(error.code,rule.id,metric.output.name)
        yield output


def deduplicate(rows,rule,fields,budget):
    groups=defaultdict(list)
    for row in rows:
        budget.check(rule.id)
        k=key(row,rule.keys,fields)
        if None in k and rule.null_keys=='REJECT': reject('DEDUP_NULL_KEY',rule.id)
        groups[k].append(row)
    for members in groups.values():
        seen=set()
        for row in members:
            k=key(row,[o.field for o in rule.order],fields)
            if k in seen: reject('DEDUP_UNRESOLVED_TIE',rule.id)
            seen.add(k)
        yield min(members,key=cmp_to_key(lambda a,b,order=rule.order,types=fields:compare_rows(a,b,order,types)))


def left_join(left,right,rule,left_fields,right_fields,budget):
    left_names=[k.left for k in rule.keys]; right_names=[k.right for k in rule.keys]
    lookup=defaultdict(list); left_seen=set()
    for row in right:
        budget.check(rule.id)
        k=key(row,right_names,right_fields)
        if None not in k:
            lookup[k].append(row)
            if rule.cardinality in {'ONE_TO_ONE','MANY_TO_ONE'} and len(lookup[k])>1:
                reject('JOIN_RIGHT_NOT_UNIQUE',rule.id)
    for row in left:
        budget.check(rule.id)
        k=key(row,left_names,left_fields)
        if None not in k:
            if rule.cardinality in {'ONE_TO_ONE','ONE_TO_MANY'} and k in left_seen:
                reject('JOIN_LEFT_NOT_UNIQUE',rule.id)
            left_seen.add(k)
        matches=[] if None in k else lookup.get(k,[])
        for match in matches or [None]:
            yield {**{rule.left_prefix+n:row[n] for n in left_fields},
                   **{rule.right_prefix+n:match[n] if match is not None else None for n in right_fields}}


def evaluate(design,contracts,samples):
    static=preview(design,contracts)
    if not isinstance(samples,dict) or set(samples)!={s.source_id for s in design.sources}:
        reject('PREVIEW_SOURCE_BINDINGS','sources')
    if len(encoded(samples,'sources'))>MAX_SAMPLE_BYTES: reject('PREVIEW_INPUT_LIMIT','sources')
    budget=Budget(); values={}; fieldsets={}; statistics=[]
    for node in static['nodes']:
        fieldsets[node['id']]={f['name']:FieldInput.model_validate(f) for f in node['fields']}
    for source in design.sources:
        rows=samples[source.source_id]
        if not isinstance(rows,list): reject('PREVIEW_ROWS_REQUIRED',source.id)
        values[source.id]=budget.rows(normalize(rows,list(fieldsets[source.id].values()),source.id),source.id)
        statistics.append({'id':source.id,'rows':len(values[source.id])})
    for rule in design.rules:
        budget.check(rule.id)
        rows=values[rule.input]; fields=fieldsets[rule.input]
        if isinstance(rule,Select):
            result=({m.target:row[m.source] for m in rule.columns} for row in rows)
        elif isinstance(rule,Cast):
            conversions={c.field.name:c for c in rule.conversions}
            result=({name:cast_value(value,fields[name],conversions[name],rule.id) if name in conversions else value for name,value in row.items()} for row in rows)
        elif isinstance(rule,Filter): result=filter_rows(rows,rule,fields)
        elif isinstance(rule,Sort): result=sorted(rows,key=cmp_to_key(lambda a,b,order=rule.order,types=fields:compare_rows(a,b,order,types)))
        elif isinstance(rule,Deduplicate): result=deduplicate(rows,rule,fields,budget)
        elif isinstance(rule,Aggregate): result=aggregate_rows(rows,rule,fields,budget)
        elif isinstance(rule,LeftJoin): result=left_join(rows,values[rule.right],rule,fields,fieldsets[rule.right],budget)
        else: raise TypeError('validated capability required')
        values[rule.id]=budget.rows(result,rule.id)
        statistics.append({'id':rule.id,'rows':len(values[rule.id])})
    output=budget.rows(normalize(values[design.output],design.target.fields,'target'),'target')
    report={'design_digest':static['design_digest'],'preview_digest':static['preview_digest'],
            'sample_digest':digest(samples),'sample_only':True,'execution_ready':False,
            'statistics':statistics,'rows':output,'row_count':len(output),'output_digest':digest(output)}
    return {**report,'result_digest':digest(report)}


def compare(expected,actual,fields,ordered=False):
    """Typed oracle comparison; result never implies human oracle confirmation."""
    if type(ordered) is not bool or not isinstance(expected,list) or not isinstance(actual,list):
        reject('ORACLE_INPUT_INVALID','oracle')
    if len(encoded(expected,'expected'))+len(encoded(actual,'actual'))>2*MAX_SAMPLE_BYTES:
        reject('ORACLE_SAMPLE_LIMIT','oracle')
    if not fields or len({f.name for f in fields})!=len(fields):
        reject('ORACLE_SCHEMA_INVALID','oracle')
    budget=Budget()
    expected=budget.rows(normalize(expected,fields,'expected'),'expected')
    actual=budget.rows(normalize(actual,fields,'actual'),'actual')
    types={f.name:f for f in fields}; names=[f.name for f in fields]
    expected_keys=[key(row,names,types) for row in expected]; actual_keys=[key(row,names,types) for row in actual]
    if ordered:
        positions=[i+1 for i in range(max(len(expected),len(actual)))
                   if i>=len(expected) or i>=len(actual) or expected_keys[i]!=actual_keys[i]]
        differences={'mismatched_positions':positions[:20],'mismatch_count':len(positions)}
        passed=not positions
    else:
        wanted=Counter(expected_keys); observed=Counter(actual_keys)
        missing=sum((wanted-observed).values()); unexpected=sum((observed-wanted).values())
        differences={'missing_rows':missing,'unexpected_rows':unexpected}
        passed=not missing and not unexpected
    return {'status':'PASS' if passed else 'FAIL','ordered':ordered,'sample_only':True,'oracle_confirmed':False,
            'expected_rows':len(expected),'actual_rows':len(actual),'expected_digest':digest(expected),
            'actual_digest':digest(actual),'schema_digest':digest([f.model_dump() for f in fields]),**differences}
