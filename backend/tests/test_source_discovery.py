import hashlib
import io

import pytest
from app.contracts import DomainError
from app.parse_runner import run_parse
from app.source_discovery import discover
from test_source_xlsx import cell, row, xlsx


def assert_no_sample_value(result):
    # A SHA256 digest can contain the text "001" by chance; inspect the
    # discovery payload without that digest when checking for leaked values.
    payload={key:value for key,value in result.items() if key!='digest'}
    assert 'preview' not in payload and '001' not in repr(payload)


def test_csv_discovery_suggests_types_without_exposing_values():
    raw='\ufeffid,amount,day\n001,10.25,2026-10-29\n002,20.50,2026-10-30\n'.encode()
    result=discover(io.BytesIO(raw),'CSV')
    assert result['digest']==hashlib.sha256(raw).hexdigest()
    assert result['bytes']==len(raw) and result['row_count']==2
    assert result['columns']==['id','amount','day']
    assert [f['type'] for f in result['type_suggestions']['fields']]==['STRING','DECIMAL','DATE']
    assert result['contract_effect']=='NONE_UNTIL_HUMAN_SAVE'
    assert result['sample_policy']=='NO_VALUES_IN_DISCOVERY'
    assert_no_sample_value(result)


@pytest.mark.parametrize(('raw','code'),[
    (b'','SOURCE_HEADER_INVALID'),(b'a,a\n1,2\n','SOURCE_HEADER_DUPLICATE'),
    (b'a,\n1,2\n','SOURCE_HEADER_INVALID'),(b'a\n\xff\n','CSV_ENCODING_INVALID'),
    (b'a,b\n1\n','CSV_ROW_WIDTH'),(b'a\n"open\n','CSV_QUOTE_INVALID'),
])
def test_csv_discovery_rejects_malformed_structure(raw,code):
    with pytest.raises(DomainError) as error:
        discover(io.BytesIO(raw),'CSV')
    assert error.value.code==code


def test_xlsx_discovery_validates_package_and_suggests_structure():
    data=row(1,cell('A1','id'))+row(2,cell('A2','001'))
    raw=xlsx(data).getvalue()
    result=discover(io.BytesIO(raw),'XLSX')
    assert result['columns']==['id'] and result['sheet']=='Data'
    assert result['row_count']==1 and result['type_suggestions']['fields'][0]['type']=='STRING'
    assert result['digest']==hashlib.sha256(raw).hexdigest()
    assert_no_sample_value(result)


def test_xlsx_discovery_requires_sheet_and_rejects_formula_and_duplicate_headers():
    multiple=xlsx(row(1,cell('A1','id')),sheets=('Data','Other')).getvalue()
    with pytest.raises(DomainError) as error:
        discover(io.BytesIO(multiple),'XLSX')
    assert error.value.code=='XLSX_SHEET_REQUIRED'
    assert discover(io.BytesIO(multiple),'XLSX',sheet_name='Other')['sheet']=='Other'
    formula=xlsx(row(1,cell('A1','id'))+row(2,'<c r="A2"><f>1+1</f><v>2</v></c>')).getvalue()
    with pytest.raises(DomainError) as error:
        discover(io.BytesIO(formula),'XLSX')
    assert error.value.code=='XLSX_UNSAFE_CONTENT'
    duplicate=xlsx(row(1,cell('A1','id'),cell('B1','id'))).getvalue()
    with pytest.raises(DomainError) as error:
        discover(io.BytesIO(duplicate),'XLSX')
    assert error.value.code=='SOURCE_HEADER_DUPLICATE'


def test_isolated_discovery_binds_original_digest_without_sample_values(tmp_path):
    raw=b'id,amount\n001,10.25\n'
    original=tmp_path/'original'; original.write_bytes(raw)
    result=run_parse(original,{'format':'CSV'},hashlib.sha256(raw).hexdigest(),len(raw),
                     tmp_path/'scratch',mode='discover')
    assert result['valid'],result
    assert result['result']['columns']==['id','amount']
    assert result['isolation']['landlock_abi']>=3
    assert_no_sample_value(result['result'])
    assert run_parse(original,{'format':'CSV'},'0'*64,len(raw),tmp_path/'scratch',mode='discover')['code']=='UPLOAD_INTEGRITY'
    assert list((tmp_path/'scratch').iterdir())==[]
