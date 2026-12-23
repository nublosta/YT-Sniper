from yt_sniper.bridge import (
    BridgeIPCServer,
    ensure_bridge_manifest,
    parse_cli_args,
    send_ipc_command,
    write_capabilities_stdout,
)
from yt_sniper.single_instance import SingleInstanceGuard, focus_existing_window

# Lazily populated on cold start so warm starts and --capabilities avoid importing Tk/CTk.
YTSniperApp = None


def close_splash_screen() -> None:
    """Close PyInstaller's native splash screen safely when running frozen."""
    try:
        import pyi_splash  # type: ignore[import-not-found]
    except ImportError:
        return
    try:
        is_alive = getattr(pyi_splash, "is_alive", None)
        if callable(is_alive) and not is_alive():
            return
        pyi_splash.close()
    except Exception:
        pass


def main(argv: list[str] | None = None) -> int:
    args = parse_cli_args(argv)
    if args.capabilities:
        close_splash_screen()
        write_capabilities_stdout()
        return 0

    guard = SingleInstanceGuard()
    if not guard.acquire():
        # Dismiss any bootloader splash immediately on warm start before IPC forwarding.
        close_splash_screen()
        if args.fetch:
            send_ipc_command("fetch", url=args.fetch)
        focus_existing_window("YT-Sniper")
        return 0

    ipc_server: BridgeIPCServer | None = None
    try:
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
        close_splash_screen()
        app.mainloop()
        return 0
    finally:
        if ipc_server is not None:
            ipc_server.stop()
        close_splash_screen()
        guard.release()


if __name__ == "__main__":
    raise SystemExit(main())
