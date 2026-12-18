from __future__ import annotations

import ctypes
import json
import locale
import os
from pathlib import Path
from typing import Iterable

from .config import get_locales_dir

# Supported UI languages in display order (9 languages; Russian excluded by requirement).
SUPPORTED_LANGUAGES: list[tuple[str, str]] = [
    ("en", "English"),
    ("uk", "Українська"),
    ("es", "Español"),
    ("pt_BR", "Português (BR)"),
    ("hi", "हिन्दी"),
    ("id", "Bahasa Indonesia"),
    ("tr", "Türkçe"),
    ("pl", "Polski"),
    ("de", "Deutsch"),
]

SUPPORTED_CODES: frozenset[str] = frozenset(code for code, _ in SUPPORTED_LANGUAGES)
CODE_TO_LABEL: dict[str, str] = dict(SUPPORTED_LANGUAGES)
LABEL_TO_CODE: dict[str, str] = {label: code for code, label in SUPPORTED_LANGUAGES}

_NAME_ALIASES: dict[str, str] = {
    "english": "en",
    "ukrainian": "uk",
    "spanish": "es",
    "portuguese": "pt_BR",
    "hindi": "hi",
    "indonesian": "id",
    "turkish": "tr",
    "polish": "pl",
    "german": "de",
}


def normalize_locale_code(raw: str | None) -> str:
    """Normalize an OS or saved locale tag to one of the 9 supported codes (default 'en')."""
    if not raw:
        return "en"
    cleaned = str(raw).strip().replace("-", "_").split(".")[0]
    if not cleaned:
        return "en"
    low = cleaned.lower()
    if low == "pt_br" or low.startswith("pt_br") or low == "pt" or low.startswith("pt_"):
        return "pt_BR"
    primary = low.split("_")[0]
    if primary == "in":  # Legacy Java/Windows ISO 639-1 code for Indonesian
        return "id"
    if primary in SUPPORTED_CODES:
        return primary
    return _NAME_ALIASES.get(primary, "en")


def _match_supported_locale(raw: str | None, exact_map: dict[str, str]) -> str | None:
    if not raw:
        return None
    cleaned = str(raw).strip().split(".")[0].split("@")[0].replace("-", "_")
    if not cleaned:
        return None
    low = cleaned.lower()
    if low in exact_map:
        return exact_map[low]
    primary = low.split("_")[0]
    if primary == "in":  # Legacy Java/Windows ISO 639-1 code for Indonesian
        primary = "id"
    if primary in exact_map:
        return exact_map[primary]
    if primary == "pt" and "pt_br" in exact_map:
        return exact_map["pt_br"]
    alias = _NAME_ALIASES.get(primary)
    if alias is not None:
        alias_key = alias.lower().replace("-", "_")
        if alias_key in exact_map:
            return exact_map[alias_key]
    return None


def detect_system_language(
    supported_codes: Iterable[str] = SUPPORTED_CODES,
    fallback: str = "en",
) -> str:
    """Detect the active OS UI language safely and map it into supported_codes."""
    exact_map: dict[str, str] = {}
    for code in supported_codes:
        s = str(code).strip()
        if s:
            exact_map[s.lower().replace("-", "_")] = s

    try:
        if hasattr(ctypes, "windll"):
            lang_id = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            win_tag = locale.windows_locale.get(lang_id, "")
            if win_tag:
                return _match_supported_locale(win_tag, exact_map) or fallback
    except Exception:
        pass

    candidates: list[str | None] = []
    try:
        candidates.append(locale.getlocale()[0])
    except Exception:
        pass
    try:
        get_default = getattr(locale, "getdefaultlocale", None)
        if callable(get_default):
            candidates.append(get_default()[0])
    except Exception:
        pass
    try:
        candidates.append(os.environ.get("LANG"))
    except Exception:
        pass

    for candidate in candidates:
        matched = _match_supported_locale(candidate, exact_map)
        if matched is not None:
            return matched
    return fallback


def detect_system_locale() -> str:
    """Detect the active OS UI language and map it to a supported locale code."""
    return detect_system_language(SUPPORTED_CODES, fallback="en")


class I18n:
    """Lightweight JSON-backed runtime localization manager."""

    def __init__(self, locales_dir: Path | None = None) -> None:
        self._locales_dir = locales_dir
        self._base: dict[str, str] = {}
        self._active: dict[str, str] = {}
        self._lang: str = "en"
        self._load_base()

    def _dir(self) -> Path:
        return self._locales_dir if self._locales_dir is not None else get_locales_dir()

    def _read_locale(self, code: str) -> dict[str, str]:
        path = self._dir() / f"{code}.json"
        if not path.is_file():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        if not isinstance(data, dict):
            return {}
        return {str(k): str(v) for k, v in data.items() if isinstance(v, str)}

    def _load_base(self) -> None:
        self._base = self._read_locale("en")
        if self._lang == "en":
            self._active = dict(self._base)

    def set_language(self, code: str | None) -> str:
        if not self._base:
            self._load_base()
        normalized = normalize_locale_code(code)
        self._lang = normalized
        if normalized == "en":
            self._active = dict(self._base)
        else:
            loaded = self._read_locale(normalized)
            self._active = loaded if loaded else dict(self._base)
        return self._lang

    @property
    def language(self) -> str:
        return self._lang

    def translate(self, key: str, **kwargs) -> str:
        if not self._base:
            self._load_base()
        text = self._active.get(key) or self._base.get(key) or key
        if kwargs:
            try:
                return text.format(**kwargs)
            except Exception:
                return text
        return text


_manager = I18n()


def set_language(code: str | None) -> str:
    return _manager.set_language(code)


def get_language() -> str:
    return _manager.language


def get_language_label(code: str | None = None) -> str:
    c = normalize_locale_code(code if code is not None else _manager.language)
    return CODE_TO_LABEL.get(c, "English")


def code_from_label(label: str) -> str:
    return LABEL_TO_CODE.get(label, "en")


_LEGACY_ISO_LANG_ALIASES: dict[str, str] = {
    "in": "id",
    "iw": "he",
    "jw": "jv",
}


def get_localized_language_name(code: str | None) -> str:
    """Return the UI-localized name for an ISO language code, or '' if unmapped."""
    cleaned = str(code or "").strip().replace("_", "-").lower()
    if not cleaned:
        return ""
    parts = [p for p in cleaned.split("-") if p]
    if not parts:
        return ""
    primary = _LEGACY_ISO_LANG_ALIASES.get(parts[0], parts[0])
    candidates: list[str] = []
    if len(parts) >= 2:
        candidates.append(f"{primary}_{'_'.join(parts[1:])}")
    candidates.append(primary)
    for tag in candidates:
        key = f"lang.{tag}"
        val = t(key)
        if val != key:
            return val
    return ""


def t(key: str, **kwargs) -> str:
    return _manager.translate(key, **kwargs)
