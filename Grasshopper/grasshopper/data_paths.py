"""Resolve persistent storage and copy legacy agent data before an upgrade.

Run ``python -m grasshopper.data_paths --legacy-dir PATH`` before removing an
old agent. This module uses only the standard library and never deletes data.
"""

import argparse
import filecmp
import hashlib
import json
import logging
import os
import shutil
import tempfile
from pathlib import Path
from typing import Optional

_log = logging.getLogger(__name__)


def resolve_data_dir(configured: Optional[str] = None) -> Path:
    """Explicit config overrides the environment and the VOLTTRON default."""
    selected = configured or os.environ.get("GRASSHOPPER_DATA_DIR") or None
    if selected is None:
        home = os.environ.get("VOLTTRON_HOME") or "~/.volttron"
        selected = os.path.join(home, "grasshopper-data")
    return Path(os.path.expandvars(selected)).expanduser().resolve()


def legacy_data_dir(working_dir: Path) -> Path:
    """Return the directory used by installations before persistent storage."""
    return working_dir / f"{working_dir.name}.agent-data"


def _copy_file(source: Path, destination: Path) -> None:
    """Publish a complete copy atomically, without replacing an existing file."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as output:
            temporary = Path(output.name)
            with source.open("rb") as original:
                shutil.copyfileobj(original, output)
            output.flush()
            os.fsync(output.fileno())
        shutil.copystat(source, temporary)
        os.link(temporary, destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def migrate_legacy_data(source: Path, destination: Path) -> int:
    """Copy legacy files, retaining conflicting versions in ``legacy-imports``.

    Existing destination files win. Identical files are skipped, making retries
    idempotent. Stop the old agent before migration so its files remain stable.
    Errors propagate: callers must not remove an old agent after a failed copy.
    """
    source, destination = Path(source).absolute(), Path(destination).resolve()
    if not source.exists():
        return 0
    if source.is_symlink():
        raise ValueError(f"Legacy data directory must not be a symlink: {source}")
    source = source.resolve()
    if source == destination:
        return 0
    if source in destination.parents or destination in source.parents:
        raise ValueError("Legacy and persistent data directories must not contain each other")
    if not source.is_dir():
        raise ValueError(f"Legacy data path is not a directory: {source}")
    entries = sorted(source.rglob("*"))
    if any(entry.is_symlink() or not (entry.is_file() or entry.is_dir()) for entry in entries):
        raise ValueError("Legacy data contains a symlink or special file; preserve it before migration")
    source_id = hashlib.sha256(str(source).encode()).hexdigest()[:16]
    checksums = {
        str(entry.relative_to(source)): hashlib.sha256(entry.read_bytes()).hexdigest()
        for entry in entries if entry.is_file()
    }
    marker = destination / ".legacy-migrations" / f"{source_id}.json"
    previous = json.loads(marker.read_text()) if marker.is_file() else {}
    if not isinstance(previous, dict):
        raise ValueError(f"Invalid migration record: {marker}")
    copied = 0
    for entry in entries:
        relative = entry.relative_to(source)
        target = destination / relative
        if entry.is_dir():
            if target.exists() and not target.is_dir():
                raise FileExistsError(f"Legacy directory conflicts with persistent file: {target}")
            target.mkdir(parents=True, exist_ok=True)
            continue
        if previous.get(str(relative)) == checksums[str(relative)]:
            # Do not resurrect scans deliberately uploaded/deleted after import.
            continue
        if target.exists():
            if target.is_file() and filecmp.cmp(entry, target, shallow=False):
                continue
            digest = checksums[str(relative)]
            target = destination / "legacy-imports" / source_id / digest / relative
            if target.is_file() and filecmp.cmp(entry, target, shallow=False):
                continue
            _log.warning("Preserving conflicting legacy data in %s", target)
        try:
            _copy_file(entry, target)
        except FileExistsError:
            if not target.is_file() or not filecmp.cmp(entry, target, shallow=False):
                raise
        if not filecmp.cmp(entry, target, shallow=False):
            raise OSError(f"Legacy file changed during migration: {entry}; stop the old agent and retry")
        copied += 1
    marker.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", dir=marker.parent, delete=False) as output:
            temporary = Path(output.name)
            json.dump(checksums, output, sort_keys=True)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, marker)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return copied


def prepare_data_dir(destination: Path, *legacy_paths: Path) -> Path:
    """Migrate before creating default settings, so legacy settings are retained."""
    destination = Path(destination).resolve()
    for source in legacy_paths:
        migrate_legacy_data(source, destination)
    destination.mkdir(parents=True, exist_ok=True)
    for folder in ("ttl", "network_config", "compare"):
        (destination / folder).mkdir(exist_ok=True)
    return destination


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--legacy-dir", type=Path, required=True, help="Existing agent data directory")
    parser.add_argument("--data-dir", help="Persistent destination; defaults to GRASSHOPPER_DATA_DIR or VOLTTRON_HOME/grasshopper-data")
    args = parser.parse_args()
    if not args.legacy_dir.is_dir():
        parser.error("--legacy-dir must identify an existing directory")
    try:
        destination = prepare_data_dir(resolve_data_dir(args.data_dir), args.legacy_dir)
    except (OSError, ValueError) as error:
        parser.exit(1, f"Migration failed; keep the old agent and its data: {error}\n")
    print(f"Legacy data copied to {destination}. Original files were preserved.")


if __name__ == "__main__":
    main()
