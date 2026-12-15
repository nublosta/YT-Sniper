from yt_sniper.single_instance import SingleInstanceGuard, focus_existing_window
from yt_sniper.ui.app import YTSniperApp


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


def main() -> None:
    guard = SingleInstanceGuard()
    if not guard.acquire():
        focus_existing_window("YT-Sniper")
        close_splash_screen()
        return
    try:
        app = YTSniperApp()
        close_splash_screen()
        app.mainloop()
    finally:
        close_splash_screen()
        guard.release()


if __name__ == "__main__":
    main()
