import asyncio
import base64
import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

import ihub_sync

PROJECT = "11111111-2222-3333-4444-555555555555"
CLIENT = object()


class FakeClient:
    """Serves and stores project files the way the iHub contents API would."""

    user = "dev.user@example.com"

    def __init__(self, files):
        self.files = dict(files)  # relative path -> (version, bytes)
        self.reads, self.saves, self.deletes = [], [], []
        self.rejecting = False
        self._next_version = 100

    def manifest(self, project_id):
        return [
            {"path": f"projects/{project_id}/{path}", "version": version}
            for path, (version, _data) in self.files.items()
        ]

    def read(self, path):
        self.reads.append(path)
        return self.files[_relative(path)][1]

    def save(self, path, data, *, if_match=None, create_only=False):
        if self.rejecting:
            raise ihub_sync.SaveRejected("403 Forbidden")
        relative = _relative(path)
        current = self.files.get(relative, (None, b""))[0]
        if (create_only and current) or (if_match and current != if_match):
            raise ihub_sync.PreconditionFailed(path)
        self.saves.append((relative, data, if_match, create_only))
        self._next_version += 1
        self.files[relative] = (f"v{self._next_version}", data)
        return f"v{self._next_version}"

    def delete(self, path):
        self.deletes.append(_relative(path))
        self.files.pop(_relative(path), None)


def _relative(path):
    return path.split("/", 2)[2]


class SyncProjectTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.project = self.root / "projects" / PROJECT

    def sync(self, client):
        ihub_sync.sync_project(client, self.root, PROJECT)

    def local(self, path):
        return self.project / path

    def test_downloads_every_project_file(self):
        client = FakeClient({"nb.ipynb": ("v1", b"{}"), "data/r.csv": ("v1", b"1,2")})

        self.sync(client)

        self.assertEqual(self.local("nb.ipynb").read_bytes(), b"{}")
        self.assertEqual(self.local("data/r.csv").read_bytes(), b"1,2")

    def test_a_second_sync_without_changes_makes_no_transfers(self):
        client = FakeClient({"nb.ipynb": ("v1", b"{}")})
        self.sync(client)
        client.reads.clear()

        self.sync(client)

        self.assertEqual((client.reads, client.saves, client.deletes), ([], [], []))

    def test_remote_changes_are_downloaded(self):
        client = FakeClient({"nb.ipynb": ("v1", b"old")})
        self.sync(client)
        client.files["nb.ipynb"] = ("v2", b"new")

        self.sync(client)

        self.assertEqual(self.local("nb.ipynb").read_bytes(), b"new")

    def test_new_local_files_are_created_in_the_store(self):
        client = FakeClient({})
        self.local("out/plot.png").parent.mkdir(parents=True)
        self.local("out/plot.png").write_bytes(b"png")

        self.sync(client)
        self.sync(client)

        self.assertEqual(client.saves, [("out/plot.png", b"png", None, True)])

    def test_local_edits_replace_the_version_they_started_from(self):
        client = FakeClient({"r.csv": ("v1", b"1")})
        self.sync(client)
        self.local("r.csv").write_bytes(b"2")

        self.sync(client)

        self.assertEqual(client.saves, [("r.csv", b"2", "v1", False)])
        self.assertEqual(client.files["r.csv"][1], b"2")

    def test_local_deletions_are_deleted_in_the_store(self):
        client = FakeClient({"old.txt": ("v1", b"x")})
        self.sync(client)
        self.local("old.txt").unlink()

        self.sync(client)

        self.assertEqual(client.deletes, ["old.txt"])

    def test_remote_deletions_are_deleted_locally(self):
        client = FakeClient({"gone.txt": ("v1", b"a")})
        self.sync(client)
        client.files.clear()

        self.sync(client)

        self.assertFalse(self.local("gone.txt").exists())

    def test_local_edits_to_a_file_deleted_remotely_are_uploaded_again(self):
        client = FakeClient({"keep.txt": ("v1", b"a")})
        self.sync(client)
        self.local("keep.txt").write_bytes(b"edited here")
        client.files.clear()

        self.sync(client)

        self.assertEqual(client.files["keep.txt"][1], b"edited here")

    def test_conflicting_edits_keep_both_copies(self):
        client = FakeClient({"nb.ipynb": ("v1", b"old")})
        self.sync(client)
        self.local("nb.ipynb").write_bytes(b"edited here")
        client.files["nb.ipynb"] = ("v2", b"edited remotely")

        self.sync(client)

        self.assertEqual(self.local("nb.ipynb").read_bytes(), b"edited remotely")
        self.assertEqual(client.files["nb.conflict-dev.user.ipynb"][1], b"edited here")

    def test_a_taken_conflict_name_gets_a_number(self):
        client = FakeClient({"a.txt": ("v1", b"old"), "a.conflict-dev.user.txt": ("v1", b"")})
        self.sync(client)
        self.local("a.txt").write_bytes(b"mine")
        client.files["a.txt"] = ("v2", b"theirs")

        self.sync(client)

        self.assertEqual(client.files["a.conflict-dev.user-2.txt"][1], b"mine")

    def test_files_found_before_the_first_sync_are_kept_as_conflict_copies(self):
        self.local("nb.ipynb").parent.mkdir(parents=True)
        self.local("nb.ipynb").write_bytes(b"already here")
        self.local("same.txt").write_bytes(b"same")
        client = FakeClient({"nb.ipynb": ("v1", b"remote"), "same.txt": ("v1", b"same")})

        self.sync(client)

        self.assertEqual(self.local("nb.ipynb").read_bytes(), b"remote")
        self.assertEqual(client.files["nb.conflict-dev.user.ipynb"][1], b"already here")
        self.assertNotIn("same.conflict-dev.user.txt", client.files)

    def test_local_edits_are_not_overwritten_when_uploads_are_refused(self):
        client = FakeClient({"nb.ipynb": ("v1", b"old")})
        self.sync(client)
        self.local("nb.ipynb").write_bytes(b"edited by a viewer")
        client.files["nb.ipynb"] = ("v2", b"new")
        client.rejecting = True

        self.sync(client)

        self.assertEqual(self.local("nb.ipynb").read_bytes(), b"edited by a viewer")

    def test_hidden_files_and_caches_are_not_uploaded(self):
        client = FakeClient({})
        for path in [".env", ".ipynb_checkpoints/nb-checkpoint.ipynb", "__pycache__/m.pyc"]:
            self.local(path).parent.mkdir(parents=True, exist_ok=True)
            self.local(path).write_bytes(b"x")

        self.sync(client)

        self.assertEqual(client.saves, [])

    def test_an_empty_read_only_projects_folder_is_replaced(self):
        # Compose deployments before 0.119 left a root-owned mount point here.
        (self.root / "projects").mkdir(mode=0o555)

        self.sync(FakeClient({"nb.ipynb": ("v1", b"{}")}))

        self.assertEqual(self.local("nb.ipynb").read_bytes(), b"{}")

    def test_paths_outside_the_project_are_ignored(self):
        client = FakeClient({"../escape.txt": ("v1", b"x"), "ok.txt": ("v1", b"y")})

        self.sync(client)

        self.assertFalse((self.root / "projects" / "escape.txt").exists())
        self.assertEqual(self.local("ok.txt").read_bytes(), b"y")


class SyncAllTest(unittest.TestCase):
    def test_syncs_every_project_this_server_has_synced(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ".ihub-sync").mkdir()
            for project in ("a" * 8 + "-1111-1111-1111-" + "1" * 12, PROJECT):
                (root / ".ihub-sync" / f"{project}.json").write_text("{}")

            with mock.patch.object(ihub_sync, "sync_project") as sync_project:
                ihub_sync.sync_all(CLIENT, root)

        self.assertEqual(
            sorted(call.args[2] for call in sync_project.call_args_list),
            sorted(["a" * 8 + "-1111-1111-1111-" + "1" * 12, PROJECT]),
        )


class PeriodicSyncTest(unittest.TestCase):
    def load(self, client, env=None):
        with (
            mock.patch.object(ihub_sync.IHubClient, "from_environment", return_value=client),
            mock.patch.object(ihub_sync, "PeriodicCallback") as periodic,
            mock.patch.dict("os.environ", env or {}),
        ):
            ihub_sync._load_jupyter_server_extension(mock.Mock(root_dir="/home/jovyan"))
        return periodic

    def test_starts_a_periodic_sync_when_configured(self):
        periodic = self.load(CLIENT, {"IHUB_SYNC_INTERVAL": "5"})

        self.assertEqual(periodic.call_args.args[1], 5000)
        periodic.return_value.start.assert_called_once()

    def test_does_nothing_when_sync_is_not_configured(self):
        self.load(None).assert_not_called()


class ClientErrorsTest(unittest.TestCase):
    def save_with_status(self, status):
        error = urllib.error.HTTPError("http://ihub", status, "error", {}, io.BytesIO(b""))
        client = ihub_sync.IHubClient("http://ihub", "token", "dev.user@example.com")
        with mock.patch("urllib.request.urlopen", side_effect=error):
            client.save(f"projects/{PROJECT}/a.txt", b"a", if_match="v1")

    def test_a_stale_version_is_a_precondition_failure(self):
        with self.assertRaises(ihub_sync.PreconditionFailed):
            self.save_with_status(412)

    def test_other_client_errors_reject_the_save(self):
        for status in (400, 403):
            with self.subTest(status=status), self.assertRaises(ihub_sync.SaveRejected):
                self.save_with_status(status)


class FileBytesTest(unittest.TestCase):
    def test_decodes_each_contents_format(self):
        notebook = {"cells": [], "nbformat": 4}
        cases = [
            ({"format": "json", "content": notebook}, json.dumps(notebook, indent=1) + "\n"),
            ({"format": "text", "content": "héllo"}, "héllo"),
        ]
        for model, expected in cases:
            with self.subTest(format=model["format"]):
                self.assertEqual(ihub_sync.file_bytes(model), expected.encode())

        binary = {"format": "base64", "content": base64.b64encode(b"\x00\xff").decode()}
        self.assertEqual(ihub_sync.file_bytes(binary), b"\x00\xff")


class SyncBeforeKernelTest(unittest.TestCase):
    def run_hook(self, path, client=CLIENT):
        log = mock.Mock()
        with (
            mock.patch.object(ihub_sync.IHubClient, "from_environment", return_value=client),
            mock.patch.object(ihub_sync, "sync_project") as sync_project,
        ):
            asyncio.run(ihub_sync.sync_before_kernel(path, Path("/root"), log))
        return sync_project, log

    def test_syncs_the_project_a_notebook_belongs_to(self):
        sync_project, _log = self.run_hook(f"projects/{PROJECT}/nb.ipynb")

        sync_project.assert_called_once_with(CLIENT, Path("/root"), PROJECT)

    def test_skips_paths_outside_projects(self):
        for path in ["nb.ipynb", "projects/not-a-uuid/nb.ipynb", None]:
            with self.subTest(path=path):
                sync_project, _log = self.run_hook(path)
                sync_project.assert_not_called()

    def test_skips_when_sync_is_not_configured(self):
        sync_project, _log = self.run_hook(f"projects/{PROJECT}/nb.ipynb", client=None)

        sync_project.assert_not_called()

    def test_a_failed_sync_is_logged_and_the_kernel_still_starts(self):
        log = mock.Mock()
        with (
            mock.patch.object(ihub_sync.IHubClient, "from_environment", return_value=object()),
            mock.patch.object(ihub_sync, "sync_project", side_effect=OSError("unreachable")),
        ):
            asyncio.run(
                ihub_sync.sync_before_kernel(f"projects/{PROJECT}/nb.ipynb", Path("/"), log)
            )

        log.warning.assert_called_once()


if __name__ == "__main__":
    unittest.main()
