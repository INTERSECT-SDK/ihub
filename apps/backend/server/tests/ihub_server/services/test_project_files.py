import base64
import json
from uuid import uuid4

import boto3
import pytest
from moto import mock_aws

from ihub_server.services.errors import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    PreconditionFailedError,
)
from ihub_server.services.project_files import ProjectFileService
from ihub_server.services.project_store import S3ProjectStore

PROJECT_ID = uuid4()
ROOT = f"projects/{PROJECT_ID}"
EDITOR, VIEWER, STRANGER = "editor@example.com", "viewer@example.com", "stranger@example.com"


class FakeProjectService:
    """Owner-style editor, view-only member, and a user with no access."""

    def __init__(self):
        self.user_ids = {email: uuid4() for email in (EDITOR, VIEWER, STRANGER)}

    def resolve_user_by_email(self, email):
        return self.user_ids[email]

    def require_access(self, _project_id, user_id):
        if user_id == self.user_ids[STRANGER]:
            raise ForbiddenError("no access")

    def require_edit_access(self, _project_id, user_id):
        if user_id != self.user_ids[EDITOR]:
            raise ForbiddenError("Edit access to this project is required.")


@pytest.fixture
def files():
    with mock_aws():
        store = S3ProjectStore(boto3.client("s3", region_name="us-east-1"), "ihub-projects")
        store.ensure_bucket()
        yield ProjectFileService(FakeProjectService(), store)


def text_model(text):
    return {"type": "file", "format": "text", "content": text}


def test_saved_text_file_reads_back_as_a_jupyter_file_model(files):
    path = f"{ROOT}/notes.txt"

    saved = files.save(EDITOR, path, text_model("hello"))
    model = files.read(EDITOR, path)

    assert saved["path"] == path
    assert saved["content"] is None
    assert model["name"] == "notes.txt"
    assert model["path"] == path
    assert (model["type"], model["format"], model["content"]) == ("file", "text", "hello")
    assert model["mimetype"] == "text/plain"
    assert model["size"] == 5
    assert model["writable"] is True
    assert model["last_modified"] is not None


def test_notebooks_round_trip_as_json_models(files):
    path = f"{ROOT}/analysis.ipynb"
    notebook = {"cells": [], "metadata": {}, "nbformat": 4, "nbformat_minor": 5}

    files.save(EDITOR, path, {"type": "notebook", "format": "json", "content": notebook})
    model = files.read(EDITOR, path)

    assert (model["type"], model["format"], model["content"]) == ("notebook", "json", notebook)


def test_base64_uploads_are_stored_as_bytes_and_binary_reads_stay_base64(files):
    path = f"{ROOT}/data.json"
    raw = b"\xff\x00binary"

    files.save(
        EDITOR,
        path,
        {"type": "file", "format": "base64", "content": base64.b64encode(raw).decode()},
    )

    assert files.download(EDITOR, path) == (raw, "application/json")
    model = files.read(EDITOR, path)
    assert (model["format"], base64.b64decode(model["content"])) == ("base64", raw)


def test_metadata_only_read_omits_content_and_fails_for_missing_files(files):
    path = f"{ROOT}/notes.txt"
    files.save(EDITOR, path, text_model("hello"))

    model = files.read(EDITOR, path, content=False)

    assert (model["content"], model["format"], model["size"]) == (None, None, 5)
    with pytest.raises(NotFoundError):
        files.read(EDITOR, f"{ROOT}/missing.txt", content=False)


def test_directories_list_their_direct_children(files):
    files.save(EDITOR, f"{ROOT}/notes.txt", text_model("a"))
    files.save(EDITOR, f"{ROOT}/data/results.json", text_model("[]"))
    files.save(EDITOR, f"{ROOT}/data/raw/input.txt", text_model("b"))

    root = files.read(EDITOR, ROOT)
    data = files.read(EDITOR, f"{ROOT}/data")

    assert root["type"] == "directory"
    assert sorted((child["name"], child["type"]) for child in root["content"]) == [
        ("data", "directory"),
        ("notes.txt", "file"),
    ]
    assert sorted((child["path"], child["type"]) for child in data["content"]) == [
        (f"{ROOT}/data/raw", "directory"),
        (f"{ROOT}/data/results.json", "file"),
    ]
    assert all(child["content"] is None for child in root["content"])


def test_empty_project_root_lists_nothing_but_unknown_folders_are_missing(files):
    assert files.read(EDITOR, ROOT)["content"] == []
    with pytest.raises(NotFoundError):
        files.read(EDITOR, f"{ROOT}/nowhere")


def test_viewers_can_read_and_download_but_not_change_files(files):
    path = f"{ROOT}/notes.txt"
    files.save(EDITOR, path, text_model("hello"))

    assert files.read(VIEWER, path)["writable"] is False
    assert files.download(VIEWER, path) == (b"hello", "text/plain")
    for change in (
        lambda: files.save(VIEWER, path, text_model("changed")),
        lambda: files.rename(VIEWER, path, f"{ROOT}/renamed.txt"),
        lambda: files.delete(VIEWER, path),
    ):
        with pytest.raises(ForbiddenError):
            change()
    assert files.read(EDITOR, path)["content"] == "hello"


def test_users_without_access_cannot_read_or_list(files):
    files.save(EDITOR, f"{ROOT}/notes.txt", text_model("hello"))

    for read in (
        lambda: files.read(STRANGER, ROOT),
        lambda: files.read(STRANGER, f"{ROOT}/notes.txt"),
        lambda: files.download(STRANGER, f"{ROOT}/notes.txt"),
    ):
        with pytest.raises(ForbiddenError):
            read()


def test_rename_moves_the_file_and_refuses_to_overwrite(files):
    files.save(EDITOR, f"{ROOT}/old.txt", text_model("hello"))
    files.save(EDITOR, f"{ROOT}/taken.txt", text_model("keep"))

    renamed = files.rename(EDITOR, f"{ROOT}/old.txt", f"{ROOT}/new.txt")

    assert renamed["path"] == f"{ROOT}/new.txt"
    assert files.read(EDITOR, f"{ROOT}/new.txt")["content"] == "hello"
    with pytest.raises(NotFoundError):
        files.read(EDITOR, f"{ROOT}/old.txt")
    with pytest.raises(ConflictError):
        files.rename(EDITOR, f"{ROOT}/new.txt", f"{ROOT}/taken.txt")
    assert files.read(EDITOR, f"{ROOT}/taken.txt")["content"] == "keep"


def test_renaming_a_chat_updates_its_embedded_name(files):
    chat = {"chatName": "old.ichat", "participants": [], "messages": []}
    files.save(EDITOR, f"{ROOT}/old.ichat", text_model(json.dumps(chat)))

    files.rename(EDITOR, f"{ROOT}/old.ichat", f"{ROOT}/new.ichat")

    assert json.loads(files.read(EDITOR, f"{ROOT}/new.ichat")["content"])["chatName"] == (
        "new.ichat"
    )


def test_delete_removes_the_file_and_missing_files_are_not_found(files):
    path = f"{ROOT}/notes.txt"
    files.save(EDITOR, path, text_model("hello"))

    files.delete(EDITOR, path)

    with pytest.raises(NotFoundError):
        files.read(EDITOR, path)
    with pytest.raises(NotFoundError):
        files.delete(EDITOR, path)


@pytest.mark.parametrize(
    "path",
    [
        "notes.txt",
        "projects",
        "other/{project_id}/notes.txt",
        "projects/not-a-uuid/notes.txt",
        "projects/{upper_id}/notes.txt",
        "projects/{project_id}/../escape.txt",
    ],
)
def test_paths_outside_a_project_are_rejected(files, path):
    path = path.format(project_id=PROJECT_ID, upper_id=str(PROJECT_ID).upper())

    with pytest.raises(BadRequestError):
        files.read(EDITOR, path)


def test_folders_cannot_be_created_directly(files):
    with pytest.raises(BadRequestError):
        files.save(EDITOR, f"{ROOT}/new-folder", {"type": "directory"})


def test_file_models_carry_the_stored_version(files):
    path = f"{ROOT}/notes.txt"

    saved = files.save(EDITOR, path, text_model("hello"))
    listing = files.read(EDITOR, ROOT)

    assert saved["version"]
    assert files.read(EDITOR, path)["version"] == saved["version"]
    assert [child["version"] for child in listing["content"]] == [saved["version"]]


def test_save_with_the_current_version_replaces_the_file(files):
    path = f"{ROOT}/notes.txt"
    first = files.save(EDITOR, path, text_model("one"))

    second = files.save(EDITOR, path, text_model("two"), if_match=first["version"])

    assert second["version"] != first["version"]
    assert files.read(EDITOR, path)["content"] == "two"


@pytest.mark.parametrize("existing", [True, False])
def test_save_with_a_stale_version_is_refused_and_keeps_the_server_copy(files, existing):
    path = f"{ROOT}/notes.txt"
    if existing:
        files.save(EDITOR, path, text_model("server copy"))

    with pytest.raises(PreconditionFailedError):
        files.save(EDITOR, path, text_model("local copy"), if_match="stale-version")

    if existing:
        assert files.read(EDITOR, path)["content"] == "server copy"
    else:
        with pytest.raises(NotFoundError):
            files.read(EDITOR, path)


def test_create_only_save_refuses_an_existing_file(files):
    path = f"{ROOT}/notes.txt"
    files.save(EDITOR, path, text_model("one"), create_only=True)

    with pytest.raises(PreconditionFailedError):
        files.save(EDITOR, path, text_model("two"), create_only=True)

    assert files.read(EDITOR, path)["content"] == "one"


def test_manifest_lists_every_project_file_with_its_version(files):
    notes = files.save(EDITOR, f"{ROOT}/notes.txt", text_model("hello"))
    nested = files.save(EDITOR, f"{ROOT}/data/run 1/results.json", text_model("[1]"))

    manifest = files.manifest(VIEWER, ROOT)

    assert manifest == {
        "path": ROOT,
        "files": [
            {
                "path": nested["path"],
                "version": nested["version"],
                "size": 3,
                "last_modified": nested["last_modified"],
            },
            {
                "path": notes["path"],
                "version": notes["version"],
                "size": 5,
                "last_modified": notes["last_modified"],
            },
        ],
    }


def test_manifest_needs_view_access_and_a_project_root(files):
    with pytest.raises(ForbiddenError):
        files.manifest(STRANGER, ROOT)
    with pytest.raises(BadRequestError):
        files.manifest(EDITOR, f"{ROOT}/notes.txt")
