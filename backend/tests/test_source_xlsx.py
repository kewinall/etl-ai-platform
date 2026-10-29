import hashlib
import io
import zipfile
from xml.sax.saxutils import escape

import pytest
from app.contracts import DomainError
from app.source_types import SourceField
from app.source_xlsx import CT, DOCREL, MAIN_TYPE, NS, REL, inspect_xlsx
from app.source_xml import fragments


def cell(ref,value,kind='inlineStr'):
    body='<is><t>'+escape(value)+'</t></is>' if kind=='inlineStr' else '<v>'+escape(value)+'</v>'
    return f'<c r="{ref}" t="{kind}">{body}</c>'


def row(number,*cells):
    return f'<row r="{number}">'+''.join(cells)+'</row>'


def xlsx(rows,*,shared=None,after='',before='',extra=None,sheets=('Data',),compression=zipfile.ZIP_STORED):
    # Minimal standards-shaped OOXML fixture; intentionally no dimension.
    parts={
        '[Content_Types].xml':f'<Types xmlns="{CT}"><Override PartName="/xl/workbook.xml" ContentType="{MAIN_TYPE}"/></Types>',
        '_rels/.rels':f'<Relationships xmlns="{REL}"><Relationship Id="book" Type="{DOCREL}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        'xl/workbook.xml':f'<workbook xmlns="{NS}" xmlns:r="{DOCREL}"><sheets>'+''.join(f'<sheet name="{name}" sheetId="{i}" r:id="sheet{i}"/>' for i,name in enumerate(sheets,1))+'</sheets></workbook>',
        'xl/_rels/workbook.xml.rels':f'<Relationships xmlns="{REL}">'+''.join(f'<Relationship Id="sheet{i}" Type="{DOCREL}/worksheet" Target="worksheets/sheet{i}.xml"/>' for i in range(1,len(sheets)+1))+(f'<Relationship Id="strings" Type="{DOCREL}/sharedStrings" Target="sharedStrings.xml"/>' if shared is not None else '')+'</Relationships>',
    }
    for i in range(1,len(sheets)+1):
        parts[f'xl/worksheets/sheet{i}.xml']=f'<worksheet xmlns="{NS}">'+before+'<sheetData>'+rows+'</sheetData>'+after+'</worksheet>'
    if shared is not None:
        parts['xl/sharedStrings.xml']=f'<sst xmlns="{NS}">'+shared+'</sst>'
    parts.update(extra or {})
    result=io.BytesIO()
    with zipfile.ZipFile(result,'w',compression=compression) as archive:
        for name,body in parts.items():
            archive.writestr(name,body)
    result.seek(0)
    return result


def test_exact_lexical_decimal_markers_and_missing_dimension():
    data=row(1,cell('A1','id'),cell('B1','amount'))+row(2,cell('A2','00123'),cell('B2','10.250','n'))
    data+=row(4,cell('A4','\\E'),cell('B4','123456789012345678901234567890123456.78'))
    raw=xlsx(data)
    result=inspect_xlsx(raw,[SourceField('id','STRING'),SourceField('amount','DECIMAL',precision=38,scale=2)])
    assert result['row_count']==3 and result['range_end']==4
    assert result['preview']==[{'id':'00123','amount':'10.25'},{'id':None,'amount':None},
                               {'id':'','amount':'123456789012345678901234567890123456.78'}]
    assert result['digest']==hashlib.sha256(raw.getvalue()).hexdigest()


def test_shared_strings_rich_text_and_explicit_empty_range():
    strings='<si><t>id</t></si><si><r><t>北</t></r><r><t>區</t></r><rPh><t>annotation</t></rPh></si>'
    data=row(1,cell('A1','0','s'))+row(2,cell('A2','1','s'))
    result=inspect_xlsx(xlsx(data,shared=strings),[SourceField('id','STRING')],last_row=4)
    assert result['preview']==[{'id':'北區'},{'id':None},{'id':None}]
    assert result['shared_strings']==2


def test_optional_coordinates_and_ooxml_escape_once():
    data=row(1,cell('A1','id'))+'<row><c t="inlineStr"><is><t>_x005F_x0041__xD83D__xDE00_</t></is></c></row>'
    result=inspect_xlsx(xlsx(data),[SourceField('id','STRING')])
    assert result['preview']==[{'id':'_x0041_😀'}]


def test_explicit_header_range_does_not_skip_missing_tail():
    data=row(1,cell('A1','title'))+row(3,cell('A3','id'))+row(4,cell('A4','001'))+row(9,cell('A9','outside'))
    raw=xlsx(data,after='<mergeCells><mergeCell ref="A1:B1"/></mergeCells>')
    result=inspect_xlsx(raw,[SourceField('id','STRING')],header_row=3,last_row=6)
    assert result['preview']==[{'id':'001'},{'id':None},{'id':None}]
    assert result['range_end']==6


def test_selected_single_sheet_and_header_only():
    raw=xlsx(row(1,cell('A1','id')),sheets=('Data','Other'))
    with pytest.raises(DomainError) as error:
        inspect_xlsx(raw,[SourceField('id','STRING')])
    assert error.value.code=='XLSX_SHEET_REQUIRED'
    result=inspect_xlsx(raw,[SourceField('id','STRING')],sheet_name='Other')
    assert result['row_count']==0 and result['sheet']=='Other'


@pytest.mark.parametrize('bad_cell',[
    '<c r="A2"><f>1+1</f><v>2</v></c>',cell('A2','1234567890123456','n'),
    cell('A2','1e2','n'),cell('A2','0','s'),cell('A2','error','e'),
    '<c r="A2"><v>1</v><v>2</v></c>',cell('B2','extra'),cell('A3','wrong-row'),
])
def test_formula_precision_cell_type_and_position_rejected(bad_cell):
    data=row(1,cell('A1','id'))+row(2,bad_cell)
    with pytest.raises(DomainError):
        inspect_xlsx(xlsx(data),[SourceField('id','STRING')])


def test_native_date_serial_never_guessed():
    with pytest.raises(DomainError) as error:
        inspect_xlsx(xlsx(row(1,cell('A1','day'))+row(2,cell('A2','45292','n'))),[SourceField('day','DATE')])
    assert error.value.code=='XLSX_DATE_SERIAL'


@pytest.mark.parametrize('data',[
    row(1,cell('A1','wrong')),row(1,cell('A1','id'),cell('B1','id')),
    row(1,cell('A1','id'))+row(2,cell('A2','x'),cell('A2','y')),
    row(1,cell('A1','id'))+row(3,cell('A3','x'))+row(2,cell('A2','y')),
])
def test_headers_duplicates_and_order(data):
    with pytest.raises(DomainError):
        inspect_xlsx(xlsx(data),[SourceField('id','STRING')])


def test_formula_beyond_preview_merge_and_false_dimension():
    data=row(1,cell('A1','id'))+row(2,cell('A2','x'))+row(3,cell('A3','y'))
    result=inspect_xlsx(xlsx(data,before='<dimension ref="A1:A1"/>'),[SourceField('id','STRING')],preview_limit=1)
    assert result['row_count']==2 and len(result['preview'])==1
    with pytest.raises(DomainError):
        inspect_xlsx(xlsx(data,after='<mergeCells><mergeCell ref="A2:A3"/></mergeCells>'),[SourceField('id','STRING')])
    data+=row(4,'<c r="A4"><f>NOW()</f><v>4</v></c>')
    with pytest.raises(DomainError):
        inspect_xlsx(xlsx(data),[SourceField('id','STRING')],preview_limit=1)


@pytest.mark.parametrize('extra',[
    {'xl/vbaProject.bin':b'macro'}, {'../escape':b'bad'}, {'/absolute':b'bad'},
    {'xl/worksheets/_rels/sheet1.xml.rels':f'<Relationships xmlns="{REL}"><Relationship Id="url" Type="hyperlink" Target="https://invalid.example" TargetMode="External"/></Relationships>'},
    {'xl/workbook.xml':'<!DOCTYPE x [<!ENTITY a "secret">]><x>&a;</x>'},
])
def test_package_security(extra):
    with pytest.raises(DomainError):
        inspect_xlsx(xlsx(row(1,cell('A1','id')),extra=extra),[SourceField('id','STRING')])


def test_utf16_dtd_and_deep_xml_rejected():
    data='<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE x [<!ENTITY a "x">]><x>&a;</x>'
    with pytest.raises(DomainError):
        list(fragments(io.BytesIO(data.encode('utf-16')),'x',['x']))
    with pytest.raises(DomainError):
        list(fragments(io.BytesIO(('<x>'*70+'</x>'*70).encode()),'x',['x']))


def test_archive_and_rectangle_limits(monkeypatch):
    import app.source_xlsx as module
    fields=[SourceField('id','STRING')]
    raw=xlsx(row(1,cell('A1','id'))+row(4,cell('A4','x')))
    monkeypatch.setattr(module,'MAX_CELLS',3)
    with pytest.raises(DomainError) as error:
        inspect_xlsx(raw,fields)
    assert error.value.code=='XLSX_RECTANGLE_LIMIT'
    bomb=xlsx(row(1,cell('A1','id')),extra={'large.txt':'x'*100_000},compression=zipfile.ZIP_DEFLATED)
    with pytest.raises(DomainError) as error:
        inspect_xlsx(bomb,fields)
    assert error.value.code=='XLSX_ZIP_LIMIT'
    monkeypatch.setattr(module,'MAX_ENTRIES',2)
    with pytest.raises(DomainError):
        inspect_xlsx(raw,fields)


def test_invalid_zip_and_missing_parts():
    with pytest.raises(DomainError):
        inspect_xlsx(io.BytesIO(b'not excel'),[SourceField('id','STRING')])
    raw=xlsx(row(1,cell('A1','id')),extra={'_rels/.rels':f'<Relationships xmlns="{REL}"/>'})
    with pytest.raises(DomainError):
        inspect_xlsx(raw,[SourceField('id','STRING')])
