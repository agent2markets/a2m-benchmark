"""Only allowlisted structured fields cross the logging boundary. No raw HTTP/errors."""
import hashlib
import json
import re
from dataclasses import asdict, is_dataclass

SECRET_KEY = re.compile(r"secret|token|authorization|api.?key|private.?key|signature|credential", re.I)
SECRET_VALUE = re.compile(r"Bearer\s+\S+|0x[0-9a-fA-F]{64}\b|\b(?:sk|pk)-[A-Za-z0-9_-]{8,}")

def redact(value):
    if is_dataclass(value): value = asdict(value)
    if isinstance(value, dict):
        return {k: "[REDACTED]" if SECRET_KEY.search(k) else redact(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)): return [redact(v) for v in value]
    if isinstance(value, str): return SECRET_VALUE.sub("[REDACTED]", value)
    return value

def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()

def json_line(value):
    return json.dumps(redact(value), ensure_ascii=False, sort_keys=True)
