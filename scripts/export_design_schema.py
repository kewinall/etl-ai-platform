"""Pin the versioned structured design contract for UI and later model proposals."""
import json
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from app.design_contract import Design

path=Path(__file__).resolve().parents[1]/'contracts/design-v1.schema.json'
content=json.dumps(Design.model_json_schema(),ensure_ascii=False,indent=2,sort_keys=True)+'\n'
if '--check' in sys.argv:
    if not path.exists() or path.read_text()!=content:
        raise SystemExit('Design schema drift: regenerate contracts/design-v1.schema.json')
    print('design schema PASS')
else:
    path.write_text(content)
