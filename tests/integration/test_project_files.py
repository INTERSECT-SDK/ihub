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
