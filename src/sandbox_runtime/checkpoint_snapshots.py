"""Immutable, range-readable checkpoint snapshots inside one Runtime."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import tarfile
import time
import uuid


CHUNK_BYTES = 1024 * 1024
MAX_AGE_SECONDS = 6 * 3600


# These paths are relative to the archive, never matched by basename.
# Skip both the generated plugin tree and its cache-validity marker.
_REGENERATED=(
    ("state","home",".cache","pkg"),
    ("state","codex",".tmp","plugins"),
    ("state","codex",".tmp","plugins.sha"),
    ("state","claude","telemetry"),
)


def disposable_state(parts: tuple[str,...]) -> bool:
    if any(parts[:len(prefix)]==prefix for prefix in _REGENERATED):
        return True
    # Only the diagnostic database family is disposable. Session, thread
    # history, memory and all other databases retain their WAL and SHM.
    return (len(parts)==3 and parts[:2]==("state","codex") and
            parts[2] in {"logs_2.sqlite","logs_2.sqlite-wal","logs_2.sqlite-shm","logs_2.sqlite-journal"})


class CheckpointSnapshots:
    def __init__(self, workspace: Path, persistent: tuple[str, ...], root: Path,
                 maximum: int):
        self.workspace = workspace
        self.persistent = persistent
        self.root = root
        self.maximum = maximum
        self.lock = asyncio.Lock()

    def _directory(self) -> None:
        if self.root.is_symlink():
            raise ValueError("checkpoint_snapshot_directory_invalid")
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        info = self.root.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
                or not os.access(self.root, os.W_OK | os.X_OK)):
            raise ValueError("checkpoint_snapshot_directory_invalid")

    def _paths(self, snapshot_id: str) -> tuple[Path, Path]:
        if not re.fullmatch(r"[0-9a-f]{32}", snapshot_id):
            raise ValueError("checkpoint_snapshot_id_invalid")
        return self.root / (snapshot_id + ".tar"), self.root / (snapshot_id + ".json")

    def build_archive(self, target: Path) -> None:
        def include_safe(member: tarfile.TarInfo):
            if member.issym() or member.islnk() or member.isdev():
                return None
            parts = PurePosixPath(member.name).parts
            if disposable_state(parts):
                return None
            if len(parts) >= 2 and parts[0] == "project" and parts[1] in {
                    "assets", "artifacts", "outputs"}:
                return None
            return member

        with tarfile.open(target, "w") as archive:
            for name in self.persistent:
                archive.add(self.workspace / name, arcname=name, recursive=True,
                    filter=include_safe)

    @staticmethod
    def _describe(path: Path) -> tuple[str, list[str]]:
        # The block index is optional and bounded. The full digest remains authoritative.
        whole = hashlib.sha256()
        blocks = []
        indexed = path.stat().st_size <= 4096 * CHUNK_BYTES
        with path.open("rb") as source:
            while data := source.read(CHUNK_BYTES):
                whole.update(data)
                if indexed:
                    blocks.append(hashlib.sha256(data).hexdigest())
        return whole.hexdigest(), blocks

    def _manifest(self, snapshot_id: str) -> dict | None:
        archive, metadata = self._paths(snapshot_id)
        if not metadata.exists():
            return None
        if metadata.is_symlink() or archive.is_symlink():
            raise ValueError("checkpoint_snapshot_changed")
        value = json.loads(metadata.read_text())
        if (value.get("snapshot_id") != snapshot_id or not archive.is_file()
                or not re.fullmatch(r"[0-9a-f]{64}", str(value.get("sha256") or ""))):
            raise ValueError("checkpoint_snapshot_changed")
        info = archive.stat()
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or info.st_size != value.get("size")
                or info.st_ino != value.get("inode")
                or info.st_mtime_ns != value.get("mtime_ns")):
            raise ValueError("checkpoint_snapshot_changed")
        return value

    def _prune(self) -> None:
        cutoff = time.time() - MAX_AGE_SECONDS
        for path in self.root.iterdir():
            if (not path.is_file() or path.is_symlink() or path.suffix not in {".tar", ".json"}
                    or path.stat().st_mtime >= cutoff):
                continue
            if re.fullmatch(r"[0-9a-f]{32}\.(?:tar|json)", path.name):
                path.unlink(missing_ok=True)

    def _create(self, snapshot_id: str) -> dict:
        self._directory()
        archive, metadata = self._paths(snapshot_id)
        existing = self._manifest(snapshot_id)
        if existing:
            digest, blocks = self._describe(archive)
            if digest != existing["sha256"]:
                raise ValueError("checkpoint_snapshot_changed")
            return {**self._public(existing), "block_sha256": blocks}
        if archive.exists() or archive.is_symlink():
            if archive.is_symlink():
                raise ValueError("checkpoint_snapshot_changed")
            archive.unlink()
        self._prune()
        temporary = self.root / ("." + snapshot_id + "-" + uuid.uuid4().hex + ".tar")
        try:
            self.build_archive(temporary)
            info = temporary.stat()
            if info.st_size > self.maximum:
                raise ValueError("checkpoint_too_large")
            digest, blocks = self._describe(temporary)
            temporary.chmod(0o400)
            temporary.replace(archive)
            info = archive.stat()
            value = {"snapshot_id": snapshot_id, "size": info.st_size,
                "sha256": digest, "inode": info.st_ino, "mtime_ns": info.st_mtime_ns}
            stage = metadata.with_suffix(".json.tmp")
            stage.write_text(json.dumps(value, sort_keys=True, separators=(",", ":")))
            stage.chmod(0o400)
            stage.replace(metadata)
            return {**self._public(value), "block_sha256": blocks}
        finally:
            temporary.unlink(missing_ok=True)

    @staticmethod
    def _public(value: dict) -> dict:
        return {"snapshot_id": value["snapshot_id"], "size": value["size"],
            "sha256": value["sha256"], "chunk_bytes": CHUNK_BYTES}

    async def create(self, snapshot_id: str) -> dict:
        async with self.lock:
            return await asyncio.to_thread(self._create, snapshot_id)

    def get(self, snapshot_id: str) -> tuple[Path, dict] | None:
        self._directory()
        archive, _ = self._paths(snapshot_id)
        manifest = self._manifest(snapshot_id)
        return (archive, self._public(manifest)) if manifest else None

    async def delete(self, snapshot_id: str) -> bool:
        async with self.lock:
            self._directory()
            archive, metadata = self._paths(snapshot_id)
            existed = archive.exists() or metadata.exists()
            for path in (archive, metadata):
                if path.is_symlink():
                    raise ValueError("checkpoint_snapshot_changed")
                path.unlink(missing_ok=True)
            return existed
