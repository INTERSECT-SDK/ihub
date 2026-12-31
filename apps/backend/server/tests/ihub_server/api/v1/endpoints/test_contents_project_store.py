"""Contents endpoints under PROJECT_STORE=s3: files go to the store, never to Jupyter."""

import base64
from uuid import UUID

import boto3
import pytest
from moto import mock_aws

import ihub_server.api.v1.endpoints.contents as contents_endpoint
from ihub_server.api.deps import (
    Principal,
    get_content_service,
    get_jupyterhub_service,
    get_principal,
    get_project_file_service,
    get_project_service,
)
from ihub_server.services.errors import ForbiddenError
from ihub_server.services.project_files import ProjectFileService
from ihub_server.services.project_store import S3ProjectStore

PROJECT_ID = UUID("11111111-1111-4111-8111-111111111111")
ROOT = f"projects/{PROJECT_ID}"
EDITOR, VIEWER = "editor@example.com", "viewer@example.com"
CONTENTS = "/api/v1/contents"


class FakeProjectService:
    user_ids = {
        EDITOR: UUID("22222222-2222-4222-8222-222222222222"),
        VIEWER: UUID("33333333-3333-4333-8333-333333333333"),
    }

    def resolve_user_by_email(self, email):
        return self.user_ids[email]

    def require_access(self, _project_id, _user_id):
        return None

    def require_edit_access(self, _project_id, user_id):
        if user_id != self.user_ids[EDITOR]:
            raise ForbiddenError("Edit access to this project is required.")


class NoJupyter:
    """Fails the test if the S3 path reaches Jupyter in any way."""

    def __getattr__(self, name):
        pytest.fail(f"PROJECT_STORE=s3 must not call Jupyter ({name})")


@pytest.fixture
def as_user(app):
    with mock_aws():
        store = S3ProjectStore(boto3.client("s3", region_name="us-east-1"), "ihub-projects")
        store.ensure_bucket()
        project_files = ProjectFileService(FakeProjectService(), store)
        app.dependency_overrides[get_project_file_service] = lambda: project_files
        app.dependency_overrides[get_project_service] = FakeProjectService
        app.dependency_overrides[get_content_service] = NoJupyter
        app.dependency_overrides[get_jupyterhub_service] = NoJupyter

        def sign_in(email):
            app.dependency_overrides[get_principal] = lambda: Principal(
                subject_id=email, email=email
            )
            app.dependency_overrides[contents_endpoint.get_upload_user] = lambda: {
                "subject_id": email,
                "email": email,
                "role": "user",
            }
            return {"jupyter_user": email}

        yield sign_in
    app.dependency_overrides.clear()


def upload(client, params, path, data, *, overwrite=False):
    return client.put(
        f"{CONTENTS}/save/{path}",
        params={**params, "overwrite": str(overwrite).lower()},
        json={"type": "file", "format": "base64", "content": base64.b64encode(data).decode()},
    )


def test_upload_then_download_and_list_without_a_jupyter_token(client, as_user):
    params = as_user(EDITOR)

    uploaded = upload(client, params, f"{ROOT}/data.json", b'{"a": 1}')
    downloaded = client.get(f"{CONTENTS}/download/{ROOT}/data.json", params=params)
    listing = client.get(f"{CONTENTS}/files/{ROOT}", params=params)

    assert uploaded.status_code == 200
    assert downloaded.status_code == 200
    assert downloaded.content == b'{"a": 1}'
    assert downloaded.headers["content-type"].startswith("application/json")
    assert 'filename="data.json"' in downloaded.headers["content-disposition"]
    assert [child["name"] for child in listing.json()["content"]] == ["data.json"]


def test_upload_refuses_to_replace_a_file_unless_overwrite_is_set(client, as_user):
    params = as_user(EDITOR)
    upload(client, params, f"{ROOT}/data.json", b"[1]")

    refused = upload(client, params, f"{ROOT}/data.json", b"[2]")
    replaced = upload(client, params, f"{ROOT}/data.json", b"[3]", overwrite=True)

    assert refused.status_code == 409
    assert replaced.status_code == 200
    read = client.get(f"{CONTENTS}/read/{ROOT}/data.json", params=params)
    assert read.json()["content"] == "[3]"


def test_read_without_content_returns_metadata_only(client, as_user):
    params = as_user(EDITOR)
    upload(client, params, f"{ROOT}/notes.txt", b"hello")

    response = client.get(f"{CONTENTS}/read/{ROOT}/notes.txt", params={**params, "content": "0"})

    assert response.status_code == 200
    assert (response.json()["content"], response.json()["size"]) == (None, 5)


def test_rename_and_delete_change_the_stored_files(client, as_user):
    params = as_user(EDITOR)
    upload(client, params, f"{ROOT}/old.txt", b"hello")

    renamed = client.patch(
        f"{CONTENTS}/rename/{ROOT}/old.txt", params=params, json={"path": f"{ROOT}/new.txt"}
    )
    deleted = client.delete(f"{CONTENTS}/delete/{ROOT}/new.txt", params=params)
    missing = client.get(f"{CONTENTS}/read/{ROOT}/new.txt", params=params)

    assert renamed.status_code == 200
    assert renamed.json()["path"] == f"{ROOT}/new.txt"
    assert deleted.status_code == 200
    assert missing.status_code == 404


def test_viewers_can_read_but_not_change_project_files(client, as_user):
    upload(client, as_user(EDITOR), f"{ROOT}/notes.txt", b"hello")
    params = as_user(VIEWER)

    read = client.get(f"{CONTENTS}/read/{ROOT}/notes.txt", params=params)
    saved = client.put(
        f"{CONTENTS}/save/{ROOT}/notes.txt",
        params=params,
        json={"type": "file", "format": "text", "content": "changed"},
    )
    deleted = client.delete(f"{CONTENTS}/delete/{ROOT}/notes.txt", params=params)

    assert (read.status_code, read.json()["writable"]) == (200, False)
    assert saved.status_code == 403
    assert deleted.status_code == 403


def test_paths_outside_a_project_are_rejected(client, as_user):
    params = as_user(EDITOR)

    response = client.get(f"{CONTENTS}/read/notes/readme.txt", params=params)

    assert response.status_code == 400


def test_jupyter_user_must_still_match_the_signed_in_user(client, as_user):
    as_user(EDITOR)

    response = client.get(f"{CONTENTS}/read/{ROOT}/notes.txt", params={"jupyter_user": VIEWER})

    assert response.status_code == 403


def save_text(client, params, path, text, headers=None):
    return client.put(
        f"{CONTENTS}/save/{path}",
        params=params,
        json={"type": "file", "format": "text", "content": text},
        headers=headers or {},
    )


def test_conditional_saves_refuse_stale_versions_with_412(client, as_user):
    params = as_user(EDITOR)
    path = f"{ROOT}/notes.txt"
    created = save_text(client, params, path, "one", {"If-None-Match": "*"})
    version = created.json()["version"]

    recreated = save_text(client, params, path, "again", {"If-None-Match": "*"})
    replaced = save_text(client, params, path, "two", {"If-Match": version})
    stale = save_text(client, params, path, "three", {"If-Match": version})

    assert created.status_code == 200
    assert recreated.status_code == 412
    assert replaced.status_code == 200
    assert stale.status_code == 412
    read = client.get(f"{CONTENTS}/read/{ROOT}/notes.txt", params=params)
    assert (read.json()["content"], read.json()["version"]) == ("two", replaced.json()["version"])


def test_manifest_lists_project_files_with_versions(client, as_user):
    params = as_user(EDITOR)
    saved = save_text(client, params, f"{ROOT}/data/notes.txt", "hello").json()

    response = client.get(f"{CONTENTS}/manifest/{ROOT}")

    assert response.status_code == 200
    assert response.json()["files"] == [
        {
            "path": f"{ROOT}/data/notes.txt",
            "version": saved["version"],
            "size": 5,
            "last_modified": saved["last_modified"],
        }
    ]


class FakeHub:
    """JupyterHub that knows one notebook-pod token, owned by the editor."""

    async def get_token_owner(self, token):
        return EDITOR if token == "pod-token" else None


@pytest.fixture
def hub_token(app, as_user):
    """Signed out (no session) with a JupyterHub that can identify pod tokens."""
    as_user(EDITOR)
    app.dependency_overrides.pop(get_principal)
    app.dependency_overrides[contents_endpoint.get_upload_user] = lambda: None
    app.dependency_overrides[get_jupyterhub_service] = FakeHub
    return {"jupyter_user": EDITOR}


@pytest.mark.parametrize("scheme", ["token", "Bearer"])
def test_sync_routes_accept_a_jupyterhub_token_without_a_session(client, hub_token, scheme):
    headers = {"Authorization": f"{scheme} pod-token"}
    path = f"{ROOT}/notes.txt"

    saved = save_text(client, hub_token, path, "hello", headers)
    read = client.get(f"{CONTENTS}/read/{path}", params=hub_token, headers=headers)
    manifest = client.get(f"{CONTENTS}/manifest/{ROOT}", headers=headers)
    deleted = client.delete(f"{CONTENTS}/delete/{path}", params=hub_token, headers=headers)

    assert saved.status_code == 200
    assert read.json()["content"] == "hello"
    assert [entry["path"] for entry in manifest.json()["files"]] == [path]
    assert deleted.status_code == 200


def test_sync_routes_refuse_missing_or_unknown_tokens(client, hub_token):
    unknown = client.get(
        f"{CONTENTS}/manifest/{ROOT}", headers={"Authorization": "token not-a-pod-token"}
    )
    missing = client.get(f"{CONTENTS}/manifest/{ROOT}")

    assert unknown.status_code == 401
    assert missing.status_code == 401


def test_other_contents_routes_do_not_accept_a_jupyterhub_token(client, hub_token):
    headers = {"Authorization": "token pod-token"}

    download = client.get(
        f"{CONTENTS}/download/{ROOT}/notes.txt", params=hub_token, headers=headers
    )
    rename = client.patch(
        f"{CONTENTS}/rename/{ROOT}/notes.txt",
        params=hub_token,
        headers=headers,
        json={"path": f"{ROOT}/renamed.txt"},
    )

    assert download.status_code == 401
    assert rename.status_code == 401


def upload_png(client, params, headers=None, data=b"\x89PNG"):
    return client.put(
        f"{CONTENTS}/save/{ROOT}/plot.png",
        params={**params, "overwrite": "true"},
        json={"type": "file", "format": "base64", "content": base64.b64encode(data).decode()},
        headers=headers or {},
    )


def test_sync_uploads_may_save_any_file_type(client, hub_token):
    response = upload_png(client, hub_token, {"Authorization": "token pod-token"})

    assert response.status_code == 200
    assert response.json()["path"] == f"{ROOT}/plot.png"


def test_browser_uploads_keep_the_file_type_allowlist(client, as_user):
    response = upload_png(client, as_user(EDITOR))

    assert response.status_code == 400
    assert "Unsupported file extension" in response.json()["detail"]


def test_sync_uploads_keep_the_size_limit(client, hub_token, monkeypatch):
    monkeypatch.setattr(contents_endpoint, "PROJECT_FILE_UPLOAD_MAX_BYTES", 2)

    response = upload_png(client, hub_token, {"Authorization": "token pod-token"})

    assert response.status_code == 400
    assert "size limit" in response.json()["detail"]
