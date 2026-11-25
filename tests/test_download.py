"""Tests for :mod:`humblebundle.download`.

Every test runs against an in-memory byte stream, so the suite never touches
the network: no CDN, no signed URL, no cookie.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest

from humblebundle import (
    ChecksumMismatchError,
    DownloadedFile,
    Downloader,
    DownloadError,
    DownloadFile,
    DownloadManifest,
    DownloadProgress,
    DownloadReport,
    DownloadStatus,
    FetchError,
    HumbleBundleClient,
)
from humblebundle.download import select_files


def make_file(
    filename: str = "book.pdf",
    *,
    url: str | None = "https://cdn/book.pdf",
    torrent_url: str | None = None,
    md5: str | None = None,
    sha1: str | None = None,
    size_bytes: int | None = None,
) -> DownloadFile:
    """Build one manifest entry."""
    return DownloadFile(
        name="PDF",
        filename=filename,
        url=url,
        torrent_url=torrent_url,
        md5=md5,
        sha1=sha1,
        size_bytes=size_bytes,
    )


def make_manifest(*files: DownloadFile) -> DownloadManifest:
    """Build a manifest for the given files."""
    return DownloadManifest(item_id="item-1", title="Book", files=files, raw={})


def chunks(*payloads: bytes) -> Any:
    """Return a stream factory that yields ``payloads`` for any URL."""

    def factory(url: str) -> Iterator[bytes]:
        return iter(payloads)

    return factory


def broken(*payloads: bytes, error: Exception) -> Any:
    """Return a stream factory that yields ``payloads`` and then raises."""

    def factory(url: str) -> Iterator[bytes]:
        yield from payloads
        raise error

    return factory


class StubTransport:
    """A client transport whose ``iter_bytes`` never leaves the process."""

    timeout = 30.0
    retries = 0

    def __init__(self, *payloads: bytes) -> None:
        self.payloads = payloads
        self.urls: list[str] = []

    def iter_bytes(self, url: str, *, chunk_size: int = 1 << 16) -> Iterator[bytes]:
        self.urls.append(url)
        yield from self.payloads


class FakeClient:
    """The slice of a client a downloader needs, without any I/O."""

    def __init__(self, manifest: DownloadManifest, *payloads: bytes) -> None:
        self.manifest = manifest
        self.http = StubTransport(*payloads)
        self.calls: list[tuple[Any, ...]] = []

    def download_manifest(
        self,
        item_or_id: Any,
        *,
        download_key: str | None = None,
        platform: str | None = None,
    ) -> DownloadManifest:
        self.calls.append(("download_manifest", item_or_id, download_key, platform))
        return self.manifest


# -- writing ---------------------------------------------------------------


def test_save_writes_the_bytes_and_leaves_no_part_file(tmp_path: Path) -> None:
    downloader = Downloader(stream=chunks(b"hello ", b"world"))

    report = downloader.save(make_manifest(make_file()), tmp_path)

    assert (tmp_path / "book.pdf").read_bytes() == b"hello world"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["book.pdf"]
    assert report.ok
    assert [entry.status for entry in report.saved] == [DownloadStatus.SAVED]


def test_save_creates_the_destination_directory(tmp_path: Path) -> None:
    downloader = Downloader(stream=chunks(b"x"))

    report = downloader.save(make_manifest(make_file()), tmp_path / "deep" / "library")

    assert (tmp_path / "deep" / "library" / "book.pdf").read_bytes() == b"x"
    assert report.root == str((tmp_path / "deep" / "library").resolve())


def test_save_keeps_the_subdirectory_of_a_filename(tmp_path: Path) -> None:
    file = make_file("Audio/Chapter 1.mp3")
    downloader = Downloader(stream=chunks(b"x"))

    downloader.save(make_manifest(file), tmp_path)

    assert (tmp_path / "Audio" / "Chapter 1.mp3").read_bytes() == b"x"


def test_save_streams_through_the_client_transport(tmp_path: Path) -> None:
    client = FakeClient(make_manifest(make_file()), b"payload")

    report = Downloader(cast(HumbleBundleClient, client)).save(client.manifest, tmp_path)

    assert (tmp_path / "book.pdf").read_bytes() == b"payload"
    assert client.http.urls == ["https://cdn/book.pdf"]
    assert report.saved[0].url == "https://cdn/book.pdf"


# -- skipping and overwriting ---------------------------------------------


def test_an_existing_file_is_skipped_without_a_request(tmp_path: Path) -> None:
    (tmp_path / "book.pdf").write_bytes(b"old")
    client = FakeClient(make_manifest(make_file()), b"new")

    report = Downloader(cast(HumbleBundleClient, client)).save(client.manifest, tmp_path)

    assert (tmp_path / "book.pdf").read_bytes() == b"old"
    assert client.http.urls == []
    assert [entry.status for entry in report.skipped] == [DownloadStatus.SKIPPED]
    assert report.bytes_written == 0


def test_overwrite_replaces_an_existing_file(tmp_path: Path) -> None:
    (tmp_path / "book.pdf").write_bytes(b"old")
    downloader = Downloader(overwrite=True, stream=chunks(b"new"))

    report = downloader.save(make_manifest(make_file()), tmp_path)

    assert (tmp_path / "book.pdf").read_bytes() == b"new"
    assert len(report.saved) == 1


# -- failures --------------------------------------------------------------


def test_a_failed_transfer_leaves_no_file_and_does_not_stop_the_batch(
    tmp_path: Path,
) -> None:
    first = make_file("first.bin", url="https://cdn/first.bin")
    second = make_file("second.bin", url="https://cdn/second.bin")

    def factory(url: str) -> Iterator[bytes]:
        if url == "https://cdn/first.bin":
            raise OSError("connection reset")
        return iter([b"kept"])

    report = Downloader(stream=factory, attempts=1).save(make_manifest(first, second), tmp_path)

    assert not (tmp_path / "first.bin").exists()
    assert not (tmp_path / "first.bin.part").exists()
    assert (tmp_path / "second.bin").read_bytes() == b"kept"
    assert [entry.filename for entry in report.failed] == ["first.bin"]
    assert report.failed[0].error
    assert not report.ok


def test_an_interrupted_transfer_removes_the_part_file(tmp_path: Path) -> None:
    downloader = Downloader(
        stream=broken(b"half", error=OSError("reset")),
        attempts=1,
    )

    report = downloader.save(make_manifest(make_file()), tmp_path)

    assert list(tmp_path.iterdir()) == []
    assert report.failed[0].status is DownloadStatus.FAILED
    assert report.failed[0].path == ""


def test_a_transfer_is_retried_before_it_is_reported_as_failed(tmp_path: Path) -> None:
    calls = {"count": 0}

    def factory(url: str) -> Iterator[bytes]:
        calls["count"] += 1
        if calls["count"] == 1:
            raise OSError("first attempt fails")
        return iter([b"second attempt wins"])

    report = Downloader(stream=factory, attempts=2).save(make_manifest(make_file()), tmp_path)

    assert calls["count"] == 2
    assert (tmp_path / "book.pdf").read_bytes() == b"second attempt wins"
    assert len(report.saved) == 1


def test_an_http_error_becomes_a_failed_entry_with_its_status(tmp_path: Path) -> None:
    def factory(url: str) -> Iterator[bytes]:
        raise FetchError("HTTP 403", url=url, status_code=403)
        yield b""  # pragma: no cover - unreachable, keeps the signature honest

    report = Downloader(stream=factory, attempts=1).save(make_manifest(make_file()), tmp_path)

    assert report.failed[0].status_code == 403


def test_a_file_without_a_url_is_recorded_as_failed(tmp_path: Path) -> None:
    report = Downloader(stream=chunks(b"x")).save(make_manifest(make_file(url=None)), tmp_path)

    assert report.failed[0].status is DownloadStatus.FAILED
    assert "no download link" in (report.failed[0].error or "")


def test_an_unsafe_filename_is_refused(tmp_path: Path) -> None:
    downloader = Downloader(stream=chunks(b"x"))

    with pytest.raises(DownloadError, match="unsafe file name"):
        downloader.save(make_manifest(make_file("../escape.sh")), tmp_path)

    with pytest.raises(DownloadError, match="unsafe file name"):
        downloader.save(make_manifest(make_file("Audio/../../escape.sh")), tmp_path)


def test_save_file_rejects_a_file_without_a_url(tmp_path: Path) -> None:
    with pytest.raises(DownloadError, match="no download link"):
        Downloader(stream=chunks(b"x")).save_file(make_file(url=None), tmp_path / "book.pdf")


# -- checksums -------------------------------------------------------------


def test_a_matching_checksum_marks_the_file_verified(tmp_path: Path) -> None:
    file = make_file(md5=hashlib.md5(b"payload").hexdigest())

    report = Downloader(stream=chunks(b"payload")).save(make_manifest(file), tmp_path)

    assert report.saved[0].verified is True
    assert (tmp_path / "book.pdf").read_bytes() == b"payload"


def test_a_mismatched_checksum_fails_and_writes_nothing(tmp_path: Path) -> None:
    file = make_file(sha1="0" * 40)

    report = Downloader(stream=chunks(b"payload"), attempts=1).save(make_manifest(file), tmp_path)

    assert list(tmp_path.iterdir()) == []
    assert report.failed[0].status is DownloadStatus.FAILED
    assert "sha1" in (report.failed[0].error or "")


def test_verification_can_be_switched_off(tmp_path: Path) -> None:
    file = make_file(sha1="0" * 40)

    report = Downloader(stream=chunks(b"payload"), verify=False).save(make_manifest(file), tmp_path)

    assert (tmp_path / "book.pdf").read_bytes() == b"payload"
    assert report.saved[0].verified is False


def test_a_mismatch_is_raised_by_the_primitive_writer(tmp_path: Path) -> None:
    file = make_file(sha1="0" * 40)

    with pytest.raises(ChecksumMismatchError):
        Downloader(stream=chunks(b"payload"), attempts=1).save_file(file, tmp_path / "book.pdf")

    assert list(tmp_path.iterdir()) == []


# -- selection -------------------------------------------------------------


def test_select_files_matches_a_filename_or_a_format_label() -> None:
    zip_file = DownloadFile(name="ZIP", filename="game.zip", url="https://cdn/game.zip")
    pdf = DownloadFile(name="PDF", filename="book.pdf", url="https://cdn/book.pdf")
    manifest = make_manifest(zip_file, pdf)

    assert select_files(manifest, files=["GAME.ZIP"]) == [zip_file]
    assert select_files(manifest, files=["pdf"]) == [pdf]
    assert select_files(manifest) == [zip_file, pdf]


def test_selecting_nothing_matches_raises(tmp_path: Path) -> None:
    with pytest.raises(DownloadError, match="no file matched"):
        Downloader(stream=chunks(b"x")).save(make_manifest(make_file()), tmp_path, files=["nope"])


def test_torrents_are_written_under_a_torrent_name(tmp_path: Path) -> None:
    file = make_file(torrent_url="https://cdn/book.pdf.torrent")

    report = Downloader(stream=chunks(b"d4:infod")).save(
        make_manifest(file), tmp_path, torrent=True
    )

    assert (tmp_path / "book.pdf.torrent").read_bytes() == b"d4:infod"
    assert report.saved[0].filename == "book.pdf.torrent"
    assert report.saved[0].url == "https://cdn/book.pdf.torrent"


def test_torrents_are_refused_when_the_item_publishes_none(tmp_path: Path) -> None:
    with pytest.raises(DownloadError, match=r"no \.torrent"):
        Downloader(stream=chunks(b"x")).save(make_manifest(make_file()), tmp_path, torrent=True)


# -- progress --------------------------------------------------------------


def test_progress_reports_the_start_the_chunks_and_the_end(tmp_path: Path) -> None:
    events: list[DownloadProgress] = []

    Downloader(stream=chunks(b"ab", b"cd"), progress=events.append).save(
        make_manifest(make_file(size_bytes=4)), tmp_path
    )

    assert events[0].bytes_written == 0
    assert events[0].status is None
    assert [event.bytes_written for event in events if event.status is None] == [0, 2, 4]
    assert events[-1].status is DownloadStatus.SAVED
    assert events[-1].bytes_written == 4


def test_progress_reports_a_fraction_when_the_size_is_known() -> None:
    event = DownloadProgress(filename="a", bytes_written=50, total_bytes=100)

    assert event.fraction == 0.5
    assert DownloadProgress(filename="a", bytes_written=50).fraction is None


# -- reports ---------------------------------------------------------------


def test_the_report_is_json_serialisable(tmp_path: Path) -> None:
    report = Downloader(stream=chunks(b"payload"), overwrite=True).save(
        make_manifest(make_file(md5=hashlib.md5(b"payload").hexdigest())), tmp_path
    )

    payload = json.loads(json.dumps(report.to_dict()))

    assert payload["item_id"] == "item-1"
    assert payload["files"][0]["status"] == "saved"
    assert payload["files"][0]["verified"] is True


def test_the_report_is_iterable_and_countable(tmp_path: Path) -> None:
    report = Downloader(stream=chunks(b"x")).save(make_manifest(make_file()), tmp_path)

    assert len(report) == 1
    assert report[0] is next(iter(report))
    assert isinstance(report[0], DownloadedFile)


def test_an_empty_manifest_produces_an_ok_report(tmp_path: Path) -> None:
    report = Downloader().save(make_manifest(), tmp_path)

    assert report.files == ()
    assert report.ok
    assert report.bytes_written == 0


# -- client integration ----------------------------------------------------


def test_save_item_fetches_the_manifest_and_writes_it(tmp_path: Path) -> None:
    client = FakeClient(make_manifest(make_file()), b"payload")

    report = Downloader(cast(HumbleBundleClient, client)).save_item(
        "item-1", tmp_path, download_key="k", platform="audio"
    )

    assert client.calls == [("download_manifest", "item-1", "k", "audio")]
    assert (tmp_path / "book.pdf").read_bytes() == b"payload"
    assert report.ok


def test_save_item_without_a_client_explains_itself(tmp_path: Path) -> None:
    with pytest.raises(DownloadError, match="needs a client"):
        Downloader().save_item("item-1", tmp_path)


def test_client_download_fetches_the_manifest_and_writes_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = HumbleBundleClient()
    transport = StubTransport(b"payload")
    manifest = make_manifest(make_file())
    seen: dict[str, Any] = {}

    def fake_manifest(
        item_or_id: Any, *, download_key: str | None = None, platform: str | None = None
    ) -> DownloadManifest:
        seen.update(item=item_or_id, download_key=download_key, platform=platform)
        return manifest

    monkeypatch.setattr(client, "_http", transport)
    monkeypatch.setattr(client, "download_manifest", fake_manifest)

    report = client.download("item-1", tmp_path)

    assert seen == {"item": "item-1", "download_key": None, "platform": None}
    assert transport.urls == ["https://cdn/book.pdf"]
    assert (tmp_path / "book.pdf").read_bytes() == b"payload"
    assert isinstance(report, DownloadReport)


def test_the_downloader_rejects_impossible_policies() -> None:
    with pytest.raises(ValueError, match="attempts"):
        Downloader(attempts=0)
    with pytest.raises(ValueError, match="chunk_size"):
        Downloader(chunk_size=0)
