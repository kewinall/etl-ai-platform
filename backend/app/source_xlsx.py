"""Read-only XLSX contract inspection with exact XML numeric lexical values.

No spreadsheet engine, formula evaluation, extraction, or network access.
Shared strings use a per-parse SQLite scratch index with a fixed disk ceiling.
"""
import hashlib
import posixpath
import re
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

from app.contracts import DomainError
from app.source_inference import Inference
from app.source_preview import Preview
from app.source_types import parse_cell, reject
from app.source_xml import fragments, invalid

NS='http://schemas.openxmlformats.org/spreadsheetml/2006/main'
REL='http://schemas.openxmlformats.org/package/2006/relationships'
DOCREL='http://schemas.openxmlformats.org/officeDocument/2006/relationships'
CT='http://schemas.openxmlformats.org/package/2006/content-types'
MAX_BYTES=100_000_000
MAX_EXPANDED=2*1024**3
MAX_ENTRIES=10_000
MAX_RATIO=100
MAX_CELLS=2_000_000
MAX_ROWS=1_048_576
MAX_COLS=16_384
MAIN_TYPE='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml'


def tag(name):
    return '{'+NS+'}'+name


def rel_path(part):
    return posixpath.join(posixpath.dirname(part),'_rels',posixpath.basename(part)+'.rels')


def resolve(part,target):
    target=unquote(target)
    uri=urlsplit(target)
    if uri.scheme or uri.netloc or uri.query or uri.fragment or '\\' in target:
        invalid('XLSX_EXTERNAL_LINK','Excel 不允許外部或不明關聯目標。')
    value=posixpath.normpath(target.lstrip('/') if target.startswith('/') else posixpath.join(posixpath.dirname(part),target))
    if value.startswith('../') or value in {'.','..'}:
        invalid('XLSX_PACKAGE_PATH','Excel 關聯目標超出套件範圍。')
    return value


def package_check(archive):
    entries=archive.infolist()
    if len(entries)>MAX_ENTRIES:
        invalid('XLSX_ZIP_LIMIT','Excel ZIP 項目數超過 10,000。')
    names=set()
    total=0
    for info in entries:
        name=info.filename
        if name in names or name.startswith('/') or '\\' in name or '..' in PurePosixPath(name).parts:
            invalid('XLSX_PACKAGE_PATH','Excel ZIP 含重複或不安全路徑。')
        names.add(name)
        if info.flag_bits & 1 or info.compress_type not in {zipfile.ZIP_STORED,zipfile.ZIP_DEFLATED}:
            invalid('XLSX_ZIP_UNSUPPORTED','Excel ZIP 加密或壓縮格式不支援。')
        if info.file_size>MAX_EXPANDED or info.file_size>MAX_RATIO*max(info.compress_size,1):
            invalid('XLSX_ZIP_LIMIT','Excel ZIP 展開大小或壓縮比超過限制。')
        total+=info.file_size
        if total>MAX_EXPANDED:
            invalid('XLSX_ZIP_LIMIT','Excel ZIP 累積展開超過 2 GiB。')
        lower=name.lower()
        if lower.endswith('vbaproject.bin') or '/externallinks/' in lower or '/embeddings/' in lower or '/activex/' in lower:
            invalid('XLSX_UNSAFE_CONTENT','Excel 不允許巨集、嵌入物件或外部連結。')
    # Read each member to EOF: CRC/inflate validation also covers unused parts.
    actual=0
    for info in entries:
        with archive.open(info) as stream:
            while chunk:=stream.read(65536):
                actual+=len(chunk)
                if actual>MAX_EXPANDED:
                    invalid('XLSX_ZIP_LIMIT','Excel ZIP 實際展開超過限制。')
    if actual!=total:
        invalid('XLSX_ZIP_INVALID','Excel ZIP 展開長度不一致。')
    for name in names:
        if name.endswith('.rels'):
            with archive.open(name) as stream:
                for relation in fragments(stream,'{'+REL+'}Relationships',['{'+REL+'}Relationship']):
                    if relation.get('TargetMode','Internal')!='Internal':
                        invalid('XLSX_EXTERNAL_LINK','Excel 不允許外部關聯。')
                    uri=urlsplit(unquote(relation.get('Target','')))
                    if uri.scheme or uri.netloc:
                        invalid('XLSX_EXTERNAL_LINK','Excel 不允許外部關聯目標。')
                    if any(x in relation.get('Type','').lower() for x in ('externallink','vbaproject','oleobject')):
                        invalid('XLSX_UNSAFE_CONTENT','Excel 不允許巨集或外部物件。')
    with archive.open('[Content_Types].xml') as stream:
        types=list(fragments(stream,'{'+CT+'}Types',['{'+CT+'}Override','{'+CT+'}Default']))
    if any('macro' in x.get('ContentType','').lower() for x in types):
        invalid('XLSX_UNSAFE_CONTENT','Excel 不允許巨集內容。')
    return names,types


def relationships(archive,part):
    path=rel_path(part) if part else '_rels/.rels'
    with archive.open(path) as stream:
        rows=list(fragments(stream,'{'+REL+'}Relationships',['{'+REL+'}Relationship']))
    result={}
    for row in rows:
        identifier=row.get('Id')
        if not identifier or identifier in result or not row.get('Target'):
            invalid('XLSX_RELATION_INVALID','Excel 關聯識別不完整或重複。')
        result[identifier]=(row.get('Type'),resolve(part,row.get('Target')))
    return result


def workbook(archive,names,types,sheet_name):
    roots=[target for kind,target in relationships(archive,'').values() if kind==DOCREL+'/officeDocument']
    if len(roots)!=1:
        invalid('XLSX_WORKBOOK_INVALID','Excel 必須有一個 workbook。')
    book=roots[0]
    if not any(x.get('PartName')=='/'+book and x.get('ContentType')==MAIN_TYPE for x in types):
        invalid('XLSX_WORKBOOK_INVALID','檔案不是支援的 XLSX workbook。')
    with archive.open(book) as stream:
        sheets=list(fragments(stream,tag('workbook'),[tag('sheet')],
                              [tag('externalReference')]))
    if not sheets or any(not s.get('name') for s in sheets) or len({s.get('name') for s in sheets})!=len(sheets):
        invalid('XLSX_SHEET_INVALID','Excel 工作表名稱缺失或重複。')
    if sheet_name is None:
        if len(sheets)!=1:
            invalid('XLSX_SHEET_REQUIRED','請明確選擇一個來源工作表。')
        sheet_name=sheets[0].get('name')
    selected=[s for s in sheets if s.get('name')==sheet_name]
    if len(selected)!=1:
        invalid('XLSX_SHEET_NOT_FOUND','找不到指定工作表。')
    rels=relationships(archive,book)
    identifier=selected[0].get('{'+DOCREL+'}id')
    if identifier not in rels or rels[identifier][0]!=DOCREL+'/worksheet':
        invalid('XLSX_SHEET_INVALID','指定工作表的關聯無效。')
    sheet=rels[identifier][1]
    shared=[target for kind,target in rels.values() if kind==DOCREL+'/sharedStrings']
    if sheet not in names or len(shared)>1 or any(x not in names for x in shared):
        invalid('XLSX_PART_MISSING','Excel 工作表或 shared strings 缺失。')
    return sheet_name,sheet,shared[0] if shared else None


def string_text(element):
    # Phonetic annotations (rPh) are not part of the cell's displayed value.
    parts=[]
    for child in element:
        if child.tag==tag('t'):
            parts.append(child.text or '')
        elif child.tag==tag('r'):
            parts.extend(t.text or '' for t in child if t.tag==tag('t'))
    value=re.sub(r'_x([0-9A-Fa-f]{4})_',lambda m:chr(int(m[1],16)),''.join(parts))
    try:
        return value.encode('utf-16-le','surrogatepass').decode('utf-16-le')
    except UnicodeError:
        invalid('XLSX_STRING_INVALID','Excel 字串包含不完整的 Unicode surrogate。')


def shared_index(archive,part,db):
    db.execute('PRAGMA page_size=4096')
    db.execute('PRAGMA max_page_count=2080768')  # Reserve 64 MiB for configuration/results within 8 GiB.
    db.execute('PRAGMA cache_size=-4096')
    db.execute('PRAGMA journal_mode=OFF')
    db.execute('CREATE TABLE strings(id INTEGER PRIMARY KEY,value TEXT NOT NULL)')
    count=0
    if part:
        with archive.open(part) as stream:
            for element in fragments(stream,tag('sst'),[tag('si')]):
                db.execute('INSERT INTO strings VALUES (?,?)',(count,string_text(element)))
                count+=1
        db.commit()
    return count


def cell_value(cell,db,field,row):
    if cell.find(tag('f')) is not None:
        reject('XLSX_FORMULA','Excel 公式不能作為來源值。',field.name,row)
    kind=cell.get('t','n')
    values=cell.findall(tag('v'))
    if len(values)>1:
        reject('XLSX_CELL_INVALID','儲存格包含重複值。',field.name,row)
    raw=values[0].text if values else None
    if kind=='inlineStr':
        items=cell.findall(tag('is'))
        if len(items)!=1 or values:
            reject('XLSX_CELL_INVALID','inline string 結構無效。',field.name,row)
        return string_text(items[0])
    if kind=='s':
        if raw is None or not re.fullmatch(r'[0-9]{1,10}',raw):
            reject('XLSX_SHARED_STRING','shared string 索引無效。',field.name,row)
        found=db.execute('SELECT value FROM strings WHERE id=?',(int(raw),)).fetchone()
        if found is None:
            reject('XLSX_SHARED_STRING','shared string 索引不存在。',field.name,row)
        return found[0]
    if kind=='b':
        if raw not in {'0','1'}:
            reject('XLSX_BOOLEAN','Excel boolean 儲存值無效。',field.name,row)
        return 'true' if raw=='1' else 'false'
    if kind=='d':
        return raw  # ISO lexical value; field contract still checks date/time.
    if kind!='n':
        reject('XLSX_CELL_TYPE','儲存格型別不支援；日期與精確值請使用文字。',field.name,row)
    if raw is not None:
        if field.type in {'DATE','DATETIME'}:
            reject('XLSX_DATE_SERIAL','日期請使用明確文字，不能使用 Excel serial。',field.name,row)
        if not re.fullmatch(r'[+-]?[0-9]+(?:\.[0-9]+)?',raw):
            reject('XLSX_NUMBER_LEXICAL','Excel 數值請使用非科學記號的十進位表示。',field.name,row)
        digits=raw.lstrip('+-').replace('.','').lstrip('0')
        if len(digits)>15:
            reject('XLSX_NUMERIC_PRECISION','超過 15 位有效數字請使用文字來源。',field.name,row)
    return raw


def column_index(reference,row):
    match=re.fullmatch(r'([A-Z]{1,3})([1-9][0-9]{0,6})',reference or '')
    if not match or int(match[2])!=row:
        reject('XLSX_CELL_REFERENCE','Excel 儲存格定位無效。',None,row)
    column=0
    for char in match[1]:
        column=column*26+ord(char)-64
    if column>MAX_COLS:
        reject('XLSX_CELL_REFERENCE','Excel 欄位超出範圍。',None,row)
    return column


def inspect_xlsx(stream,fields,*,sheet_name=None,header_row=1,last_row=None,preview_limit=20):
    if sheet_name is not None and (
        not sheet_name.strip()
        or len(sheet_name) > 31
        or any(char in sheet_name for char in '[]:*?/\\')
    ):
        reject('XLSX_SHEET_INVALID', 'Excel 工作表名稱不得為空白、超過 31 字或含有禁用符號。', None)
    names=[f.name for f in fields]
    if not names or len(names)>MAX_COLS or len(set(names))!=len(names):
        reject('SOURCE_CONTRACT_INVALID','來源欄位缺失、重複或超過 Excel 範圍。',None)
    if type(header_row) is not int or not 1<=header_row<=MAX_ROWS or not 0<=preview_limit<=100:
        reject('XLSX_RANGE_INVALID','標題列或預覽範圍無效。',None)
    if last_row is not None and (type(last_row) is not int or not header_row<=last_row<=MAX_ROWS):
        reject('XLSX_RANGE_INVALID','明確資料終列無效。',None)
    stream.seek(0)
    size=0; hasher=hashlib.sha256()
    while chunk:=stream.read(65536):
        size+=len(chunk); hasher.update(chunk)
        if size>MAX_BYTES:
            raise DomainError(413,'SOURCE_TOO_LARGE','XLSX 超過 100,000,000 bytes。')
    stream.seek(0)
    try:
        with zipfile.ZipFile(stream) as archive, tempfile.TemporaryDirectory(prefix='etl-ai-xlsx-') as temp:
            parts,types=package_check(archive)
            sheet_name,sheet,shared=workbook(archive,parts,types,sheet_name)
            with closing(sqlite3.connect(str(Path(temp)/'strings.sqlite'))) as db:
                shared_count=shared_index(archive,shared,db)
                result=inspect_sheet(archive,sheet,db,fields,header_row,last_row,preview_limit)
            return {'format':'XLSX','bytes':size,'digest':hasher.hexdigest(),'sheet':sheet_name,
                    'header_row':header_row,'shared_strings':shared_count,**result}
    except (zipfile.BadZipFile,KeyError,RuntimeError,EOFError):
        invalid('XLSX_PACKAGE_INVALID','Excel ZIP／關聯結構缺失或損壞。')
    except sqlite3.DatabaseError:
        invalid('XLSX_SCRATCH_LIMIT','Excel shared strings 暫存索引無法完成。')


def inspect_sheet(archive,sheet,db,fields,header_row,last_row,preview_limit):
    from app.source_types import SourceField
    names=[f.name for f in fields]
    previous=0; range_previous=header_row; count=0; header_seen=False; preview=Preview(); numeric_cells=0
    inference=Inference(names)
    first_merge=None
    def add(values,row):
        nonlocal count
        inference.observe(values)
        typed=[parse_cell(value,field,row) for value,field in zip(values,fields,strict=True)]
        count+=1
        if len(preview)<preview_limit:
            preview.append(dict(zip(names,typed,strict=True)))
    def blanks(first,last):
        if last>=first and (last-header_row+1)*len(fields)>MAX_CELLS:
            reject('XLSX_RECTANGLE_LIMIT','資料矩形超過 2,000,000 cells。',None,last)
        for number in range(first,last+1):
            add([None]*len(fields),number)
    with archive.open(sheet) as stream:
        for element in fragments(stream,tag('worksheet'),[tag('row'),tag('mergeCell')],
                                  [tag('f'),tag('externalLink'),tag('oleObject')]):
            if element.tag==tag('mergeCell'):
                bounds=element.get('ref','').split(':')
                if len(bounds)!=2:
                    reject('XLSX_MERGE_INVALID','合併儲存格範圍無效。',None)
                rows=[]; cols=[]
                for bound in bounds:
                    match=re.fullmatch(r'[A-Z]{1,3}([1-9][0-9]{0,6})',bound)
                    if not match:
                        reject('XLSX_MERGE_INVALID','合併儲存格範圍無效。',None)
                    number=int(match[1]); rows.append(number); cols.append(column_index(bound,number))
                if rows[0]>rows[1] or cols[0]>cols[1] or rows[1]>MAX_ROWS:
                    reject('XLSX_MERGE_INVALID','合併儲存格範圍無效。',None)
                if rows[1]>=header_row and cols[0]<=len(fields):
                    start=max(header_row,rows[0])
                    first_merge=min(first_merge,start) if first_merge is not None else start
                continue
            text=element.get('r',str(previous+1))
            if not re.fullmatch(r'[1-9][0-9]{0,6}',text):
                reject('XLSX_ROW_INVALID','Excel 列定位缺失或無效。',None)
            row=int(text)
            if row<=previous or row>MAX_ROWS:
                reject('XLSX_ROW_INVALID','Excel 列定位重複、倒序或超出範圍。',None,row)
            in_range=row>=header_row and (last_row is None or row<=last_row)
            cells={}; col_previous=0
            for cell in element:
                if cell.tag!=tag('c'):
                    reject('XLSX_ROW_INVALID','Excel 資料列含不支援的元素。',None,row)
                column=column_index(cell.get('r'),row) if cell.get('r') is not None else col_previous+1
                if column<=col_previous:
                    reject('XLSX_CELL_REFERENCE','Excel 儲存格重複或倒序。',None,row)
                col_previous=column
                if not in_range:
                    continue
                if in_range and column>len(fields):
                    reject('XLSX_ROW_WIDTH','Excel 資料欄數超過契約。',None,row)
                field=fields[column-1] if in_range and row!=header_row else SourceField('header','STRING')
                value=cell_value(cell,db,field,row)
                if in_range:
                    cells[column]=value
                    numeric_cells+=cell.get('t','n')=='n' and value is not None
            if row==header_row:
                if [cells.get(i+1) for i in range(len(fields))]!=names:
                    reject('XLSX_HEADER_MISMATCH','Excel 欄名及順序必須與來源契約一致。',None,row)
                header_seen=True
            elif in_range:
                if not header_seen:
                    reject('XLSX_HEADER_MISSING','Excel 指定標題列不存在。',None,header_row)
                blanks(range_previous+1,row-1)
                if (row-header_row+1)*len(fields)>MAX_CELLS:
                    reject('XLSX_RECTANGLE_LIMIT','資料矩形超過 2,000,000 cells。',None,row)
                add([cells.get(i+1) for i in range(len(fields))],row)
                range_previous=row
            previous=row
    if not header_seen:
        reject('XLSX_HEADER_MISSING','Excel 指定標題列不存在。',None,header_row)
    if last_row is not None:
        blanks(range_previous+1,last_row)
    if first_merge is not None and first_merge<=(last_row if last_row is not None else previous):
        reject('XLSX_MERGED_DATA','來源資料矩形內不允許合併儲存格。',None,first_merge)
    return {'row_count':count,'preview':preview,'preview_truncated':len(preview)<count,'numeric_cells':numeric_cells,
            'type_suggestions':inference.snapshot(),
            'range_end':last_row if last_row is not None else previous}
