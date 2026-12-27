from __future__ import annotations

import json
import os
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
        except (OSError, json.JSONDecodeError, TypeError):
            pass

    def save_settings(self) -> None:
        """Persist current UI settings to disk."""
        payload: dict[str, object] = {
            "follow_system_theme": bool(self.follow_system_theme),
            "log_collapsed": bool(self.log_collapsed),
            "auto_update": {key: bool(self.auto_update.get(key, DEFAULT_AUTO_UPDATE.get(key, False))) for key in MANAGED_TOOLS},
            "last_update_check": {key: float(v) for key, v in self.last_update_check.items() if key in MANAGED_TOOLS and v > 0},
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
        try:
            if not path.is_file() or path.stat().st_size <= 0:
                return False
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                return any(line.strip() and not line.lstrip().startswith("#") for line in fh)
        except OSError:
            return False

    def check_environment(self) -> EnvironmentStatus:
        self.refresh_binaries()
        self.tool_update_info = self._compute_tool_update_info(probe_managers=False)
        return EnvironmentStatus(
            yt_dlp_ok=self.yt_dlp_path is not None and self.yt_dlp_path.is_file(),
            ffmpeg_ok=self.ffmpeg_path is not None and self.ffmpeg_path.is_file(),
            ffprobe_ok=self.ffprobe_path is not None and self.ffprobe_path.is_file(),
            cookies_ok=(not self._cookies_cleared) and self._cookies_valid(self.cookies_path),
            cookies_path=self.cookies_path,
            base_dir=self.base_dir,
            aria2c_ok=self.aria2c_path is not None and self.aria2c_path.is_file(),
            deno_ok=self.deno_path is not None and self.deno_path.is_file(),
            tool_update_info=dict(self.tool_update_info),
        )
