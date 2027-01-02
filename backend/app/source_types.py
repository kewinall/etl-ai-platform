"""R1 source boundary semantics. Decode visible markers exactly once.

Decimals and int64 values remain JSON strings; this module never uses float.
"""
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, localcontext
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.contracts import DomainError


def reject(code, message, field, row=None):
    # Raw values can contain sensitive source data; report only the locator.
    raise DomainError(422,code,message,field=field,row=row)


@dataclass(frozen=True)
class SourceField:
    name: str
    type: str
    classification: str = 'INTERNAL'
    nullable: bool = True
    length: int | None = None
    byte_length: int | None = None
    precision: int | None = None
    scale: int | None = None
    timezone: str | None = None
    format: str | None = None

    def __post_init__(self):
        if not isinstance(self.name,str) or not self.name or '\x00' in self.name:
            reject('FIELD_NAME_INVALID','欄位名稱不可空白或包含 NUL。','name')
        if ((self.type != 'STRING' and
                     (self.length is not None or self.byte_length is not None)) or
                    (self.type != 'DECIMAL' and
                     (self.precision is not None or self.scale is not None))):
                    reject('FIELD_OPTIONS_INVALID', '欄位選項不適用於此型別。', self.name)
        if self.type not in {'STRING','INT64','DECIMAL','BOOLEAN','DATE','DATETIME'}:
            reject('FIELD_TYPE_INVALID','不支援的欄位型別。',self.name)
        if self.classification not in {'PUBLIC','INTERNAL','CONFIDENTIAL','RESTRICTED'}:
            reject('CLASSIFICATION_INVALID','來源欄位資料分類不正確。',self.name)
        if type(self.nullable) is not bool:
            reject('NULLABLE_INVALID','nullable 必須為布林值。',self.name)
        for value in (self.length,self.byte_length):
            if value is not None and (type(value) is not int or value<1):
                reject('LENGTH_INVALID','長度必須為正整數。',self.name)
        if self.type=='DECIMAL' and (type(self.precision) is not int or type(self.scale) is not int
                or not 1<=self.precision<=38 or not 0<=self.scale<=self.precision):
            reject('DECIMAL_CONTRACT_INVALID','小數必須明定 precision 1–38 與 scale 0–precision。',self.name)
        if self.type=='DATETIME':
            if self.format!='ISO8601' or not self.timezone:
                reject('DATETIME_CONTRACT_INVALID','日期時間必須明定 ISO8601 與來源時區。',self.name)
            try:
                ZoneInfo(self.timezone)
            except (ZoneInfoNotFoundError,ValueError,TypeError):
                reject('TIMEZONE_INVALID','來源時區無效。',self.name)


def decode_marker(raw, field, row=None):
    if raw is None or raw=='':
        return None
    if not isinstance(raw,str) or '\x00' in raw:
        reject('SOURCE_CELL_INVALID','來源儲存格必須是無 NUL 的文字表示。',field,row)
    if raw.startswith('\\\\'):
        return raw[1:]
    if raw=='\\N':
        return None
    if raw=='\\E':
        return ''
    if raw.startswith('\\'):
        reject('SOURCE_ESCAPE_INVALID','起始反斜線必須加倍，或使用指定空值標記。',field,row)
    return raw


def parse_cell(raw, field: SourceField, row=None):
    value=decode_marker(raw,field.name,row)
    if value is None:
        if not field.nullable:
            reject('NULL_NOT_ALLOWED','此欄位不允許 NULL。',field.name,row)
        return None
    if field.type=='STRING':
        if field.length is not None and len(value)>field.length:
            reject('STRING_LENGTH_EXCEEDED','文字超過 code point 長度限制。',field.name,row)
        if field.byte_length is not None and len(value.encode('utf-8'))>field.byte_length:
            reject('STRING_BYTES_EXCEEDED','文字超過 UTF-8 bytes 限制。',field.name,row)
        return value
    if field.type=='INT64':
        if not re.fullmatch(r'[+-]?[0-9]{1,19}',value):
            reject('INTEGER_INVALID','整數必須使用十進位表示。',field.name,row)
        number=int(value)
        if not -(2**63)<=number<2**63:
            reject('INTEGER_OVERFLOW','整數超出 signed int64 範圍。',field.name,row)
        return str(number)
    if field.type=='DECIMAL':
        if len(value)>128 or not re.fullmatch(r'[+-]?[0-9]+(?:\.[0-9]+)?',value):
            reject('DECIMAL_INVALID','小數不可使用科學記號、千分符或空白。',field.name,row)
        with localcontext() as context:
            context.prec=160
            number=Decimal(value)
            try:
                normalized=number.quantize(Decimal(1).scaleb(-field.scale))
            except InvalidOperation:
                reject('DECIMAL_OVERFLOW','小數超出契約範圍。',field.name,row)
            if number!=normalized:
                reject('DECIMAL_ROUNDING_REQUIRED','此值需要捨入，契約未允許自動捨入。',field.name,row)
            if abs(normalized)>=Decimal(10)**(field.precision-field.scale):
                reject('DECIMAL_OVERFLOW','小數超出 precision/scale 範圍。',field.name,row)
            if normalized==0:
                normalized=abs(normalized)
            return format(normalized,'f')
    if field.type=='BOOLEAN':
        if value not in {'true','false'}:
            reject('BOOLEAN_INVALID','布林來源只接受 true 或 false。',field.name,row)
        return value=='true'
    if field.type=='DATE':
        try:
            if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}',value):
                raise ValueError()
            return date.fromisoformat(value).isoformat()
        except ValueError:
            reject('DATE_INVALID','日期必須為有效 YYYY-MM-DD 文字，不能使用 Excel serial。',field.name,row)
    if field.type=='DATETIME':
        try:
            if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})?',value):
                raise ValueError()
            parsed=datetime.fromisoformat(value)
            zone=ZoneInfo(field.timezone)
            if parsed.tzinfo is None:
                first=parsed.replace(tzinfo=zone,fold=0)
                second=parsed.replace(tzinfo=zone,fold=1)
                # Both repeated and nonexistent local times require explicit offset.
                if first.utcoffset()!=second.utcoffset():
                    raise ValueError()
                parsed=first
            elif parsed.utcoffset()!=parsed.astimezone(zone).utcoffset():
                raise ValueError()
            return parsed.isoformat()
        except ValueError:
            reject('DATETIME_INVALID','日期時間無效、與來源時區不符或存在夏令時間歧義。',field.name,row)
    raise AssertionError('validated field type required')
