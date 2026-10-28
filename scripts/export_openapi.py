"""Deterministic OpenAPI artifact; --check guards contract drift in CI."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.main import app

target = Path(__file__).resolve().parents[1] / "contracts" / "openapi.json"
content = json.dumps(app.openapi(), ensure_ascii=False, indent=2, sort_keys=True) + "\n"
if "--check" in sys.argv:
    if target.read_text() != content:
        raise SystemExit("OpenAPI drift: regenerate contracts/openapi.json")
else:
    target.parent.mkdir(exist_ok=True)
    target.write_text(content)
