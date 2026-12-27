from __future__ import annotations

import ctypes
import json
import locale
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable, Iterator

from .clipboard import classify_youtube_url, is_flat_list_url, is_playlist_url, is_show_url, to_ytdlp_playlist_url
from .config import (
    AppConfig,
    DEFAULT_DOWNLOAD_ACCELERATION,
    DEFAULT_FILENAME_TEMPLATE,
    DEFAULT_SPONSORBLOCK_CATEGORIES,
    ensure_ytdlp_ext,
    normalize_download_acceleration,
    normalize_speed_limit,
    normalize_sponsorblock_categories,
)
from .i18n import get_language, get_localized_language_name, t
from .models import (
    AudioTrackOption,
    DownloadJob,
    DownloadProgress,
    ErrorCategory,
    JobStatus,
    PlaylistEntry,
    SubtitleTrackOption,
    TranslatedError,
    VideoFormatOption,
    VideoMetadata,
)
from .title_localizer import (
    LocalizedMetadataResult,
    Tier1CacheStatus,
    Tier1PrefetchCache,
    fetch_localized_meta_tier1,
    is_title_in_locale,
    localize_video_metadata,
)

DEFAULT_PLAYER_CLIENT = "tv,visionos"

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_SEM_FAILCRITICALERRORS = 0x0001
_SEM_NOGPFAULTERRORBOX = 0x0002


def _suppress_windows_error_dialogs() -> None:
    """Suppress Windows crash/DLL-init popups (e.g., 0xc0000142) inherited by child processes."""
    if sys.platform != "win32":
        return
    try:
        kernel32 = ctypes.windll.kernel32
        prev = int(kernel32.SetErrorMode(0))
        kernel32.SetErrorMode(prev | _SEM_FAILCRITICALERRORS | _SEM_NOGPFAULTERRORBOX)
    except Exception:
        pass
SUBTITLE_EXTS = {".vtt", ".srt", ".ass", ".ssa", ".ttml", ".srv1", ".srv2", ".srv3", ".json3", ".lrc"}

LANGUAGE_NAMES = {
    "ar": "Arabic", "bg": "Bulgarian", "bn": "Bengali", "ca": "Catalan", "cs": "Czech",
    "da": "Danish", "de": "German", "el": "Greek", "en": "English", "es": "Spanish",
    "fa": "Persian", "fi": "Finnish", "fil": "Filipino", "fr": "French", "he": "Hebrew",
    "hi": "Hindi", "hr": "Croatian", "hu": "Hungarian", "ia": "Interlingua", "id": "Indonesian",
    "it": "Italian", "ja": "Japanese", "ko": "Korean", "ms": "Malay", "nl": "Dutch",
    "no": "Norwegian", "pl": "Polish", "pt": "Portuguese", "ro": "Romanian", "ru": "Russian",
    "sk": "Slovak", "sr": "Serbian", "sv": "Swedish", "ta": "Tamil", "th": "Thai",
    "tr": "Turkish", "uk": "Ukrainian", "ur": "Urdu", "vi": "Vietnamese", "zh": "Chinese",
}
_ISO639_1_TO_2 = {
    "ar": "ara", "bg": "bul", "bn": "ben", "ca": "cat", "cs": "ces",
    "da": "dan", "de": "deu", "el": "ell", "en": "eng", "es": "spa",
    "fa": "fas", "fi": "fin", "fil": "fil", "fr": "fra", "he": "heb",
    "hi": "hin", "hr": "hrv", "hu": "hun", "ia": "ina", "id": "ind",
    "it": "ita", "ja": "jpn", "ko": "kor", "ms": "msa", "nl": "nld",
    "no": "nor", "pl": "pol", "pt": "por", "ro": "ron", "ru": "rus",
    "sk": "slk", "sr": "srp", "sv": "swe", "ta": "tam", "th": "tha",
    "tr": "tur", "uk": "ukr", "ur": "urd", "vi": "vie", "zh": "zho",
    # Common BCP-47 / legacy aliases
    "iw": "heb", "in": "ind", "nb": "nob", "nn": "nno", "tl": "tgl",
    "be": "bel", "ka": "kat", "hy": "hye", "az": "aze", "kk": "kaz",
    "uz": "uzb", "lt": "lit", "lv": "lav", "et": "est", "sl": "slv",
}
LANGUAGE_AUTONYMS = {
    "ar": "العربية", "bg": "Български", "bn": "বাংলা", "ca": "Català", "cs": "Čeština",
    "da": "Dansk", "de": "Deutsch", "el": "Ελληνικά", "en": "English", "es": "Español",
    "fa": "فارسی", "fi": "Suomi", "fil": "Filipino", "fr": "Français", "he": "עברית",
    "hi": "हिन्दी", "hr": "Hrvatski", "hu": "Magyar", "ia": "Interlingua", "id": "Bahasa Indonesia",
    "it": "Italiano", "ja": "日本語", "ko": "한국어", "ms": "Bahasa Melayu", "nl": "Nederlands",
    "no": "Norsk", "pl": "Polski", "pt": "Português", "ro": "Română", "ru": "Русский",
    "sk": "Slovenčina", "sr": "Српски", "sv": "Svenska", "ta": "தமிழ்", "th": "ไทย",
    "tr": "Türkçe", "uk": "Українська", "ur": "اردو", "vi": "Tiếng Việt", "zh": "中文",
}
_NAME_TO_CODE = {name.lower(): code for code, name in LANGUAGE_NAMES.items()}


def _primary_lang(code: str | None) -> str:
    return (code or "").strip().split("-")[0].lower()


def to_iso639_2(code: str | None) -> str:
    """Normalize a BCP-47 or ISO 639-1 language tag to a 3-letter ISO 639-2 code."""
    normalized = (code or "").strip().replace("_", "-")
    primary = normalized.split("-")[0].lower() if normalized else ""
    if primary in _ISO639_1_TO_2:
        return _ISO639_1_TO_2[primary]
    if len(primary) == 3 and primary.isascii() and primary.isalpha():
        return primary
    return "und"


def _escape_ppa_value(value: str) -> str:
    """Escape a metadata value for safe double-quoting inside yt-dlp --postprocessor-args."""
    cleaned = (value or "").replace("\r", " ").replace("\n", " ").strip()
    return cleaned.replace("\\", "\\\\").replace('"', '\\"')


def get_track_language_metadata(code: str | None, fallback_label: str = "") -> tuple[str, str]:
    """Return (iso639_2_code, autonym_title) shared by MKV audio and subtitle tracks.

    VLC automatically appends ' - [<OS-localized language>]' from the ISO 639-2 language
    tag, so using the native autonym as the track title renders cleanly without duplication
    (e.g., 'English - [Англійська]', 'Deutsch - [Німецька]').
    """
    raw = (code or "").strip().replace("_", "-")
    primary = _primary_lang(raw)
    iso3 = to_iso639_2(raw)
    title = (
        LANGUAGE_AUTONYMS.get(primary)
        or LANGUAGE_NAMES.get(primary)
        or _known_language_name(raw)
        or fallback_label.strip()
        or primary.upper()
    )
    return iso3, title


def _build_mkv_audio_metadata_args(audios: list[AudioTrackOption]) -> str:
    """Build FFmpeg stream metadata flags for ordered MKV audio tracks."""
    parts: list[str] = []
    for i, track in enumerate(audios):
        raw_lang = (track.language or "").strip()
        if not raw_lang:
            continue
        iso3, label = get_track_language_metadata(
            raw_lang, fallback_label=_clean_audio_note(track.note_label)
        )
        escaped_title = _escape_ppa_value(label)
        parts.append(f'-metadata:s:a:{i} language={iso3} -metadata:s:a:{i} title="{escaped_title}"')
    return " ".join(parts)


def _build_mkv_subtitle_metadata_args(subtitles: list[SubtitleTrackOption]) -> str:
    """Build FFmpeg stream metadata flags for ordered embedded MKV subtitle tracks."""
    parts: list[str] = []
    for i, sub in enumerate(subtitles):
        raw_lang = (sub.lang_code or "").strip()
        if not raw_lang:
            continue
        iso3, label = get_track_language_metadata(raw_lang, fallback_label=sub.raw_name.strip())
        escaped_title = _escape_ppa_value(label)
        parts.append(f'-metadata:s:s:{i} language={iso3} -metadata:s:s:{i} title="{escaped_title}"')
    return " ".join(parts)


def _normalize_iso_date(raw_date: str | None) -> str:
    """Normalize a yt-dlp YYYYMMDD or YYYY-MM-DD date string to ISO YYYY-MM-DD."""
    clean = (raw_date or "").strip()
    if len(clean) == 8 and clean.isdigit():
        return f"{clean[:4]}-{clean[4:6]}-{clean[6:8]}"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", clean):
        return clean
    return ""


def _build_mkv_container_metadata_args(job: DownloadJob) -> str:
    """Build safe FFmpeg container-level metadata overrides for MKV outputs."""
    parts: list[str] = []
    if job.localize_title and (job.title or "").strip():
        parts.append(f'-metadata title="{_escape_ppa_value(job.title)}"')
    channel = (job.channel or "").strip()
    if channel and channel != "Unknown Channel":
        escaped_channel = _escape_ppa_value(channel)
        parts.append(f'-metadata artist="{escaped_channel}" -metadata author="{escaped_channel}"')
    iso_date = _normalize_iso_date(job.upload_date)
    if iso_date:
        parts.append(f'-metadata date="{iso_date}"')
    return " ".join(parts)


def _append_postprocessor_ffmpeg_args(cmd: list[str], pp_name: str, extra_args: str) -> None:
    """Append extra flags to an existing '<pp_name>:' --postprocessor-args entry, or add one."""
    if not extra_args:
        return
    prefix = f"{pp_name}:"
    for idx in range(len(cmd) - 1):
        if cmd[idx] in ("--postprocessor-args", "--ppa") and cmd[idx + 1].startswith(prefix):
            cmd[idx + 1] = f"{cmd[idx + 1]} {extra_args}"
            return
    cmd += ["--postprocessor-args", f"{prefix}{extra_args}"]


def _append_merger_ffmpeg_args(cmd: list[str], extra_args: str) -> None:
    """Append extra flags to an existing Merger+ffmpeg --postprocessor-args entry, or add one."""
    _append_postprocessor_ffmpeg_args(cmd, "Merger+ffmpeg", extra_args)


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


def _is_aria2c_403_or_exit22(raw_text: str, translated: TranslatedError) -> bool:
    if translated.category == ErrorCategory.AUTH_REQUIRED:
        return False
    low = (raw_text or "").lower()
    if "aria2c exited with code 22" in low or "errorcode=22" in low:
        return True
    if ("aria2c exited" in low or "aria2" in low) and (
        "403" in low or "forbidden" in low or "code 22" in low
    ):
        return True
    if translated.category == ErrorCategory.HTTP_BLOCKED:
        return True
    return any(
        k in low for k in ("status=403", "http error 403", "403 forbidden", "403: forbidden")
    )


def _is_resume_range_error(raw_text: str) -> bool:
    low = (raw_text or "").lower()
    return any(
        k in low
        for k in ("http error 416", "416:", "range not satisfiable", "unable to resume", "cannot resume")
    )


def _is_cookies_sabr_or_format_error(raw_text: str, translated: TranslatedError) -> bool:
    if translated.category == ErrorCategory.FORMAT_UNAVAILABLE:
        return True
    low = (raw_text or "").lower()
    return any(
        k in low
        for k in (
            "requested format is not available",
            "requested format not available",
            "sabr",
            "only images are available",
            "no suitable formats",
        )
    )


def _job_has_strict_constraints(job: DownloadJob) -> bool:
    v = job.video_option
    has_explicit_hq = (not v.is_audio_only) and bool(v.height and v.height > 360)
    has_explicit_audio = any(
        a.best_format_id and a.best_format_id != "bestaudio" for a in job.selected_audios
    )
    return has_explicit_hq or has_explicit_audio


class UserCancelledError(Exception):
    """Raised when the user cancels a modal fallback or auth prompt."""


class EngineError(RuntimeError):
    """Error carrying both a human-readable message and raw diagnostic log."""

    def __init__(self, translated: TranslatedError) -> None:
        self.translated = translated
        super().__init__(translated.reason)


def translate_error(raw_text: str, *, used_cookies: bool = False) -> TranslatedError:
    """Translate raw yt-dlp/ffmpeg/aria2c errors into localized human-readable explanations."""
    raw = (raw_text or "").strip()
    low = raw.replace("’", "'").lower()

    if any(k in low for k in ("yt-dlp was not found", "yt-dlp.exe not found", "ffmpeg was not found",
                              "ffmpeg not found", "ffprobe not found")):
        return TranslatedError(ErrorCategory.DEPENDENCY_MISSING, t("err.dep_missing"), raw, reason_key="err.dep_missing")

    if any(k in low for k in ("geo-restricted", "not available in your country",
                              "made this video available in your country")):
        return TranslatedError(ErrorCategory.VIDEO_UNAVAILABLE, t("err.geo_restricted"), raw, reason_key="err.geo_restricted")

    if any(k in low for k in ("live event will begin", "premieres in", "this live event",
                              "live stream recording is not available", "is offline", "upcoming")):
        return TranslatedError(ErrorCategory.VIDEO_UNAVAILABLE, t("err.live_upcoming"), raw, reason_key="err.live_upcoming")

    if any(k in low for k in ("requested format is not available", "no video formats found",
                              "only images are available", "no suitable formats",
                              "requested subtitle", "requested format not available")):
        return TranslatedError(ErrorCategory.FORMAT_UNAVAILABLE, t("err.format_unavailable"), raw, reason_key="err.format_unavailable")

    is_members = any(k in low for k in ("members-only", "member-only", "join this channel", "channel's members"))
    is_age = any(k in low for k in ("confirm your age", "age-restricted", "inappropriate for some users"))
    is_private = "private video" in low
    is_bot = "not a bot" in low
    is_signin = any(k in low for k in ("sign in", "login required", "use --cookies"))
    if is_members or is_age or is_private or is_bot or is_signin:
        if used_cookies:
            return TranslatedError(ErrorCategory.COOKIES_INVALID, t("err.cookies_invalid"), raw, reason_key="err.cookies_invalid")
        if is_members:
            key = "err.auth_members"
        elif is_age:
            key = "err.auth_age"
        elif is_private:
            key = "err.auth_private"
        elif is_bot:
            key = "err.auth_bot"
        else:
            key = "err.auth_signin"
        return TranslatedError(ErrorCategory.AUTH_REQUIRED, t(key), raw, reason_key=key)

    is_po_or_403 = any(k in low for k in ("po token", "po_token", "gvs po token", "http error 403",
                                          "403: forbidden", "403 forbidden", "http error 401",
                                          "401: unauthorized", "401 unauthorized"))
    if is_po_or_403:
        if used_cookies:
            return TranslatedError(ErrorCategory.COOKIES_INVALID, t("err.cookies_403"), raw, reason_key="err.cookies_403")
        return TranslatedError(ErrorCategory.HTTP_BLOCKED, t("err.http_blocked"), raw, reason_key="err.http_blocked")

    if any(k in low for k in ("video unavailable", "this video is unavailable", "video has been removed",
                              "has been deleted", "account associated with this video has been terminated",
                              "no longer available")):
        return TranslatedError(ErrorCategory.VIDEO_UNAVAILABLE, t("err.video_unavailable"), raw, reason_key="err.video_unavailable")

    if any(k in low for k in ("timed out", "timeout", "getaddrinfo", "failed to resolve",
                              "name or service not known", "connection reset", "connection refused",
                              "unable to download webpage", "network is unreachable",
                              "ssl:", "eof occurred", "aria2c exited", "aria2")):
        if "aria2" in low:
            return TranslatedError(ErrorCategory.NETWORK_ERROR, t("err.aria2_network"), raw, reason_key="err.aria2_network")
        return TranslatedError(ErrorCategory.NETWORK_ERROR, t("err.network_timeout"), raw, reason_key="err.network_timeout")

    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    err_lines = [ln for ln in lines if ln.upper().startswith("ERROR")]
    chosen = err_lines[-1] if err_lines else (lines[-1] if lines else t("err.unexpected"))
    cleaned = re.sub(r"^ERROR:\s*(?:\[[^\]]+\]\s*[^:]+:\s*)?", "", chosen, flags=re.IGNORECASE).strip()
    reason_key = "" if (cleaned or chosen) != t("err.unexpected") else "err.unexpected"
    return TranslatedError(ErrorCategory.UNKNOWN, cleaned or chosen, raw, reason_key=reason_key)


SYSTEM_DRIVE_RESERVE_BYTES = 25 * 1024**3
EXTERNAL_DRIVE_BUFFER_BYTES = 2 * 1024**3
DEFAULT_ESTIMATE_VIDEO_BYTES = 500 * 1024**2
DEFAULT_ESTIMATE_AUDIO_BYTES = 50 * 1024**2


def format_bytes(num_bytes: int) -> str:
    """Format byte count into a clean human-readable GB/MB/KB string."""
    value = max(0, int(num_bytes))
    gb = 1024**3
    mb = 1024**2
    if value >= gb:
        return f"{value / gb:.1f} GB"
    if value >= mb:
        return f"{max(1, round(value / mb))} MB"
    return f"{max(1, round(value / 1024))} KB"


def is_system_drive(target_dir: Path | str) -> bool:
    """Return True if target_dir resides on the Windows OS/system drive."""
    sys_root_drive = Path(os.environ.get("SystemRoot", "C:\\Windows")).drive
    sys_drive = (os.environ.get("SystemDrive") or sys_root_drive or "C:").rstrip("\\/").lower()
    try:
        target_drive = os.path.splitdrive(str(Path(target_dir).resolve()))[0].rstrip("\\/").lower()
    except OSError:
        target_drive = os.path.splitdrive(str(target_dir))[0].rstrip("\\/").lower()
    if not target_drive:
        return True
    return target_drive == sys_drive


def estimate_job_size_bytes(job: DownloadJob) -> int:
    """Estimate total download size in bytes from selected video and audio options."""
    if job.video_option.is_audio_only:
        if job.selected_audios:
            return sum(a.filesize_bytes or DEFAULT_ESTIMATE_AUDIO_BYTES for a in job.selected_audios)
        return DEFAULT_ESTIMATE_AUDIO_BYTES

    video_bytes = (
        job.video_option.best_size_bytes
        if job.keep_mkv
        else (job.video_option.mp4_size_bytes or job.video_option.best_size_bytes)
    )
    if not video_bytes:
        h = job.video_option.height or 0
        if h >= 2160:
            video_bytes = 1500 * 1024**2
        elif h >= 1440:
            video_bytes = 900 * 1024**2
        elif h >= 1080:
            video_bytes = DEFAULT_ESTIMATE_VIDEO_BYTES
        else:
            video_bytes = 250 * 1024**2

    audio_bytes = 0
    if job.has_separate_audio:
        if job.selected_audios:
            audio_bytes = sum(a.filesize_bytes or DEFAULT_ESTIMATE_AUDIO_BYTES for a in job.selected_audios)
        else:
            audio_bytes = DEFAULT_ESTIMATE_AUDIO_BYTES
    return int(video_bytes) + int(audio_bytes)


def check_disk_space(
    target_dir: Path | str,
    estimated_bytes: int,
) -> tuple[bool, TranslatedError | None]:
    """Verify target_dir has enough free space (25 GB reserve on system drive, 2 GB on external)."""
    target = Path(target_dir)
    drive_label = os.path.splitdrive(str(target))[0] or str(target)
    try:
        if not target.exists():
            return False, TranslatedError(
                ErrorCategory.DISK_SPACE,
                t("err.disk_unavailable", path=str(target)),
                reason_key="err.disk_unavailable",
                reason_kwargs={"path": str(target)},
            )
        free_bytes = shutil.disk_usage(target).free
    except OSError:
        return False, TranslatedError(
            ErrorCategory.DISK_SPACE,
            t("err.disk_unavailable", path=str(target)),
            reason_key="err.disk_unavailable",
            reason_kwargs={"path": str(target)},
        )

    on_system = is_system_drive(target)
    reserve = SYSTEM_DRIVE_RESERVE_BYTES if on_system else EXTERNAL_DRIVE_BUFFER_BYTES
    required_bytes = max(0, int(estimated_bytes)) + reserve
    if free_bytes >= required_bytes:
        return True, None

    key = "err.disk_space_system" if on_system else "err.disk_space_external"
    kwargs = {
        "drive": drive_label,
        "free": format_bytes(free_bytes),
        "required": format_bytes(required_bytes),
        "est": format_bytes(estimated_bytes),
    }
    return False, TranslatedError(
        ErrorCategory.DISK_SPACE,
        t(key, **kwargs),
        reason_key=key,
        reason_kwargs=kwargs,
    )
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
        return t("media.duration_live")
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
    vc = f.get("vcodec")
    if vc and vc != "none":
        return False
    ac = f.get("acodec")
    if ac == "none":
        return False
    if ac:
        return True
    audio_ext = str(f.get("audio_ext") or "").lower()
    resolution = str(f.get("resolution") or "").lower()
    return audio_ext not in ("", "none") or resolution == "audio only"


def _is_direct_https(f: dict) -> bool:
    proto = str(f.get("protocol") or "").lower()
    return "m3u8" not in proto


def _video_rank(f: dict) -> tuple:
    video_only = f.get("acodec") in (None, "none")
    return (1 if _is_direct_https(f) else 0, 1 if video_only else 0, _num(f.get("vbr")) or _num(f.get("tbr")))


def _is_mp4_friendly(f: dict) -> bool:
    vc = str(f.get("vcodec") or "").lower()
    return vc.startswith(("avc1", "h264")) or f.get("ext") == "mp4"


def _mp4_video_rank(f: dict) -> tuple:
    vc = str(f.get("vcodec") or "").lower()
    is_h264 = vc.startswith(("avc1", "h264"))
    return (1 if is_h264 else 0,) + _video_rank(f)


def _dedup_format_list(parts: list[str]) -> list[str]:
    seen: list[str] = []
    for p in parts:
        cleaned = (p or "").strip()
        if cleaned and cleaned not in seen:
            seen.append(cleaned)
    return seen


def _dedup_format_chain(parts: list[str]) -> str:
    return "/".join(_dedup_format_list(parts))


_ORIGINAL_MARKERS = frozenset({
    "original", "оригінал", "оригинал", "oryginał", "oryginal", "orijinal", "asli", "मूल",
})
_AUTO_DUB_RE = re.compile(
    r"(?<!\w)(?:dubbed[-_\s]*auto|auto[-_\s]*dubbed|dubbed\s*\(\s*auto\s*\)|ai[-_\s]*dubbed)(?!\w)",
    re.IGNORECASE,
)
_AI_BADGE_MARKERS = frozenset({"ai", "ші", "ia", "yz", "ki", "si"})
_AUDIO_TECH_TAGS = frozenset({
    "medium", "low", "high", "ultralow", "drc", "default",
    "dubbed", "auto-dubbed", "dubbed-auto", "dubbed_auto", "dubbed auto",
    "auto dubbed", "ai-dubbed", "ai dubbed",
    "descriptive", "audio description",
    "audio", "unknown",
}) | _ORIGINAL_MARKERS
_BITRATE_TOKEN_RE = re.compile(r"^\d+(?:\.\d+)?\s*(?:kbps|k)$", re.IGNORECASE)
_BRACKET_LANG_PREFIX_RE = re.compile(r"^\s*\[[^\]]+\]\s*")
_PAREN_GROUP_RE = re.compile(r"\(([^()]*)\)")
_PAREN_SPLIT_RE = re.compile(r"\s*(?:,|;|/|\||—|–|\s+-\s+)\s*")
_NOTE_SPLIT_RE = re.compile(r"\s*(?:,|;|\||—|–|\s+-\s+)\s*")


def _is_tech_tag_token(token: str) -> bool:
    low = re.sub(r"\s+", " ", (token or "").strip().lower())
    return not low or low in _AUDIO_TECH_TAGS or bool(_BITRATE_TOKEN_RE.match(low)) or bool(_AUTO_DUB_RE.fullmatch(low))


_TRACK_SLOT_RE = re.compile(r"^\d+-(\d+)(?:-drc)?$", re.IGNORECASE)


def _audio_format_track_slot(fmt: dict) -> tuple[str, str] | None:
    if not isinstance(fmt, dict):
        return None
    primary = _primary_lang(fmt.get("language"))
    fid = str(fmt.get("format_id") or "").strip()
    m = _TRACK_SLOT_RE.match(fid)
    if primary and m:
        return (primary, m.group(1))
    return None


def _is_auto_dubbed_format(fmt: dict) -> bool:
    if not isinstance(fmt, dict):
        return False
    candidates: list[str] = []
    for key in ("format_note", "format_id", "format"):
        val = fmt.get(key)
        if val:
            candidates.append(str(val))
    track = fmt.get("audio_track")
    if isinstance(track, dict):
        candidates.extend(str(v) for v in track.values() if v)
    elif track:
        candidates.append(str(track))
    return any(_AUTO_DUB_RE.search(c) for c in candidates)


def _clean_paren_group(match: re.Match[str]) -> str:
    kept = [
        part.strip()
        for part in _PAREN_SPLIT_RE.split(match.group(1))
        if part.strip() and not _is_tech_tag_token(part)
    ]
    return f"({', '.join(kept)})" if kept else ""


def _clean_audio_note(raw_note: str | None) -> str:
    """Strip yt-dlp technical audio tags (medium, low, DRC, etc.) from format_note."""
    text = _BRACKET_LANG_PREFIX_RE.sub("", str(raw_note or "").strip())
    if not text:
        return ""
    text = _AUTO_DUB_RE.sub(" ", text)
    text = _PAREN_GROUP_RE.sub(_clean_paren_group, text)
    cleaned_parts: list[str] = []
    seen_lower: set[str] = set()
    for part in _NOTE_SPLIT_RE.split(text):
        part = re.sub(r"\s+", " ", part).strip(" -:\t")
        words = part.split()
        while words and _is_tech_tag_token(words[-1]):
            words.pop()
        while words and _is_tech_tag_token(words[0]):
            words.pop(0)
        part = " ".join(words).strip()
        if not part or _is_tech_tag_token(part):
            continue
        low = part.lower()
        if low not in seen_lower:
            seen_lower.add(low)
            cleaned_parts.append(part)
    return ", ".join(cleaned_parts)


def _display_audio_role(role: str) -> str:
    role_low = role.strip().lower()
    if role_low == "original":
        return t("media.audio_original")
    if role_low == "dubbed":
        return ""
    return role


def _already_has_role_marker(text: str, role: str) -> bool:
    if not role or not text:
        return False
    low = text.lower()
    role_low = role.strip().lower()
    if role_low == "original":
        orig_tok = t("media.audio_original").strip().lower()
        markers = set(_ORIGINAL_MARKERS) | ({orig_tok} if orig_tok else set())
        return any(re.search(rf"(?<!\w){re.escape(m)}(?!\w)", low) for m in markers)
    if f"({role_low})" in low:
        return True
    return bool(re.search(rf"(?<!\w){re.escape(role_low)}(?!\w)", low))


def _already_has_ai_marker(text: str, badge: str) -> bool:
    if not text:
        return False
    low = text.lower()
    markers = set(_AI_BADGE_MARKERS)
    if badge and badge.strip():
        markers.add(badge.strip().lower())
    return any(re.search(rf"(?<!\w){re.escape(m)}(?!\w)", low) for m in markers)


def _known_language_name(code: str) -> str:
    localized = get_localized_language_name(code)
    if localized:
        return localized
    primary = _primary_lang(code)
    return LANGUAGE_NAMES.get(primary, "") if primary else ""


def _language_name(code: str) -> str:
    known = _known_language_name(code)
    if known:
        return known
    return code.upper()


def format_audio_track_label(option: AudioTrackOption) -> str:
    """Format a user-facing audio track label dynamically using current locale."""
    if (
        option.best_format_id == "bestaudio"
        and not option.language
        and not option.role
        and not option.note_label
        and not option.is_auto_dub
    ):
        return t("media.audio_auto")

    base = _known_language_name(option.language)
    if not base:
        base = _clean_audio_note(option.note_label)
    if not base:
        if option.language:
            base = option.language.upper()
        elif option.label.strip():
            base = option.label.strip()
        else:
            base = "Unknown"

    tags: list[str] = []
    role_disp = _display_audio_role(option.role) if option.role else ""
    if role_disp and not _already_has_role_marker(base, option.role):
        tags.append(role_disp)
    if option.is_auto_dub:
        badge = t("media.audio_ai_badge")
        if badge and not _already_has_ai_marker(base, badge):
            tags.append(badge)

    label = f"{base} ({', '.join(tags)})" if tags else base
    if option.bitrate_kbps and " kbps" not in label.lower():
        label += f" — {option.bitrate_kbps} kbps"
    return label


def format_subtitle_track_label(option: SubtitleTrackOption) -> str:
    """Format a subtitle track label using localized UI language name when known."""
    code = str(option.lang_code or "")
    name = _known_language_name(code) or option.raw_name.strip() or code.upper()
    return name if name.lower() == code.lower() else f"{name} ({code})"


def _format_size_bytes(fmt: dict | None, duration_seconds: float | None = None) -> int | None:
    if not isinstance(fmt, dict):
        return None
    for key in ("filesize", "filesize_approx"):
        val = fmt.get(key)
        if isinstance(val, (int, float)) and val > 0:
            return int(val)
    if isinstance(duration_seconds, (int, float)) and duration_seconds > 0:
        tbr = _num(fmt.get("tbr")) or (_num(fmt.get("vbr")) + _num(fmt.get("abr")))
        if tbr > 0:
            return int((tbr * 1000.0 / 8.0) * float(duration_seconds))
    return None


def _parse_video_options(formats: list[dict], duration_seconds: float | None = None) -> list[VideoFormatOption]:
    buckets: dict[tuple[int, int], dict] = {}
    for f in formats:
        if not _is_video(f):
            continue
        fps = int(_num(f.get("fps")))
        key = (f["height"], fps if fps > 30 else 0)
        b = buckets.setdefault(key, {"best": None, "mp4": None})
        if b["best"] is None or _video_rank(f) > _video_rank(b["best"]):
            b["best"] = f
        if _is_mp4_friendly(f) and (b["mp4"] is None or _mp4_video_rank(f) > _mp4_video_rank(b["mp4"])):
            b["mp4"] = f

    options: list[VideoFormatOption] = []
    for (height, fps), b in sorted(buckets.items(), key=lambda kv: kv[0], reverse=True):
        label = f"{height}p {fps}fps" if fps else f"{height}p"
        best_id = str(b["best"]["format_id"])
        mp4_id = str(b["mp4"]["format_id"]) if b["mp4"] else best_id
        best_sz = _format_size_bytes(b["best"], duration_seconds)
        mp4_sz = _format_size_bytes(b["mp4"], duration_seconds) if b["mp4"] else best_sz
        options.append(VideoFormatOption(label, height, fps or None, best_id, mp4_id, False, best_sz, mp4_sz))
    options.append(VideoFormatOption(t("media.audio_only"), None, None, None, None, is_audio_only=True))
    return options


def _parse_audio_options(
    formats: list[dict],
    video_language: str | None = None,
    system_lang: str | None = None,
    duration_seconds: float | None = None,
) -> tuple[list[AudioTrackOption], bool, str]:
    audio = [f for f in formats if _is_audio_only(f)]
    vid_primary = _primary_lang(video_language)
    default = AudioTrackOption(t("media.audio_auto"), "", "", "bestaudio", "bestaudio[ext=m4a]")
    if not audio:
        return [default], False, vid_primary

    explicit_orig_langs: list[str] = []
    auto_dub_primary_langs: set[str] = set()
    auto_dub_track_slots: set[tuple[str, str]] = set()
    explicit_human_dub_primary_langs: set[str] = set()
    known_primary_langs: set[str] = set()

    for f in audio:
        lang = str(f.get("language") or "").strip()
        primary = _primary_lang(lang)
        if primary and _known_language_name(primary):
            known_primary_langs.add(primary)
        note = str(f.get("format_note") or "").lower()
        is_auto = _is_auto_dubbed_format(f)
        if "original" in note and "dubbed" not in note and "descriptive" not in note and not is_auto:
            if primary:
                explicit_orig_langs.append(primary)
        if is_auto:
            if primary:
                auto_dub_primary_langs.add(primary)
            slot = _audio_format_track_slot(f)
            if slot is not None:
                auto_dub_track_slots.add(slot)
        elif "dubbed" in note and "descriptive" not in note:
            if primary:
                explicit_human_dub_primary_langs.add(primary)

    first_explicit_orig = next((l for l in explicit_orig_langs if l), "")
    if vid_primary and not (vid_primary in auto_dub_primary_langs and first_explicit_orig and first_explicit_orig != vid_primary):
        original_lang = vid_primary
    else:
        original_lang = first_explicit_orig or vid_primary
    sole_known_lang = next(iter(known_primary_langs)) if len(known_primary_langs) == 1 else ""

    groups: dict[tuple[str, str, bool], dict] = {}
    for f in audio:
        lang = str(f.get("language") or "").strip()
        primary = _primary_lang(lang)
        note = str(f.get("format_note") or "").lower()
        cleaned_note = _clean_audio_note(f.get("format_note"))
        is_auto_dub = _is_auto_dubbed_format(f)
        slot = _audio_format_track_slot(f)
        is_descriptive = "descriptive" in note
        if sole_known_lang and not lang and not is_descriptive and not is_auto_dub and not cleaned_note:
            lang = sole_known_lang
            primary = sole_known_lang
        is_explicit_human_dub = ("dubbed" in note) and not is_auto_dub and not is_descriptive
        if not is_auto_dub and not is_explicit_human_dub and not is_descriptive:
            if slot is not None and slot in auto_dub_track_slots:
                is_auto_dub = True
            elif (
                primary
                and not (original_lang and primary == original_lang)
                and primary in auto_dub_primary_langs
                and primary not in explicit_human_dub_primary_langs
            ):
                is_auto_dub = True

        if is_descriptive:
            role = "Audio Description"
        elif is_auto_dub or "dubbed" in note:
            role = "Dubbed"
        elif original_lang and primary == original_lang:
            role = "Original"
        else:
            role = ""

        group_lang = primary or lang.lower()
        group_role = "" if role == "Dubbed" else role

        g = groups.setdefault(
            (group_lang, group_role, is_auto_dub),
            {"lang": lang, "role": group_role, "is_auto_dub": is_auto_dub, "best": None, "m4a": None, "note_label": ""},
        )
        if not g["lang"] and lang:
            g["lang"] = lang
        is_drc = "drc" in note or "drc" in str(f.get("format_id") or "").lower()
        rate = _num(f.get("abr")) or _num(f.get("tbr"))
        rank = (1 if _is_direct_https(f) else 0, 0 if is_drc else 1, rate)
        if g["best"] is None or rank > g["best_rank"]:
            g["best"], g["best_rank"] = f, rank
            if cleaned_note:
                g["note_label"] = cleaned_note
        elif cleaned_note and not g["note_label"]:
            g["note_label"] = cleaned_note
        is_m4a = f.get("ext") == "m4a" or str(f.get("acodec") or "").startswith("mp4a")
        if is_m4a and (g["m4a"] is None or rank > g["m4a_rank"]):
            g["m4a"], g["m4a_rank"] = f, rank

    if not groups:
        return [default], True, original_lang
    if len(groups) == 1:
        only_g = next(iter(groups.values()))
        if not _known_language_name(only_g["lang"]):
            return [default], True, original_lang
        if only_g["role"] == "Original":
            only_g["role"] = ""
        if not original_lang and only_g["lang"]:
            original_lang = _primary_lang(only_g["lang"])
    elif all(not k[0] and not k[1] for k in groups):
        return [default], True, original_lang

    options: list[AudioTrackOption] = []
    for g in groups.values():
        rate = int(_num(g["best"].get("abr")) or _num(g["best"].get("tbr")))
        opt = AudioTrackOption(
            label="",
            language=g["lang"],
            role=g["role"],
            best_format_id=str(g["best"]["format_id"]),
            m4a_format_id=str(g["m4a"]["format_id"]) if g["m4a"] else None,
            bitrate_kbps=rate or None,
            filesize_bytes=_format_size_bytes(g["best"], duration_seconds),
            note_label=g["note_label"],
            is_auto_dub=bool(g["is_auto_dub"]),
        )
        opt.label = format_audio_track_label(opt)
        options.append(opt)

    sys_lang = _primary_lang(get_system_language() if system_lang is None else system_lang)

    def audio_sort_key(o: AudioTrackOption) -> tuple:
        p = _primary_lang(o.language)
        if o.role == "Original" or (original_lang and p == original_lang):
            tier = 0
        elif sys_lang and p == sys_lang:
            tier = 1
        else:
            tier = 2
        return (tier, o.role != "Original", o.is_auto_dub, o.role == "Audio Description", o.label.lower())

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
        opt = SubtitleTrackOption(lang_code=code, label="", is_auto=False, raw_name=raw_name)
        opt.label = format_subtitle_track_label(opt)
        options.append(opt)
    return sort_subtitle_options(
        options,
        original_lang=original_lang,
        selected_audio_langs=selected_audio_langs,
        system_lang=system_lang,
    )


def build_playlist_batch_video_options() -> list[VideoFormatOption]:
    """Build portable quality-cap options for batch playlist downloads."""
    options = [VideoFormatOption(t("media.quality_best"), None, None, "bv*", "bv*")]
    for h in (2160, 1440, 1080, 720, 480):
        sel = f"bv*[height<={h}]"
        options.append(VideoFormatOption(f"{h}p", h, None, sel, sel))
    options.append(VideoFormatOption(t("media.audio_only"), None, None, None, None, is_audio_only=True))
    return options


def _pick_best_thumb(data: dict) -> str | None:
    thumb = data.get("thumbnail")
    if thumb:
        return str(thumb)
    for item in reversed(data.get("thumbnails") or []):
        if isinstance(item, dict) and item.get("url"):
            return str(item["url"])
    return None


DEFAULT_PLAYLIST_LIMIT = 50
_PLAYLIST_LIMIT_UNSET = object()
_GENERIC_AUTHOR_NAMES = frozenset({"youtube", "unknown channel"})


def is_single_author_playlist(
    entries: list[PlaylistEntry],
    fallback_channel: str = "",
) -> bool:
    """Return True when all playlist entries belong to the same author.

    Prefers stable channel/uploader IDs when available, falling back to
    channel/uploader display names. Generic placeholders are ignored.
    """
    author_keys: set[str] = set()
    for entry in entries:
        aid = str(getattr(entry, "author_id", "") or "").strip().lower()
        ch = str(getattr(entry, "channel", "") or "").strip().lower()
        if aid and aid not in _GENERIC_AUTHOR_NAMES:
            author_keys.add(f"id:{aid}")
        elif ch and ch not in _GENERIC_AUTHOR_NAMES:
            author_keys.add(f"name:{ch}")
    if len(author_keys) == 1:
        return True
    if len(author_keys) > 1:
        return False
    fb = str(fallback_channel or "").strip().lower()
    return bool(fb and fb not in _GENERIC_AUTHOR_NAMES)


def _parse_playlist_metadata(
    url: str,
    data: dict,
    *,
    playlist_limit: int | None = None,
) -> VideoMetadata:
    raw_entries = data.get("entries") or []
    flat_items: list[dict] = []
    for raw in raw_entries:
        if not isinstance(raw, dict):
            continue
        nested = raw.get("entries")
        if isinstance(nested, list) and not raw.get("duration"):
            for sub in nested:
                if isinstance(sub, dict):
                    flat_items.append(sub)
            continue
        flat_items.append(raw)

    entries: list[PlaylistEntry] = []
    for idx, raw in enumerate(flat_items, start=1):
        entry_id = str(raw.get("id") or "").strip()
        raw_url = str(raw.get("webpage_url") or raw.get("url") or "").strip()
        if raw_url.startswith(("http://", "https://")):
            entry_url = raw_url
        elif entry_id or raw_url:
            entry_url = f"https://www.youtube.com/watch?v={entry_id or raw_url}"
        else:
            continue
        title = str(raw.get("title") or "").strip() or f"Video {idx}"
        dur = raw.get("duration")
        dur_sec = int(dur) if isinstance(dur, (int, float)) and dur > 0 else None
        dur_txt = format_duration(dur_sec) if dur_sec else ""
        entry_thumb = _pick_best_thumb(raw)
        if not entry_thumb and entry_id:
            entry_thumb = f"https://i.ytimg.com/vi/{entry_id}/hqdefault.jpg"
        entry_channel = str(raw.get("uploader") or raw.get("channel") or "").strip()
        entry_author_id = str(raw.get("channel_id") or raw.get("uploader_id") or "").strip()
        entries.append(
            PlaylistEntry(
                id=entry_id or str(idx),
                title=title,
                url=entry_url,
                duration_seconds=dur_sec,
                duration_text=dur_txt,
                thumbnail_url=entry_thumb,
                channel=entry_channel,
                author_id=entry_author_id,
            )
        )

    thumb = _pick_best_thumb(data)
    if not thumb and entries:
        thumb = entries[0].thumbnail_url
    channel = (
        str(data.get("uploader") or data.get("channel") or "").strip()
        or (entries[0].channel if entries and entries[0].channel else "YouTube")
    )
    total_dur = sum(e.duration_seconds for e in entries if e.duration_seconds) or None
    url_kind = classify_youtube_url(url)
    show_flag = url_kind == "show" or is_show_url(url)
    if show_flag:
        playlist_kind = "show"
    elif url_kind == "channel_tab":
        playlist_kind = "channel_tab"
    elif url_kind == "channel_root":
        playlist_kind = "channel_root"
    else:
        playlist_kind = "playlist"
    has_more = bool(playlist_limit is not None and playlist_limit > 0 and len(entries) >= playlist_limit)
    return VideoMetadata(
        url=url,
        title=str(data.get("title") or "").strip() or "Playlist",
        channel=channel,
        duration_seconds=total_dur,
        duration_text=format_duration(total_dur) if total_dur else "",
        thumbnail_url=thumb,
        video_options=build_playlist_batch_video_options(),
        audio_options=[AudioTrackOption(t("media.audio_auto"), "", "", "bestaudio", "bestaudio[ext=m4a]")],
        has_separate_audio=True,
        subtitles=[],
        is_playlist=True,
        is_show=show_flag,
        playlist_kind=playlist_kind,
        entry_count=len(entries),
        entries=entries,
        playlist_limit_applied=playlist_limit,
        has_more_entries=has_more,
    )


_LIVE_TITLE_TS_RE = re.compile(r"\s+\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}$")


def parse_metadata(
    url: str,
    data: dict,
    *,
    playlist_limit: int | None = None,
) -> VideoMetadata:
    formats = data.get("formats") or []
    raw_entries = data.get("entries")
    is_pl = str(data.get("_type") or "").lower() == "playlist" or (
        isinstance(raw_entries, list) and len(raw_entries) > 0 and not formats
    )
    if is_pl:
        return _parse_playlist_metadata(url, data, playlist_limit=playlist_limit)
    thumb = data.get("thumbnail")
    if not thumb:
        for t in reversed(data.get("thumbnails") or []):
            if t.get("url"):
                thumb = t["url"]
                break
    duration = data.get("duration")
    dur_val = float(duration) if isinstance(duration, (int, float)) else None
    live_status = str(data.get("live_status") or "").strip().lower()
    if not live_status:
        if data.get("is_live") is True:
            live_status = "is_live"
        elif data.get("was_live") is True:
            live_status = "was_live"
    title = str(data.get("title") or "").strip() or "Untitled"
    if live_status in ("is_live", "is_upcoming"):
        title = _LIVE_TITLE_TS_RE.sub("", title).strip() or title
        video_options = build_playlist_batch_video_options()
    else:
        video_options = _parse_video_options(formats, duration_seconds=dur_val)
    audio_options, has_sep, original_lang = _parse_audio_options(
        formats,
        video_language=data.get("language"),
        duration_seconds=dur_val,
    )
    subtitles = _parse_subtitle_options(data.get("subtitles"), original_lang=original_lang)
    upload_date = str(data.get("upload_date") or data.get("release_date") or "").strip()
    description = str(data.get("description") or "").strip()
    return VideoMetadata(
        url=url,
        title=title,
        channel=data.get("uploader") or data.get("channel") or "Unknown Channel",
        duration_seconds=int(duration) if isinstance(duration, (int, float)) else None,
        duration_text=format_duration(duration),
        thumbnail_url=thumb,
        video_options=video_options,
        audio_options=audio_options,
        has_separate_audio=has_sep,
        subtitles=subtitles,
        original_language=original_lang,
        live_status=live_status,
        upload_date=upload_date,
        description=description,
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
    if line.startswith(("[Merger]", "[Fixup", "[ExtractAudio]", "[VideoRemuxer]", "[VideoConvertor]", "[EmbedSubtitle]", "[ModifyChapters]")):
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
        self._soft_interrupted = False
        self._fetch_lock = threading.Lock()
        self._active_fetch_proc: subprocess.Popen | None = None
        self._fetch_cancelled = False
        _suppress_windows_error_dialogs()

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
                    t("err.yt_dlp_missing"),
                    reason_key="err.yt_dlp_missing",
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
    @staticmethod
    def _terminate_proc(proc: subprocess.Popen) -> None:
        try:
            if isinstance(proc, subprocess.Popen) and os.name == "nt" and getattr(proc, "pid", None) is not None:
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    creationflags=CREATE_NO_WINDOW,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                )
                return
        except Exception:
            pass
        try:
            proc.terminate()
        except Exception:
            pass
        try:
            if proc.poll() is None:
                proc.kill()
        except Exception:
            pass

    def cancel_fetch(self) -> bool:
        """Terminate the active metadata-fetch yt-dlp subprocess cleanly."""
        with self._fetch_lock:
            self._fetch_cancelled = True
            proc = self._active_fetch_proc
        if proc is None:
            return False
        try:
            if proc.poll() is not None:
                return False
        except Exception:
            pass
        self._terminate_proc(proc)
        return True

    def _resolve_playlist_limit(self, playlist_limit: object) -> int | None:
        if playlist_limit is _PLAYLIST_LIMIT_UNSET:
            return int(getattr(self.config, "playlist_preview_limit", DEFAULT_PLAYLIST_LIMIT))
        return playlist_limit  # type: ignore[return-value]

    def build_metadata_command(
        self,
        url: str,
        use_cookies: bool = False,
        *,
        playlist_limit: object = _PLAYLIST_LIMIT_UNSET,
    ) -> list[str]:
        effective_limit = self._resolve_playlist_limit(playlist_limit)
        if is_flat_list_url(url):
            fetch_url = to_ytdlp_playlist_url(url)
            cmd = self._base_cmd(use_cookies=use_cookies) + [
                "--flat-playlist", "-J", "--no-warnings",
            ]
            if effective_limit is not None and effective_limit > 0:
                cmd += ["--playlist-end", str(int(effective_limit))]
            cmd.append(fetch_url)
            return cmd
        return self._base_cmd(use_cookies=use_cookies) + [
            "--dump-single-json", "--no-playlist", "--no-warnings", url
        ]

    def _run_metadata_attempt(
        self,
        url: str,
        use_cookies: bool,
        *,
        track_active: bool = True,
        playlist_limit: object = _PLAYLIST_LIMIT_UNSET,
    ) -> VideoMetadata:
        effective_limit = self._resolve_playlist_limit(playlist_limit)
        if track_active:
            with self._fetch_lock:
                if self._fetch_cancelled:
                    raise UserCancelledError(t("err.cancelled_by_user"))
        is_flat = is_flat_list_url(url)
        cmd = self.build_metadata_command(
            url,
            use_cookies=use_cookies,
            playlist_limit=effective_limit,
        )
        timeout_s = 300 if (is_flat and effective_limit is None) else 120
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=CREATE_NO_WINDOW,
                env=self._env(),
            )
        except FileNotFoundError as e:
            raw = f"yt-dlp.exe not found at {self.config.yt_dlp_path}: {e}"
            raise EngineError(translate_error(raw, used_cookies=use_cookies))

        if track_active:
            with self._fetch_lock:
                self._active_fetch_proc = proc
                cancelled_early = self._fetch_cancelled
            if cancelled_early:
                self._terminate_proc(proc)
                try:
                    proc.communicate(timeout=2)
                except Exception:
                    pass
                with self._fetch_lock:
                    if self._active_fetch_proc is proc:
                        self._active_fetch_proc = None
                raise UserCancelledError(t("err.cancelled_by_user"))

        try:
            stdout_bytes, stderr_bytes = proc.communicate(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            self._terminate_proc(proc)
            try:
                proc.communicate(timeout=2)
            except Exception:
                pass
            if track_active:
                with self._fetch_lock:
                    if self._fetch_cancelled:
                        raise UserCancelledError(t("err.cancelled_by_user"))
            raise EngineError(translate_error("Timed out while fetching video metadata.", used_cookies=use_cookies))
        finally:
            if track_active:
                with self._fetch_lock:
                    if self._active_fetch_proc is proc:
                        self._active_fetch_proc = None

        if track_active:
            with self._fetch_lock:
                if self._fetch_cancelled:
                    raise UserCancelledError(t("err.cancelled_by_user"))

        out_text = _decode_console_bytes(stdout_bytes or b"")
        err_text = _decode_console_bytes(stderr_bytes or b"")
        if proc.returncode != 0 or not out_text.strip():
            raw = err_text.strip() or f"yt-dlp exited with code {proc.returncode}"
            raise EngineError(translate_error(raw, used_cookies=use_cookies))
        try:
            data = json.loads(out_text)
        except json.JSONDecodeError as e:
            raise EngineError(
                TranslatedError(ErrorCategory.UNKNOWN, t("err.parse_metadata", err=e), out_text[:1000])
            )
        return parse_metadata(
            url,
            data,
            playlist_limit=effective_limit if is_flat else None,
        )

    def probe_live_status(self, url: str, *, use_cookies: bool = False) -> str | None:
        """Non-invasively check current YouTube live_status without mutating active fetch state."""
        try:
            cmd = self._base_cmd(use_cookies=use_cookies) + [
                "--dump-single-json", "--no-playlist", "--no-warnings", "--skip-download", url
            ]
            proc = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=CREATE_NO_WINDOW,
                env=self._env(),
                timeout=30,
            )
            if proc.returncode != 0 or not proc.stdout:
                return None
            data = json.loads(_decode_console_bytes(proc.stdout))
            if not isinstance(data, dict):
                return None
            st = str(data.get("live_status") or "").strip().lower()
            if not st:
                if data.get("is_live") is True:
                    st = "is_live"
                elif data.get("was_live") is True:
                    st = "was_live"
            return st or None
        except Exception:
            return None

    def check_tier1_localization(
        self,
        meta: VideoMetadata,
        target_lang: str | None = None,
        *,
        tier1_cache: Tier1PrefetchCache | None = None,
    ) -> tuple[str | None, str | None]:
        """Run a quiet Tier 1 official-translation check (cookies.txt optional)."""
        env = self.config.check_environment()
        cookies_path = (
            env.cookies_path
            if (env.cookies_ok and env.cookies_path and env.cookies_path.is_file())
            else None
        )
        orig_title = meta.original_title or meta.title
        lang = target_lang or get_language()
        if tier1_cache is not None:
            entry = tier1_cache.get_or_fetch(
                meta.url,
                lang,
                orig_title,
                cookies_path=cookies_path,
                on_log=None,
            )
            if entry.status == Tier1CacheStatus.HIT:
                return entry.title, entry.thumbnail_url
            return None, None
        return fetch_localized_meta_tier1(
            meta.url,
            lang,
            cookies_path=cookies_path,
            original_title=orig_title,
            on_log=None,
        )

    def localize_metadata(
        self,
        meta: VideoMetadata,
        target_lang: str | None = None,
        on_log: Callable[[str], None] | None = None,
        *,
        tier1_cache: Tier1PrefetchCache | None = None,
        skip_tier1: bool = False,
    ) -> LocalizedMetadataResult:
        env = self.config.check_environment()
        cookies_path = env.cookies_path if env.cookies_ok else None
        orig_title = meta.original_title or meta.title
        orig_thumb = meta.original_thumbnail_url if meta.original_thumbnail_url is not None else meta.thumbnail_url
        return localize_video_metadata(
            meta.url,
            orig_title,
            orig_thumb,
            target_lang or get_language(),
            cookies_path=cookies_path,
            on_log=on_log,
            tier1_cache=tier1_cache,
            skip_tier1=skip_tier1,
        )

    def fetch_metadata(
        self,
        url: str,
        on_log: Callable[[str], None] | None = None,
        force_cookies: bool = False,
        on_auth_required: Callable[[], bool] | None = None,
        localize_title: bool = False,
        target_lang: str | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        track_active: bool = True,
        playlist_limit: object = _PLAYLIST_LIMIT_UNSET,
        tier1_cache: Tier1PrefetchCache | None = None,
    ) -> VideoMetadata:
        effective_limit = self._resolve_playlist_limit(playlist_limit)
        if track_active:
            with self._fetch_lock:
                self._fetch_cancelled = False

        def _check_cancelled() -> None:
            engine_cancelled = False
            if track_active:
                with self._fetch_lock:
                    engine_cancelled = self._fetch_cancelled
            if engine_cancelled or (is_cancelled is not None and is_cancelled()):
                raise UserCancelledError(t("err.cancelled_by_user"))

        attempt_kw: dict[str, object] = {"track_active": track_active}
        if effective_limit != DEFAULT_PLAYLIST_LIMIT:
            attempt_kw["playlist_limit"] = effective_limit

        try:
            meta = self._run_metadata_attempt(url, use_cookies=force_cookies, **attempt_kw)
        except EngineError as e:
            _check_cancelled()
            is_auth_or_block = (
                e.translated.category in (ErrorCategory.AUTH_REQUIRED, ErrorCategory.HTTP_BLOCKED)
                or _is_auth_restricted_error(e.translated.raw_log)
            )
            if not force_cookies and is_auth_or_block:
                if self.config.check_environment().cookies_ok:
                    if on_log:
                        on_log("[auth] Access restricted anonymously — retrying with cookies.txt (8 threads)...")
                    meta = self._run_metadata_attempt(url, use_cookies=True, **attempt_kw)
                elif e.translated.category == ErrorCategory.AUTH_REQUIRED and on_auth_required is not None:
                    if not on_auth_required() or not self.config.check_environment().cookies_ok:
                        raise UserCancelledError(t("err.cancelled_by_user"))
                    _check_cancelled()
                    if on_log:
                        on_log("[auth] cookies.txt configured — retrying with cookies.txt (8 threads)...")
                    meta = self._run_metadata_attempt(url, use_cookies=True, **attempt_kw)
                else:
                    raise
            else:
                raise
        _check_cancelled()
        if localize_title and not meta.is_playlist:
            lang = target_lang or get_language()
            if not is_title_in_locale(meta.original_title or meta.title, lang):
                localized = self.localize_metadata(
                    meta,
                    target_lang=lang,
                    on_log=on_log,
                    tier1_cache=tier1_cache,
                )
                _check_cancelled()
                meta.title = localized.title
                meta.thumbnail_url = localized.thumbnail_url
        return meta

    # ------------------------------------------------------------------- update
    def update_engine(self, on_output: Callable[[str], None] | None = None) -> tuple[bool, str]:
        env = self.config.check_environment()
        if not env.yt_dlp_ok or self.config.yt_dlp_path is None:
            return False, t("err.yt_dlp_missing")
        try:
            proc = subprocess.Popen(
                [str(self.config.yt_dlp_path), "-U"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                creationflags=CREATE_NO_WINDOW, env=self._env(),
            )
        except OSError as e:
            return False, t("err.could_not_run_ytdlp", err=e)
        lines: list[str] = []
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            line = _decode_console_bytes(raw_line).strip()
            if line:
                lines.append(line)
                if on_output:
                    on_output(line)
        code = proc.wait()
        summary = lines[-1] if lines else (t("err.update_finished") if code == 0 else t("err.exit_code", code=code))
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
        use_aria2c: bool = True,
        strict_quality: bool = False,
        allow_resume: bool = True,
    ) -> list[str]:
        env = self.config.check_environment()
        effective_cookies = bool(job.force_cookies if use_cookies is None else use_cookies) and env.cookies_ok
        accel = normalize_download_acceleration(
            getattr(self.config, "download_acceleration", DEFAULT_DOWNLOAD_ACCELERATION)
        )
        if accel == "off":
            accel_use_aria2c = False
            threads = 8 if effective_cookies else 16
        elif accel == "conservative":
            accel_use_aria2c = True
            threads = 4
        elif accel == "max":
            accel_use_aria2c = True
            threads = 16
        else:
            accel_use_aria2c = True
            threads = 8
        speed_limit = normalize_speed_limit(getattr(self.config, "speed_limit", ""))
        stage = staging_dir if staging_dir is not None else get_job_staging_dir(job.job_id)
        stage_temp = stage / "tmp"
        stage_out = stage / "out"
        out_tmpl = ensure_ytdlp_ext(
            getattr(self.config, "filename_template", DEFAULT_FILENAME_TEMPLATE)
        )
        if job.localize_title and (job.title or "").strip():
            safe_title = sanitize_windows_filename(job.title)
            if safe_title:
                escaped_title = safe_title.replace("%", "%%")
                if "%(title)s" in out_tmpl:
                    out_tmpl = out_tmpl.replace("%(title)s", escaped_title)
        resuming = bool(allow_resume) and (
            bool(job.is_resuming)
            or (
                stage_temp.is_dir()
                and any(p.is_file() and p.suffix.lower() in (".part", ".aria2") for p in stage_temp.iterdir())
            )
        )
        overwrite_flag = "--continue" if resuming else "--force-overwrites"
        cmd = self._base_cmd(use_cookies=effective_cookies) + [
            "--newline", "--progress", "--no-playlist", "--windows-filenames",
            overwrite_flag,
            "--concurrent-fragments", str(threads),
            "--http-chunk-size", "10M",
            "-S", "proto:https",
            "-P", f"temp:{stage_temp}",
            "-P", f"home:{stage_out}",
            "-o", out_tmpl,
        ]
        if speed_limit:
            cmd += ["--limit-rate", speed_limit]
        if use_aria2c and accel_use_aria2c and env.aria2c_ok and self.config.aria2c_path is not None:
            aria_threads = min(threads, 4) if resuming else threads
            aria_args = f"aria2c:-x {aria_threads} -s {aria_threads} -k 1M --min-split-size=1M --file-allocation=none --summary-interval=0 --console-log-level=warn"
            if speed_limit:
                aria_args += f" --max-download-limit={speed_limit}"
            if resuming:
                aria_args = aria_args.replace("aria2c:", "aria2c:-c ", 1)
            cmd += [
                "--downloader", "aria2c",
                "--downloader-args",
                aria_args,
            ]
        audios = job.selected_audios
        v = job.video_option
        has_explicit_hq = (not v.is_audio_only) and bool(v.height and v.height > 360)
        explicit_audios = [a for a in audios if a.best_format_id and a.best_format_id != "bestaudio"]
        has_explicit_audio = bool(explicit_audios)

        def _strict_audio_selectors(a: AudioTrackOption) -> list[str]:
            sels = [self._pick_audio_id(a, job.keep_mkv), a.best_format_id]
            pl = _primary_lang(a.language)
            if pl:
                if not job.keep_mkv:
                    sels += [f"ba[language^={pl}][ext=m4a]", f"ba[language^={pl}]"]
                else:
                    sels.append(f"ba[language^={pl}]")
            return _dedup_format_list(sels)

        if v.is_audio_only:
            if len(audios) >= 2:
                audio_ids = [self._pick_audio_id(a, job.keep_mkv) for a in audios]
                best_audio_ids = [a.best_format_id for a in audios]
                if strict_quality:
                    strict_parts = ["+".join(audio_ids), "+".join(best_audio_ids)]
                    prim_langs = [_primary_lang(a.language) for a in audios]
                    if all(prim_langs):
                        strict_parts.append("+".join(f"ba[language^={pl}]" for pl in prim_langs))
                    fmt = _dedup_format_chain(strict_parts)
                else:
                    fmt = _dedup_format_chain([
                        "+".join(audio_ids),
                        "+".join(best_audio_ids),
                        audio_ids[0],
                        best_audio_ids[0],
                        "bestaudio/best",
                    ])
                cmd += ["--audio-multistreams", "-f", fmt]
                cmd += self._audio_disposition_args(len(audios))
                cmd += ["--merge-output-format", "mkv" if job.keep_mkv else "m4a"]
            else:
                if len(audios) == 1:
                    if strict_quality and has_explicit_audio:
                        fmt = _dedup_format_chain(_strict_audio_selectors(audios[0]))
                    else:
                        audio_id = self._pick_audio_id(audios[0], job.keep_mkv)
                        fmt = _dedup_format_chain(
                            [audio_id, audios[0].best_format_id, "bestaudio"]
                            + ([] if strict_quality else ["best"])
                        )
                else:
                    audio_id = "bestaudio" if job.keep_mkv else "bestaudio[ext=m4a]"
                    fmt = _dedup_format_chain(
                        [audio_id, "bestaudio"] + ([] if strict_quality else ["best"])
                    )
                cmd += ["-f", fmt]
                if not job.keep_mkv:
                    cmd += ["-x", "--audio-format", "m4a"]
        else:
            best_vid = str(v.best_format_id or "bv*")
            video_id = best_vid if job.keep_mkv else str(v.mp4_format_id or best_vid)
            b_fb = f"bv*[height<={v.height}]+ba/b[height<={v.height}]/bv*+ba/b" if v.height else "bv*+ba/b"
            is_portable_selector = bool(video_id and video_id.startswith("bv*"))
            if strict_quality and (has_explicit_hq or has_explicit_audio):
                if is_portable_selector:
                    if has_explicit_hq:
                        strict_vid = (
                            video_id.replace("bv*[", "bv*[height>360][", 1)
                            if "height>360" not in video_id
                            else video_id
                        )
                        v_cands = _dedup_format_list([strict_vid, f"bv*[height>360][height<={v.height}]"])
                    else:
                        v_cands = [video_id]
                else:
                    v_cands = _dedup_format_list(
                        [video_id, best_vid] + ([f"bv*[height={v.height}]"] if has_explicit_hq else [])
                    )
                if has_separate_audio:
                    if len(audios) >= 2:
                        cmd += ["--audio-multistreams"]
                        audio_ids = [self._pick_audio_id(a, job.keep_mkv) for a in audios]
                        best_audio_ids = [a.best_format_id for a in audios]
                        a_combos = ["+".join(audio_ids), "+".join(best_audio_ids)]
                        prim_langs = [_primary_lang(a.language) for a in audios]
                        if all(prim_langs):
                            a_combos.append("+".join(f"ba[language^={pl}]" for pl in prim_langs))
                        fmt = _dedup_format_chain(
                            [f"{vc}+{ac}" for vc in v_cands for ac in _dedup_format_list(a_combos)]
                        )
                        cmd += ["-f", fmt, "--merge-output-format", "mkv" if job.keep_mkv else "mp4"]
                        cmd += self._audio_disposition_args(len(audios))
                    elif len(audios) == 1 and has_explicit_audio:
                        a_cands = _strict_audio_selectors(audios[0])
                        fmt = _dedup_format_chain([f"{vc}+{ac}" for vc in v_cands for ac in a_cands])
                        cmd += ["-f", fmt, "--merge-output-format", "mkv" if job.keep_mkv else "mp4"]
                    else:
                        a_cands = ["ba[ext=m4a]", "ba"] if not job.keep_mkv else ["ba"]
                        mux_fb = (
                            f"b[height>360][height<={v.height}]"
                            if is_portable_selector
                            else f"b[height={v.height}]"
                        )
                        fmt = _dedup_format_chain(
                            [f"{vc}+{ac}" for vc in v_cands for ac in a_cands] + [mux_fb]
                        )
                        cmd += ["-f", fmt, "--merge-output-format", "mkv" if job.keep_mkv else "mp4"]
                else:
                    mux_fb = (
                        f"b[height>360][height<={v.height}]"
                        if is_portable_selector
                        else f"b[height={v.height}]"
                    )
                    fmt = _dedup_format_chain(
                        ([video_id, best_vid] if not is_portable_selector else [video_id])
                        + ([mux_fb] if has_explicit_hq else [])
                    )
                    cmd += ["-f", fmt, "--merge-output-format", "mkv" if job.keep_mkv else "mp4"]
            elif is_portable_selector:
                if has_separate_audio:
                    if len(audios) >= 2:
                        audio_ids = [self._pick_audio_id(a, job.keep_mkv) for a in audios]
                        best_audio_ids = [a.best_format_id for a in audios]
                        cmd += ["--audio-multistreams"]
                        fmt = _dedup_format_chain([
                            f"{video_id}+" + "+".join(audio_ids),
                            f"{best_vid}+" + "+".join(best_audio_ids),
                            f"{video_id}+{audio_ids[0]}",
                            f"{video_id}+{best_audio_ids[0]}",
                            f"{video_id}+ba",
                            b_fb,
                        ])
                        cmd += ["-f", fmt, "--merge-output-format", "mkv" if job.keep_mkv else "mp4"]
                        cmd += self._audio_disposition_args(len(audios))
                    else:
                        if len(audios) == 1 and audios[0].best_format_id != "bestaudio":
                            audio_id = self._pick_audio_id(audios[0], job.keep_mkv)
                            fmt = _dedup_format_chain([
                                f"{video_id}+{audio_id}",
                                f"{video_id}+{audios[0].best_format_id}",
                                f"{video_id}+ba",
                                b_fb,
                            ])
                        else:
                            parts = ([f"{video_id}+ba"] if job.keep_mkv
                                     else [f"{video_id}+ba[ext=m4a]", f"{video_id}+ba"])
                            parts.append(b_fb)
                            fmt = _dedup_format_chain(parts)
                        cmd += ["-f", fmt, "--merge-output-format", "mkv" if job.keep_mkv else "mp4"]
                else:
                    fmt = _dedup_format_chain([f"{video_id}", b_fb])
                    cmd += ["-f", fmt, "--merge-output-format", "mkv" if job.keep_mkv else "mp4"]
            elif has_separate_audio:
                if len(audios) >= 2:
                    audio_ids = [self._pick_audio_id(a, job.keep_mkv) for a in audios]
                    best_audio_ids = [a.best_format_id for a in audios]
                    cmd += ["--audio-multistreams"]
                    fmt = _dedup_format_chain([
                        f"{video_id}+" + "+".join(audio_ids),
                        f"{best_vid}+" + "+".join(best_audio_ids),
                        f"{video_id}+ba",
                        f"{best_vid}+ba",
                        b_fb,
                    ])
                    cmd += ["-f", fmt, "--merge-output-format", "mkv" if job.keep_mkv else "mp4"]
                    cmd += self._audio_disposition_args(len(audios))
                else:
                    if len(audios) == 1 and audios[0].best_format_id != "bestaudio":
                        audio_id = self._pick_audio_id(audios[0], job.keep_mkv)
                        fmt = _dedup_format_chain([
                            f"{video_id}+{audio_id}",
                            f"{video_id}+{audios[0].best_format_id}",
                            f"{best_vid}+{audio_id}",
                            f"{best_vid}+{audios[0].best_format_id}",
                            f"{video_id}+bestaudio",
                            f"{best_vid}+bestaudio",
                            f"{video_id}",
                            b_fb,
                        ])
                    else:
                        parts = ([] if job.keep_mkv else [f"{video_id}+bestaudio[ext=m4a]"]) + [
                            f"{video_id}+bestaudio",
                            f"{best_vid}+bestaudio",
                            f"{video_id}",
                            b_fb,
                        ]
                        fmt = _dedup_format_chain(parts)
                    cmd += ["-f", fmt, "--merge-output-format", "mkv" if job.keep_mkv else "mp4"]
            else:
                fmt = _dedup_format_chain([f"{video_id}", f"{best_vid}", b_fb])
                cmd += ["-f", fmt, "--merge-output-format", "mkv" if job.keep_mkv else "mp4"]
            if not job.keep_mkv:
                cmd += ["--remux-video", "mp4"]

        if job.selected_subtitles and not v.is_audio_only:
            lang_codes = ",".join(s.lang_code for s in job.selected_subtitles)
            cmd += ["--embed-subs", "--sub-langs", lang_codes]
            if not job.keep_mkv:
                cmd += ["--sub-format", "srt"]

        if job.remove_sponsors:
            sb_cats = normalize_sponsorblock_categories(
                getattr(self.config, "sponsorblock_categories", list(DEFAULT_SPONSORBLOCK_CATEGORIES))
            )
            if sb_cats:
                cmd += ["--sponsorblock-remove", ",".join(sb_cats)]

        # MKV is the rich-metadata container; keep MP4 and non-MKV audio outputs sterile.
        output_is_mkv = bool(job.keep_mkv) and (not v.is_audio_only or len(audios) >= 2)
        if output_is_mkv and bool(getattr(job, "preserve_metadata", True)):
            # --embed-metadata writes title, artist/uploader, date, description/comment, and purl
            # safely via yt-dlp's temporary ffmetadata file (avoiding Windows CLI length limits).
            for flag in ("--embed-metadata", "--embed-chapters", "--embed-thumbnail"):
                if flag not in cmd:
                    cmd.append(flag)
            container_meta_args = _build_mkv_container_metadata_args(job)
            if container_meta_args:
                _append_postprocessor_ffmpeg_args(cmd, "Metadata+ffmpeg", container_meta_args)
            audio_meta_args = _build_mkv_audio_metadata_args(audios)
            if audio_meta_args:
                _append_merger_ffmpeg_args(cmd, audio_meta_args)
            if job.selected_subtitles and not v.is_audio_only:
                sub_meta_args = _build_mkv_subtitle_metadata_args(job.selected_subtitles)
                if sub_meta_args:
                    _append_postprocessor_ffmpeg_args(cmd, "EmbedSubtitle+ffmpeg", sub_meta_args)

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
        is_cancelled: Callable[[], bool] | None = None,
        is_soft_interrupted: Callable[[], bool] | None = None,
        use_aria2c: bool = True,
        strict_quality: bool = False,
        allow_resume: bool = True,
    ) -> tuple[JobStatus, str, str]:
        def _is_cancelled() -> bool:
            with self._lock:
                local_cancel = self._cancelled
            return local_cancel or bool(is_cancelled is not None and is_cancelled())

        def _is_soft() -> bool:
            with self._lock:
                local_soft = self._soft_interrupted
            return local_soft or bool(is_soft_interrupted is not None and is_soft_interrupted())

        if _is_cancelled():
            return JobStatus.CANCELLED, t("err.cancelled_by_user"), ""
        if _is_soft():
            return JobStatus.PAUSED, "", ""
        try:
            build_kw: dict[str, object] = {}
            if not use_aria2c:
                build_kw["use_aria2c"] = False
            if strict_quality:
                build_kw["strict_quality"] = True
            if not allow_resume:
                build_kw["allow_resume"] = False
            cmd = self.build_download_command(
                job,
                has_separate_audio,
                staging_dir=staging_dir,
                use_cookies=use_cookies,
                **build_kw,
            )
        except RuntimeError as e:
            return JobStatus.FAILED, str(e), str(e)
        if _is_cancelled():
            return JobStatus.CANCELLED, t("err.cancelled_by_user"), ""
        if _is_soft():
            return JobStatus.PAUSED, "", ""
        (staging_dir / "tmp").mkdir(parents=True, exist_ok=True)
        (staging_dir / "out").mkdir(parents=True, exist_ok=True)
        _suppress_windows_error_dialogs()
        try:
            proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                creationflags=CREATE_NO_WINDOW, env=self._env(),
            )
        except OSError as e:
            return JobStatus.FAILED, t("err.start_ytdlp", err=e), str(e)
        with self._lock:
            self._active_proc = proc
            early_cancelled = self._cancelled or bool(is_cancelled is not None and is_cancelled())
            early_soft = self._soft_interrupted or bool(is_soft_interrupted is not None and is_soft_interrupted())
        if early_cancelled or early_soft:
            self._terminate_proc(proc)
            try:
                if proc.stdout is not None:
                    proc.stdout.close()
            except Exception:
                pass
            try:
                proc.wait(timeout=2)
            except Exception:
                pass
            with self._lock:
                if self._active_proc is proc:
                    self._active_proc = None
            if early_cancelled:
                return JobStatus.CANCELLED, t("err.cancelled_by_user"), ""
            return JobStatus.PAUSED, "", ""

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
        download_overall_pct = 0.0
        media_streams_started = 0
        downloaded_any_media = False
        is_sub_stream = False
        progress = DownloadProgress(
            stage="Starting",
            detail=t("queue.starting_ytdlp"),
            detail_key="queue.starting_ytdlp",
        )
        on_progress(progress)
        last_error = ""
        diag_lines: list[str] = []
        recent_lines: list[str] = []
        last_speed = ""
        last_eta = ""
        assert proc.stdout is not None
        try:
            for raw in _iter_console_lines(proc.stdout):
                if _is_cancelled() or _is_soft():
                    break
                line = ANSI_ESCAPE_RE.sub("", _decode_console_bytes(raw)).strip()
                if not line:
                    continue
                on_log(line)
                parsed = parse_progress_line(line)
                if not parsed or parsed[0] != "progress":
                    recent_lines.append(line)
                    if len(recent_lines) > 20:
                        recent_lines.pop(0)
                low_line = line.lower()
                if (
                    line.startswith("ERROR")
                    or "HTTP Error" in line
                    or "aria2c exited" in line
                    or "errorcode=22" in low_line
                    or "status=403" in low_line
                    or _is_auth_restricted_error(line)
                ):
                    last_error = line
                    diag_lines.append(line)
                elif "sabr" in low_line:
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
                        if info.get("already"):
                            downloaded_any_media = True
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
                            detail=t("queue.downloading_subs"),
                            detail_key="queue.downloading_subs",
                        )
                        on_progress(progress)
                        continue
                    downloaded_any_media = True
                    if media_streams_started == 0:
                        media_streams_started = 1
                    stream_max_pct = max(stream_max_pct, info["percent"])
                    base = sum(weights[:stream_idx])
                    w = weights[min(stream_idx, len(weights) - 1)]
                    overall = round(min(100.0, (base + w * stream_max_pct / 100.0) * 100.0), 2)
                    download_overall_pct = max(download_overall_pct, overall)
                    total = "" if _is_unknown_metric(info["total"]) else info["total"]
                    if not _is_unknown_metric(info["speed"]):
                        last_speed = info["speed"]
                    if not _is_unknown_metric(info["eta"]):
                        last_eta = info["eta"]
                    elif info["percent"] >= 100.0:
                        last_eta = ""
                    if not (last_speed or last_eta):
                        detail_key = "queue.starting_stream"
                        detail_kwargs: dict[str, str] = {}
                    else:
                        detail_key = "queue.stream_progress"
                        detail_kwargs = {
                            "current": str(min(stream_idx + 1, len(weights))),
                            "total": str(len(weights)),
                        }
                    detail = t(detail_key, **detail_kwargs)
                    progress = DownloadProgress(
                        percent=download_overall_pct,
                        total_size=total, speed=last_speed, eta=last_eta,
                        stage="Downloading", detail=detail,
                        detail_key=detail_key, detail_kwargs=detail_kwargs,
                    )
                    on_progress(progress)
                elif kind == "merging":
                    if info.get("output_path"):
                        job.output_path = info["output_path"]
                    if media_streams_started > 0 and downloaded_any_media:
                        progress = DownloadProgress(
                            percent=99.0 if progress.percent < 99.0 else progress.percent,
                            stage="Merging", detail=info["detail"],
                        )
                        on_progress(progress)
        finally:
            try:
                if proc.stdout is not None:
                    proc.stdout.close()
            except Exception:
                pass
            code = proc.wait()
            with self._lock:
                if self._active_proc is proc:
                    self._active_proc = None
                cancelled = self._cancelled or bool(is_cancelled is not None and is_cancelled())
                soft_int = self._soft_interrupted or bool(is_soft_interrupted is not None and is_soft_interrupted())

        if cancelled:
            return JobStatus.CANCELLED, t("err.cancelled_by_user"), ""
        if soft_int:
            return JobStatus.PAUSED, "", ""
        if code == 0:
            return JobStatus.COMPLETED, "", ""
        err_msg = last_error or t("err.exit_code", code=code)
        raw_diag = "\n".join(diag_lines) if diag_lines else ("\n".join(recent_lines) or err_msg)
        return JobStatus.FAILED, err_msg, raw_diag

    def _move_staged_outputs(self, stage_out: Path, job: DownloadJob) -> str | None:
        if not stage_out.is_dir():
            return None
        files: list[Path] = []
        for p in stage_out.iterdir():
            if not p.is_file():
                continue
            low = p.name.lower()
            if low.endswith((".part", ".ytdl", ".aria2")) or ".temp." in low:
                continue
            files.append(p)
        if not files:
            return None
        out_dir = self.config.downloads_dir
        out_dir.mkdir(parents=True, exist_ok=True)
        moved: list[Path] = []
        for src in files:
            dest = out_dir / src.name
            try:
                if dest.exists():
                    os.replace(src, dest)
                else:
                    shutil.move(str(src), str(dest))
                moved.append(dest)
            except PermissionError:
                n = 1
                while True:
                    alt = out_dir / f"{src.stem} ({n}){src.suffix}"
                    if not alt.exists():
                        shutil.move(str(src), str(alt))
                        moved.append(alt)
                        break
                    n += 1
        if not moved:
            return None
        target_ext = ("" if job.keep_mkv else ".m4a") if job.video_option.is_audio_only else (
            ".mkv" if job.keep_mkv else ".mp4"
        )
        if target_ext:
            matching = [p for p in moved if p.suffix.lower() == target_ext]
            if matching:
                return str(max(matching, key=lambda p: p.stat().st_size if p.exists() else 0))
        return str(max(moved, key=lambda p: p.stat().st_size if p.exists() else 0))

    def run_download(
        self,
        job: DownloadJob,
        on_progress: Callable[[DownloadProgress], None],
        on_log: Callable[[str], None],
        has_separate_audio: bool = True,
        force_cookies: bool = False,
        on_auth_required: Callable[[], bool] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        is_soft_interrupted: Callable[[], bool] | None = None,
    ) -> tuple[JobStatus, str]:
        with self._lock:
            if is_cancelled is not None and is_cancelled():
                self._cancelled = True
                self._soft_interrupted = False
                job.error_key = "err.cancelled_by_user"
                job.error_kwargs = {}
                return JobStatus.CANCELLED, t("err.cancelled_by_user")
            if is_soft_interrupted is not None and is_soft_interrupted():
                self._soft_interrupted = True
                job.is_resuming = True
                return JobStatus.PAUSED, ""
            self._cancelled = False
            self._soft_interrupted = False
        staging_dir = get_job_staging_dir(job.job_id)
        preserve_staging = False
        started_at = time.time()
        env_initial = self.config.check_environment()
        use_cookies = bool(force_cookies or job.force_cookies)
        used_cookies = use_cookies and env_initial.cookies_ok
        aria2c_enabled = bool(
            env_initial.aria2c_ok
            and self.config.aria2c_path is not None
            and normalize_download_acceleration(
                getattr(self.config, "download_acceleration", DEFAULT_DOWNLOAD_ACCELERATION)
            ) != "off"
        )
        aria2c_failed_403 = False
        used_strict_cookies = False

        def _is_soft() -> bool:
            with self._lock:
                local_soft = self._soft_interrupted
            return local_soft or bool(is_soft_interrupted is not None and is_soft_interrupted())

        def _run_attempt(
            cur_cookies: bool,
            *,
            use_aria2c: bool = True,
            strict_quality: bool = False,
            allow_resume: bool = True,
        ) -> tuple[JobStatus, str, str]:
            kwargs: dict[str, object] = {}
            if is_cancelled is not None:
                kwargs["is_cancelled"] = is_cancelled
            if is_soft_interrupted is not None:
                kwargs["is_soft_interrupted"] = is_soft_interrupted
            if not use_aria2c:
                kwargs["use_aria2c"] = False
            if strict_quality:
                kwargs["strict_quality"] = True
            if not allow_resume:
                kwargs["allow_resume"] = False
            return self._execute_download_attempt(
                job, has_separate_audio, staging_dir, cur_cookies, on_progress, on_log,
                **kwargs,
            )

        try:
            status, msg, diag = _run_attempt(use_cookies)
            if status == JobStatus.CANCELLED or (is_cancelled is not None and is_cancelled()):
                job.error_key = "err.cancelled_by_user"
                job.error_kwargs = {}
                return JobStatus.CANCELLED, t("err.cancelled_by_user")
            if status == JobStatus.PAUSED or _is_soft():
                preserve_staging = True
                job.is_resuming = True
                return JobStatus.PAUSED, ""
            if status == JobStatus.FAILED:
                translated = translate_error(diag or msg, used_cookies=used_cookies)
                # Phase 1: retry anonymously without aria2c before touching cookies.txt
                if not use_cookies and aria2c_enabled and _is_aria2c_403_or_exit22(diag or msg, translated):
                    aria2c_failed_403 = True
                    on_log(t("log.aria2_native_retry"))
                    stage_tmp = staging_dir / "tmp"
                    if stage_tmp.is_dir():
                        for p in stage_tmp.iterdir():
                            if p.is_file() and p.suffix.lower() == ".aria2":
                                try:
                                    p.unlink()
                                except OSError:
                                    pass
                    status, msg, diag = _run_attempt(False, use_aria2c=False)
                    if status == JobStatus.CANCELLED or (is_cancelled is not None and is_cancelled()):
                        job.error_key = "err.cancelled_by_user"
                        job.error_kwargs = {}
                        return JobStatus.CANCELLED, t("err.cancelled_by_user")
                    if status == JobStatus.PAUSED or _is_soft():
                        preserve_staging = True
                        job.is_resuming = True
                        return JobStatus.PAUSED, ""
                    if status == JobStatus.FAILED and _is_resume_range_error(diag or msg):
                        if stage_tmp.is_dir():
                            partials = [
                                p for p in stage_tmp.iterdir()
                                if p.is_file() and p.suffix.lower() in (".part", ".aria2")
                            ]
                            if partials:
                                for p in partials:
                                    try:
                                        p.unlink()
                                    except OSError:
                                        pass
                                status, msg, diag = _run_attempt(False, use_aria2c=False, allow_resume=False)
                                if status == JobStatus.CANCELLED or (is_cancelled is not None and is_cancelled()):
                                    job.error_key = "err.cancelled_by_user"
                                    job.error_kwargs = {}
                                    return JobStatus.CANCELLED, t("err.cancelled_by_user")
                                if status == JobStatus.PAUSED or _is_soft():
                                    preserve_staging = True
                                    job.is_resuming = True
                                    return JobStatus.PAUSED, ""
            if status == JobStatus.FAILED:
                translated = translate_error(diag or msg, used_cookies=used_cookies)
                is_auth_or_block = (
                    translated.category in (ErrorCategory.AUTH_REQUIRED, ErrorCategory.HTTP_BLOCKED)
                    or _is_auth_restricted_error(diag or msg)
                )
                # Phase 2: cookies.txt fallback with strict quality/audio constraints
                if not use_cookies and is_auth_or_block:
                    if self.config.check_environment().cookies_ok:
                        on_log("[auth] Access restricted anonymously — retrying with cookies.txt (8 threads)...")
                        cleanup_staging_dir(staging_dir)
                        used_cookies = True
                        used_strict_cookies = True
                        status, msg, diag = _run_attempt(
                            True, use_aria2c=not aria2c_failed_403, strict_quality=True
                        )
                    elif translated.category == ErrorCategory.AUTH_REQUIRED and on_auth_required is not None:
                        if not on_auth_required() or not self.config.check_environment().cookies_ok:
                            cleanup_staging_dir(staging_dir)
                            job.error_key = "err.cancelled_by_user"
                            job.error_kwargs = {}
                            return JobStatus.CANCELLED, t("err.cancelled_by_user")
                        if is_cancelled is not None and is_cancelled():
                            cleanup_staging_dir(staging_dir)
                            job.error_key = "err.cancelled_by_user"
                            job.error_kwargs = {}
                            return JobStatus.CANCELLED, t("err.cancelled_by_user")
                        if _is_soft():
                            preserve_staging = True
                            job.is_resuming = True
                            return JobStatus.PAUSED, ""
                        on_log("[auth] cookies.txt configured — retrying with cookies.txt (8 threads)...")
                        cleanup_staging_dir(staging_dir)
                        used_cookies = True
                        used_strict_cookies = True
                        status, msg, diag = _run_attempt(
                            True, use_aria2c=not aria2c_failed_403, strict_quality=True
                        )

            if status == JobStatus.CANCELLED or (is_cancelled is not None and is_cancelled()):
                job.error_key = "err.cancelled_by_user"
                job.error_kwargs = {}
                return JobStatus.CANCELLED, t("err.cancelled_by_user")
            if status == JobStatus.PAUSED or _is_soft():
                preserve_staging = True
                job.is_resuming = True
                return JobStatus.PAUSED, ""

            if status == JobStatus.COMPLETED:
                moved = self._move_staged_outputs(staging_dir / "out", job)
                job.output_path = moved or self.resolve_output_path(job, started_at=started_at)
                job.is_resuming = False
                return status, msg

            if status == JobStatus.FAILED:
                final_t = translate_error(diag or msg, used_cookies=used_cookies)
                if (
                    used_strict_cookies
                    and _job_has_strict_constraints(job)
                    and _is_cookies_sabr_or_format_error(diag or msg, final_t)
                ):
                    warn_msg = t("err.cookies_sabr_downgrade")
                    on_log(warn_msg)
                    job.raw_error_log = diag or msg
                    job.error_key = "err.cookies_sabr_downgrade"
                    job.error_kwargs = {}
                    return JobStatus.FAILED, warn_msg
                job.raw_error_log = final_t.raw_log or diag or msg
                job.error_key = final_t.reason_key
                job.error_kwargs = dict(final_t.reason_kwargs)
                return JobStatus.FAILED, final_t.reason

            return status, msg
        finally:
            if not preserve_staging:
                cleanup_staging_dir(staging_dir)

    def soft_interrupt_active_download(self) -> bool:
        """Stop active yt-dlp process tree cleanly WITHOUT deleting .part temp files."""
        with self._lock:
            self._soft_interrupted = True
            proc = self._active_proc
        if proc is None:
            return False
        try:
            if proc.poll() is not None:
                return False
        except Exception:
            pass
        self._terminate_proc(proc)
        return True

    def cancel_active_download(self) -> bool:
        """Kill the active yt-dlp process tree (including child ffmpeg.exe)."""
        with self._lock:
            self._cancelled = True
            proc = self._active_proc
        if proc is None:
            return False
        try:
            if proc.poll() is not None:
                return False
        except Exception:
            pass
        self._terminate_proc(proc)
        return True
