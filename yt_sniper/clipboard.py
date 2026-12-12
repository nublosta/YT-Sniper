from __future__ import annotations

import re
import tkinter as tk
from typing import Callable

URL_REGEX = re.compile(
    r"https?://(?:www\.|m\.|music\.)?(?:youtube\.com/(?:watch\?[^\s]*v=[\w-]+|shorts/[\w-]+|live/[\w-]+)|youtu\.be/[\w-]+)[^\s]*",
    re.IGNORECASE,
)


def extract_url(text: str) -> str | None:
    if not text:
        return None
    m = URL_REGEX.search(text)
    return m.group(0) if m else None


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
                try:
                    self.on_url_detected(url)
                except Exception:
                    pass
        self._after_id = self.root.after(self.interval_ms, self._poll)
