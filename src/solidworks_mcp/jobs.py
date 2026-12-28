"""Atomic local batch receipts. Reading progress never waits for the COM thread."""

import hashlib
import json
import os
import re
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from .errors import OperationError, SolidWorksError
from .kinematics import vector


def _file(job):
    if not isinstance(job, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", job):
        raise SolidWorksError("Use 1..100 letters, digits, _ or - for task_id.")
    base = Path(os.environ.get("SOLIDWORKS_MCP_STATE_DIR", Path.home() / ".solidworks-mcp-pro"))
    return base / "jobs" / f"task-{job}.json"


def task_status(task_id):
    f = _file(task_id)
    if not f.exists():
        return {"ok": False, "code": "TASK_NOT_FOUND", "error": "No receipt for this task yet.", "task_id": task_id}
    return {"ok": True, **json.loads(f.read_text(encoding="utf8"))}


def write_receipt(state):
    f = _file(state["task_id"])
    state["updated_at"] = time.time()
    f.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=f.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf8") as fp:
            json.dump(state, fp, ensure_ascii=False, allow_nan=False)
            fp.flush()
            os.fsync(fp.fileno())
        os.replace(tmp, f)
    finally:
        Path(tmp).unlink(missing_ok=True)


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()


@contextmanager
def claim(job):
    # A per-task OS lock is released if the server process exits.
    f = _file(job).with_suffix(".lock")
    f.parent.mkdir(parents=True, exist_ok=True)
    with f.open("a+b") as fp:
        fp.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(fp.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fp, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise OperationError("TASK_BUSY", "This task is still active.", target=job, stage="claim") from exc
        yield


def normalize(items):
    if not items:
        raise SolidWorksError("Supply at least one component.")
    seen = set()
    rows = []
    for item in items:
        if not isinstance(item, dict) or set(item) - {
            "id",
            "path",
            "position_mm",
            "rotation_deg",
            "configuration",
            "fixed",
        }:
            raise SolidWorksError("Invalid component or unknown placement field.")
        identifier = item.get("id")
        if not isinstance(identifier, str) or not identifier.strip() or identifier in seen:
            raise SolidWorksError("Use distinct non-empty string component IDs.")
        seen.add(identifier)
        path = os.path.abspath(item.get("path", ""))
        if not os.path.isfile(path) or path.lower().split(".")[-1] not in ("sldprt", "sldasm"):
            raise SolidWorksError(f"Missing or invalid component file: {path}")
        fixed = item.get("fixed")
        conf = item.get("configuration", "")
        if (fixed is not None and type(fixed) is not bool) or not isinstance(conf, str):
            raise SolidWorksError("Invalid fixed or configuration.")
        rows.append(
            dict(
                id=identifier,
                path=path,
                configuration=conf,
                fixed=fixed,
                position_mm=vector(item.get("position_mm", [0] * 3)),
                rotation_deg=vector(item.get("rotation_deg", [0] * 3)),
            )
        )
    return rows
