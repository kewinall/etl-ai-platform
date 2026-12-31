"""Single-use trusted CSV/XLSX parser; no database or model credentials."""
import codecs
import json
import os
import sys
from pathlib import Path

from app.contracts import DomainError
from app.parser_limits import restrict
from app.source_contracts import ContractInput
from app.source_csv import inspect_csv
from app.source_discovery import discover
from app.source_types import SourceField
from app.source_xlsx import inspect_xlsx


def main():
    config_path=Path(sys.argv[1])
    if config_path.stat().st_size>32*1024**2:
        raise RuntimeError('configuration too large')
    config=json.loads(config_path.read_text())
    output=Path(sys.argv[2])
    if any(key.startswith('ETL_AI_') for key in os.environ):
        output.write_text(json.dumps({'valid':False,'code':'PARSER_CONTEXT_INVALID'}))
        return
    try:
        # ZIP and XML codecs cannot be imported after filesystem access is restricted.
        for encoding in ('cp437','utf-16-le','utf-16-be'):
            codecs.lookup(encoding)
        isolation=restrict(config['original'],config_path.parent)
    except (RuntimeError,OSError):
        output.write_text(json.dumps({'valid':False,'code':'PARSER_ISOLATION_UNAVAILABLE'}))
        return
    try:
        with open(config['original'],'rb') as stream:
            if config.get('mode','validate')=='discover':
                request=config['contract']
                if not isinstance(request,dict) or set(request)-{'format','sheet_name','header_row'}:
                    raise ValueError('invalid discovery config')
                result=discover(stream,request.get('format'),sheet_name=request.get('sheet_name'),
                                header_row=request.get('header_row',1))
            elif config.get('mode','validate')=='validate':
                contract=ContractInput.model_validate(config['contract'])
                fields=[SourceField(**f.model_dump()) for f in contract.fields]
                if contract.format=='CSV':
                    result=inspect_csv(stream,fields)
                else:
                    result=inspect_xlsx(stream,fields,sheet_name=contract.sheet_name,
                                        header_row=contract.header_row,last_row=contract.last_row)
            else:
                raise ValueError('invalid parser mode')
        if result['digest']!=config['digest'] or result['bytes']!=config['bytes']:
            raise DomainError(409,'UPLOAD_INTEGRITY','原始檔摘要或大小不符。')
        response={'valid':True,'result':result,'isolation':isolation}
    except DomainError as error:
        response={'valid':False,'code':error.code,'details':error.details,'isolation':isolation}
    except MemoryError:
        response={'valid':False,'code':'PARSER_MEMORY_LIMIT','isolation':isolation}
    except (OSError,ValueError):
        response={'valid':False,'code':'PARSER_INPUT_FAILED','isolation':isolation}
    raw=json.dumps(response,ensure_ascii=False,separators=(',',':')).encode()
    if len(raw)>2*1024**2:
        raw=b'{"valid":false,"code":"PARSER_RESULT_LIMIT"}'
    output.write_bytes(raw)


if __name__=='__main__':
    main()
