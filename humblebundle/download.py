"""Writing the files of a library item to disk.

:meth:`HumbleBundleClient.download_manifest` deliberately stops at signed URLs:
they expire, and where the bytes should land is a policy decision. This module
is that policy in one place, so the CLI and a library user share a single
writer::

    from humblebundle import HumbleBundleClient

    client = HumbleBundleClient(auth=auth)
    report = client.download("01234567-0000-4000-8000-000000000000", "./library")

    for entry in report.failed:
        print("retry later:", entry.filename, entry.error)

A :class:`Downloader` streams each file into ``name.part`` and moves it into
place with :func:`os.replace` only once the transfer finished and the published
``md5``/``sha1`` matched, so an interrupted download never leaves a truncated
file behind under the real name. A failure is recorded per file on the
:class:`humblebundle.DownloadReport` rather than raised, so one bad link does
not lose the rest of the item.

The downloader never fetches a manifest on its own -- pass one to :meth:`save`,
or use :meth:`save_item` for the manifest-plus-write shortcut.

Example:
    >>> from humblebundle import HumbleBundleClient, Downloader
    >>> client = HumbleBundleClient()  # doctest: +SKIP
    >>> downloader = Downloader(client, overwrite=False, verify=True)  # doctest: +SKIP
    >>> manifest = client.download_manifest("Project Winter Soundtrack")  # doctest: +SKIP
    >>> report = downloader.save(manifest, "./music")  # doctest: +SKIP
    >>> report.ok  # doctest: +SKIP
    True
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ._http import HttpClient, iter_session_bytes
from .exceptions import ChecksumMismatchError, DownloadError, FetchError
from .logger import get_logger
from .models import (
    DownloadedFile,
    DownloadFile,
    DownloadManifest,
    DownloadProgress,
    DownloadReport,
    DownloadStatus,
    LibraryItem,
)

if TYPE_CHECKING:  # pragma: no cover - import cycle guard
    from .client import HumbleBundleClient

__all__ = ["CHUNK_SIZE", "Downloader", "select_files"]

logger = get_logger("download")

#: Bytes read from the CDN per chunk.
CHUNK_SIZE = 1 << 16

#: Suffix of the file being written before it is moved into place.
PART_SUFFIX = ".part"

#: ``(url) -> chunks``. Supply one to control how bytes are fetched.
ByteStream = Callable[[str], Iterator[bytes]]

#: ``(event) -> None``. Supply one to observe progress.
ProgressCallback = Callable[[DownloadProgress], None]


def select_files(
    manifest: DownloadManifest,
    *,
    files: Iterable[str] | None = None,
    torrent: bool = False,
) -> list[DownloadFile]:
    """Return the manifest's files that ``files`` and ``torrent`` ask for.

    Args:
        manifest: The manifest to filter.
        files: Filenames or format labels to keep, matched case-insensitively.
            ``None`` keeps every file.
        torrent: Keep only the files that publish a ``.torrent`` URL.

    Returns:
        The selected files, in manifest order.

    Raises:
        DownloadError: When nothing matched, or when ``torrent`` was asked for
            and the item publishes no torrents.
    """
    wanted = {name.strip().casefold() for name in files or () if name.strip()}

    chosen: list[DownloadFile] = []
    for entry in manifest.files:
        if wanted:
            names = {(entry.filename or "").casefold(), (entry.name or "").casefold()}
            if not any(name and name in wanted for name in names):
                continue
        if torrent and not entry.torrent_url:
            continue
        chosen.append(entry)

    if wanted and not chosen:
        known = ", ".join(sorted({entry.filename or entry.name or "?" for entry in manifest.files}))
        raise DownloadError(f"no file matched {sorted(wanted)[0]!r}; available: {known}")
    if torrent and not chosen:
        raise DownloadError("this item publishes no .torrent files")
    return chosen


def _safe_path(root: Path, name: str) -> Path:
    """Join ``name`` onto ``root``, refusing a name that would escape it."""
    relative = Path(name)
    if relative.is_absolute() or ".." in relative.parts:
        raise DownloadError(
            f"refusing to write {name!r}: humblebundle.com returned an unsafe file name"
        )
    return root / relative


def _filename_for(file: DownloadFile, *, torrent: bool) -> str:
    """Return the on-disk name for ``file``, adding ``.torrent`` when needed."""
    name = (file.filename or "").strip()
    if not name:
        name = (file.name or "").strip() or "download"
    if torrent and not name.casefold().endswith(".torrent"):
        name = f"{name}.torrent"
    return name


def _checksum(file: DownloadFile) -> tuple[str, str] | None:
    """Return the best published checksum as ``(algorithm, hex digest)``."""
    if file.sha1:
        return ("sha1", file.sha1.strip())
    if file.md5:
        return ("md5", file.md5.strip())
    return None


class Downloader:
    """Write the files of a :class:`humblebundle.DownloadManifest` to disk.

    One instance holds the policy (overwrite, verification, retries, progress)
    for a batch of downloads::

        downloader = Downloader(client, overwrite=False, verify=True)
        report = downloader.save(manifest, "./library")
        retry = downloader.save(manifest, "./library", files=[f.filename for f in report.failed])

    Args:
        client: The client to stream through. Its ``HttpClient`` supplies the
            timeout, the retry policy and the cookies. When omitted, a
            temporary transport is created on first use.
        overwrite: Replace a file that already exists. When false, an existing
            file is counted as ``SKIPPED`` and never requested.
        verify: Compare the published ``sha1`` (or ``md5``) after each transfer
            and retry when it does not match. Files without a published
            checksum are written normally.
        attempts: How many times to restart a file whose transfer fails or does
            not match its checksum. Must be at least 1.
        chunk_size: Number of bytes read per chunk.
        timeout: Transport timeout in seconds. Defaults to the client's.
        progress: Called when a file starts, after each chunk, and when it
            finishes. Library code never prints, so this is the only way to
            observe a transfer from inside the library.
        stream: ``(url) -> chunks``. Overrides the transport entirely, which is
            how the test suite runs without a network.

    Raises:
        ValueError: If ``attempts`` is less than 1 or ``chunk_size`` is not
            positive.

    Example:
        >>> from humblebundle import Downloader
        >>> downloader = Downloader(overwrite=True)  # doctest: +SKIP
    """

    def __init__(
        self,
        client: HumbleBundleClient | None = None,
        *,
        overwrite: bool = False,
        verify: bool = True,
        attempts: int = 2,
        chunk_size: int = CHUNK_SIZE,
        timeout: float | None = None,
        progress: ProgressCallback | None = None,
        stream: ByteStream | None = None,
    ) -> None:
        if attempts < 1:
            raise ValueError("attempts must be at least 1")
        if chunk_size <= 0:
            raise ValueError("chunk_size must be greater than zero")

        self.client = client
        self.overwrite = overwrite
        self.verify = verify
        self.attempts = int(attempts)
        self.chunk_size = int(chunk_size)
        self.timeout = float(timeout) if timeout is not None else None
        self.progress = progress
        self.stream = stream
        self._fallback: HttpClient | None = None

    def save(
        self,
        manifest: DownloadManifest,
        destination: Path | str,
        *,
        files: Iterable[str] | None = None,
        torrent: bool = False,
    ) -> DownloadReport:
        """Write the files of ``manifest`` into ``destination``.

        Args:
            manifest: The manifest to write.
            destination: Directory to write into. It is created when missing.
            files: Filenames or format labels to write. ``None`` writes every
                file the manifest lists.
            torrent: Fetch the ``.torrent`` of each file instead of the file
                itself.

        Returns:
            A :class:`humblebundle.DownloadReport` with one record per file.
            Files that failed are recorded, not raised.

        Raises:
            DownloadError: When nothing matched ``files``, when ``torrent`` was
                asked for and no torrents exist, or when the site returned a
                file name that would escape ``destination``.
        """
        root = Path(destination).expanduser().resolve()
        root.mkdir(parents=True, exist_ok=True)

        chosen = select_files(manifest, files=files, torrent=torrent)
        records: list[DownloadedFile] = []
        for entry in chosen:
            name = _filename_for(entry, torrent=torrent)
            path = _safe_path(root, name)
            try:
                records.append(self.save_file(entry, path, torrent=torrent, relative=name))
            except (DownloadError, OSError) as exc:
                logger.debug("could not save %s: %s", name, exc)
                records.append(
                    DownloadedFile(
                        filename=name,
                        status=DownloadStatus.FAILED,
                        error=str(exc),
                    )
                )

        return DownloadReport(
            item_id=manifest.item_id,
            title=manifest.title,
            root=str(root),
            files=tuple(records),
        )

    def save_item(
        self,
        item_or_id: LibraryItem | str,
        destination: Path | str,
        *,
        download_key: str | None = None,
        platform: str | None = None,
        files: Iterable[str] | None = None,
        torrent: bool = False,
    ) -> DownloadReport:
        """Fetch one item's manifest and write it, in one call.

        Args:
            item_or_id: A :class:`humblebundle.LibraryItem`, an item id, a
                library URL, or the item's title.
            destination: Directory to write into.
            download_key: Only this download group, as
                :meth:`HumbleBundleClient.download_manifest` accepts.
            platform: Only this platform's group.
            files: Filenames or format labels to write.
            torrent: Fetch the ``.torrent`` of each file instead.

        Returns:
            A :class:`humblebundle.DownloadReport`.

        Raises:
            DownloadError: When no client was supplied, or the write policy was
                refused.
            HumbleBundleError: For the manifest errors listed on
                :meth:`HumbleBundleClient.download_manifest`.
        """
        if self.client is None:
            raise DownloadError("save_item() needs a client; pass one to Downloader()")
        manifest = self.client.download_manifest(
            item_or_id,
            download_key=download_key,
            platform=platform,
        )
        return self.save(manifest, destination, files=files, torrent=torrent)

    def save_file(
        self,
        file: DownloadFile,
        path: Path | str,
        *,
        torrent: bool = False,
        relative: str | None = None,
    ) -> DownloadedFile:
        """Write one file to ``path`` and describe what happened.

        Args:
            file: The manifest entry to write.
            path: Destination path, including the file name.
            torrent: Fetch :attr:`DownloadFile.torrent_url` instead of
                :attr:`DownloadFile.url`.
            relative: Name to report, when ``path`` is not already the name the
                caller wants in the report. Defaults to ``path``'s file name.

        Returns:
            A :class:`humblebundle.DownloadedFile`. A transport failure is
            returned with ``status == DownloadStatus.FAILED`` rather than
            raised, so a batch keeps going.

        Raises:
            DownloadError: When the file publishes no URL, or the destination
                cannot be created.
            ChecksumMismatchError: When the bytes do not match the published
                checksum, after every attempt. No file is left behind.
        """
        destination = Path(path)
        name = relative or destination.name
        url = file.torrent_url if torrent else file.url
        if not url:
            raise DownloadError(f"no download link for {file.filename or file.name or name}")

        if destination.exists() and not self.overwrite:
            size = destination.stat().st_size
            logger.debug("skipped %s: already on disk", destination)
            return self._record(name, destination, size, DownloadStatus.SKIPPED, url)

        expected = _checksum(file) if self.verify else None
        last: Exception | None = None
        for attempt in range(1, self.attempts + 1):
            try:
                written = self._write(url, destination, name, file.size_bytes, expected)
            except ChecksumMismatchError as exc:
                last = exc
                logger.debug("attempt %d of %s failed: %s", attempt, name, exc)
            except FetchError as exc:
                last = exc
                logger.debug("attempt %d of %s failed: %s", attempt, name, exc)
            except OSError as exc:
                last = exc
                logger.debug("attempt %d of %s could not be written: %s", attempt, name, exc)
            else:
                logger.debug("saved %s (%d bytes)", destination, written)
                return self._record(
                    name,
                    destination,
                    written,
                    DownloadStatus.SAVED,
                    url,
                    verified=expected is not None,
                )

        status_code = last.status_code if isinstance(last, FetchError) else None
        if isinstance(last, ChecksumMismatchError):
            # A wrong checksum is not a transient fault the caller should be
            # spared; save() still records it as a failed file.
            raise last
        return DownloadedFile(
            filename=name,
            status=DownloadStatus.FAILED,
            url=url,
            status_code=status_code,
            error=str(last) if last is not None else "download failed",
        )

    def close(self) -> None:
        """Release the temporary transport, when one was created."""
        if self._fallback is not None:
            self._fallback.close()
            self._fallback = None

    def __enter__(self) -> Downloader:
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()

    def _record(
        self,
        name: str,
        destination: Path,
        size: int,
        status: DownloadStatus,
        url: str,
        *,
        verified: bool = False,
    ) -> DownloadedFile:
        """Build a record and emit the final progress event."""
        self._emit(
            DownloadProgress(
                filename=name,
                bytes_written=size,
                total_bytes=size or None,
                status=status,
            )
        )
        return DownloadedFile(
            filename=name,
            path=str(destination),
            size_bytes=size,
            status=status,
            url=url,
            verified=verified,
        )

    def _emit(self, event: DownloadProgress) -> None:
        """Hand a progress event to the callback, when one was supplied."""
        if self.progress is not None:
            self.progress(event)

    def _write(
        self,
        url: str,
        destination: Path,
        name: str,
        total: int | None,
        expected: tuple[str, str] | None,
    ) -> int:
        """Stream ``url`` into ``destination`` atomically; return the byte count."""
        destination.parent.mkdir(parents=True, exist_ok=True)
        partial = destination.with_name(destination.name + PART_SUFFIX)
        digest = hashlib.new(expected[0]) if expected is not None else None

        written = 0
        self._emit(DownloadProgress(filename=name, total_bytes=total))
        try:
            with partial.open("wb") as handle:
                for chunk in self._open_stream(url):
                    handle.write(chunk)
                    written += len(chunk)
                    if digest is not None:
                        digest.update(chunk)
                    self._emit(
                        DownloadProgress(filename=name, bytes_written=written, total_bytes=total)
                    )
        except BaseException:
            partial.unlink(missing_ok=True)
            raise

        if expected is not None and digest is not None:
            actual = digest.hexdigest().lower()
            if actual != expected[1].lower():
                partial.unlink(missing_ok=True)
                raise ChecksumMismatchError(
                    f"{name} did not match its {expected[0]} checksum "
                    f"(expected {expected[1]}, got {actual})"
                )

        os.replace(partial, destination)
        return written

    def _open_stream(self, url: str) -> Iterator[bytes]:
        """Return an iterator of byte chunks for ``url``."""
        if self.stream is not None:
            return self.stream(url)

        transport = getattr(self.client, "http", None) if self.client is not None else None
        iter_bytes = getattr(transport, "iter_bytes", None)
        if callable(iter_bytes):
            return iter_bytes(url, chunk_size=self.chunk_size)

        session = getattr(self.client, "session", None) if self.client is not None else None
        if session is not None:
            return iter_session_bytes(
                session,
                url,
                timeout=self._resolved_timeout(),
                retries=self._resolved_retries(),
                chunk_size=self.chunk_size,
            )

        return self._fallback_transport().iter_bytes(url, chunk_size=self.chunk_size)

    def _fallback_transport(self) -> HttpClient:
        """Return the transport used when no client was supplied."""
        if self._fallback is None:
            self._fallback = HttpClient(timeout=self._resolved_timeout())
        return self._fallback

    def _resolved_timeout(self) -> float:
        """Return the timeout to use, falling back to the client's."""
        if self.timeout is not None:
            return self.timeout
        transport = getattr(self.client, "http", None) if self.client is not None else None
        return float(getattr(transport, "timeout", 30.0))

    def _resolved_retries(self) -> int:
        """Return the transport's retry count, when it has one."""
        transport = getattr(self.client, "http", None) if self.client is not None else None
        return int(getattr(transport, "retries", 3))
