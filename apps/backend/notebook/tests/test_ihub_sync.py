import asyncio
import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import ihub_sync

PROJECT = "11111111-2222-3333-4444-555555555555"
CLIENT = object()


class FakeClient:
    """Serves a manifest and file bytes the way the iHub contents API would."""

    def __init__(self, files):
        self.files = dict(files)  # relative path -> (version, bytes)
        self.reads = []

    def manifest(self, project_id):
        return [
            {"path": f"projects/{project_id}/{path}", "version": version}
            for path, (version, _data) in self.files.items()
        ]

    def read(self, path):
        self.reads.append(path)
        return self.files[path.split("/", 2)[2]][1]


class SyncProjectTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.project = self.root / "projects" / PROJECT

    def sync(self, client):
        ihub_sync.sync_project(client, self.root, PROJECT)

    def test_downloads_every_project_file(self):
        client = FakeClient({"nb.ipynb": ("v1", b"{}"), "data/r.csv": ("v1", b"1,2")})

        self.sync(client)

        self.assertEqual((self.project / "nb.ipynb").read_bytes(), b"{}")
        self.assertEqual((self.project / "data" / "r.csv").read_bytes(), b"1,2")

    def test_unchanged_files_are_not_downloaded_again(self):
        client = FakeClient({"nb.ipynb": ("v1", b"{}")})
        self.sync(client)
        client.reads.clear()

        self.sync(client)

        self.assertEqual(client.reads, [])

    def test_changed_files_are_downloaded_again(self):
        client = FakeClient({"nb.ipynb": ("v1", b"old")})
        self.sync(client)
        client.files["nb.ipynb"] = ("v2", b"new")

        self.sync(client)

        self.assertEqual((self.project / "nb.ipynb").read_bytes(), b"new")

    def test_local_edits_are_kept_when_the_file_changes_remotely(self):
        client = FakeClient({"nb.ipynb": ("v1", b"old")})
        self.sync(client)
        (self.project / "nb.ipynb").write_bytes(b"edited here")
        client.files["nb.ipynb"] = ("v2", b"new")

        self.sync(client)

        self.assertEqual((self.project / "nb.ipynb").read_bytes(), b"edited here")

    def test_files_that_were_never_synced_are_not_overwritten(self):
        self.project.mkdir(parents=True)
        (self.project / "nb.ipynb").write_bytes(b"already here")

        self.sync(FakeClient({"nb.ipynb": ("v1", b"remote")}))

        self.assertEqual((self.project / "nb.ipynb").read_bytes(), b"already here")

    def test_files_deleted_remotely_are_removed_unless_edited_here(self):
        client = FakeClient({"gone.txt": ("v1", b"a"), "edited.txt": ("v1", b"b")})
        self.sync(client)
        (self.project / "edited.txt").write_bytes(b"edited here")
        client.files.clear()

        self.sync(client)

        self.assertFalse((self.project / "gone.txt").exists())
        self.assertEqual((self.project / "edited.txt").read_bytes(), b"edited here")

    def test_paths_outside_the_project_are_ignored(self):
        client = FakeClient({"../escape.txt": ("v1", b"x"), "ok.txt": ("v1", b"y")})

        self.sync(client)

        self.assertFalse((self.root / "projects" / "escape.txt").exists())
        self.assertEqual((self.project / "ok.txt").read_bytes(), b"y")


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
