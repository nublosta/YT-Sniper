from __future__ import annotations

import html
import json
import os
import re
import threading
import time
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait as wait_futures
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Sequence
from urllib.parse import parse_qs, urlparse

import requests
from requests.cookies import RequestsCookieJar

from .i18n import t

_OG_TITLE_PATTERNS = (
    re.compile(
        r'<meta\b[^>]*\bproperty=["\']og:title["\'][^>]*\bcontent=["\']([^"\']*)["\']',
        re.IGNORECASE,
    ),
    re.compile(
        r'<meta\b[^>]*\bcontent=["\']([^"\']*)["\'][^>]*\bproperty=["\']og:title["\']',
        re.IGNORECASE,
    ),
)
_OG_IMAGE_PATTERNS = (
    re.compile(
        r'<meta\b[^>]*\bproperty=["\']og:image["\'][^>]*\bcontent=["\']([^"\']*)["\']',
        re.IGNORECASE,
    ),
    re.compile(
        r'<meta\b[^>]*\bcontent=["\']([^"\']*)["\'][^>]*\bproperty=["\']og:image["\']',
        re.IGNORECASE,
    ),
)
_TITLE_TAG_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_YT_TITLE_SUFFIX_RE = re.compile(r"\s*-\s*YouTube\s*$", re.IGNORECASE)
_YT_INITIAL_DATA_RE = re.compile(
    r'(?:(?:var|let|const)\s+|window\.|window\s*\[\s*["\'])?ytInitialData(?:["\']\s*\])?\s*=\s*(\{)'
)
_YT_PLAYER_RESPONSE_RE = re.compile(
    r'(?:(?:var|let|const)\s+|window\.|window\s*\[\s*["\'])?ytInitialPlayerResponse(?:["\']\s*\])?\s*=\s*(\{)'
)
_YT_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,20}$")
_YT_IGNORED_DATA_KEYS = frozenset({
    "secondaryResults",
    "compactVideoRenderer",
    "lockupViewModel",
    "compactPlaylistRenderer",
    "compactRadioRenderer",
    "reelItemRenderer",
})
_YT_PRIMARY_INFO_RUNS_RE = re.compile(
    r'"videoPrimaryInfoRenderer"\s*:\s*\{\s*"title"\s*:\s*\{\s*"runs"\s*:\s*\[\s*\{\s*"text"\s*:\s*"((?:\\.|[^"\\])*)"'
)
_YT_PRIMARY_INFO_SIMPLE_RE = re.compile(
    r'"videoPrimaryInfoRenderer"\s*:\s*\{\s*"title"\s*:\s*\{\s*"simpleText"\s*:\s*"((?:\\.|[^"\\])*)"'
)
_TITLE_SEP_RE = re.compile(r"(\s+[-\u2013\u2014|]\s+|:\s+)")
_GENERIC_TITLES = {"youtube", "before you continue to youtube"}

_HTTP_ACCEPT_LANG = {
    "en": "en-US,en;q=0.9",
    "uk": "uk-UA,uk;q=0.9,en;q=0.5",
    "de": "de-DE,de;q=0.9,en;q=0.5",
    "es": "es-ES,es;q=0.9,en;q=0.5",
    "pl": "pl-PL,pl;q=0.9,en;q=0.5",
    "pt_br": "pt-BR,pt;q=0.9,en;q=0.5",
    "tr": "tr-TR,tr;q=0.9,en;q=0.5",
    "id": "id-ID,id;q=0.9,en;q=0.5",
    "hi": "hi-IN,hi;q=0.9,en;q=0.5",
}
_TRANSLATOR_TARGET_LANG = {
    "pt_br": "pt",
    "zh_cn": "zh-CN",
    "zh_tw": "zh-TW",
}
_MYMEMORY_LANG_MAP = {
    "uk": "uk-UA",
    "en": "en-US",
    "de": "de-DE",
    "es": "es-ES",
    "pl": "pl-PL",
    "pt_br": "pt-BR",
    "pt": "pt-PT",
    "tr": "tr-TR",
    "id": "id-ID",
    "hi": "hi-IN",
    "zh_cn": "zh-CN",
    "zh_tw": "zh-TW",
    "fr": "fr-FR",
    "it": "it-IT",
    "ja": "ja-JP",
    "ko": "ko-KR",
    "nl": "nl-NL",
    "sv": "sv-SE",
    "cs": "cs-CZ",
    "ro": "ro-RO",
}
_MYMEMORY_ERROR_MARKERS = (
    "IS AN INVALID SOURCE LANGUAGE",
    "IS AN INVALID TARGET LANGUAGE",
    "INVALID LANGUAGE PAIR",
    "PLEASE SELECT TWO DISTINCT LANGUAGES",
    "MYMEMORY WARNING:",
    "QUERY LENGTH LIMIT EXCEEDED",
)
_BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
_QUOTE_TRANSLATION = str.maketrans({
    "\u2018": "'",
    "\u2019": "'",
    "\u201c": '"',
    "\u201d": '"',
})
_CAPS_WORD_RE = re.compile(r"[^\W\d_]+(?:['\u2019][^\W\d_]+)?")


def _normalize_caps_for_translation(title: str) -> str:
    """Lowercase long (>4 char) ALL-CAPS words while keeping short acronyms (NATO, USA) uppercase."""
    def _repl(match: re.Match[str]) -> str:
        tok = match.group(0)
        if not tok.isupper():
            return tok
        base = re.split(r"['\u2019]", tok, maxsplit=1)[0]
        return tok.lower() if len(base) > 4 else tok

    return _CAPS_WORD_RE.sub(_repl, title or "")


def _is_all_caps(text: str, min_alpha: int) -> bool:
    """Return True when text contains more than min_alpha letters and all are uppercase."""
    alphas = [ch for ch in text if ch.isalpha()]
    return len(alphas) > min_alpha and all(ch.isupper() for ch in alphas)


def _restore_segment_caps(original: str, translated: str) -> str:
    """Restore ALL-CAPS formatting for full titles or matching separator-delimited segments."""
    if not original or not translated:
        return translated
    if _is_all_caps(original, min_alpha=4):
        return translated.upper()

    orig_tokens = _TITLE_SEP_RE.split(original)
    if len(orig_tokens) <= 1:
        return translated

    trans_tokens = _TITLE_SEP_RE.split(translated)
    if len(orig_tokens) != len(trans_tokens):
        return translated

    rebuilt: list[str] = []
    for idx, tok in enumerate(trans_tokens):
        if idx % 2 == 0 and _is_all_caps(orig_tokens[idx], min_alpha=1):
            rebuilt.append(tok.upper())
        else:
            rebuilt.append(tok)
    return "".join(rebuilt)


def _titles_equivalent(a: str, b: str) -> bool:
    """Return True when two titles match after normalizing quotes, whitespace, and case."""
    norm_a = re.sub(r"\s+", " ", (a or "").translate(_QUOTE_TRANSLATION)).strip().casefold()
    norm_b = re.sub(r"\s+", " ", (b or "").translate(_QUOTE_TRANSLATION)).strip().casefold()
    return norm_a == norm_b


_STATE_KEY_TIER2_RATE_LIMITED_AT = "tier2_rate_limited_at"
_COOLDOWN_DURATION = timedelta(hours=24)
_RATE_LIMIT_ERROR_MARKERS = (
    "429",
    "too many requests",
    "rate limit",
    "rate-limit",
    "ratelimit",
    "quota",
    "mymemory warning",
    "available free translations",
    "limit exceeded",
)
_WORD_RE = re.compile(r"[^\W\d_]+(?:['\u2019][^\W\d_]+)?")
_UK_UNIQUE_CHARS = frozenset("єіїґЄІЇҐ")
_RU_UNIQUE_CHARS = frozenset("ыэъёЫЭЪЁ")
_UK_STOP_WORDS = frozenset({
    "що", "як", "це", "та", "але", "для", "про", "при", "від", "до",
    "під", "над", "між", "чи", "або", "бо", "тому", "вже", "ще", "дуже",
    "теж", "також", "коли", "якщо", "щоб", "цього", "його", "її", "їх",
    "наш", "ваш", "свій", "мій", "твій", "буде", "був", "була", "були",
    "бути", "немає", "чому", "хто", "де", "куди", "звідки", "якби",
    "зараз", "тут", "там", "тільки", "лише", "навіть", "майже", "без",
    "через", "після", "перед", "разом", "знову", "тепер", "проти", "сам",
    "сама", "саме", "усе", "все", "всі", "всіх", "новий", "нова", "нове",
    "нові", "огляд", "випуск", "сезон", "серія", "частина", "офіційний",
    "трейлер", "українською", "відео", "фільм", "мультфільм",
})
_RU_STOP_WORDS = frozenset({
    "что", "это", "как", "или", "если", "когда", "почему", "где", "куда",
    "откуда", "очень", "тоже", "также", "уже", "еще", "ещё", "для", "про",
    "при", "от", "под", "между", "через", "после", "перед", "вместе",
    "снова", "теперь", "сейчас", "здесь", "только", "даже", "почти",
    "против", "который", "которая", "которые", "этот", "эта", "эти",
    "этого", "его", "ее", "её", "нет", "был", "была", "были", "быть",
    "будет", "нужно", "можно", "чтобы", "потому", "обзор", "выпуск",
    "серия", "часть", "официальный", "трейлер", "видео", "фильм",
    "самый", "самая", "самое", "всех", "всем", "новый", "новая", "новое",
})
_LATIN_STOP_WORDS: dict[str, frozenset[str]] = {
    "en": frozenset({
        "the", "and", "of", "to", "in", "is", "are", "was", "were", "be",
        "been", "being", "have", "has", "had", "do", "does", "did", "will",
        "would", "could", "should", "can", "may", "might", "must", "shall",
        "with", "for", "from", "that", "this", "these", "those", "what",
        "when", "where", "why", "how", "who", "whom", "which", "your",
        "you", "we", "our", "they", "their", "them", "he", "him", "his",
        "she", "her", "its", "it", "not", "but", "or", "if", "then",
        "than", "about", "into", "over", "after", "before", "under", "between",
        "out", "up", "down", "off", "on", "at", "by", "as", "all", "any",
        "some", "more", "most", "very", "just", "only", "also", "new", "one",
        "official", "trailer", "episode", "ep", "part", "full", "review",
        "video", "music", "live", "ft", "feat", "vs", "my", "me", "without",
        "firing", "single", "shot", "troops", "west", "moves", "digital",
        "circus", "train",
    }),
    "de": frozenset({
        "der", "die", "das", "den", "dem", "des", "ein", "eine", "einer",
        "einem", "einen", "eines", "und", "oder", "aber", "ist", "sind",
        "war", "waren", "nicht", "ich", "du", "er", "sie", "es", "wir",
        "ihr", "mit", "von", "zu", "zum", "zur", "auf", "für", "über",
        "unter", "nach", "bei", "aus", "wie", "was", "wer", "wo", "wann",
        "warum", "wenn", "weil", "dass", "auch", "noch", "schon", "nur",
        "sehr", "mehr", "kann", "wird", "werden", "hat", "haben", "mein",
        "dein", "sein", "unser", "dieser", "diese", "dieses", "hier", "jetzt",
        "folge", "teil", "offizieller", "deutsch",
    }),
    "es": frozenset({
        "el", "la", "los", "las", "un", "una", "unos", "unas", "del",
        "y", "o", "pero", "que", "qué", "de", "en", "por", "para", "con",
        "sin", "sobre", "entre", "hasta", "desde", "como", "cómo", "cuando",
        "cuándo", "donde", "dónde", "quien", "quién", "este", "esta", "estos",
        "estas", "ese", "esa", "esos", "esas", "todo", "todos", "toda",
        "todas", "muy", "más", "mas", "también", "solo", "sólo", "hay",
        "está", "están", "estoy", "somos", "son", "fue", "era", "ser",
        "estar", "tiene", "tienen", "hacer", "puede", "mi", "tu", "su",
        "nuestro", "nuestra", "nos", "te", "se", "lo", "le", "les",
        "porque", "español", "oficial", "capítulo", "episodio", "parte",
    }),
    "pl": frozenset({
        "i", "oraz", "lub", "albo", "ale", "lecz", "że", "żeby", "aby",
        "czy", "nie", "tak", "to", "jest", "są", "był", "była", "było",
        "byli", "być", "będzie", "się", "w", "we", "z", "ze", "na", "do",
        "od", "po", "pod", "nad", "przed", "przez", "dla", "bez", "przy",
        "jak", "jaki", "jaka", "jakie", "co", "kto", "gdzie", "kiedy",
        "dlaczego", "ten", "ta", "te", "tego", "tej", "tych", "tym", "mój",
        "twój", "swój", "nasz", "wasz", "jego", "jej", "ich", "już", "jeszcze",
        "tylko", "bardzo", "też", "także", "może", "wszystko", "wszyscy",
        "nowy", "nowa", "nowe", "odcinek", "część", "oficjalny", "po", "polsku",
    }),
    "pt_br": frozenset({
        "o", "os", "a", "as", "um", "uma", "uns", "umas", "do", "da", "dos",
        "das", "no", "na", "nos", "nas", "e", "ou", "mas", "que", "de",
        "em", "por", "pelo", "pela", "para", "pra", "com", "sem", "sobre",
        "entre", "até", "como", "quando", "onde", "quem", "qual", "este",
        "esta", "esse", "essa", "isso", "isto", "aquele", "aquela", "tudo",
        "todos", "todas", "muito", "mais", "também", "não", "sim", "é",
        "são", "foi", "era", "ser", "estar", "está", "estão", "tem", "têm",
        "ter", "fazer", "pode", "meu", "minha", "seu", "sua", "nosso",
        "nossa", "você", "vocês", "ele", "ela", "eles", "elas", "porque",
        "porquê", "português", "oficial", "episódio", "parte",
    }),
    "tr": frozenset({
        "ve", "veya", "ya", "ama", "fakat", "ancak", "ile", "için", "bir",
        "bu", "şu", "o", "olarak", "gibi", "kadar", "sonra", "önce", "daha",
        "çok", "en", "ne", "kim", "nasıl", "neden", "niçin", "nerede",
        "hangi", "zaman", "var", "yok", "değil", "mi", "mı", "mu", "mü",
        "da", "de", "ki", "ben", "sen", "biz", "siz", "onlar", "benim",
        "senin", "onun", "bizim", "sizin", "hepsi", "her", "tüm", "bütün",
        "sadece", "bile", "şimdi", "burada", "artık", "yeni", "bölüm",
        "resmi", "fragman", "türkçe", "olan", "oldu",
    }),
    "id": frozenset({
        "yang", "dan", "atau", "tapi", "tetapi", "namun", "karena", "dengan",
        "tanpa", "untuk", "buat", "dari", "pada", "di", "ke", "ini", "itu",
        "adalah", "akan", "sudah", "telah", "belum", "sedang", "bisa", "dapat",
        "harus", "tidak", "tak", "bukan", "juga", "hanya", "saja", "lebih",
        "paling", "sangat", "banget", "apa", "siapa", "kapan", "dimana",
        "mengapa", "kenapa", "bagaimana", "cara", "semua", "setiap", "ada",
        "jadi", "lagi", "kita", "kami", "saya", "aku", "kamu", "mereka",
        "dia", "nya", "baru", "episode", "bagian", "resmi", "bahasa",
        "indonesia", "tentang", "saat", "ketika",
    }),
    "other": frozenset({
        "bonjour", "monde", "les", "des", "une", "avec", "pour", "dans",
        "sur", "sont", "vous", "nous", "pas", "est", "cest", "comment",
        "pourquoi", "quoi", "très", "plus", "sans", "sous", "chez",
        "della", "delle", "degli", "sono", "questo", "questa", "questi",
        "perché", "come", "dove", "quando", "molto", "senza", "anche",
        "gli", "nel", "nella", "sul", "sulla", "ciao", "mondo",
    }),
}
_LATIN_EN_CONTRACTIONS_RE = re.compile(
    r"\b(?:[a-z]+(?:'|\u2019)(?:s|re|ve|ll|m|d)|(?:don|doesn|didn|won|wouldn|couldn|shouldn|can|isn|aren|wasn|weren|haven|hasn|hadn)(?:'|\u2019)t)\b",
    re.IGNORECASE,
)


_GT_SHORT_COOLDOWN_SECONDS = 60.0
_gt_cooldown_lock = threading.Lock()
_gt_cooldown_until: float = 0.0


def _is_gt_short_cooldown_active(now: float | None = None) -> bool:
    """Return True when GoogleTranslator is temporarily bypassed due to rate limiting."""
    cur = time.monotonic() if now is None else float(now)
    with _gt_cooldown_lock:
        return cur < _gt_cooldown_until


def _record_gt_short_cooldown(
    duration_s: float = _GT_SHORT_COOLDOWN_SECONDS,
    now: float | None = None,
) -> None:
    """Temporarily bypass GoogleTranslator so fallback providers run without spam."""
    cur = time.monotonic() if now is None else float(now)
    with _gt_cooldown_lock:
        global _gt_cooldown_until
        _gt_cooldown_until = max(_gt_cooldown_until, cur + max(0.0, float(duration_s)))


def reset_gt_short_cooldown() -> None:
    """Clear the temporary GoogleTranslator short cooldown (useful for tests)."""
    with _gt_cooldown_lock:
        global _gt_cooldown_until
        _gt_cooldown_until = 0.0


def _normalize_dt_pair(recorded: datetime, now: datetime | None) -> tuple[datetime, datetime]:
    cur = now if now is not None else datetime.now()
    if recorded.tzinfo is not None and cur.tzinfo is None:
        cur = cur.replace(tzinfo=recorded.tzinfo)
    elif recorded.tzinfo is None and cur.tzinfo is not None:
        recorded = recorded.replace(tzinfo=cur.tzinfo)
    return recorded, cur


def get_state_path() -> Path:
    """Return user-scoped persistent state.json path under LOCALAPPDATA."""
    local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        return (Path(local_appdata) / "YT-Sniper" / "state.json").resolve()
    appdata = os.environ.get("APPDATA")
    if appdata:
        return (Path(appdata) / "YT-Sniper" / "state.json").resolve()
    return (Path.home() / ".yt_sniper" / "state.json").resolve()


def _load_state_dict(path: Path) -> dict:
    try:
        if not path.is_file():
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError, ValueError):
        return {}


def _save_state_dict(path: Path, data: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def get_tier2_cooldown_details(
    state_path: Path | None = None,
    now: datetime | None = None,
) -> tuple[bool, str | None, bool]:
    """Return (is_active, 'HH:MM', expires_today) for the persisted 24-hour Tier 2 cooldown.

    Clears stale (>= 24h) or malformed entries from state.json.
    """
    path = state_path if state_path is not None else get_state_path()
    data = _load_state_dict(path)
    if _STATE_KEY_TIER2_RATE_LIMITED_AT not in data:
        return False, None, False

    raw_ts = data.get(_STATE_KEY_TIER2_RATE_LIMITED_AT)
    if not isinstance(raw_ts, str) or not raw_ts.strip():
        data.pop(_STATE_KEY_TIER2_RATE_LIMITED_AT, None)
        _save_state_dict(path, data)
        return False, None, False

    try:
        recorded = datetime.fromisoformat(raw_ts.strip())
    except ValueError:
        data.pop(_STATE_KEY_TIER2_RATE_LIMITED_AT, None)
        _save_state_dict(path, data)
        return False, None, False

    rec, cur = _normalize_dt_pair(recorded, now)
    if cur - rec >= _COOLDOWN_DURATION:
        data.pop(_STATE_KEY_TIER2_RATE_LIMITED_AT, None)
        _save_state_dict(path, data)
        return False, None, False

    expires_at = rec + _COOLDOWN_DURATION
    expires_today = expires_at.date() <= cur.date()
    return True, rec.strftime("%H:%M"), expires_today


def get_tier2_cooldown_state(
    state_path: Path | None = None,
    now: datetime | None = None,
) -> tuple[bool, str | None]:
    """Return (is_active, 'HH:MM') for the persisted 24-hour Tier 2 cooldown.

    Clears stale (>= 24h) or malformed entries from state.json.
    """
    active, hhmm, _expires_today = get_tier2_cooldown_details(state_path=state_path, now=now)
    return active, hhmm


def format_tier2_cooldown_hint(
    state_path: Path | None = None,
    now: datetime | None = None,
    *,
    fallback_hhmm: str | None = None,
) -> str:
    """Return localized relative-day cooldown hint ('today at HH:MM' / 'tomorrow at HH:MM')."""
    active, hhmm, expires_today = get_tier2_cooldown_details(state_path=state_path, now=now)
    if active and hhmm:
        key = "media.localize_try_today" if expires_today else "media.localize_try_tomorrow"
        return t(key, time=hhmm)
    if fallback_hhmm:
        return t("media.localize_try_tomorrow", time=fallback_hhmm)
    return ""


def record_tier2_rate_limit(
    state_path: Path | None = None,
    now: datetime | None = None,
) -> str:
    """Persist the current local timestamp if no active cooldown exists; return its HH:MM."""
    path = state_path if state_path is not None else get_state_path()
    active, existing_hhmm = get_tier2_cooldown_state(state_path=path, now=now)
    if active and existing_hhmm:
        return existing_hhmm

    ts = now if now is not None else datetime.now()
    data = _load_state_dict(path)
    data[_STATE_KEY_TIER2_RATE_LIMITED_AT] = ts.isoformat(timespec="seconds")
    _save_state_dict(path, data)
    return ts.strftime("%H:%M")


def _is_rate_limit_error(err: Exception | str | None) -> bool:
    if err is None:
        return False
    cls_name = type(err).__name__.lower() if isinstance(err, BaseException) else ""
    if "toomanyrequests" in cls_name or "ratelimit" in cls_name:
        return True
    msg = str(err).lower()
    return any(marker in msg for marker in _RATE_LIMIT_ERROR_MARKERS)


def is_title_in_locale(title: str, target_locale: str) -> bool:
    """Zero-dependency heuristic returning True if title already matches target_locale."""
    text = (title or "").strip()
    if not text:
        return False

    raw_loc = (target_locale or "en").strip().lower().replace("-", "_")
    target = "pt_br" if raw_loc in ("pt_br", "pt") else (raw_loc.split("_")[0] or "en")

    cyrillic = 0
    devanagari = 0
    latin = 0
    total_alpha = 0
    for ch in text:
        if not ch.isalpha():
            continue
        total_alpha += 1
        code = ord(ch)
        if 0x0400 <= code <= 0x04FF:
            cyrillic += 1
        elif 0x0900 <= code <= 0x097F:
            devanagari += 1
        elif code <= 0x024F or 0x1E00 <= code <= 0x1EFF:
            latin += 1

    if total_alpha < 2:
        return False

    if target == "hi":
        return devanagari >= 2 and (devanagari / total_alpha) >= 0.35

    if target == "uk":
        if cyrillic < 2 or (cyrillic / total_alpha) < 0.35:
            return False
        uk_chars = sum(1 for ch in text if ch in _UK_UNIQUE_CHARS)
        ru_chars = sum(1 for ch in text if ch in _RU_UNIQUE_CHARS)
        words = [w.casefold() for w in _WORD_RE.findall(text)]
        uk_words = sum(1 for w in words if w in _UK_STOP_WORDS)
        ru_words = sum(1 for w in words if w in _RU_STOP_WORDS)
        if ru_chars > 0 and uk_chars == 0:
            return False
        if ru_words > uk_words and uk_chars == 0:
            return False
        return True

    if target not in _LATIN_STOP_WORDS or target == "other":
        return False

    if latin < 2 or (latin / total_alpha) < 0.60:
        return False

    scores: dict[str, float] = {k: 0.0 for k in _LATIN_STOP_WORDS}

    # Distinctive diacritics / characters
    if "ß" in text:
        scores["de"] += 3.0
    if any(ch in text for ch in "äöüÄÖÜ"):
        scores["de"] += 1.5
    if any(ch in text for ch in "ñÑ¿¡"):
        scores["es"] += 3.0
    if any(ch in text for ch in "áéíóúÁÉÍÓÚ"):
        scores["es"] += 0.6
    if any(ch in text for ch in "łąęśćźżńŁĄĘŚĆŹŻŃ"):
        scores["pl"] += 3.0
    if any(ch in text for ch in "ãõÃÕ"):
        scores["pt_br"] += 3.0
    if any(ch in text for ch in "çÇêÊôÔàÀ"):
        scores["pt_br"] += 1.0
    if any(ch in text for ch in "ğşışİ"):
        scores["tr"] += 3.0
    if any(ch in text for ch in "ĞŞİ"):
        scores["tr"] += 3.0
    if any(ch in text for ch in "çÇöÖüÜ"):
        scores["tr"] += 0.8

    # Contractions strongly indicate English
    if _LATIN_EN_CONTRACTIONS_RE.search(text):
        scores["en"] += 2.0

    # Stop-word matches
    words = [w.casefold() for w in _WORD_RE.findall(text)]
    for w in words:
        base_w = re.split(r"['\u2019]", w, maxsplit=1)[0]
        for lang_key, stop_set in _LATIN_STOP_WORDS.items():
            if w in stop_set or (len(base_w) >= 2 and base_w in stop_set):
                scores[lang_key] += 1.0

    target_score = scores[target]
    best_other = max(val for k, val in scores.items() if k != target)
    return target_score >= 1.0 and target_score > best_other


@dataclass(frozen=True)
class LocalizedMetadataResult:
    title: str
    thumbnail_url: str | None
    tier_used: str = "original"  # "tier1" | "tier2" | "original"
    rate_limited_until: str | None = None


class Tier1CacheStatus:
    HIT = "hit"
    MISS = "miss"
    NOT_FETCHED = "not_fetched"


@dataclass(frozen=True)
class Tier1CacheEntry:
    status: str  # Tier1CacheStatus.HIT | Tier1CacheStatus.MISS
    title: str | None = None
    thumbnail_url: str | None = None


class Tier1PrefetchCache:
    """Thread-safe 3-state (HIT / MISS / NOT_FETCHED) Tier 1 cache with in-flight deduplication."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: dict[tuple[str, str], Tier1CacheEntry] = {}
        self._inflight: dict[tuple[str, str], threading.Event] = {}

    @staticmethod
    def make_key(url: str, target_lang: str) -> tuple[str, str]:
        vid = extract_youtube_video_id(url)
        norm_url = vid if vid else (url or "").strip()
        norm_lang = (target_lang or "en").strip().lower()
        return (norm_url, norm_lang)

    def get(self, url: str, target_lang: str) -> Tier1CacheEntry | None:
        key = self.make_key(url, target_lang)
        with self._lock:
            return self._entries.get(key)

    def get_status(self, url: str, target_lang: str) -> str:
        entry = self.get(url, target_lang)
        if entry is None:
            return Tier1CacheStatus.NOT_FETCHED
        return entry.status

    def is_inflight(self, url: str, target_lang: str) -> bool:
        key = self.make_key(url, target_lang)
        with self._lock:
            return key in self._inflight

    def put_hit(
        self,
        url: str,
        target_lang: str,
        title: str,
        thumbnail_url: str | None = None,
    ) -> Tier1CacheEntry:
        entry = Tier1CacheEntry(
            status=Tier1CacheStatus.HIT,
            title=title,
            thumbnail_url=thumbnail_url,
        )
        key = self.make_key(url, target_lang)
        with self._lock:
            self._entries[key] = entry
        return entry

    def put_miss(self, url: str, target_lang: str) -> Tier1CacheEntry:
        entry = Tier1CacheEntry(status=Tier1CacheStatus.MISS)
        key = self.make_key(url, target_lang)
        with self._lock:
            self._entries[key] = entry
        return entry

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def get_or_fetch(
        self,
        url: str,
        target_lang: str,
        original_title: str = "",
        *,
        fetcher: Callable[[str, str, str], tuple[str | None, str | None]] | None = None,
        cookies_path: Path | None = None,
        timeout: float = 6.0,
        on_log: Callable[[str], None] | None = None,
    ) -> Tier1CacheEntry:
        if not url:
            return Tier1CacheEntry(status=Tier1CacheStatus.MISS)
        key = self.make_key(url, target_lang)
        while True:
            wait_ev: threading.Event | None = None
            with self._lock:
                cached = self._entries.get(key)
                if cached is not None:
                    return cached
                existing_ev = self._inflight.get(key)
                if existing_ev is not None:
                    wait_ev = existing_ev
                else:
                    my_ev = threading.Event()
                    self._inflight[key] = my_ev
            if wait_ev is not None:
                wait_ev.wait(timeout=max(1.0, float(timeout) + 2.0))
                with self._lock:
                    cached = self._entries.get(key)
                    if cached is not None:
                        return cached
                    if key in self._inflight:
                        return Tier1CacheEntry(status=Tier1CacheStatus.MISS)
                continue
            break

        try:
            raised = False
            t1_title: str | None = None
            t1_thumb: str | None = None
            t1_source: str | None = None
            used_cookies = False
            try:
                if fetcher is not None:
                    t1_title, t1_thumb = fetcher(url, target_lang, original_title)
                else:
                    active_cookies = (
                        cookies_path
                        if (cookies_path is not None and cookies_path.is_file())
                        else None
                    )
                    t1_title, t1_thumb, t1_source, used_cookies = (
                        _fetch_localized_meta_tier1_with_source(
                            url,
                            target_lang,
                            cookies_path=active_cookies,
                            original_title=original_title,
                            timeout=timeout,
                            on_log=on_log,
                        )
                    )
            except Exception:
                raised = True

            if raised:
                return Tier1CacheEntry(status=Tier1CacheStatus.MISS)

            if t1_title and (not original_title or not _titles_equivalent(t1_title, original_title)):
                if fetcher is None and on_log is not None:
                    src_label = f", {t1_source}" if t1_source else ""
                    cookies_tag = "cookies=yes" if used_cookies else "cookies=no"
                    on_log(
                        f'[localize] Tier 1 ({target_lang}{src_label}): "{t1_title}" ({cookies_tag})'
                    )
                entry = Tier1CacheEntry(
                    status=Tier1CacheStatus.HIT,
                    title=t1_title,
                    thumbnail_url=t1_thumb,
                )
            else:
                entry = Tier1CacheEntry(status=Tier1CacheStatus.MISS)
            with self._lock:
                self._entries[key] = entry
            return entry
        finally:
            with self._lock:
                ev = self._inflight.pop(key, None)
                if ev is not None:
                    ev.set()

    def prefetch_batch(
        self,
        items: Sequence[tuple[str, str]],
        target_lang: str,
        *,
        max_items: int = 50,
        max_workers: int = 6,
        cancel_event: threading.Event | None = None,
        fetcher: Callable[[str, str, str], tuple[str | None, str | None]] | None = None,
        cookies_path: Path | None = None,
        timeout: float = 6.0,
        on_log: Callable[[str], None] | None = None,
    ) -> int:
        if cancel_event is not None and cancel_event.is_set():
            return 0
        pending: list[tuple[str, str]] = []
        seen_keys: set[tuple[str, str]] = set()
        for url, orig_title in items[:max_items]:
            clean_url = (url or "").strip()
            if not clean_url:
                continue
            if orig_title and is_title_in_locale(orig_title, target_lang):
                continue
            key = self.make_key(clean_url, target_lang)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            if self.get(clean_url, target_lang) is not None:
                continue
            pending.append((clean_url, orig_title or ""))
        if not pending:
            return 0

        worker_count = max(1, min(int(max_workers), len(pending)))
        completed = 0

        def _task(task_url: str, task_title: str) -> bool:
            if cancel_event is not None and cancel_event.is_set():
                return False
            self.get_or_fetch(
                task_url,
                target_lang,
                task_title,
                fetcher=fetcher,
                cookies_path=cookies_path,
                timeout=timeout,
                on_log=on_log,
            )
            return True

        executor = ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix="tier1-batch")
        futures: set[Future[bool]] = set()
        cancelled = False
        try:
            for task_url, task_title in pending:
                if cancel_event is not None and cancel_event.is_set():
                    cancelled = True
                    break
                futures.add(executor.submit(_task, task_url, task_title))

            remaining = futures
            while remaining:
                if cancel_event is not None and cancel_event.is_set():
                    cancelled = True
                    break
                done, remaining = wait_futures(remaining, timeout=0.05, return_when=FIRST_COMPLETED)
                for fut in done:
                    try:
                        if fut.result():
                            completed += 1
                    except Exception:
                        pass
        finally:
            if cancelled:
                executor.shutdown(wait=False, cancel_futures=True)
            else:
                executor.shutdown(wait=True, cancel_futures=False)
        return completed


def to_http_accept_language(ui_lang: str) -> str:
    raw = (ui_lang or "en").strip()
    key = raw.lower().replace("-", "_")
    if key in _HTTP_ACCEPT_LANG:
        return _HTTP_ACCEPT_LANG[key]
    base = key.split("_")[0] or "en"
    return f"{base},en;q=0.5" if base != "en" else "en-US,en;q=0.9"


def to_translator_target(ui_lang: str) -> str:
    raw = (ui_lang or "en").strip()
    key = raw.lower().replace("-", "_")
    if key in _TRANSLATOR_TARGET_LANG:
        return _TRANSLATOR_TARGET_LANG[key]
    return key.split("_")[0] or "en"


def to_mymemory_locale(ui_lang: str) -> str:
    raw = (ui_lang or "en").strip()
    key = raw.lower().replace("-", "_")
    if key in _MYMEMORY_LANG_MAP:
        return _MYMEMORY_LANG_MAP[key]
    base = key.split("_")[0]
    if base in _MYMEMORY_LANG_MAP:
        return _MYMEMORY_LANG_MAP[base]
    return raw


def extract_youtube_video_id(url: str) -> str | None:
    """Extract a YouTube video ID from youtu.be, watch, shorts, embed, live, or /v/ URLs."""
    raw = (url or "").strip()
    if not raw:
        return None
    try:
        parsed = urlparse(raw)
    except ValueError:
        return None
    host = (parsed.hostname or "").lower()
    path_parts = [p for p in (parsed.path or "").split("/") if p]
    candidate: str | None = None
    if host in ("youtu.be", "www.youtu.be"):
        candidate = path_parts[0] if path_parts else None
    elif host == "youtube.com" or host.endswith(".youtube.com"):
        if path_parts and path_parts[0] == "watch":
            qs = parse_qs(parsed.query)
            vals = qs.get("v")
            candidate = vals[0] if vals else None
        elif len(path_parts) >= 2 and path_parts[0] in ("shorts", "embed", "live", "v"):
            candidate = path_parts[1]
    if candidate and _YT_VIDEO_ID_RE.match(candidate):
        return candidate
    return None


def build_tier1_watch_url(url: str, target_lang: str) -> str:
    """Return canonical YouTube watch URL with hl=<locale> for Tier 1 HTML fetches."""
    hl = to_translator_target(target_lang)
    video_id = extract_youtube_video_id(url)
    if video_id:
        return f"https://www.youtube.com/watch?v={video_id}&hl={hl}"
    raw = (url or "").strip()
    if not raw or re.search(r"(?:[?&])hl=", raw, re.IGNORECASE):
        return raw
    sep = "&" if "?" in raw else "?"
    return f"{raw}{sep}hl={hl}"


def _guess_mymemory_source(text: str, mm_target: str) -> str:
    """Choose an explicit MyMemory source locale because MyMemory rejects 'auto'."""
    script_checks = (
        ("\u0400", "\u04ff", "uk-UA"),
        ("\u0900", "\u097f", "hi-IN"),
        ("\u3040", "\u30ff", "ja-JP"),
        ("\uac00", "\ud7af", "ko-KR"),
        ("\u4e00", "\u9fff", "zh-CN"),
    )
    for start, end, lang in script_checks:
        if any(start <= ch <= end for ch in text):
            if lang != mm_target:
                return lang
            break
    return "en-US" if mm_target != "en-US" else "auto"


def _is_mymemory_error_text(text: str) -> bool:
    upper = text.upper()
    return any(marker in upper for marker in _MYMEMORY_ERROR_MARKERS)


def load_netscape_cookies(cookies_path: Path) -> RequestsCookieJar:
    """Parse a Netscape-format cookies.txt file into a RequestsCookieJar."""
    jar = RequestsCookieJar()
    try:
        text = cookies_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return jar

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_"):]
        elif line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 7:
            continue
        domain, _flag, path, secure_str, _expires, name, value = parts[:7]
        if not name:
            continue
        jar.set(
            name,
            value,
            domain=domain,
            path=path or "/",
            secure=secure_str.upper() == "TRUE",
        )
    return jar


def _extract_primary_renderer_title(primary: dict) -> str | None:
    title_obj = primary.get("title")
    if not isinstance(title_obj, dict):
        return None
    candidate = ""
    runs = title_obj.get("runs")
    if isinstance(runs, list):
        parts = [
            r.get("text", "")
            for r in runs
            if isinstance(r, dict) and isinstance(r.get("text"), str)
        ]
        candidate = "".join(parts).strip()
    if not candidate:
        simple = title_obj.get("simpleText")
        if isinstance(simple, str):
            candidate = simple.strip()
    if candidate and candidate.lower() not in _GENERIC_TITLES:
        return candidate
    return None


def _find_primary_info_title(node: object) -> str | None:
    if isinstance(node, dict):
        primary = node.get("videoPrimaryInfoRenderer")
        if isinstance(primary, dict):
            found = _extract_primary_renderer_title(primary)
            if found:
                return found
        for key, value in node.items():
            if key in _YT_IGNORED_DATA_KEYS:
                continue
            found = _find_primary_info_title(value)
            if found:
                return found
    elif isinstance(node, list):
        for item in node:
            found = _find_primary_info_title(item)
            if found:
                return found
    return None


def _extract_yt_initial_data_title_with_diag(html_text: str) -> tuple[str | None, str]:
    decoder = json.JSONDecoder()
    found_var = False
    parsed_ok = False
    json_len = 0
    for m in _YT_INITIAL_DATA_RE.finditer(html_text):
        found_var = True
        start = m.start(1)
        try:
            obj, end = decoder.raw_decode(html_text, start)
        except (json.JSONDecodeError, ValueError):
            continue
        parsed_ok = True
        json_len = max(json_len, end - start)
        if not isinstance(obj, dict):
            continue
        found = _find_primary_info_title(obj)
        if found:
            return found, f"ytInitialData=parsed(len={json_len})"

    # Targeted regex fallback if ytInitialData JSON failed to parse or missed videoPrimaryInfoRenderer
    for pat in (_YT_PRIMARY_INFO_RUNS_RE, _YT_PRIMARY_INFO_SIMPLE_RE):
        m = pat.search(html_text)
        if not m:
            continue
        try:
            candidate = str(json.loads(f'"{m.group(1)}"')).strip()
        except (json.JSONDecodeError, ValueError):
            continue
        if candidate and candidate.lower() not in _GENERIC_TITLES:
            return candidate, "ytInitialData=regex_fallback"

    if not found_var:
        return None, "ytInitialData=missing"
    if not parsed_ok:
        return None, "ytInitialData=parse_failed, videoPrimaryInfoRenderer=missing"
    return None, f"ytInitialData=parsed(len={json_len}), videoPrimaryInfoRenderer=missing"


def _extract_yt_initial_data_title(html_text: str) -> str | None:
    title, _diag = _extract_yt_initial_data_title_with_diag(html_text)
    return title


def _extract_player_response_title(html_text: str) -> str | None:
    decoder = json.JSONDecoder()
    for m in _YT_PLAYER_RESPONSE_RE.finditer(html_text):
        try:
            obj, _end = decoder.raw_decode(html_text, m.start(1))
        except (json.JSONDecodeError, ValueError):
            continue
        if not isinstance(obj, dict):
            continue
        video_details = obj.get("videoDetails")
        if not isinstance(video_details, dict):
            continue
        raw_title = video_details.get("title")
        if isinstance(raw_title, str):
            candidate = raw_title.strip()
            if candidate and candidate.lower() not in _GENERIC_TITLES:
                return candidate
    return None


def _extract_og_title(html_text: str) -> str | None:
    for pat in _OG_TITLE_PATTERNS:
        m = pat.search(html_text)
        if m:
            candidate = html.unescape(m.group(1)).strip()
            if candidate and candidate.lower() not in _GENERIC_TITLES:
                return candidate
    return None


def _extract_html_title(html_text: str) -> str | None:
    m_tag = _TITLE_TAG_RE.search(html_text)
    if m_tag:
        raw_title = html.unescape(re.sub(r"\s+", " ", m_tag.group(1))).strip()
        stripped = _YT_TITLE_SUFFIX_RE.sub("", raw_title).strip()
        if stripped and stripped.lower() not in _GENERIC_TITLES:
            return stripped
    return None


def _extract_og_image(html_text: str) -> str | None:
    for pat in _OG_IMAGE_PATTERNS:
        m = pat.search(html_text)
        if m:
            candidate_url = html.unescape(m.group(1)).strip()
            if candidate_url.lower().startswith(("http://", "https://")):
                return candidate_url
    return None


def _extract_tier1_candidates_with_diag(
    html_text: str,
) -> tuple[list[tuple[str, str]], str | None, str | None, str]:
    if not html_text:
        return [], None, None, "ytInitialData=empty_html"

    yt_data_title, yt_data_diag = _extract_yt_initial_data_title_with_diag(html_text)
    candidates: list[tuple[str, str]] = []
    if yt_data_title:
        candidates.append(("ytInitialData", yt_data_title))
    for source_name, extractor in (
        ("ytInitialPlayerResponse", _extract_player_response_title),
        ("og:title", _extract_og_title),
        ("<title>", _extract_html_title),
    ):
        found = extractor(html_text)
        if found:
            candidates.append((source_name, found))

    return candidates, _extract_og_image(html_text), yt_data_title, yt_data_diag


def extract_tier1_candidates(html_text: str) -> tuple[list[tuple[str, str]], str | None]:
    """Extract ordered Tier 1 (source, title) candidates and og:image URL from YouTube HTML."""
    candidates, thumb_url, _yt_data_title, _yt_data_diag = _extract_tier1_candidates_with_diag(html_text)
    return candidates, thumb_url


def extract_og_metadata(html_text: str) -> tuple[str | None, str | None]:
    """Extract localized title and og:image URL from a YouTube HTML page."""
    candidates, thumb_url = extract_tier1_candidates(html_text)
    title = candidates[0][1] if candidates else None
    return title, thumb_url


_TIER1_GATE_MARKERS = (
    "consent.youtube.com",
    "before you continue to youtube",
    '"status":"login_required"',
    "sign in to confirm your age",
)


def _should_retry_tier1_with_cookies(
    status: int,
    html_text: str,
    candidates: list[tuple[str, str]],
    yt_data_diag: str,
) -> bool:
    if status >= 400:
        return True
    lower_html = (html_text or "").lower()
    if any(marker in lower_html for marker in _TIER1_GATE_MARKERS):
        return True
    if not candidates and (
        "ytInitialData=missing" in yt_data_diag
        or "ytInitialData=empty_html" in yt_data_diag
    ):
        return True
    return False


def _fetch_localized_meta_tier1_with_source(
    url: str,
    target_lang: str,
    cookies_path: Path | None = None,
    original_title: str = "",
    timeout: float = 6.0,
    on_log: Callable[[str], None] | None = None,
) -> tuple[str | None, str | None, str | None, bool]:
    """Tier 1: fetch localized title / og:image from YouTube without cookies first.

    Only retries with cookies_path if the cookie-less fetch fails with an HTTP error
    or hits a consent/age/login gate or missing ytInitialData page.
    """
    if not url:
        return None, None, None, False
    headers = {
        "Accept-Language": to_http_accept_language(target_lang),
        "User-Agent": _BROWSER_USER_AGENT,
    }
    fetch_url = build_tier1_watch_url(url, target_lang)
    has_cookies = cookies_path is not None and cookies_path.is_file()
    attempts = (False, True) if has_cookies else (False,)

    last_thumb: str | None = None
    for idx, use_cookies in enumerate(attempts):
        cookies_tag = "cookies=yes" if use_cookies else "cookies=no"
        req_kwargs: dict = {
            "headers": headers,
            "timeout": timeout,
        }
        if use_cookies and cookies_path is not None:
            req_kwargs["cookies"] = load_netscape_cookies(cookies_path)
        can_retry_with_cookies = (not use_cookies) and (idx + 1 < len(attempts))
        try:
            resp = requests.get(fetch_url, **req_kwargs)
            status = getattr(resp, "status_code", 200)
            html_text = getattr(resp, "text", "") or ""
            if status >= 400:
                if can_retry_with_cookies:
                    if on_log is not None:
                        on_log(
                            f"[localize] Tier 1 ({target_lang}, {cookies_tag}): "
                            f"HTTP {status} — retrying with cookies"
                        )
                    continue
                if on_log is not None:
                    on_log(
                        f"[localize] Tier 1 ({target_lang}, {cookies_tag}): "
                        f"HTTP {status} — falling back to Tier 2"
                    )
                return None, None, None, use_cookies

            candidates, t1_thumb, yt_data_title, yt_data_diag = _extract_tier1_candidates_with_diag(html_text)
            if t1_thumb:
                last_thumb = t1_thumb

            if can_retry_with_cookies and _should_retry_tier1_with_cookies(
                status, html_text, candidates, yt_data_diag
            ):
                if on_log is not None:
                    on_log(
                        f"[localize] Tier 1 ({target_lang}, {cookies_tag}): "
                        f"gate/missing data ({yt_data_diag}) — retrying with cookies"
                    )
                continue

            if not candidates:
                if on_log is not None:
                    on_log(
                        f"[localize] Tier 1 ({target_lang}, {cookies_tag}): "
                        f"no localized title ({yt_data_diag}) — falling back to Tier 2"
                    )
                return None, last_thumb, None, use_cookies

            for source_name, cand_title in candidates:
                if not original_title or not _titles_equivalent(cand_title, original_title):
                    return cand_title, t1_thumb or last_thumb, source_name, use_cookies

            if on_log is not None:
                sources_checked = ", ".join(name for name, _title in candidates)
                if yt_data_title:
                    diag_detail = (
                        f'{yt_data_diag}, videoPrimaryInfoRenderer=unchanged: "{yt_data_title}"'
                    )
                else:
                    diag_detail = yt_data_diag
                on_log(
                    f"[localize] Tier 1 ({target_lang}, {cookies_tag}): "
                    f"returned unchanged title ({sources_checked}; {diag_detail}) — falling back to Tier 2"
                )
            return None, t1_thumb or last_thumb, None, use_cookies
        except Exception as e:
            if on_log is not None:
                on_log(
                    f"[localize] Tier 1 ({target_lang}, {cookies_tag}): "
                    f"request failed ({e}) — falling back to Tier 2"
                )
            return None, None, None, use_cookies

    return None, last_thumb, None, False


def fetch_localized_meta_tier1(
    url: str,
    target_lang: str,
    cookies_path: Path | None = None,
    timeout: float = 6.0,
    on_log: Callable[[str], None] | None = None,
    original_title: str = "",
) -> tuple[str | None, str | None]:
    """Tier 1: fetch localized title / og:image from YouTube (cookie-less first, cookies fallback)."""
    t1_title, t1_thumb, _t1_source, _used_cookies = _fetch_localized_meta_tier1_with_source(
        url,
        target_lang,
        cookies_path=cookies_path,
        original_title=original_title,
        timeout=timeout,
        on_log=on_log,
    )
    return t1_title, t1_thumb


def _translate_via_google_gtx(text: str, target: str, timeout: float = 6.0) -> str | None:
    """Translate text via Google's public gtx JSON endpoint as fallback for /m 429s."""
    resp = requests.get(
        "https://translate.googleapis.com/translate_a/single",
        params={
            "client": "gtx",
            "sl": "auto",
            "tl": target,
            "dt": "t",
            "q": text,
        },
        headers={"User-Agent": _BROWSER_USER_AGENT},
        timeout=timeout,
    )
    status = getattr(resp, "status_code", 200)
    if status >= 400:
        if status == 429:
            raise RuntimeError("HTTP 429 Too Many Requests from Google gtx")
        raise RuntimeError(f"HTTP {status} from Google gtx")
    data = resp.json()
    if not (isinstance(data, list) and data and isinstance(data[0], list)):
        return None
    parts = [
        str(seg[0])
        for seg in data[0]
        if isinstance(seg, (list, tuple)) and seg and seg[0]
    ]
    joined = "".join(parts).strip()
    return joined or None


def _format_vid_tag(video_id: str, entry_index: int | None = None) -> str:
    vid = (video_id or "").strip() or "video"
    if entry_index is not None and entry_index > 0:
        return f"[#{entry_index}] {vid}"
    return vid


def format_translation_summary(
    *,
    tier1_indices: Sequence[int] = (),
    clean_indices: Sequence[int] = (),
    fallback_indices: Sequence[int] = (),
    failed_indices: Sequence[int] = (),
    skipped_indices: Sequence[int] = (),
) -> str:
    """Format a concise per-batch [translate] summary report."""
    def _fmt(nums: Sequence[int]) -> str:
        if not nums:
            return "0"
        return f"{len(nums)} ({', '.join(f'#{n}' for n in nums)})"

    parts = [
        f"Tier 1: {_fmt(tier1_indices)}",
        f"Tier 2/3 clean: {_fmt(clean_indices)}",
        f"Fallback: {_fmt(fallback_indices)}",
        f"Failed: {_fmt(failed_indices)}",
    ]
    if skipped_indices:
        parts.append(f"Skipped/cancelled: {len(skipped_indices)}")
    return "[translate] Summary: " + " | ".join(parts)


def translate_title_tier2(
    title: str,
    target_lang: str,
    on_log: Callable[[str], None] | None = None,
    timeout: float = 6.0,
    *,
    video_id: str | None = None,
    entry_index: int | None = None,
    cancel_event: threading.Event | None = None,
    tier_out: list[str] | None = None,
) -> str | None:
    """Translate video title using Tier 2 (deep-translator / gtx) and Tier 3 (MyMemory) fallbacks."""
    clean = (title or "").strip()
    if not clean:
        return None
    if cancel_event is not None and cancel_event.is_set():
        return None
    vid = _format_vid_tag(video_id or "video", entry_index)

    cooldown_active, cooldown_time = get_tier2_cooldown_state()
    if cooldown_active:
        if on_log is not None:
            on_log(
                f"[translate] Failed (deep-translator): {vid} -> "
                f"cooldown active until tomorrow at {cooldown_time}"
            )
        return None

    target = to_translator_target(target_lang)
    query = _normalize_caps_for_translation(clean)
    gt_err: Exception | None = None

    if _is_gt_short_cooldown_active():
        gt_err = RuntimeError("deep-translator short cooldown active")
    else:
        try:
            from deep_translator import GoogleTranslator
        except Exception as e:
            if on_log is not None:
                on_log(f"[translate] Failed (deep-translator): {vid} -> {e}")
            return None

        if cancel_event is not None and cancel_event.is_set():
            return None
        try:
            translated = GoogleTranslator(
                source="auto",
                target=target,
            ).translate(query)
            result = (translated or "").strip()
            if result:
                result = _restore_segment_caps(clean, result)
                if tier_out is not None:
                    tier_out.append("tier2")
                if on_log is not None:
                    on_log(f"[translate] Tier 2 (deep-translator): {vid} -> {result}")
                return result
            gt_err = RuntimeError("empty translation")
        except Exception as e:
            gt_err = e

        if _is_rate_limit_error(gt_err):
            _record_gt_short_cooldown()
            if on_log is not None:
                on_log(
                    f"[translate] Failed (deep-translator): {vid} -> {gt_err} "
                    f"(skipping for {int(_GT_SHORT_COOLDOWN_SECONDS)}s)"
                )
        elif on_log is not None:
            on_log(f"[translate] Failed (deep-translator): {vid} -> {gt_err}")

    if cancel_event is not None and cancel_event.is_set():
        return None

    gtx_err: Exception | None = None
    try:
        gtx_result = _translate_via_google_gtx(query, target, timeout=timeout)
    except Exception as e:
        gtx_result = None
        gtx_err = e

    if gtx_result and not _titles_equivalent(gtx_result, clean):
        gtx_result = _restore_segment_caps(clean, gtx_result)
        if tier_out is not None:
            tier_out.append("tier2_fallback")
        if on_log is not None:
            on_log(f"[translate] Tier 2 (deep-translator/gtx): {vid} -> {gtx_result}")
        return gtx_result
    if gtx_result and gtx_err is None:
        gtx_err = RuntimeError("unchanged translation")

    if cancel_event is not None and cancel_event.is_set():
        return None

    mm_err: Exception | None = None
    try:
        from deep_translator import MyMemoryTranslator

        mm_target = to_mymemory_locale(target_lang)
        mm_source = _guess_mymemory_source(clean, mm_target)
        mm_raw = MyMemoryTranslator(source=mm_source, target=mm_target).translate(query)
        mm_result = (mm_raw or "").strip()
        if (
            mm_result
            and not _is_mymemory_error_text(mm_result)
            and not _titles_equivalent(mm_result, clean)
        ):
            mm_result = _restore_segment_caps(clean, mm_result)
            if tier_out is not None:
                tier_out.append("tier3_fallback")
            if on_log is not None:
                on_log(f"[translate] Tier 3 (MyMemory): {vid} -> {mm_result}")
            return mm_result
        if not mm_result:
            mm_err = RuntimeError("empty translation")
        elif _is_mymemory_error_text(mm_result):
            mm_err = RuntimeError(mm_result)
        else:
            mm_err = RuntimeError("unchanged translation")
    except Exception as e:
        mm_err = e

    # Only record the 24h persisted cooldown when MyMemory itself reports HTTP 429 / quota exhaustion.
    # Unchanged or empty translations from MyMemory are normal misses, not rate limits.
    if _is_rate_limit_error(mm_err):
        hhmm = record_tier2_rate_limit()
        if on_log is not None:
            on_log(f"[translate] Failed (MyMemory): {vid} -> {mm_err}")
            on_log(
                f"[translate] Rate limit recorded; "
                f"cooldown active until tomorrow at {hhmm}"
            )
        return None

    if on_log is not None:
        on_log(f"[translate] Failed (MyMemory): {vid} -> {mm_err}")
    return None


def localize_video_metadata(
    url: str,
    original_title: str,
    original_thumbnail_url: str | None,
    target_lang: str,
    cookies_path: Path | None = None,
    on_log: Callable[[str], None] | None = None,
    timeout: float = 6.0,
    *,
    tier1_cache: Tier1PrefetchCache | None = None,
    skip_tier1: bool = False,
    cancel_event: threading.Event | None = None,
    entry_index: int | None = None,
) -> LocalizedMetadataResult:
    """Resolve localized title (and optional Tier 1 thumbnail) using Tier 1 then Tier 2/3."""
    if cancel_event is not None and cancel_event.is_set():
        return LocalizedMetadataResult(
            title=original_title,
            thumbnail_url=original_thumbnail_url,
            tier_used="original",
        )
    raw_vid = extract_youtube_video_id(url) or "video"
    vid_tag = _format_vid_tag(raw_vid, entry_index)
    if not skip_tier1 and url:
        active_cookies = cookies_path if (cookies_path is not None and cookies_path.is_file()) else None
        if tier1_cache is not None:
            t1_entry = tier1_cache.get_or_fetch(
                url,
                target_lang,
                original_title,
                cookies_path=active_cookies,
                timeout=timeout,
                on_log=on_log,
            )
            if (
                t1_entry.status == Tier1CacheStatus.HIT
                and t1_entry.title
                and not _titles_equivalent(t1_entry.title, original_title)
            ):
                if on_log is not None:
                    on_log(f"[translate] Tier 1 (yt-dlp): {vid_tag} -> {t1_entry.title}")
                return LocalizedMetadataResult(
                    title=t1_entry.title,
                    thumbnail_url=t1_entry.thumbnail_url or original_thumbnail_url,
                    tier_used="tier1",
                )
        else:
            t1_title, t1_thumb, _t1_source, _used_cookies = _fetch_localized_meta_tier1_with_source(
                url,
                target_lang,
                cookies_path=active_cookies,
                original_title=original_title,
                timeout=timeout,
                on_log=on_log,
            )
            if t1_title and not _titles_equivalent(t1_title, original_title):
                if on_log is not None:
                    on_log(f"[translate] Tier 1 (yt-dlp): {vid_tag} -> {t1_title}")
                return LocalizedMetadataResult(
                    title=t1_title,
                    thumbnail_url=t1_thumb or original_thumbnail_url,
                    tier_used="tier1",
                )

    if cancel_event is not None and cancel_event.is_set():
        return LocalizedMetadataResult(
            title=original_title,
            thumbnail_url=original_thumbnail_url,
            tier_used="original",
        )

    tier_out: list[str] = []
    t2_title = translate_title_tier2(
        original_title,
        target_lang,
        on_log=on_log,
        timeout=timeout,
        video_id=raw_vid,
        entry_index=entry_index,
        cancel_event=cancel_event,
        tier_out=tier_out,
    )
    if t2_title:
        return LocalizedMetadataResult(
            title=t2_title,
            thumbnail_url=original_thumbnail_url,
            tier_used=tier_out[0] if tier_out else "tier2",
        )

    cooldown_active, cooldown_time = get_tier2_cooldown_state()
    return LocalizedMetadataResult(
        title=original_title,
        thumbnail_url=original_thumbnail_url,
        tier_used="original",
        rate_limited_until=cooldown_time if cooldown_active else None,
    )
