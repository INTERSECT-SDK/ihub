from uuid import uuid4

import boto3
import pytest
from moto import mock_aws

from ihub_server.services.project_store import S3ProjectStore
from ihub_server.tools import migrate_project_files as command
from ihub_server.tools.migrate_project_files import migrate_project_files


@pytest.fixture
def store():
    with mock_aws():
        project_store = S3ProjectStore(boto3.client("s3", region_name="us-east-1"), "ihub-projects")
        project_store.ensure_bucket()
        yield project_store


def write(path, content=b"x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def stored(store, project_id):
    return {f.path: store.read_file(project_id, f.path) for f in store.list_files(project_id)}


def test_copies_each_project_folder_into_the_store(tmp_path, store):
    project_a, project_b = uuid4(), uuid4()
    write(tmp_path / str(project_a) / "notebook.ipynb", b"{}")
    write(tmp_path / str(project_a) / "data" / "results.json", b"[1, 2]")
    write(tmp_path / str(project_b) / "README.md", b"# b")

    report = migrate_project_files(tmp_path, store)

    assert stored(store, project_a) == {"notebook.ipynb": b"{}", "data/results.json": b"[1, 2]"}
    assert stored(store, project_b) == {"README.md": b"# b"}
    assert len(report.copied) == 3


def test_leaves_files_already_in_the_store_untouched(tmp_path, store):
    project_id = uuid4()
    write(tmp_path / str(project_id) / "notebook.ipynb", b"old volume copy")
    store.write_file(project_id, "notebook.ipynb", b"newer store copy")

    report = migrate_project_files(tmp_path, store)

    assert stored(store, project_id) == {"notebook.ipynb": b"newer store copy"}
    assert report.copied == []
    assert report.already_present == [f"{project_id}/notebook.ipynb"]


def test_skips_and_reports_entries_that_are_not_project_files(tmp_path, store):
    project_id = uuid4()
    write(tmp_path / "not-a-project" / "file.txt")
    write(tmp_path / "stray.txt")
    write(tmp_path / str(project_id) / ".ipynb_checkpoints" / "notebook-checkpoint.ipynb")
    write(tmp_path / "outside.txt")
    (tmp_path / str(project_id) / "link.txt").symlink_to(tmp_path / "outside.txt")
    write(tmp_path / str(project_id) / "back\\slash.txt")
    write(tmp_path / str(project_id) / "kept.txt")

    report = migrate_project_files(tmp_path, store)

    assert stored(store, project_id) == {"kept.txt": b"x"}
    assert sorted(report.skipped) == sorted(
        [
            "not-a-project",
            "outside.txt",
            "stray.txt",
            f"{project_id}/.ipynb_checkpoints",
            f"{project_id}/back\\slash.txt",
            f"{project_id}/link.txt",
        ]
    )


def test_dry_run_reports_without_writing(tmp_path, store):
    project_id = uuid4()
    write(tmp_path / str(project_id) / "notebook.ipynb")

    report = migrate_project_files(tmp_path, store, dry_run=True)

    assert report.copied == [f"{project_id}/notebook.ipynb"]
    assert store.list_files(project_id) == []


def test_main_copies_and_prints_a_summary(tmp_path, store, monkeypatch, capsys):
    write(tmp_path / str(uuid4()) / "notebook.ipynb")
    monkeypatch.setattr(command, "create_project_store", lambda _settings: store)

    assert command.main([str(tmp_path)]) == 0
    assert "Copied 1 file" in capsys.readouterr().out


def test_main_fails_for_a_missing_source(tmp_path, capsys):
    assert command.main([str(tmp_path / "missing")]) == 1
    assert "not a directory" in capsys.readouterr().err


def test_main_fails_without_the_s3_store_configured(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(command, "create_project_store", lambda _settings: None)

    assert command.main([str(tmp_path)]) == 1
    assert "PROJECT_STORE=s3" in capsys.readouterr().err
