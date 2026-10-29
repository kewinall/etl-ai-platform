import io

from app.source_csv import inspect_csv
from app.source_inference import Inference
from app.source_types import SourceField
from app.source_xlsx import inspect_xlsx
from test_source_xlsx import cell, row, xlsx


def test_csv_suggestions_preserve_identifiers_and_never_change_contract():
    raw=b'id,amount,enabled,day,empty\n001,10.25,true,2026-10-29,\n002,20.50,false,2026-10-30,\n'
    fields=[SourceField(name,'STRING') for name in ['id','amount','enabled','day','empty']]
    result=inspect_csv(io.BytesIO(raw),fields)
    suggestions=result['type_suggestions']
    assert suggestions['contract_effect']=='NONE_UNTIL_HUMAN_SAVE'
    assert suggestions['sampled_rows']==2 and not suggestions['truncated_fields']
    assert [f['type'] for f in suggestions['fields']]==['STRING','DECIMAL','BOOLEAN','DATE','STRING']
    assert suggestions['fields'][1]['precision']==4 and suggestions['fields'][1]['scale']==2
    assert suggestions['fields'][4]['sampled_null']==2
    assert result['preview'][0]['amount']=='10.25'  # Original contract remains STRING.


def test_mixed_values_and_bounds_remain_advisory():
    inference=Inference(['value','large','time'])
    inference.observe(['12','9223372036854775808','2026-10-29T12:00:00Z'])
    inference.observe(['oops','22','2026-10-29T13:00:00Z'])
    snapshot=inference.snapshot()
    assert [f['type'] for f in snapshot['fields']]==['STRING','DECIMAL','DATETIME']
    assert snapshot['fields'][1]['precision']==19
    assert snapshot['fields'][2]['timezone_required']
    assert all(f['needs_confirmation'] for f in snapshot['fields'])


def test_xlsx_suggestions_use_lexical_values_without_formula_execution():
    raw=xlsx(row(1,cell('A1','0','s')+cell('B1','1','s'))+
             row(2,cell('A2','2','s')+cell('B2','3','s')),
             shared='<si><t>id</t></si><si><t>amount</t></si><si><t>001</t></si><si><t>10.25</t></si>').getvalue()
    result=inspect_xlsx(io.BytesIO(raw),[SourceField('id','STRING'),SourceField('amount','STRING')])
    assert [f['type'] for f in result['type_suggestions']['fields']]==['STRING','DECIMAL']
    assert result['type_suggestions']['fields'][1]['precision']==4


def test_suggestions_cap_rows_and_fields_without_sample_values():
    inference=Inference([f'field_{n}' for n in range(1100)])
    for _ in range(25):
        inference.observe(['1']*1100)
    result=inference.snapshot()
    assert result['sampled_rows']==20 and result['truncated_fields']
    assert len(result['fields'])==1024
    assert set(result['fields'][0])=={'name','type','observed_null','sampled_non_null','sampled_null','needs_confirmation'}
