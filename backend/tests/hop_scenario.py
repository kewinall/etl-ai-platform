"""Synthetic four-column source contract matching the pinned P0 fixtures."""
from uuid import uuid4


def scenario(fmt='CSV'):
    source_id, revision_id = str(uuid4()), str(uuid4())
    fields = [
        {'name': 'row_id', 'type': 'STRING', 'nullable': False},
        {'name': 'region', 'type': 'STRING', 'nullable': False},
        {'name': 'customer_id', 'type': 'STRING'},
        {'name': 'status', 'type': 'STRING', 'nullable': False},
    ]
    contract = {'name': 'synthetic_customers', 'data_nature': 'synthetic',
                'format': fmt, 'fields': fields}
    if fmt == 'XLSX':
        contract['sheet_name'] = 'Data'
    design = {
        'requirements': [{'id': 'R1', 'text': '選取地區與客戶代碼',
                          'acceptance': '保留五筆來源列與空值'}],
        'sources': [{'id': 'customers', 'source_id': source_id,
                     'contract_revision_id': revision_id}],
        'rules': [{'id': 'selected', 'op': 'SELECT', 'input': 'customers',
                   'requirement_ids': ['R1'],
                   'columns': [{'source': 'region', 'target': 'area'},
                               {'source': 'customer_id', 'target': 'customer_id'}]}],
        'output': 'selected',
        'target': {'connection_ref': 'trial', 'schema_name': 'synthetic',
                   'table_name': 'selected_customers',
                   'fields': [{'name': 'area', 'type': 'STRING', 'nullable': False},
                              {'name': 'customer_id', 'type': 'STRING'}]},
    }
    return design, {source_id: {'revision_id': revision_id, 'contract': contract}}


def semantics_scenario():
    source_id, revision_id = str(uuid4()), str(uuid4())
    fields = [{'name': 'row_id', 'type': 'STRING', 'nullable': False},
              {'name': 'value', 'type': 'STRING'}]
    contract = {'name': 'synthetic_semantics', 'data_nature': 'synthetic',
                'format': 'CSV', 'fields': fields}
    design = {
        'requirements': [{'id': 'R1', 'text': '驗證文字及空值語意',
                          'acceptance': 'NULL、空字串、字面值與 Unicode 不混淆'}],
        'sources': [{'id': 'semantics', 'source_id': source_id,
                     'contract_revision_id': revision_id}],
        'rules': [{'id': 'selected', 'op': 'SELECT', 'input': 'semantics',
                   'requirement_ids': ['R1'],
                   'columns': [{'source': 'row_id', 'target': 'id'},
                               {'source': 'value', 'target': 'text'}]}],
        'output': 'selected',
        'target': {'connection_ref': 'trial', 'schema_name': 'synthetic',
                   'table_name': 'semantics_probe',
                   'fields': [{'name': 'id', 'type': 'STRING', 'nullable': False},
                              {'name': 'text', 'type': 'STRING'}]},
    }
    return design, {source_id: {'revision_id': revision_id, 'contract': contract}}
