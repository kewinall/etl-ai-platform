"""Small synthetic OOXML fixture for real browser upload acceptance."""
import sys
import zipfile
from pathlib import Path

NS = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
REL = 'http://schemas.openxmlformats.org/package/2006/relationships'
DOC = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
CT = 'http://schemas.openxmlformats.org/package/2006/content-types'
parts = {
    '[Content_Types].xml': f'<Types xmlns="{CT}"><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/></Types>',
    '_rels/.rels': f'<Relationships xmlns="{REL}"><Relationship Id="book" Type="{DOC}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
    'xl/workbook.xml': f'<workbook xmlns="{NS}" xmlns:r="{DOC}"><sheets><sheet name="Data" sheetId="1" r:id="s1"/></sheets></workbook>',
    'xl/_rels/workbook.xml.rels': f'<Relationships xmlns="{REL}"><Relationship Id="s1" Type="{DOC}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>',
}
rows = []
for number, values in enumerate([('region', 'customer_id'), ('北區', '1'), ('南區', '9223372036854775807')], 1):
    cells = ''.join(f'<c r="{column}{number}" t="inlineStr"><is><t>{value}</t></is></c>' for column, value in zip('AB', values, strict=True))
    rows.append(f'<row r="{number}">{cells}</row>')
parts['xl/worksheets/sheet1.xml'] = f'<worksheet xmlns="{NS}"><dimension ref="A1:B3"/><sheetData>{"".join(rows)}</sheetData></worksheet>'
with zipfile.ZipFile(Path(sys.argv[1]) / 'customers.xlsx', 'w') as archive:
    for name, content in parts.items():
        archive.writestr(name, content)
