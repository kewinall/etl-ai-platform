import pytest
from app.contracts import DomainError
from app.source_types import SourceField, parse_cell


def test_null_empty_literal_and_exact_text():
    field=SourceField('id','STRING')
    assert [parse_cell(x,field) for x in [None,'','\\N','\\E','\\\\N','\\\\E',' ','NULL','00123']]==[
        None,None,None,'','\\N','\\E',' ','NULL','00123']
    with pytest.raises(DomainError) as error:
        parse_cell('\\bad',field,12)
    assert error.value.details=={'field':'id','row':12}
    assert '\\bad' not in str(error.value.details)
    with pytest.raises(DomainError):
        parse_cell('',SourceField('required','STRING',nullable=False))


def test_exact_decimal_normalization_and_boundaries():
    field=SourceField('amount','DECIMAL',precision=38,scale=2)
    assert parse_cell('123456789012345678901234567890123456.78',field)=='123456789012345678901234567890123456.78'
    assert parse_cell('10.250',field)=='10.25'
    assert parse_cell('-0.00',field)=='0.00'
    for value in ['10.255','1e2','1,000.00',' 10.25','NaN','\\E','1'+'0'*36]:
        with pytest.raises(DomainError):
            parse_cell(value,field)
    assert parse_cell('0.99',SourceField('fraction','DECIMAL',precision=2,scale=2))=='0.99'
    with pytest.raises(DomainError):
        parse_cell('1.00',SourceField('fraction','DECIMAL',precision=2,scale=2))


def test_integer_boolean_date_and_unicode_limits():
    integer=SourceField('n','INT64')
    assert parse_cell(str(-(2**63)),integer)==str(-(2**63))
    assert parse_cell(str(2**63-1),integer)==str(2**63-1)
    for value in [str(2**63),str(-(2**63)-1),'1.0','１','true']:
        with pytest.raises(DomainError):
            parse_cell(value,integer)
    assert parse_cell('false',SourceField('flag','BOOLEAN')) is False
    assert parse_cell('2024-02-29',SourceField('day','DATE'))=='2024-02-29'
    for value in ['2025-02-29','20240101','45292']:
        with pytest.raises(DomainError):
            parse_cell(value,SourceField('day','DATE'))
    assert parse_cell('北',SourceField('region','STRING',length=1,byte_length=3))=='北'
    with pytest.raises(DomainError):
        parse_cell('北',SourceField('region','STRING',length=1,byte_length=2))


def test_explicit_timezone_dst_and_precision_contracts():
    field=SourceField('time','DATETIME',timezone='Asia/Taipei',format='ISO8601')
    assert parse_cell('2026-10-29T08:00:00',field)=='2026-10-29T08:00:00+08:00'
    with pytest.raises(DomainError):
        parse_cell('2026-10-29T08:00:00Z',field)
    eastern=SourceField('time','DATETIME',timezone='America/New_York',format='ISO8601')
    for value in ['2026-11-01T01:30:00','2026-03-08T02:30:00']:
        with pytest.raises(DomainError):
            parse_cell(value,eastern)
    assert parse_cell('2026-11-01T01:30:00-04:00',eastern).endswith('-04:00')
    for kwargs in [{'type':'DECIMAL','precision':39,'scale':2}, {'type':'DECIMAL','precision':3,'scale':4},
                   {'type':'DATETIME'},{'type':'STRING','nullable':'false'}]:
        with pytest.raises(DomainError):
            SourceField('bad',**kwargs)
