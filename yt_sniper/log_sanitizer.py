from __future__ import annotations

import os
import re
from datetime import datetime
from typing import Callable

_VIDEOPLAYBACK_URL_RE = re.compile(
    r"(https?://[^\s'\"<>]*videoplayback)\?[^\s'\"<>)\]]+",
    re.IGNORECASE,
)
_SENSITIVE_HEADER_RE = re.compile(
    r"\b(authorization|proxy-authorization|cookie|set-cookie|x-youtube-identity-token|x-goog-visitor-id)(\s*[:=]\s*)([^\r\n]+)",
    re.IGNORECASE,
)
_BEARER_TOKEN_RE = re.compile(r"\b(Bearer)\s+[A-Za-z0-9._~+/=-]{8,}", re.IGNORECASE)
_SENSITIVE_QUERY_PARAM_RE = re.compile(
    r"([?&](?:access_token|id_token|refresh_token|api_key|token|auth|SAPISID|LOGIN_INFO)=)[^&\s'\"<>)\]]+",
    re.IGNORECASE,
)
_WIN_USERS_RE = re.compile(
    r"(?<!\w)[A-Za-z]:[\\/]Users[\\/][^\\/\s'\"<>:;,*?]+",
    re.IGNORECASE,
)
_NEWLINES_RE = re.compile(r"[\r\n]+")

_ARIA2_INLINE_TICK_RE = re.compile(r"\[#[0-9a-fA-F]{6}\s+[^\]]*\]")
_YTDLP_INTERMEDIATE_PCT_RE = re.compile(r"^\[download\]\s+\d{1,2}\.\d+%\s+of\s+", re.IGNORECASE)
_YTDLP_COMPLETE_PCT_RE = re.compile(r"^\[download\]\s+100(?:\.0+)?%\s+of\s+", re.IGNORECASE)

_VERBOSE_KEEP_PATTERNS = (
    re.compile(r"solving js challenges", re.IGNORECASE),
    re.compile(r"^WARNING:", re.IGNORECASE),
    re.compile(r"^ERROR:", re.IGNORECASE),
    re.compile(r"aria2c", re.IGNORECASE),
    re.compile(r"downloading\s+\d+\s+format\(s\):", re.IGNORECASE),
    re.compile(r"^\[MoveFiles\]", re.IGNORECASE),
)
_VERBOSE_NOISE_PATTERNS = (
    re.compile(r"^\[youtube(?::[^\]]+)?\]\s+Extracting URL:", re.IGNORECASE),
    re.compile(
        r"^\[youtube(?::[^\]]+)?\]\s+[^:]+:\s+Downloading\s+"
        r"(?:webpage|.*\bconfig\b|.*API JSON|player\s|m3u8 information)",
        re.IGNORECASE,
    ),
    re.compile(r"^\[info\]\s+Writing video subtitles to:", re.IGNORECASE),
    re.compile(r"^(?:\[[^\]]+\]\s+)?Deleting\s+(?:existing|original)\s+file\b", re.IGNORECASE),
)

_GOOGLE_TRANSLATOR_RE = re.compile(r"googletranslator", re.IGNORECASE)
_RATE_LIMIT_RE = re.compile(
    r"(?:\b429\b|too\s*many\s*requests|rate[\s-]*limit|quota)",
    re.IGNORECASE,
)

TASK_SEPARATOR_PREFIX = "─── "


def sanitize_log_text(text: str) -> str:
    """Redact signed URLs, auth/session headers, tokens, and local user profile paths."""
    if not text:
        return text
    out = _VIDEOPLAYBACK_URL_RE.sub(r"\1?[REDACTED]", text)
    out = _SENSITIVE_QUERY_PARAM_RE.sub(r"\1[REDACTED]", out)
    out = _SENSITIVE_HEADER_RE.sub(r"\1\2[REDACTED]", out)
    out = _BEARER_TOKEN_RE.sub(r"\1 [REDACTED]", out)
    user_profile = os.environ.get("USERPROFILE", "").strip().rstrip("\\/")
    if user_profile:
        for variant in {user_profile, user_profile.replace("\\", "/")}:
            if variant:
                out = re.sub(re.escape(variant), "%USERPROFILE%", out, flags=re.IGNORECASE)
    out = _WIN_USERS_RE.sub("%USERPROFILE%", out)
    return out


def strip_aria2_progress_ticks(line: str) -> str:
    """Remove inline aria2c progress tick segments that may be glued to summary lines."""
    if not line:
        return ""
    return _ARIA2_INLINE_TICK_RE.sub("", line).strip()


def is_progress_noise(line: str) -> bool:
    """Return True for live aria2c ticks and intermediate yt-dlp percentage lines."""
    clean = (line or "").strip()
    if not clean:
        return False
    if not strip_aria2_progress_ticks(clean):
        return True
    return bool(_YTDLP_INTERMEDIATE_PCT_RE.match(clean))


def is_verbose_noise(line: str) -> bool:
    """Return True for routine yt-dlp extraction lines hidden when verbose=False."""
    clean = (line or "").strip()
    if not clean:
        return False
    if any(pat.search(clean) for pat in _VERBOSE_KEEP_PATTERNS):
        return False
    return any(pat.search(clean) for pat in _VERBOSE_NOISE_PATTERNS)


def compact_google_translator_rate_limit(line: str) -> str | None:
    """Collapse verbose or multi-line GoogleTranslator rate-limit messages into one line."""
    if _GOOGLE_TRANSLATOR_RE.search(line) and _RATE_LIMIT_RE.search(line):
        return "[localize] GoogleTranslator rate limit — falling back to Google gtx"
    return None


def format_task_separator(job_id: str, title: str) -> str:
    """Format a visual separator banner for the start of a queued download task."""
    short_id = (job_id or "").strip()[:8] or "task"
    clean_title = _NEWLINES_RE.sub(" ", sanitize_log_text((title or "").strip()))
    return f"{TASK_SEPARATOR_PREFIX}[{short_id}] {clean_title} ───"


def _classify_level(message: str, *, is_error: bool = False) -> str:
    stripped = (message or "").lstrip()
    low = stripped.lower()
    if is_error or stripped.startswith(("✖", "ERROR:", "FATAL:", "[ERROR]")):
        return "ERROR".center(5)
    if (
        stripped.startswith(("WARNING:", "WARN:", "[WARN]", "[auth]"))
        or "aria2c returned http 403" in low
        or "retrying" in low
        or "falling back to tier 2" in low
        or "timed out — using default" in low
        or "rate limit" in low
    ):
        return "WARN".center(5)
    if (
        stripped.startswith(("✔", "[MoveFiles]", "Loaded:", "Завантажено:", "Completed:", "[meta] Loaded:", "[download] Completed:"))
        or _YTDLP_COMPLETE_PCT_RE.match(stripped)
        or "ready (" in low
    ):
        return "OK".center(5)
    return "INFO".center(5)


class LogFormatter:
    """Format, filter, and redact log lines for UI display."""

    def __init__(
        self,
        *,
        verbose: bool = False,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.verbose = bool(verbose)
        self._clock = clock if clock is not None else datetime.now

    def format_line(self, raw_line: str, *, is_error: bool = False) -> str | None:
        """Return formatted '[HH:MM:SS] [LEVEL] msg' string, or None when filtered out."""
        line = (raw_line or "").strip()
        if not line:
            return None
        if line.startswith(TASK_SEPARATOR_PREFIX) or (len(line) >= 10 and set(line) == {"-"}):
            return sanitize_log_text(line)
        line = strip_aria2_progress_ticks(line)
        if not line:
            return None
        if is_progress_noise(line):
            return None
        if (not self.verbose) and is_verbose_noise(line):
            return None

        compacted = compact_google_translator_rate_limit(line)
        if compacted is not None:
            message = compacted
            level = "WARN".center(5)
        else:
            message = _NEWLINES_RE.sub(" ", sanitize_log_text(line)).strip()
            level = _classify_level(message, is_error=is_error)

        ts = self._clock().strftime("%H:%M:%S")
        return f"[{ts}] [{level}] {message}"
