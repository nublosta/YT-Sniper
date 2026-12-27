from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import main as app_main
from yt_sniper import __version__
from yt_sniper.bridge import (
    BRIDGE_VERSION,
    MIN_STREAMGRAB_VERSION,
    BridgeIPCServer,
    BridgeStatus,
    StreamGrabInfo,
    compare_semver,
    detect_bridge_status,
    detect_streamgrab_installation,
    ensure_bridge_manifest,
    is_bridge_manifest_synced,
    parse_cli_args,
    read_bridge_manifest,
    send_ipc_command,
    write_bridge_manifest,
)
from yt_sniper.config import THEME, AppConfig
from yt_sniper.i18n import set_language, t
from yt_sniper.ui.app import YTSniperApp


class BridgeTests(unittest.TestCase):
    def test_capabilities_cli_outputs_valid_utf8_json_without_tk(self) -> None:
        root_dir = Path(__file__).resolve().parent.parent
        res = subprocess.run(
            [sys.executable, str(root_dir / "main.py"), "--capabilities"],
            capture_output=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, msg=res.stderr.decode("utf-8", errors="replace"))
        payload = json.loads(res.stdout.decode("utf-8"))
        self.assertEqual(payload["app"], "YT-Sniper")
        self.assertEqual(payload["version"], __version__)
        self.assertEqual(payload["bridge_version"], BRIDGE_VERSION)
        self.assertEqual(payload["min_streamgrab_version"], MIN_STREAMGRAB_VERSION)
        self.assertTrue(payload["supports_fetch"])
        self.assertTrue(payload["supports_ipc"])
        self.assertEqual(payload["ipc_mechanism"], "localhost-tcp")

    def test_parse_cli_args_ignores_unknown_runner_flags(self) -> None:
        args = parse_cli_args(["--fetch", "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "--unknown-flag"])
        self.assertFalse(args.capabilities)
        self.assertEqual(args.fetch, "https://www.youtube.com/watch?v=dQw4w9WgXcQ")

    def test_bridge_manifest_write_read_utf8_unicode_path(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            uni_dir = Path(td) / "Тека_YT"
            bridge_path = uni_dir / "bridge.json"
            ipc_path = uni_dir / "ipc.json"
            exe_path = str(uni_dir / "YT-Sniper.exe")
            written = write_bridge_manifest(
                bridge_path,
                exe_path=exe_path,
                launch_args=[],
                ipc_info_path=ipc_path,
            )
            self.assertEqual(written, bridge_path)
            raw = bridge_path.read_text(encoding="utf-8")
            self.assertIn("Тека_YT", raw)
            data = read_bridge_manifest(bridge_path)
            self.assertIsNotNone(data)
            assert data is not None
            self.assertEqual(data["exe_path"], exe_path)
            self.assertEqual(data["version"], __version__)
            self.assertEqual(data["bridge_version"], BRIDGE_VERSION)
            self.assertEqual(data["min_streamgrab_version"], MIN_STREAMGRAB_VERSION)
            self.assertTrue(data["capabilities"]["supports_fetch"])
            self.assertTrue(data["capabilities"]["supports_ipc"])

    def test_ipc_server_forwards_utf8_url_and_cleans_up(self) -> None:
        received: list[dict[str, object]] = []
        with tempfile.TemporaryDirectory() as td:
            ipc_path = Path(td) / "ipc.json"
            server = BridgeIPCServer(on_message=received.append, ipc_info_path=ipc_path)
            try:
                port = server.start()
                self.assertGreater(port, 0)
                self.assertTrue(ipc_path.is_file())
                ipc_info = json.loads(ipc_path.read_text(encoding="utf-8"))
                self.assertEqual(ipc_info["version"], __version__)
                self.assertTrue(ipc_info["exe_path"])
                url = "https://www.youtube.com/watch?v=abc123&title=Привіт"
                ok = send_ipc_command("fetch", url=url, ipc_info_path=ipc_path, timeout_s=2.0)
                self.assertTrue(ok)
                self.assertEqual(len(received), 1)
                self.assertEqual(received[0]["action"], "fetch")
                self.assertEqual(received[0]["url"], url)
            finally:
                server.stop()
            self.assertFalse(ipc_path.exists())

    def test_main_warm_start_forwards_fetch_via_ipc_without_spawning_app(self) -> None:
        url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
        with patch.object(app_main.SingleInstanceGuard, "acquire", return_value=False):
            with patch.object(app_main, "show_cold_start_splash") as mock_splash:
                with patch.object(app_main, "send_ipc_command", return_value=True) as mock_send:
                    with patch.object(app_main, "focus_existing_window") as mock_focus:
                        with patch.object(app_main, "YTSniperApp") as mock_app:
                            rc = app_main.main(["--fetch", url])
                            self.assertEqual(rc, 0)
                            mock_splash.assert_not_called()
                            mock_send.assert_called_once_with("fetch", url=url)
                            mock_focus.assert_called_once_with("YT-Sniper")
                            mock_app.assert_not_called()

    def test_main_cold_start_shows_and_closes_splash(self) -> None:
        events: list[str] = []

        class _FakeSplash:
            def close(self) -> None:
                events.append("splash_close")

        class _FakeApp:
            def __init__(self, initial_fetch_url=None, defer_reveal: bool = False) -> None:
                events.append("app_init")

            def log(self, _msg: str) -> None:
                pass

            def ui_call(self, fn) -> None:
                fn()

            def handle_ipc_message(self, _msg) -> None:
                pass

            def reveal_ready(self) -> None:
                events.append("app_ready")

            def mainloop(self) -> None:
                events.append("mainloop")

        class _FakeIPC:
            def __init__(self, on_message) -> None:
                pass

            def start(self) -> int:
                events.append("ipc_start")
                return 0

            def stop(self) -> None:
                events.append("ipc_stop")

        with patch.object(app_main.SingleInstanceGuard, "acquire", return_value=True), \
             patch.object(app_main.SingleInstanceGuard, "release"), \
             patch.object(app_main, "resolve_startup_theme", return_value="light"), \
             patch.object(app_main, "show_cold_start_splash", side_effect=lambda theme=None: (events.append(f"splash_show:{theme}"), _FakeSplash())[1]), \
             patch.object(app_main, "ensure_bridge_manifest", return_value=(Path("bridge.json"), "kept", "[bridge] ok")), \
             patch.object(app_main, "BridgeIPCServer", _FakeIPC), \
             patch.object(app_main, "YTSniperApp", _FakeApp):
            rc = app_main.main([])
        self.assertEqual(rc, 0)
        self.assertEqual(
            events,
            ["splash_show:light", "app_init", "ipc_start", "app_ready", "splash_close", "mainloop", "ipc_stop"],
        )

        # Capabilities mode never flashes splash
        with patch.object(app_main, "show_cold_start_splash") as mock_splash, \
             patch.object(app_main, "write_capabilities_stdout") as mock_caps:
            rc_caps = app_main.main(["--capabilities"])
        self.assertEqual(rc_caps, 0)
        mock_caps.assert_called_once()
        mock_splash.assert_not_called()

        # Splash is still closed in finally if app construction fails
        closed_on_err: list[bool] = []

        class _ErrSplash:
            def close(self) -> None:
                closed_on_err.append(True)

        class _BoomApp:
            def __init__(self, initial_fetch_url=None, defer_reveal: bool = False) -> None:
                raise RuntimeError("boom")

        with patch.object(app_main.SingleInstanceGuard, "acquire", return_value=True), \
             patch.object(app_main.SingleInstanceGuard, "release"), \
             patch.object(app_main, "resolve_startup_theme", return_value="dark"), \
             patch.object(app_main, "show_cold_start_splash", return_value=_ErrSplash()), \
             patch.object(app_main, "ensure_bridge_manifest", return_value=(Path("bridge.json"), "kept", "[bridge] ok")), \
             patch.object(app_main, "YTSniperApp", _BoomApp):
            with self.assertRaises(RuntimeError):
                app_main.main([])
        self.assertEqual(closed_on_err, [True])

        # Cold start with --fetch defers initial fetch until after reveal_ready() completes
        fetch_events: list[str] = []

        class _FetchSplash:
            def close(self) -> None:
                fetch_events.append("splash_close")

        class _FetchApp:
            def __init__(self, initial_fetch_url=None, defer_reveal: bool = False) -> None:
                self.defer_reveal = defer_reveal
                self.initial_fetch_url = initial_fetch_url
                fetch_events.append(f"app_init:defer={defer_reveal}:url={initial_fetch_url}")

            def log(self, _msg: str) -> None:
                pass

            def ui_call(self, fn) -> None:
                fn()

            def handle_ipc_message(self, _msg) -> None:
                pass

            def reveal_ready(self) -> None:
                fetch_events.append("reveal_ready")

            def mainloop(self) -> None:
                fetch_events.append("mainloop")

        with patch.object(app_main.SingleInstanceGuard, "acquire", return_value=True), \
             patch.object(app_main.SingleInstanceGuard, "release"), \
             patch.object(app_main, "resolve_startup_theme", return_value="dark"), \
             patch.object(app_main, "show_cold_start_splash", return_value=_FetchSplash()), \
             patch.object(app_main, "ensure_bridge_manifest", return_value=(Path("bridge.json"), "kept", "[bridge] ok")), \
             patch.object(app_main, "BridgeIPCServer", _FakeIPC), \
             patch.object(app_main, "YTSniperApp", _FetchApp):
            rc_fetch = app_main.main(["--fetch", "https://youtu.be/dQw4w9WgXcQ"])
        self.assertEqual(rc_fetch, 0)
        self.assertEqual(
            fetch_events,
            [
                "app_init:defer=True:url=https://youtu.be/dQw4w9WgXcQ",
                "reveal_ready",
                "splash_close",
                "mainloop",
            ],
        )

    def test_detect_streamgrab_and_bridge_status_variants(self) -> None:
        self.assertEqual(compare_semver("2.2.0", "2.2.0"), 0)
        self.assertEqual(compare_semver("2.1.9", "2.2.0"), -1)
        self.assertEqual(compare_semver("2.3.0", "2.2.0"), 1)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ext_dir = root / "streamgrab"
            nh_dir = ext_dir / "native-host"
            nh_dir.mkdir(parents=True)
            host_bat = nh_dir / "host.bat"
            host_bat.write_text("@echo off\n", encoding="utf-8")
            host_json = nh_dir / "com.streamgrab.host.json"
            host_json.write_text(json.dumps({"path": str(host_bat)}), encoding="utf-8")
            (ext_dir / "manifest.json").write_text(json.dumps({"version": "2.2.0"}), encoding="utf-8")
            (nh_dir / "host-utils.js").write_text(
                f"export const BRIDGE_VERSION = '{BRIDGE_VERSION}';\n",
                encoding="utf-8",
            )

            info = detect_streamgrab_installation(
                registry_reader=lambda key: str(host_json) if "Chrome" in key else None,
                client_manifest_path=root / "missing-client.json",
            )
            self.assertTrue(info.installed)
            self.assertEqual(info.version, "2.2.0")
            self.assertEqual(info.bridge_version, BRIDGE_VERSION)

            bridge_path = root / "bridge.json"
            exe_file = root / "YT-Sniper.exe"
            exe_file.write_bytes(b"")
            exe_path_str = str(exe_file)
            # Missing bridge.json -> needs update
            s_missing = detect_bridge_status(
                bridge_path,
                streamgrab_info=info,
                expected_exe_path=exe_path_str,
                expected_launch_args=[],
            )
            self.assertTrue(s_missing.needs_update)
            self.assertEqual(s_missing.reason, "bridge_missing")

            # Synced bridge.json -> ok (exe_path exists on disk)
            write_bridge_manifest(bridge_path, exe_path=exe_path_str, launch_args=[])
            s_ok = detect_bridge_status(
                bridge_path,
                streamgrab_info=info,
                expected_exe_path=exe_path_str,
                expected_launch_args=[],
            )
            self.assertFalse(s_ok.needs_update)
            self.assertEqual(s_ok.reason, "ok")

            # Outdated StreamGrab -> streamgrab_outdated
            old_sg = StreamGrabInfo(
                installed=True,
                version="2.0.0",
                bridge_version=BRIDGE_VERSION,
            )
            s_old = detect_bridge_status(bridge_path, streamgrab_info=old_sg)
            self.assertTrue(s_old.needs_update)
            self.assertEqual(s_old.reason, "streamgrab_outdated")

            # Mismatched bridge version -> bridge_version_mismatch
            mismatch_sg = StreamGrabInfo(
                installed=True,
                version="2.2.0",
                bridge_version="2.0.0",
            )
            s_mis = detect_bridge_status(bridge_path, streamgrab_info=mismatch_sg)
            self.assertTrue(s_mis.needs_update)
            self.assertEqual(s_mis.reason, "bridge_version_mismatch")

            # Not installed -> hidden
            s_none = detect_bridge_status(bridge_path, streamgrab_info=StreamGrabInfo(installed=False))
            self.assertFalse(s_none.needs_update)
            self.assertEqual(s_none.reason, "not_installed")

    def test_coral_update_bridge_button_ui_and_sync(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg = AppConfig(settings_path=root / "settings.json")
            bridge_path = root / "bridge.json"
            sg_info = StreamGrabInfo(installed=True, version="2.2.0", bridge_version=BRIDGE_VERSION)
            needs_sync = [True]

            def provider() -> BridgeStatus:
                return BridgeStatus(
                    streamgrab_installed=True,
                    needs_update=needs_sync[0],
                    reason="bridge_out_of_sync" if needs_sync[0] else "ok",
                    bridge_manifest_path=bridge_path,
                    streamgrab=sg_info,
                )

            app = YTSniperApp(app_config=cfg, start_hidden=True, bridge_status_provider=provider)
            try:
                app.update()
                btn = app.top_bar.update_bridge_btn
                self.assertEqual(btn.winfo_manager(), "pack")
                self.assertEqual(btn.cget("fg_color"), THEME["coral"])
                set_language("en")
                app._on_language_changed("en")
                self.assertEqual(btn.cget("text"), t("top.btn.update_bridge"))
                self.assertEqual(btn.cget("text"), "Update Bridge")

                app._on_language_changed("uk")
                self.assertEqual(btn.cget("text"), "Оновити місток")

                def fake_write():
                    needs_sync[0] = False
                    return write_bridge_manifest(bridge_path)

                with patch("yt_sniper.ui.app.write_bridge_manifest", side_effect=fake_write):
                    status = app.update_bridge()
                self.assertFalse(status.needs_update)
                self.assertEqual(btn.winfo_manager(), "")
            finally:
                app.on_close(force=True)

    def test_handle_external_fetch_populates_url_and_starts_fetch(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = AppConfig(settings_path=Path(td) / "settings.json")
            app = YTSniperApp(app_config=cfg, start_hidden=True)
            try:
                app.update()
                url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
                with patch.object(app, "fetch_metadata") as mock_fetch:
                    ok = app.handle_external_fetch(url)
                self.assertTrue(ok)
                self.assertEqual(app.url_bar.entry.get(), url)
                mock_fetch.assert_called_once_with(url)
            finally:
                app.on_close(force=True)

    def test_ensure_bridge_manifest_preserves_valid_existing_and_repairs_missing_or_stale(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bridge_path = root / "bridge.json"
            current_exe = root / "current" / "YT-Sniper.exe"
            other_exe = root / "other" / "YT-Sniper.exe"
            current_exe.parent.mkdir(parents=True)
            other_exe.parent.mkdir(parents=True)
            current_exe.write_bytes(b"curr")
            other_exe.write_bytes(b"other")

            # 1) Missing bridge.json -> auto-creates with current instance
            _p, action, msg = ensure_bridge_manifest(bridge_path, exe_path=str(current_exe), launch_args=[])
            self.assertEqual(action, "created")
            self.assertIn("missing", msg)
            data = read_bridge_manifest(bridge_path)
            assert data is not None
            self.assertEqual(data["exe_path"], str(current_exe))
            self.assertTrue(is_bridge_manifest_synced(data, expected_exe_path=str(current_exe), expected_launch_args=[]))

            # 2) Valid existing bridge.json pointing to another existing exe -> MUST NOT overwrite
            write_bridge_manifest(bridge_path, exe_path=str(other_exe), launch_args=[])
            original_raw = bridge_path.read_text(encoding="utf-8")
            _p2, action2, msg2 = ensure_bridge_manifest(bridge_path, exe_path=str(current_exe), launch_args=[])
            self.assertEqual(action2, "kept")
            self.assertIn(str(other_exe), msg2)
            self.assertEqual(bridge_path.read_text(encoding="utf-8"), original_raw)

            # 3) Stale exe_path (deleted from disk) -> auto-repairs to current instance
            other_exe.unlink()
            _p3, action3, msg3 = ensure_bridge_manifest(bridge_path, exe_path=str(current_exe), launch_args=[])
            self.assertEqual(action3, "repaired_stale")
            self.assertIn("stale exe_path", msg3)
            repaired = read_bridge_manifest(bridge_path)
            assert repaired is not None
            self.assertEqual(repaired["exe_path"], str(current_exe))

            # 4) Corrupt/invalid JSON -> auto-repairs to current instance
            bridge_path.write_text("{not valid json", encoding="utf-8")
            _p4, action4, msg4 = ensure_bridge_manifest(bridge_path, exe_path=str(current_exe), launch_args=[])
            self.assertEqual(action4, "repaired_invalid")
            self.assertIn("invalid", msg4)

            # 6) Version-only mismatch (same exe, args, bridge_version, min_streamgrab_version) -> silent auto-refresh
            write_bridge_manifest(bridge_path, exe_path=str(current_exe), launch_args=[])
            stale_ver_data = read_bridge_manifest(bridge_path)
            assert stale_ver_data is not None
            stale_ver_data["version"] = "2.9.0"
            bridge_path.write_text(json.dumps(stale_ver_data, indent=2), encoding="utf-8")
            _p6, action6, msg6 = ensure_bridge_manifest(bridge_path, exe_path=str(current_exe), launch_args=[])
            self.assertEqual(action6, "refreshed_version")
            self.assertIn("Auto-refreshed", msg6)
            refreshed = read_bridge_manifest(bridge_path)
            assert refreshed is not None
            self.assertEqual(refreshed["version"], __version__)
            sg_ok = StreamGrabInfo(installed=True, version="2.2.0", bridge_version=BRIDGE_VERSION)
            st_ok = detect_bridge_status(
                bridge_path,
                streamgrab_info=sg_ok,
                expected_exe_path=str(current_exe),
                expected_launch_args=[],
            )
            self.assertFalse(st_ok.needs_update)
            self.assertEqual(st_ok.reason, "ok")

            # 7) Incompatible bridge_version with same exe -> NOT auto-refreshed, keeps warning status
            bad_bv_data = read_bridge_manifest(bridge_path)
            assert bad_bv_data is not None
            bad_bv_data["version"] = "2.9.0"
            bad_bv_data["bridge_version"] = "0.9.0"
            raw_bad_bv = json.dumps(bad_bv_data, indent=2)
            bridge_path.write_text(raw_bad_bv, encoding="utf-8")
            _p7, action7, _msg7 = ensure_bridge_manifest(bridge_path, exe_path=str(current_exe), launch_args=[])
            self.assertEqual(action7, "kept")
            self.assertEqual(bridge_path.read_text(encoding="utf-8"), raw_bad_bv)
            st_bv = detect_bridge_status(
                bridge_path,
                streamgrab_info=sg_ok,
                expected_exe_path=str(current_exe),
                expected_launch_args=[],
            )
            self.assertTrue(st_bv.needs_update)
            self.assertEqual(st_bv.reason, "bridge_out_of_sync")

            # 8) Different exe_path -> NOT auto-refreshed, detect_bridge_status reports out of sync
            write_bridge_manifest(bridge_path, exe_path=str(other_exe), launch_args=[])
            st_path = detect_bridge_status(
                bridge_path,
                streamgrab_info=sg_ok,
                expected_exe_path=str(current_exe),
                expected_launch_args=[],
            )
            self.assertTrue(st_path.needs_update)
            self.assertEqual(st_path.reason, "bridge_out_of_sync")

            # 9) Corrupted JSON / missing manifest -> detect_bridge_status reports bridge_missing
            bridge_path.write_text("{corrupt", encoding="utf-8")
            st_corrupt = detect_bridge_status(
                bridge_path,
                streamgrab_info=sg_ok,
                expected_exe_path=str(current_exe),
                expected_launch_args=[],
            )
            self.assertTrue(st_corrupt.needs_update)
            self.assertEqual(st_corrupt.reason, "bridge_missing")
            bridge_path.unlink()
            st_missing = detect_bridge_status(
                bridge_path,
                streamgrab_info=sg_ok,
                expected_exe_path=str(current_exe),
                expected_launch_args=[],
            )
            self.assertTrue(st_missing.needs_update)
            self.assertEqual(st_missing.reason, "bridge_missing")

            # 5) Explicit update_bridge() always overwrites and logs old -> new
            other_exe.write_bytes(b"other")
            write_bridge_manifest(bridge_path, exe_path=str(other_exe), launch_args=[])
            cfg = AppConfig(settings_path=root / "settings.json")
            app = YTSniperApp(app_config=cfg, start_hidden=True)
            try:
                app.update()
                with patch("yt_sniper.ui.app.read_bridge_manifest", return_value=read_bridge_manifest(bridge_path)), \
                     patch("yt_sniper.ui.app.write_bridge_manifest", side_effect=lambda: write_bridge_manifest(bridge_path, exe_path=str(current_exe), launch_args=[])), \
                     patch("yt_sniper.ui.app.resolve_launch_command", return_value=(str(current_exe), [])):
                    app.update_bridge()
                updated = read_bridge_manifest(bridge_path)
                assert updated is not None
                self.assertEqual(updated["exe_path"], str(current_exe))
                self.assertTrue(
                    any("->" in line and "other\\YT-Sniper.exe" in line and "current\\YT-Sniper.exe" in line for line in app._log_buffer)
                )
            finally:
                app.on_close(force=True)

    def test_tools_dialog_bridge_button_state_and_sync(self) -> None:
        from yt_sniper.ui.dialogs import ToolsAndCookiesDialog

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg = AppConfig(settings_path=root / "settings.json")
            other_exe = root / "other" / "YT-Sniper.exe"
            other_exe.parent.mkdir(parents=True)
            other_exe.write_bytes(b"other")
            bridge_path = root / "bridge.json"
            write_bridge_manifest(bridge_path, exe_path=str(other_exe), launch_args=[])
            app = YTSniperApp(app_config=cfg, start_hidden=True)
            try:
                set_language("uk")
                app.update()
                synced_flag = [False]

                def _fake_read():
                    if synced_flag[0]:
                        return {"version": __version__, "exe_path": str(other_exe), "launch_args": []}
                    return read_bridge_manifest(bridge_path)

                with patch("yt_sniper.ui.dialogs.read_bridge_manifest", side_effect=_fake_read), \
                     patch("yt_sniper.ui.dialogs.is_bridge_manifest_synced", side_effect=lambda _m: synced_flag[0]):
                    dlg = ToolsAndCookiesDialog(
                        app,
                        cfg,
                        app.engine,
                        app.ui_call,
                        app.log,
                        app._reload_environment,
                        app.top_bar.select_cookies,
                        app.show_dependency_guide,
                    )
                    try:
                        app.update()
                        # Mismatched -> enabled coral button
                        self.assertEqual(dlg.update_bridge_btn.cget("state"), "normal")
                        self.assertEqual(dlg.update_bridge_btn.cget("fg_color"), THEME["coral"])
                        self.assertEqual(dlg.update_bridge_btn.cget("text"), "Оновити місток")

                        # Synced -> disabled green button
                        synced_flag[0] = True
                        dlg._refresh_bridge_info()
                        self.assertEqual(dlg.update_bridge_btn.cget("state"), "disabled")
                        self.assertEqual(dlg.update_bridge_btn.cget("fg_color"), THEME["success"])
                        self.assertEqual(dlg.update_bridge_btn.cget("text"), "✓ Готово")

                        set_language("en")
                        dlg._refresh_bridge_info()
                        self.assertEqual(dlg.update_bridge_btn.cget("text"), "✓ Ready")
                    finally:
                        dlg.destroy()
                        app.update()
            finally:
                app.on_close(force=True)


if __name__ == "__main__":
    unittest.main()
