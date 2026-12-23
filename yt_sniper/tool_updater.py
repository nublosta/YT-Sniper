from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable

from .models import ToolUpdateInfo

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0

MANAGED_TOOLS: tuple[str, ...] = ("yt-dlp", "ffmpeg", "aria2c", "deno")

DEFAULT_AUTO_UPDATE: dict[str, bool] = {
    "yt-dlp": True,
    "ffmpeg": True,
    "aria2c": False,
    "deno": False,
}

UPDATE_INTERVAL_SECONDS: dict[str, float] = {
    "yt-dlp": 0.0,
    "ffmpeg": 10 * 86400.0,
    "aria2c": 30 * 86400.0,
    "deno": 30 * 86400.0,
}

FFMPEG_WINGET_IDS: tuple[str, ...] = ("yt-dlp.FFmpeg", "Gyan.FFmpeg")
DEFAULT_FFMPEG_WINGET_ID: str = "yt-dlp.FFmpeg"

TOOL_PACKAGE_IDS: dict[str, dict[str, str]] = {
    "yt-dlp": {"winget": "yt-dlp.yt-dlp", "choco": "yt-dlp", "pipx": "yt-dlp", "pip": "yt-dlp"},
    "ffmpeg": {"winget": DEFAULT_FFMPEG_WINGET_ID, "choco": "ffmpeg"},
    "aria2c": {"winget": "aria2.aria2", "choco": "aria2"},
    "deno": {"winget": "DenoLand.Deno", "choco": "deno"},
}

TOOL_GITHUB_REPOS: dict[str, str] = {
    "ffmpeg": "BtbN/FFmpeg-Builds",
    "aria2c": "aria2/aria2",
    "deno": "denoland/deno",
}

_PROBE_CACHE: dict[tuple[str, str], ToolUpdateInfo] = {}
_PROBE_CACHE_LOCK = threading.Lock()
_PROBE_TIMEOUT_SECONDS = 6.0
_UPDATE_TIMEOUT_SECONDS = 180.0
_HTTP_TIMEOUT_SECONDS = 25.0
_WINGET_UP_TO_DATE_CODES = frozenset({-1978335189, 2316632107, -1978335188, 2316632108})
_WINGET_NOT_INSTALLED_CODES = frozenset({-1978335212, 2316632084})


def clear_updatability_cache() -> None:
    """Clear cached package-manager probe results."""
    with _PROBE_CACHE_LOCK:
        _PROBE_CACHE.clear()


def _run_quiet_cmd(cmd: list[str], timeout: float = _PROBE_TIMEOUT_SECONDS) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=CREATE_NO_WINDOW,
        )
        return proc.returncode, (proc.stdout or "").strip()
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return -1, ""


def _fast_path_manager(tool_key: str, binary_path: Path) -> str | None:
    """Infer managing package manager from installation path without running subprocesses."""
    norm = str(binary_path).replace("\\", "/").lower()
    pkg_ids = TOOL_PACKAGE_IDS.get(tool_key, {})

    if "winget" in pkg_ids and ("/microsoft/winget/links/" in norm or "/microsoft/winget/packages/" in norm):
        if shutil.which("winget"):
            return "winget"

    if "choco" in pkg_ids and "/chocolatey/" in norm:
        if shutil.which("choco"):
            return "choco"

    if tool_key == "yt-dlp":
        if "pipx" in pkg_ids and "/pipx/" in norm and shutil.which("pipx"):
            return "pipx"
        if "pip" in pkg_ids:
            parent = binary_path.parent
            parent_name = parent.name.lower()
            has_pip_sibling = any(
                (parent / name).is_file() for name in ("pip.exe", "pip", "pip3.exe", "pip3")
            )
            has_python_nearby = any(
                (base / name).is_file()
                for base in (parent, parent.parent)
                for name in ("python.exe", "python", "python3.exe", "python3")
            )
            if "/site-packages/" in norm or (parent_name in ("scripts", "bin") and (has_pip_sibling or has_python_nearby)):
                return "pip"

    return None


def get_winget_candidate_ids(tool_key: str) -> tuple[str, ...]:
    """Return whitelisted WinGet package IDs for tool_key in preference order."""
    if tool_key == "ffmpeg":
        return FFMPEG_WINGET_IDS
    pkg_id = TOOL_PACKAGE_IDS.get(tool_key, {}).get("winget")
    return (pkg_id,) if pkg_id else ()


def detect_installed_winget_id(
    tool_key: str,
    binary_path: Path | None = None,
) -> str | None:
    """Detect which whitelisted WinGet package ID is installed for tool_key."""
    candidates = get_winget_candidate_ids(tool_key)
    if not candidates:
        return None
    if binary_path is not None:
        norm = str(binary_path).replace("\\", "/").lower()
        for cid in candidates:
            cid_low = cid.lower()
            if f"/{cid_low}_" in norm or f"/{cid_low}/" in norm or cid_low in norm:
                return cid
    if shutil.which("winget"):
        for cid in candidates:
            code, out = _run_quiet_cmd(
                ["winget", "list", "--id", cid, "--exact", "--accept-source-agreements"]
            )
            if code == 0 and cid.lower() in out.lower():
                return cid
    return None


def _probe_package_managers(tool_key: str) -> str | None:
    """Non-invasively check whether winget, choco, or pipx manages tool_key."""
    pkg_ids = TOOL_PACKAGE_IDS.get(tool_key, {})

    if detect_installed_winget_id(tool_key) is not None:
        return "winget"

    choco_id = pkg_ids.get("choco")
    if choco_id and shutil.which("choco"):
        code, out = _run_quiet_cmd(["choco", "list", "--exact", choco_id])
        if code == 0 and any(
            line.strip().lower().startswith(f"{choco_id.lower()} ") or line.strip().lower() == choco_id.lower()
            for line in out.splitlines()
        ):
            return "choco"

    if tool_key == "yt-dlp" and shutil.which("pipx"):
        code, out = _run_quiet_cmd(["pipx", "list", "--short"])
        if code == 0 and any(
            line.strip().lower().startswith("yt-dlp ") or line.strip().lower() == "yt-dlp"
            for line in out.splitlines()
        ):
            return "pipx"

    return None


def detect_tool_updatability(
    tool_key: str,
    binary_path: Path | None,
    source: str,
    *,
    probe_managers: bool = False,
) -> ToolUpdateInfo:
    """Determine whether YT-Sniper can auto-update the given installed tool."""
    if source == "missing" or binary_path is None:
        return ToolUpdateInfo(can_auto_update=False, update_method=None)

    if source == "local":
        method = "local-self" if tool_key == "yt-dlp" else "local-download"
        return ToolUpdateInfo(can_auto_update=True, update_method=method)

    if source != "PATH":
        return ToolUpdateInfo(can_auto_update=False, update_method=None)

    fast = _fast_path_manager(tool_key, binary_path)
    if fast is not None:
        return ToolUpdateInfo(can_auto_update=True, update_method=fast)

    cache_key = (tool_key, str(binary_path).lower())
    if not probe_managers:
        with _PROBE_CACHE_LOCK:
            cached = _PROBE_CACHE.get(cache_key)
        return cached if cached is not None else ToolUpdateInfo(can_auto_update=False, update_method=None)

    with _PROBE_CACHE_LOCK:
        cached = _PROBE_CACHE.get(cache_key)
    if cached is not None:
        return cached

    manager = _probe_package_managers(tool_key)
    info = ToolUpdateInfo(can_auto_update=manager is not None, update_method=manager)
    with _PROBE_CACHE_LOCK:
        _PROBE_CACHE[cache_key] = info
    return info


def is_update_due(tool_key: str, last_check_ts: float | None, now: float | None = None) -> bool:
    """Return True when the tool's configured check interval has elapsed."""
    interval = UPDATE_INTERVAL_SECONDS.get(tool_key, 30 * 86400.0)
    if interval <= 0:
        return True
    if last_check_ts is None or last_check_ts <= 0:
        return True
    cur = time.time() if now is None else now
    return (cur - last_check_ts) >= interval


def _pick_github_asset(tool_key: str, assets: list[dict]) -> dict | None:
    if not assets:
        return None
    for asset in assets:
        name = str(asset.get("name") or "").lower()
        if not name.endswith(".zip"):
            continue
        if tool_key == "ffmpeg" and "win64" in name and "gpl" in name and "shared" not in name:
            return asset
        if tool_key == "aria2c" and "win-64bit" in name:
            return asset
        if tool_key == "deno" and "x86_64-pc-windows-msvc" in name:
            return asset
    return None


def _update_local_download(tool_key: str, base_dir: Path) -> tuple[bool, str]:
    repo = TOOL_GITHUB_REPOS.get(tool_key)
    if not repo:
        return False, f"no release repo configured for {tool_key}"
    api_url = f"https://api.github.com/repos/{repo}/releases/latest"
    req = urllib.request.Request(
        api_url,
        headers={"User-Agent": "YT-Sniper", "Accept": "application/vnd.github+json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT_SECONDS) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    except (urllib.error.URLError, OSError, json.JSONDecodeError, ValueError) as exc:
        return False, f"release check failed: {exc}"

    assets = payload.get("assets") if isinstance(payload, dict) else None
    asset = _pick_github_asset(tool_key, assets if isinstance(assets, list) else [])
    dl_url = str(asset.get("browser_download_url") or "") if asset else ""
    if not dl_url:
        return False, f"no compatible Windows release asset found for {tool_key}"

    target_names = ("ffmpeg.exe", "ffprobe.exe") if tool_key == "ffmpeg" else (f"{tool_key}.exe",)
    tag = str(payload.get("tag_name") or "latest")
    try:
        with tempfile.TemporaryDirectory(prefix=f"yt_sniper_upd_{tool_key}_") as tmp:
            tmp_dir = Path(tmp)
            archive_path = tmp_dir / "release.zip"
            dl_req = urllib.request.Request(dl_url, headers={"User-Agent": "YT-Sniper"})
            with urllib.request.urlopen(dl_req, timeout=_UPDATE_TIMEOUT_SECONDS) as resp, archive_path.open("wb") as fh:
                shutil.copyfileobj(resp, fh)

            extracted: dict[str, Path] = {}
            with zipfile.ZipFile(archive_path, "r") as zf:
                for member in zf.namelist():
                    base_name = os.path.basename(member).lower()
                    if base_name in target_names and base_name not in extracted:
                        out_path = tmp_dir / base_name
                        with zf.open(member, "r") as src, out_path.open("wb") as dst:
                            shutil.copyfileobj(src, dst)
                        extracted[base_name] = out_path

            missing = [name for name in target_names if name not in extracted]
            if missing:
                return False, f"archive missing {', '.join(missing)}"

            base_dir.mkdir(parents=True, exist_ok=True)
            for name, src_path in extracted.items():
                dest = base_dir / name
                tmp_dest = base_dir / f".{name}.tmp"
                shutil.copy2(src_path, tmp_dest)
                os.replace(tmp_dest, dest)
            return True, f"updated to {tag}"
    except (urllib.error.URLError, OSError, zipfile.BadZipFile, ValueError) as exc:
        return False, f"download/extract failed: {exc}"


def _find_python_for_pip(binary_path: Path) -> str | None:
    parent = binary_path.parent
    for base in (parent, parent.parent):
        for name in ("python.exe", "python", "python3.exe", "python3"):
            candidate = base / name
            if candidate.is_file():
                return str(candidate)
    return shutil.which("python") or shutil.which("python3")


def run_tool_update(
    tool_key: str,
    binary_path: Path | None,
    update_method: str | None,
    base_dir: Path,
) -> tuple[bool, str]:
    """Run an update for a single tool and return (ok, concise_summary)."""
    if not update_method:
        return False, "no update method available"

    try:
        if update_method == "local-self":
            if binary_path is None or not binary_path.is_file():
                return False, "binary missing"
            code, out = _run_quiet_cmd([str(binary_path), "-U"], timeout=_UPDATE_TIMEOUT_SECONDS)
            summary = out.splitlines()[-1].strip() if out else f"exit code {code}"
            return code == 0, summary

        if update_method == "winget":
            candidates = get_winget_candidate_ids(tool_key)
            if not candidates:
                return False, "missing winget package id"
            if len(candidates) > 1:
                pkg_id = detect_installed_winget_id(tool_key, binary_path)
                if not pkg_id:
                    return True, "skipped (not installed via winget)"
            else:
                pkg_id = candidates[0]
            code, out = _run_quiet_cmd(
                [
                    "winget",
                    "upgrade",
                    "--id",
                    pkg_id,
                    "--exact",
                    "--accept-package-agreements",
                    "--accept-source-agreements",
                    "--silent",
                ],
                timeout=_UPDATE_TIMEOUT_SECONDS,
            )
            summary = out.splitlines()[-1].strip() if out else f"exit code {code}"
            out_low = out.lower()
            if code in _WINGET_UP_TO_DATE_CODES or any(
                phrase in out_low
                for phrase in (
                    "no available upgrade found",
                    "no newer package versions",
                    "no applicable upgrade found",
                )
            ):
                return True, "up to date"
            if code in _WINGET_NOT_INSTALLED_CODES or "no installed package found matching input criteria" in out_low:
                return True, "skipped (not installed via winget)"
            return code == 0, summary

        if update_method == "choco":
            pkg_id = TOOL_PACKAGE_IDS.get(tool_key, {}).get("choco")
            if not pkg_id:
                return False, "missing choco package id"
            code, out = _run_quiet_cmd(["choco", "upgrade", pkg_id, "-y"], timeout=_UPDATE_TIMEOUT_SECONDS)
            summary = out.splitlines()[-1].strip() if out else f"exit code {code}"
            return code == 0, summary

        if update_method == "pipx":
            pkg_id = TOOL_PACKAGE_IDS.get(tool_key, {}).get("pipx", tool_key)
            code, out = _run_quiet_cmd(["pipx", "upgrade", pkg_id], timeout=_UPDATE_TIMEOUT_SECONDS)
            summary = out.splitlines()[-1].strip() if out else f"exit code {code}"
            return code == 0, summary

        if update_method == "pip":
            pkg_id = TOOL_PACKAGE_IDS.get(tool_key, {}).get("pip", tool_key)
            if binary_path is None:
                return False, "binary missing"
            python_exe = _find_python_for_pip(binary_path)
            if not python_exe:
                return False, "python not found for pip upgrade"
            code, out = _run_quiet_cmd(
                [python_exe, "-m", "pip", "install", "--upgrade", pkg_id],
                timeout=_UPDATE_TIMEOUT_SECONDS,
            )
            summary = out.splitlines()[-1].strip() if out else f"exit code {code}"
            return code == 0, summary

        if update_method == "local-download":
            return _update_local_download(tool_key, base_dir)

        return False, f"unsupported update method: {update_method}"
    except Exception as exc:
        return False, str(exc)


def _tool_binary_and_source(config, tool_key: str) -> tuple[Path | None, str]:
    attr_prefix = tool_key.replace("-", "_")
    path = getattr(config, f"{attr_prefix}_path", None)
    source = str(getattr(config, f"{attr_prefix}_source", "missing"))
    return path, source


def run_background_auto_updates(
    config,
    on_log: Callable[[str], None] | None = None,
    on_updated: Callable[[], None] | None = None,
    now: float | None = None,
) -> dict[str, bool]:
    """Check and update eligible tools in the background without raising or showing popups."""
    def _log(msg: str) -> None:
        if on_log is not None:
            try:
                on_log(msg)
            except Exception:
                pass

    results: dict[str, bool] = {}
    any_updated = False
    try:
        env = config.check_environment()
        update_info_map: dict[str, ToolUpdateInfo] = config.probe_tool_updatability(env)
    except Exception as exc:
        _log(f"[auto-update] Environment probe failed: {exc}")
        return results

    cur_ts = time.time() if now is None else now
    for key in MANAGED_TOOLS:
        try:
            binary_path, source = _tool_binary_and_source(config, key)
            if source == "missing" or binary_path is None:
                continue
            info = update_info_map.get(key)
            if info is None or not info.can_auto_update:
                continue
            if not config.is_tool_auto_update_enabled(key):
                continue
            last_ts = config.last_update_check.get(key)
            if not is_update_due(key, last_ts, now=cur_ts):
                continue

            _log(f"[auto-update] Checking {key} ({info.update_method})...")
            ok, summary = run_tool_update(key, binary_path, info.update_method, env.base_dir)
            results[key] = ok
            if ok:
                config.set_tool_last_update_check(key, timestamp=cur_ts)
                any_updated = True
                _log(f"[auto-update] {key}: {summary}")
            else:
                _log(f"[auto-update] {key} update failed: {summary}")
        except Exception as exc:
            results[key] = False
            _log(f"[auto-update] {key} error: {exc}")

    if any_updated and on_updated is not None:
        try:
            on_updated()
        except Exception:
            pass
    return results
