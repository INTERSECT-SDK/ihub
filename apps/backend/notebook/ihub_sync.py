"""Two-way sync between iHub project files and the notebook server's disk.

Project files live in the iHub project store; kernels need them on local disk so
notebook code can open them by relative path. A project is synced into
``projects/<project_id>/`` under the server root when a session starts for a
notebook in it (which is also where Jupyter starts the kernel), and every
``IHUB_SYNC_INTERVAL`` seconds (default 30) after that.

Sync runs only when ``IHUB_API_URL`` is set. It authenticates with the server's
own ``JUPYTERHUB_API_TOKEN``, so the user's project permissions apply.
"""

import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Self
from urllib.parse import quote

from jupyter_server.services.sessions.sessionmanager import SessionManager
from tornado.ioloop import PeriodicCallback

_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_PROJECT_PATH = re.compile(rf"projects/({_UUID})/")
# Per-project record of the version and hash of each file at its last sync,
# kept outside the project folder so it is never synced itself.
_STATE_DIR = ".ihub-sync"
# Local folders that are never uploaded, besides hidden ones (e.g. checkpoints).
_SKIPPED_DIRS = {"__pycache__"}
# Tries for a free conflict copy name before giving up on that file.
_CONFLICT_NAME_TRIES = 10
# Session-start and periodic syncs run in threads; one sync at a time.
_SYNC_LOCK = threading.Lock()

_log = logging.getLogger(__name__)


class PreconditionFailed(Exception):
    """The store's copy changed since the version an upload was based on."""


class SaveRejected(Exception):
    """The iHub API refused a change, e.g. no edit access or over the size limit."""


class IHubClient:
    """Reads and writes project files through the iHub contents API as this server's user."""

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
        return self._request("GET", f"/api/v1/contents/manifest/projects/{project_id}")["files"]

    def read(self, path: str) -> bytes:
        """Return a file's bytes."""
        return file_bytes(self._request("GET", self._file_url("read", path)))

    def save(
        self, path: str, data: bytes, *, if_match: str | None = None, create_only: bool = False
    ) -> str:
        """Create or replace a file and return its new version.

        ``if_match`` replaces only that version and ``create_only`` only creates;
        otherwise PreconditionFailed is raised.
        """
        headers = {"Content-Type": "application/json"}
        if if_match:
            headers["If-Match"] = if_match
        if create_only:
            headers["If-None-Match"] = "*"
        model = {"type": "file", "format": "base64", "content": base64.b64encode(data).decode()}
        url = self._file_url("save", path) + "&overwrite=true"
        try:
            return self._request("PUT", url, model, headers)["version"]
        except urllib.error.HTTPError as exc:
            if exc.code == 412:
                raise PreconditionFailed(path) from exc
            if 400 <= exc.code < 500:
                raise SaveRejected(f"{path}: {exc.code} {exc.reason}") from exc
            raise

    def delete(self, path: str) -> None:
        """Delete a file; deleting a missing file is not an error."""
        try:
            self._request("DELETE", self._file_url("delete", path))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return
            if 400 <= exc.code < 500:
                raise SaveRejected(f"{path}: {exc.code} {exc.reason}") from exc
            raise

    def _file_url(self, action: str, path: str) -> str:
        return f"/api/v1/contents/{action}/{quote(path)}?jupyter_user={quote(self.user)}"

    def _request(
        self,
        method: str,
        url: str,
        body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        request = urllib.request.Request(
            self.api_url + url,
            method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={"Authorization": f"token {self.token}", **(headers or {})},
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            data = response.read()
        return json.loads(data) if data else None


def file_bytes(model: dict[str, Any]) -> bytes:
    """Return the bytes of a Jupyter contents file model."""
    if model["format"] == "json":
        # nbformat's on-disk layout, so the file reads back the same in Jupyter.
        return (json.dumps(model["content"], indent=1, ensure_ascii=False) + "\n").encode()
    if model["format"] == "base64":
        return base64.b64decode(model["content"])
    return model["content"].encode()


def sync_project(client: IHubClient, root_dir: Path, project_id: str) -> None:
    """Two-way sync of ``root_dir/projects/<project_id>`` with the project store.

    Each file is compared with its version and hash at the last sync. A change on
    one side wins (upload, download or delete). Changes on both sides keep both:
    the local copy is uploaded as ``<name>.conflict-<user>.<ext>`` and the store's
    copy replaces it locally. A local edit is only replaced once its conflict copy
    is uploaded, so refused uploads (e.g. view-only access) never lose work.
    """
    with _SYNC_LOCK:
        _replace_leftover_mount_point(root_dir / "projects")
        project_dir = root_dir / "projects" / project_id
        state_file = root_dir / _STATE_DIR / f"{project_id}.json"
        synced = json.loads(state_file.read_text()) if state_file.exists() else {}
        sync = _ProjectSync(client, project_dir, f"projects/{project_id}/")

        remote = {
            entry["path"].removeprefix(sync.prefix): entry["version"]
            for entry in client.manifest(project_id)
        }
        current = {}
        for path in sorted(remote.keys() | synced.keys() | _new_local_files(project_dir)):
            if ".." in path.split("/"):
                continue
            record = sync.file(path, remote.get(path), synced.get(path))
            if record is not None:
                current[path] = record

        state_file.parent.mkdir(exist_ok=True)
        state_file.write_text(json.dumps(current))


class _ProjectSync:
    """Applies the sync rule to one file at a time; returns its new record or None."""

    def __init__(self, client: IHubClient, project_dir: Path, prefix: str) -> None:
        self.client = client
        self.project_dir = project_dir
        self.prefix = prefix

    def file(
        self, path: str, remote_version: str | None, record: dict[str, str] | None
    ) -> dict[str, str] | None:
        local = self.project_dir / path
        data = local.read_bytes() if local.is_file() and not local.is_symlink() else None
        recorded_version = record["version"] if record else None
        local_changed = data is not None and _sha256(data) != (record or {}).get("sha256")
        remote_changed = remote_version != recorded_version

        if not local_changed and not remote_changed:
            if data is None and record is not None:  # deleted here
                return self._delete_remote(path)
            return record
        if not remote_changed:  # edited or created here
            return self._upload(path, data, remote_version, record)
        if not local_changed:  # changed in the store, or deleted there
            if remote_version is None:
                local.unlink(missing_ok=True)
                return None
            return self._download(path, remote_version)
        if remote_version is None:  # edited here, deleted in the store
            return self._upload(path, data, None, record)
        return self._resolve_conflict(path, data, remote_version, record)

    def _upload(
        self, path: str, data: bytes, base_version: str | None, record: dict[str, str] | None
    ) -> dict[str, str] | None:
        try:
            version = self.client.save(
                self.prefix + path,
                data,
                if_match=base_version,
                create_only=base_version is None,
            )
        except PreconditionFailed:
            return record  # changed meanwhile; the next sync resolves the conflict
        except SaveRejected as exc:
            _log.warning("Not uploading %s: %s", path, exc)
            return record
        return {"version": version, "sha256": _sha256(data)}

    def _download(self, path: str, version: str) -> dict[str, str]:
        data = self.client.read(self.prefix + path)
        local = self.project_dir / path
        local.parent.mkdir(parents=True, exist_ok=True)
        local.write_bytes(data)
        return {"version": version, "sha256": _sha256(data)}

    def _delete_remote(self, path: str) -> None:
        try:
            self.client.delete(self.prefix + path)
        except SaveRejected as exc:
            # Forgetting the file restores the store's copy at the next sync.
            _log.warning("Not deleting %s: %s", path, exc)

    def _resolve_conflict(
        self, path: str, data: bytes, remote_version: str, record: dict[str, str] | None
    ) -> dict[str, str] | None:
        remote_data = self.client.read(self.prefix + path)
        if _sha256(remote_data) != _sha256(data) and not self._upload_conflict_copy(path, data):
            return record  # keep the local edit until it can be saved somewhere
        (self.project_dir / path).write_bytes(remote_data)
        return {"version": remote_version, "sha256": _sha256(remote_data)}

    def _upload_conflict_copy(self, path: str, data: bytes) -> bool:
        for attempt in range(1, _CONFLICT_NAME_TRIES + 1):
            conflict_path = conflict_name(path, self.client.user, attempt)
            try:
                self.client.save(self.prefix + conflict_path, data, create_only=True)
            except PreconditionFailed:
                continue
            except SaveRejected as exc:
                _log.warning("Keeping local edits to %s: %s", path, exc)
                return False
            return True
        _log.warning("Keeping local edits to %s: no free conflict copy name", path)
        return False


def conflict_name(path: str, user: str, attempt: int = 1) -> str:
    """Return ``dir/<name>.conflict-<user>[-<attempt>].<ext>`` for a conflicting file."""
    folder, _, filename = path.rpartition("/")
    stem, dot, extension = filename.rpartition(".")
    if not stem:  # no extension, or a dotfile
        stem, dot, extension = filename, "", ""
    suffix = "" if attempt == 1 else f"-{attempt}"
    name = f"{stem}.conflict-{user.partition('@')[0]}{suffix}{dot}{extension}"
    return f"{folder}/{name}" if folder else name


def sync_all(client: IHubClient, root_dir: Path) -> None:
    """Sync every project this server has synced before; one failure skips only that project."""
    for state_file in sorted((root_dir / _STATE_DIR).glob("*.json")):
        project_id = state_file.stem
        if not re.fullmatch(_UUID, project_id):
            continue
        try:
            sync_project(client, root_dir, project_id)
        except (OSError, ValueError, KeyError) as exc:
            _log.warning("Could not sync project %s: %s", project_id, exc)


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


def _jupyter_server_extension_points() -> list[dict[str, str]]:
    return [{"module": "ihub_sync"}]


def _load_jupyter_server_extension(serverapp: Any) -> None:
    """Start the periodic sync of projects this server has synced, when sync is configured."""
    client = IHubClient.from_environment()
    if client is None:
        return
    root_dir = Path(serverapp.root_dir)
    interval_ms = float(os.environ.get("IHUB_SYNC_INTERVAL", "30")) * 1000

    async def sync_projects() -> None:
        # Tornado waits for this before scheduling the next run, so runs never overlap.
        await asyncio.to_thread(sync_all, client, root_dir)

    PeriodicCallback(sync_projects, interval_ms).start()


def _new_local_files(project_dir: Path) -> set[str]:
    """Return project-relative paths of local files that may be uploaded."""
    found = set()
    for folder, dirs, files in os.walk(project_dir):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in _SKIPPED_DIRS]
        for filename in files:
            path = Path(folder) / filename
            if not filename.startswith(".") and not path.is_symlink():
                found.add(path.relative_to(project_dir).as_posix())
    return found


def _replace_leftover_mount_point(folder: Path) -> None:
    """Swap an empty folder this user cannot write for one they own.

    Compose deployments before 0.119 mounted a shared volume at ``projects``, which
    left a root-owned, empty mount point on every user's volume. The user owns the
    parent folder, so they may remove it and create their own.
    """
    if folder.is_dir() and not os.access(folder, os.W_OK) and not any(folder.iterdir()):
        folder.rmdir()
        folder.mkdir()


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
