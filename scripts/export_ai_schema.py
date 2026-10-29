"""Pin P3 model input and structured proposal contracts."""
import json
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from app.ai_gateway import Proposal, ProposalInput

root=Path(__file__).resolve().parents[1]/'contracts'
for name,model in [('ai-proposal-input-v1.schema.json',ProposalInput),
                   ('ai-proposal-v1.schema.json',Proposal)]:
    path=root/name
    content=json.dumps(model.model_json_schema(),ensure_ascii=False,indent=2,sort_keys=True)+'\n'
    if '--check' in sys.argv:
        if not path.exists() or path.read_text()!=content:
            raise SystemExit(f'AI schema drift: regenerate {path.name}')
    else:
        path.write_text(content)
if '--check' in sys.argv:
    print('AI schemas PASS')
