"""Errors, id checks and atomic JSON files shared by the project store modules."""
import json
import os
import re
import tempfile
from datetime import datetime, timezone

ID_PATTERN = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(10)), *(f"lpt{i}" for i in range(10))}


class ProjectError(Exception):
    status = 400


class NotFound(ProjectError):
    status = 404


class Unavailable(ProjectError):
    """Something outside the project (the native engine) is missing or broken."""
    status = 503


def check_id(value):
    if not ID_PATTERN.fullmatch(value) or value in RESERVED:
        raise ProjectError(f"invalid id {value!r} (use a-z, 0-9, - and _)")
    return value


def now():
    return datetime.now(timezone.utc).isoformat()


def read_json(path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        if default is not None:
            return default
        raise NotFound(f"{path.name} not found")
    except ValueError as error:
        raise ProjectError(f"{path.name} is not valid JSON: {error}")


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
        json.dump(data, stream, indent=2)
        stream.write("\n")
    os.replace(temp, path)


def require_object(data):
    if not isinstance(data, dict):
        raise ProjectError("expected a JSON object")
    return data
