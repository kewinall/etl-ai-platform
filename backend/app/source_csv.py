"""Streaming strict UTF-8 CSV inspection; raw bytes are never rewritten."""
import codecs
import hashlib

from app.contracts import DomainError
from app.source_inference import Inference
from app.source_preview import Preview
from app.source_types import parse_cell, reject

MAX_BYTES=500_000_000
MAX_COLUMNS=1024
MAX_FIELD_BYTES=1024*1024


def records(chunks):
    row=[]
    field=[]
    size=0
    state='start'
    skip_lf=False
    touched=False
    row_number=1
    for chunk in chunks:
        for char in chunk:
            if skip_lf:
                skip_lf=False
                if char=='\n':
                    continue
                reject('CSV_NEWLINE_INVALID','CSV 換行必須為 LF 或 CRLF。',None,row_number)
            if char=='\x00':
                reject('CSV_NUL','CSV 不允許 NUL。',len(row)+1,row_number)
            touched=True
            append=False
            if state=='quoted':
                if char=='"':
                    state='closed'
                else:
                    append=True
            elif state=='closed' and char=='"':
                append=True
                state='quoted'
            elif char in {',','\r','\n'}:
                row.append(''.join(field)); field=[]; size=0; state='start'
                if len(row)>MAX_COLUMNS:
                    reject('CSV_COLUMNS_EXCEEDED','CSV 超過 1024 欄。',None,row_number)
                if char!=',':
                    yield row
                    row=[]; touched=False; row_number+=1
                    skip_lf=char=='\r'
            elif state=='closed':
                reject('CSV_QUOTE_INVALID','結束引號後只能接分隔符號或換行。',len(row)+1,row_number)
            elif char=='"':
                if state!='start':
                    reject('CSV_QUOTE_INVALID','引號只能出現在欄位起始處，或以雙引號跳脫。',len(row)+1,row_number)
                state='quoted'
            else:
                append=True
                state='unquoted'
            if append:
                size+=len(char.encode('utf-8'))
                if size>MAX_FIELD_BYTES:
                    reject('CSV_FIELD_EXCEEDED','CSV 單欄超過 1 MiB。',len(row)+1,row_number)
                field.append(char)
    if skip_lf:
        reject('CSV_NEWLINE_INVALID','CSV 換行必須為 LF 或 CRLF。',None,row_number)
    if state=='quoted':
        reject('CSV_QUOTE_INVALID','CSV 引號未結束。',len(row)+1,row_number)
    if touched:
        row.append(''.join(field))
        if len(row)>MAX_COLUMNS:
            reject('CSV_COLUMNS_EXCEEDED','CSV 超過 1024 欄。',None,row_number)
        yield row


def inspect_csv(stream, fields, preview_limit=20):
    names=[field.name for field in fields]
    if not names or len(names)>MAX_COLUMNS or len(set(names))!=len(names):
        reject('SOURCE_CONTRACT_INVALID','欄位需為 1–1024 個且名稱不可重複。',None)
    if not 0<=preview_limit<=100:
        raise ValueError('preview_limit must be 0..100')
    decoder=codecs.getincrementaldecoder('utf-8')('strict')
    hasher=hashlib.sha256()
    stats={'bytes':0,'bom':False}

    def chunks():
        first=True
        try:
            while raw:=stream.read(65536):
                stats['bytes']+=len(raw)
                if stats['bytes']>MAX_BYTES:
                    raise DomainError(413,'SOURCE_TOO_LARGE','CSV 檔案超過 500,000,000 bytes。')
                hasher.update(raw)
                text=decoder.decode(raw)
                if first and text:
                    first=False
                    if text.startswith('\ufeff'):
                        text=text[1:]; stats['bom']=True
                yield text
            yield decoder.decode(b'',final=True)
        except UnicodeDecodeError:
            reject('CSV_ENCODING_INVALID','CSV 必須使用合法 UTF-8。',None)

    rows=iter(records(chunks()))
    header=next(rows,None)
    if header!=names:
        actual = header if header is not None else []
        position = next((index for index, (found, expected) in enumerate(zip(actual, names), start=1) if found != expected), min(len(actual), len(names)) + 1)
        reject('CSV_HEADER_MISMATCH','CSV 欄名、欄數及順序必須與來源契約一致。',position,1)
    count=0
    preview=Preview(); inference=Inference(names)
    for row in rows:
        count+=1
        if len(row)!=len(fields):
            reject('CSV_ROW_WIDTH','資料列欄數與契約不一致。',min(len(row),len(fields))+1,count+1)
        inference.observe(row)
        typed=[parse_cell(value,field,count+1) for value,field in zip(row,fields,strict=True)]
        if len(preview)<preview_limit:
            preview.append(dict(zip(names,typed,strict=True)))
    return {'format':'CSV','digest':hasher.hexdigest(),**stats,'row_count':count,'preview':preview,
            'type_suggestions':inference.snapshot(),
            'preview_truncated':len(preview)<count}
