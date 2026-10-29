"""Discover a file's source structure without creating an effective contract.

The existing strict parser still validates every row. Returned data contains
column names and bounded type suggestions, never sample cell values.
"""
import codecs
import hashlib
import re
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path

from app.contracts import DomainError
from app.source_csv import inspect_csv, records
from app.source_types import SourceField, reject
from app.source_xlsx import MAX_BYTES as XLSX_MAX_BYTES
from app.source_xlsx import (
    MAX_COLS,
    MAX_ROWS,
    cell_value,
    column_index,
    inspect_sheet,
    package_check,
    shared_index,
    tag,
    workbook,
)
from app.source_xml import fragments, invalid


def check_names(names,limit):
    if not names or len(names)>limit:
        reject('SOURCE_HEADER_INVALID','來源標題列欄數不正確。',None,1)
    seen=set()
    for position,name in enumerate(names,1):
        if not isinstance(name,str) or not name.strip() or len(name)>200 or '\x00' in name:
            reject('SOURCE_HEADER_INVALID','來源欄名不可空白、過長或包含 NUL。',position,1)
        if name in seen:
            reject('SOURCE_HEADER_DUPLICATE','來源欄名重複。',position,1)
        seen.add(name)
    return [SourceField(name,'STRING') for name in names]


def csv_header(stream):
    decoder=codecs.getincrementaldecoder('utf-8')('strict')
    def chunks():
        first=True
        try:
            while raw:=stream.read(65536):
                text=decoder.decode(raw)
                if first and text:
                    first=False
                    text = text.removeprefix('\ufeff')
                yield text
            yield decoder.decode(b'',final=True)
        except UnicodeDecodeError:
            reject('CSV_ENCODING_INVALID','CSV 必須使用合法 UTF-8。',None)
    return next(iter(records(chunks())),None)


def discover_csv(stream):
    stream.seek(0)
    fields=check_names(csv_header(stream),1024)
    stream.seek(0)
    result=inspect_csv(stream,fields,preview_limit=0)
    return {key:value for key,value in result.items() if key!='preview'} | {
        'columns':[field.name for field in fields],
        'contract_effect':'NONE_UNTIL_HUMAN_SAVE',
        'sample_policy':'NO_VALUES_IN_DISCOVERY'}


def xlsx_header(archive,sheet,db,header_row):
    with archive.open(sheet) as stream:
        for row in fragments(stream,tag('worksheet'),[tag('row')],[tag('f'),tag('externalLink'),tag('oleObject')]):
            number=row.get('r')
            if not number or not re.fullmatch(r'[1-9][0-9]{0,6}',number):
                reject('XLSX_ROW_INVALID','Excel 標題列定位無效。',None)
            number=int(number)
            if number>header_row:
                break
            if number!=header_row:
                continue
            cells={}; previous=0
            for cell in row:
                if cell.tag!=tag('c'):
                    reject('XLSX_ROW_INVALID','Excel 標題列含不支援的元素。',None,number)
                column=column_index(cell.get('r'),number) if cell.get('r') is not None else previous+1
                if column<=previous:
                    reject('XLSX_CELL_REFERENCE','Excel 標題欄位重複或倒序。',None,number)
                previous=column
                cells[column]=cell_value(cell,db,SourceField('header','STRING'),number)
            return [cells.get(i) for i in range(1,previous+1)]
    reject('XLSX_HEADER_MISSING','Excel 指定標題列不存在。',None,header_row)


def discover_xlsx(stream,*,sheet_name=None,header_row=1):
    if type(header_row) is not int or not 1<=header_row<=MAX_ROWS:
        reject('XLSX_RANGE_INVALID','標題列範圍無效。',None)
    stream.seek(0)
    size=0; hasher=hashlib.sha256()
    while raw:=stream.read(65536):
        size+=len(raw)
        if size>XLSX_MAX_BYTES:
            raise DomainError(413,'SOURCE_TOO_LARGE','XLSX 超過 100,000,000 bytes。')
        hasher.update(raw)
    stream.seek(0)
    try:
        with zipfile.ZipFile(stream) as archive, tempfile.TemporaryDirectory(prefix='etl-ai-discover-') as temp:
            parts,types=package_check(archive)
            selected,sheet,shared=workbook(archive,parts,types,sheet_name)
            with closing(sqlite3.connect(str(Path(temp)/'strings.sqlite'))) as db:
                shared_count=shared_index(archive,shared,db)
                fields=check_names(xlsx_header(archive,sheet,db,header_row),MAX_COLS)
                result=inspect_sheet(archive,sheet,db,fields,header_row,None,0)
            return {'format':'XLSX','bytes':size,'digest':hasher.hexdigest(),'sheet':selected,
                    'header_row':header_row,'shared_strings':shared_count,
                    'columns':[field.name for field in fields],
                    'row_count':result['row_count'],'range_end':result['range_end'],
                    'numeric_cells':result['numeric_cells'],
                    'type_suggestions':result['type_suggestions'],
                    'contract_effect':'NONE_UNTIL_HUMAN_SAVE',
                    'sample_policy':'NO_VALUES_IN_DISCOVERY'}
    except (zipfile.BadZipFile,KeyError,RuntimeError,EOFError):
        invalid('XLSX_PACKAGE_INVALID','Excel ZIP／關聯結構缺失或損壞。')
    except sqlite3.DatabaseError:
        invalid('XLSX_SCRATCH_LIMIT','Excel shared strings 暫存索引無法完成。')


def discover(stream,format,*,sheet_name=None,header_row=1):
    if format=='CSV':
        if sheet_name is not None or header_row!=1:
            reject('CSV_RANGE_INVALID','CSV 只允許第一列作為標題。',None)
        return discover_csv(stream)
    if format=='XLSX':
        return discover_xlsx(stream,sheet_name=sheet_name,header_row=header_row)
    raise DomainError(422,'SOURCE_FORMAT_INVALID','只支援 CSV 或 XLSX。')
