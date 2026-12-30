"""Copy project files from the shared ``ihub_projects`` volume into the S3 project store.

Run once before switching a deployment to ``PROJECT_STORE=s3``. Reruns are safe: files
already in the store are left as they are, so edits made after the switch are kept.
"""

import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path
from uuid import UUID

from ihub_server.core.environment import settings
from ihub_server.services.errors import BadRequestError
from ihub_server.services.project_store import (
    S3ProjectStore,
    check_relative_path,
    create_project_store,
)

# Jupyter's autosave copies; the store has no use for them.
_CHECKPOINTS_DIR = ".ipynb_checkpoints"


@dataclass
class MigrationReport:
    """Volume-relative paths grouped by what happened to them."""

    copied: list[str] = field(default_factory=list)
    already_present: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


def migrate_project_files(
    source: Path, store: S3ProjectStore, *, dry_run: bool = False
) -> MigrationReport:
    """Copy ``<source>/<project_uuid>/**`` to the store's ``projects/<project_uuid>/**``.

    Entries that are not project folders, checkpoint folders, symlinks and paths the
    store would reject are skipped and reported rather than copied.
    """
    report = MigrationReport()
    for entry in sorted(source.iterdir()):
        project_id = _project_id(entry)
        if project_id is None:
            report.skipped.append(entry.name)
            continue
        existing = {stored.path for stored in store.list_files(project_id)}
        for path in _project_files(entry, source, report):
            relative = path.relative_to(entry).as_posix()
            label = f"{entry.name}/{relative}"
            try:
                check_relative_path(relative)
            except BadRequestError:
                report.skipped.append(label)
                continue
            if relative in existing:
                report.already_present.append(label)
                continue
            if not dry_run:
                store.write_file(project_id, relative, path.read_bytes())
            report.copied.append(label)
    return report


def _project_id(entry: Path) -> UUID | None:
    if entry.is_symlink() or not entry.is_dir():
        return None
    try:
        return UUID(entry.name)
    except ValueError:
        return None


def _project_files(root: Path, source: Path, report: MigrationReport) -> list[Path]:
    """Return regular files under ``root``, reporting the entries left out."""
    files = []
    for path in sorted(root.iterdir()):
        if path.is_symlink() or path.name == _CHECKPOINTS_DIR:
            report.skipped.append(path.relative_to(source).as_posix())
        elif path.is_dir():
            files.extend(_project_files(path, source, report))
        elif path.is_file():
            files.append(path)
    return files


def main(argv: list[str] | None = None) -> int:
    """Run the migration and return a process exit status."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("source", type=Path, help="mount point of the ihub_projects volume")
    parser.add_argument("--dry-run", action="store_true", help="report without writing")
    args = parser.parse_args(argv)

    if not args.source.is_dir():
        print(f"{args.source} is not a directory.", file=sys.stderr)
        return 1
    store = create_project_store(settings)
    if store is None:
        print("Set PROJECT_STORE=s3 and the PROJECT_STORE_S3_* settings.", file=sys.stderr)
        return 1
    report = migrate_project_files(args.source, store, dry_run=args.dry_run)

    verb = "Would copy" if args.dry_run else "Copied"
    print(f"{verb} {len(report.copied)} file(s); {len(report.already_present)} already present.")
    for label in report.skipped:
        print(f"Skipped {label}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
