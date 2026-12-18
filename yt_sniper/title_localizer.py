from __future__ import annotations

import html
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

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
_GENERIC_TITLES = {"youtube", "before you continue to youtube"}

_HTTP_ACCEPT_LANG = {
    "pt_br": "pt-BR,pt;q=0.9,en;q=0.5",
}
_TRANSLATOR_TARGET_LANG = {
    "pt_br": "pt",
    "zh_cn": "zh-CN",
    "zh_tw": "zh-TW",
}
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


def _titles_equivalent(a: str, b: str) -> bool:
    """Return True when two titles match after normalizing quotes, whitespace, and case."""
    norm_a = re.sub(r"\s+", " ", (a or "").translate(_QUOTE_TRANSLATION)).strip().casefold()
    norm_b = re.sub(r"\s+", " ", (b or "").translate(_QUOTE_TRANSLATION)).strip().casefold()
    return norm_a == norm_b


@dataclass(frozen=True)
class LocalizedMetadataResult:
    title: str
    thumbnail_url: str | None
    tier_used: str = "original"  # "tier1" | "tier2" | "original"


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


def extract_og_metadata(html_text: str) -> tuple[str | None, str | None]:
    """Extract localized title and og:image URL from a YouTube HTML page."""
    if not html_text:
        return None, None

    title: str | None = None
    for pat in _OG_TITLE_PATTERNS:
        m = pat.search(html_text)
        if m:
            candidate = html.unescape(m.group(1)).strip()
            if candidate and candidate.lower() not in _GENERIC_TITLES:
                title = candidate
                break

    if not title:
        m_tag = _TITLE_TAG_RE.search(html_text)
        if m_tag:
            raw_title = html.unescape(re.sub(r"\s+", " ", m_tag.group(1))).strip()
            stripped = _YT_TITLE_SUFFIX_RE.sub("", raw_title).strip()
            if stripped and stripped.lower() not in _GENERIC_TITLES:
                title = stripped

    thumb_url: str | None = None
    for pat in _OG_IMAGE_PATTERNS:
        m = pat.search(html_text)
        if m:
            candidate_url = html.unescape(m.group(1)).strip()
            if candidate_url.lower().startswith(("http://", "https://")):
                thumb_url = candidate_url
                break

    return title, thumb_url


def fetch_localized_meta_tier1(
    url: str,
    target_lang: str,
    cookies_path: Path,
    timeout: float = 6.0,
    on_log: Callable[[str], None] | None = None,
) -> tuple[str | None, str | None]:
    """Tier 1: fetch localized og:title / og:image from YouTube using active cookies.txt."""
    if not url:
        return None, None
    jar = load_netscape_cookies(cookies_path)
    headers = {
        "Accept-Language": to_http_accept_language(target_lang),
        "User-Agent": _BROWSER_USER_AGENT,
    }
    req_kwargs: dict = {
        "cookies": jar,
        "headers": headers,
        "timeout": timeout,
    }
    if not re.search(r"(?:[?&])hl=", url, re.IGNORECASE):
        req_kwargs["params"] = {"hl": to_translator_target(target_lang)}
    try:
        resp = requests.get(url, **req_kwargs)
        status = getattr(resp, "status_code", 200)
        if status >= 400:
            if on_log is not None:
                on_log(
                    f"[localize] Tier 1 (cookies.txt, {target_lang}): "
                    f"HTTP {status} — falling back to Tier 2"
                )
            return None, None
        t1_title, t1_thumb = extract_og_metadata(resp.text)
        if not t1_title and on_log is not None:
            on_log(
                f"[localize] Tier 1 (cookies.txt, {target_lang}): "
                "no localized title — falling back to Tier 2"
            )
        return t1_title, t1_thumb
    except Exception as e:
        if on_log is not None:
            on_log(
                f"[localize] Tier 1 (cookies.txt, {target_lang}): "
                f"request failed ({e}) — falling back to Tier 2"
            )
        return None, None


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
        return None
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


def translate_title_tier2(
    title: str,
    target_lang: str,
    on_log: Callable[[str], None] | None = None,
    timeout: float = 6.0,
) -> str | None:
    """Tier 2: translate video title using deep_translator with gtx JSON fallback."""
    clean = (title or "").strip()
    if not clean:
        return None
    try:
        from deep_translator import GoogleTranslator
    except Exception as e:
        if on_log is not None:
            on_log(t("log.title_localize_failed", reason=str(e)))
        return None

    target = to_translator_target(target_lang)
    query = _normalize_caps_for_translation(clean)
    try:
        translated = GoogleTranslator(
            source="auto",
            target=target,
        ).translate(query)
        result = (translated or "").strip()
        if result:
            if on_log is not None:
                on_log(f'[localize] Tier 2 ({target_lang}): "{result}"')
            return result
        gt_err: Exception | None = RuntimeError("empty translation")
    except Exception as e:
        gt_err = e

    if on_log is not None:
        on_log(
            f"[localize] Tier 2 ({target_lang}): GoogleTranslator error ({gt_err}) "
            "— trying Google gtx fallback"
        )

    gtx_err: Exception | None = None
    try:
        gtx_result = _translate_via_google_gtx(query, target, timeout=timeout)
    except Exception as e:
        gtx_result = None
        gtx_err = e

    if gtx_result:
        if on_log is not None:
            on_log(f'[localize] Tier 2 ({target_lang}, gtx): "{gtx_result}"')
        return gtx_result

    if on_log is not None:
        reason = f"{gt_err}; gtx: {gtx_err}" if gtx_err is not None else str(gt_err)
        on_log(t("log.title_localize_failed", reason=reason))
    return None


def localize_video_metadata(
    url: str,
    original_title: str,
    original_thumbnail_url: str | None,
    target_lang: str,
    cookies_path: Path | None = None,
    on_log: Callable[[str], None] | None = None,
    timeout: float = 6.0,
) -> LocalizedMetadataResult:
    """Resolve localized title (and optional Tier 1 thumbnail) using Tier 1 then Tier 2."""
    if cookies_path is not None and cookies_path.is_file():
        t1_title, t1_thumb = fetch_localized_meta_tier1(
            url, target_lang, cookies_path, timeout=timeout, on_log=on_log
        )
        if t1_title and not _titles_equivalent(t1_title, original_title):
            if on_log is not None:
                on_log(f'[localize] Tier 1 (cookies.txt, {target_lang}): "{t1_title}"')
            return LocalizedMetadataResult(
                title=t1_title,
                thumbnail_url=t1_thumb or original_thumbnail_url,
                tier_used="tier1",
            )
        if t1_title:
            if on_log is not None:
                on_log(
                    f"[localize] Tier 1 (cookies.txt, {target_lang}): "
                    "returned unchanged title — falling back to Tier 2"
                )

    t2_title = translate_title_tier2(
        original_title, target_lang, on_log=on_log, timeout=timeout
    )
    if t2_title:
        return LocalizedMetadataResult(
            title=t2_title,
            thumbnail_url=original_thumbnail_url,
            tier_used="tier2",
        )

    return LocalizedMetadataResult(
        title=original_title,
        thumbnail_url=original_thumbnail_url,
        tier_used="original",
    )
