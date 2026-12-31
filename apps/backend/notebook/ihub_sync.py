"""Download iHub project files into the notebook server before a project's kernel starts.

Project files live in the iHub project store; kernels need them on local disk so
notebook code can open them by relative path. When a session starts for
``projects/<project_id>/...``, the project is synced into the same folder under
the server root, which is also where Jupyter starts the kernel.

Sync runs only when ``IHUB_API_URL`` is set. It authenticates with the server's
own ``JUPYTERHUB_API_TOKEN``, so the user's project permissions apply.

Download only: local edits are never overwritten or uploaded here. Uploads and
conflicts are handled separately.
"""

import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import urllib.request
from pathlib import Path
from typing import Any, Self
from urllib.parse import quote

from jupyter_server.services.sessions.sessionmanager import SessionManager

_PROJECT_PATH = re.compile(
    r"projects/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})/"
)
# Per-project record of the version and hash of each file last downloaded,
# kept outside the project folder so it is never synced itself.
_STATE_DIR = ".ihub-sync"


class IHubClient:
    """Reads project files from the iHub contents API as the notebook server's user."""

    def __init__(self, api_url: str, token: str, user: str) -> None:
        self.api_url = api_url.rstrip("/")
        self.token = token
        self.user = user

    @classmethod
    def from_environment(cls) -> Self | None:
        """Return a client for this server's user, or None when sync is not configured."""
        api_url = os.environ.get("IHUB_API_URL")
        if not api_url:
            return None
        return cls(api_url, os.environ["JUPYTERHUB_API_TOKEN"], os.environ["JUPYTERHUB_USER"])

    def manifest(self, project_id: str) -> list[dict[str, Any]]:
        """Return the project's files as ``{"path", "version", ...}`` entries."""
        return self._get(f"/api/v1/contents/manifest/projects/{project_id}")["files"]

    def read(self, path: str) -> bytes:
        """Return a file's bytes."""
        query = f"jupyter_user={quote(self.user)}"
        return file_bytes(self._get(f"/api/v1/contents/read/{quote(path)}?{query}"))

    def _get(self, path: str) -> dict[str, Any]:
        request = urllib.request.Request(
            self.api_url + path, headers={"Authorization": f"token {self.token}"}
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)


def file_bytes(model: dict[str, Any]) -> bytes:
    """Return the bytes of a Jupyter contents file model."""
    if model["format"] == "json":
        # nbformat's on-disk layout, so the file reads back the same in Jupyter.
        return (json.dumps(model["content"], indent=1, ensure_ascii=False) + "\n").encode()
    if model["format"] == "base64":
        return base64.b64decode(model["content"])
    return model["content"].encode()


def sync_project(client: IHubClient, root_dir: Path, project_id: str) -> None:
    """Bring ``root_dir/projects/<project_id>`` up to date with the project store.

    Files are downloaded when their version changed and the local copy is the one
    last downloaded; files removed from the store are deleted on the same terms.
    Files edited here, or present before the first sync, are left as they are.
    """
    project_dir = root_dir / "projects" / project_id
    state_file = root_dir / _STATE_DIR / f"{project_id}.json"
    synced = json.loads(state_file.read_text()) if state_file.exists() else {}
    prefix = f"projects/{project_id}/"

    remote = {
        entry["path"].removeprefix(prefix): entry["version"]
        for entry in client.manifest(project_id)
    }
    current = {}
    for path, version in remote.items():
        if ".." in path.split("/"):
            continue
        record = synced.get(path)
        local = project_dir / path
        if record and record["version"] == version:
            current[path] = record
        elif local.exists() and _sha256(local.read_bytes()) != (record or {}).get("sha256"):
            # Edited here, or never downloaded: keep the local copy.
            if record:
                current[path] = record
        else:
            data = client.read(prefix + path)
            local.parent.mkdir(parents=True, exist_ok=True)
            local.write_bytes(data)
            current[path] = {"version": version, "sha256": _sha256(data)}

    for path, record in synced.items():
        local = project_dir / path
        if (
            path not in remote
            and local.exists()
            and _sha256(local.read_bytes()) == record["sha256"]
        ):
            local.unlink()

    state_file.parent.mkdir(exist_ok=True)
    state_file.write_text(json.dumps(current))


async def sync_before_kernel(path: str | None, root_dir: Path, log: logging.Logger) -> None:
    """Sync the project a session path belongs to; failures are logged, not raised.

    A kernel with possibly stale files is more useful than no kernel, so an
    unreachable iHub API never blocks the session.
    """
    match = _PROJECT_PATH.match(path or "")
    client = IHubClient.from_environment()
    if match is None or client is None:
        return
    try:
        await asyncio.to_thread(sync_project, client, root_dir, match.group(1))
    except (OSError, ValueError, KeyError) as exc:
        log.warning("Could not sync project %s: %s", match.group(1), exc)


class SyncingSessionManager(SessionManager):
    """Session manager that syncs a notebook's project before starting its kernel."""

    async def create_session(
        self,
        path: str | None = None,
        name: Any = None,
        type: str | None = None,  # noqa: A002 (matches the parent signature)
        kernel_name: Any = None,
        kernel_id: str | None = None,
    ) -> dict[str, Any]:
        await sync_before_kernel(path, Path(self.contents_manager.root_dir), self.log)
        return await super().create_session(
            path=path, name=name, type=type, kernel_name=kernel_name, kernel_id=kernel_id
        )


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
