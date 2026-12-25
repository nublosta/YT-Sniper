from __future__ import annotations

import asyncio
import ipaddress
import re
import sys
import threading
import tkinter as tk
from typing import Callable
from urllib.parse import parse_qs, urlsplit

YOUTUBE_HOSTS = frozenset({
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "gaming.youtube.com",
    "youtube-nocookie.com",
    "www.youtube-nocookie.com",
    "youtu.be",
    "www.youtu.be",
})
_SCHEME_PREFIX_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
_YT_ID_TOKEN_RE = re.compile(r"^[\w-]{4,}$")
CHANNEL_TABS: tuple[str, ...] = ("videos", "shorts", "streams")
_CHANNEL_HANDLE_RE = re.compile(r"^@[\w.-]{1,100}$")
_CHANNEL_NAME_RE = re.compile(r"^[\w.-]{2,100}$")

URL_REGEX = re.compile(
    r"(?<!\w)(?:https?://)?(?:www\.|m\.|music\.|gaming\.)?"
    r"(?:youtube(?:-nocookie)?\.com/(?:watch\?[^\s,]*(?:v|list)=[\w-]+|playlist\?[^\s,]*list=[\w-]+|show/[\w-]+|(?:shorts|live|embed|v|clip)/[\w-]+|@[\w.-]+(?:/(?:videos|shorts|streams|playlists|featured))?|(?:channel|c|user)/[\w.-]+(?:/(?:videos|shorts|streams|playlists|featured))?)"
    r"|youtu\.be/[\w-]+)[^\s,]*",
    re.IGNORECASE,
)
_VIDEO_ID_RE = re.compile(r"(?:[?&]v=|youtu\.be/|/(?:shorts|live)/)([\w-]+)", re.IGNORECASE)
_DOMAIN_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$", re.IGNORECASE)


def is_valid_http_url(text: str | None) -> bool:
    """Return True if text is a single well-formed http(s) URL with a valid host."""
    raw = str(text or "").strip()
    if not raw or any(ch.isspace() for ch in raw):
        return False
    try:
        parsed = urlsplit(raw)
        _ = parsed.port
    except ValueError:
        return False
    if parsed.scheme.lower() not in ("http", "https"):
        return False
    host = (parsed.hostname or "").strip()
    if not host or any(ch.isspace() for ch in host):
        return False
    if host.lower() == "localhost":
        return True
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    if host.startswith(".") or host.endswith(".") or ".." in host or "." not in host:
        return False
    labels = host.split(".")
    return all(_DOMAIN_LABEL_RE.match(lbl) for lbl in labels)


def _parse_youtube_parts(text: str | None) -> tuple[str, str, list[str], dict[str, list[str]]] | None:
    raw = str(text or "").strip()
    if not raw or any(ch.isspace() for ch in raw):
        return None
    if "://" in raw:
        try:
            initial = urlsplit(raw)
        except ValueError:
            return None
        if initial.scheme.lower() not in ("http", "https"):
            return None
        candidate = raw
    else:
        if _SCHEME_PREFIX_RE.match(raw):
            return None
        candidate = f"https://{raw}"

    try:
        parsed = urlsplit(candidate)
        _ = parsed.port
    except ValueError:
        return None

    host = (parsed.hostname or "").lower()
    if host not in YOUTUBE_HOSTS:
        return None

    path = parsed.path or ""
    query_str = parsed.query or ""
    if path in ("", "/") and parsed.fragment.startswith("/watch"):
        frag = urlsplit(parsed.fragment)
        path = frag.path or ""
        query_str = frag.query or query_str

    segments = [seg for seg in path.split("/") if seg]
    params = parse_qs(query_str, keep_blank_values=False)
    return candidate, host, segments, params


def _parse_channel_segments(segments: list[str]) -> tuple[list[str], str | None] | None:
    if not segments:
        return None
    head = segments[0]
    head_low = head.lower()
    if _CHANNEL_HANDLE_RE.match(head):
        base_segs = [head]
        rest = segments[1:]
    elif head_low in ("channel", "c", "user") and len(segments) >= 2 and _CHANNEL_NAME_RE.match(segments[1]):
        base_segs = [head_low, segments[1]]
        rest = segments[2:]
    else:
        return None

    if not rest:
        return base_segs, None
    tab = rest[0].lower()
    if len(rest) == 1:
        if tab == "featured":
            return base_segs, None
        if tab in CHANNEL_TABS:
            return base_segs, tab
        if tab == "playlists":
            return base_segs, "playlists"
    return None


def classify_youtube_url(text: str | None) -> str | None:
    """Classify a YouTube URL into single, playlist, show, channel_root, channel_tab, channel_playlists, or None."""
    parts = _parse_youtube_parts(text)
    if parts is None:
        return None
    _candidate, host, segments, params = parts
    if host in ("youtu.be", "www.youtu.be"):
        if segments and _YT_ID_TOKEN_RE.match(segments[0]):
            return "single"
        return None

    if not segments:
        return None
    head = segments[0].lower()
    if head == "watch":
        if any(v.strip() for v in params.get("v", [])):
            return "single"
        if any(v.strip() for v in params.get("list", [])):
            return "playlist"
        return None
    if head == "playlist":
        return "playlist" if any(v.strip() for v in params.get("list", [])) else None
    if head == "show":
        return "show" if (len(segments) >= 2 and _YT_ID_TOKEN_RE.match(segments[1])) else None
    if head in ("shorts", "live", "embed", "v", "clip"):
        return "single" if (len(segments) >= 2 and _YT_ID_TOKEN_RE.match(segments[1])) else None

    ch = _parse_channel_segments(segments)
    if ch is not None:
        _base_segs, tab = ch
        if tab == "playlists":
            return "channel_playlists"
        if tab in CHANNEL_TABS:
            return "channel_tab"
        return "channel_root"
    return None


def extract_channel_base_and_tab(text: str | None) -> tuple[str, str | None] | None:
    """Return (canonical_channel_base_url, tab_or_none) for YouTube channel URLs."""
    parts = _parse_youtube_parts(text)
    if parts is None:
        return None
    _candidate, host, segments, _params = parts
    if host in ("youtu.be", "www.youtu.be"):
        return None
    ch = _parse_channel_segments(segments)
    if ch is None:
        return None
    base_segs, tab = ch
    return f"https://www.youtube.com/{'/'.join(base_segs)}", tab


def build_channel_tab_url(base_url: str, tab: str) -> str:
    """Build a canonical channel tab URL for videos, shorts, or streams."""
    return f"{base_url.rstrip('/')}/{tab.strip().lower()}"


def is_flat_list_url(text: str | None) -> bool:
    """Return True if URL should be fetched with yt-dlp --flat-playlist."""
    return classify_youtube_url(text) in ("playlist", "show", "channel_tab", "channel_root")


def normalize_youtube_url(text: str | None) -> str | None:
    """Validate a YouTube URL (with or without scheme) and return normalized https/http URL."""
    parts = _parse_youtube_parts(text)
    if parts is None:
        return None
    candidate, _host, _segments, _params = parts
    return candidate if classify_youtube_url(candidate) is not None else None


def extract_playlist_id(text: str | None) -> str | None:
    """Return the playlist ID from a YouTube playlist or show URL, or None otherwise."""
    raw = str(text or "").strip()
    if not raw or any(ch.isspace() for ch in raw):
        return None
    if "://" in raw:
        candidate = raw
    else:
        if _SCHEME_PREFIX_RE.match(raw):
            return None
        candidate = f"https://{raw}"
    try:
        parsed = urlsplit(candidate)
        _ = parsed.port
    except ValueError:
        return None
    if parsed.scheme.lower() not in ("http", "https"):
        return None
    host = (parsed.hostname or "").lower()
    if host not in YOUTUBE_HOSTS:
        return None
    segments = [seg for seg in (parsed.path or "").split("/") if seg]
    if not segments:
        return None
    head = segments[0].lower()
    params = parse_qs(parsed.query or "", keep_blank_values=False)
    if head == "playlist":
        return next((v.strip() for v in params.get("list", []) if v.strip()), None)
    if head == "show":
        if len(segments) >= 2 and _YT_ID_TOKEN_RE.match(segments[1]):
            tok = segments[1]
            if len(tok) > 2 and tok[:2].upper() == "VL":
                return tok[2:]
            return tok
        return None
    if head == "watch":
        if not any(v.strip() for v in params.get("v", [])):
            return next((v.strip() for v in params.get("list", []) if v.strip()), None)
    return None


def is_show_url(text: str | None) -> bool:
    """Return True if text is a YouTube /show/... series URL."""
    raw = str(text or "").strip()
    if not raw or any(ch.isspace() for ch in raw):
        return False
    if "://" in raw:
        candidate = raw
    else:
        if _SCHEME_PREFIX_RE.match(raw):
            return False
        candidate = f"https://{raw}"
    try:
        parsed = urlsplit(candidate)
        _ = parsed.port
    except ValueError:
        return False
    if parsed.scheme.lower() not in ("http", "https"):
        return False
    host = (parsed.hostname or "").lower()
    if host not in YOUTUBE_HOSTS:
        return False
    segments = [seg for seg in (parsed.path or "").split("/") if seg]
    return len(segments) >= 2 and segments[0].lower() == "show" and bool(_YT_ID_TOKEN_RE.match(segments[1]))


def to_ytdlp_playlist_url(text: str) -> str:
    """Convert /show/VL... URLs to canonical /playlist?list=... for yt-dlp while keeping others intact."""
    raw = str(text or "").strip()
    if is_show_url(raw):
        pid = extract_playlist_id(raw)
        if pid:
            return f"https://www.youtube.com/playlist?list={pid}"
    return normalize_youtube_url(raw) or raw


def is_playlist_url(text: str | None) -> bool:
    """Return True if text is a YouTube playlist or show URL."""
    return extract_playlist_id(text) is not None


def is_valid_youtube_url(text: str | None) -> bool:
    """Return True if text is a valid YouTube URL supported by yt-dlp."""
    return normalize_youtube_url(text) is not None


def parse_valid_url_input(text: str | None) -> list[str]:
    """Parse one or more valid YouTube URLs (normalized with scheme); reject prose/logs."""
    raw = str(text or "").strip()
    if not raw:
        return []
    single = normalize_youtube_url(raw)
    if single is not None:
        return [single]
    tokens = [tok.strip().rstrip(",;") for tok in re.split(r"[\s,]+", raw) if tok.strip().rstrip(",;")]
    if len(tokens) < 2:
        return []
    normalized = [normalize_youtube_url(tok) for tok in tokens]
    if any(u is None for u in normalized):
        return []
    deduped: list[str] = []
    seen: set[str] = set()
    for u in normalized:
        assert u is not None
        if u not in seen:
            seen.add(u)
            deduped.append(u)
    return deduped


def extract_urls(text: str) -> list[str]:
    """Return deduplicated normalized YouTube URLs found in text, preserving order."""
    if not text:
        return []
    seen: set[str] = set()
    urls: list[str] = []
    for match in URL_REGEX.finditer(text):
        cleaned = match.group(0).rstrip(",.;)>]}")
        norm = normalize_youtube_url(cleaned)
        if norm and norm not in seen:
            seen.add(norm)
            urls.append(norm)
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


def get_latest_url_from_clipboard_history(max_items: int = 25, timeout_s: float = 1.5) -> str | None:
    """Return the newest valid YouTube URL from Windows Clipboard History (Win + V), or None."""
    if sys.platform != "win32":
        return None
    try:
        from winrt.windows.applicationmodel.datatransfer import Clipboard, StandardDataFormats
    except Exception:
        return None
    try:
        if not Clipboard.is_history_enabled():
            return None
    except Exception:
        return None

    result: list[str | None] = [None]

    async def _scan_history() -> str | None:
        history = await Clipboard.get_history_items_async()
        items = getattr(history, "items", None)
        if not items:
            return None
        checked = 0
        for item in items:
            if checked >= max_items:
                break
            checked += 1
            content = getattr(item, "content", None)
            if content is None:
                continue
            try:
                if not content.contains(StandardDataFormats.text):
                    continue
                text = await content.get_text_async()
            except Exception:
                continue
            url = extract_url(text or "")
            if url:
                return url
        return None

    def _runner() -> None:
        try:
            result[0] = asyncio.run(_scan_history())
        except Exception:
            result[0] = None

    worker = threading.Thread(target=_runner, name="clipboard-history-read", daemon=True)
    worker.start()
    worker.join(timeout=max(0.1, float(timeout_s)))
    if worker.is_alive():
        return None
    return result[0]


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
