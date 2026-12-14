from __future__ import annotations

import ctypes
import json
import locale
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable, Iterator

from .config import AppConfig
from .models import (
    AudioTrackOption,
    DownloadJob,
    DownloadProgress,
    ErrorCategory,
    JobStatus,
    SubtitleTrackOption,
    TranslatedError,
    VideoFormatOption,
    VideoMetadata,
)

DEFAULT_PLAYER_CLIENT = "tv,visionos"

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
SUBTITLE_EXTS = {".vtt", ".srt", ".ass", ".ssa", ".ttml", ".srv1", ".srv2", ".srv3", ".json3", ".lrc"}

LANGUAGE_NAMES = {
    "en": "English", "es": "Spanish", "fr": "French", "de": "German", "pt": "Portuguese",
    "ja": "Japanese", "ko": "Korean", "zh": "Chinese", "hi": "Hindi", "ar": "Arabic",
    "ru": "Russian", "it": "Italian", "tr": "Turkish", "uk": "Ukrainian", "pl": "Polish",
    "nl": "Dutch", "id": "Indonesian", "vi": "Vietnamese", "th": "Thai", "sv": "Swedish",
}
_NAME_TO_CODE = {name.lower(): code for code, name in LANGUAGE_NAMES.items()}


def _primary_lang(code: str | None) -> str:
    return (code or "").strip().split("-")[0].lower()


def get_system_language() -> str:
    """Detect the user's active OS UI/locale language code dynamically."""
    try:
        if hasattr(ctypes, "windll"):
            lang_id = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            win_tag = locale.windows_locale.get(lang_id, "")
            if win_tag:
                return _primary_lang(win_tag.split("_")[0])
    except Exception:
        pass

    for candidate in (locale.getlocale()[0], os.environ.get("LANG")):
        if not candidate:
            continue
        token = re.split(r"[._-]", str(candidate).strip())[0]
        if len(token) in (2, 3) and token.isascii() and token.isalpha():
            return token.lower()
        mapped = _NAME_TO_CODE.get(token.lower())
        if mapped:
            return mapped
    return ""


def sort_subtitle_options(
    subtitles: list[SubtitleTrackOption],
    original_lang: str = "",
    selected_audio_langs: set[str] | None = None,
    system_lang: str | None = None,
) -> list[SubtitleTrackOption]:
    """Sort subtitles: 1) video original, 2) checked audio langs, 3) OS locale, 4) alphabetical."""
    orig = _primary_lang(original_lang)
    sel_audio = {_primary_lang(c) for c in (selected_audio_langs or set()) if _primary_lang(c)}
    sys_lang = _primary_lang(get_system_language() if system_lang is None else system_lang)

    def sort_key(s: SubtitleTrackOption) -> tuple:
        p = _primary_lang(s.lang_code)
        if orig and p == orig:
            tier = 0
        elif p in sel_audio:
            tier = 1
        elif sys_lang and p == sys_lang:
            tier = 2
        else:
            tier = 3
        return (tier, s.lang_code.lower() != p, s.label.lower())

    return sorted(subtitles, key=sort_key)


def get_temp_root() -> Path:
    return Path(tempfile.gettempdir()) / "YT-Sniper"


def get_job_staging_dir(job_id: str) -> Path:
    return get_temp_root() / (job_id or "job")


def cleanup_staging_dir(staging_dir: Path) -> None:
    """Remove a per-job staging folder, retrying briefly for Windows file handle release."""
    for attempt in range(4):
        if not staging_dir.exists():
            return
        shutil.rmtree(staging_dir, ignore_errors=True)
        if not staging_dir.exists():
            return
        if attempt < 3:
            time.sleep(0.15)


def purge_stale_temp_dirs(max_age_seconds: float = 86400.0, temp_root: Path | None = None) -> int:
    """Delete leftover YT-Sniper staging folders older than max_age_seconds."""
    root = temp_root if temp_root is not None else get_temp_root()
    if not root.is_dir():
        return 0
    cutoff = time.time() - max_age_seconds
    removed = 0
    try:
        for entry in root.iterdir():
            if not entry.is_dir():
                continue
            try:
                if entry.stat().st_mtime < cutoff:
                    shutil.rmtree(entry, ignore_errors=True)
                    if not entry.exists():
                        removed += 1
            except OSError:
                continue
    except OSError:
        pass
    return removed

ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
AUTH_ERROR_PATTERNS = (
    "sign in",
    "confirm your age",
    "age-restricted",
    "inappropriate for some users",
    "not a bot",
    "members-only",
    "member-only",
    "join this channel",
    "channel's members",
    "private video",
    "login required",
    "use --cookies",
    "403",
    "401",
)


def _is_auth_restricted_error(text: str) -> bool:
    low = (text or "").replace("’", "'").lower()
    return any(pat in low for pat in AUTH_ERROR_PATTERNS)


class UserCancelledError(Exception):
    """Raised when the user cancels a modal fallback or auth prompt."""


class EngineError(RuntimeError):
    """Error carrying both a human-readable message and raw diagnostic log."""

    def __init__(self, translated: TranslatedError) -> None:
        self.translated = translated
        super().__init__(translated.reason)


def translate_error(raw_text: str, *, used_cookies: bool = False) -> TranslatedError:
    """Translate raw yt-dlp/ffmpeg/aria2c errors into plain-English explanations."""
    raw = (raw_text or "").strip()
    low = raw.replace("’", "'").lower()

    if any(k in low for k in ("yt-dlp was not found", "yt-dlp.exe not found", "ffmpeg was not found",
                              "ffmpeg not found", "ffprobe not found")):
        return TranslatedError(
            ErrorCategory.DEPENDENCY_MISSING,
            "Required dependency (yt-dlp or ffmpeg) is missing. Use the dependency guide or click Reload.",
            raw,
        )

    if any(k in low for k in ("geo-restricted", "not available in your country",
                              "made this video available in your country")):
        return TranslatedError(
            ErrorCategory.VIDEO_UNAVAILABLE,
            "This video is geo-restricted and not available in your region.",
            raw,
        )

    if any(k in low for k in ("live event will begin", "premieres in", "this live event",
                              "live stream recording is not available", "is offline", "upcoming")):
        return TranslatedError(
            ErrorCategory.VIDEO_UNAVAILABLE,
            "This video is an active live stream or upcoming premiere that cannot be downloaded yet.",
            raw,
        )

    if any(k in low for k in ("requested format is not available", "no video formats found",
                              "only images are available", "no suitable formats",
                              "requested subtitle", "requested format not available")):
        return TranslatedError(
            ErrorCategory.FORMAT_UNAVAILABLE,
            "The requested video quality, audio track, or subtitle is not available for this video. "
            "Try refreshing or choosing a different quality.",
            raw,
        )

    is_members = any(k in low for k in ("members-only", "member-only", "join this channel", "channel's members"))
    is_age = any(k in low for k in ("confirm your age", "age-restricted", "inappropriate for some users"))
    is_private = "private video" in low
    is_bot = "not a bot" in low
    is_signin = any(k in low for k in ("sign in", "login required", "use --cookies"))
    if is_members or is_age or is_private or is_bot or is_signin:
        if used_cookies:
            return TranslatedError(
                ErrorCategory.COOKIES_INVALID,
                "Your cookies.txt appears expired, invalid, or lacks access to this video. "
                "Re-export a fresh cookies.txt file and click Reload.",
                raw,
            )
        if is_members:
            detail = "This video is Members-only and requires a valid cookies.txt from an enrolled account."
        elif is_age:
            detail = "This video is age-restricted and requires sign-in via a valid cookies.txt file."
        elif is_private:
            detail = "This video is private and requires authorized access via a valid cookies.txt file."
        elif is_bot:
            detail = "YouTube requested anti-bot verification. Please configure a valid cookies.txt file."
        else:
            detail = "This video requires sign-in and cannot be downloaded without a valid cookies.txt file."
        return TranslatedError(ErrorCategory.AUTH_REQUIRED, detail, raw)

    is_po_or_403 = any(k in low for k in ("po token", "po_token", "gvs po token", "http error 403",
                                          "403: forbidden", "403 forbidden", "http error 401",
                                          "401: unauthorized", "401 unauthorized"))
    if is_po_or_403:
        if used_cookies:
            return TranslatedError(
                ErrorCategory.COOKIES_INVALID,
                "YouTube returned HTTP 401/403 while using cookies.txt — your cookies may be expired or invalid. "
                "Re-export a fresh cookies.txt file and click Reload.",
                raw,
            )
        return TranslatedError(
            ErrorCategory.HTTP_BLOCKED,
            "YouTube blocked the request (HTTP 403 / PO-token restriction). "
            "Try updating yt-dlp or configuring a valid cookies.txt file.",
            raw,
        )

    if any(k in low for k in ("video unavailable", "this video is unavailable", "video has been removed",
                              "has been deleted", "account associated with this video has been terminated",
                              "no longer available")):
        return TranslatedError(
            ErrorCategory.VIDEO_UNAVAILABLE,
            "This video is unavailable, deleted, or has been removed by the uploader.",
            raw,
        )

    if any(k in low for k in ("timed out", "timeout", "getaddrinfo", "failed to resolve",
                              "name or service not known", "connection reset", "connection refused",
                              "unable to download webpage", "network is unreachable",
                              "ssl:", "eof occurred", "aria2c exited", "aria2")):
        if "aria2" in low:
            return TranslatedError(
                ErrorCategory.NETWORK_ERROR,
                "aria2c failed to connect or timed out during multi-connection download. "
                "Check your connection or try again.",
                raw,
            )
        return TranslatedError(
            ErrorCategory.NETWORK_ERROR,
            "Network or DNS timeout while contacting YouTube. Check your internet connection and try again.",
            raw,
        )

    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    err_lines = [ln for ln in lines if ln.upper().startswith("ERROR")]
    chosen = err_lines[-1] if err_lines else (lines[-1] if lines else "Download failed with an unexpected error.")
    cleaned = re.sub(r"^ERROR:\s*(?:\[[^\]]+\]\s*[^:]+:\s*)?", "", chosen, flags=re.IGNORECASE).strip()
    return TranslatedError(ErrorCategory.UNKNOWN, cleaned or chosen, raw)
PROGRESS_RE = re.compile(
    r"\[download\]\s+(?P<pct>\d+(?:\.\d+)?)%\s+of\s+~?\s*(?P<total>\S+)"
    r"(?:\s+in\s+\S+)?(?:\s+at\s+(?P<speed>[^(\r\n]+?))?(?:\s+ETA\s+(?P<eta>\S+))?(?:\s+\(frag.*\))?\s*$"
)
FRAG_RE = re.compile(r"\(frag\s+(?P<cur>\d+)/(?P<tot>\d+)\)")
ARIA2_PROGRESS_RE = re.compile(
    r"\[#[0-9a-fA-F]+\s+(?P<downloaded>\S+?)/(?P<total>\S+?)\((?P<pct>\d+(?:\.\d+)?)%\)"
    r"(?:\s+CN:\d+)?(?:\s+DL:(?P<speed>\S+))?(?:\s+ETA:(?P<eta>[^\]]+))?\]"
)
DEST_RE = re.compile(r"\[download\]\s+Destination:\s+(?P<path>.+)$")
ALREADY_RE = re.compile(r"\[download\]\s+(?P<path>.+)\s+has already been downloaded")
MERGER_RE = re.compile(r'\[Merger\]\s+Merging formats into\s+"(?P<path>.+)"')
EXTRACT_RE = re.compile(r"\[ExtractAudio\]\s+Destination:\s+(?P<path>.+)$")


def _decode_console_bytes(raw: bytes) -> str:
    """Decode console output: UTF-8 first, then locale / cp1251 / cp866 fallbacks."""
    encodings = ["utf-8"]
    pref = (locale.getpreferredencoding(False) or "").lower()
    if pref and pref.replace("-", "") != "utf8":
        encodings.append(pref)
    encodings += ["cp1251", "cp866"]
    for enc in encodings:
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def sanitize_windows_filename(title: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", title or "")
    name = re.sub(r"\s+", " ", name).strip().rstrip(". ")
    return name or "video"


def _is_unknown_metric(value: str) -> bool:
    if not value:
        return True
    return "unknown" in value.lower() or value.strip().upper() in ("N/A", "NA", "--:--")


def format_duration(seconds: int | float | None) -> str:
    if not seconds or seconds <= 0:
        return "Live / Unknown"
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _num(value, default=0.0) -> float:
    return float(value) if isinstance(value, (int, float)) else default


def _is_video(f: dict) -> bool:
    vc = f.get("vcodec")
    h = f.get("height")
    return bool(vc) and vc != "none" and isinstance(h, int) and h > 0


def _is_audio_only(f: dict) -> bool:
    ac = f.get("acodec")
    vc = f.get("vcodec")
    return bool(ac) and ac != "none" and (not vc or vc == "none")


def _is_direct_https(f: dict) -> bool:
    proto = str(f.get("protocol") or "").lower()
    return "m3u8" not in proto


def _video_rank(f: dict) -> tuple:
    video_only = f.get("acodec") in (None, "none")
    return (1 if _is_direct_https(f) else 0, 1 if video_only else 0, _num(f.get("vbr")) or _num(f.get("tbr")))


def _is_mp4_friendly(f: dict) -> bool:
    vc = str(f.get("vcodec") or "").lower()
    return vc.startswith(("avc1", "h264")) or f.get("ext") == "mp4"


def _language_name(code: str) -> str:
    primary = code.split("-")[0].lower()
    return LANGUAGE_NAMES.get(primary, code.upper())


def _parse_video_options(formats: list[dict]) -> list[VideoFormatOption]:
    buckets: dict[tuple[int, int], dict] = {}
    for f in formats:
        if not _is_video(f):
            continue
        fps = int(_num(f.get("fps")))
        key = (f["height"], fps if fps > 30 else 0)
        b = buckets.setdefault(key, {"best": None, "mp4": None})
        if b["best"] is None or _video_rank(f) > _video_rank(b["best"]):
            b["best"] = f
        if _is_mp4_friendly(f) and (b["mp4"] is None or _video_rank(f) > _video_rank(b["mp4"])):
            b["mp4"] = f

    options: list[VideoFormatOption] = []
    for (height, fps), b in sorted(buckets.items(), key=lambda kv: kv[0], reverse=True):
        label = f"{height}p {fps}fps" if fps else f"{height}p"
        best_id = str(b["best"]["format_id"])
        mp4_id = str(b["mp4"]["format_id"]) if b["mp4"] else best_id
        options.append(VideoFormatOption(label, height, fps or None, best_id, mp4_id))
    options.append(VideoFormatOption("Audio Only", None, None, None, None, is_audio_only=True))
    return options


def _parse_audio_options(
    formats: list[dict],
    video_language: str | None = None,
    system_lang: str | None = None,
) -> tuple[list[AudioTrackOption], bool, str]:
    audio = [f for f in formats if _is_audio_only(f)]
    vid_primary = _primary_lang(video_language)
    default = AudioTrackOption("Best Audio (Auto)", "", "", "bestaudio", "bestaudio[ext=m4a]")
    if not audio:
        return [default], False, vid_primary

    explicit_orig_langs = [
        _primary_lang(f.get("language"))
        for f in audio
        if "original" in str(f.get("format_note") or "").lower()
        and "dubbed" not in str(f.get("format_note") or "").lower()
        and "descriptive" not in str(f.get("format_note") or "").lower()
    ]
    original_lang = vid_primary or next((l for l in explicit_orig_langs if l), "")

    groups: dict[tuple[str, str], dict] = {}
    for f in audio:
        lang = str(f.get("language") or "").strip()
        primary = _primary_lang(lang)
        note = str(f.get("format_note") or "").lower()
        if "descriptive" in note:
            role = "Audio Description"
        elif "dubbed" in note:
            role = "Dubbed"
        elif original_lang and primary == original_lang:
            role = "Original"
        else:
            role = ""
        g = groups.setdefault((lang.lower(), role), {"lang": lang, "role": role, "best": None, "m4a": None})
        is_drc = "drc" in note or "drc" in str(f.get("format_id") or "").lower()
        rate = _num(f.get("abr")) or _num(f.get("tbr"))
        rank = (1 if _is_direct_https(f) else 0, 0 if is_drc else 1, rate)
        if g["best"] is None or rank > g["best_rank"]:
            g["best"], g["best_rank"] = f, rank
        is_m4a = f.get("ext") == "m4a" or str(f.get("acodec") or "").startswith("mp4a")
        if is_m4a and (g["m4a"] is None or rank > g["m4a_rank"]):
            g["m4a"], g["m4a_rank"] = f, rank

    if len(groups) < 2 or all(not k[0] and not k[1] for k in groups):
        return [default], True, original_lang

    options: list[AudioTrackOption] = []
    for g in groups.values():
        name = _language_name(g["lang"]) if g["lang"] else "Unknown"
        label = name + (f" ({g['role']})" if g["role"] else "")
        rate = int(_num(g["best"].get("abr")) or _num(g["best"].get("tbr")))
        if rate:
            label += f" — {rate} kbps"
        options.append(
            AudioTrackOption(
                label=label,
                language=g["lang"],
                role=g["role"],
                best_format_id=str(g["best"]["format_id"]),
                m4a_format_id=str(g["m4a"]["format_id"]) if g["m4a"] else None,
                bitrate_kbps=rate or None,
            )
        )

    sys_lang = _primary_lang(get_system_language() if system_lang is None else system_lang)

    def audio_sort_key(o: AudioTrackOption) -> tuple:
        p = _primary_lang(o.language)
        if o.role == "Original" or (original_lang and p == original_lang):
            tier = 0
        elif sys_lang and p == sys_lang:
            tier = 1
        else:
            tier = 2
        return (tier, o.role != "Original", o.role == "Audio Description", o.label.lower())

    options.sort(key=audio_sort_key)
    return options, True, original_lang


def _parse_subtitle_options(
    subtitles_dict: dict | None,
    original_lang: str = "",
    selected_audio_langs: set[str] | None = None,
    system_lang: str | None = None,
) -> list[SubtitleTrackOption]:
    if not isinstance(subtitles_dict, dict):
        return []
    options: list[SubtitleTrackOption] = []
    for lang_code, formats in subtitles_dict.items():
        if not lang_code or lang_code == "live_chat" or not formats:
            continue
        code = str(lang_code)
        raw_name = ""
        if isinstance(formats, list) and isinstance(formats[0], dict):
            raw_name = str(formats[0].get("name") or "").strip()
        name = raw_name or _language_name(code)
        label = name if name.lower() == code.lower() else f"{name} ({code})"
        options.append(SubtitleTrackOption(lang_code=code, label=label, is_auto=False))
    return sort_subtitle_options(
        options,
        original_lang=original_lang,
        selected_audio_langs=selected_audio_langs,
        system_lang=system_lang,
    )


def parse_metadata(url: str, data: dict) -> VideoMetadata:
    formats = data.get("formats") or []
    thumb = data.get("thumbnail")
    if not thumb:
        for t in reversed(data.get("thumbnails") or []):
            if t.get("url"):
                thumb = t["url"]
                break
    video_options = _parse_video_options(formats)
    audio_options, has_sep, original_lang = _parse_audio_options(formats, video_language=data.get("language"))
    subtitles = _parse_subtitle_options(data.get("subtitles"), original_lang=original_lang)
    duration = data.get("duration")
    return VideoMetadata(
        url=url,
        title=data.get("title") or "Untitled",
        channel=data.get("uploader") or data.get("channel") or "Unknown Channel",
        duration_seconds=int(duration) if isinstance(duration, (int, float)) else None,
        duration_text=format_duration(duration),
        thumbnail_url=thumb,
        video_options=video_options,
        audio_options=audio_options,
        has_separate_audio=has_sep,
        subtitles=subtitles,
        original_language=original_lang,
    )


def _iter_console_lines(stream) -> Iterator[bytes]:
    """Yield raw console lines split on both \\r and \\n as bytes arrive."""
    buf = bytearray()
    read1 = getattr(stream, "read1", None)
    while True:
        chunk = read1(1024) if read1 is not None else stream.read(64)
        if not chunk:
            break
        buf.extend(chunk)
        while True:
            idx_r = buf.find(b"\r")
            idx_n = buf.find(b"\n")
            if idx_r == -1 and idx_n == -1:
                break
            if idx_r == -1:
                idx = idx_n
            elif idx_n == -1:
                idx = idx_r
            else:
                idx = min(idx_r, idx_n)
            line = bytes(buf[:idx])
            del buf[: idx + 1]
            yield line
    if buf:
        yield bytes(buf)


def parse_progress_line(line: str) -> tuple[str, dict] | None:
    line = line.strip()
    if not line:
        return None
    m = PROGRESS_RE.search(line)
    if m:
        pct = float(m.group("pct"))
        frag_m = FRAG_RE.search(line)
        if frag_m:
            tot = int(frag_m.group("tot"))
            if tot > 0:
                pct = round(min(100.0, max(0.0, (int(frag_m.group("cur")) / tot) * 100.0)), 2)
        return "progress", {
            "percent": pct,
            "total": m.group("total"),
            "speed": (m.group("speed") or "").strip(),
            "eta": m.group("eta") or "",
        }
    m = ARIA2_PROGRESS_RE.search(line)
    if m:
        spd = (m.group("speed") or "").strip()
        if spd and not spd.endswith("/s"):
            spd += "/s"
        return "progress", {
            "percent": float(m.group("pct")),
            "total": f"{m.group('downloaded')}/{m.group('total')}",
            "speed": spd,
            "eta": (m.group("eta") or "").strip(),
        }
    m = MERGER_RE.search(line)
    if m:
        return "merging", {"detail": line, "output_path": m.group("path")}
    m = EXTRACT_RE.search(line)
    if m:
        return "merging", {"detail": line, "output_path": m.group("path").strip()}
    if line.startswith(("[Merger]", "[Fixup", "[ExtractAudio]", "[VideoRemuxer]", "[VideoConvertor]", "[EmbedSubtitle]")):
        return "merging", {"detail": line, "output_path": ""}
    m = DEST_RE.search(line)
    if m:
        return "destination", {"output_path": m.group("path").strip()}
    m = ALREADY_RE.search(line)
    if m:
        return "destination", {"output_path": m.group("path").strip(), "already": True}
    return None


class YTDLPEngine:
    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self._lock = threading.Lock()
        self._active_proc: subprocess.Popen | None = None
        self._cancelled = False

    # ------------------------------------------------------------------ helpers
    def _env(self) -> dict:
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        extra_dirs: list[str] = []
        if self.config.aria2c_path is not None:
            extra_dirs.append(str(self.config.aria2c_path.parent))
        if self.config.deno_path is not None:
            d = str(self.config.deno_path.parent)
            if d not in extra_dirs:
                extra_dirs.append(d)
        if extra_dirs:
            cur_path = env.get("PATH", "")
            prefix = os.pathsep.join(extra_dirs)
            env["PATH"] = f"{prefix}{os.pathsep}{cur_path}" if cur_path else prefix
        return env

    def _base_cmd(self, use_cookies: bool = False) -> list[str]:
        env = self.config.check_environment()
        if not env.yt_dlp_ok or self.config.yt_dlp_path is None:
            raise EngineError(
                TranslatedError(
                    ErrorCategory.DEPENDENCY_MISSING,
                    "yt-dlp was not found in the application folder or system PATH.",
                )
            )
        cmd = [str(self.config.yt_dlp_path), "--encoding", "utf-8"]
        if env.ffmpeg_ok and self.config.ffmpeg_path is not None:
            cmd += ["--ffmpeg-location", str(self.config.ffmpeg_path.parent)]
        if env.deno_ok:
            cmd += ["--js-runtimes", "deno"]
        cmd += ["--extractor-args", f"youtube:player_client={DEFAULT_PLAYER_CLIENT}"]
        if use_cookies and env.cookies_ok:
            cmd += ["--cookies", str(self.config.cookies_path)]
        return cmd

    # ----------------------------------------------------------------- metadata
    def _run_metadata_attempt(self, url: str, use_cookies: bool) -> VideoMetadata:
        cmd = self._base_cmd(use_cookies=use_cookies) + [
            "--dump-single-json", "--no-playlist", "--no-warnings", url
        ]
        try:
            proc = subprocess.run(
                cmd, capture_output=True,
                creationflags=CREATE_NO_WINDOW, env=self._env(), timeout=120,
            )
        except FileNotFoundError as e:
            raw = f"yt-dlp.exe not found at {self.config.yt_dlp_path}: {e}"
            raise EngineError(translate_error(raw, used_cookies=use_cookies))
        except subprocess.TimeoutExpired:
            raise EngineError(translate_error("Timed out while fetching video metadata.", used_cookies=use_cookies))
        out_text = _decode_console_bytes(proc.stdout or b"")
        err_text = _decode_console_bytes(proc.stderr or b"")
        if proc.returncode != 0 or not out_text.strip():
            raw = err_text.strip() or f"yt-dlp exited with code {proc.returncode}"
            raise EngineError(translate_error(raw, used_cookies=use_cookies))
        try:
            data = json.loads(out_text)
        except json.JSONDecodeError as e:
            raise EngineError(
                TranslatedError(ErrorCategory.UNKNOWN, f"Could not parse yt-dlp metadata output: {e}", out_text[:1000])
            )
        return parse_metadata(url, data)

    def fetch_metadata(
        self,
        url: str,
        on_log: Callable[[str], None] | None = None,
        force_cookies: bool = False,
        on_auth_required: Callable[[], bool] | None = None,
    ) -> VideoMetadata:
        try:
            return self._run_metadata_attempt(url, use_cookies=force_cookies)
        except EngineError as e:
            is_auth_or_block = (
                e.translated.category in (ErrorCategory.AUTH_REQUIRED, ErrorCategory.HTTP_BLOCKED)
                or _is_auth_restricted_error(e.translated.raw_log)
            )
            if not force_cookies and is_auth_or_block:
                if self.config.check_environment().cookies_ok:
                    if on_log:
                        on_log("[auth] Access restricted anonymously — retrying with cookies.txt (8 threads)...")
                    return self._run_metadata_attempt(url, use_cookies=True)
                if e.translated.category == ErrorCategory.AUTH_REQUIRED and on_auth_required is not None:
                    if not on_auth_required() or not self.config.check_environment().cookies_ok:
                        raise UserCancelledError("Cancelled by user.")
                    if on_log:
                        on_log("[auth] cookies.txt configured — retrying with cookies.txt (8 threads)...")
                    return self._run_metadata_attempt(url, use_cookies=True)
            raise

    # ------------------------------------------------------------------- update
    def update_engine(self, on_output: Callable[[str], None] | None = None) -> tuple[bool, str]:
        env = self.config.check_environment()
        if not env.yt_dlp_ok or self.config.yt_dlp_path is None:
            return False, "yt-dlp was not found in the application folder or system PATH."
        try:
            proc = subprocess.Popen(
                [str(self.config.yt_dlp_path), "-U"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                creationflags=CREATE_NO_WINDOW, env=self._env(),
            )
        except OSError as e:
            return False, f"Could not run yt-dlp: {e}"
        lines: list[str] = []
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            line = _decode_console_bytes(raw_line).strip()
            if line:
                lines.append(line)
                if on_output:
                    on_output(line)
        code = proc.wait()
        summary = lines[-1] if lines else ("Update finished." if code == 0 else f"Exited with code {code}")
        return code == 0, summary

    # ----------------------------------------------------------------- download
    @staticmethod
    def _pick_audio_id(a: AudioTrackOption, keep_mkv: bool) -> str:
        return a.best_format_id if keep_mkv else (a.m4a_format_id or a.best_format_id)

    @staticmethod
    def _audio_disposition_args(count: int) -> list[str]:
        parts = ["-disposition:a:0", "default"]
        for i in range(1, count):
            parts += [f"-disposition:a:{i}", "0"]
        return ["--postprocessor-args", "Merger+ffmpeg:" + " ".join(parts)]

    def build_download_command(
        self,
        job: DownloadJob,
        has_separate_audio: bool = True,
        staging_dir: Path | None = None,
        use_cookies: bool | None = None,
    ) -> list[str]:
        env = self.config.check_environment()
        effective_cookies = bool(job.force_cookies if use_cookies is None else use_cookies) and env.cookies_ok
        threads = 8 if effective_cookies else 16
        stage = staging_dir if staging_dir is not None else get_job_staging_dir(job.job_id)
        cmd = self._base_cmd(use_cookies=effective_cookies) + [
            "--newline", "--progress", "--no-playlist", "--windows-filenames",
            "--concurrent-fragments", str(threads),
            "--http-chunk-size", "10M",
            "-S", "proto:https",
            "-P", f"temp:{stage}",
            "-P", f"home:{self.config.downloads_dir}",
            "-o", "%(title)s.%(ext)s",
        ]
        if env.aria2c_ok and self.config.aria2c_path is not None:
            cmd += [
                "--downloader", "aria2c",
                "--downloader-args",
                f"aria2c:-x {threads} -s {threads} -k 1M --min-split-size=1M --file-allocation=none --summary-interval=0 --console-log-level=warn",
            ]
        audios = job.selected_audios
        v = job.video_option
        if v.is_audio_only:
            if len(audios) >= 2:
                audio_ids = [self._pick_audio_id(a, job.keep_mkv) for a in audios]
                cmd += ["--audio-multistreams", "-f", "+".join(audio_ids)]
                cmd += self._audio_disposition_args(len(audios))
                cmd += ["--merge-output-format", "mkv" if job.keep_mkv else "m4a"]
            else:
                if len(audios) == 1:
                    audio_id = self._pick_audio_id(audios[0], job.keep_mkv)
                else:
                    audio_id = "bestaudio" if job.keep_mkv else "bestaudio[ext=m4a]"
                cmd += ["-f", f"{audio_id}/bestaudio/best"]
                if not job.keep_mkv:
                    cmd += ["-x", "--audio-format", "m4a"]
        else:
            video_id = v.best_format_id if job.keep_mkv else (v.mp4_format_id or v.best_format_id)
            if has_separate_audio:
                if len(audios) >= 2:
                    audio_ids = [self._pick_audio_id(a, job.keep_mkv) for a in audios]
                    cmd += ["--audio-multistreams"]
                    fmt = f"{video_id}+" + "+".join(audio_ids)
                    cmd += ["-f", fmt, "--merge-output-format", "mkv" if job.keep_mkv else "mp4"]
                    cmd += self._audio_disposition_args(len(audios))
                else:
                    if len(audios) == 1 and audios[0].best_format_id != "bestaudio":
                        audio_id = self._pick_audio_id(audios[0], job.keep_mkv)
                        fmt = f"{video_id}+{audio_id}/{video_id}+bestaudio/{video_id}"
                    else:
                        fmt = (f"{video_id}+bestaudio/{video_id}" if job.keep_mkv
                               else f"{video_id}+bestaudio[ext=m4a]/{video_id}+bestaudio/{video_id}")
                    cmd += ["-f", fmt, "--merge-output-format", "mkv" if job.keep_mkv else "mp4"]
            else:
                cmd += ["-f", str(video_id), "--merge-output-format", "mkv" if job.keep_mkv else "mp4"]

        if job.selected_subtitles and not v.is_audio_only:
            lang_codes = ",".join(s.lang_code for s in job.selected_subtitles)
            cmd += ["--embed-subs", "--sub-langs", lang_codes]
            if not job.keep_mkv:
                cmd += ["--sub-format", "srt"]

        cmd.append(job.url)
        return cmd

    def resolve_output_path(self, job: DownloadJob, started_at: float | None = None) -> str:
        """Build the final path from the known output dir + sanitized title (not console output)."""
        if job.video_option.is_audio_only:
            ext = "" if job.keep_mkv else ".m4a"
        else:
            ext = ".mkv" if job.keep_mkv else ".mp4"
        out_dir = self.config.downloads_dir
        expected = out_dir / f"{sanitize_windows_filename(job.title)}{ext}"
        if ext and expected.is_file():
            return str(expected)
        if job.output_path and "\ufffd" not in job.output_path and Path(job.output_path).is_file():
            return job.output_path
        if started_at is not None and out_dir.is_dir():
            audio_exts = {".webm", ".opus", ".m4a", ".mp3", ".ogg"}
            best: Path | None = None
            best_mtime = 0.0
            try:
                for p in out_dir.iterdir():
                    if not p.is_file() or p.suffix.lower() in (".part", ".ytdl"):
                        continue
                    if ext:
                        if p.suffix.lower() != ext:
                            continue
                    elif p.suffix.lower() not in audio_exts:
                        continue
                    mtime = p.stat().st_mtime
                    if mtime >= started_at - 2.0 and mtime > best_mtime:
                        best, best_mtime = p, mtime
            except OSError:
                pass
            if best is not None:
                return str(best)
        return str(expected)

    def _execute_download_attempt(
        self,
        job: DownloadJob,
        has_separate_audio: bool,
        staging_dir: Path,
        use_cookies: bool,
        on_progress: Callable[[DownloadProgress], None],
        on_log: Callable[[str], None],
    ) -> tuple[JobStatus, str, str]:
        try:
            cmd = self.build_download_command(
                job,
                has_separate_audio,
                staging_dir=staging_dir,
                use_cookies=use_cookies,
            )
        except RuntimeError as e:
            return JobStatus.FAILED, str(e), str(e)
        staging_dir.mkdir(parents=True, exist_ok=True)
        with self._lock:
            self._cancelled = False
        try:
            proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                creationflags=CREATE_NO_WINDOW, env=self._env(),
            )
        except OSError as e:
            return JobStatus.FAILED, f"Could not start yt-dlp.exe: {e}", str(e)
        with self._lock:
            self._active_proc = proc

        # Weighted overall progress: video stream dominates, audio tracks share the audio slice.
        n_audio = max(1, len(job.selected_audios))
        if job.video_option.is_audio_only:
            weights = [1.0 / n_audio] * n_audio
        elif has_separate_audio:
            weights = [0.85] + [0.15 / n_audio] * n_audio
        else:
            weights = [1.0]
        stream_idx = 0
        stream_max_pct = 0.0
        media_streams_started = 0
        is_sub_stream = False
        progress = DownloadProgress(stage="Starting", detail="Starting yt-dlp…")
        on_progress(progress)
        last_error = ""
        diag_lines: list[str] = []
        recent_lines: list[str] = []
        last_speed = ""
        last_eta = ""
        assert proc.stdout is not None
        try:
            for raw in _iter_console_lines(proc.stdout):
                line = ANSI_ESCAPE_RE.sub("", _decode_console_bytes(raw)).strip()
                if not line:
                    continue
                on_log(line)
                parsed = parse_progress_line(line)
                if not parsed or parsed[0] != "progress":
                    recent_lines.append(line)
                    if len(recent_lines) > 20:
                        recent_lines.pop(0)
                if (
                    line.startswith("ERROR")
                    or "HTTP Error" in line
                    or "aria2c exited" in line
                    or _is_auth_restricted_error(line)
                ):
                    last_error = line
                    diag_lines.append(line)
                if not parsed:
                    continue
                kind, info = parsed
                if kind == "destination":
                    out_path = info.get("output_path") or ""
                    if Path(out_path).suffix.lower() in SUBTITLE_EXTS:
                        is_sub_stream = True
                    else:
                        is_sub_stream = False
                        if out_path:
                            job.output_path = out_path
                        if media_streams_started > 0 and stream_idx < len(weights) - 1 and not info.get("already"):
                            stream_idx += 1
                            stream_max_pct = 0.0
                            last_eta = ""
                        media_streams_started += 1
                elif kind == "progress":
                    if is_sub_stream:
                        progress = DownloadProgress(
                            percent=progress.percent,
                            stage="Downloading",
                            detail="Downloading subtitles...",
                        )
                        on_progress(progress)
                        continue
                    stream_max_pct = max(stream_max_pct, info["percent"])
                    base = sum(weights[:stream_idx])
                    w = weights[min(stream_idx, len(weights) - 1)]
                    overall = round(min(100.0, (base + w * stream_max_pct / 100.0) * 100.0), 2)
                    total = "" if _is_unknown_metric(info["total"]) else info["total"]
                    if not _is_unknown_metric(info["speed"]):
                        last_speed = info["speed"]
                    if not _is_unknown_metric(info["eta"]):
                        last_eta = info["eta"]
                    elif info["percent"] >= 100.0:
                        last_eta = ""
                    detail = ("Starting stream..." if not (last_speed or last_eta)
                              else f"Stream {min(stream_idx + 1, len(weights))}/{len(weights)}")
                    progress = DownloadProgress(
                        percent=max(overall, progress.percent),
                        total_size=total, speed=last_speed, eta=last_eta,
                        stage="Downloading", detail=detail,
                    )
                    on_progress(progress)
                elif kind == "merging":
                    if info.get("output_path"):
                        job.output_path = info["output_path"]
                    progress = DownloadProgress(
                        percent=99.0 if progress.percent < 99.0 else progress.percent,
                        stage="Merging", detail=info["detail"],
                    )
                    on_progress(progress)
        finally:
            code = proc.wait()
            with self._lock:
                self._active_proc = None
                cancelled = self._cancelled

        if cancelled:
            return JobStatus.CANCELLED, "Cancelled by user.", ""
        if code == 0:
            return JobStatus.COMPLETED, "", ""
        err_msg = last_error or f"yt-dlp exited with code {code}"
        raw_diag = "\n".join(diag_lines) if diag_lines else ("\n".join(recent_lines) or err_msg)
        return JobStatus.FAILED, err_msg, raw_diag

    def run_download(
        self,
        job: DownloadJob,
        on_progress: Callable[[DownloadProgress], None],
        on_log: Callable[[str], None],
        has_separate_audio: bool = True,
        force_cookies: bool = False,
        on_auth_required: Callable[[], bool] | None = None,
    ) -> tuple[JobStatus, str]:
        staging_dir = get_job_staging_dir(job.job_id)
        started_at = time.time()
        use_cookies = bool(force_cookies or job.force_cookies)
        used_cookies = use_cookies and self.config.check_environment().cookies_ok
        try:
            status, msg, diag = self._execute_download_attempt(
                job, has_separate_audio, staging_dir, use_cookies, on_progress, on_log
            )
            if status == JobStatus.FAILED:
                translated = translate_error(diag or msg, used_cookies=used_cookies)
                is_auth_or_block = (
                    translated.category in (ErrorCategory.AUTH_REQUIRED, ErrorCategory.HTTP_BLOCKED)
                    or _is_auth_restricted_error(diag or msg)
                )
                if not use_cookies and is_auth_or_block:
                    if self.config.check_environment().cookies_ok:
                        on_log("[auth] Access restricted anonymously — retrying with cookies.txt (8 threads)...")
                        cleanup_staging_dir(staging_dir)
                        used_cookies = True
                        status, msg, diag = self._execute_download_attempt(
                            job, has_separate_audio, staging_dir, True, on_progress, on_log
                        )
                    elif translated.category == ErrorCategory.AUTH_REQUIRED and on_auth_required is not None:
                        if not on_auth_required() or not self.config.check_environment().cookies_ok:
                            cleanup_staging_dir(staging_dir)
                            return JobStatus.CANCELLED, "Cancelled by user."
                        on_log("[auth] cookies.txt configured — retrying with cookies.txt (8 threads)...")
                        cleanup_staging_dir(staging_dir)
                        used_cookies = True
                        status, msg, diag = self._execute_download_attempt(
                            job, has_separate_audio, staging_dir, True, on_progress, on_log
                        )

            if status == JobStatus.COMPLETED:
                job.output_path = self.resolve_output_path(job, started_at=started_at)
                return status, msg

            if status == JobStatus.FAILED:
                final_t = translate_error(diag or msg, used_cookies=used_cookies)
                job.raw_error_log = final_t.raw_log or diag or msg
                return JobStatus.FAILED, final_t.reason

            return status, msg
        finally:
            cleanup_staging_dir(staging_dir)

    def cancel_active_download(self) -> bool:
        """Kill the active yt-dlp process tree (including child ffmpeg.exe)."""
        with self._lock:
            proc = self._active_proc
            if proc is None or proc.poll() is not None:
                return False
            self._cancelled = True
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"], creationflags=CREATE_NO_WINDOW,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5,
            )
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        return True
