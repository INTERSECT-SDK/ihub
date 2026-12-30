from uuid import uuid4

import boto3
import pytest
from moto import mock_aws

from ihub_server.core.environment import Settings
from ihub_server.services.errors import BadRequestError, NotFoundError
from ihub_server.services.project_store import S3ProjectStore, create_project_store

BUCKET = "ihub-projects"


def paths(stored_files):
    return [stored.path for stored in stored_files]


@pytest.fixture
def s3_client():
    with mock_aws():
        yield boto3.client("s3", region_name="us-east-1")


@pytest.fixture
def store(s3_client):
    project_store = S3ProjectStore(s3_client, BUCKET)
    project_store.ensure_bucket()
    return project_store


def test_ensure_bucket_creates_the_bucket_once(s3_client):
    store = S3ProjectStore(s3_client, BUCKET)

    store.ensure_bucket()
    store.ensure_bucket()

    assert [bucket["Name"] for bucket in s3_client.list_buckets()["Buckets"]] == [BUCKET]


def test_written_files_can_be_read_and_listed(store):
    project_id = uuid4()

    store.write_file(project_id, "notebook.ipynb", b"{}")
    store.write_file(project_id, "data/results.json", b"[1, 2]")

    assert store.read_file(project_id, "data/results.json") == b"[1, 2]"
    assert paths(store.list_files(project_id)) == ["data/results.json", "notebook.ipynb"]


def test_stat_and_list_report_size_and_modified_time(store):
    project_id = uuid4()
    store.write_file(project_id, "notes.txt", b"hello")

    stored = store.stat_file(project_id, "notes.txt")

    assert (stored.path, stored.size) == ("notes.txt", 5)
    assert stored.last_modified.tzinfo is not None
    assert store.list_files(project_id) == [stored]
    with pytest.raises(NotFoundError):
        store.stat_file(project_id, "missing.txt")


def test_versions_follow_file_content_and_agree_between_stat_and_list(store):
    project_id = uuid4()
    store.write_file(project_id, "notes.txt", b"one")
    first = store.stat_file(project_id, "notes.txt").version
    store.write_file(project_id, "notes.txt", b"two")
    second = store.stat_file(project_id, "notes.txt")

    assert first
    assert second.version != first
    assert [stored.version for stored in store.list_files(project_id)] == [second.version]


def test_projects_do_not_see_each_others_files(store):
    project_id, other_project_id = uuid4(), uuid4()
    store.write_file(other_project_id, "secret.txt", b"other")

    assert store.list_files(project_id) == []
    with pytest.raises(NotFoundError):
        store.read_file(project_id, "secret.txt")
    with pytest.raises(NotFoundError):
        store.stat_file(project_id, "secret.txt")


def test_deleted_file_is_no_longer_readable(store):
    project_id = uuid4()
    store.write_file(project_id, "notes.txt", b"hello")

    store.delete_file(project_id, "notes.txt")

    assert store.list_files(project_id) == []
    with pytest.raises(NotFoundError):
        store.read_file(project_id, "notes.txt")


def test_delete_project_removes_only_that_projects_files(store):
    project_id, other_project_id = uuid4(), uuid4()
    # More than one S3 delete batch (1000 keys) to cover pagination.
    for index in range(1001):
        store.write_file(project_id, f"file-{index}.txt", b"x")
    store.write_file(other_project_id, "keep.txt", b"keep")

    store.delete_project(project_id)

    assert store.list_files(project_id) == []
    assert paths(store.list_files(other_project_id)) == ["keep.txt"]


@pytest.mark.parametrize(
    "path",
    ["", "/etc/passwd", "../other/file.txt", "a/../../b", "./file.txt", "a//b", "a\\b", "a\x00b"],
)
def test_unsafe_paths_are_rejected_on_every_operation(store, path):
    project_id = uuid4()
    operations = (
        lambda: store.read_file(project_id, path),
        lambda: store.stat_file(project_id, path),
        lambda: store.write_file(project_id, path, b"x"),
        lambda: store.delete_file(project_id, path),
    )

    for operation in operations:
        with pytest.raises(BadRequestError):
            operation()


def test_from_settings_targets_the_configured_endpoint_with_path_style(monkeypatch):
    monkeypatch.setenv("PROJECT_STORE", "s3")
    monkeypatch.setenv("PROJECT_STORE_S3_ENDPOINT_URL", "http://ihub-rustfs:9000")
    monkeypatch.setenv("PROJECT_STORE_S3_ACCESS_KEY", "access")
    monkeypatch.setenv("PROJECT_STORE_S3_SECRET_KEY", "secret")
    monkeypatch.setenv("PROJECT_STORE_S3_BUCKET", "custom-bucket")

    store = S3ProjectStore.from_settings(Settings(_env_file=None))

    assert store.bucket == "custom-bucket"
    assert store.client.meta.endpoint_url == "http://ihub-rustfs:9000"
    # RustFS and most self-hosted S3 servers need path-style bucket URLs.
    assert store.client.meta.config.s3["addressing_style"] == "path"


def test_create_project_store_is_none_for_the_jupyter_store(monkeypatch):
    monkeypatch.setenv("PROJECT_STORE", "jupyter")

    assert create_project_store(Settings(_env_file=None)) is None


def test_create_project_store_builds_the_s3_store_and_its_bucket(monkeypatch):
    monkeypatch.setenv("PROJECT_STORE", "s3")
    monkeypatch.setenv("PROJECT_STORE_S3_ENDPOINT_URL", "http://ihub-rustfs:9000")
    monkeypatch.setenv("PROJECT_STORE_S3_ACCESS_KEY", "access")
    monkeypatch.setenv("PROJECT_STORE_S3_SECRET_KEY", "secret")
    ensured = []
    monkeypatch.setattr(S3ProjectStore, "ensure_bucket", lambda self: ensured.append(self.bucket))

    store = create_project_store(Settings(_env_file=None))

    assert isinstance(store, S3ProjectStore)
    assert ensured == ["ihub-projects"]
