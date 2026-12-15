from __future__ import annotations

import re
import tkinter as tk
from typing import Callable

URL_REGEX = re.compile(
    r"https?://(?:www\.|m\.|music\.)?(?:youtube\.com/(?:watch\?[^\s,]*v=[\w-]+|shorts/[\w-]+|live/[\w-]+)|youtu\.be/[\w-]+)[^\s,]*",
    re.IGNORECASE,
)
_VIDEO_ID_RE = re.compile(r"(?:[?&]v=|youtu\.be/|/(?:shorts|live)/)([\w-]+)", re.IGNORECASE)


def extract_urls(text: str) -> list[str]:
    """Return deduplicated YouTube URLs found in text, preserving order."""
    if not text:
        return []
    seen: set[str] = set()
    urls: list[str] = []
    for match in URL_REGEX.finditer(text):
        cleaned = match.group(0).rstrip(",.;)>]}")
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            urls.append(cleaned)
    return urls


def extract_url(text: str) -> str | None:
    urls = extract_urls(text)
    return urls[0] if urls else None


def short_url_title(url: str) -> str:
    """Build a compact readable title for an uninspected batch YouTube URL."""
    m = _VIDEO_ID_RE.search(url or "")
    if m:
        return f"YouTube ({m.group(1)})"
    trimmed = (url or "").strip()
    return trimmed if len(trimmed) <= 48 else trimmed[:45] + "…"


def get_clipboard_text(root: tk.Misc) -> str:
    try:
        return root.clipboard_get() or ""
    except tk.TclError:
        return ""


class ClipboardWatcher:
    def __init__(self, root: tk.Misc, on_url_detected: Callable[[str], None], interval_ms: int = 800) -> None:
        self.root = root
        self.on_url_detected = on_url_detected
        self.interval_ms = interval_ms
        self._running = False
        self._after_id: str | None = None
        self._last_seen = ""
        self._suppressed_urls: set[str] = set()

    def mark_seen(self, urls: list[str] | None = None) -> None:
        """Record the current clipboard text/URLs as handled so polling won't re-paste them."""
        self._last_seen = get_clipboard_text(self.root)
        if urls:
            for u in urls:
                cleaned = (u or "").strip()
                if cleaned:
                    self._suppressed_urls.add(cleaned)

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._last_seen = get_clipboard_text(self.root)
        self._after_id = self.root.after(self.interval_ms, self._poll)

    def stop(self) -> None:
        self._running = False
        if self._after_id is not None:
            try:
                self.root.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None

    def _poll(self) -> None:
        if not self._running:
            return
        text = get_clipboard_text(self.root)
        if text and text != self._last_seen:
            self._last_seen = text
            url = extract_url(text)
            if url:
                if url in self._suppressed_urls:
                    self._suppressed_urls.discard(url)
                else:
                    self._suppressed_urls.clear()
                    try:
                        self.on_url_detected(url)
                    except Exception:
                        pass
        self._after_id = self.root.after(self.interval_ms, self._poll)
