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


def numeric_cast_scenario(rounding='HALF_UP'):
    """All-STRING source, with a real Hop INT64 and DECIMAL cast output."""
    source_id, revision_id = str(uuid4()), str(uuid4())
    fields = [{'name': 'row_id', 'type': 'STRING', 'nullable': False},
              {'name': 'amount', 'type': 'STRING'},
              {'name': 'n', 'type': 'STRING'}]
    contract = {'name': 'synthetic_numeric_cast', 'data_nature': 'synthetic',
                'format': 'CSV', 'fields': fields}
    target = [fields[0],
              {'name': 'amount', 'type': 'DECIMAL', 'precision': 38, 'scale': 2},
              {'name': 'n', 'type': 'INT64'}]
    design = {
        'requirements': [{'id': 'R1', 'text': '精確數值轉型',
                          'acceptance': '38 位小數、邊界整數、NULL、捨入及拒絕'}],
        'sources': [{'id': 'numbers', 'source_id': source_id,
                     'contract_revision_id': revision_id}],
        'rules': [{'id': 'selected', 'op': 'SELECT', 'input': 'numbers',
                   'requirement_ids': ['R1'],
                   'columns': [{'source': item['name'], 'target': item['name']}
                               for item in fields]},
                  {'id': 'casted', 'op': 'CAST', 'input': 'selected',
                   'requirement_ids': ['R1'],
                   'conversions': [{'field': target[1], 'rounding': rounding},
                                   {'field': target[2]}]}],
        'output': 'casted',
        'target': {'connection_ref': 'trial', 'schema_name': 'synthetic',
                   'table_name': 'cast_probe', 'fields': target},
    }
    return design, {source_id: {'revision_id': revision_id, 'contract': contract}}


def typed_source_scenario(fmt='CSV', timezone='Asia/Taipei'):
    """All six source contract types, with SELECT rename after boundary parse."""
    source_id, revision_id = str(uuid4()), str(uuid4())
    fields = [
        {'name': 'row_id', 'type': 'STRING', 'nullable': False},
        {'name': 'n', 'type': 'INT64'},
        {'name': 'amount', 'type': 'DECIMAL', 'precision': 38, 'scale': 2},
        {'name': 'flag', 'type': 'BOOLEAN'},
        {'name': 'day', 'type': 'DATE', 'format': 'YYYY-MM-DD'},
        {'name': 'at', 'type': 'DATETIME', 'format': 'ISO8601', 'timezone': timezone},
        {'name': 'note', 'type': 'STRING', 'length': 2, 'byte_length': 6},
    ]
    contract = {'name': 'synthetic_typed_source', 'data_nature': 'synthetic',
                'format': fmt, 'fields': fields}
    if fmt == 'XLSX':
        contract['sheet_name'] = 'Data'
    targets = ['row_id', 'n', 'amount', 'flag', 'day', 'event_time', 'memo']
    output_fields = [{**field, 'name': name} for field, name in zip(fields, targets, strict=True)]
    design = {
        'requirements': [{'id': 'R1', 'text': '驗證六型別來源',
                          'acceptance': '精確數值、布林、日期、DST、標記與拒絕'}],
        'sources': [{'id': 'typed', 'source_id': source_id,
                     'contract_revision_id': revision_id}],
        'rules': [{'id': 'selected', 'op': 'SELECT', 'input': 'typed',
                   'requirement_ids': ['R1'],
                   'columns': [{'source': field['name'], 'target': name}
                               for field, name in zip(fields, targets, strict=True)]}],
        'output': 'selected',
        'target': {'connection_ref': 'trial', 'schema_name': 'synthetic',
                   'table_name': 'typed_source_probe', 'fields': output_fields},
    }
    return design, {source_id: {'revision_id': revision_id, 'contract': contract}}


def temporal_cast_scenario(timezone='Asia/Taipei', required=False):
    """Bounded P3 BOOLEAN/DATE/DATETIME CAST with typed source inputs."""
    source_id, revision_id = str(uuid4()), str(uuid4())
    fields = [
        {'name': 'row_id', 'type': 'STRING', 'nullable': False},
        {'name': 'bool_text', 'type': 'STRING'},
        {'name': 'date_text', 'type': 'STRING'},
        {'name': 'dt_text', 'type': 'STRING'},
        {'name': 'date_val', 'type': 'DATE', 'format': 'YYYY-MM-DD'},
        {'name': 'dt_val', 'type': 'DATETIME', 'format': 'ISO8601', 'timezone': 'America/New_York'},
        {'name': 'dt_shift', 'type': 'DATETIME', 'format': 'ISO8601', 'timezone': 'America/New_York'},
        {'name': 'flag', 'type': 'BOOLEAN'},
    ]
    converted = [
        {**fields[1], 'type': 'BOOLEAN', 'nullable': not required},
        {**fields[2], 'type': 'DATE', 'format': 'YYYY-MM-DD'},
        {**fields[3], 'type': 'DATETIME', 'format': 'ISO8601', 'timezone': timezone},
        {**fields[4], 'type': 'DATETIME', 'format': 'ISO8601', 'timezone': 'Asia/Taipei'},
        {**fields[5], 'type': 'DATE', 'format': 'YYYY-MM-DD', 'timezone': None},
        {**fields[6], 'timezone': 'Asia/Taipei'},
        {**fields[7], 'type': 'STRING'},
    ]
    conversions = [{'field': {k: v for k, v in field.items() if v is not None}}
                   for field in converted]
    target = [fields[0]] + [item['field'] for item in conversions]
    design = {
        'requirements': [{'id': 'R1', 'text': '驗證布林與日期 CAST',
                          'acceptance': '精確時區、DST、NULL 及非法值拒絕'}],
        'sources': [{'id': 'typed', 'source_id': source_id,
                     'contract_revision_id': revision_id}],
        'rules': [{'id': 'selected', 'op': 'SELECT', 'input': 'typed',
                   'requirement_ids': ['R1'],
                   'columns': [{'source': field['name'], 'target': field['name']}
                               for field in fields]},
                  {'id': 'casted', 'op': 'CAST', 'input': 'selected',
                   'requirement_ids': ['R1'], 'conversions': conversions}],
        'output': 'casted',
        'target': {'connection_ref': 'trial', 'schema_name': 'synthetic',
                   'table_name': 'temporal_cast_probe', 'fields': target},
    }
    contract = {'name': 'synthetic_temporal_cast', 'data_nature': 'synthetic',
                'format': 'CSV', 'fields': fields}
    return design, {source_id: {'revision_id': revision_id, 'contract': contract}}


def typed_filter_scenario(predicates, fmt='CSV'):
    raw, contracts = typed_source_scenario(fmt)
    raw['rules'].append({'id': 'filtered', 'op': 'FILTER', 'input': 'selected',
                         'requirement_ids': ['R1'], 'predicates': predicates})
    raw['output'] = 'filtered'
    return raw, contracts


def typed_sort_scenario(order):
    raw, contracts = typed_source_scenario(timezone='America/New_York')
    raw['rules'].append({'id': 'sorted', 'op': 'SORT', 'input': 'selected',
                         'requirement_ids': ['R1'], 'order': order})
    raw['output'] = 'sorted'
    return raw, contracts


def cast_matrix_scenario(rounding='HALF_UP', string_datetime_zone='Asia/Taipei', required=False):
    """Every meaningful P2 CAST source/target type pair in one fixed design."""
    source_id, revision_id = str(uuid4()), str(uuid4())
    pairs = [
        ('STRING', 'STRING'), ('STRING', 'INT64'), ('STRING', 'DECIMAL'),
        ('STRING', 'BOOLEAN'), ('STRING', 'DATE'), ('STRING', 'DATETIME'),
        ('INT64', 'STRING'), ('INT64', 'INT64'), ('INT64', 'DECIMAL'),
        ('DECIMAL', 'STRING'), ('DECIMAL', 'INT64'), ('DECIMAL', 'DECIMAL'),
        ('BOOLEAN', 'STRING'), ('BOOLEAN', 'BOOLEAN'),
        ('DATE', 'STRING'), ('DATE', 'DATE'), ('DATE', 'DATETIME'),
        ('DATETIME', 'STRING'), ('DATETIME', 'DATE'), ('DATETIME', 'DATETIME'),
    ]
    fields = [{'name': 'row_id', 'type': 'STRING', 'nullable': False}]
    conversions = []
    for source_type, target_type in pairs:
        name = f'{source_type.lower()}_to_{target_type.lower()}'
        source = {'name': name, 'type': source_type}
        if source_type == 'DECIMAL':
            source.update(precision=22 if target_type == 'INT64' else 6, scale=2)
        if source_type == 'DATE':
            source['format'] = 'YYYY-MM-DD'
        if source_type == 'DATETIME':
            source.update(format='ISO8601', timezone='America/New_York')
        fields.append(source)
        target = {'name': name, 'type': target_type}
        if target_type == 'STRING' and source_type == 'STRING':
            target.update(length=3, byte_length=3)
        if target_type == 'DECIMAL':
            if source_type == 'STRING':
                target.update(precision=38, scale=2)
            elif source_type == 'INT64':
                target.update(precision=5, scale=2)
            else:
                target.update(precision=6, scale=1)
        if target_type == 'DATE':
            target['format'] = 'YYYY-MM-DD'
        if target_type == 'DATETIME':
            target.update(format='ISO8601',
                          timezone=string_datetime_zone if source_type == 'STRING' else 'Asia/Taipei')
        if required and name == 'string_to_boolean':
            target['nullable'] = False
        conversion = {'field': target}
        if source_type == 'DECIMAL' and target_type == 'DECIMAL':
            conversion['rounding'] = rounding
        conversions.append(conversion)
    contract = {'name': 'synthetic_cast_matrix', 'data_nature': 'synthetic',
                'format': 'CSV', 'fields': fields}
    design = {
        'requirements': [{'id': 'R1', 'text': '驗證完整 CAST 矩陣',
                          'acceptance': '六型別 20 組、精度、時區與拒絕條件'}],
        'sources': [{'id': 'typed', 'source_id': source_id,
                     'contract_revision_id': revision_id}],
        'rules': [{'id': 'selected', 'op': 'SELECT', 'input': 'typed',
                   'requirement_ids': ['R1'],
                   'columns': [{'source': field['name'], 'target': field['name']}
                               for field in fields]},
                  {'id': 'casted', 'op': 'CAST', 'input': 'selected',
                   'requirement_ids': ['R1'], 'conversions': conversions}],
        'output': 'casted',
        'target': {'connection_ref': 'trial', 'schema_name': 'synthetic',
                   'table_name': 'cast_matrix_probe',
                   'fields': [fields[0]] + [item['field'] for item in conversions]},
    }
    return design, {source_id: {'revision_id': revision_id, 'contract': contract}}
