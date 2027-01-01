"""Unit tests for downloading, resuming, verifying, and deleting alignment models."""

from __future__ import annotations

from collections.abc import Iterator
import hashlib
import io
from pathlib import Path
import shutil
from types import SimpleNamespace
import zipfile

import httpx
import pytest

from lrcman.services.alignment import model_store
from lrcman.services.alignment.base import (
    AlignmentCancelled,
    AlignmentError,
    AlignmentTask,
    ModelFile,
)
from lrcman.services.alignment.model_store import ModelStore
from tests.alignment_fakes import LetterEngine

_CONTENT = {"big.bin": bytes(range(256)) * 20_000, "small.json": b'{"a": 1}'}


class _Engine(LetterEngine):
    files = tuple(
        ModelFile(name, f"https://models.test/{name}", len(data), hashlib.sha256(data).hexdigest())
        for name, data in _CONTENT.items()
    )


class _Server(httpx.BaseTransport):
    """Serves the model files, optionally dropping the first connections."""

    def __init__(self) -> None:
        self.content = dict(_CONTENT)
        self.drops = 0
        self.ignores_range = False
        self.requests: list[tuple[str, str | None]] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        name = request.url.path.lstrip("/")
        wanted = request.headers.get("Range")
        self.requests.append((name, wanted))
        if name not in self.content:
            return httpx.Response(404)
        data, status = self.content[name], 200
        if wanted and not self.ignores_range:
            data, status = data[int(wanted[len("bytes=") : -1]) :], 206
        dropped, self.drops = self.drops > 0, max(0, self.drops - 1)

        class Stream(httpx.SyncByteStream):
            def __iter__(self) -> Iterator[bytes]:
                yield data[: len(data) // 2]
                if dropped:
                    raise httpx.ReadError("connection lost")
                yield data[len(data) // 2 :]

        return httpx.Response(status, stream=Stream())


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(model_store, "_CHUNK_BYTES", 1 << 16)
    monkeypatch.setattr(model_store, "_wait", lambda _seconds, task: task.check())


@pytest.fixture
def server() -> _Server:
    return _Server()


@pytest.fixture
def store(tmp_path: Path, server: _Server) -> ModelStore:
    return ModelStore(tmp_path / "models", transport=server)


def _assert_installed(store: ModelStore, engine: _Engine) -> None:
    assert store.is_installed(engine)
    assert store.remaining_bytes(engine) == 0
    for name, path in store.paths(engine).items():
        assert path.read_bytes() == _CONTENT[name]
    assert not list(store.folder(engine).glob("*.part"))


def test_install_downloads_verifies_and_reports_progress(
    store: ModelStore, server: _Server
) -> None:
    engine = _Engine()
    assert not store.is_installed(engine)
    assert store.remaining_bytes(engine) == engine.download_size

    events: list[tuple[str, int, int]] = []
    store.install(engine, AlignmentTask(lambda *event: events.append(event)))
    _assert_installed(store, engine)
    downloaded = [done for stage, done, _total in events if stage == "download"]
    assert downloaded == sorted(downloaded) and downloaded[-1] == engine.download_size
    assert {total for stage, _, total in events if stage == "download"} == {
        engine.download_size
    }

    store.install(engine, AlignmentTask())
    assert len(server.requests) == len(engine.files)  # nothing is fetched twice


def test_dropped_connection_continues_where_it_stopped(
    store: ModelStore, server: _Server
) -> None:
    server.drops = 2
    store.install(_Engine(), AlignmentTask())
    _assert_installed(store, _Engine())
    offsets = [wanted for name, wanted in server.requests if name == "big.bin"]
    assert offsets[0] is None and len(offsets) == 3
    assert all(wanted.startswith("bytes=") for wanted in offsets[1:])


def test_server_without_ranges_restarts_the_file(
    store: ModelStore, server: _Server
) -> None:
    server.drops = 1
    server.ignores_range = True
    store.install(_Engine(), AlignmentTask())
    _assert_installed(store, _Engine())


def test_cancelled_download_is_kept_and_continued(
    store: ModelStore, server: _Server
) -> None:
    engine = _Engine()

    def cancel_half_way(_stage: str, done: int, total: int) -> None:
        if done > total / 2:
            task.cancel()

    task = AlignmentTask(cancel_half_way)
    with pytest.raises(AlignmentCancelled):
        store.install(engine, task)
    assert not store.is_installed(engine)
    assert 0 < store.remaining_bytes(engine) < engine.download_size / 2 + 1

    store.install(engine, AlignmentTask())
    _assert_installed(store, engine)
    assert server.requests[1][1] is not None  # asked only for the rest


@pytest.mark.parametrize("damaged", [b"x" * 100, b"x" * len(_CONTENT["big.bin"]), None])
def test_wrong_files_are_never_installed(
    store: ModelStore, server: _Server, damaged: bytes | None
) -> None:
    engine = _Engine()
    # None stands for a file that grew, such as an unexpected newer revision.
    server.content["big.bin"] = damaged if damaged is not None else _CONTENT["big.bin"] + b"x"
    with pytest.raises(AlignmentError) as caught:
        store.install(engine, AlignmentTask())
    assert caught.value.key in ("word_sync.error.checksum", "word_sync.error.download")
    assert not store.is_installed(engine)
    assert not store.paths(engine)["big.bin"].exists()

    server.content = dict(_CONTENT)
    store.remove(engine)
    store.install(engine, AlignmentTask())
    _assert_installed(store, engine)


@pytest.fixture
def archive_engine(server: _Server) -> _Engine:
    """An engine that needs one file out of an archive."""
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w", zipfile.ZIP_DEFLATED) as container:
        container.writestr("package/data.dic", _CONTENT["big.bin"])
        container.writestr("package/readme.txt", "not needed")
    data = server.content["package.whl"] = packed.getvalue()
    engine = _Engine()
    engine.files = (
        ModelFile(
            name="data.dic",
            url="https://models.test/package.whl",
            size=len(data),
            sha256=hashlib.sha256(data).hexdigest(),
            archive_member="package/data.dic",
            unpacked_size=len(_CONTENT["big.bin"]),
        ),
    )
    return engine


def test_only_the_needed_file_of_an_archive_is_kept(
    store: ModelStore, server: _Server, archive_engine: _Engine
) -> None:
    assert store.remaining_bytes(archive_engine) == len(server.content["package.whl"])
    store.install(archive_engine, AlignmentTask())
    assert store.is_installed(archive_engine)
    path = store.paths(archive_engine)["data.dic"]
    assert path.read_bytes() == _CONTENT["big.bin"]
    assert {p.name for p in path.parent.iterdir()} == {"data.dic", "installed.json"}

    path.write_bytes(b"damaged")
    assert not store.is_installed(archive_engine)


def test_cancelled_unpacking_continues_without_a_new_download(
    store: ModelStore, server: _Server, archive_engine: _Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    task = AlignmentTask()
    extract = model_store._extract

    def cancel_and_extract(*args: object) -> None:
        task.cancel()
        extract(*args)

    monkeypatch.setattr(model_store, "_extract", cancel_and_extract)
    with pytest.raises(AlignmentCancelled):
        store.install(archive_engine, task)
    assert not store.is_installed(archive_engine)
    assert [p.suffix for p in store.folder(archive_engine).iterdir()] == [".part"]

    monkeypatch.setattr(model_store, "_extract", extract)
    store.install(archive_engine, AlignmentTask())
    assert store.is_installed(archive_engine) and len(server.requests) == 1


def test_disk_space_includes_the_unpacked_file(
    store: ModelStore, archive_engine: _Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        shutil, "disk_usage", lambda _path: SimpleNamespace(free=5_000_000)
    )
    with pytest.raises(AlignmentError) as caught:
        store.install(archive_engine, AlignmentTask())
    assert caught.value.key == "word_sync.error.disk_space"


def test_missing_file_fails_at_once(store: ModelStore, server: _Server) -> None:
    del server.content["small.json"]
    with pytest.raises(AlignmentError) as caught:
        store.install(_Engine(), AlignmentTask())
    assert caught.value.key == "word_sync.error.download"
    assert len([name for name, _ in server.requests if name == "small.json"]) == 1


def test_connection_that_never_works_gives_up(
    store: ModelStore, server: _Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        server.requests.append((request.url.path, None))
        raise httpx.ConnectError("no internet")

    monkeypatch.setattr(server, "handle_request", refuse)
    with pytest.raises(AlignmentError, match="no internet") as caught:
        store.install(_Engine(), AlignmentTask())
    assert caught.value.key == "word_sync.error.download"
    assert 1 < len(server.requests) <= 5


def test_full_disk_is_detected_before_downloading(
    store: ModelStore, server: _Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        shutil, "disk_usage", lambda _path: SimpleNamespace(free=1_000_000)
    )
    with pytest.raises(AlignmentError) as caught:
        store.install(_Engine(), AlignmentTask())
    assert caught.value.key == "word_sync.error.disk_space"
    assert caught.value.detail == "5 MB"
    assert server.requests == []


def test_changed_or_deleted_files_are_downloaded_again(
    store: ModelStore, server: _Server
) -> None:
    engine = _Engine()
    store.install(engine, AlignmentTask())
    store.paths(engine)["small.json"].unlink()
    assert [file.name for file in store.missing_files(engine)] == ["small.json"]

    class NewRevision(_Engine):
        files = (ModelFile("small.json", engine.files[1].url, 8, "0" * 64),)

    store.install(engine, AlignmentTask())
    assert not store.is_installed(NewRevision())  # same size, other checksum

    store.remove(engine)
    assert not store.folder(engine).exists()
    store.remove(engine)  # nothing left to delete
