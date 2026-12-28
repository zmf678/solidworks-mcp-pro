"""Local build identity. Safe during MCP discovery on a computer without CAD."""

import json
import os
import re
from importlib import metadata, resources
from pathlib import Path

from . import __version__

REPOSITORY = "https://github.com/zmf678/solidworks-mcp-pro"


def _commit():
    # Editable checkout, wheel installed by VCS, or pinned release installation.
    git = Path(__file__).resolve().parents[2] / ".git"
    try:
        value = (git / "HEAD").read_text().strip()
        if value.startswith("ref: refs/"):
            ref = value[5:]
            if not re.fullmatch(r"refs/[\w./-]+", ref) or ".." in ref:
                return None
            value = (git / ref).read_text().strip()
        if re.fullmatch("[a-fA-F0-9]{40}", value):
            return value
    except OSError:
        pass
    try:
        direct = metadata.distribution("solidworks-mcp-pro").read_text("direct_url.json")
        sha = json.loads(direct or "{}").get("vcs_info", {}).get("commit_id")
    except (metadata.PackageNotFoundError, ValueError):
        sha = None
    sha = sha or os.environ.get("SOLIDWORKS_MCP_PRO_COMMIT", "")
    return sha if re.fullmatch("[a-fA-F0-9]{40}", sha) else None


def server_info():
    tools = json.loads(resources.files("solidworks_mcp").joinpath("capabilities.json").read_text(encoding="utf8"))
    return {
        "ok": True,
        "distribution": "solidworks-mcp-pro",
        "repository": REPOSITORY,
        "server_version": __version__,
        "commit": _commit(),
        "tool_count": len(tools),
        "capabilities": sorted(tools),
    }


class OfflineMixin:
    """These methods depend only on metadata and disk. Safe without CAD."""

    def get_server_info(self):
        return server_info()

    def get_task_status(self, task_id):
        from .jobs import task_status

        return task_status(task_id)
