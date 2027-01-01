"""On-demand, resumable, checksum-verified downloads of alignment models."""

from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
import shutil
import time
import zipfile

import httpx

from lrcman.core.settings import get_config_dir
from lrcman.services.alignment.base import (
    AlignmentEngine,
    AlignmentError,
    AlignmentTask,
    ModelFile,
)

logger = logging.getLogger(__name__)

_CHUNK_BYTES = 1 << 20
_MAX_ATTEMPTS = 4
_INDEX_NAME = "installed.json"


class ModelStore:
    """Keeps each engine's model files in its own folder below ``root``."""

    def __init__(
        self,
        root: Path | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._root = root if root is not None else get_config_dir() / "models"
        self._transport = transport

    def folder(self, engine: AlignmentEngine) -> Path:
        """Return the folder holding the engine's files (it may not exist yet)."""
        return self._root / engine.engine_id

    def paths(self, engine: AlignmentEngine) -> dict[str, Path]:
        """Return the location of each model file, keyed by file name."""
        return {file.name: self.folder(engine) / file.name for file in engine.files}

    def missing_files(self, engine: AlignmentEngine) -> list[ModelFile]:
        """Return the files that still have to be downloaded."""
        verified = self._read_index(engine)
        return [
            file
            for file in engine.files
            if verified.get(file.name) != file.sha256
            or not _has_size(self.folder(engine) / file.name, file.stored_size)
        ]

    def is_installed(self, engine: AlignmentEngine) -> bool:
        """Return True when every model file was downloaded and verified."""
        return not self.missing_files(engine)

    def remaining_bytes(self, engine: AlignmentEngine) -> int:
        """Return how much is left to download, continuing partial downloads."""
        folder = self.folder(engine)
        return sum(
            max(0, file.size - _size_of(self._part_path(folder, file)))
            for file in self.missing_files(engine)
        )

    def install(self, engine: AlignmentEngine, task: AlignmentTask) -> None:
        """Download whatever is missing, continuing interrupted downloads."""
        missing = self.missing_files(engine)
        if not missing:
            return
        folder = self.folder(engine)
        total = sum(file.size for file in missing)
        try:
            folder.mkdir(parents=True, exist_ok=True)
            needed = self.remaining_bytes(engine) + sum(f.unpacked_size for f in missing)
            if shutil.disk_usage(folder).free < needed:
                raise AlignmentError("word_sync.error.disk_space", f"{needed / 1e6:.0f} MB")
            done = 0
            with httpx.Client(
                transport=self._transport,
                follow_redirects=True,
                timeout=httpx.Timeout(10.0, connect=15.0),
                # Byte ranges must refer to the plain file, not a compressed one.
                headers={"Accept-Encoding": "identity"},
            ) as client:
                for file in missing:
                    self._install_file(client, folder, file, task, done, total)
                    self._write_index(engine, file)
                    done += file.size
        except OSError as exc:
            logger.exception("Storing model files failed (engine=%s)", engine.engine_id)
            raise AlignmentError("word_sync.error.storage", str(exc)) from exc
        logger.info("Installed alignment model %s in %s", engine.engine_id, folder)

    def remove(self, engine: AlignmentEngine) -> None:
        """Delete the engine's downloaded files, including partial downloads."""
        folder = self.folder(engine)
        if not folder.exists():
            return
        try:
            shutil.rmtree(folder)
        except OSError as exc:
            raise AlignmentError("word_sync.error.storage", str(exc)) from exc

    def _install_file(
        self,
        client: httpx.Client,
        folder: Path,
        file: ModelFile,
        task: AlignmentTask,
        done: int,
        total: int,
    ) -> None:
        part = self._part_path(folder, file)
        if _size_of(part) > file.size:
            part.unlink()
        failures = 0
        while (received := _size_of(part)) < file.size:
            try:
                self._fetch(client, part, file, received, task, done, total)
            except httpx.HTTPError as exc:
                # Continue after a dropped connection, and count only attempts
                # that did not make any progress.
                failures = 1 if _size_of(part) > received else failures + 1
                logger.warning("Download of %s interrupted: %r", file.name, exc)
                if not isinstance(exc, httpx.TransportError) or failures >= _MAX_ATTEMPTS:
                    raise AlignmentError(
                        "word_sync.error.download", str(exc) or type(exc).__name__
                    ) from exc
                _wait(failures, task)

        task.report("verify")
        if _sha256(part, task) != file.sha256 or not _has_size(part, file.size):
            part.unlink()
            raise AlignmentError("word_sync.error.checksum", file.name)
        if file.archive_member:
            _extract(part, file, folder / file.name, task)
        else:
            os.replace(part, folder / file.name)

    @staticmethod
    def _fetch(
        client: httpx.Client,
        part: Path,
        file: ModelFile,
        received: int,
        task: AlignmentTask,
        done: int,
        total: int,
    ) -> None:
        headers = {"Range": f"bytes={received}-"} if received else {}
        with client.stream("GET", file.url, headers=headers) as response:
            response.raise_for_status()
            if response.status_code != httpx.codes.PARTIAL_CONTENT:
                received = 0  # The server sends the file from the beginning.
            with part.open("ab" if received else "wb") as out:
                for chunk in response.iter_bytes(_CHUNK_BYTES):
                    out.write(chunk)
                    received += len(chunk)
                    if received > file.size:
                        break  # Not the pinned file; the checksum rejects it.
                    task.report("download", done + received, total)
        if received < file.size:
            raise httpx.ReadError("The server ended the download too early.")

    @staticmethod
    def _part_path(folder: Path, file: ModelFile) -> Path:
        # The checksum keeps partial downloads of different revisions apart.
        return folder / f"{file.name}.{file.sha256[:8]}.part"

    def _read_index(self, engine: AlignmentEngine) -> dict[str, str]:
        """Return the verified checksum recorded for each installed file."""
        try:
            raw = (self.folder(engine) / _INDEX_NAME).read_text(encoding="utf-8")
            data = json.loads(raw)
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _write_index(self, engine: AlignmentEngine, file: ModelFile) -> None:
        index = {**self._read_index(engine), file.name: file.sha256}
        path = self.folder(engine) / _INDEX_NAME
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(index, indent=2), encoding="utf-8")
        os.replace(temporary, path)


def _size_of(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _has_size(path: Path, size: int) -> bool:
    return path.is_file() and _size_of(path) == size


def _extract(archive: Path, file: ModelFile, target: Path, task: AlignmentTask) -> None:
    """Replace a verified archive with the one file that is needed from it."""
    temporary = target.with_name(f"{target.name}.tmp")
    try:
        with (
            zipfile.ZipFile(archive) as container,
            container.open(file.archive_member) as source,
            temporary.open("wb") as out,
        ):
            while chunk := source.read(_CHUNK_BYTES):
                task.check()
                out.write(chunk)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    archive.unlink()


def _sha256(path: Path, task: AlignmentTask) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(_CHUNK_BYTES):
            task.check()
            digest.update(chunk)
    return digest.hexdigest()


def _wait(seconds: float, task: AlignmentTask) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        task.check()
        time.sleep(0.1)
