from copy import deepcopy

import pytest
from app import design_evaluation as engine
from app.contracts import DomainError
from app.design_contract import Design
from app.source_contracts import FieldInput
from test_design_contract import field, scenario


def run(spec,contracts,rows):
    return engine.evaluate(Design.model_validate(spec),contracts,{next(iter(contracts)):rows})


def simple(fields,rule,output=None):
    spec,contracts=scenario()
    next(iter(contracts.values()))['contract']['fields']=fields
    spec['rules']=[{'id':'result','input':'customers','requirement_ids':['R1'],**rule}]
    spec['output']='result'; spec['target']['fields']=output or fields
    return spec,contracts


def code(expected,fn):
    with pytest.raises(DomainError) as error: fn()
    assert error.value.code==expected


def test_customer_oracle_catches_wrong_count_rows():
    spec,contracts=scenario()
    rows=[{'region':'北區','customer_id':'C001','status':'ACTIVE'},
          {'region':'北區','customer_id':None,'status':'ACTIVE'},
          {'region':'南區','customer_id':'C003','status':'ACTIVE'},
          {'region':'南區','customer_id':'C004','status':'ACTIVE'},
          {'region':'北區','customer_id':'C005','status':'INACTIVE'}]
    original=deepcopy(rows)
    result=run(spec,contracts,rows)
    expected=[{'region':'北區','customer_count':'1'},{'region':'南區','customer_count':'2'}]
    assert result['rows']==expected and rows==original
    assert result['sample_only'] and not result['execution_ready']
    assert run(spec,contracts,rows)['result_digest']==result['result_digest']
    fields=Design.model_validate(spec).target.fields
    assert engine.compare(expected,result['rows'],fields)['status']=='PASS'
    spec['rules'][-1]['metrics'][0].update(op='COUNT_ROWS',source=None)
    wrong=run(spec,contracts,rows)['rows']
    assert engine.compare(expected,wrong,fields)['status']=='FAIL'
    assert not engine.compare(expected,result['rows'],fields)['oracle_confirmed']


def decimal_spec(groups=True):
    fields=[field('group'),field('amount','DECIMAL',precision=38,scale=2)]
    outputs=[field('rows','INT64',nullable=False),field('non_null','INT64',nullable=False)]
    outputs += [field(name,'DECIMAL',precision=38,scale=2) for name in ('total','minimum','maximum')]
    metrics=[{'op':'COUNT_ROWS','output':outputs[0]}, {'op':'COUNT_NON_NULL','source':'amount','output':outputs[1]}]
    metrics += [{'op':op,'source':'amount','output':output} for op,output in zip(['SUM','MIN','MAX'],outputs[2:],strict=True)]
    return simple(fields,{'op':'AGGREGATE','groups':['group'] if groups else [],'metrics':metrics},([fields[0]] if groups else [])+outputs)


def test_exact_decimal_null_group_zero_and_all_null():
    spec,contracts=decimal_spec()
    rows=[{'group':'G1','amount':'10.25'},{'group':'G1','amount':None},
          {'group':'G2','amount':'0.00'},{'group':'G2','amount':'-3.50'},
          {'group':None,'amount':'100.00'},{'group':'empty','amount':None}]
    assert run(spec,contracts,rows)['rows']==[
        {'group':'G1','rows':'2','non_null':'1','total':'10.25','minimum':'10.25','maximum':'10.25'},
        {'group':'G2','rows':'2','non_null':'2','total':'-3.50','minimum':'-3.50','maximum':'0.00'},
        {'group':None,'rows':'1','non_null':'1','total':'100.00','minimum':'100.00','maximum':'100.00'},
        {'group':'empty','rows':'1','non_null':'0','total':None,'minimum':None,'maximum':None}]
    assert run(spec,contracts,[])['rows']==[]
    spec,contracts=decimal_spec(False)
    assert run(spec,contracts,[])['rows']==[{'rows':'0','non_null':'0','total':None,'minimum':None,'maximum':None}]
    maximum='123456789012345678901234567890123456.78'
    result=run(spec,contracts,[{'group':'a','amount':maximum},{'group':'a','amount':'-0.78'}])
    assert result['rows'][0]['total']=='123456789012345678901234567890123456.00'
    code('DECIMAL_OVERFLOW',lambda:run(spec,contracts,[{'group':'a','amount':'9'*36+'.99'}]*2))


def test_null_empty_space_are_distinct_groups_and_counts():
    f=field('text'); out=field('count','INT64',nullable=False)
    spec,contracts=simple([f],{'op':'AGGREGATE','groups':['text'],'metrics':[{'op':'COUNT_NON_NULL','source':'text','output':out}]},[f,out])
    rows=[{'text':v} for v in (None,'',' ','NULL','A')]
    result=run(spec,contracts,rows)['rows']
    assert len(result)==5 and [r['count'] for r in result]==['0','1','1','1','1']


@pytest.mark.parametrize('op,expected',[('EQ',['2']),('NE',['1','3']),('LT',['1']),('LE',['1','2']),('GT',['3']),('GE',['2','3']),('IS_NULL',[None]),('IS_NOT_NULL',['1','2','3'])])
def test_typed_and_filter_and_null_comparisons(op,expected):
    predicate={'field':'n','comparison':op}
    if op not in {'IS_NULL','IS_NOT_NULL'}: predicate['value']='2'
    spec,contracts=simple([field('n','INT64')],{'op':'FILTER','predicates':[predicate]})
    assert [r['n'] for r in run(spec,contracts,[{'n':n} for n in [None,'1','2','3']])['rows']]==expected


def test_filter_and_requires_every_predicate():
    spec,contracts=simple([field('n','INT64')],{'op':'FILTER','predicates':[{'field':'n','comparison':'GT','value':'1'},{'field':'n','comparison':'LT','value':'3'}]})
    assert run(spec,contracts,[{'n':n} for n in ['1','2','3']])['rows']==[{'n':'2'}]


@pytest.mark.parametrize('direction,nulls,expected',[
    ('ASC','LAST',['A10','A2','\ue000','\U00010000',None]),
    ('DESC','FIRST',[None,'\U00010000','\ue000','A2','A10']),
    ('DESC','LAST',['\U00010000','\ue000','A2','A10',None]),
])
def test_unicode_scalar_sort_not_utf16_or_locale(direction,nulls,expected):
    spec,contracts=simple([field('text')],{'op':'SORT','order':[{'field':'text','direction':direction,'nulls':nulls}]})
    result=run(spec,contracts,[{'text':v} for v in [None,'\U00010000','A2','\ue000','A10']])
    assert [r['text'] for r in result['rows']]==expected


def test_numeric_sort_is_not_lexicographic():
    spec,contracts=simple([field('n','INT64')],{'op':'SORT','order':[{'field':'n','direction':'ASC'}]})
    assert run(spec,contracts,[{'n':'10'},{'n':'2'},{'n':'-1'}])['rows']==[{'n':'-1'},{'n':'2'},{'n':'10'}]


def test_dedup_requires_nonnull_or_explicit_group_and_rejects_all_ties():
    spec,contracts=simple([field('id'),field('rank','INT64')],{'op':'DEDUPLICATE','keys':['id'],'order':[{'field':'rank','direction':'DESC'}],'null_keys':'REJECT'})
    rows=[{'id':'a','rank':'1'},{'id':'a','rank':'2'},{'id':'b','rank':'1'}]
    assert run(spec,contracts,rows)['rows']==[{'id':'a','rank':'2'},{'id':'b','rank':'1'}]
    code('DEDUP_UNRESOLVED_TIE',lambda:run(spec,contracts,rows+[rows[0]]))
    code('DEDUP_NULL_KEY',lambda:run(spec,contracts,[{'id':None,'rank':'1'}]))
    spec['rules'][0]['null_keys']='GROUP'
    assert run(spec,contracts,[{'id':None,'rank':'1'},{'id':None,'rank':'2'}])['rows']==[{'id':None,'rank':'2'}]


def join_spec(cardinality):
    from uuid import uuid4
    spec,contracts=scenario(); left=next(iter(contracts)); right=str(uuid4()); revision=str(uuid4())
    next(iter(contracts.values()))['contract']['fields']=[field('id'),field('value')]
    contracts[right]={'revision_id':revision,'contract':{'name':'right','data_nature':'synthetic','format':'CSV','fields':[field('id'),field('value')]}}
    spec['sources'].append({'id':'right','source_id':right,'contract_revision_id':revision})
    spec['rules']=[{'id':'join','op':'LEFT_JOIN','input':'customers','right':'right','requirement_ids':['R1'],
        'keys':[{'left':'id','right':'id'}],'cardinality':cardinality,'left_prefix':'l_','right_prefix':'r_'}]
    spec['output']='join'; spec['target']['fields']=[field(n) for n in ['l_id','l_value','r_id','r_value']]
    return Design.model_validate(spec),contracts,left,right


def test_left_join_cardinality_and_null_keys():
    design,contracts,left,right=join_spec('MANY_TO_ONE')
    samples={left:[{'id':'a','value':'L1'},{'id':'a','value':'L2'},{'id':None,'value':'null'}],
             right:[{'id':'a','value':'R'},{'id':None,'value':'never matched'}]}
    result=engine.evaluate(design,contracts,samples)['rows']
    assert len(result)==3 and result[-1]['r_id'] is None and result[-1]['r_value'] is None
    samples[right].append({'id':'a','value':'duplicate'})
    code('JOIN_RIGHT_NOT_UNIQUE',lambda:engine.evaluate(design,contracts,samples))
    design,contracts,left,right=join_spec('ONE_TO_MANY')
    samples={left:[{'id':'a','value':'L'}],right:[{'id':'a','value':'R1'},{'id':'a','value':'R2'}]}
    assert [r['r_value'] for r in engine.evaluate(design,contracts,samples)['rows']]==['R1','R2']
    samples[left].append({'id':'a','value':'L2'})
    code('JOIN_LEFT_NOT_UNIQUE',lambda:engine.evaluate(design,contracts,samples))


@pytest.mark.parametrize('rounding,expected',[('HALF_UP','10.26'),('HALF_EVEN','10.26')])
def test_explicit_cast_rounding(rounding,expected):
    output=field('amount','DECIMAL',precision=6,scale=2)
    spec,contracts=simple([field('amount')],{'op':'CAST','conversions':[{'field':output,'rounding':rounding}]},[output])
    assert run(spec,contracts,[{'amount':'10.255'}])['rows']==[{'amount':expected}]
    if rounding=='HALF_EVEN': assert run(spec,contracts,[{'amount':'10.245'}])['rows']==[{'amount':'10.24'}]
    spec['rules'][0]['conversions'][0]['rounding']='ERROR'
    code('DECIMAL_ROUNDING_REQUIRED',lambda:run(spec,contracts,[{'amount':'10.255'}]))


def test_select_cast_boolean_and_literal_markers():
    spec,contracts=simple([field('text')],{'op':'SELECT','columns':[{'source':'text','target':'renamed'}]},[field('renamed')])
    rows=[{'text':v} for v in [None,'','\\N','\\E','\\\\N']]
    assert run(spec,contracts,rows)['rows']==[{'renamed':r['text']} for r in rows]
    output=field('text','BOOLEAN')
    spec,contracts=simple([field('text')],{'op':'CAST','conversions':[{'field':output}]},[output])
    assert run(spec,contracts,[{'text':'false'}])['rows']==[{'text':False}]
    code('BOOLEAN_INVALID',lambda:run(spec,contracts,[{'text':'0'}]))


def test_target_capacity_and_int64_overflow_reject_complete_preview():
    spec,contracts=simple([field('text')],{'op':'SELECT','columns':[{'source':'text','target':'text'}]},[field('text',byte_length=3,nullable=False)])
    assert run(spec,contracts,[{'text':'北'}])['rows']==[{'text':'北'}]
    code('STRING_BYTES_EXCEEDED',lambda:run(spec,contracts,[{'text':'北區'}]))
    code('DESIGN_NULL_NOT_ALLOWED',lambda:run(spec,contracts,[{'text':None}]))
    fields=[field('n','INT64')]
    spec,contracts=simple(fields,{'op':'AGGREGATE','groups':[],'metrics':[{'op':'SUM','source':'n','output':fields[0]}]})
    code('INTEGER_OVERFLOW',lambda:run(spec,contracts,[{'n':str(2**63-1)},{'n':'1'}]))


def test_oracle_multiset_keeps_duplicate_counts_and_ordered_mode():
    fields=[FieldInput(name='text',type='STRING')]
    expected=[{'text':None},{'text':''},{'text':'A'},{'text':'A'}]
    actual=list(reversed(expected))
    assert engine.compare(expected,actual,fields)['status']=='PASS'
    assert engine.compare(expected,actual,fields,ordered=True)['status']=='FAIL'
    result=engine.compare(expected,actual[:-1],fields)
    assert result['status']=='FAIL' and result['missing_rows']==1 and result['unexpected_rows']==0
    code('PREVIEW_ROW_FIELDS',lambda:engine.compare([{'wrong':'A'}],actual,fields))


def test_no_silent_truncation_on_input_intermediate_or_time_budget(monkeypatch):
    spec,contracts=simple([field('text')],{'op':'SELECT','columns':[{'source':'text','target':'text'}]})
    code('PREVIEW_INPUT_LIMIT',lambda:run(spec,contracts,[{'text':'x'*engine.MAX_SAMPLE_BYTES}]))
    with monkeypatch.context() as patch:
        patch.setattr(engine,'MAX_INTERMEDIATE_BYTES',10)
        code('PREVIEW_SIZE_LIMIT',lambda:run(spec,contracts,[{'text':'abc'}]))
    with monkeypatch.context() as patch:
        patch.setattr(engine,'MAX_SECONDS',-1)
        code('PREVIEW_TIME_LIMIT',lambda:run(spec,contracts,[{'text':'abc'}]))


def test_join_expansion_budget_fails_instead_of_partial_success(monkeypatch):
    design,contracts,left,right=join_spec('ONE_TO_MANY')
    samples={left:[{'id':'a','value':'L'*500}],right:[{'id':'a','value':str(i)} for i in range(100)]}
    with monkeypatch.context() as patch:
        patch.setattr(engine,'MAX_SAMPLE_BYTES',5000)
        code('PREVIEW_SIZE_LIMIT',lambda:engine.evaluate(design,contracts,samples))


def test_oracle_exact_decimal_and_date_types():
    fields=[FieldInput(name='amount',type='DECIMAL',precision=38,scale=2),FieldInput(name='day',type='DATE')]
    expected=[{'amount':'10.250','day':'2026-10-29'}]
    actual=[{'amount':'10.25','day':'2026-10-29'}]
    assert engine.compare(expected,actual,fields)['status']=='PASS'
    actual[0]['amount']='10.26'
    assert engine.compare(expected,actual,fields)['status']=='FAIL'
    actual[0]['day']='2026-02-30'
    code('DATE_INVALID',lambda:engine.compare(expected,actual,fields))
    code('ORACLE_SCHEMA_INVALID',lambda:engine.compare([],[],[]))


def test_datetime_order_compares_instants_across_dst_offset():
    f=field('time','DATETIME',timezone='America/New_York',format='ISO8601')
    spec,contracts=simple([f],{'op':'SORT','order':[{'field':'time','direction':'ASC'}]})
    rows=[{'time':'2026-11-01T01:15:00-05:00'},{'time':'2026-11-01T01:45:00-04:00'}]
    assert run(spec,contracts,rows)['rows']==list(reversed(rows))
    code('DATETIME_INVALID',lambda:run(spec,contracts,[{'time':'2026-11-01T01:15:00'}]))


def test_cast_exact_integer_and_date_timezone():
    out=field('n','INT64')
    spec,contracts=simple([field('n','DECIMAL',precision=20,scale=2)],{'op':'CAST','conversions':[{'field':out}]},[out])
    assert run(spec,contracts,[{'n':'12.00'}])['rows']==[{'n':'12'}]
    code('INTEGER_ROUNDING_REQUIRED',lambda:run(spec,contracts,[{'n':'12.01'}]))
    target=field('day','DATETIME',timezone='Asia/Taipei',format='ISO8601')
    spec,contracts=simple([field('day','DATE')],{'op':'CAST','conversions':[{'field':target}]},[target])
    assert run(spec,contracts,[{'day':'2026-10-29'}])['rows']==[{'day':'2026-10-29T00:00:00+08:00'}]


def test_invalid_unicode_is_a_bounded_domain_error():
    spec,contracts=simple([field('text')],{'op':'SELECT','columns':[{'source':'text','target':'text'}]})
    code('PREVIEW_JSON_INVALID',lambda:run(spec,contracts,[{'text':'\ud800'}]))
