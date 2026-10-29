from copy import deepcopy
from uuid import uuid4

import pytest
from app.contracts import DomainError
from app.design_contract import Design, logical_value, preview
from app.source_contracts import FieldInput
from pydantic import ValidationError


def field(name,kind='STRING',**kw):
    return {'name':name,'type':kind,**kw}


def scenario():
    sid=str(uuid4()); revision=str(uuid4())
    fields=[field('region'),field('customer_id'),field('status')]
    contract={'name':'customers','data_nature':'synthetic','format':'CSV','fields':fields}
    spec={'requirements':[{'id':'R1','text':'依地區統計有效客戶','acceptance':'北區1、南區2'}],
          'sources':[{'id':'customers','source_id':sid,'contract_revision_id':revision}],
          'rules':[{'id':'active','op':'FILTER','input':'customers','requirement_ids':['R1'],
                    'predicates':[{'field':'status','comparison':'EQ','value':'ACTIVE'}]},
                   {'id':'counts','op':'AGGREGATE','input':'active','requirement_ids':['R1'],
                    'groups':['region'],'metrics':[{'op':'COUNT_NON_NULL','source':'customer_id',
                        'output':field('customer_count','INT64',nullable=False)}]}],
          'output':'counts','target':{'connection_ref':'trial','schema_name':'synthetic','table_name':'counts',
                                    'fields':[field('region'),field('customer_count','INT64',nullable=False)]}}
    return spec,{sid:{'revision_id':revision,'contract':contract}}


def test_customer_count_static_preview_digest_and_no_execution():
    spec,contracts=scenario(); before=deepcopy(spec)
    result=preview(Design.model_validate(spec),contracts)
    assert result['coverage']=={'R1':['active','counts']}
    assert result['nodes'][-1]['fields'][1]['type']=='INT64'
    assert result['nodes'][-1]['rule']['metrics'][0]['op']=='COUNT_NON_NULL'
    assert result['execution_ready'] is False and spec==before
    assert result['design_digest']==preview(Design.model_validate(spec),contracts)['design_digest']


@pytest.mark.parametrize('change,code',[
    ('column','DESIGN_FIELD_MISSING'),('order','DESIGN_INPUT_ORDER'),('uncovered','DESIGN_REQUIREMENT_UNCOVERED'),
    ('requirement','DESIGN_UNKNOWN_REQUIREMENT'),('source','DESIGN_SOURCE_REVISION'),
    ('output','DESIGN_OUTPUT_MISSING'),('target','DESIGN_TARGET_FIELDS'),('target_type','DESIGN_TARGET_TYPE'),
    ('unused','DESIGN_UNUSED_NODE'),('null','DESIGN_NULL_COMPARISON'),('count','DESIGN_COUNT_TYPE'),
])
def test_invalid_flow_rejected_with_locator(change,code):
    spec,contracts=scenario()
    if change=='column': spec['rules'][0]['predicates'][0]['field']='missing'
    if change=='order': spec['rules'][0]['input']='counts'
    if change=='uncovered': spec['requirements'].append({'id':'R2','text':'extra','acceptance':'extra'})
    if change=='requirement': spec['rules'][0]['requirement_ids']=['missing']
    if change=='source': spec['sources'][0]['contract_revision_id']=str(uuid4())
    if change=='output': spec['output']='missing'
    if change=='target': spec['target']['fields'][0]['name']='missing'
    if change=='target_type': spec['target']['fields'][0]['type']='INT64'
    if change=='unused': spec['output']='active'
    if change=='null': spec['rules'][0]['predicates'][0]['value']=None
    if change=='count': spec['rules'][1]['metrics'][0]['output']['nullable']=True
    with pytest.raises(DomainError) as error:
        preview(Design.model_validate(spec),contracts)
    assert error.value.code==code
    assert 'node' in error.value.details


@pytest.mark.parametrize('value',[{'op':'SQL','sql':'select 1'},{'op':'FILTER','expression':'exec(x)'}])
def test_arbitrary_expressions_are_not_contract_capabilities(value):
    spec,_=scenario(); spec['rules'][0].update(value)
    with pytest.raises(ValidationError): Design.model_validate(spec)


def test_select_cast_sort_dedup_flow_and_explicit_ties():
    spec,contracts=scenario()
    spec['rules']=[
        {'id':'rename','op':'SELECT','input':'customers','requirement_ids':['R1'],
         'columns':[{'source':'region','target':'area'},{'source':'customer_id','target':'id'}]},
        {'id':'cast','op':'CAST','input':'rename','requirement_ids':['R1'],
         'conversions':[{'field':field('id','INT64')}]},
        {'id':'sort','op':'SORT','input':'cast','requirement_ids':['R1'],
         'order':[{'field':'id','direction':'DESC'}]},
        {'id':'unique','op':'DEDUPLICATE','input':'sort','requirement_ids':['R1'],
         'keys':['area'],'order':[{'field':'id','direction':'DESC','nulls':'FIRST'}],'null_keys':'REJECT'},
    ]
    spec['output']='unique'; spec['target']['fields']=[field('area'),field('id','INT64')]
    result=preview(Design.model_validate(spec),contracts)
    assert result['nodes'][-1]['rule']['ties']=='REJECT'
    spec['rules'][-1]['order'][0]['field']='area'
    with pytest.raises(DomainError,match='共同資料契約') as error: preview(Design.model_validate(spec),contracts)
    assert error.value.code=='DESIGN_DEDUP_TIE_RULE'


def test_left_join_requires_compatible_keys_and_nullable_right():
    spec,contracts=scenario(); sid=str(uuid4()); revision=str(uuid4())
    spec['sources'].append({'id':'regions','source_id':sid,'contract_revision_id':revision})
    contracts[sid]={'revision_id':revision,'contract':{'name':'regions','data_nature':'synthetic','format':'CSV','fields':[field('region',nullable=False)]}}
    spec['rules']=[{'id':'join','op':'LEFT_JOIN','input':'customers','right':'regions','requirement_ids':['R1'],
        'keys':[{'left':'region','right':'region'}],'cardinality':'MANY_TO_ONE','left_prefix':'customer_','right_prefix':'lookup_'}]
    spec['output']='join'
    spec['target']['fields']=[field(n) for n in ['customer_region','customer_customer_id','customer_status','lookup_region']]
    result=preview(Design.model_validate(spec),contracts)
    assert result['nodes'][-1]['fields'][-1]['nullable'] is True
    contracts[sid]['contract']['fields'][0]['type']='INT64'
    with pytest.raises(DomainError) as error: preview(Design.model_validate(spec),contracts)
    assert error.value.code=='DESIGN_JOIN_KEY_TYPE'


def test_decimal_aggregate_must_declare_output_and_nullable_semantics():
    spec,contracts=scenario(); contract=next(iter(contracts.values()))['contract']
    contract['fields']=[field('region'),field('amount','DECIMAL',precision=18,scale=2)]
    spec['rules']=[{'id':'sum','op':'AGGREGATE','input':'customers','requirement_ids':['R1'],'groups':['region'],
                   'metrics':[{'op':'SUM','source':'amount','output':field('total','DECIMAL',precision=38,scale=2)}]}]
    spec['output']='sum'; spec['target']['fields']=[field('region'),field('total','DECIMAL',precision=38,scale=2)]
    assert preview(Design.model_validate(spec),contracts)['nodes'][-1]['fields'][1]['precision']==38
    spec['rules'][0]['metrics'][0]['output']['nullable']=False
    with pytest.raises(DomainError) as error: preview(Design.model_validate(spec),contracts)
    assert error.value.code=='DESIGN_SUM_TYPE'


@pytest.mark.parametrize('value',[None,'',' ','NULL','\\N','\\E','\\\\N','北區'])
def test_internal_string_literals_never_decode_markers_again(value):
    assert logical_value(value,FieldInput(name='text',type='STRING'))==value


@pytest.mark.parametrize('value',[1,1.2,True])
def test_internal_decimal_literals_cannot_pass_through_float(value):
    with pytest.raises(DomainError): logical_value(value,FieldInput(name='amount',type='DECIMAL',precision=38,scale=2))


def test_exact_decimal_and_boolean_literals():
    assert logical_value('123456789012345678901234567890123456.78',FieldInput(name='amount',type='DECIMAL',precision=38,scale=2))=='123456789012345678901234567890123456.78'
    assert logical_value(False,FieldInput(name='flag',type='BOOLEAN')) is False
    with pytest.raises(DomainError): logical_value('false',FieldInput(name='flag',type='BOOLEAN'))


def test_join_cannot_hide_self_join_through_derived_alias():
    spec,contracts=scenario()
    spec['rules']=[{'id':'alias','op':'SELECT','input':'customers','requirement_ids':['R1'],
                    'columns':[{'source':'region','target':'region'}]},
                   {'id':'join','op':'LEFT_JOIN','input':'customers','right':'alias','requirement_ids':['R1'],
                    'keys':[{'left':'region','right':'region'}],'cardinality':'ONE_TO_MANY',
                    'left_prefix':'left_','right_prefix':'right_'}]
    spec['output']='join'
    with pytest.raises(DomainError) as error: preview(Design.model_validate(spec),contracts)
    assert error.value.code=='DESIGN_JOIN_SCOPE'


@pytest.mark.parametrize('key',['source_id','contract_revision_id'])
def test_source_bindings_require_actual_uuid_syntax(key):
    spec,_=scenario(); spec['sources'][0][key]='-'*36
    with pytest.raises(ValidationError): Design.model_validate(spec)


def test_long_acyclic_design_uses_iterative_ancestry():
    spec,contracts=scenario()
    spec['rules']=[]; parent='customers'
    for number in range(1100):
        node=f'step{number}'
        spec['rules'].append({'id':node,'op':'SELECT','input':parent,'requirement_ids':['R1'],
                              'columns':[{'source':'region','target':'region'}]})
        parent=node
    spec['output']=parent; spec['target']['fields']=[field('region')]
    assert len(preview(Design.model_validate(spec),contracts)['nodes'])==1101


def test_expanded_static_preview_has_explicit_budget():
    spec,contracts=scenario(); fields=[field(f'column{i}') for i in range(40)]
    next(iter(contracts.values()))['contract']['fields']=fields
    spec['rules']=[]; parent='customers'
    for number in range(350):
        node=f'step{number}'
        spec['rules'].append({'id':node,'op':'SELECT','input':parent,'requirement_ids':['R1'],
                              'columns':[{'source':f['name'],'target':f['name']} for f in fields]})
        parent=node
    spec['output']=parent; spec['target']['fields']=fields
    with pytest.raises(DomainError) as error: preview(Design.model_validate(spec),contracts)
    assert error.value.code=='DESIGN_PREVIEW_SIZE_LIMIT' and error.value.status==413
