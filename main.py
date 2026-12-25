from yt_sniper.bridge import (
    BridgeIPCServer,
    ensure_bridge_manifest,
    parse_cli_args,
    send_ipc_command,
    write_capabilities_stdout,
)
from yt_sniper.single_instance import SingleInstanceGuard, focus_existing_window
from yt_sniper.splash import show_cold_start_splash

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
        # Show cold-start splash immediately after acquiring the single-instance guard.
        splash = show_cold_start_splash()
        bridge_startup_log: str | None = None
        try:
            _bp, _action, bridge_startup_log = ensure_bridge_manifest()
        except OSError as exc:
            bridge_startup_log = f"[bridge] Failed to check/write bridge.json: {exc}"
        app_cls = YTSniperApp
        if app_cls is None:
            from yt_sniper.ui.app import YTSniperApp as app_cls
        app = app_cls(initial_fetch_url=args.fetch)
        if bridge_startup_log:
            app.log(bridge_startup_log)
        ipc_server = BridgeIPCServer(
            on_message=lambda msg: app.ui_call(lambda m=msg: app.handle_ipc_message(m))
        )
        try:
            ipc_server.start()
        except OSError:
            ipc_server = None
        # Finish layout and raise the main window before closing the Win32 splash
        # so Windows does not hand foreground focus back to Explorer.
        try:
            app.update_idletasks()
            app.deiconify()
            app.lift()
            app.attributes("-topmost", True)
            app.focus_force()
            app.update()
        except Exception:
            pass
        if splash is not None:
            splash.close()
            splash = None
        try:
            app.after(150, lambda: app.attributes("-topmost", False))
        except Exception:
            pass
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
