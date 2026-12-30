"""Project files in the S3 project store, read through the API the way the Hub does."""

import json

from browser import Browser

# Encoded as the Hub's buildProjectContentsReadUrl does (see
# apps/frontend/hub/src/app/project/project-file-path.test.ts): each path
# segment is percent-encoded, so a literal "%" in a name arrives as "%25".
FOLDER = "nested%20folder"
FILE = "literal%2523name.json"
JUPYTER_USER = "it.user%40example.com"
FILE_CONTENT = '{"ok": true}'


def contents_url(action: str, path: str) -> str:
    return f"/api/v1/contents/{action}/{path}?jupyter_user={JUPYTER_USER}"


def test_hub_reads_a_saved_project_file(authenticated_browser: Browser) -> None:
    project = authenticated_browser.post_json("/api/v1/projects/", {"name": "IT project files"})
    assert project.status == 201, project.text
    root = f"projects/{json.loads(project.text)['id']}"
    file_path = f"{root}/{FOLDER}/{FILE}"
    saved = authenticated_browser.put_json(
        contents_url("save", file_path),
        {"type": "file", "format": "text", "content": FILE_CONTENT},
    )
    assert saved.status == 200, saved.text

    read = authenticated_browser.get(contents_url("read", file_path))
    folder = authenticated_browser.get(contents_url("read", f"{root}/{FOLDER}"))
    project_root = authenticated_browser.get(contents_url("read", root))

    assert read.status == 200, read.text
    assert json.loads(read.text)["content"] == FILE_CONTENT
    assert folder.status == 200, folder.text
    assert [item["name"] for item in json.loads(folder.text)["content"]] == ["literal%23name.json"]
    assert project_root.status == 200, project_root.text
    assert [(item["name"], item["type"]) for item in json.loads(project_root.text)["content"]] == [
        ("nested folder", "directory")
    ]


def test_sync_saves_follow_versions_and_the_manifest_lists_them(
    authenticated_browser: Browser,
) -> None:
    project = authenticated_browser.post_json("/api/v1/projects/", {"name": "IT sync"})
    root = f"projects/{json.loads(project.text)['id']}"
    path = f"{root}/notes.txt"

    def save(text: str, headers: dict[str, str]):
        return authenticated_browser.put_json(
            contents_url("save", path),
            {"type": "file", "format": "text", "content": text},
            headers=headers,
        )

    created = save("one", {"If-None-Match": "*"})
    version = json.loads(created.text)["version"]
    replaced = save("two", {"If-Match": version})
    stale = save("three", {"If-Match": version})
    manifest = authenticated_browser.get(f"/api/v1/contents/manifest/{root}")

    assert created.status == 200, created.text
    assert replaced.status == 200, replaced.text
    assert stale.status == 412, stale.text
    assert manifest.status == 200, manifest.text
    assert [(entry["path"], entry["version"]) for entry in json.loads(manifest.text)["files"]] == [
        (path, json.loads(replaced.text)["version"])
    ]
