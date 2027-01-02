"""Bounded, advisory type inference from parser-observed lexical cells.

No sample values leave this module. Suggestions never create or change contracts.
"""
import re
from datetime import date, datetime

from app.source_types import decode_marker

MAX_ROWS = 20
MAX_FIELDS = 1024
NUMERIC = re.compile(r'[+-]?[0-9]+(?:\.[0-9]+)?\Z')
INTEGER = re.compile(r'[+-]?[0-9]+\Z')
DAY = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}\Z')
TIMESTAMP = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})?\Z')


def possible(value):
    if len(value)>128:
        return set(),0,0
    if value in {'true','false'}:
        return {'BOOLEAN'},0,0
    if DAY.fullmatch(value):
        try:
            date.fromisoformat(value)
            return {'DATE'},0,0
        except ValueError:
            pass
    if TIMESTAMP.fullmatch(value):
        try:
            datetime.fromisoformat(value)
            return {'DATETIME'},0,0
        except ValueError:
            pass
    if NUMERIC.fullmatch(value):
        unsigned=value.lstrip('+-')
        integer,unsigned_scale=(unsigned.split('.',1)+[''])[:2]
        if len(integer)>1 and integer[0]=='0':
            return set(),0,0  # Preserve identifiers and visible leading zeros.
        digits=len(integer.lstrip('0')) or 1
        scale=len(unsigned_scale)
        if digits+scale<=38:
            result={'DECIMAL'}
            if INTEGER.fullmatch(value):
                try:
                    if -(2**63)<=int(value)<2**63:
                        result.add('INT64')
                except ValueError:
                    pass
            return result,digits,scale
    return set(),0,0


class Inference:
    def __init__(self,names):
        self.total_fields=len(names)
        self.names=names[:MAX_FIELDS]
        self.rows=0
        self.columns=[{'possible':{'BOOLEAN','DATE','DATETIME','INT64','DECIMAL'},
                       'non_null':0,'null':0,'integer_digits':0,'scale':0} for _ in self.names]

    def observe(self,row):
        if self.rows>=MAX_ROWS:
            return
        self.rows+=1
        for name,raw,state in zip(self.names,row,self.columns,strict=False):
            value=decode_marker(raw,name,self.rows)
            if value is None:
                state['null']+=1
                continue
            state['non_null']+=1
            kinds,integer_digits,scale=possible(value)
            state['possible'].intersection_update(kinds)
            state['integer_digits']=max(state['integer_digits'],integer_digits)
            state['scale']=max(state['scale'],scale)

    def snapshot(self, *, include_all_null=False):
        fields=[]
        for name,state in zip(self.names,self.columns,strict=True):
            options=state['possible']
            kind=next((k for k in ('BOOLEAN','DATE','DATETIME','INT64','DECIMAL') if k in options),'STRING') if state['non_null'] else 'STRING'
            if kind == 'DECIMAL' and state['integer_digits'] + state['scale'] > 38:
                kind = 'STRING'
            item = {'name': name, 'type': kind, 'observed_null': bool(state['null']),
                    'sampled_non_null': state['non_null'], 'sampled_null': state['null'],
                    'needs_confirmation': True}
            if include_all_null:
                item['all_null'] = bool(state['null']) and not state['non_null']
            if kind=='DECIMAL':
                item.update(precision=state['integer_digits']+state['scale'],scale=state['scale'])
            if kind=='DATETIME':
                item['timezone_required']=True
            fields.append(item)
        return {'sampled_rows':self.rows,'truncated_fields':len(self.names)<self.total_fields,
                'fields':fields,'contract_effect':'NONE_UNTIL_HUMAN_SAVE'}
