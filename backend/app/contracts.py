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
        stack = [v]
        while stack:
            item = stack.pop()
            if isinstance(item, (bytes, bytearray)) or (
                isinstance(item, dict) and any(isinstance(k, (bytes, bytearray)) for k in item)
            ):
                raise DomainError(422, "JSON_BINARY_INVALID", "JSON 不接受二進位資料。")
            if isinstance(item, float):
                raise DomainError(422, "DECIMAL_STRING_REQUIRED", "小數請使用十進位字串。")
            if isinstance(item, dict):
                stack.extend(reversed(item.values()))
            elif isinstance(item, (list, tuple)):
                stack.extend(reversed(item))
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
