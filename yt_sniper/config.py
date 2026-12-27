from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

from .models import EnvironmentStatus, ToolUpdateInfo
from .theme import (
    DEFAULT_THEME,
    SUPPORTED_THEMES,
    THEME,
    THEMES,
    apply_titlebar_theme,
    detect_windows_app_theme,
    get_theme,
    is_dark_theme,
    normalize_theme,
    resolve_startup_theme,
    set_theme,
)
from .tool_updater import DEFAULT_AUTO_UPDATE, MANAGED_TOOLS, detect_tool_updatability

DEFAULT_CLIPBOARD_HISTORY_DEPTH: int = 25
CLIPBOARD_HISTORY_DEPTH_MIN: int = 1
CLIPBOARD_HISTORY_DEPTH_MAX: int = 100

DEFAULT_PLAYLIST_PREVIEW_LIMIT: int = 50
PLAYLIST_PREVIEW_LIMIT_MIN: int = 1
PLAYLIST_PREVIEW_LIMIT_MAX: int = 500

DEFAULT_FILENAME_TEMPLATE: str = "%(title)s"

DOWNLOAD_ACCELERATION_MODES: tuple[str, ...] = ("off", "conservative", "normal", "max")
DEFAULT_DOWNLOAD_ACCELERATION: str = "normal"

DEFAULT_SPEED_LIMIT: str = ""

ALLOWED_SPONSORBLOCK_CATEGORIES: tuple[str, ...] = ("sponsor", "selfpromo", "interaction")
DEFAULT_SPONSORBLOCK_CATEGORIES: tuple[str, ...] = ("sponsor", "selfpromo")

YOUTUBE_AUTH_COOKIE_NAMES: frozenset[str] = frozenset({
    "SAPISID",
    "__Secure-3PSID",
    "__Secure-1PSID",
    "SID",
    "HSID",
    "SSID",
    "LOGIN_INFO",
})

_SPEED_LIMIT_RE = re.compile(r"^(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>K|M|G|KB|MB|GB|KB/S|MB/S|GB/S)?$")
_TEMPLATE_PLACEHOLDER_RE = re.compile(r"%\(([^()%]+)\)([#0\- +]?\d*(?:\.\d+)?[sdrf])")


def clamp_clipboard_history_depth(value: object) -> int:
    """Parse and clamp clipboard history scan depth to [1, 100]."""
    if isinstance(value, bool):
        return DEFAULT_CLIPBOARD_HISTORY_DEPTH
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError):
        return DEFAULT_CLIPBOARD_HISTORY_DEPTH
    return max(CLIPBOARD_HISTORY_DEPTH_MIN, min(CLIPBOARD_HISTORY_DEPTH_MAX, parsed))


def clamp_playlist_preview_limit(value: object) -> int:
    """Parse and clamp playlist/channel preview limit to [1, 500]."""
    if isinstance(value, bool):
        return DEFAULT_PLAYLIST_PREVIEW_LIMIT
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError):
        return DEFAULT_PLAYLIST_PREVIEW_LIMIT
    return max(PLAYLIST_PREVIEW_LIMIT_MIN, min(PLAYLIST_PREVIEW_LIMIT_MAX, parsed))


def normalize_filename_template(value: object) -> str:
    """Validate a yt-dlp output filename template, falling back to default if unsafe or empty."""
    if not isinstance(value, str):
        return DEFAULT_FILENAME_TEMPLATE
    cleaned = value.strip()
    if not cleaned:
        return DEFAULT_FILENAME_TEMPLATE
    if any(ch in cleaned for ch in ("\r", "\n", "\0")):
        return DEFAULT_FILENAME_TEMPLATE
    if cleaned.startswith(("/", "\\")) or cleaned.endswith(("/", "\\")):
        return DEFAULT_FILENAME_TEMPLATE
    segments = re.split(r"[\\/]+", cleaned)
    if any(seg == ".." for seg in segments):
        return DEFAULT_FILENAME_TEMPLATE
    # Validate percent-placeholder syntax by stripping escaped %% and valid %(...)s tokens.
    remainder = cleaned.replace("%%", "")
    remainder = _TEMPLATE_PLACEHOLDER_RE.sub("", remainder)
    if "%(" in remainder or ")" in remainder and "%" in remainder:
        return DEFAULT_FILENAME_TEMPLATE
    return cleaned


def ensure_ytdlp_ext(template: object) -> str:
    """Return a validated output template ending with .%(ext)s."""
    tmpl = normalize_filename_template(template)
    if tmpl.endswith(".%(ext)s"):
        return tmpl
    return f"{tmpl}.%(ext)s"


def normalize_download_acceleration(value: object) -> str:
    """Normalize download acceleration mode to one of off/conservative/normal/max."""
    if isinstance(value, str):
        norm = value.strip().lower()
        if norm in DOWNLOAD_ACCELERATION_MODES:
            return norm
    return DEFAULT_DOWNLOAD_ACCELERATION


def normalize_speed_limit(value: object) -> str:
    """Normalize speed limit to yt-dlp --limit-rate format (e.g. '500K', '5M') or '' for unlimited."""
    if not isinstance(value, str):
        return DEFAULT_SPEED_LIMIT
    raw = value.strip().upper()
    if not raw:
        return DEFAULT_SPEED_LIMIT
    match = _SPEED_LIMIT_RE.match(raw)
    if not match:
        return DEFAULT_SPEED_LIMIT
    num_str = match.group("num")
    try:
        num_val = float(num_str)
    except ValueError:
        return DEFAULT_SPEED_LIMIT
    if num_val <= 0:
        return DEFAULT_SPEED_LIMIT
    unit = match.group("unit") or "K"
    unit_char = unit[0]
    if num_val.is_integer():
        num_norm = str(int(num_val))
    else:
        num_norm = f"{num_val:g}"
    return f"{num_norm}{unit_char}"


def normalize_sponsorblock_categories(value: object) -> list[str]:
    """Filter SponsorBlock categories to the allowed set while preserving explicit empty lists."""
    if not isinstance(value, (list, tuple)):
        return list(DEFAULT_SPONSORBLOCK_CATEGORIES)
    selected: set[str] = set()
    for item in value:
        if isinstance(item, str):
            norm = item.strip().lower()
            if norm in ALLOWED_SPONSORBLOCK_CATEGORIES:
                selected.add(norm)
    return [cat for cat in ALLOWED_SPONSORBLOCK_CATEGORIES if cat in selected]


def validate_cookies_file(
    path: Path | None,
    *,
    cleared: bool = False,
    now: float | None = None,
) -> str:
    """Validate Netscape cookies.txt and return 'valid', 'invalid', or 'not_set'."""
    if cleared or path is None:
        return "not_set"
    try:
        if not path.is_file():
            return "not_set"
        content = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "invalid"
    if not content.strip():
        return "invalid"

    cur_time = time.time() if now is None else float(now)
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_"):]
        elif line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) != 7:
            continue
        domain, _flag, _cookie_path, _secure, expiry_str, name, value = parts
        dom = domain.strip().lstrip(".").lower()
        is_yt_domain = (
            dom == "youtube.com"
            or dom.endswith(".youtube.com")
            or dom == "google.com"
            or dom.endswith(".google.com")
        )
        if not is_yt_domain:
            continue
        if name.strip() not in YOUTUBE_AUTH_COOKIE_NAMES:
            continue
        if not value.strip():
            continue
        try:
            expiry = int(expiry_str.strip())
        except ValueError:
            continue
        if expiry == 0 or expiry > cur_time:
            return "valid"
    return "invalid"


def resolve_binary(base_dir: Path, name: str) -> tuple[Path | None, str]:
    """Check base_dir first for a portable binary, then fall back to system PATH."""
    stem = name[:-4] if name.lower().endswith(".exe") else name
    for candidate in (base_dir / f"{stem}.exe", base_dir / stem):
        if candidate.is_file():
            return candidate.resolve(), "local"
    for lookup in (stem, f"{stem}.exe"):
        found = shutil.which(lookup)
        if found:
            return Path(found).resolve(), "PATH"
    return None, "missing"


def get_base_dir() -> Path:
    """Directory containing the app and the yt-dlp/ffmpeg binaries."""
    if getattr(sys, "frozen", False):
        return Path(os.path.dirname(sys.executable)).resolve()
    return Path(os.path.dirname(os.path.abspath(__file__))).parent.resolve()


def get_downloads_dir() -> Path:
    return Path(os.path.join(os.path.expanduser("~"), "Downloads"))


def get_icon_path() -> Path | None:
    """Locate assets/yt_sniper.ico from PyInstaller bundle or source directory."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / "assets" / "yt_sniper.ico"
        if bundled.is_file():
            return bundled.resolve()
    local = get_base_dir() / "assets" / "yt_sniper.ico"
    if local.is_file():
        return local.resolve()
    return None


def get_journal_icon_path() -> Path | None:
    """Locate assets/journal.ico from PyInstaller bundle or source directory."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / "assets" / "journal.ico"
        if bundled.is_file():
            return bundled.resolve()
    local = get_base_dir() / "assets" / "journal.ico"
    if local.is_file():
        return local.resolve()
    return None


def get_splash_path(theme: str | None = None) -> Path | None:
    """Locate theme-matching splash PNG from PyInstaller bundle or source directory."""
    filename = "splash_light.png" if (theme is not None and normalize_theme(theme) == "light") else "splash.png"
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / "assets" / filename
        if bundled.is_file():
            return bundled.resolve()
    local = get_base_dir() / "assets" / filename
    if local.is_file():
        return local.resolve()
    return None


def get_locales_dir() -> Path:
    """Locate the locales directory from PyInstaller bundle or source directory."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / "locales"
        if bundled.is_dir():
            return bundled.resolve()
    return (get_base_dir() / "locales").resolve()


def get_settings_path() -> Path:
    """Return user-scoped persistent settings.json path."""
    appdata = os.environ.get("APPDATA")
    root = Path(appdata) if appdata else (Path.home() / ".yt_sniper")
    app_dir = root / "YT-Sniper" if appdata else root
    return (app_dir / "settings.json").resolve()


class AppConfig:
    def __init__(self, settings_path: Path | None = None) -> None:
        self.base_dir: Path = get_base_dir()
        self.settings_path: Path = Path(settings_path) if settings_path is not None else get_settings_path()
        self.language: str | None = None
        self.theme: str = DEFAULT_THEME
        self.follow_system_theme: bool = True
        self._has_persisted_theme: bool = False
        self.log_collapsed: bool = False
        self.yt_dlp_path: Path | None = None
        self.ffmpeg_path: Path | None = None
        self.ffprobe_path: Path | None = None
        self.aria2c_path: Path | None = None
        self.deno_path: Path | None = None
        self.yt_dlp_source: str = "missing"
        self.ffmpeg_source: str = "missing"
        self.ffprobe_source: str = "missing"
        self.aria2c_source: str = "missing"
        self.deno_source: str = "missing"
        self.default_cookies_path: Path = self.base_dir / "cookies.txt"
        self.cookies_path: Path = self.default_cookies_path
        self._cookies_cleared: bool = False
        self.downloads_dir: Path = get_downloads_dir()
        self.download_dir_setting: str | None = None
        self.auto_update: dict[str, bool] = dict(DEFAULT_AUTO_UPDATE)
        self.last_update_check: dict[str, float] = {}
        self.tool_update_info: dict[str, ToolUpdateInfo] = {}
        self.clipboard_history_depth: int = DEFAULT_CLIPBOARD_HISTORY_DEPTH
        self.playlist_preview_limit: int = DEFAULT_PLAYLIST_PREVIEW_LIMIT
        self.filename_template: str = DEFAULT_FILENAME_TEMPLATE
        self.download_acceleration: str = DEFAULT_DOWNLOAD_ACCELERATION
        self.speed_limit: str = DEFAULT_SPEED_LIMIT
        self.sponsorblock_categories: list[str] = list(DEFAULT_SPONSORBLOCK_CATEGORIES)
        self.load_settings()
        self.refresh_binaries()

    def load_settings(self) -> None:
        """Load persisted UI settings safely; follow Windows app theme by default."""
        self._has_persisted_theme = False
        self.follow_system_theme = True
        try:
            if not self.settings_path.is_file():
                self.theme = detect_windows_app_theme()
                return
            data = json.loads(self.settings_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                lang = data.get("language")
                if isinstance(lang, str) and lang.strip():
                    self.language = lang.strip()
                if "follow_system_theme" in data:
                    self.follow_system_theme = bool(data.get("follow_system_theme", True))
                raw_theme = data.get("theme")
                if isinstance(raw_theme, str) and raw_theme.strip():
                    self._has_persisted_theme = True
                if self.follow_system_theme:
                    self.theme = detect_windows_app_theme()
                elif isinstance(raw_theme, str) and raw_theme.strip():
                    self.theme = normalize_theme(raw_theme)
                else:
                    self.theme = detect_windows_app_theme()
                if "log_collapsed" in data:
                    self.log_collapsed = bool(data.get("log_collapsed"))
                saved_dir = data.get("download_dir")
                if isinstance(saved_dir, str) and saved_dir.strip():
                    candidate = Path(saved_dir.strip())
                    if candidate.is_dir():
                        self.downloads_dir = candidate
                        self.download_dir_setting = str(candidate)
                    else:
                        self.downloads_dir = get_downloads_dir()
                        self.download_dir_setting = None
                raw_auto = data.get("auto_update")
                if isinstance(raw_auto, dict):
                    merged = dict(DEFAULT_AUTO_UPDATE)
                    for key in MANAGED_TOOLS:
                        if key in raw_auto:
                            merged[key] = bool(raw_auto[key])
                    self.auto_update = merged
                raw_last = data.get("last_update_check")
                if isinstance(raw_last, dict):
                    parsed_last: dict[str, float] = {}
                    for key in MANAGED_TOOLS:
                        val = raw_last.get(key)
                        if isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0:
                            parsed_last[key] = float(val)
                    self.last_update_check = parsed_last
                if "clipboard_history_depth" in data:
                    self.clipboard_history_depth = clamp_clipboard_history_depth(data.get("clipboard_history_depth"))
                if "playlist_preview_limit" in data:
                    self.playlist_preview_limit = clamp_playlist_preview_limit(data.get("playlist_preview_limit"))
                if "filename_template" in data:
                    self.filename_template = normalize_filename_template(data.get("filename_template"))
                if "download_acceleration" in data:
                    self.download_acceleration = normalize_download_acceleration(data.get("download_acceleration"))
                if "speed_limit" in data:
                    self.speed_limit = normalize_speed_limit(data.get("speed_limit"))
                if "sponsorblock_categories" in data:
                    self.sponsorblock_categories = normalize_sponsorblock_categories(data.get("sponsorblock_categories"))
        except (OSError, json.JSONDecodeError, TypeError):
            pass

    def save_settings(self) -> None:
        """Persist current UI settings to disk."""
        payload: dict[str, object] = {
            "follow_system_theme": bool(self.follow_system_theme),
            "log_collapsed": bool(self.log_collapsed),
            "auto_update": {key: bool(self.auto_update.get(key, DEFAULT_AUTO_UPDATE.get(key, False))) for key in MANAGED_TOOLS},
            "last_update_check": {key: float(v) for key, v in self.last_update_check.items() if key in MANAGED_TOOLS and v > 0},
            "clipboard_history_depth": clamp_clipboard_history_depth(self.clipboard_history_depth),
            "playlist_preview_limit": clamp_playlist_preview_limit(self.playlist_preview_limit),
            "filename_template": normalize_filename_template(self.filename_template),
            "download_acceleration": normalize_download_acceleration(self.download_acceleration),
            "speed_limit": normalize_speed_limit(self.speed_limit),
            "sponsorblock_categories": normalize_sponsorblock_categories(self.sponsorblock_categories),
        }
        if self._has_persisted_theme or not self.follow_system_theme:
            payload["theme"] = normalize_theme(self.theme)
        if self.language:
            payload["language"] = self.language
        if self.download_dir_setting:
            payload["download_dir"] = self.download_dir_setting
        try:
            self.settings_path.parent.mkdir(parents=True, exist_ok=True)
            self.settings_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    def set_language(self, code: str) -> None:
        self.language = code
        self.save_settings()

    def set_theme(self, mode: str, *, disable_follow: bool = False) -> str:
        if disable_follow:
            self.follow_system_theme = False
        self.theme = normalize_theme(mode)
        self._has_persisted_theme = True
        self.save_settings()
        return self.theme

    def set_follow_system_theme(self, follow: bool) -> str:
        self.follow_system_theme = bool(follow)
        if self.follow_system_theme:
            self.theme = detect_windows_app_theme()
        self.save_settings()
        return self.theme

    def set_log_collapsed(self, collapsed: bool) -> None:
        self.log_collapsed = bool(collapsed)
        self.save_settings()

    def set_clipboard_history_depth(self, depth: object) -> int:
        self.clipboard_history_depth = clamp_clipboard_history_depth(depth)
        self.save_settings()
        return self.clipboard_history_depth

    def set_playlist_preview_limit(self, limit: object) -> int:
        self.playlist_preview_limit = clamp_playlist_preview_limit(limit)
        self.save_settings()
        return self.playlist_preview_limit

    def set_filename_template(self, template: object) -> str:
        self.filename_template = normalize_filename_template(template)
        self.save_settings()
        return self.filename_template

    def set_download_acceleration(self, mode: object) -> str:
        self.download_acceleration = normalize_download_acceleration(mode)
        self.save_settings()
        return self.download_acceleration

    def set_speed_limit(self, rate: object) -> str:
        self.speed_limit = normalize_speed_limit(rate)
        self.save_settings()
        return self.speed_limit

    def set_sponsorblock_categories(self, categories: object) -> list[str]:
        self.sponsorblock_categories = normalize_sponsorblock_categories(categories)
        self.save_settings()
        return list(self.sponsorblock_categories)

    def reset_settings_to_defaults(self) -> None:
        """Reset all user-configurable Settings values to defaults and persist atomically."""
        self.follow_system_theme = True
        self.theme = detect_windows_app_theme()
        self._has_persisted_theme = False
        self.clipboard_history_depth = DEFAULT_CLIPBOARD_HISTORY_DEPTH
        self.playlist_preview_limit = DEFAULT_PLAYLIST_PREVIEW_LIMIT
        self.filename_template = DEFAULT_FILENAME_TEMPLATE
        self.download_acceleration = DEFAULT_DOWNLOAD_ACCELERATION
        self.speed_limit = DEFAULT_SPEED_LIMIT
        self.sponsorblock_categories = list(DEFAULT_SPONSORBLOCK_CATEGORIES)
        self.save_settings()

    def is_tool_auto_update_enabled(self, tool_key: str) -> bool:
        return bool(self.auto_update.get(tool_key, DEFAULT_AUTO_UPDATE.get(tool_key, False)))

    def set_tool_auto_update(self, tool_key: str, enabled: bool) -> None:
        if tool_key not in MANAGED_TOOLS:
            return
        self.auto_update[tool_key] = bool(enabled)
        self.save_settings()

    def set_tool_last_update_check(self, tool_key: str, timestamp: float | None = None) -> None:
        if tool_key not in MANAGED_TOOLS:
            return
        self.last_update_check[tool_key] = float(time.time() if timestamp is None else timestamp)
        self.save_settings()

    def _compute_tool_update_info(self, *, probe_managers: bool = False) -> dict[str, ToolUpdateInfo]:
        entries = (
            ("yt-dlp", self.yt_dlp_path, self.yt_dlp_source),
            ("ffmpeg", self.ffmpeg_path, self.ffmpeg_source),
            ("aria2c", self.aria2c_path, self.aria2c_source),
            ("deno", self.deno_path, self.deno_source),
        )
        info_map: dict[str, ToolUpdateInfo] = {}
        for key, path, src in entries:
            if key == "ffmpeg" and (self.ffprobe_path is None or not self.ffprobe_path.is_file()):
                info_map[key] = ToolUpdateInfo(can_auto_update=False, update_method=None)
                continue
            info_map[key] = detect_tool_updatability(key, path, src, probe_managers=probe_managers)
        return info_map

    def probe_tool_updatability(self, env: EnvironmentStatus | None = None) -> dict[str, ToolUpdateInfo]:
        """Run non-invasive package-manager probes for installed PATH tools off the UI thread."""
        info_map = self._compute_tool_update_info(probe_managers=True)
        self.tool_update_info = info_map
        if env is not None:
            env.tool_update_info = dict(info_map)
        return dict(info_map)

    def set_downloads_dir(self, path: Path) -> bool:
        """Persist a new existing download directory, returning True on success."""
        candidate = Path(path)
        if not candidate.is_dir():
            return False
        self.downloads_dir = candidate
        self.download_dir_setting = str(candidate)
        self.save_settings()
        return True

    def refresh_binaries(self) -> None:
        self.yt_dlp_path, self.yt_dlp_source = resolve_binary(self.base_dir, "yt-dlp")
        self.ffmpeg_path, self.ffmpeg_source = resolve_binary(self.base_dir, "ffmpeg")
        self.ffprobe_path, self.ffprobe_source = resolve_binary(self.base_dir, "ffprobe")
        self.aria2c_path, self.aria2c_source = resolve_binary(self.base_dir, "aria2c")
        self.deno_path, self.deno_source = resolve_binary(self.base_dir, "deno")

    def set_cookies_path(self, path: Path) -> None:
        self._cookies_cleared = False
        self.cookies_path = Path(path)

    def clear_cookies(self) -> None:
        """Detach active cookies.txt for the current session without deleting files on disk."""
        self._cookies_cleared = True

    def reload_cookies(self) -> bool:
        """Re-check the current cookies path, falling back to the root cookies.txt."""
        self._cookies_cleared = False
        if self._cookies_valid(self.cookies_path):
            return True
        self.cookies_path = self.default_cookies_path
        return self._cookies_valid(self.cookies_path)

    @staticmethod
    def _cookies_valid(path: Path) -> bool:
        return validate_cookies_file(path) == "valid"

    def check_environment(self) -> EnvironmentStatus:
        self.refresh_binaries()
        self.tool_update_info = self._compute_tool_update_info(probe_managers=False)
        cookies_status = validate_cookies_file(self.cookies_path, cleared=self._cookies_cleared)
        return EnvironmentStatus(
            yt_dlp_ok=self.yt_dlp_path is not None and self.yt_dlp_path.is_file(),
            ffmpeg_ok=self.ffmpeg_path is not None and self.ffmpeg_path.is_file(),
            ffprobe_ok=self.ffprobe_path is not None and self.ffprobe_path.is_file(),
            cookies_ok=(cookies_status == "valid"),
            cookies_path=self.cookies_path,
            base_dir=self.base_dir,
            aria2c_ok=self.aria2c_path is not None and self.aria2c_path.is_file(),
            deno_ok=self.deno_path is not None and self.deno_path.is_file(),
            tool_update_info=dict(self.tool_update_info),
            cookies_status=cookies_status,
        )
