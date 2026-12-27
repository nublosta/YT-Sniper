from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import socket
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Sequence

from . import __version__
from .config import get_base_dir

BRIDGE_SCHEMA_VERSION = 1
BRIDGE_VERSION = "1.0.0"
BRIDGE_MAJOR_VERSION = 1
MIN_STREAMGRAB_VERSION = "2.2.0"
STREAMGRAB_HOST_NAME = "com.streamgrab.host"

STREAMGRAB_REGISTRY_PATHS: tuple[str, ...] = (
    rf"Software\Google\Chrome\NativeMessagingHosts\{STREAMGRAB_HOST_NAME}",
    rf"Software\Microsoft\Edge\NativeMessagingHosts\{STREAMGRAB_HOST_NAME}",
    rf"Software\Chromium\NativeMessagingHosts\{STREAMGRAB_HOST_NAME}",
    rf"Software\BraveSoftware\Brave-Browser\NativeMessagingHosts\{STREAMGRAB_HOST_NAME}",
    rf"Software\Vivaldi\NativeMessagingHosts\{STREAMGRAB_HOST_NAME}",
)

_HOST_UTILS_BRIDGE_RE = re.compile(
    r"""BRIDGE_VERSION\s*=\s*['"]([0-9]+(?:\.[0-9]+)*)['"]"""
)
_SEMVER_RE = re.compile(r"^v?(\d+(?:\.\d+)*)")


@dataclass(frozen=True)
class StreamGrabInfo:
    installed: bool
    manifest_path: Path | None = None
    host_path: Path | None = None
    extension_dir: Path | None = None
    version: str | None = None
    bridge_version: str | None = None


@dataclass(frozen=True)
class BridgeStatus:
    streamgrab_installed: bool
    needs_update: bool
    reason: str
    bridge_manifest_path: Path
    streamgrab: StreamGrabInfo
    expected_bridge_version: str = BRIDGE_VERSION
    min_streamgrab_version: str = MIN_STREAMGRAB_VERSION


def get_bridge_dir() -> Path:
    """Return user-scoped directory for YT-Sniper bridge metadata."""
    local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        return (Path(local_appdata) / "YT-Sniper").resolve()
    return (Path.home() / ".yt_sniper").resolve()


def get_bridge_manifest_path() -> Path:
    return get_bridge_dir() / "bridge.json"


def get_ipc_info_path() -> Path:
    return get_bridge_dir() / "ipc.json"


def get_streamgrab_client_manifest_path() -> Path:
    local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        return (Path(local_appdata) / "StreamGrab" / "bridge-client.json").resolve()
    return (Path.home() / ".streamgrab" / "bridge-client.json").resolve()


def resolve_launch_command() -> tuple[str, list[str]]:
    """Return (exe_path, launch_args) for spawning YT-Sniper externally."""
    exe_path = str(Path(sys.executable).resolve())
    if getattr(sys, "frozen", False):
        return exe_path, []
    entry = str((get_base_dir() / "main.py").resolve())
    return exe_path, [entry]


def _atomic_write_json(path: Path, payload: dict[str, object]) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(data)
            fh.flush()
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return target


def build_capabilities_payload(ipc_info_path: Path | None = None) -> dict[str, object]:
    """Build the JSON payload emitted by --capabilities and embedded in bridge.json."""
    resolved_ipc = Path(ipc_info_path) if ipc_info_path is not None else get_ipc_info_path()
    return {
        "app": "YT-Sniper",
        "version": __version__,
        "bridge_version": BRIDGE_VERSION,
        "min_streamgrab_version": MIN_STREAMGRAB_VERSION,
        "supports_fetch": True,
        "supports_ipc": True,
        "ipc_mechanism": "localhost-tcp",
        "ipc_info_path": str(resolved_ipc),
    }


def build_bridge_manifest(
    *,
    exe_path: str | None = None,
    launch_args: list[str] | None = None,
    ipc_info_path: Path | None = None,
) -> dict[str, object]:
    """Build the bridge.json contract payload."""
    default_exe, default_args = resolve_launch_command()
    resolved_exe = exe_path if exe_path is not None else default_exe
    resolved_args = list(launch_args) if launch_args is not None else list(default_args)
    caps = build_capabilities_payload(ipc_info_path=ipc_info_path)
    return {
        "schema_version": BRIDGE_SCHEMA_VERSION,
        "app": "YT-Sniper",
        "version": __version__,
        "bridge_version": BRIDGE_VERSION,
        "min_streamgrab_version": MIN_STREAMGRAB_VERSION,
        "exe_path": str(resolved_exe),
        "launch_args": resolved_args,
        "capabilities": {
            "bridge_version": caps["bridge_version"],
            "min_streamgrab_version": caps["min_streamgrab_version"],
            "supports_fetch": caps["supports_fetch"],
            "supports_ipc": caps["supports_ipc"],
            "ipc_mechanism": caps["ipc_mechanism"],
            "ipc_info_path": caps["ipc_info_path"],
        },
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def write_bridge_manifest(
    path: Path | None = None,
    *,
    exe_path: str | None = None,
    launch_args: list[str] | None = None,
    ipc_info_path: Path | None = None,
) -> Path:
    """Atomically write bridge.json using strict UTF-8 encoding."""
    target = Path(path) if path is not None else get_bridge_manifest_path()
    payload = build_bridge_manifest(
        exe_path=exe_path,
        launch_args=launch_args,
        ipc_info_path=ipc_info_path,
    )
    return _atomic_write_json(target, payload)


def read_bridge_manifest(path: Path | None = None) -> dict[str, object] | None:
    """Read and validate JSON structure from bridge.json, returning None on error."""
    target = Path(path) if path is not None else get_bridge_manifest_path()
    try:
        if not target.is_file():
            return None
        data = json.loads(target.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None


def parse_cli_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse YT-Sniper bridge CLI flags while ignoring unknown runner arguments."""
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--capabilities", action="store_true")
    parser.add_argument("--fetch", default=None, metavar="URL")
    parser.add_argument("--journal-viewer", default=None, metavar="LOG_FILE")
    parser.add_argument("--parent-pid", type=int, default=0)
    parser.add_argument("--lang", default=None)
    parser.add_argument("--theme", default=None)
    parser.add_argument("--settings-path", default=None)
    args, _unknown = parser.parse_known_args(argv)
    return args


def write_capabilities_stdout(stream=None) -> str:
    """Write strict UTF-8 JSON capabilities payload to stdout (or provided stream)."""
    text = json.dumps(build_capabilities_payload(), indent=2, ensure_ascii=False) + "\n"
    out = sys.stdout if stream is None else stream
    buf = getattr(out, "buffer", None)
    if buf is not None:
        buf.write(text.encode("utf-8"))
        buf.flush()
    else:
        out.write(text)
        flush = getattr(out, "flush", None)
        if callable(flush):
            flush()
    return text


def parse_semver(value: str | None) -> tuple[int, ...] | None:
    if not isinstance(value, str):
        return None
    m = _SEMVER_RE.match(value.strip())
    if not m:
        return None
    return tuple(int(part) for part in m.group(1).split("."))


def compare_semver(left: str | None, right: str | None) -> int | None:
    """Compare two numeric semver strings; return -1, 0, 1, or None if invalid."""
    a = parse_semver(left)
    b = parse_semver(right)
    if a is None or b is None:
        return None
    width = max(len(a), len(b))
    pa = a + (0,) * (width - len(a))
    pb = b + (0,) * (width - len(b))
    if pa < pb:
        return -1
    if pa > pb:
        return 1
    return 0


def _default_registry_reader(subkey: str) -> str | None:
    if not sys.platform.startswith("win"):
        return None
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_READ) as key:
            value, _reg_type = winreg.QueryValueEx(key, None)
            if isinstance(value, str) and value.strip():
                return value.strip()
    except OSError:
        return None
    return None


def _extract_bridge_version_from_host_utils(host_utils_path: Path) -> str | None:
    try:
        if not host_utils_path.is_file():
            return None
        text = host_utils_path.read_text(encoding="utf-8")
        m = _HOST_UTILS_BRIDGE_RE.search(text)
        return m.group(1) if m else None
    except (OSError, UnicodeDecodeError):
        return None


def _read_json_file(path: Path) -> dict[str, object] | None:
    try:
        if not path.is_file():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None


def detect_streamgrab_installation(
    *,
    registry_reader: Callable[[str], str | None] | None = None,
    client_manifest_path: Path | None = None,
) -> StreamGrabInfo:
    """Detect whether StreamGrab native host is installed and read its version metadata."""
    reader = _default_registry_reader if registry_reader is None else registry_reader
    for subkey in STREAMGRAB_REGISTRY_PATHS:
        raw_manifest = reader(subkey)
        if not raw_manifest:
            continue
        manifest_path = Path(raw_manifest)
        manifest = _read_json_file(manifest_path)
        if not manifest:
            continue
        raw_host = manifest.get("path")
        if not isinstance(raw_host, str) or not raw_host.strip():
            continue
        host_path = Path(raw_host.strip())
        if not host_path.is_file():
            continue
        ext_dir = host_path.resolve().parent.parent
        ext_manifest = _read_json_file(ext_dir / "manifest.json") or {}
        raw_version = ext_manifest.get("version")
        version = raw_version.strip() if isinstance(raw_version, str) and raw_version.strip() else None
        bridge_ver = _extract_bridge_version_from_host_utils(ext_dir / "native-host" / "host-utils.js")
        if bridge_ver is None:
            client_path = (
                Path(client_manifest_path)
                if client_manifest_path is not None
                else get_streamgrab_client_manifest_path()
            )
            client_data = _read_json_file(client_path) or {}
            raw_bv = client_data.get("bridge_version")
            if isinstance(raw_bv, str) and raw_bv.strip():
                bridge_ver = raw_bv.strip()
        return StreamGrabInfo(
            installed=True,
            manifest_path=manifest_path.resolve(),
            host_path=host_path.resolve(),
            extension_dir=ext_dir,
            version=version,
            bridge_version=bridge_ver,
        )

    client_path = (
        Path(client_manifest_path)
        if client_manifest_path is not None
        else get_streamgrab_client_manifest_path()
    )
    client_data = _read_json_file(client_path)
    if client_data is not None:
        raw_ver = client_data.get("version")
        raw_bv = client_data.get("bridge_version")
        version = raw_ver.strip() if isinstance(raw_ver, str) and raw_ver.strip() else None
        bridge_ver = raw_bv.strip() if isinstance(raw_bv, str) and raw_bv.strip() else None
        return StreamGrabInfo(
            installed=True,
            manifest_path=client_path.resolve(),
            host_path=None,
            extension_dir=None,
            version=version,
            bridge_version=bridge_ver,
        )

    return StreamGrabInfo(installed=False)


def _norm_path_cmp(value: str | Path) -> str:
    return os.path.normcase(os.path.normpath(str(value)))


def is_bridge_manifest_synced(
    manifest: dict[str, object] | None,
    *,
    expected_exe_path: str | None = None,
    expected_launch_args: list[str] | None = None,
) -> bool:
    """Return True if manifest matches the running instance and its exe_path exists on disk."""
    if not isinstance(manifest, dict):
        return False
    default_exe, default_args = resolve_launch_command()
    exp_exe = expected_exe_path if expected_exe_path is not None else default_exe
    exp_args = list(expected_launch_args) if expected_launch_args is not None else list(default_args)

    raw_exe = manifest.get("exe_path")
    raw_args = manifest.get("launch_args")
    raw_caps = manifest.get("capabilities")
    caps = raw_caps if isinstance(raw_caps, dict) else {}

    if not isinstance(raw_exe, str) or not raw_exe.strip():
        return False
    if not Path(raw_exe).is_file():
        return False

    exe_matches = _norm_path_cmp(raw_exe) == _norm_path_cmp(exp_exe)
    args_matches = (
        isinstance(raw_args, list)
        and len(raw_args) == len(exp_args)
        and all(isinstance(a, str) and _norm_path_cmp(a) == _norm_path_cmp(b) for a, b in zip(raw_args, exp_args))
    )
    return (
        exe_matches
        and args_matches
        and manifest.get("version") == __version__
        and manifest.get("bridge_version") == BRIDGE_VERSION
        and manifest.get("min_streamgrab_version") == MIN_STREAMGRAB_VERSION
        and caps.get("supports_fetch") is True
        and caps.get("supports_ipc") is True
    )


def _is_bridge_version_only_mismatch(
    manifest: dict[str, object] | None,
    *,
    expected_exe_path: str | None = None,
    expected_launch_args: list[str] | None = None,
) -> bool:
    """Return True when only manifest['version'] differs from __version__."""
    if not isinstance(manifest, dict):
        return False
    default_exe, default_args = resolve_launch_command()
    exp_exe = expected_exe_path if expected_exe_path is not None else default_exe
    exp_args = list(expected_launch_args) if expected_launch_args is not None else list(default_args)

    raw_exe = manifest.get("exe_path")
    raw_args = manifest.get("launch_args")
    raw_caps = manifest.get("capabilities")
    caps = raw_caps if isinstance(raw_caps, dict) else {}

    if not isinstance(raw_exe, str) or not raw_exe.strip():
        return False
    if not Path(raw_exe).is_file():
        return False

    exe_matches = _norm_path_cmp(raw_exe) == _norm_path_cmp(exp_exe)
    args_matches = (
        isinstance(raw_args, list)
        and len(raw_args) == len(exp_args)
        and all(isinstance(a, str) and _norm_path_cmp(a) == _norm_path_cmp(b) for a, b in zip(raw_args, exp_args))
    )
    return (
        exe_matches
        and args_matches
        and manifest.get("bridge_version") == BRIDGE_VERSION
        and manifest.get("min_streamgrab_version") == MIN_STREAMGRAB_VERSION
        and caps.get("supports_fetch") is True
        and caps.get("supports_ipc") is True
        and manifest.get("version") != __version__
    )


def ensure_bridge_manifest(
    path: Path | None = None,
    *,
    exe_path: str | None = None,
    launch_args: list[str] | None = None,
    ipc_info_path: Path | None = None,
) -> tuple[Path, str, str]:
    """Create or repair bridge.json when missing, invalid, stale, or version-only outdated.

    Returns (manifest_path, action, log_message) where action is one of:
    'created', 'repaired_invalid', 'repaired_stale', 'refreshed_version', or 'kept'.
    """
    target = Path(path) if path is not None else get_bridge_manifest_path()
    default_exe, default_args = resolve_launch_command()
    resolved_exe = exe_path if exe_path is not None else default_exe
    resolved_args = list(launch_args) if launch_args is not None else list(default_args)

    if not target.is_file():
        write_bridge_manifest(
            target,
            exe_path=resolved_exe,
            launch_args=resolved_args,
            ipc_info_path=ipc_info_path,
        )
        return target, "created", f"[bridge] Created bridge.json (missing): v{__version__} · {resolved_exe}"

    manifest = read_bridge_manifest(target)
    if manifest is None:
        write_bridge_manifest(
            target,
            exe_path=resolved_exe,
            launch_args=resolved_args,
            ipc_info_path=ipc_info_path,
        )
        return target, "repaired_invalid", f"[bridge] Repaired bridge.json (invalid): v{__version__} · {resolved_exe}"

    raw_exe = manifest.get("exe_path")
    exe_missing = (not isinstance(raw_exe, str)) or (not raw_exe.strip()) or (not Path(raw_exe).is_file())
    if exe_missing:
        stale_val = raw_exe if isinstance(raw_exe, str) and raw_exe.strip() else "empty"
        write_bridge_manifest(
            target,
            exe_path=resolved_exe,
            launch_args=resolved_args,
            ipc_info_path=ipc_info_path,
        )
        return (
            target,
            "repaired_stale",
            f"[bridge] Repaired bridge.json (stale exe_path: {stale_val}): v{__version__} · {resolved_exe}",
        )

    reg_ver = str(manifest.get("version") or "?")
    if is_bridge_manifest_synced(
        manifest,
        expected_exe_path=resolved_exe,
        expected_launch_args=resolved_args,
    ):
        return target, "kept", f"[bridge] Active bridge already registered: v{reg_ver} · {raw_exe}"

    if _is_bridge_version_only_mismatch(
        manifest,
        expected_exe_path=resolved_exe,
        expected_launch_args=resolved_args,
    ):
        write_bridge_manifest(
            target,
            exe_path=resolved_exe,
            launch_args=resolved_args,
            ipc_info_path=ipc_info_path,
        )
        return (
            target,
            "refreshed_version",
            f"[bridge] Auto-refreshed bridge.json version: v{reg_ver} -> v{__version__} · {resolved_exe}",
        )

    return (
        target,
        "kept",
        f"[bridge] Keeping existing bridge: v{reg_ver} · {raw_exe} (running v{__version__} · {resolved_exe})",
    )


def detect_bridge_status(
    bridge_path: Path | None = None,
    *,
    streamgrab_info: StreamGrabInfo | None = None,
    expected_exe_path: str | None = None,
    expected_launch_args: list[str] | None = None,
) -> BridgeStatus:
    """Evaluate whether the YT-Sniper / StreamGrab bridge needs updating or syncing."""
    manifest_path = Path(bridge_path) if bridge_path is not None else get_bridge_manifest_path()
    sg = detect_streamgrab_installation() if streamgrab_info is None else streamgrab_info

    if not sg.installed:
        return BridgeStatus(
            streamgrab_installed=False,
            needs_update=False,
            reason="not_installed",
            bridge_manifest_path=manifest_path,
            streamgrab=sg,
        )

    if sg.version is not None:
        cmp_ver = compare_semver(sg.version, MIN_STREAMGRAB_VERSION)
        if cmp_ver is None or cmp_ver < 0:
            return BridgeStatus(
                streamgrab_installed=True,
                needs_update=True,
                reason="streamgrab_outdated",
                bridge_manifest_path=manifest_path,
                streamgrab=sg,
            )

    sg_bridge_parsed = parse_semver(sg.bridge_version)
    if sg_bridge_parsed is None or sg_bridge_parsed[0] != BRIDGE_MAJOR_VERSION:
        return BridgeStatus(
            streamgrab_installed=True,
            needs_update=True,
            reason="bridge_version_mismatch",
            bridge_manifest_path=manifest_path,
            streamgrab=sg,
        )

    manifest = read_bridge_manifest(manifest_path)
    if manifest is None:
        return BridgeStatus(
            streamgrab_installed=True,
            needs_update=True,
            reason="bridge_missing",
            bridge_manifest_path=manifest_path,
            streamgrab=sg,
        )

    in_sync = is_bridge_manifest_synced(
        manifest,
        expected_exe_path=expected_exe_path,
        expected_launch_args=expected_launch_args,
    )
    if not in_sync:
        return BridgeStatus(
            streamgrab_installed=True,
            needs_update=True,
            reason="bridge_out_of_sync",
            bridge_manifest_path=manifest_path,
            streamgrab=sg,
        )

    return BridgeStatus(
        streamgrab_installed=True,
        needs_update=False,
        reason="ok",
        bridge_manifest_path=manifest_path,
        streamgrab=sg,
    )


class BridgeIPCServer:
    """Loopback TCP IPC server for forwarding --fetch/focus commands to the primary instance."""

    def __init__(
        self,
        on_message: Callable[[dict[str, object]], None],
        ipc_info_path: Path | None = None,
    ) -> None:
        self._on_message = on_message
        self.ipc_info_path = Path(ipc_info_path) if ipc_info_path is not None else get_ipc_info_path()
        self.token = secrets.token_hex(16)
        self.host = "127.0.0.1"
        self.port: int = 0
        self._sock: socket.socket | None = None
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> int:
        if self._sock is not None:
            return self.port
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self.host, 0))
        sock.listen(8)
        sock.settimeout(0.25)
        self._sock = sock
        self.port = int(sock.getsockname()[1])
        self._write_ipc_info()
        self._thread = threading.Thread(target=self._serve_loop, name="yt-sniper-ipc", daemon=True)
        self._thread.start()
        return self.port

    def _write_ipc_info(self) -> None:
        exe_path, _launch_args = resolve_launch_command()
        payload: dict[str, object] = {
            "host": self.host,
            "port": self.port,
            "pid": os.getpid(),
            "token": self.token,
            "version": __version__,
            "exe_path": exe_path,
        }
        _atomic_write_json(self.ipc_info_path, payload)

    def _serve_loop(self) -> None:
        sock = self._sock
        if sock is None:
            return
        while not self._stop_event.is_set():
            try:
                conn, _addr = sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                conn.settimeout(2.0)
                self._handle_connection(conn)

    def _handle_connection(self, conn: socket.socket) -> None:
        try:
            chunks: list[bytes] = []
            total = 0
            max_bytes = 65536
            while total < max_bytes:
                data = conn.recv(4096)
                if not data:
                    break
                nl_idx = data.find(b"\n")
                if nl_idx >= 0:
                    chunks.append(data[:nl_idx])
                    break
                chunks.append(data)
                total += len(data)
            raw = b"".join(chunks)
            if not raw:
                self._send_json(conn, {"ok": False, "error": "empty"})
                return
            payload = json.loads(raw.decode("utf-8"))
            if not isinstance(payload, dict):
                self._send_json(conn, {"ok": False, "error": "invalid_payload"})
                return
            if payload.get("token") != self.token:
                self._send_json(conn, {"ok": False, "error": "unauthorized"})
                return
            self._on_message(payload)
            self._send_json(conn, {"ok": True})
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            try:
                self._send_json(conn, {"ok": False, "error": "bad_request"})
            except OSError:
                pass

    @staticmethod
    def _send_json(conn: socket.socket, obj: dict[str, object]) -> None:
        conn.sendall((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))

    def stop(self) -> None:
        self._stop_event.set()
        sock = self._sock
        self._sock = None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        thread = self._thread
        self._thread = None
        if thread is not None:
            thread.join(timeout=1.5)
        try:
            current = _read_json_file(self.ipc_info_path)
            if current is not None and current.get("token") == self.token:
                self.ipc_info_path.unlink(missing_ok=True)
        except OSError:
            pass


def send_ipc_command(
    action: str,
    *,
    url: str | None = None,
    ipc_info_path: Path | None = None,
    timeout_s: float = 2.0,
) -> bool:
    """Send a newline-delimited UTF-8 JSON command to the running YT-Sniper IPC server."""
    info_path = Path(ipc_info_path) if ipc_info_path is not None else get_ipc_info_path()
    deadline = time.monotonic() + max(0.05, float(timeout_s))
    while True:
        info = _read_json_file(info_path)
        if info is not None:
            host = info.get("host")
            port = info.get("port")
            token = info.get("token")
            if (
                isinstance(host, str)
                and isinstance(port, int)
                and not isinstance(port, bool)
                and 1 <= port <= 65535
                and isinstance(token, str)
                and token
            ):
                msg: dict[str, object] = {"token": token, "action": action}
                if url is not None:
                    msg["url"] = url
                wire = (json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8")
                try:
                    with socket.create_connection((host, port), timeout=0.5) as conn:
                        conn.settimeout(0.8)
                        conn.sendall(wire)
                        chunks: list[bytes] = []
                        while True:
                            part = conn.recv(4096)
                            if not part:
                                break
                            nl = part.find(b"\n")
                            if nl >= 0:
                                chunks.append(part[:nl])
                                break
                            chunks.append(part)
                        if chunks:
                            ack = json.loads(b"".join(chunks).decode("utf-8"))
                            return isinstance(ack, dict) and ack.get("ok") is True
                except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                    pass
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)
