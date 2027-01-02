import hashlib
import json
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse


class DomainError(Exception):
    def __init__(self, status: int, code: str, message: str, **details):
        self.status, self.code, self.message, self.details = status, code, message, details


def canonical(value: Any) -> bytes:
    # V1 forbids floats: precise decimals must be strings, never rounded doubles.
    def check(v):
        if isinstance(v, tuple):
            raise DomainError(422, "JSON_TYPE_INVALID", "JSON 不支援 tuple，請使用陣列。")
        if isinstance(v, dict):
            for key in v:
                if not isinstance(key, str):
                    raise DomainError(422, "JSON_KEY_INVALID", "JSON 物件鍵必須為字串。")
        if isinstance(v, float):
            raise DomainError(422, "DECIMAL_STRING_REQUIRED", "小數請使用十進位字串。")
        if isinstance(v, dict):
            for item in v.values():
                check(item)
        if isinstance(v, list):
            for item in v:
                check(item)
    check(value)
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode()


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def domain_error(request: Request, exc: DomainError):
    return JSONResponse(status_code=exc.status, content={"error": {
        "code": exc.code, "message": exc.message,
        "request_id": request.state.request_id, "details": exc.details,
    }})
