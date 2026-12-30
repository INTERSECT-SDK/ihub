"""Project files in the S3 store, served in the Jupyter contents API format.

Paths use the same ``projects/<project_id>/<file path>`` shape as the Jupyter
contents API so the frontend and the contents endpoints work with either store.
Every operation checks ProjectPermission: view access to read, edit access to
change.
"""

import base64
import binascii
import json
import mimetypes
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from ihub_server.services.contents import build_renamed_ichat_content
from ihub_server.services.errors import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    PreconditionFailedError,
)
from ihub_server.services.project_store import S3ProjectStore, StoredFile, check_relative_path


class ProjectPermissions(Protocol):
    """The ProjectService checks this service relies on."""

    def resolve_user_by_email(self, email: str) -> UUID: ...
    def require_access(self, project_id: UUID, user_id: UUID) -> None: ...
    def require_edit_access(self, project_id: UUID, user_id: UUID) -> None: ...


class ProjectFileService:
    """Read and change project files for a user, enforcing ProjectPermission."""

    def __init__(self, permissions: ProjectPermissions, store: S3ProjectStore) -> None:
        self._permissions = permissions
        self._store = store

    def read(self, user_email: str, path: str, *, content: bool = True) -> dict[str, Any]:
        """Return the file or directory model at ``path``; ``content=False`` skips file bytes."""
        project_id, relative_path = _parse_path(path)
        user_id = self._permissions.resolve_user_by_email(user_email)
        self._permissions.require_access(project_id, user_id)
        writable = self._can_edit(project_id, user_id)

        files = self._store.list_files(project_id)
        if not relative_path or not any(stored.path == relative_path for stored in files):
            return _directory_model(path, relative_path, files, writable=writable)

        stored = self._store.stat_file(project_id, relative_path)
        data = self._store.read_file(project_id, relative_path) if content else None
        return _file_model(path, stored, writable=writable, data=data)

    def download(self, user_email: str, path: str) -> tuple[bytes, str]:
        """Return a file's bytes and media type."""
        project_id, relative_path = self._authorize(user_email, path, edit=False)
        return self._store.read_file(project_id, relative_path), _mimetype(relative_path)

    def save(
        self,
        user_email: str,
        path: str,
        model: dict[str, Any],
        *,
        if_match: str | None = None,
        create_only: bool = False,
    ) -> dict[str, Any]:
        """Create or replace a file from a Jupyter contents model.

        ``if_match`` only replaces the file at that version and ``create_only``
        only creates a new file; otherwise PreconditionFailedError is raised.
        Callers serialize saves to a path so the check and write are atomic.
        """
        project_id, relative_path = self._authorize(user_email, path, edit=True)
        if if_match is not None or create_only:
            current = self._version(project_id, relative_path)
            if (create_only and current is not None) or (
                if_match is not None and current != if_match
            ):
                msg = "The file changed since the version this save is based on."
                raise PreconditionFailedError(msg)
        self._store.write_file(project_id, relative_path, _model_bytes(model))
        return _file_model(path, self._store.stat_file(project_id, relative_path), writable=True)

    def manifest(self, user_email: str, path: str) -> dict[str, Any]:
        """List every file in the project at ``path`` with its version, for sync clients."""
        project_id, relative_path = _parse_path(path)
        if relative_path:
            msg = "Path must be a project root: projects/{project_uuid}."
            raise BadRequestError(msg)
        user_id = self._permissions.resolve_user_by_email(user_email)
        self._permissions.require_access(project_id, user_id)
        root = path.rstrip("/")
        return {
            "path": root,
            "files": [
                {
                    "path": f"{root}/{stored.path}",
                    "version": stored.version,
                    "size": stored.size,
                    "last_modified": stored.last_modified,
                }
                for stored in self._store.list_files(project_id)
            ],
        }

    def rename(self, user_email: str, path: str, new_path: str) -> dict[str, Any]:
        """Move a file within its project, refusing to overwrite an existing file."""
        project_id, relative_path = self._authorize(user_email, path, edit=True)
        new_project_id, new_relative_path = _parse_path(new_path)
        if new_project_id != project_id or not new_relative_path:
            msg = "Files can only be renamed within their project."
            raise BadRequestError(msg)
        if self._exists(project_id, new_relative_path):
            msg = "A file with this name already exists."
            raise ConflictError(msg)

        data = self._store.read_file(project_id, relative_path)
        if relative_path.lower().endswith(".ichat"):
            data = _renamed_chat(data, new_relative_path.rsplit("/", 1)[-1])
        self._store.write_file(project_id, new_relative_path, data)
        self._store.delete_file(project_id, relative_path)
        stored = self._store.stat_file(project_id, new_relative_path)
        return _file_model(new_path, stored, writable=True)

    def delete(self, user_email: str, path: str) -> None:
        """Delete a file, or raise NotFoundError."""
        project_id, relative_path = self._authorize(user_email, path, edit=True)
        self._store.stat_file(project_id, relative_path)
        self._store.delete_file(project_id, relative_path)

    def _authorize(self, user_email: str, path: str, *, edit: bool) -> tuple[UUID, str]:
        """Check access to a file path and return its project and relative path."""
        project_id, relative_path = _parse_path(path)
        if not relative_path:
            msg = "Path must name a file inside the project."
            raise BadRequestError(msg)
        user_id = self._permissions.resolve_user_by_email(user_email)
        if edit:
            self._permissions.require_edit_access(project_id, user_id)
        else:
            self._permissions.require_access(project_id, user_id)
        return project_id, relative_path

    def _can_edit(self, project_id: UUID, user_id: UUID) -> bool:
        try:
            self._permissions.require_edit_access(project_id, user_id)
        except ForbiddenError:
            return False
        return True

    def _exists(self, project_id: UUID, relative_path: str) -> bool:
        return self._version(project_id, relative_path) is not None

    def _version(self, project_id: UUID, relative_path: str) -> str | None:
        """Return the stored file's version, or None when it does not exist."""
        try:
            return self._store.stat_file(project_id, relative_path).version
        except NotFoundError:
            return None


def _parse_path(path: str) -> tuple[UUID, str]:
    """Split ``projects/<uuid>[/<file path>]`` into the project id and relative path."""
    prefix, _, rest = path.partition("/")
    project_segment, _, relative_path = rest.partition("/")
    try:
        project_id = UUID(project_segment)
    except ValueError:
        project_id = None
    if prefix != "projects" or project_id is None or str(project_id) != project_segment:
        msg = "Path must be projects/{project_uuid}/{file_path}."
        raise BadRequestError(msg)
    if relative_path:
        check_relative_path(relative_path)
    return project_id, relative_path


def _file_model(
    path: str,
    stored: StoredFile,
    *,
    writable: bool,
    data: bytes | None = None,
) -> dict[str, Any]:
    """Build a Jupyter contents file model; ``data=None`` leaves content out."""
    is_notebook = path.endswith(".ipynb")
    model = _base_model(path, "notebook" if is_notebook else "file", stored.last_modified)
    model.update(
        writable=writable, size=stored.size, mimetype=_mimetype(path), version=stored.version
    )
    if data is None:
        return model
    if is_notebook:
        model.update(format="json", content=json.loads(data))
        return model
    try:
        model.update(format="text", content=data.decode("utf-8"))
    except UnicodeDecodeError:
        model.update(format="base64", content=base64.b64encode(data).decode("ascii"))
    return model


def _directory_model(
    path: str,
    relative_path: str,
    files: list[StoredFile],
    *,
    writable: bool,
) -> dict[str, Any]:
    """Build a directory model listing only the folder's direct children."""
    prefix = f"{relative_path}/" if relative_path else ""
    children: dict[str, dict[str, Any]] = {}
    for stored in files:
        if not stored.path.startswith(prefix):
            continue
        name, _, nested = stored.path.removeprefix(prefix).partition("/")
        child_path = f"{path.rstrip('/')}/{name}"
        if nested:
            children.setdefault(name, _base_model(child_path, "directory", None))
        else:
            children[name] = _file_model(child_path, stored, writable=writable)

    if relative_path and not children:
        msg = "Folder not found."
        raise NotFoundError(msg)
    model = _base_model(path, "directory", None)
    model.update(writable=writable, format="json", content=list(children.values()))
    return model


def _base_model(path: str, model_type: str, last_modified: datetime | None) -> dict[str, Any]:
    return {
        "name": path.rstrip("/").rsplit("/", 1)[-1],
        "path": path,
        "type": model_type,
        "format": None,
        "content": None,
        "mimetype": None,
        "writable": True,
        "created": last_modified,
        "last_modified": last_modified,
        "size": None,
    }


def _model_bytes(model: dict[str, Any]) -> bytes:
    """Encode a Jupyter save model (text, base64 or notebook JSON) as file bytes."""
    model_type, model_format, content = model.get("type"), model.get("format"), model.get("content")
    if model_type == "notebook" and isinstance(content, dict):
        return (json.dumps(content, indent=1, ensure_ascii=False) + "\n").encode("utf-8")
    if model_type == "file" and model_format == "text" and isinstance(content, str):
        return content.encode("utf-8")
    if model_type == "file" and model_format == "base64" and isinstance(content, str):
        try:
            return base64.b64decode(content, validate=True)
        except (binascii.Error, ValueError) as exc:
            msg = "Upload content is not valid base64."
            raise BadRequestError(msg) from exc
    # Object storage has no folders; they appear when a file is saved inside one.
    msg = "Save a text, base64 or notebook file model."
    raise BadRequestError(msg)


def _renamed_chat(data: bytes, new_filename: str) -> bytes:
    """Update the chat name embedded in an ``.ichat`` file."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        msg = "The chat file does not contain supported text content."
        raise BadRequestError(msg) from exc
    renamed = build_renamed_ichat_content(
        {"type": "file", "format": "text", "content": text}, new_filename
    )
    return renamed["content"].encode("utf-8")


def _mimetype(path: str) -> str:
    guessed, _ = mimetypes.guess_type(path)
    return guessed or "text/plain"
