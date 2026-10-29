import hashlib
import io

import pytest
from app.contracts import DomainError
from app.source_csv import inspect_csv, records
from app.source_types import SourceField


def test_csv_multiline_escaped_quotes_bom_null_and_raw_digest():
    raw='\ufeffid,note,amount\r\n00123,"hello, ""world""\r\nnext",10.250\r\n002,\\E,\\N\r\n'.encode()
    fields=[SourceField('id','STRING'),SourceField('note','STRING'),SourceField('amount','DECIMAL',precision=18,scale=2)]
    result=inspect_csv(io.BytesIO(raw),fields)
    assert result['bom'] and result['row_count']==2 and result['bytes']==len(raw)
    assert result['digest']==hashlib.sha256(raw).hexdigest()
    assert result['preview']==[{'id':'00123','note':'hello, "world"\r\nnext','amount':'10.25'},
                               {'id':'002','note':'','amount':None}]


@pytest.mark.parametrize('raw',[b'a,b\n1,2',b'b,a\n1,2',b'a,a\n1,2',b'a\nx,y',b'a\n"unfinished',
                                b'a\nx"y',b'a\n"x"z',b'a\n\xff',b'a\nx\x00',b'',b'a\r1',b'a\r'])
def test_csv_rejects_structure_encoding_and_quotes(raw):
    with pytest.raises(DomainError):
        inspect_csv(io.BytesIO(raw),[SourceField('a','STRING')])


def test_csv_empty_input_vs_header_only_and_validate_beyond_preview():
    fields=[SourceField('a','INT64')]
    assert inspect_csv(io.BytesIO(b'a\r\n'),fields)['row_count']==0
    with pytest.raises(DomainError) as error:
        inspect_csv(io.BytesIO(b'a\n1\n2\ninvalid'),fields,preview_limit=1)
    assert error.value.details['row']==4


def test_stream_chunk_boundaries_and_preview_bound():
    text='a,b\r\n"x""y","line\r\nnext"\r\n,\n'
    expected=[['a','b'],['x"y','line\r\nnext'],['','']]
    assert list(records(iter(text)))==expected
    for split in range(len(text)+1):
        assert list(records([text[:split],text[split:]]))==expected
    class SmallReads(io.BytesIO):
        def read(self,n=-1):
            assert n==65536
            return super().read(1)
    result=inspect_csv(SmallReads('\ufeffa\n北\n南\n'.encode()),[SourceField('a','STRING')],preview_limit=1)
    assert result['row_count']==2 and result['preview']==[{'a':'北'}]


def test_csv_resource_limits(monkeypatch):
    import app.source_csv as module
    monkeypatch.setattr(module,'MAX_BYTES',6)
    with pytest.raises(DomainError) as error:
        inspect_csv(io.BytesIO(b'a\n12345'),[SourceField('a','STRING')])
    assert error.value.status==413
    monkeypatch.setattr(module,'MAX_BYTES',100)
    monkeypatch.setattr(module,'MAX_FIELD_BYTES',3)
    with pytest.raises(DomainError) as error:
        inspect_csv(io.BytesIO('a\n北北'.encode()),[SourceField('a','STRING')])
    assert error.value.code=='CSV_FIELD_EXCEEDED'
