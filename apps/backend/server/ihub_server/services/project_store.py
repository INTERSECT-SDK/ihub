"""Server-owned project file store backed by an S3-compatible bucket (e.g. RustFS)."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Self
from uuid import UUID

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from ihub_server.core.environment import Settings
from ihub_server.services.errors import BadRequestError, NotFoundError

# S3 DeleteObjects accepts at most this many keys per request.
_DELETE_BATCH_SIZE = 1000


@dataclass(frozen=True)
class StoredFile:
    """A file's project-relative path and the metadata S3 keeps for it.

    ``version`` is the object's ETag: it changes whenever the content does, so
    sync clients can tell whether their copy is still current.
    """

    path: str
    size: int
    last_modified: datetime
    version: str


class S3ProjectStore:
    """Store project files in one bucket under ``projects/<project_id>/<path>``.

    The server is the bucket's only client, so callers must check
    ProjectPermission before calling; this class only guards paths so one
    project can never reach another project's keys.
    """

    def __init__(self, client: Any, bucket: str) -> None:
        self.client = client
        self.bucket = bucket

    @classmethod
    def from_settings(cls, settings: Settings) -> Self:
        """Build a store from the ``PROJECT_STORE_S3_*`` settings."""
        client = boto3.client(
            "s3",
            endpoint_url=settings.PROJECT_STORE_S3_ENDPOINT_URL,
            aws_access_key_id=settings.PROJECT_STORE_S3_ACCESS_KEY,
            aws_secret_access_key=settings.PROJECT_STORE_S3_SECRET_KEY,
            # Self-hosted S3 servers ignore the region but boto3 requires one.
            region_name="us-east-1",
            config=Config(s3={"addressing_style": "path"}),
        )
        return cls(client, settings.PROJECT_STORE_S3_BUCKET)

    def ensure_bucket(self) -> None:
        """Create the bucket if it does not exist yet."""
        try:
            self.client.head_bucket(Bucket=self.bucket)
        except ClientError as exc:
            if _error_code(exc) not in {"404", "NoSuchBucket"}:
                raise
            self.client.create_bucket(Bucket=self.bucket)

    def list_files(self, project_id: UUID) -> list[StoredFile]:
        """Return every file in the project, with paths relative to the project root."""
        prefix = _project_prefix(project_id)
        paginator = self.client.get_paginator("list_objects_v2")
        return [
            StoredFile(
                item["Key"].removeprefix(prefix),
                item["Size"],
                item["LastModified"],
                _version(item["ETag"]),
            )
            for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix)
            for item in page.get("Contents", [])
        ]

    def stat_file(self, project_id: UUID, path: str) -> StoredFile:
        """Return a file's metadata, or raise NotFoundError."""
        try:
            response = self.client.head_object(
                Bucket=self.bucket, Key=_object_key(project_id, path)
            )
        except ClientError as exc:
            if _error_code(exc) in {"404", "NoSuchKey"}:
                msg = "File not found."
                raise NotFoundError(msg) from exc
            raise
        return StoredFile(
            path, response["ContentLength"], response["LastModified"], _version(response["ETag"])
        )

    def read_file(self, project_id: UUID, path: str) -> bytes:
        """Return a file's bytes, or raise NotFoundError."""
        try:
            response = self.client.get_object(Bucket=self.bucket, Key=_object_key(project_id, path))
        except ClientError as exc:
            if _error_code(exc) == "NoSuchKey":
                msg = "File not found."
                raise NotFoundError(msg) from exc
            raise
        return response["Body"].read()

    def write_file(self, project_id: UUID, path: str, content: bytes) -> None:
        """Create or replace a file."""
        self.client.put_object(Bucket=self.bucket, Key=_object_key(project_id, path), Body=content)

    def delete_file(self, project_id: UUID, path: str) -> None:
        """Delete a file; deleting a missing file is not an error."""
        self.client.delete_object(Bucket=self.bucket, Key=_object_key(project_id, path))

    def delete_project(self, project_id: UUID) -> None:
        """Delete every file in the project."""
        prefix = _project_prefix(project_id)
        keys = [f"{prefix}{stored.path}" for stored in self.list_files(project_id)]
        for start in range(0, len(keys), _DELETE_BATCH_SIZE):
            batch = keys[start : start + _DELETE_BATCH_SIZE]
            self.client.delete_objects(
                Bucket=self.bucket,
                Delete={"Objects": [{"Key": key} for key in batch], "Quiet": True},
            )


def create_project_store(settings: Settings) -> S3ProjectStore | None:
    """Return the S3 store with its bucket ready, or None for ``PROJECT_STORE=jupyter``."""
    if settings.PROJECT_STORE != "s3":
        return None
    store = S3ProjectStore.from_settings(settings)
    store.ensure_bucket()
    return store


def _project_prefix(project_id: UUID) -> str:
    return f"projects/{project_id}/"


def check_relative_path(path: str) -> None:
    """Reject a project-relative path that could escape the project or is malformed."""
    segments = path.split("/")
    if any(
        segment in {"", ".", ".."} or "\\" in segment or "\x00" in segment for segment in segments
    ):
        msg = "Invalid project file path."
        raise BadRequestError(msg)


def _object_key(project_id: UUID, path: str) -> str:
    """Map a project-relative path to its key, rejecting anything that could escape it."""
    check_relative_path(path)
    return f"{_project_prefix(project_id)}{path}"


def _version(etag: str) -> str:
    """S3 returns ETags quoted, as in HTTP; the version is the bare value."""
    return etag.strip('"')


def _error_code(exc: ClientError) -> str:
    return str(exc.response.get("Error", {}).get("Code", ""))
