from __future__ import annotations

import ctypes
import json
import sys
from pathlib import Path

SUPPORTED_THEMES: tuple[str, ...] = ("dark", "light")
DEFAULT_THEME: str = "dark"

THEMES: dict[str, dict[str, str]] = {
    "dark": {
        "bg": "#0F1117",
        "surface": "#171A23",
        "surface_alt": "#1F2430",
        "popup_bg": "#1E222D",
        "popup_border": "#323848",
        "popup_hover": "#2A3142",
        "separator": "#475569",
        "border": "#2A3040",
        "accent": "#E11D48",
        "accent_hover": "#BE123C",
        "on_accent": "#FFFFFF",
        "secondary": "#2B3245",
        "secondary_hover": "#384158",
        "on_secondary": "#F1F5F9",
        "text": "#F1F5F9",
        "text_muted": "#94A3B8",
        "disabled_text": "#94A3B8",
        "success": "#10B981",
        "success_hover": "#059669",
        "on_success": "#06120D",
        "warning": "#F59E0B",
        "warning_hover": "#D97706",
        "on_warning": "#111827",
        "error": "#EF4444",
        "error_hover": "#DC2626",
        "on_error": "#FFFFFF",
        "info": "#3B82F6",
        "coral": "#FF6F61",
        "coral_hover": "#E85A4F",
        "on_coral": "#FFFFFF",
        "focus_ring": "#FFFFFF",
        "checkbox_outline": "#5A657D",
        "tree_selected": "#353F59",
        "log_ok": "#10B981",
        "log_warn": "#F59E0B",
        "log_error": "#EF4444",
        "log_sep": "#64748B",
    },
    "light": {
        "bg": "#F4F6FA",
        "surface": "#FFFFFF",
        "surface_alt": "#EEF2F7",
        "popup_bg": "#FFFFFF",
        "popup_border": "#CBD5E1",
        "popup_hover": "#E2E8F0",
        "separator": "#CBD5E1",
        "border": "#CBD5E1",
        "accent": "#E11D48",
        "accent_hover": "#BE123C",
        "on_accent": "#FFFFFF",
        "secondary": "#E2E8F0",
        "secondary_hover": "#CBD5E1",
        "on_secondary": "#0F172A",
        "text": "#0F172A",
        "text_muted": "#475569",
        "disabled_text": "#475569",
        "success": "#059669",
        "success_hover": "#047857",
        "on_success": "#FFFFFF",
        "warning": "#D97706",
        "warning_hover": "#B45309",
        "on_warning": "#FFFFFF",
        "error": "#DC2626",
        "error_hover": "#B91C1C",
        "on_error": "#FFFFFF",
        "info": "#2563EB",
        "coral": "#E85A4F",
        "coral_hover": "#D1473C",
        "on_coral": "#FFFFFF",
        "focus_ring": "#18181B",
        "checkbox_outline": "#64748B",
        "tree_selected": "#DBEAFE",
        "log_ok": "#047857",
        "log_warn": "#B45309",
        "log_error": "#DC2626",
        "log_sep": "#94A3B8",
    },
}

_current_theme: str = DEFAULT_THEME
# Mutated in-place by set_theme() so every module importing THEME sees active tokens.
THEME: dict[str, str] = dict(THEMES[DEFAULT_THEME])


def normalize_theme(mode: str | None) -> str:
    """Normalize arbitrary theme input to 'dark' or 'light'."""
    if isinstance(mode, str) and mode.strip().lower() == "light":
        return "light"
    return "dark"


def get_theme() -> str:
    return _current_theme


def is_dark_theme() -> bool:
    return _current_theme == "dark"


def get_focus_ring_color() -> str:
    return THEME["focus_ring"]


def set_theme(mode: str | None) -> str:
    """Activate 'dark' or 'light' theme tokens in-place and return normalized name."""
    global _current_theme
    norm = normalize_theme(mode)
    _current_theme = norm
    THEME.clear()
    THEME.update(THEMES[norm])
    return norm


def detect_windows_app_theme() -> str:
    """Read Windows AppsUseLightTheme from HKCU registry; fall back safely to 'dark'."""
    if sys.platform != "win32":
        return DEFAULT_THEME
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            value, _reg_type = winreg.QueryValueEx(key, "AppsUseLightTheme")
        if int(value) == 1:
            return "light"
        if int(value) == 0:
            return "dark"
    except (OSError, ImportError, ValueError, TypeError):
        pass
    return DEFAULT_THEME


def read_theme_from_settings(settings_path: Path | str | None) -> str:
    """Read the persisted theme name from settings.json safely, falling back to 'dark'."""
    if settings_path is None:
        return DEFAULT_THEME
    try:
        path = Path(settings_path)
        if not path.is_file():
            return DEFAULT_THEME
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return normalize_theme(data.get("theme"))
    except (OSError, json.JSONDecodeError, TypeError):
        pass
    return DEFAULT_THEME


def resolve_startup_theme(settings_path: Path | str | None = None) -> str:
    """Return Windows app theme when follow_system_theme is enabled, else persisted theme."""
    if settings_path is not None:
        try:
            path = Path(settings_path)
            if path.is_file():
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    follow = bool(data.get("follow_system_theme", True))
                    if follow:
                        return detect_windows_app_theme()
                    raw_theme = data.get("theme")
                    if isinstance(raw_theme, str) and raw_theme.strip():
                        return normalize_theme(raw_theme)
        except (OSError, json.JSONDecodeError, TypeError):
            pass
    return detect_windows_app_theme()


def apply_titlebar_theme(window, mode: str | None = None) -> None:
    """Update the native Windows DWM titlebar to match dark or light theme."""
    is_dark = (normalize_theme(mode) == "dark") if mode is not None else is_dark_theme()
    try:
        if hasattr(ctypes, "windll"):
            wid = int(window.winfo_id())
            hwnd = int(ctypes.windll.user32.GetParent(wid)) or wid
            val = ctypes.c_int(1 if is_dark else 0)
            for attr in (20, 19):
                if ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, attr, ctypes.byref(val), ctypes.sizeof(val)
                ) == 0:
                    break
    except Exception:
        pass
