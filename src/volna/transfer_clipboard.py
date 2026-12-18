"""The system clipboard for file copy, cut and paste.

The display clipboard is the source of truth: a file copy or cut writes one
provider with ``text/uri-list``, a text fallback for targets that only paste
text, and the GNOME/KDE markers for cut state; a paste reads the clipboard
asynchronously and parses it through :mod:`volna.files.uri_list`. The small
local record in :class:`~volna.transfer_actions.TransferActions` exists only
to dim a cut and to clear the clipboard after a successful move.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gio", "2.0")

from gi.repository import Gdk, Gio, GLib  # noqa: E402

from .files import uri_list  # noqa: E402
from .files.transfer import TransferKind  # noqa: E402

_LOG = logging.getLogger("volna.transfer_clipboard")

TEXT_PLAIN_MIME = "text/plain"

TextCallback = Callable[[bytes | None, str | None], None]
ReadCallback = Callable[["ClipboardRead", int], None]


@dataclass(frozen=True, slots=True)
class ClipboardRead:
    """What a paste read from the system clipboard."""

    kind: TransferKind
    paths: tuple[Path, ...] = ()
    ignored: int = 0
    error: str | None = None


def content_provider(parts: Sequence[tuple[str, bytes]]) -> Gdk.ContentProvider:
    """One provider that offers every ``(mime, bytes)`` pair."""
    providers = [
        Gdk.ContentProvider.new_for_bytes(mime, GLib.Bytes.new(data))
        for mime, data in parts
    ]
    if len(providers) == 1:
        return providers[0]
    return Gdk.ContentProvider.new_union(providers)


def file_formats(
    paths: Sequence[Path], *, cut: bool | None = None
) -> list[tuple[str, bytes]]:
    """File-list formats; ``cut`` adds the clipboard's cut/copy markers."""
    paths_text = uri_list.text_paths(paths).encode("utf-8")
    parts: list[tuple[str, bytes]] = [
        (uri_list.URI_LIST_MIME, uri_list.encode_uri_list(paths).encode("utf-8")),
        (uri_list.TEXT_MIME, paths_text),
        (TEXT_PLAIN_MIME, paths_text),
    ]
    if cut is not None:
        parts.extend(
            [
                (
                    uri_list.GNOME_CLIPBOARD_MIME,
                    uri_list.encode_gnome_copied_files(paths, cut=cut).encode("utf-8"),
                ),
                (
                    uri_list.KDE_CUT_MIME,
                    uri_list.encode_kde_cut(cut).encode("ascii"),
                ),
            ]
        )
    return parts


def file_content_provider(
    paths: Sequence[Path], *, cut: bool | None = None
) -> Gdk.ContentProvider:
    return content_provider(file_formats(paths, cut=cut))


def text_content_provider(text: str) -> Gdk.ContentProvider:
    data = text.encode("utf-8")
    return content_provider([(uri_list.TEXT_MIME, data), (TEXT_PLAIN_MIME, data)])


def read_stream_bounded(
    stream: Gio.InputStream,
    callback: Callable[[bytes | None, str | None], None],
    *,
    limit: int = uri_list.MAX_TEXT_BYTES,
    cancellable: Gio.Cancellable | None = None,
) -> None:
    """Read a dropped clipboard stream asynchronously, at most ``limit`` bytes."""
    buffer = bytearray()
    finished = False

    def finish(data: bytes | None, error: str | None) -> None:
        nonlocal finished
        if finished:
            return
        finished = True
        with suppress(Exception):
            stream.close(None)
        callback(data, error)

    def read_more() -> None:
        remaining = limit + 1 - len(buffer)
        try:
            stream.read_bytes_async(
                remaining,
                GLib.PRIORITY_DEFAULT,
                cancellable,
                on_chunk,
            )
        except Exception as exc:  # noqa: BLE001 — the source may be gone already
            finish(None, _error_message(exc))

    def on_chunk(source: Gio.InputStream, result: Gio.AsyncResult) -> None:
        try:
            chunk = source.read_bytes_finish(result)
        except GLib.Error as exc:
            finish(None, _error_message(exc))
            return

        data = chunk.get_data()
        if data:
            buffer.extend(data)
        if len(buffer) > limit:
            finish(None, "the payload is too large")
            return
        if not data:
            finish(bytes(buffer), None)
            return
        read_more()

    read_more()


class SystemClipboard:
    """One display clipboard, with file offers and async file reads."""

    def __init__(self) -> None:
        display = Gdk.Display.get_default()
        self._clipboard: Gdk.Clipboard | None = (
            display.get_clipboard() if display is not None else None
        )
        self._last_provider: Gdk.ContentProvider | None = None
        self._changed_id: int | None = None
        self._changed: Callable[[], None] | None = None
        self._generation = 0
        self._pending: set[Gio.Cancellable] = set()
        self._closed = False

    @property
    def available(self) -> bool:
        return self._clipboard is not None

    @property
    def generation(self) -> int:
        return self._generation

    def connect_changed(self, callback: Callable[[], None]) -> None:
        if self._changed_id is not None and self._clipboard is not None:
            self._clipboard.disconnect(self._changed_id)
        self._changed = callback
        self._changed_id = None
        if self._clipboard is not None:
            self._changed_id = self._clipboard.connect("changed", self._on_changed)

    def close(self) -> None:
        self._closed = True
        for cancellable in tuple(self._pending):
            cancellable.cancel()
        self._pending.clear()
        if self._changed_id is not None and self._clipboard is not None:
            self._clipboard.disconnect(self._changed_id)
        self._changed_id = None
        self._changed = None

    def is_ours(self) -> bool:
        """Whether the current clipboard still holds the provider we set."""
        if self._clipboard is None or self._last_provider is None:
            return False
        return bool(
            self._clipboard.is_local()
            and self._clipboard.get_content() == self._last_provider
        )

    def has_files(self) -> bool:
        if self._clipboard is None:
            return False
        formats = self._clipboard.get_formats()
        return bool(
            formats.contain_mime_type(uri_list.URI_LIST_MIME)
            or formats.contain_mime_type(uri_list.GNOME_CLIPBOARD_MIME)
        )

    def copy_files(self, paths: Sequence[Path], *, cut: bool) -> bool:
        return self._set(file_content_provider(paths, cut=cut))

    def copy_names(self, names: Iterable[str]) -> bool:
        return self._set(text_content_provider(uri_list.text_names(names)))

    def copy_text(self, text: str) -> bool:
        return self._set(text_content_provider(text))

    def clear(self) -> None:
        if self._clipboard is None:
            return
        self._last_provider = None
        self._generation += 1
        try:
            self._clipboard.set_content(None)
        except GLib.Error as exc:
            _LOG.warning("cannot clear the clipboard: %s", _error_message(exc))

    def read_files(self, callback: ReadCallback) -> None:
        """Read the current file list and cut state, asynchronously."""
        generation = self._generation
        clipboard = self._clipboard
        if clipboard is None:
            callback(ClipboardRead(TransferKind.COPY), generation)
            return

        formats = clipboard.get_formats()
        has_gnome = formats.contain_mime_type(uri_list.GNOME_CLIPBOARD_MIME)
        has_uri = formats.contain_mime_type(uri_list.URI_LIST_MIME)
        has_kde = formats.contain_mime_type(uri_list.KDE_CUT_MIME)
        if not has_gnome and not has_uri:
            callback(ClipboardRead(TransferKind.COPY), generation)
            return

        cancellable = Gio.Cancellable()
        self._pending.add(cancellable)

        def finish(read: ClipboardRead) -> None:
            self._pending.discard(cancellable)
            if not self._closed:
                callback(read, generation)

        def read_uri() -> None:
            if not has_uri:
                finish(ClipboardRead(TransferKind.COPY, error="no file list"))
                return

            def on_uri(data: bytes | None, error: str | None) -> None:
                if error is not None or data is None:
                    finish(
                        ClipboardRead(
                            TransferKind.COPY,
                            error=error or "cannot read the file list",
                        )
                    )
                    return

                parsed = uri_list.parse_uri_list(data)
                if parsed.error is not None:
                    finish(
                        ClipboardRead(
                            TransferKind.COPY,
                            ignored=parsed.ignored,
                            error=parsed.error,
                        )
                    )
                    return

                if not parsed.paths:
                    finish(
                        ClipboardRead(
                            TransferKind.COPY,
                            ignored=parsed.ignored,
                        )
                    )
                    return

                if not has_kde:
                    finish(
                        ClipboardRead(
                            TransferKind.COPY,
                            parsed.paths,
                            parsed.ignored,
                        )
                    )
                    return

                def on_kde(marker: bytes | None, marker_error: str | None) -> None:
                    del marker_error
                    cut = (
                        uri_list.read_kde_cut(marker) is True
                        if marker is not None
                        else False
                    )
                    finish(
                        ClipboardRead(
                            TransferKind.MOVE if cut else TransferKind.COPY,
                            parsed.paths,
                            parsed.ignored,
                        )
                    )

                self._read_mime(uri_list.KDE_CUT_MIME, on_kde, cancellable)

            self._read_mime(uri_list.URI_LIST_MIME, on_uri, cancellable)

        if not has_gnome:
            read_uri()
            return

        def on_gnome(data: bytes | None, error: str | None) -> None:
            if error is not None or data is None:
                if has_uri:
                    read_uri()
                else:
                    finish(
                        ClipboardRead(
                            TransferKind.COPY,
                            error=error or "cannot read the clipboard",
                        )
                    )
                return

            parsed = uri_list.parse_gnome_copied_files(data)
            if parsed is None or parsed.error is not None or not parsed.paths:
                if has_uri:
                    read_uri()
                elif parsed is None:
                    finish(
                        ClipboardRead(
                            TransferKind.COPY,
                            error="the GNOME clipboard format is invalid",
                        )
                    )
                else:
                    finish(
                        ClipboardRead(
                            TransferKind.COPY,
                            ignored=parsed.ignored,
                            error=parsed.error,
                        )
                    )
                return

            finish(
                ClipboardRead(
                    TransferKind.MOVE if parsed.cut else TransferKind.COPY,
                    parsed.paths,
                    parsed.ignored,
                )
            )

        self._read_mime(uri_list.GNOME_CLIPBOARD_MIME, on_gnome, cancellable)

    def _read_mime(
        self,
        mime: str,
        callback: TextCallback,
        cancellable: Gio.Cancellable,
    ) -> None:
        clipboard = self._clipboard
        if clipboard is None:
            callback(None, "no clipboard")
            return

        def on_stream(source: Gdk.Clipboard, result: Gio.AsyncResult) -> None:
            try:
                stream, _mime = clipboard.read_finish(result)
            except Exception as exc:  # noqa: BLE001 — the owner may have gone
                callback(None, _error_message(exc))
                return
            if stream is None:
                callback(None, "the clipboard is empty")
                return
            read_stream_bounded(
                stream,
                callback,
                cancellable=cancellable,
            )

        try:
            clipboard.read_async(
                [mime],
                GLib.PRIORITY_DEFAULT,
                cancellable,
                on_stream,
            )
        except Exception as exc:  # noqa: BLE001 — a gone owner is not a crash
            callback(None, _error_message(exc))

    def _set(self, provider: Gdk.ContentProvider) -> bool:
        if self._clipboard is None:
            return False
        previous = self._last_provider
        self._last_provider = provider
        self._generation += 1
        try:
            accepted = bool(self._clipboard.set_content(provider))
        except GLib.Error as exc:
            _LOG.warning("cannot write the clipboard: %s", _error_message(exc))
            accepted = False
        if not accepted:
            self._last_provider = previous
        return accepted

    def _on_changed(self, _clipboard: Gdk.Clipboard) -> None:
        if self._closed or self.is_ours():
            return
        self._last_provider = None
        self._generation += 1
        if self._changed is not None:
            self._changed()


def _error_message(exc: BaseException) -> str:
    message = getattr(exc, "message", None)
    return str(message) if message else str(exc)
