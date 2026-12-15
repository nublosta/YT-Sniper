from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

from .models import EnvironmentStatus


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


THEME = {
    "bg": "#0F1117",
    "surface": "#171A23",
    "surface_alt": "#1F2430",
    "border": "#2A3040",
    "accent": "#E11D48",
    "accent_hover": "#BE123C",
    "secondary": "#2B3245",
    "secondary_hover": "#384158",
    "text": "#F1F5F9",
    "text_muted": "#94A3B8",
    "success": "#10B981",
    "warning": "#F59E0B",
    "error": "#EF4444",
    "info": "#3B82F6",
}


class AppConfig:
    def __init__(self, settings_path: Path | None = None) -> None:
        self.base_dir: Path = get_base_dir()
        self.settings_path: Path = Path(settings_path) if settings_path is not None else get_settings_path()
        self.language: str | None = None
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
        self.load_settings()
        self.refresh_binaries()

    def load_settings(self) -> None:
        """Load persisted UI settings safely; ignore missing or corrupt files."""
        try:
            if not self.settings_path.is_file():
                return
            data = json.loads(self.settings_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                lang = data.get("language")
                if isinstance(lang, str) and lang.strip():
                    self.language = lang.strip()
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
        except (OSError, json.JSONDecodeError, TypeError):
            pass

    def save_settings(self) -> None:
        """Persist current UI settings to disk."""
        payload: dict[str, object] = {"log_collapsed": bool(self.log_collapsed)}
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

    def set_log_collapsed(self, collapsed: bool) -> None:
        self.log_collapsed = bool(collapsed)
        self.save_settings()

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
        return EnvironmentStatus(
            yt_dlp_ok=self.yt_dlp_path is not None and self.yt_dlp_path.is_file(),
            ffmpeg_ok=self.ffmpeg_path is not None and self.ffmpeg_path.is_file(),
            ffprobe_ok=self.ffprobe_path is not None and self.ffprobe_path.is_file(),
            cookies_ok=(not self._cookies_cleared) and self._cookies_valid(self.cookies_path),
            cookies_path=self.cookies_path,
            base_dir=self.base_dir,
            aria2c_ok=self.aria2c_path is not None and self.aria2c_path.is_file(),
            deno_ok=self.deno_path is not None and self.deno_path.is_file(),
        )
