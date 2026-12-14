from __future__ import annotations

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
    def __init__(self) -> None:
        self.base_dir: Path = get_base_dir()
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
        self.downloads_dir: Path = get_downloads_dir()
        self.refresh_binaries()

    def refresh_binaries(self) -> None:
        self.yt_dlp_path, self.yt_dlp_source = resolve_binary(self.base_dir, "yt-dlp")
        self.ffmpeg_path, self.ffmpeg_source = resolve_binary(self.base_dir, "ffmpeg")
        self.ffprobe_path, self.ffprobe_source = resolve_binary(self.base_dir, "ffprobe")
        self.aria2c_path, self.aria2c_source = resolve_binary(self.base_dir, "aria2c")
        self.deno_path, self.deno_source = resolve_binary(self.base_dir, "deno")

    def set_cookies_path(self, path: Path) -> None:
        self.cookies_path = Path(path)

    def reload_cookies(self) -> bool:
        """Re-check the current cookies path, falling back to the root cookies.txt."""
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
            cookies_ok=self._cookies_valid(self.cookies_path),
            cookies_path=self.cookies_path,
            base_dir=self.base_dir,
            aria2c_ok=self.aria2c_path is not None and self.aria2c_path.is_file(),
            deno_ok=self.deno_path is not None and self.deno_path.is_file(),
        )
