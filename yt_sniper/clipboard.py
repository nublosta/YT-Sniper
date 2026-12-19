from __future__ import annotations

import ipaddress
import re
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

URL_REGEX = re.compile(
    r"(?<!\w)(?:https?://)?(?:www\.|m\.|music\.|gaming\.)?"
    r"(?:youtube(?:-nocookie)?\.com/(?:watch\?[^\s,]*(?:v|list)=[\w-]+|playlist\?[^\s,]*list=[\w-]+|show/[\w-]+|(?:shorts|live|embed|v|clip)/[\w-]+)"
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


def normalize_youtube_url(text: str | None) -> str | None:
    """Validate a YouTube URL (with or without scheme) and return normalized https/http URL."""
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
    if host in ("youtu.be", "www.youtu.be"):
        if not segments or not _YT_ID_TOKEN_RE.match(segments[0]):
            return None
        return candidate

    if not segments:
        return None
    head = segments[0].lower()
    params = parse_qs(query_str, keep_blank_values=False)
    if head == "watch":
        if any(v.strip() for v in params.get("v", [])) or any(v.strip() for v in params.get("list", [])):
            return candidate
        return None
    if head == "playlist":
        if any(v.strip() for v in params.get("list", [])):
            return candidate
        return None
    if head == "show":
        if len(segments) >= 2 and _YT_ID_TOKEN_RE.match(segments[1]):
            return candidate
        return None
    if head in ("shorts", "live", "embed", "v", "clip"):
        if len(segments) >= 2 and _YT_ID_TOKEN_RE.match(segments[1]):
            return candidate
        return None
    return None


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
