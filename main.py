from yt_sniper.bridge import (
    BridgeIPCServer,
    ensure_bridge_manifest,
    parse_cli_args,
    send_ipc_command,
    write_capabilities_stdout,
)
from yt_sniper.config import get_settings_path
from yt_sniper.single_instance import SingleInstanceGuard, focus_existing_window
from yt_sniper.splash import show_cold_start_splash
from yt_sniper.theme import resolve_startup_theme

# Lazily populated on cold start so warm starts and --capabilities avoid importing Tk/CTk.
YTSniperApp = None


def main(argv: list[str] | None = None) -> int:
    args = parse_cli_args(argv)
    if args.capabilities:
        write_capabilities_stdout()
        return 0
    if args.journal_viewer:
        from yt_sniper.ui.journal_viewer import run_journal_viewer

        return run_journal_viewer(
            args.journal_viewer,
            parent_pid=args.parent_pid,
            lang=args.lang,
            theme=args.theme,
            settings_path=args.settings_path,
        )

    guard = SingleInstanceGuard()
    if not guard.acquire():
        # Warm start: forward command via IPC and focus the existing window without any splash.
        if args.fetch:
            send_ipc_command("fetch", url=args.fetch)
        focus_existing_window("YT-Sniper")
        return 0

    ipc_server: BridgeIPCServer | None = None
    splash = None
    try:
        # Detect startup theme before creating the Win32 splash so colors match immediately.
        startup_theme = resolve_startup_theme(get_settings_path())
        splash = show_cold_start_splash(theme=startup_theme)
        bridge_startup_log: str | None = None
        try:
            _bp, _action, bridge_startup_log = ensure_bridge_manifest()
        except OSError as exc:
            bridge_startup_log = f"[bridge] Failed to check/write bridge.json: {exc}"
        app_cls = YTSniperApp
        if app_cls is None:
            from yt_sniper.ui.app import YTSniperApp as app_cls
        app = app_cls(initial_fetch_url=args.fetch, defer_reveal=True)
        if bridge_startup_log:
            app.log(bridge_startup_log)
        ipc_server = BridgeIPCServer(
            on_message=lambda msg: app.ui_call(lambda m=msg: app.handle_ipc_message(m))
        )
        try:
            ipc_server.start()
        except OSError:
            ipc_server = None
        # Paint the fully built main window offscreen, then reveal it and close
        # the Win32 splash together so Windows keeps focus on YT-Sniper.
        try:
            app.reveal_ready()
        except Exception:
            pass
        if splash is not None:
            splash.close()
            splash = None
        app.mainloop()
        return 0
    finally:
        if ipc_server is not None:
            ipc_server.stop()
        if splash is not None:
            splash.close()
        guard.release()


if __name__ == "__main__":
    raise SystemExit(main())
