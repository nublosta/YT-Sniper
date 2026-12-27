from __future__ import annotations

import json
import re
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from yt_sniper.clipboard import (
    extract_url,
    extract_urls,
    is_valid_http_url,
    is_valid_youtube_url,
    normalize_youtube_url,
    parse_valid_url_input,
    short_url_title,
)
from yt_sniper.config import THEME, AppConfig, get_downloads_dir, get_locales_dir
from yt_sniper.engine import (
    YTDLPEngine,
    check_disk_space,
    estimate_job_size_bytes,
    format_audio_track_label,
    format_subtitle_track_label,
    parse_metadata,
    parse_progress_line,
    translate_error,
)
from yt_sniper.i18n import (
    SUPPORTED_CODES,
    SUPPORTED_LANGUAGES,
    detect_system_locale,
    get_language,
    get_localized_language_name,
    normalize_locale_code,
    set_language,
    t,
)
from yt_sniper.models import (
    AudioTrackOption,
    DownloadJob,
    DownloadProgress,
    EnvironmentStatus,
    ErrorCategory,
    JobStatus,
    SubtitleTrackOption,
    TranslatedError,
    VideoFormatOption,
    VideoMetadata,
)
from yt_sniper.ui.app import MIN_WIDTH, YTSniperApp
from yt_sniper.ui.dialogs import (
    DEPENDENCY_SPECS,
    AuthRequiredDialog,
    ConfirmExitDialog,
    DependencyGuideDialog,
    ErrorDialog,
    InstallComponentDialog,
    MissingDependenciesDialog,
    ToolsAndCookiesDialog,
    build_winget_command,
    launch_winget_install,
)
from yt_sniper.ui.media_card import SingleSelectButton, _MediaDropdownBase
from yt_sniper.ui.queue_panel import QueuePanel

PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z0-9_]+)\}")

EXPECTED_FETCH_PAIRS = {
    "en": ("Fetch", "Paste & Fetch"),
    "uk": ("Знайти", "Вставити й знайти"),
    "es": ("Obtener", "Pegar y obtener"),
    "pt_BR": ("Buscar", "Colar e buscar"),
    "hi": ("लाएं", "पेस्ट करें और लाएं"),
    "id": ("Ambil", "Tempel & Ambil"),
    "tr": ("Getir", "Yapıştır ve Getir"),
    "pl": ("Wczytaj", "Wklej i wczytaj"),
    "de": ("Abrufen", "Einfügen & Abrufen"),
}


class LocalizationAndUITests(unittest.TestCase):
    def setUp(self) -> None:
        self._state_tmp_dir = tempfile.TemporaryDirectory()
        self._state_path = Path(self._state_tmp_dir.name) / "state.json"
        self._state_patcher = patch(
            "yt_sniper.title_localizer.get_state_path",
            return_value=self._state_path,
        )
        self._state_patcher.start()

    def tearDown(self) -> None:
        self._state_patcher.stop()
        self._state_tmp_dir.cleanup()

    def test_supported_languages_exact_9_without_ru(self) -> None:
        expected = {"en", "uk", "es", "pt_BR", "hi", "id", "tr", "pl", "de"}
        self.assertEqual(len(SUPPORTED_LANGUAGES), 9)
        self.assertEqual(SUPPORTED_CODES, expected)
        self.assertNotIn("ru", SUPPORTED_CODES)

    def test_all_locale_files_valid_complete_placeholders_and_fetch_verbs_consistent(self) -> None:
        locales_dir = get_locales_dir()
        self.assertTrue(locales_dir.is_dir(), f"Missing locales dir: {locales_dir}")
        self.assertFalse((locales_dir / "ru.json").exists(), "ru.json must not exist")

        en_data = json.loads((locales_dir / "en.json").read_text(encoding="utf-8"))
        self.assertIsInstance(en_data, dict)
        en_keys = set(en_data.keys())
        self.assertGreater(len(en_keys), 80)

        for code, _label in SUPPORTED_LANGUAGES:
            path = locales_dir / f"{code}.json"
            self.assertTrue(path.is_file(), f"Missing locale file: {path}")
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertIsInstance(data, dict)
            self.assertEqual(set(data.keys()), en_keys, f"Key mismatch in {code}.json")
            for k, val in data.items():
                self.assertIsInstance(val, str, f"Non-string value for {code}.{k}")
                self.assertTrue(val.strip(), f"Empty string for {code}.{k}")
                expected_ph = set(PLACEHOLDER_RE.findall(en_data[k]))
                actual_ph = set(PLACEHOLDER_RE.findall(val))
                self.assertEqual(actual_ph, expected_ph, f"Placeholder mismatch for {code}.{k}")

            fetch_lbl, paste_fetch_lbl = EXPECTED_FETCH_PAIRS[code]
            self.assertEqual(data["url.btn.fetch"], fetch_lbl)
            self.assertEqual(data["url.btn.paste_fetch"], paste_fetch_lbl)
            self.assertEqual(data["url.menu.paste_fetch"], paste_fetch_lbl)
            self.assertIn(fetch_lbl.lower(), paste_fetch_lbl.lower())
            self.assertEqual(data["media.audio_popup_title"], data["media.audio_tracks"])
            self.assertNotIn("(", data["media.audio_popup_title"])
            self.assertNotIn("=", data["media.audio_popup_title"])

    def test_os_locale_normalization_and_fallback(self) -> None:
        self.assertEqual(normalize_locale_code("uk_UA"), "uk")
        self.assertEqual(normalize_locale_code("uk-UA"), "uk")
        self.assertEqual(normalize_locale_code("pt_BR"), "pt_BR")
        self.assertEqual(normalize_locale_code("pt-BR"), "pt_BR")
        self.assertEqual(normalize_locale_code("es_ES.UTF-8"), "es")
        self.assertEqual(normalize_locale_code("hi_IN"), "hi")
        self.assertEqual(normalize_locale_code("in_ID"), "id")
        self.assertEqual(normalize_locale_code("tr_TR"), "tr")
        self.assertEqual(normalize_locale_code("pl_PL"), "pl")
        self.assertEqual(normalize_locale_code("de_DE"), "de")
        self.assertEqual(normalize_locale_code("ru_RU"), "en")
        self.assertEqual(normalize_locale_code("fr_FR"), "en")
        self.assertEqual(normalize_locale_code(None), "en")

        with patch("yt_sniper.i18n.locale.getlocale", return_value=("uk_UA", "UTF-8")):
            with patch("yt_sniper.i18n.ctypes") as mock_ctypes:
                del mock_ctypes.windll
                self.assertEqual(detect_system_locale(), "uk")

    def test_settings_persistence_and_cookie_clear(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sp = Path(td) / "settings.json"
            ck = Path(td) / "cookies.txt"
            ck.write_text(".youtube.com\tTRUE\t/\tTRUE\t1999999999\tSID\t123\n", encoding="utf-8")

            cfg1 = AppConfig(settings_path=sp)
            cfg1.set_cookies_path(ck)
            self.assertTrue(cfg1.check_environment().cookies_ok)
            cfg1.clear_cookies()
            self.assertFalse(cfg1.check_environment().cookies_ok)
            self.assertTrue(cfg1.reload_cookies())

            cfg1.set_language("uk")
            cfg1.set_log_collapsed(True)
            custom_dl = Path(td) / "CustomDownloads"
            custom_dl.mkdir()
            self.assertTrue(cfg1.set_downloads_dir(custom_dl))

            cfg2 = AppConfig(settings_path=sp)
            self.assertEqual(cfg2.language, "uk")
            self.assertTrue(cfg2.log_collapsed)
            self.assertEqual(cfg2.downloads_dir, custom_dl)

            # Fallback to default Downloads if persisted folder is removed/unplugged
            custom_dl.rmdir()
            cfg3 = AppConfig(settings_path=sp)
            self.assertEqual(cfg3.downloads_dir, get_downloads_dir())

    def test_disk_space_check_system_vs_external_and_size_estimate(self) -> None:
        gb = 1024**3
        job = DownloadJob(
            job_id="disk-1",
            url="https://youtu.be/test",
            title="Test",
            video_option=VideoFormatOption("1080p", 1080, 30, "137", "137", best_size_bytes=800 * 1024**2, mp4_size_bytes=800 * 1024**2),
            selected_audios=[AudioTrackOption("English", "en", "Original", "140", "140", filesize_bytes=200 * 1024**2)],
        )
        self.assertEqual(estimate_job_size_bytes(job), 1000 * 1024**2)

        with tempfile.TemporaryDirectory() as td:
            fake_usage_20g = type("Usage", (), {"total": 100 * gb, "used": 80 * gb, "free": 20 * gb})()
            fake_usage_30g = type("Usage", (), {"total": 100 * gb, "used": 70 * gb, "free": 30 * gb})()
            fake_usage_5g = type("Usage", (), {"total": 100 * gb, "used": 95 * gb, "free": 5 * gb})()

            # System drive requires 25 GB + est (~1 GB) -> 20 GB blocked, 30 GB allowed
            with patch("yt_sniper.engine.is_system_drive", return_value=True):
                with patch("yt_sniper.engine.shutil.disk_usage", return_value=fake_usage_20g):
                    ok, err = check_disk_space(td, 1 * gb)
                    self.assertFalse(ok)
                    self.assertIsNotNone(err)
                    self.assertEqual(err.category, ErrorCategory.DISK_SPACE)
                    self.assertEqual(err.reason_key, "err.disk_space_system")

                with patch("yt_sniper.engine.shutil.disk_usage", return_value=fake_usage_30g):
                    ok, err = check_disk_space(td, 1 * gb)
                    self.assertTrue(ok)
                    self.assertIsNone(err)

            # External drive requires est (1 GB) + 2 GB muxing buffer -> 5 GB allowed, 2 GB blocked
            with patch("yt_sniper.engine.is_system_drive", return_value=False):
                with patch("yt_sniper.engine.shutil.disk_usage", return_value=fake_usage_5g):
                    ok, err = check_disk_space(td, 1 * gb)
                    self.assertTrue(ok)
                    self.assertIsNone(err)

                fake_usage_2g = type("Usage", (), {"total": 100 * gb, "used": 98 * gb, "free": 2 * gb})()
                with patch("yt_sniper.engine.shutil.disk_usage", return_value=fake_usage_2g):
                    ok, err = check_disk_space(td, 1 * gb)
                    self.assertFalse(ok)
                    self.assertIsNotNone(err)
                    self.assertEqual(err.reason_key, "err.disk_space_external")

            # Missing / unmounted folder -> err.disk_unavailable
            ok, err = check_disk_space(Path(td) / "missing_drive_folder", 1 * gb)
            self.assertFalse(ok)
            self.assertIsNotNone(err)
            self.assertEqual(err.reason_key, "err.disk_unavailable")

    def test_multi_url_extraction_and_batch_command_selectors(self) -> None:
        raw = (
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ,\n"
            "https://youtu.be/aqz-KE-bpKQ  https://www.youtube.com/watch?v=dQw4w9WgXcQ\n"
            "https://www.youtube.com/shorts/abcdefghijk)"
        )
        urls = extract_urls(raw)
        self.assertEqual(
            urls,
            [
                "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                "https://youtu.be/aqz-KE-bpKQ",
                "https://www.youtube.com/shorts/abcdefghijk",
            ],
        )
        self.assertEqual(extract_url(raw), "https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        self.assertEqual(short_url_title(urls[0]), "YouTube (dQw4w9WgXcQ)")
        self.assertEqual(short_url_title(urls[1]), "YouTube (aqz-KE-bpKQ)")

        with tempfile.TemporaryDirectory() as td:
            cfg = AppConfig(settings_path=Path(td) / "settings.json")
            engine = YTDLPEngine(cfg)
            batch_job = DownloadJob(
                job_id="batch-1",
                url=urls[1],
                title=short_url_title(urls[1]),
                video_option=VideoFormatOption("1080p", 1080, None, "bv*[height<=1080]", "bv*[height<=1080]"),
                selected_audios=[
                    AudioTrackOption("UK", "uk", "", "ba[language^=uk]", "ba[language^=uk][ext=m4a]"),
                    AudioTrackOption("EN", "en", "", "ba[language^=en]", "ba[language^=en][ext=m4a]"),
                ],
                keep_mkv=False,
            )
            fake_env = EnvironmentStatus(
                yt_dlp_ok=True,
                ffmpeg_ok=True,
                ffprobe_ok=True,
                cookies_ok=False,
                cookies_path=Path(td) / "cookies.txt",
                base_dir=Path(td),
                aria2c_ok=False,
                deno_ok=False,
            )
            with patch.object(cfg, "check_environment", return_value=fake_env):
                cfg.yt_dlp_path = Path(td) / "yt-dlp.exe"
                cmd = engine.build_download_command(batch_job, has_separate_audio=True)
            f_idx = cmd.index("-f")
            self.assertIn("bv*[height<=1080]+ba[language^=uk][ext=m4a]+ba[language^=en][ext=m4a]", cmd[f_idx + 1])
            self.assertIn("b[height<=1080]", cmd[f_idx + 1])
            self.assertIn("--audio-multistreams", cmd)

    def test_runtime_ui_layout_topbar_tools_and_collapsible_log(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sp = Path(td) / "settings.json"
            ck = Path(td) / "cookies.txt"
            ck.write_text(".youtube.com\tTRUE\t/\tTRUE\t1999999999\tSID\t123\n", encoding="utf-8")
            cfg = AppConfig(settings_path=sp)
            cfg.set_cookies_path(ck)
            cfg.language = "en"
            cfg.log_collapsed = False
            app = YTSniperApp(app_config=cfg, start_hidden=True)
            try:
                app.update()
                self.assertFalse(app._withdraw_called_before_window_exists)
                self.assertIsNone(app._reveal_after_id)
                self.assertAlmostEqual(float(app.attributes("-alpha")), 0.0, places=2)
                self.assertEqual(get_language(), "en")
                self.assertFalse(hasattr(app.queue_panel, "log"))
                self.assertFalse(hasattr(app.queue_panel, "log_toggle_btn"))
                self.assertTrue(hasattr(app.top_bar, "console_btn"))
                self.assertFalse(hasattr(app.media_card, "speed_hint_lbl"))
                # Empty queue list and its scrollbar must stay hidden on startup
                list_outer = getattr(app.queue_panel.list, "_parent_frame", app.queue_panel.list)
                self.assertEqual(list_outer.winfo_manager(), "")
                sb = getattr(app.queue_panel.list, "_scrollbar", None)
                if sb is not None:
                    self.assertEqual(sb.winfo_manager(), "")

                # Two-button UrlBar with fixed widths; no third queue button
                self.assertFalse(hasattr(app.url_bar, "queue_btn"))
                self.assertGreater(int(app.url_bar.fetch_btn.cget("width")), 0)
                self.assertGreater(int(app.url_bar.paste_btn.cget("width")), 0)
                self.assertGreater(int(app.media_card.add_btn.cget("width")), 0)
                self.assertEqual(app.media_card.reset_btn.winfo_manager(), "")
                self.assertIsInstance(app.media_card.video_menu, SingleSelectButton)

                # Switch through all 9 languages live and confirm TopBar, UrlBar & QueuePanel fit cleanly
                for code, label in SUPPORTED_LANGUAGES:
                    app._on_language_changed(code)
                    app.update()
                    self.assertEqual(get_language(), code)
                    self.assertEqual(app.top_bar.lang_menu.get(), label)
                    self.assertLessEqual(app.top_bar.winfo_reqwidth(), app.winfo_width())
                    self.assertLessEqual(app.url_bar.winfo_reqwidth(), app.winfo_width())
                    self.assertLessEqual(app.queue_panel._header_frame.winfo_reqwidth(), app.winfo_width())
                    self.assertEqual(app.url_bar.fetch_btn.cget("text"), t("url.btn.fetch"))
                    self.assertEqual(app.url_bar.paste_btn.cget("text"), t("url.btn.paste_fetch"))
                    self.assertEqual(app.media_card.add_btn.cget("text"), t("media.btn.download"))
                    self.assertEqual(app.queue_panel.header_lbl.cget("text"), t("queue.header"))
                    self.assertEqual(app.queue_panel.clear_menu_btn.cget("text"), f"{t('queue.btn.clear')} ▾")
                    # Empty selectors show localized "unavailable" (never "—")
                    self.assertEqual(app.media_card.video_menu.cget("text"), t("unavailable"))
                    self.assertEqual(app.media_card.audio_picker.cget("text"), t("unavailable"))
                    self.assertEqual(app.media_card.sub_picker.cget("text"), t("unavailable"))

                # MediaCard lower controls must span beneath the thumbnail/left area, with Download/Add to Queue
                # moved out from under Subtitles into its own taller right-hand slot spanning dropdowns + toggles.
                app._on_language_changed("en")
                app.update()
                thumb = app.media_card.thumb
                v_menu = app.media_card.video_menu
                a_picker = app.media_card.audio_picker
                s_picker = app.media_card.sub_picker
                switches_frame = app.media_card._switches_frame
                add_btn = app.media_card.add_btn

                self.assertGreaterEqual(v_menu.winfo_rooty(), thumb.winfo_rooty() + thumb.winfo_height())
                self.assertLessEqual(abs(v_menu.winfo_rootx() - thumb.winfo_rootx()), 4)
                self.assertGreaterEqual(a_picker.winfo_rootx(), v_menu.winfo_rootx() + v_menu.winfo_width())
                self.assertLess(a_picker.winfo_rootx(), thumb.winfo_rootx() + thumb.winfo_width() + 20)
                self.assertGreaterEqual(s_picker.winfo_rootx(), a_picker.winfo_rootx() + a_picker.winfo_width())
                self.assertLessEqual(abs(app.media_card.mkv_switch.winfo_rootx() - v_menu.winfo_rootx()), 4)

                self.assertGreaterEqual(add_btn.winfo_rootx(), s_picker.winfo_rootx() + s_picker.winfo_width())
                self.assertGreaterEqual(
                    add_btn.winfo_rootx(),
                    switches_frame.winfo_rootx() + switches_frame.winfo_width(),
                )
                self.assertGreaterEqual(add_btn.winfo_height(), 80)
                self.assertLessEqual(abs(add_btn.winfo_rooty() - s_picker.winfo_rooty()), 2)
                btn_bottom = add_btn.winfo_rooty() + add_btn.winfo_height()
                sw_bottom = (
                    app.media_card.sponsorblock_switch.winfo_rooty()
                    + app.media_card.sponsorblock_switch.winfo_height()
                )
                self.assertLessEqual(abs(btn_bottom - sw_bottom), 2)

                # All 9 locales must fit inside Download / Add to Queue button without clipping, colliding, or squeezing queue
                for code, _ in SUPPORTED_LANGUAGES:
                    app._on_language_changed(code)
                    for busy in (False, True):
                        app.media_card.set_queue_mode(busy)
                        app.update()
                        self.assertLessEqual(
                            add_btn.winfo_reqwidth(),
                            add_btn.winfo_width(),
                            f"Text clipped in add_btn for {code} (busy={busy})",
                        )
                        self.assertGreaterEqual(
                            add_btn.winfo_rootx(),
                            switches_frame.winfo_rootx() + switches_frame.winfo_width(),
                            f"Switches overlapped add_btn for {code} (busy={busy})",
                        )
                        self.assertLessEqual(app.media_card.winfo_reqwidth(), app.winfo_width())
                        self.assertLessEqual(app.media_card.winfo_height(), 325)
                        self.assertLessEqual(
                            app.media_card.winfo_rooty() + app.media_card.winfo_height(),
                            app.queue_panel.winfo_rooty(),
                        )

                # Narrow/snapped width must also keep controls separated cleanly across all 9 locales
                saved_geom = app.geometry()
                app.geometry(f"{MIN_WIDTH}x{app.winfo_height()}")
                for code, _ in SUPPORTED_LANGUAGES:
                    app._on_language_changed(code)
                    app.update()
                    self.assertGreaterEqual(add_btn.winfo_rootx(), s_picker.winfo_rootx() + s_picker.winfo_width())
                    self.assertGreaterEqual(
                        add_btn.winfo_rootx(),
                        switches_frame.winfo_rootx() + switches_frame.winfo_width(),
                        f"Switches overlapped add_btn at MIN_WIDTH for {code}",
                    )
                    self.assertLessEqual(app.media_card.winfo_reqwidth(), MIN_WIDTH)
                    self.assertLessEqual(add_btn.winfo_reqwidth(), add_btn.winfo_width())
                    self.assertLessEqual(
                        app.media_card.winfo_rooty() + app.media_card.winfo_height(),
                        app.queue_panel.winfo_rooty(),
                    )
                app.geometry(saved_geom)
                app.media_card.set_queue_mode(False)
                app._on_language_changed("en")
                app.update()

                # Verify MediaCard X reset button shows only when loaded and clears card + URL entry
                sample_meta = VideoMetadata(
                    url="https://youtu.be/dQw4w9WgXcQ",
                    title="Sample Title",
                    channel="Sample Channel",
                    duration_seconds=120,
                    duration_text="2:00",
                    thumbnail_url=None,
                    video_options=[
                        VideoFormatOption("1080p", 1080, 30, "137", "137"),
                        VideoFormatOption("720p", 720, 30, "136", "136"),
                    ],
                    audio_options=[AudioTrackOption("English", "en", "Original", "140", "140")],
                    has_separate_audio=True,
                    subtitles=[SubtitleTrackOption("English (en)", "en", False)],
                )
                app.url_bar._set_text(sample_meta.url)
                tok = app.media_card.begin_loading(sample_meta.url)
                app.update()
                self.assertEqual(app.media_card.reset_btn.winfo_manager(), "grid")
                app.media_card.show_metadata(tok, sample_meta)
                app.update()
                self.assertEqual(app.media_card.reset_btn.winfo_manager(), "grid")

                # Verify custom dark dropdown menus across all 3 selectors (exclusivity + dismissals)
                app.media_card.video_menu._toggle_popup()
                app.update()
                self.assertTrue(app.media_card.video_menu._is_open)
                self.assertEqual(app.media_card.video_menu._popup.winfo_manager(), "place")

                # Opening audio_picker closes video_menu cleanly
                app.media_card.audio_picker._toggle_popup()
                app.update()
                self.assertFalse(app.media_card.video_menu._is_open)
                self.assertTrue(app.media_card.audio_picker._is_open)

                # Window move/resize (<Configure>) dismisses active dropdown automatically
                geom = app.media_card.audio_picker._open_root_geom
                cfg_evt = type("Evt", (), {"widget": app, "x": geom[0] + 10, "y": geom[1], "width": geom[2], "height": geom[3]})()
                _MediaDropdownBase._on_root_configure(cfg_evt)
                app.update()
                self.assertFalse(app.media_card.audio_picker._is_open)

                # Focus loss (focus_displayof() is None) dismisses active dropdown
                app.media_card.sub_picker._toggle_popup()
                app.update()
                self.assertTrue(app.media_card.sub_picker._is_open)
                with patch.object(app, "focus_displayof", return_value=None):
                    _MediaDropdownBase._check_focus_lost(app, id(app))
                app.update()
                self.assertFalse(app.media_card.sub_picker._is_open)

                # Escape and option click selection work on custom video_menu
                app.media_card.video_menu._toggle_popup()
                app.update()
                _MediaDropdownBase._on_root_escape()
                app.update()
                self.assertFalse(app.media_card.video_menu._is_open)

                app.media_card.video_menu._toggle_popup()
                app.update()
                app.media_card.video_menu._select_value("720p")
                app.update()
                self.assertEqual(app.media_card.video_menu.get(), "720p")
                self.assertFalse(app.media_card.video_menu._is_open)

                # Reset clears back to localized "unavailable" across all 3 selectors
                app.media_card.reset_preview()
                app.update()
                self.assertEqual(app.media_card.reset_btn.winfo_manager(), "")
                self.assertIsNone(app.media_card.meta)
                self.assertEqual(app.url_bar.entry.get(), "")
                self.assertEqual(app.media_card.video_menu.cget("text"), t("unavailable"))
                self.assertEqual(app.media_card.audio_picker.cget("text"), t("unavailable"))
                self.assertEqual(app.media_card.sub_picker.cget("text"), t("unavailable"))

                app._on_language_changed("uk")
                app.update()
                self.assertEqual(t("unavailable"), "Недоступно")
                self.assertEqual(app.media_card.video_menu.cget("text"), "Недоступно")
                self.assertEqual(app.media_card.audio_picker.cget("text"), "Недоступно")
                self.assertEqual(app.media_card.sub_picker.cget("text"), "Недоступно")

                # Verify 3-level traffic-light status pill in TopBar
                app._on_language_changed("en")
                base_p = Path(td)
                env_all = EnvironmentStatus(
                    yt_dlp_ok=True, ffmpeg_ok=True, ffprobe_ok=True,
                    cookies_ok=True, cookies_path=ck, base_dir=base_p,
                    aria2c_ok=True, deno_ok=True,
                )
                env_limited = EnvironmentStatus(
                    yt_dlp_ok=True, ffmpeg_ok=True, ffprobe_ok=True,
                    cookies_ok=True, cookies_path=ck, base_dir=base_p,
                    aria2c_ok=False, deno_ok=True,
                )
                env_missing = EnvironmentStatus(
                    yt_dlp_ok=True, ffmpeg_ok=False, ffprobe_ok=False,
                    cookies_ok=True, cookies_path=ck, base_dir=base_p,
                    aria2c_ok=False, deno_ok=False,
                )
                with patch.object(cfg, "check_environment", return_value=env_all):
                    app.top_bar.refresh()
                    self.assertEqual(app.top_bar.status_level, "ready")
                    self.assertIn(t("top.status.ready"), app.top_bar.status_pill.cget("text"))
                with patch.object(cfg, "check_environment", return_value=env_limited):
                    app.top_bar.refresh()
                    self.assertEqual(app.top_bar.status_level, "limited")
                    self.assertIn(t("top.status.limited"), app.top_bar.status_pill.cget("text"))
                with patch.object(cfg, "check_environment", return_value=env_missing):
                    app.top_bar.refresh()
                    self.assertEqual(app.top_bar.status_level, "missing")
                    self.assertIn(t("top.status.missing_critical"), app.top_bar.status_pill.cget("text"))

                # Verify translated dialogs & ToolsAndCookiesDialog build-then-reveal + async checking
                app._on_language_changed("uk")
                translated = translate_error("ERROR: Sign in to confirm your age", used_cookies=False)
                self.assertEqual(translated.category, ErrorCategory.AUTH_REQUIRED)

                tools_dlg = ToolsAndCookiesDialog(
                    app,
                    cfg,
                    YTDLPEngine(cfg),
                    app.ui_call,
                    app.log,
                    app._reload_environment,
                    app.top_bar.select_cookies,
                    app.show_dependency_guide,
                )
                self.assertEqual(set(tools_dlg._tool_widgets.keys()), {"yt-dlp", "ffmpeg", "aria2c", "deno"})
                # Starts withdrawn with alpha=0.0 and localized Checking... pills before show()
                self.assertEqual(tools_dlg.state(), "withdrawn")
                self.assertAlmostEqual(float(tools_dlg.attributes("-alpha")), 0.0, places=2)
                for key, (pill, _gbtn) in tools_dlg._tool_widgets.items():
                    self.assertEqual(pill.cget("text"), t("dialog.tools.status_checking"), f"Expected Checking badge on {key}")
                self.assertEqual(tools_dlg.cookies_pill.cget("text"), t("dialog.tools.status_checking"))

                tools_dlg._clear_cookies()
                self.assertFalse(cfg.check_environment().cookies_ok)
                tools_dlg._refresh_clicked()
                self.assertTrue(cfg.check_environment().cookies_ok)
                tools_dlg.update_idletasks()
                tools_dlg._finish("close")

                for dlg in (
                    DependencyGuideDialog(app, "yt-dlp", cfg, cfg.check_environment),
                    DependencyGuideDialog(app, "ffmpeg", cfg, cfg.check_environment),
                    DependencyGuideDialog(app, "aria2c", cfg, cfg.check_environment),
                    AuthRequiredDialog(app),
                    ErrorDialog(app, TranslatedError(ErrorCategory.NETWORK_ERROR, translated.reason, "RAW")),
                ):
                    dlg.update_idletasks()
                    dlg._finish("cancel")

                # Verify URL bar placeholder refresh preserves real typed text
                app.url_bar._set_text("https://youtu.be/dQw4w9WgXcQ")
                app._on_language_changed("de")
                self.assertEqual(app.url_bar.entry.get(), "https://youtu.be/dQw4w9WgXcQ")

                # Verify standalone Console Log buffering & error indicator when closed
                app.log("Info before open")
                self.assertEqual(int(app.top_bar.console_btn.cget("border_width")), 0)
                app.log("Fetch failed: simulated error", is_error=True)
                app.update()
                self.assertEqual(int(app.top_bar.console_btn.cget("border_width")), 1)

                cwin = app.open_console_window()
                app.update()
                self.assertIsNotNone(cwin)
                self.assertEqual(int(app.top_bar.console_btn.cget("border_width")), 1)
                self.assertEqual(cwin.error_count, 1)
                log_text = cwin.textbox.get("1.0", "end-1c")
                self.assertIn("Info before open", log_text)
                self.assertIn("Fetch failed: simulated error", log_text)
                cwin._clear_clicked()
                app.update()
                self.assertEqual(int(app.top_bar.console_btn.cget("border_width")), 0)
                self.assertEqual(cwin.error_count, 0)
                cwin.close()
                app.update()

                # Verify ToolsAndCookiesDialog reveals after show(), handles slow close cleanly, & avoids duplicates
                import threading
                import time as _t
                app._on_language_changed("en")
                app.open_tools_dialog()
                app.update()
                dlg = app._tools_dialog
                self.assertIsNotNone(dlg)
                self.assertTrue(dlg.winfo_exists())
                self.assertEqual(dlg.state(), "normal")

                # Simulated outside click during initial 350ms settle window must NOT close it
                evt_outside = type("Evt", (), {"widget": app.url_bar.entry})()
                ToolsAndCookiesDialog._on_root_click(evt_outside)
                self.assertIsNotNone(app._tools_dialog)
                self.assertTrue(dlg.winfo_exists())

                # Wait briefly for async check thread & pump UI poll so Checking... updates to final result
                deadline = _t.monotonic() + 2.0
                while _t.monotonic() < deadline and dlg.cookies_pill.cget("text") == t("dialog.tools.status_checking"):
                    app.update()
                    _t.sleep(0.01)
                self.assertNotEqual(dlg.cookies_pill.cget("text"), t("dialog.tools.status_checking"))

                # Even after armed, clicking inside dialog or on trigger widgets keeps it open
                dlg._dismiss_armed = True
                dlg._opened_at -= 1.0
                ToolsAndCookiesDialog._on_root_click(type("Evt", (), {"widget": dlg.close_btn})())
                ToolsAndCookiesDialog._on_root_click(type("Evt", (), {"widget": app.top_bar.tools_btn})())
                self.assertIsNotNone(app._tools_dialog)

                # While suspended (e.g. native file picker open), outside clicks are ignored
                dlg._suspend_outside_close = True
                ToolsAndCookiesDialog._on_root_click(evt_outside)
                self.assertIsNotNone(app._tools_dialog)

                # Once unsuspended & armed, outside click closes ToolsAndCookiesDialog cleanly
                dlg._suspend_outside_close = False
                ToolsAndCookiesDialog._on_root_click(evt_outside)
                app.update()
                self.assertIsNone(app._tools_dialog)

                # Closing while a slow background check is running leaves no stuck/duplicate dialogs
                entered = threading.Event()
                release = threading.Event()
                real_env = cfg.check_environment()

                def slow_check():
                    entered.set()
                    release.wait(timeout=2.0)
                    return real_env

                with patch.object(cfg, "check_environment", side_effect=slow_check):
                    app.open_tools_dialog()
                    dlg_slow = app._tools_dialog
                    self.assertTrue(entered.wait(timeout=1.0))
                    dlg_slow._finish("close")
                    release.set()
                    app.update()
                self.assertIsNone(app._tools_dialog)
                self.assertIsNone(ToolsAndCookiesDialog._active_instance)

                # Duplicate dialog guard: showing a new instance replaces any live prior instance
                dlg1 = ToolsAndCookiesDialog(
                    app, cfg, YTDLPEngine(cfg), app.ui_call, app.log,
                    app._reload_environment, app.top_bar.select_cookies, app.show_dependency_guide,
                )
                dlg2 = ToolsAndCookiesDialog(
                    app, cfg, YTDLPEngine(cfg), app.ui_call, app.log,
                    app._reload_environment, app.top_bar.select_cookies, app.show_dependency_guide,
                )
                dlg1.show()
                dlg2.show()
                app.update()
                self.assertFalse(dlg1.winfo_exists())
                self.assertIs(ToolsAndCookiesDialog._active_instance, dlg2)
                dlg2._finish("close")
                app.update()

                # Verify unified 4-item custom Clear dropdown & toggle open/close
                self.assertFalse(hasattr(app.queue_panel, "clear_finished_btn"))
                self.assertFalse(hasattr(app.queue_panel, "clear_logs_btn"))
                self.assertFalse(hasattr(app.queue_panel, "_clear_menu"))
                self.assertTrue(hasattr(app.queue_panel, "clear_menu_btn"))

                app.queue_panel._toggle_clear_menu()
                app.update()
                self.assertTrue(app.queue_panel._clear_menu_open)
                self.assertIsNotNone(app.queue_panel._clear_popup)
                self.assertIsNotNone(app.queue_panel._clear_opt_cancelled_failed)
                self.assertEqual(app.queue_panel._clear_popup.winfo_manager(), "place")

                # Clicking Clear button a second time toggles the dropdown closed
                app.queue_panel._toggle_clear_menu()
                app.update()
                self.assertFalse(app.queue_panel._clear_menu_open)
                self.assertEqual(app.queue_panel._clear_popup.winfo_manager(), "")

                # Clicking outside closes the custom Clear dropdown too
                app.queue_panel._toggle_clear_menu()
                app.update()
                self.assertTrue(app.queue_panel._clear_menu_open)
                QueuePanel._on_root_click(type("Evt", (), {"widget": app.url_bar.entry})())
                app.update()
                self.assertFalse(app.queue_panel._clear_menu_open)

                # Verify fetch race-condition guard disables UrlBar buttons & blocks overlapping triggers
                with patch.object(app.url_bar, "on_fetch") as mock_fetch_cb:
                    app.url_bar.set_busy(True)
                    app._is_fetching = True
                    self.assertTrue(app.url_bar.is_fetching)
                    self.assertEqual(app.url_bar.fetch_btn.cget("state"), "disabled")
                    self.assertEqual(app.url_bar.paste_btn.cget("state"), "disabled")
                    self.assertEqual(app.url_bar.paste_btn.cget("fg_color"), THEME["secondary"])
                    self.assertEqual(app.url_bar.paste_btn.cget("hover_color"), THEME["secondary"])
                    app.url_bar._set_text("https://youtu.be/dQw4w9WgXcQ")
                    app.url_bar.fetch()
                    app.url_bar._on_clipboard_url("https://youtu.be/aqz-KE-bpKQ")
                    mock_fetch_cb.assert_not_called()
                    with patch.object(app.queue, "enqueue") as mock_guarded_enq:
                        app.add_batch_urls(["https://youtu.be/aqz-KE-bpKQ"])
                        mock_guarded_enq.assert_not_called()
                    app._is_fetching = False
                    app.url_bar.set_busy(False)
                    app.url_bar.clear()
                    self.assertEqual(app.url_bar.fetch_btn.cget("state"), "normal")
                    self.assertEqual(app.url_bar.paste_btn.cget("state"), "normal")
                    self.assertEqual(app.url_bar.paste_btn.cget("fg_color"), THEME["accent"])
                    self.assertEqual(app.url_bar.paste_btn.cget("hover_color"), THEME["accent_hover"])

                # Verify contextual Fetch -> Schedule switching and single-URL fetch preservation
                app._on_language_changed("en")
                app._sync_queue_mode()
                self.assertEqual(app.url_bar.fetch_btn.cget("text"), t("url.btn.fetch"))
                self.assertEqual(app.url_bar.paste_btn.cget("text"), t("url.btn.paste_fetch"))
                self.assertEqual(app.media_card.add_btn.cget("text"), t("media.btn.download"))

                # Verify split Clear Finished vs Clear Cancelled & Failed, Retry (↻), and URL auto-clear
                with patch.object(app.queue, "enqueue") as mock_enq:
                    app.queue_panel._clear_pending()
                    q_a = DownloadJob("q-active", "https://youtu.be/11111111111", "Active Vid", VideoFormatOption("1080p", 1080, 30, "137", "137"), status=JobStatus.DOWNLOADING)
                    q_wait1 = DownloadJob("q-wait1", "https://youtu.be/22222222222", "Waiting 1", VideoFormatOption("1080p", 1080, 30, "137", "137"), status=JobStatus.QUEUED)
                    q_wait2 = DownloadJob("q-wait2", "https://youtu.be/33333333333", "Waiting 2", VideoFormatOption("1080p", 1080, 30, "137", "137"), status=JobStatus.QUEUED)
                    q_done = DownloadJob("q-done", "https://youtu.be/44444444444", "Done Vid", VideoFormatOption("1080p", 1080, 30, "137", "137"), status=JobStatus.COMPLETED)
                    q_fail = DownloadJob(
                        "q-fail",
                        "https://youtu.be/66666666666",
                        "Failed Vid",
                        VideoFormatOption("1080p", 1080, 30, "137", "137"),
                        selected_audios=[AudioTrackOption("English", "en", "Original", "140", "140")],
                        keep_mkv=True,
                        status=JobStatus.FAILED,
                        error_key="err.network_timeout",
                    )
                    q_canc = DownloadJob("q-canc", "https://youtu.be/77777777777", "Cancelled Vid", VideoFormatOption("1080p", 1080, 30, "137", "137"), status=JobStatus.CANCELLED)
                    with app.queue._lock:
                        app.queue._jobs = {j.job_id: j for j in (q_a, q_wait1, q_wait2, q_done, q_fail, q_canc)}
                        app.queue._active_id = "q-active"

                    # While active/queued exist, buttons switch to Schedule / Paste & Schedule / Add to Queue
                    app._sync_queue_mode()
                    self.assertEqual(app.url_bar.fetch_btn.cget("text"), t("url.btn.schedule"))
                    self.assertEqual(app.url_bar.paste_btn.cget("text"), t("url.btn.paste_schedule"))
                    self.assertEqual(app.media_card.add_btn.cget("text"), t("media.btn.add_queue"))

                    # Single URL in Schedule mode still triggers metadata fetch instead of bypassing format picker
                    with patch.object(app.url_bar, "on_fetch") as mock_single_fetch:
                        app.url_bar._set_text("https://youtu.be/dQw4w9WgXcQ")
                        app.url_bar.fetch()
                        mock_single_fetch.assert_called_once_with("https://youtu.be/dQw4w9WgXcQ")
                        app.url_bar.clear()

                    # Steam-style pinned active slot vs scrollable list (active job NOT inside list)
                    for job_item in (q_a, q_wait1, q_wait2, q_done, q_fail, q_canc):
                        app.queue_panel.update_job(job_item)
                    app.update()
                    self.assertEqual(app.queue_panel._active_id, "q-active")
                    self.assertEqual(app.queue_panel.rows["q-active"].winfo_manager(), "")
                    self.assertEqual(app.queue_panel.rows["q-wait1"].winfo_manager(), "grid")
                    self.assertEqual(app.queue_panel.rows["q-done"].winfo_manager(), "grid")
                    # Retry button visible only for Failed/Cancelled, hidden for Queued/Completed
                    self.assertEqual(app.queue_panel.rows["q-wait1"].retry_btn.winfo_manager(), "")
                    self.assertEqual(app.queue_panel.rows["q-done"].retry_btn.winfo_manager(), "")
                    self.assertEqual(app.queue_panel.rows["q-fail"].retry_btn.winfo_manager(), "grid")
                    self.assertEqual(app.queue_panel.rows["q-canc"].retry_btn.winfo_manager(), "grid")

                    # Clear Finished removes ONLY completed jobs (keeps failed/cancelled/queued intact)
                    cleared_done = app.queue_panel._clear_finished()
                    self.assertEqual(cleared_done, ["q-done"])
                    self.assertNotIn("q-done", app.queue_panel.rows)
                    self.assertIn("q-fail", app.queue_panel.rows)
                    self.assertIn("q-canc", app.queue_panel.rows)

                    # Retry (↻) re-queues exact saved failed job preserving video/audio/MKV settings
                    with patch("yt_sniper.ui.app.check_disk_space", return_value=(True, None)):
                        with patch.object(app.queue._queue, "put") as mock_q_put:
                            app.retry_job("q-fail")
                            mock_q_put.assert_called_once_with(q_fail)
                    app.update()
                    self.assertEqual(q_fail.status, JobStatus.QUEUED)
                    self.assertEqual(q_fail.video_option.best_format_id, "137")
                    self.assertEqual(q_fail.selected_audios[0].best_format_id, "140")
                    self.assertTrue(q_fail.keep_mkv)
                    self.assertEqual(app.queue_panel.rows["q-fail"].retry_btn.winfo_manager(), "")
                    self.assertEqual(app.queue_panel.rows["q-fail"].cancel_btn.winfo_manager(), "grid")

                    # Clear Cancelled & Failed removes q-canc without touching retried q-fail or queued jobs
                    cleared_cf = app.queue_panel._clear_cancelled_failed()
                    self.assertEqual(cleared_cf, ["q-canc"])
                    self.assertNotIn("q-canc", app.queue_panel.rows)
                    self.assertIn("q-fail", app.queue_panel.rows)

                    # Clear Pending removes waiting rows, leaves active intact
                    cleared_p = app.queue_panel._clear_pending()
                    self.assertEqual(set(cleared_p), {"q-wait1", "q-wait2", "q-fail"})
                    self.assertNotIn("q-wait1", app.queue_panel.rows)
                    self.assertIn("q-active", app.queue_panel.rows)

                    # Batch queue cumulative disk check + URL auto-clear + clipboard suppression
                    with patch.object(app, "_ensure_download_deps", return_value=True):
                        with patch("yt_sniper.ui.app.check_disk_space", return_value=(False, TranslatedError(ErrorCategory.DISK_SPACE, "No space", reason_key="err.disk_space_external"))):
                            with patch("yt_sniper.ui.app.ErrorDialog") as mock_err_dlg:
                                app.add_batch_urls(["https://youtu.be/aaaaaaaaaaa", "https://youtu.be/bbbbbbbbbbb"])
                                mock_err_dlg.assert_called_once()
                                mock_enq.assert_not_called()

                        with patch("yt_sniper.ui.app.check_disk_space", return_value=(True, None)):
                            app.url_bar._set_text("https://youtu.be/aaaaaaaaaaa")
                            app.add_batch_urls(["https://youtu.be/aaaaaaaaaaa", "https://youtu.be/bbbbbbbbbbb"])
                            self.assertEqual(mock_enq.call_count, 2)
                            self.assertEqual(app.url_bar.entry.get(), "")
                            self.assertIn("https://youtu.be/aaaaaaaaaaa", app.url_bar.watcher._suppressed_urls)

                            # Suppressed URL in clipboard must NOT re-trigger auto-detect
                            app.url_bar.watcher._running = True
                            app.url_bar.watcher._last_seen = "other"
                            with patch("yt_sniper.clipboard.get_clipboard_text", return_value="https://youtu.be/aaaaaaaaaaa"):
                                with patch.object(app.url_bar, "on_fetch") as mock_clip_fetch:
                                    with patch.object(app.url_bar.watcher.root, "after", return_value=None):
                                        app.url_bar.watcher._poll()
                                    mock_clip_fetch.assert_not_called()
                            app.url_bar.watcher._running = False

                    with app.queue._lock:
                        app.queue._jobs["q-active"].status = JobStatus.COMPLETED
                        app.queue._active_id = None
                    app.queue_panel._active_id = None
                    app.queue_panel._clear_finished()
                    app._sync_queue_mode()
                    app.update()
                    self.assertEqual(list_outer.winfo_manager(), "")
                    self.assertEqual(app.url_bar.fetch_btn.cget("text"), t("url.btn.fetch"))
                    self.assertEqual(app.media_card.add_btn.cget("text"), t("media.btn.download"))

                # Verify cancelled detail text re-translates live when language switches
                cancelled_job = DownloadJob(
                    job_id="j-cancel",
                    url="https://youtu.be/test",
                    title="Sample Clip",
                    video_option=VideoFormatOption("1080p", 1080, 30, "137", "137"),
                    status=JobStatus.CANCELLED,
                    error_key="err.cancelled_by_user",
                    progress=DownloadProgress(
                        percent=12.0,
                        stage="Cancelled",
                        detail=t("err.cancelled_by_user"),
                        detail_key="err.cancelled_by_user",
                    ),
                )
                app._on_language_changed("en")
                app.queue_panel.update_job(cancelled_job)
                app.update()
                self.assertEqual(list_outer.winfo_manager(), "grid")
                self.assertEqual(app.queue_panel.active_sub.cget("text"), "Cancelled by user.")

                app._on_language_changed("uk")
                app.update()
                self.assertEqual(app.queue_panel.active_sub.cget("text"), "Скасовано користувачем.")

                app.queue_panel.on_clear_finished = lambda: ["j-cancel"]
                app.queue_panel._clear_finished()
                app.update()
                self.assertEqual(list_outer.winfo_manager(), "")

                # Verify Clear Console Log clears log buffer cleanly
                app.queue_panel.clear_logs()
                self.assertEqual(list(app._log_buffer), [])
            finally:
                app.on_close()

    def test_splash_asset_build_flag_and_single_instance_guard(self) -> None:
        import sys
        import types
        import uuid
        from PIL import Image
        import main as app_main
        from yt_sniper.single_instance import SingleInstanceGuard

        root_dir = Path(__file__).resolve().parent.parent
        splash_path = root_dir / "assets" / "splash.png"
        self.assertTrue(splash_path.is_file(), f"Missing splash asset: {splash_path}")
        with Image.open(splash_path) as im:
            self.assertEqual(im.size, (520, 240))

        build_bat = (root_dir / "build.bat").read_text(encoding="utf-8")
        self.assertNotIn("--splash", build_bat)
        self.assertIn("splash.png", build_bat)
        self.assertNotIn("pyi_splash", (root_dir / "main.py").read_text(encoding="utf-8"))

        mutex_name = f"Local\\YT-Sniper-Test-{uuid.uuid4().hex}"
        g1 = SingleInstanceGuard(mutex_name)
        g2 = SingleInstanceGuard(mutex_name)
        try:
            self.assertTrue(g1.acquire())
            self.assertFalse(g2.acquire())
        finally:
            g2.release()
            g1.release()

        g3 = SingleInstanceGuard(mutex_name)
        try:
            self.assertTrue(g3.acquire())
        finally:
            g3.release()

        # Verify SplashScreen creation and idempotent close work safely without PyInstaller splash
        from yt_sniper.splash import SplashScreen

        self.assertFalse(hasattr(app_main, "close_splash_screen"))
        sp = SplashScreen(image_path=splash_path)
        sp.show()
        sp.close()
        sp.close()
        self.assertFalse(sp.is_alive())

        # Verify main() exits cleanly without creating YTSniperApp or showing splash if mutex is held
        with patch.object(app_main.SingleInstanceGuard, "acquire", return_value=False):
            with patch.object(app_main, "show_cold_start_splash") as mock_splash:
                with patch.object(app_main, "focus_existing_window") as mock_focus:
                    with patch.object(app_main, "YTSniperApp") as mock_app_cls:
                        app_main.main()
                        mock_splash.assert_not_called()
                        mock_focus.assert_called_once_with("YT-Sniper")
                        mock_app_cls.assert_not_called()

    def test_modal_and_main_window_reveal_settle_and_rapid_cycles(self) -> None:
        import time as _t
        from yt_sniper.config import AppConfig
        from yt_sniper.engine import YTDLPEngine
        from yt_sniper.ui.app import MIN_WIDTH, YTSniperApp
        from yt_sniper.ui.dialogs import ToolsAndCookiesDialog

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = AppConfig(settings_path=tmp_path / "settings.json")
            app = YTSniperApp(cfg, start_hidden=True)
            app.update()
            try:
                app._start_hidden = False
                app.attributes("-alpha", 1.0)

                def _offscreen_modal(modal) -> None:
                    modal.geometry(f"{modal._modal_w}x{modal._modal_h}+-32000+-32000")

                with patch.object(
                    ToolsAndCookiesDialog,
                    "_center_over_master",
                    autospec=True,
                    side_effect=_offscreen_modal,
                ):
                    dlg = ToolsAndCookiesDialog(
                        app,
                        cfg,
                        YTDLPEngine(cfg),
                        app.ui_call,
                        app.log,
                        app._reload_environment,
                        app.top_bar.select_cookies,
                        app.show_dependency_guide,
                    )
                    dlg.show()
                    self.assertEqual(dlg.state(), "normal")
                    self.assertAlmostEqual(float(dlg.attributes("-alpha")), 0.0, places=2)
                    self.assertIsNotNone(dlg._reveal_after_id)

                    deadline = _t.monotonic() + 0.5
                    while _t.monotonic() < deadline and dlg._reveal_after_id is not None:
                        app.update()
                        _t.sleep(0.01)
                    self.assertAlmostEqual(float(dlg.attributes("-alpha")), 1.0, places=2)
                    self.assertIsNone(dlg._reveal_after_id)
                    self.assertIsNone(dlg._failsafe_reveal_after_id)
                    dlg._finish("close")
                    app.update()

                    # Rapid open -> immediate close before 60ms clears timers cleanly
                    dlg_rapid = ToolsAndCookiesDialog(
                        app,
                        cfg,
                        YTDLPEngine(cfg),
                        app.ui_call,
                        app.log,
                        app._reload_environment,
                        app.top_bar.select_cookies,
                        app.show_dependency_guide,
                    )
                    dlg_rapid.show()
                    self.assertIsNotNone(dlg_rapid._reveal_after_id)
                    dlg_rapid._finish("close")
                    self.assertIsNone(dlg_rapid._reveal_after_id)
                    self.assertIsNone(dlg_rapid._failsafe_reveal_after_id)
                    self.assertIsNone(ToolsAndCookiesDialog._active_instance)
                    end_pump = _t.monotonic() + 0.1
                    while _t.monotonic() < end_pump:
                        app.update()
                        _t.sleep(0.01)

                # Main window withdraw -> deiconify settle-then-reveal
                app.withdraw()
                app.update()
                self.assertTrue(app._was_hidden_or_minimized)
                self.assertAlmostEqual(float(app.attributes("-alpha")), 0.0, places=2)

                app.deiconify()
                self.assertAlmostEqual(float(app.attributes("-alpha")), 0.0, places=2)
                self.assertIsNotNone(app._restore_after_id)

                deadline = _t.monotonic() + 0.5
                while _t.monotonic() < deadline and app._restore_after_id is not None:
                    app.update()
                    _t.sleep(0.01)
                self.assertAlmostEqual(float(app.attributes("-alpha")), 1.0, places=2)
                self.assertIsNone(app._restore_after_id)
                self.assertIsNone(app._restore_failsafe_after_id)

                # Rapid withdraw -> deiconify -> withdraw cancels timers & stays withdrawn at alpha 0.0
                app.withdraw()
                app.deiconify()
                app.withdraw()
                self.assertIsNone(app._restore_after_id)
                self.assertIsNone(app._restore_failsafe_after_id)
                end_pump = _t.monotonic() + 0.1
                while _t.monotonic() < end_pump:
                    app.update()
                    _t.sleep(0.01)
                self.assertEqual(app.state(), "withdrawn")
                self.assertAlmostEqual(float(app.attributes("-alpha")), 0.0, places=2)

                # Subsequent deiconify settles cleanly back to alpha 1.0
                app.deiconify()
                deadline = _t.monotonic() + 0.5
                while _t.monotonic() < deadline and app._restore_after_id is not None:
                    app.update()
                    _t.sleep(0.01)
                self.assertAlmostEqual(float(app.attributes("-alpha")), 1.0, places=2)

                # Child widget <Unmap> event is ignored; root <Unmap> -> <Map> settles cleanly to alpha 1.0
                app._on_root_unmap(type("Evt", (), {"widget": app.url_bar.entry})())
                self.assertAlmostEqual(float(app.attributes("-alpha")), 1.0, places=2)
                self.assertFalse(app._was_hidden_or_minimized)

                with patch.object(app, "state", return_value="iconic"):
                    app._on_root_unmap(type("Evt", (), {"widget": app})())
                self.assertTrue(app._was_hidden_or_minimized)
                self.assertAlmostEqual(float(app.attributes("-alpha")), 0.0, places=2)

                with patch.object(app, "state", return_value="normal"):
                    app._on_root_map(type("Evt", (), {"widget": app})())
                    deadline = _t.monotonic() + 0.5
                    while _t.monotonic() < deadline and app._restore_after_id is not None:
                        app.update()
                        _t.sleep(0.01)
                self.assertAlmostEqual(float(app.attributes("-alpha")), 1.0, places=2)
            finally:
                app._start_hidden = True
                app.on_close()

    def test_audio_ia_labeling_tag_filtering_and_inverted_compat_toggle(self) -> None:
        locales_dir = get_locales_dir()
        uk_data = json.loads((locales_dir / "uk.json").read_text(encoding="utf-8"))
        en_data = json.loads((locales_dir / "en.json").read_text(encoding="utf-8"))
        self.assertEqual(uk_data["lang.ia"], "Інтерлінгва")
        self.assertEqual(en_data["lang.ia"], "Interlingua")
        self.assertEqual(en_data["media.compat_mode"], "Make compatible with non-PC devices")
        self.assertEqual(uk_data["media.compat_mode"], "Зробити сумісним із не-ПК пристроями")

        raw_info = {
            "id": "ia-test",
            "title": "Sample Video",
            "uploader": "Sample Channel",
            "duration": 90,
            "language": "en",
            "formats": [
                {
                    "format_id": "137",
                    "vcodec": "avc1.640028",
                    "acodec": "none",
                    "ext": "mp4",
                    "height": 1080,
                    "fps": 30,
                    "filesize": 20_000_000,
                },
                {
                    "format_id": "248",
                    "vcodec": "vp9",
                    "acodec": "none",
                    "ext": "webm",
                    "height": 1080,
                    "fps": 30,
                    "filesize": 18_000_000,
                },
                {
                    "format_id": "251",
                    "vcodec": "none",
                    "acodec": "opus",
                    "ext": "webm",
                    "language": "en",
                    "format_note": "Original, medium",
                    "abr": 128,
                    "filesize": 1_500_000,
                },
                {
                    "format_id": "140",
                    "vcodec": "none",
                    "acodec": "mp4a.40.2",
                    "ext": "m4a",
                    "language": "en",
                    "format_note": "Original, medium",
                    "abr": 128,
                    "filesize": 1_400_000,
                },
                {
                    "format_id": "250-ia",
                    "vcodec": "none",
                    "acodec": "opus",
                    "ext": "webm",
                    "language": "ia",
                    "format_note": "Interlingua, low, DRC",
                    "abr": 64,
                    "filesize": 700_000,
                },
                {
                    "format_id": "139-ia",
                    "vcodec": "none",
                    "acodec": "mp4a.40.5",
                    "ext": "m4a",
                    "language": "ia",
                    "format_note": "medium, DRC",
                    "abr": 48,
                    "filesize": 550_000,
                },
                {
                    "format_id": "249-ca",
                    "vcodec": "none",
                    "acodec": "opus",
                    "ext": "webm",
                    "language": "ca",
                    "format_note": "Catalan, medium, DRC",
                    "abr": 128,
                    "filesize": 1_200_000,
                },
                {
                    "format_id": "249-zz",
                    "vcodec": "none",
                    "acodec": "opus",
                    "ext": "webm",
                    "language": "zz",
                    "format_note": "low, DRC",
                    "abr": 96,
                    "filesize": 900_000,
                },
            ],
            "subtitles": {
                "en": [{"name": "English", "ext": "vtt"}],
                "uk": [{"name": "Ukrainian", "ext": "vtt"}],
            },
        }

        prev_lang = get_language()
        try:
            set_language("en")
            meta_en = parse_metadata("https://youtu.be/ia-test", raw_info)
            ia_en = next(a for a in meta_en.audio_options if a.language == "ia")
            ca_en = next(a for a in meta_en.audio_options if a.language == "ca")
            zz_en = next(a for a in meta_en.audio_options if a.language == "zz")
            self.assertEqual(ia_en.label, "Interlingua — 64 kbps")
            self.assertNotIn("IA", ia_en.label)
            self.assertEqual(ca_en.label, "Catalan — 128 kbps")
            self.assertEqual(zz_en.label, "ZZ — 96 kbps")
            for opt in (ia_en, ca_en, zz_en):
                self.assertNotIn("medium", opt.label.lower())
                self.assertNotIn("low", opt.label.lower())
                self.assertNotIn("drc", opt.label.lower())

            set_language("uk")
            meta_uk = parse_metadata("https://youtu.be/ia-test", raw_info)
            ia_uk = next(a for a in meta_uk.audio_options if a.language == "ia")
            self.assertEqual(ia_uk.label, "Інтерлінгва — 64 kbps")

            with tempfile.TemporaryDirectory() as td:
                tmp_path = Path(td)
                cfg = AppConfig(settings_path=tmp_path / "settings.json")
                cfg.set_language("en")
                app = YTSniperApp(cfg, start_hidden=True)
                emitted: list[tuple[DownloadJob, bool]] = []
                app.media_card.on_add = lambda job, sep: emitted.append((job, sep))
                try:
                    # Default startup switch state is OFF -> MKV / original codecs (keep_mkv=True)
                    self.assertEqual(app.media_card.mkv_switch.get(), 0)
                    self.assertEqual(
                        app.media_card.mkv_switch.cget("text"),
                        "Make compatible with non-PC devices",
                    )
                    self.assertTrue(app.media_card.get_batch_preset()["keep_mkv"])

                    tok = app.media_card.begin_loading(meta_en.url)
                    app.media_card.show_metadata(tok, parse_metadata(meta_en.url, raw_info))
                    app.update()

                    # Select only the Interlingua track and verify summary + popup live re-labeling
                    ia_idx = next(i for i, a in enumerate(app.media_card.meta.audio_options) if a.language == "ia")
                    for i, var in enumerate(app.media_card.audio_picker._vars):
                        var.set(i == ia_idx)
                    app.media_card.audio_picker._update_summary()
                    self.assertIn("Interlingua", app.media_card.audio_picker.cget("text"))

                    app._on_language_changed("uk")
                    app.update()
                    self.assertIn("Інтерлінгва", app.media_card.audio_picker.cget("text"))
                    self.assertEqual(
                        app.media_card.mkv_switch.cget("text"),
                        "Зробити сумісним із не-ПК пристроями",
                    )
                    app.media_card.audio_picker._toggle_popup()
                    app.update()
                    ia_cb_text = app.media_card.audio_picker._checkboxes[ia_idx][0].cget("text")
                    self.assertIn("Інтерлінгва", ia_cb_text)
                    app.media_card.audio_picker.close_popup()

                    app._on_language_changed("en")
                    app.update()
                    self.assertIn("Interlingua", app.media_card.audio_picker.cget("text"))
                    self.assertEqual(
                        app.media_card.mkv_switch.cget("text"),
                        "Make compatible with non-PC devices",
                    )

                    # Select 1 subtitle so MP4 vs MKV subtitle handling is also verified
                    app.media_card.sub_picker._vars[0].set(True)
                    app.media_card.sub_picker._update_summary()

                    # Toggle OFF (default): keep_mkv=True -> MKV output, no --sub-format srt
                    app.media_card.mkv_switch.deselect()
                    app.media_card._add()
                    job_mkv, sep_mkv = emitted[-1]
                    self.assertTrue(job_mkv.keep_mkv)
                    engine = YTDLPEngine(cfg)
                    fake_env = EnvironmentStatus(
                        yt_dlp_ok=True, ffmpeg_ok=True, ffprobe_ok=True,
                        cookies_ok=False, cookies_path=tmp_path / "cookies.txt", base_dir=tmp_path,
                    )
                    with patch.object(cfg, "check_environment", return_value=fake_env):
                        cmd_mkv = engine.build_download_command(job_mkv, has_separate_audio=sep_mkv)
                    self.assertIn("--merge-output-format", cmd_mkv)
                    self.assertEqual(cmd_mkv[cmd_mkv.index("--merge-output-format") + 1], "mkv")
                    self.assertNotIn("--sub-format", cmd_mkv)

                    # Toggle ON (compat mode): keep_mkv=False -> MP4 output + --sub-format srt
                    app.media_card.mkv_switch.select()
                    self.assertFalse(app.media_card.get_batch_preset()["keep_mkv"])
                    app.media_card._add()
                    job_mp4, sep_mp4 = emitted[-1]
                    self.assertFalse(job_mp4.keep_mkv)
                    with patch.object(cfg, "check_environment", return_value=fake_env):
                        cmd_mp4 = engine.build_download_command(job_mp4, has_separate_audio=sep_mp4)
                    self.assertIn("--merge-output-format", cmd_mp4)
                    self.assertEqual(cmd_mp4[cmd_mp4.index("--merge-output-format") + 1], "mp4")
                    self.assertIn("--sub-format", cmd_mp4)
                    self.assertEqual(cmd_mp4[cmd_mp4.index("--sub-format") + 1], "srt")
                finally:
                    app.on_close()
        finally:
            set_language(prev_lang)

    def test_url_clear_placeholder_clean_audio_header_and_no_duplicate_original(self) -> None:
        raw_info = {
            "id": "orig-test",
            "title": "Original Track Test",
            "uploader": "Channel",
            "duration": 120,
            "language": "uk",
            "formats": [
                {
                    "format_id": "137",
                    "vcodec": "avc1.640028",
                    "acodec": "none",
                    "ext": "mp4",
                    "height": 1080,
                    "fps": 30,
                },
                {
                    "format_id": "251-uk",
                    "vcodec": "none",
                    "acodec": "opus",
                    "ext": "webm",
                    "language": "uk",
                    "format_note": "Ukrainian (Original), medium",
                    "abr": 128,
                },
                {
                    "format_id": "251-en",
                    "vcodec": "none",
                    "acodec": "opus",
                    "ext": "webm",
                    "language": "en",
                    "format_note": "English, medium",
                    "abr": 128,
                },
                {
                    "format_id": "251-ca",
                    "vcodec": "none",
                    "acodec": "opus",
                    "ext": "webm",
                    "language": "ca",
                    "format_note": "Catalan (Original, default), medium, DRC",
                    "abr": 128,
                },
            ],
            "subtitles": {},
        }
        ca_orig_info = {
            "id": "ca-orig",
            "title": "Catalan Orig",
            "uploader": "Channel",
            "duration": 60,
            "language": "ca",
            "formats": raw_info["formats"],
            "subtitles": {},
        }

        prev_lang = get_language()
        try:
            set_language("en")
            meta_uk = parse_metadata("https://youtu.be/orig-test", raw_info)
            uk_opt = next(a for a in meta_uk.audio_options if a.language == "uk")
            self.assertEqual(uk_opt.label, "Ukrainian (Original) — 128 kbps")
            self.assertEqual(uk_opt.label.count("Original"), 1)

            meta_ca = parse_metadata("https://youtu.be/ca-orig", ca_orig_info)
            ca_opt = next(a for a in meta_ca.audio_options if a.language == "ca")
            self.assertEqual(ca_opt.label, "Catalan (Original) — 128 kbps")
            self.assertEqual(ca_opt.label.count("Original"), 1)

            # Direct formatting checks when label/note already indicate original track
            self.assertEqual(
                format_audio_track_label(
                    AudioTrackOption("Ukrainian (Original)", "", "Original", "251", None)
                ),
                "Ukrainian (Original)",
            )
            self.assertEqual(
                format_audio_track_label(
                    AudioTrackOption("Українська (Оригінал)", "", "Original", "251", None)
                ),
                "Українська (Оригінал)",
            )
            self.assertEqual(
                format_audio_track_label(
                    AudioTrackOption("", "", "Original", "251", None, note_label="Ukrainian (Original)")
                ),
                "Ukrainian (Original)",
            )

            # Clear ("×") vs URL input & clean audio popup header in UK and EN
            with tempfile.TemporaryDirectory() as td:
                tmp_path = Path(td)
                cfg = AppConfig(settings_path=tmp_path / "settings.json")
                cfg.set_language("uk")
                app = YTSniperApp(cfg, start_hidden=True)
                try:
                    app.url_bar.entry.focus_set()
                    app.url_bar._set_text("https://youtu.be/orig-test")
                    tok = app.media_card.begin_loading(meta_uk.url)
                    app.media_card.show_metadata(tok, meta_uk)
                    app.update()

                    # Clicking "×" (reset_preview) displays true placeholder immediately
                    app.media_card.reset_btn.invoke()
                    app.update()
                    self.assertTrue(app.url_bar.entry._placeholder_text_active)
                    self.assertEqual(app.url_bar.entry._entry.get(), t("url.placeholder"))
                    self.assertEqual(app.url_bar.entry.get(), "")

                    # Switching language while cleared updates visible placeholder in place
                    app._on_language_changed("en")
                    app.update()
                    self.assertTrue(app.url_bar.entry._placeholder_text_active)
                    self.assertEqual(app.url_bar.entry._entry.get(), t("url.placeholder"))
                    self.assertEqual(app.url_bar.entry.get(), "")
                    app._on_language_changed("uk")
                    app.update()
                    self.assertTrue(app.url_bar.entry._placeholder_text_active)
                    self.assertEqual(app.url_bar.entry._entry.get(), t("url.placeholder"))

                    # Pasting after "×" clears placeholder and yields ONLY the pasted URL
                    with patch("yt_sniper.ui.url_bar.get_clipboard_text", return_value="https://youtu.be/new12345678"):
                        app.url_bar._paste_into_entry()
                    app.update()
                    self.assertFalse(app.url_bar.entry._placeholder_text_active)
                    self.assertEqual(app.url_bar.entry.get(), "https://youtu.be/new12345678")
                    self.assertEqual(app.url_bar.entry._entry.get(), "https://youtu.be/new12345678")

                    # Focusing after "×" clears placeholder and typing yields ONLY the typed URL
                    app.media_card.reset_preview()
                    app.update()
                    self.assertTrue(app.url_bar.entry._placeholder_text_active)
                    app.url_bar.entry._entry_focus_in()
                    self.assertFalse(app.url_bar.entry._placeholder_text_active)
                    self.assertEqual(app.url_bar.entry._entry.get(), "")
                    app.url_bar.entry._entry.insert("end", "https://youtu.be/typed987654")
                    self.assertEqual(app.url_bar.entry.get(), "https://youtu.be/typed987654")
                    self.assertEqual(app.url_bar.entry._entry.get(), "https://youtu.be/typed987654")

                    # Printable KeyPress guard deactivates placeholder even without FocusIn
                    app.media_card.reset_preview()
                    app.update()
                    self.assertTrue(app.url_bar.entry._placeholder_text_active)
                    app.url_bar._on_entry_key_press(type("Evt", (), {"char": "h"})())
                    self.assertFalse(app.url_bar.entry._placeholder_text_active)
                    self.assertEqual(app.url_bar.entry._entry.get(), "")

                    # Audio tracks popup header is clean without truncated default hint
                    tok2 = app.media_card.begin_loading(meta_uk.url)
                    app.media_card.show_metadata(tok2, meta_uk)
                    app.update()
                    app.media_card.audio_picker._toggle_popup()
                    app.update()
                    self.assertEqual(app.media_card.audio_picker._title, "Аудіодоріжки")
                    self.assertNotIn("1-ша", app.media_card.audio_picker._title)
                    app.media_card.audio_picker.close_popup()

                    app._on_language_changed("en")
                    app.update()
                    self.assertEqual(app.media_card.audio_picker._title, "Audio Tracks")
                    self.assertNotIn("1st", app.media_card.audio_picker._title)
                finally:
                    app.on_close()
        finally:
            set_language(prev_lang)

    def test_audio_auto_dub_ai_badge_localized_and_no_duplicates(self) -> None:
        locales_dir = get_locales_dir()
        for code, expected_badge in (
            ("en", "AI"),
            ("uk", "ШІ"),
            ("de", "KI"),
            ("es", "IA"),
            ("tr", "YZ"),
        ):
            data = json.loads((locales_dir / f"{code}.json").read_text(encoding="utf-8"))
            self.assertEqual(data["media.audio_ai_badge"], expected_badge)

        raw_info = {
            "id": "autodub-test",
            "title": "Auto-Dubbed Video",
            "uploader": "Creator",
            "duration": 180,
            "language": "en",
            "formats": [
                {
                    "format_id": "137",
                    "vcodec": "avc1.640028",
                    "acodec": "none",
                    "ext": "mp4",
                    "height": 1080,
                    "fps": 30,
                },
                {
                    "format_id": "251-en",
                    "vcodec": "none",
                    "acodec": "opus",
                    "ext": "webm",
                    "language": "en",
                    "format_note": "English original, medium",
                    "abr": 128,
                },
                {
                    "format_id": "251-es-human",
                    "vcodec": "none",
                    "acodec": "opus",
                    "ext": "webm",
                    "language": "es",
                    "format_note": "Spanish (dubbed), medium",
                    "abr": 128,
                },
                {
                    "format_id": "251-es-auto",
                    "vcodec": "none",
                    "acodec": "opus",
                    "ext": "webm",
                    "language": "es",
                    "format_note": "Spanish (dubbed-auto), medium",
                    "abr": 128,
                },
                {
                    "format_id": "250-ia-auto",
                    "vcodec": "none",
                    "acodec": "opus",
                    "ext": "webm",
                    "language": "ia",
                    "format_note": "Interlingua dubbed-auto, low, DRC",
                    "abr": 64,
                },
                {
                    "format_id": "251-dubbed-auto",
                    "vcodec": "none",
                    "acodec": "opus",
                    "ext": "webm",
                    "language": "ca",
                    "format_note": "Catalan, medium, DRC",
                    "abr": 128,
                },
            ],
            "subtitles": {},
        }

        prev_lang = get_language()
        try:
            set_language("en")
            meta_en = parse_metadata("https://youtu.be/autodub-test", raw_info)
            es_tracks = [a for a in meta_en.audio_options if a.language == "es"]
            self.assertEqual(len(es_tracks), 2)
            self.assertFalse(es_tracks[0].is_auto_dub)
            self.assertEqual(es_tracks[0].label, "Spanish — 128 kbps")
            self.assertNotIn("dubbed", es_tracks[0].label.lower())
            self.assertTrue(es_tracks[1].is_auto_dub)
            self.assertEqual(es_tracks[1].label, "Spanish (AI) — 128 kbps")
            self.assertNotIn("dubbed-auto", es_tracks[1].label.lower())

            en_orig = next(a for a in meta_en.audio_options if a.language == "en")
            self.assertEqual(en_orig.label, "English (Original) — 128 kbps")

            ia_en = next(a for a in meta_en.audio_options if a.language == "ia")
            self.assertTrue(ia_en.is_auto_dub)
            self.assertEqual(ia_en.label, "Interlingua (AI) — 64 kbps")

            ca_en = next(a for a in meta_en.audio_options if a.language == "ca")
            self.assertTrue(ca_en.is_auto_dub)
            self.assertEqual(ca_en.label, "Catalan (AI) — 128 kbps")

            set_language("uk")
            meta_uk = parse_metadata("https://youtu.be/autodub-test", raw_info)
            es_auto_uk = next(a for a in meta_uk.audio_options if a.language == "es" and a.is_auto_dub)
            ia_uk = next(a for a in meta_uk.audio_options if a.language == "ia")
            self.assertEqual(es_auto_uk.label, "Іспанська (ШІ) — 128 kbps")
            self.assertEqual(ia_uk.label, "Інтерлінгва (ШІ) — 64 kbps")

            set_language("es")
            meta_es = parse_metadata("https://youtu.be/autodub-test", raw_info)
            ia_es = next(a for a in meta_es.audio_options if a.language == "ia")
            self.assertEqual(ia_es.label, "Interlingua (IA) — 64 kbps")

            # Direct formatting never duplicates AI/ШІ badges
            set_language("en")
            self.assertEqual(
                format_audio_track_label(
                    AudioTrackOption("Spanish (AI)", "", "Dubbed", "251", None, is_auto_dub=True)
                ),
                "Spanish (AI)",
            )
            set_language("uk")
            self.assertEqual(
                format_audio_track_label(
                    AudioTrackOption("Іспанська (ШІ)", "", "Dubbed", "251", None, is_auto_dub=True)
                ),
                "Іспанська (ШІ)",
            )

            # Live UI language switching in MediaCard updates summary & popup checkbox dynamically
            with tempfile.TemporaryDirectory() as td:
                tmp_path = Path(td)
                cfg = AppConfig(settings_path=tmp_path / "settings.json")
                cfg.set_language("en")
                app = YTSniperApp(cfg, start_hidden=True)
                try:
                    set_language("en")
                    tok = app.media_card.begin_loading(meta_en.url)
                    app.media_card.show_metadata(tok, parse_metadata(meta_en.url, raw_info))
                    app.update()

                    auto_idx = next(
                        i for i, a in enumerate(app.media_card.meta.audio_options)
                        if a.language == "ia" and a.is_auto_dub
                    )
                    for i, var in enumerate(app.media_card.audio_picker._vars):
                        var.set(i == auto_idx)
                    app.media_card.audio_picker._update_summary()
                    self.assertIn("Interlingua (AI)", app.media_card.audio_picker.cget("text"))
                    self.assertNotIn("dubbed-auto", app.media_card.audio_picker.cget("text").lower())

                    app._on_language_changed("uk")
                    app.update()
                    self.assertIn("Інтерлінгва (ШІ)", app.media_card.audio_picker.cget("text"))
                    app.media_card.audio_picker._toggle_popup()
                    app.update()
                    cb_uk = app.media_card.audio_picker._checkboxes[auto_idx][0].cget("text")
                    self.assertIn("Інтерлінгва (ШІ)", cb_uk)
                    self.assertEqual(cb_uk.count("ШІ"), 1)
                    app.media_card.audio_picker.close_popup()

                    app._on_language_changed("de")
                    app.update()
                    self.assertIn("Interlingua (KI)", app.media_card.audio_picker.cget("text"))

                    app._on_language_changed("en")
                    app.update()
                    self.assertIn("Interlingua (AI)", app.media_card.audio_picker.cget("text"))
                finally:
                    app.on_close()
        finally:
            set_language(prev_lang)

    def test_pjDwgHgp4co_hls_auto_dub_propagates_to_dash_english_track(self) -> None:
        pj_info = {
            "id": "pjDwgHgp4co",
            "title": "pjDwgHgp4co Multi-Track Test",
            "uploader": "Channel",
            "duration": 240,
            "language": "uk",
            "formats": [
                {
                    "format_id": "137",
                    "vcodec": "avc1.640028",
                    "acodec": "none",
                    "ext": "mp4",
                    "height": 1080,
                    "fps": 30,
                },
                # Original UK track (HLS + DASH)
                {
                    "format_id": "233-1",
                    "vcodec": "none",
                    "acodec": None,
                    "audio_ext": "mp4",
                    "resolution": "audio only",
                    "protocol": "m3u8_native",
                    "language": "uk",
                    "format_note": "Ukrainian - original",
                },
                {
                    "format_id": "140-1",
                    "vcodec": "none",
                    "acodec": "mp4a.40.2",
                    "ext": "m4a",
                    "protocol": "https",
                    "language": "uk",
                    "format_note": "medium",
                    "abr": 129,
                },
                {
                    "format_id": "251-1",
                    "vcodec": "none",
                    "acodec": "opus",
                    "ext": "webm",
                    "protocol": "https",
                    "language": "uk",
                    "format_note": "medium",
                    "abr": 129,
                },
                # Auto-dubbed English: HLS 233-0 (acodec=None) & 234-0 with en-US + dubbed-auto,
                # paired with DASH 140/251 carrying bare language="en" & format_note="medium"
                {
                    "format_id": "233-0",
                    "vcodec": "none",
                    "acodec": None,
                    "audio_ext": "mp4",
                    "resolution": "audio only",
                    "protocol": "m3u8_native",
                    "language": "en-US",
                    "format_note": "American English - dubbed-auto (default)",
                },
                {
                    "format_id": "234-0",
                    "vcodec": "none",
                    "acodec": "mp4a.40.2",
                    "ext": "mp4",
                    "protocol": "m3u8_native",
                    "language": "en-US",
                    "format_note": "American English - dubbed-auto (default)",
                    "abr": 128,
                },
                {
                    "format_id": "140",
                    "vcodec": "none",
                    "acodec": "mp4a.40.2",
                    "ext": "m4a",
                    "protocol": "https",
                    "language": "en",
                    "format_note": "medium",
                    "abr": 129,
                },
                {
                    "format_id": "251",
                    "vcodec": "none",
                    "acodec": "opus",
                    "ext": "webm",
                    "protocol": "https",
                    "language": "en",
                    "format_note": "medium",
                    "abr": 129,
                },
                # Explicit human dub in Spanish alongside an auto-dub track slot
                {
                    "format_id": "233-2",
                    "vcodec": "none",
                    "acodec": None,
                    "audio_ext": "mp4",
                    "resolution": "audio only",
                    "protocol": "m3u8_native",
                    "language": "es",
                    "format_note": "Spanish - dubbed",
                },
                {
                    "format_id": "251-2",
                    "vcodec": "none",
                    "acodec": "opus",
                    "ext": "webm",
                    "protocol": "https",
                    "language": "es",
                    "format_note": "Spanish - dubbed, medium",
                    "abr": 128,
                },
            ],
            "subtitles": {},
        }

        # Variant 2: ONLY 233-0 (acodec=None) carries dubbed-auto alongside DASH en-US formats
        pj_only_233_variant = {
            "id": "pjDwgHgp4co-233only",
            "title": "pjDwgHgp4co 233-only Test",
            "uploader": "Channel",
            "duration": 240,
            "language": "uk",
            "formats": [
                fmt for fmt in pj_info["formats"] if fmt["format_id"] != "234-0"
            ],
            "subtitles": {},
        }
        for fmt in pj_only_233_variant["formats"]:
            if fmt["format_id"] in ("140", "251"):
                fmt["language"] = "en-US"

        prev_lang = get_language()
        try:
            set_language("uk")
            meta_uk = parse_metadata("https://youtu.be/pjDwgHgp4co", pj_info)
            en_opts_uk = [a for a in meta_uk.audio_options if a.language.lower().startswith("en")]
            self.assertEqual(len(en_opts_uk), 1)
            en_uk = en_opts_uk[0]
            self.assertTrue(en_uk.is_auto_dub)
            self.assertIn(en_uk.best_format_id, ("140", "251"))
            self.assertEqual(en_uk.m4a_format_id, "140")
            self.assertEqual(en_uk.label, "Англійська (ШІ) — 129 kbps")

            uk_orig = next(a for a in meta_uk.audio_options if a.language == "uk")
            self.assertEqual(uk_orig.label, "Українська (Оригінал) — 129 kbps")

            es_uk = next(a for a in meta_uk.audio_options if a.language == "es")
            self.assertFalse(es_uk.is_auto_dub)
            self.assertEqual(es_uk.label, "Іспанська — 128 kbps")
            self.assertNotIn("dubbed", es_uk.label.lower())

            # Check variant where only acodec=None HLS 233-0 has dubbed-auto
            meta_233_uk = parse_metadata("https://youtu.be/pjDwgHgp4co", pj_only_233_variant)
            en_233_uk = next(a for a in meta_233_uk.audio_options if a.language.lower().startswith("en"))
            self.assertTrue(en_233_uk.is_auto_dub)
            self.assertEqual(en_233_uk.label, "Англійська (ШІ) — 129 kbps")

            set_language("en")
            meta_en = parse_metadata("https://youtu.be/pjDwgHgp4co", pj_info)
            uk_orig_en = next(a for a in meta_en.audio_options if a.language == "uk")
            self.assertEqual(uk_orig_en.label, "Ukrainian (Original) — 129 kbps")
            en_opts_en = [a for a in meta_en.audio_options if a.language.lower().startswith("en")]
            self.assertEqual(len(en_opts_en), 1)
            self.assertEqual(en_opts_en[0].label, "English (AI) — 129 kbps")
            self.assertNotIn("dubbed-auto", en_opts_en[0].label.lower())

            meta_233_en = parse_metadata("https://youtu.be/pjDwgHgp4co", pj_only_233_variant)
            en_233_en = next(a for a in meta_233_en.audio_options if a.language.lower().startswith("en"))
            self.assertEqual(en_233_en.label, "English (AI) — 129 kbps")
        finally:
            set_language(prev_lang)

    def test_localized_audio_subtitle_languages_original_marker_and_runtime_switch(self) -> None:
        raw_info = {
            "id": "loc-tracks",
            "title": "Localized Tracks",
            "uploader": "Channel",
            "duration": 180,
            "language": "uk",
            "formats": [
                {
                    "format_id": "137",
                    "vcodec": "avc1.640028",
                    "acodec": "none",
                    "ext": "mp4",
                    "height": 1080,
                    "fps": 30,
                },
                {
                    "format_id": "251-uk",
                    "vcodec": "none",
                    "acodec": "opus",
                    "ext": "webm",
                    "language": "uk",
                    "format_note": "Ukrainian (Original), medium",
                    "abr": 128,
                },
                {
                    "format_id": "251-en",
                    "vcodec": "none",
                    "acodec": "opus",
                    "ext": "webm",
                    "language": "en",
                    "format_note": "American English - dubbed-auto (default)",
                    "abr": 128,
                },
                {
                    "format_id": "251-de",
                    "vcodec": "none",
                    "acodec": "opus",
                    "ext": "webm",
                    "language": "de",
                    "format_note": "German, medium",
                    "abr": 128,
                },
                {
                    "format_id": "251-fr",
                    "vcodec": "none",
                    "acodec": "opus",
                    "ext": "webm",
                    "language": "fr",
                    "format_note": "French, medium",
                    "abr": 128,
                },
            ],
            "subtitles": {
                "en": [{"name": "English", "ext": "vtt"}],
                "uk": [{"name": "Ukrainian", "ext": "vtt"}],
                "de": [{"name": "German", "ext": "vtt"}],
                "es-419": [{"name": "Spanish", "ext": "vtt"}],
            },
        }

        prev_lang = get_language()
        try:
            for code, expected_orig in (
                ("en", "Original"),
                ("uk", "Оригінал"),
                ("es", "Original"),
                ("pt_BR", "Original"),
                ("hi", "मूल"),
                ("id", "Asli"),
                ("tr", "Orijinal"),
                ("pl", "Oryginał"),
                ("de", "Original"),
            ):
                set_language(code)
                self.assertEqual(t("media.audio_original"), expected_orig)
                self.assertTrue(get_localized_language_name("uk"))

            set_language("uk")
            meta_uk = parse_metadata("https://youtu.be/loc-tracks", raw_info)
            a_uk = {a.language: a.label for a in meta_uk.audio_options}
            s_uk = {s.lang_code: s.label for s in meta_uk.subtitles}
            self.assertEqual(a_uk["uk"], "Українська (Оригінал) — 128 kbps")
            self.assertEqual(a_uk["en"], "Англійська (ШІ) — 128 kbps")
            self.assertEqual(a_uk["de"], "Німецька — 128 kbps")
            self.assertEqual(s_uk["uk"], "Українська (uk)")
            self.assertEqual(s_uk["en"], "Англійська (en)")
            self.assertEqual(s_uk["de"], "Німецька (de)")
            self.assertEqual(s_uk["es-419"], "Іспанська (es-419)")

            set_language("de")
            meta_de = parse_metadata("https://youtu.be/loc-tracks", raw_info)
            a_de = {a.language: a.label for a in meta_de.audio_options}
            s_de = {s.lang_code: s.label for s in meta_de.subtitles}
            self.assertEqual(a_de["uk"], "Ukrainisch (Original) — 128 kbps")
            self.assertEqual(a_de["en"], "Englisch (KI) — 128 kbps")
            self.assertEqual(a_de["de"], "Deutsch — 128 kbps")
            self.assertEqual(s_de["uk"], "Ukrainisch (uk)")
            self.assertEqual(s_de["en"], "Englisch (en)")
            self.assertEqual(s_de["de"], "Deutsch (de)")

            set_language("pl")
            meta_pl = parse_metadata("https://youtu.be/loc-tracks", raw_info)
            uk_pl = next(a for a in meta_pl.audio_options if a.language == "uk")
            self.assertEqual(uk_pl.label, "Ukraiński (Oryginał) — 128 kbps")

            set_language("tr")
            meta_tr = parse_metadata("https://youtu.be/loc-tracks", raw_info)
            uk_tr = next(a for a in meta_tr.audio_options if a.language == "uk")
            en_tr = next(a for a in meta_tr.audio_options if a.language == "en")
            self.assertEqual(uk_tr.label, "Ukraynaca (Orijinal) — 128 kbps")
            self.assertEqual(en_tr.label, "İngilizce (YZ) — 128 kbps")

            # No duplicate (Оригінал)/(Original) markers
            set_language("uk")
            self.assertEqual(
                format_audio_track_label(AudioTrackOption("Українська (Оригінал)", "", "Original", "251", None)),
                "Українська (Оригінал)",
            )
            set_language("en")
            self.assertEqual(
                format_audio_track_label(AudioTrackOption("Ukrainian (Original)", "", "Original", "251", None)),
                "Ukrainian (Original)",
            )

            # Runtime UI language switch refreshes both audio_picker and sub_picker dynamically
            with tempfile.TemporaryDirectory() as td:
                tmp_path = Path(td)
                cfg = AppConfig(settings_path=tmp_path / "settings.json")
                cfg.set_language("en")
                app = YTSniperApp(cfg, start_hidden=True)
                try:
                    set_language("en")
                    tok = app.media_card.begin_loading(raw_info["id"])
                    app.media_card.show_metadata(tok, parse_metadata("https://youtu.be/loc-tracks", raw_info))
                    app.update()

                    # Check default 1st audio (uk Original) and 1st sub (uk)
                    self.assertIn("Ukrainian (Original)", app.media_card.audio_picker.cget("text"))
                    de_sub_idx = next(i for i, s in enumerate(app.media_card.meta.subtitles) if s.lang_code == "de")
                    app.media_card.sub_picker._vars[de_sub_idx].set(True)
                    app.media_card.sub_picker._update_summary()
                    self.assertIn("German (de)", app.media_card.sub_picker.cget("text"))

                    app._on_language_changed("uk")
                    app.update()
                    self.assertIn("Українська (Оригінал)", app.media_card.audio_picker.cget("text"))
                    self.assertIn("Німецька (de)", app.media_card.sub_picker.cget("text"))
                    app.media_card.sub_picker._toggle_popup()
                    app.update()
                    self.assertEqual(
                        app.media_card.sub_picker._checkboxes[de_sub_idx][0].cget("text"),
                        "Німецька (de)",
                    )
                    app.media_card.sub_picker.close_popup()

                    app._on_language_changed("de")
                    app.update()
                    self.assertIn("Ukrainisch (Original)", app.media_card.audio_picker.cget("text"))
                    self.assertIn("Deutsch (de)", app.media_card.sub_picker.cget("text"))

                    app._on_language_changed("en")
                    app.update()
                    self.assertIn("Ukrainian (Original)", app.media_card.audio_picker.cget("text"))
                    self.assertIn("German (de)", app.media_card.sub_picker.cget("text"))
                    self.assertEqual(
                        format_subtitle_track_label(SubtitleTrackOption("en", "", False, "English")),
                        "English (en)",
                    )
                finally:
                    app.on_close()
        finally:
            set_language(prev_lang)

    def test_no_duplicate_language_rows_for_dubbed_hls_and_dash_formats(self) -> None:
        raw_info = {
            "id": "dedup-dubbed",
            "title": "Dubbed HLS + DASH Consolidation",
            "uploader": "Channel",
            "duration": 200,
            "language": "uk",
            "formats": [
                {
                    "format_id": "137",
                    "vcodec": "avc1.640028",
                    "acodec": "none",
                    "ext": "mp4",
                    "height": 1080,
                    "fps": 30,
                },
                # Original Ukrainian
                {
                    "format_id": "233-1",
                    "vcodec": "none",
                    "acodec": None,
                    "audio_ext": "mp4",
                    "resolution": "audio only",
                    "protocol": "m3u8_native",
                    "language": "uk",
                    "format_note": "Ukrainian - original",
                },
                {
                    "format_id": "251-1",
                    "vcodec": "none",
                    "acodec": "opus",
                    "ext": "webm",
                    "protocol": "https",
                    "language": "uk",
                    "format_note": "medium",
                    "abr": 129,
                },
                # Dutch: HLS 233-2 (dubbed, abr=None) + DASH 140-2/251-2 (medium, abr=129) -> must be 1 option
                {
                    "format_id": "233-2",
                    "vcodec": "none",
                    "acodec": None,
                    "audio_ext": "mp4",
                    "resolution": "audio only",
                    "protocol": "m3u8_native",
                    "language": "nl",
                    "format_note": "Dutch - dubbed",
                },
                {
                    "format_id": "140-2",
                    "vcodec": "none",
                    "acodec": "mp4a.40.2",
                    "ext": "m4a",
                    "protocol": "https",
                    "language": "nl",
                    "format_note": "medium",
                    "abr": 128,
                },
                {
                    "format_id": "251-2",
                    "vcodec": "none",
                    "acodec": "opus",
                    "ext": "webm",
                    "protocol": "https",
                    "language": "nl",
                    "format_note": "medium",
                    "abr": 129,
                },
                # Spanish: human dub (es-ES + es) AND AI auto-dub (es-419 dubbed-auto) -> 2 options
                {
                    "format_id": "233-3",
                    "vcodec": "none",
                    "acodec": None,
                    "audio_ext": "mp4",
                    "resolution": "audio only",
                    "protocol": "m3u8_native",
                    "language": "es-ES",
                    "format_note": "Spanish - dubbed",
                },
                {
                    "format_id": "251-3",
                    "vcodec": "none",
                    "acodec": "opus",
                    "ext": "webm",
                    "protocol": "https",
                    "language": "es",
                    "format_note": "medium",
                    "abr": 128,
                },
                {
                    "format_id": "233-4",
                    "vcodec": "none",
                    "acodec": None,
                    "audio_ext": "mp4",
                    "resolution": "audio only",
                    "protocol": "m3u8_native",
                    "language": "es-419",
                    "format_note": "Spanish - dubbed-auto",
                },
                {
                    "format_id": "251-4",
                    "vcodec": "none",
                    "acodec": "opus",
                    "ext": "webm",
                    "protocol": "https",
                    "language": "es-419",
                    "format_note": "Spanish - dubbed-auto, medium",
                    "abr": 128,
                },
                # English: AI auto-dub + Audio Description -> 2 distinct options
                {
                    "format_id": "233-0",
                    "vcodec": "none",
                    "acodec": None,
                    "audio_ext": "mp4",
                    "resolution": "audio only",
                    "protocol": "m3u8_native",
                    "language": "en-US",
                    "format_note": "American English - dubbed-auto (default)",
                },
                {
                    "format_id": "251",
                    "vcodec": "none",
                    "acodec": "opus",
                    "ext": "webm",
                    "protocol": "https",
                    "language": "en",
                    "format_note": "medium",
                    "abr": 129,
                },
                {
                    "format_id": "251-ad",
                    "vcodec": "none",
                    "acodec": "opus",
                    "ext": "webm",
                    "protocol": "https",
                    "language": "en",
                    "format_note": "English - descriptive, medium",
                    "abr": 64,
                },
            ],
            "subtitles": {},
        }

        prev_lang = get_language()
        try:
            set_language("uk")
            meta_uk = parse_metadata("https://youtu.be/dedup-dubbed", raw_info)

            nl_uk = [a for a in meta_uk.audio_options if a.language.lower().startswith("nl")]
            self.assertEqual(len(nl_uk), 1)
            self.assertEqual(nl_uk[0].label, "Нідерландська — 129 kbps")
            self.assertEqual(nl_uk[0].best_format_id, "251-2")
            self.assertEqual(nl_uk[0].m4a_format_id, "140-2")

            es_uk = [a for a in meta_uk.audio_options if a.language.lower().startswith("es")]
            self.assertEqual(len(es_uk), 2)
            self.assertFalse(es_uk[0].is_auto_dub)
            self.assertEqual(es_uk[0].label, "Іспанська — 128 kbps")
            self.assertEqual(es_uk[0].best_format_id, "251-3")
            self.assertTrue(es_uk[1].is_auto_dub)
            self.assertEqual(es_uk[1].label, "Іспанська (ШІ) — 128 kbps")
            self.assertEqual(es_uk[1].best_format_id, "251-4")

            uk_orig = [a for a in meta_uk.audio_options if a.language.lower().startswith("uk")]
            self.assertEqual(len(uk_orig), 1)
            self.assertEqual(uk_orig[0].label, "Українська (Оригінал) — 129 kbps")

            en_uk = [a for a in meta_uk.audio_options if a.language.lower().startswith("en")]
            self.assertEqual(len(en_uk), 2)
            self.assertEqual([a.label for a in en_uk], [
                "Англійська (Audio Description) — 64 kbps",
                "Англійська (ШІ) — 129 kbps",
            ])

            set_language("en")
            meta_en = parse_metadata("https://youtu.be/dedup-dubbed", raw_info)
            nl_en = [a for a in meta_en.audio_options if a.language.lower().startswith("nl")]
            self.assertEqual(len(nl_en), 1)
            self.assertEqual(nl_en[0].label, "Dutch — 129 kbps")
        finally:
            set_language(prev_lang)

    def test_url_bar_blocks_non_url_pastes_and_submits(self) -> None:
        # 1. Helper-level YouTube normalization & validation checks
        valid_pairs = [
            ("https://youtu.be/dQw4w9WgXcQ", "https://youtu.be/dQw4w9WgXcQ"),
            ("youtu.be/G7ECpIyXC2Y?si=OGdO79tR4z1NGWyY", "https://youtu.be/G7ECpIyXC2Y?si=OGdO79tR4z1NGWyY"),
            ("https://m.youtube.com/watch?v=G7ECpIyXC2Y", "https://m.youtube.com/watch?v=G7ECpIyXC2Y"),
            ("m.youtube.com/watch?v=G7ECpIyXC2Y", "https://m.youtube.com/watch?v=G7ECpIyXC2Y"),
            ("www.youtube.com/watch?v=dQw4w9WgXcQ", "https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
            ("youtube.com/shorts/abcdefghijk", "https://youtube.com/shorts/abcdefghijk"),
            ("youtube.com/live/dQw4w9WgXcQ", "https://youtube.com/live/dQw4w9WgXcQ"),
            ("https://www.youtube.com/playlist?list=PL1234567890", "https://www.youtube.com/playlist?list=PL1234567890"),
            ("youtube.com/playlist?list=PL1234567890", "https://youtube.com/playlist?list=PL1234567890"),
            ("music.youtube.com/watch?v=dQw4w9WgXcQ", "https://music.youtube.com/watch?v=dQw4w9WgXcQ"),
        ]
        for raw_u, expected_u in valid_pairs:
            self.assertTrue(is_valid_youtube_url(raw_u), f"Expected valid YouTube URL: {raw_u!r}")
            self.assertEqual(normalize_youtube_url(raw_u), expected_u)
            self.assertEqual(parse_valid_url_input(f"  {raw_u}  "), [expected_u])

        self.assertEqual(
            parse_valid_url_input("youtu.be/G7ECpIyXC2Y?si=OGdO79tR4z1NGWyY\nm.youtube.com/watch?v=dQw4w9WgXcQ"),
            [
                "https://youtu.be/G7ECpIyXC2Y?si=OGdO79tR4z1NGWyY",
                "https://m.youtube.com/watch?v=dQw4w9WgXcQ",
            ],
        )
        self.assertEqual(
            extract_urls("youtu.be/G7ECpIyXC2Y?si=OGdO79tR4z1NGWyY m.youtube.com/watch?v=dQw4w9WgXcQ"),
            [
                "https://youtu.be/G7ECpIyXC2Y?si=OGdO79tR4z1NGWyY",
                "https://m.youtube.com/watch?v=dQw4w9WgXcQ",
            ],
        )

        invalid_samples = [
            "",
            "just some random text",
            "hello world",
            "https://vimeo.com/123456789",
            "https://google.com",
            "https://youtube.com",
            "youtube.com/",
            "youtu.be/",
            "ftp://youtube.com/watch?v=dQw4w9WgXcQ",
            "javascript:alert(1)",
            "https://youtu.be/dQw4w9WgXcQ some extra prose",
            "Line 1: Traceback (most recent call last):\nLine 2: File \"app.py\"\nhttps://youtu.be/dQw4w9WgXcQ",
        ]
        for sample in invalid_samples:
            self.assertFalse(is_valid_youtube_url(sample), f"Expected invalid YouTube URL: {sample!r}")
            self.assertIsNone(normalize_youtube_url(sample))
            self.assertEqual(parse_valid_url_input(sample), [], f"Expected empty parse for: {sample!r}")

        # 2. UI-level validation & schemeless normalization inside UrlBar
        prev_lang = get_language()
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            cfg = AppConfig(settings_path=tmp_path / "settings.json")
            cfg.set_language("en")
            app = YTSniperApp(cfg, start_hidden=True)
            try:
                with patch.object(app.url_bar, "on_fetch") as mock_fetch, patch.object(
                    app.url_bar, "on_add_batch"
                ) as mock_batch:
                    # Multi-line log paste is blocked cleanly without inserting into entry
                    multiline_log = "2026-12-17 ERROR failed\nTraceback line 2\nDetails here"
                    with patch("yt_sniper.ui.url_bar.get_clipboard_text", return_value=multiline_log):
                        res = app.url_bar._paste_into_entry()
                    app.update()
                    self.assertEqual(res, "break")
                    self.assertEqual(app.url_bar.entry.get(), "")
                    self.assertTrue(app.url_bar.entry._placeholder_text_active)
                    self.assertEqual(app.url_bar.validation_lbl.cget("text"), t("url.invalid_input"))
                    mock_fetch.assert_not_called()
                    mock_batch.assert_not_called()

                    # Live language switch updates displayed validation error
                    app._on_language_changed("uk")
                    app.update()
                    self.assertEqual(app.url_bar.validation_lbl.cget("text"), "Введіть коректний http(s) URL")
                    app._on_language_changed("en")
                    app.update()
                    self.assertEqual(app.url_bar.validation_lbl.cget("text"), "Enter a valid http(s) URL")

                    # Non-YouTube URL & prose are blocked without changing entry or fetching
                    for bad_clip in ("https://vimeo.com/123456789", "hello world not a link"):
                        with patch("yt_sniper.ui.url_bar.get_clipboard_text", return_value=bad_clip):
                            app.url_bar.paste_and_fetch()
                        app.update()
                        self.assertEqual(app.url_bar.entry.get(), "")
                        self.assertEqual(app.url_bar.validation_lbl.cget("text"), t("url.invalid_input"))
                        mock_fetch.assert_not_called()
                        mock_batch.assert_not_called()

                    # Submitting manually typed non-URL text clears entry & blocks fetch
                    app.url_bar._set_text("not a valid url")
                    app.url_bar.fetch()
                    app.update()
                    self.assertEqual(app.url_bar.entry.get(), "")
                    self.assertTrue(app.url_bar.entry._placeholder_text_active)
                    self.assertEqual(app.url_bar.validation_lbl.cget("text"), t("url.invalid_input"))
                    mock_fetch.assert_not_called()
                    mock_batch.assert_not_called()

                    # Schemeless youtu.be paste normalizes to https:// and fetches cleanly
                    with patch(
                        "yt_sniper.ui.url_bar.get_clipboard_text",
                        return_value="youtu.be/G7ECpIyXC2Y?si=OGdO79tR4z1NGWyY",
                    ):
                        app.url_bar._paste_into_entry()
                    app.update()
                    self.assertEqual(
                        app.url_bar.entry.get(),
                        "https://youtu.be/G7ECpIyXC2Y?si=OGdO79tR4z1NGWyY",
                    )
                    self.assertEqual(app.url_bar.validation_lbl.cget("text"), "")
                    app.url_bar.fetch()
                    mock_fetch.assert_called_once_with("https://youtu.be/G7ECpIyXC2Y?si=OGdO79tR4z1NGWyY")

                    # Typing schemeless m.youtube.com & calling fetch() normalizes entry + triggers fetch
                    mock_fetch.reset_mock()
                    app.url_bar._set_text("m.youtube.com/watch?v=G7ECpIyXC2Y")
                    app.url_bar.fetch()
                    app.update()
                    self.assertEqual(app.url_bar.entry.get(), "https://m.youtube.com/watch?v=G7ECpIyXC2Y")
                    mock_fetch.assert_called_once_with("https://m.youtube.com/watch?v=G7ECpIyXC2Y")

                    # Standard https://m.youtube.com and batch paste work
                    mock_fetch.reset_mock()
                    app.url_bar._set_text("https://m.youtube.com/watch?v=dQw4w9WgXcQ")
                    app.url_bar.fetch()
                    mock_fetch.assert_called_once_with("https://m.youtube.com/watch?v=dQw4w9WgXcQ")

                    batch_clip = "youtu.be/G7ECpIyXC2Y?si=OGdO79tR4z1NGWyY\nhttps://m.youtube.com/watch?v=aqz-KE-bpKQ"
                    with patch("yt_sniper.ui.url_bar.get_clipboard_text", return_value=batch_clip):
                        app.url_bar.paste_and_fetch()
                    mock_batch.assert_called_once_with([
                        "https://youtu.be/G7ECpIyXC2Y?si=OGdO79tR4z1NGWyY",
                        "https://m.youtube.com/watch?v=aqz-KE-bpKQ",
                    ])
            finally:
                set_language(prev_lang)
                app.on_close(force=True)

    def test_single_language_audio_shows_localized_name_and_fallback(self) -> None:
        single_en_info = {
            "id": "single-en",
            "title": "Single Language Video",
            "uploader": "Channel",
            "duration": 180,
            "formats": [
                # Storyboards must be ignored cleanly
                {
                    "format_id": "sb0",
                    "ext": "mhtml",
                    "vcodec": "none",
                    "acodec": "none",
                    "resolution": "48x27",
                },
                {
                    "format_id": "sb1",
                    "ext": "mhtml",
                    "vcodec": "none",
                    "acodec": "none",
                    "resolution": "80x45",
                },
                {
                    "format_id": "137",
                    "vcodec": "avc1.640028",
                    "acodec": "none",
                    "ext": "mp4",
                    "height": 1080,
                    "fps": 30,
                },
                # Generic HLS Default with language=None alongside DASH language="en"
                {
                    "format_id": "233",
                    "vcodec": "none",
                    "acodec": None,
                    "audio_ext": "mp4",
                    "resolution": "audio only",
                    "protocol": "m3u8_native",
                    "language": None,
                    "format_note": "Default",
                },
                {
                    "format_id": "249",
                    "vcodec": "none",
                    "acodec": "opus",
                    "ext": "webm",
                    "protocol": "https",
                    "language": "en",
                    "language_preference": -1,
                    "format_note": "low",
                    "abr": 50,
                },
                {
                    "format_id": "140",
                    "vcodec": "none",
                    "acodec": "mp4a.40.2",
                    "ext": "m4a",
                    "protocol": "https",
                    "language": "en",
                    "language_preference": -1,
                    "format_note": "medium",
                    "abr": 129,
                },
                {
                    "format_id": "140-drc",
                    "vcodec": "none",
                    "acodec": "mp4a.40.2",
                    "ext": "m4a",
                    "protocol": "https",
                    "language": "en",
                    "language_preference": -1,
                    "format_note": "medium, DRC",
                    "abr": 129,
                },
                {
                    "format_id": "251",
                    "vcodec": "none",
                    "acodec": "opus",
                    "ext": "webm",
                    "protocol": "https",
                    "language": "en",
                    "language_preference": -1,
                    "format_note": "medium",
                    "abr": 131,
                },
                {
                    "format_id": "251-drc",
                    "vcodec": "none",
                    "acodec": "opus",
                    "ext": "webm",
                    "protocol": "https",
                    "language": "en",
                    "language_preference": -1,
                    "format_note": "medium, DRC",
                    "abr": 131,
                },
            ],
            "subtitles": {},
        }
        single_en_with_top_lang = dict(single_en_info, language="en")

        missing_lang_info = {
            "id": "no-lang",
            "title": "No Language Video",
            "uploader": "Channel",
            "duration": 90,
            "formats": [
                {"format_id": "137", "vcodec": "avc1.640028", "acodec": "none", "ext": "mp4", "height": 1080},
                {"format_id": "140", "vcodec": "none", "acodec": "mp4a.40.2", "ext": "m4a", "language": None, "abr": 128},
                {"format_id": "251", "vcodec": "none", "acodec": "opus", "ext": "webm", "language": None, "abr": 130},
            ],
            "subtitles": {},
        }
        unknown_lang_info = {
            "id": "und-lang",
            "title": "Unknown Language Video",
            "uploader": "Channel",
            "duration": 90,
            "formats": [
                {"format_id": "137", "vcodec": "avc1.640028", "acodec": "none", "ext": "mp4", "height": 1080},
                {"format_id": "140", "vcodec": "none", "acodec": "mp4a.40.2", "ext": "m4a", "language": "und", "abr": 128},
                {"format_id": "251", "vcodec": "none", "acodec": "opus", "ext": "webm", "language": "und", "abr": 130},
            ],
            "subtitles": {},
        }

        prev_lang = get_language()
        try:
            set_language("en")
            meta_en = parse_metadata("https://youtu.be/single-en", single_en_info)
            self.assertEqual(len(meta_en.audio_options), 1)
            opt_en = meta_en.audio_options[0]
            self.assertEqual(opt_en.label, "English — 131 kbps")
            self.assertEqual(opt_en.best_format_id, "251")
            self.assertEqual(opt_en.m4a_format_id, "140")
            self.assertEqual(opt_en.language, "en")
            self.assertEqual(meta_en.original_language, "en")

            meta_top_en = parse_metadata("https://youtu.be/single-en", single_en_with_top_lang)
            self.assertEqual(len(meta_top_en.audio_options), 1)
            self.assertEqual(meta_top_en.audio_options[0].label, "English — 131 kbps")

            set_language("uk")
            meta_uk = parse_metadata("https://youtu.be/single-en", single_en_info)
            self.assertEqual(len(meta_uk.audio_options), 1)
            self.assertEqual(meta_uk.audio_options[0].label, "Англійська — 131 kbps")
            meta_top_uk = parse_metadata("https://youtu.be/single-en", single_en_with_top_lang)
            self.assertEqual(meta_top_uk.audio_options[0].label, "Англійська — 131 kbps")

            set_language("de")
            meta_de = parse_metadata("https://youtu.be/single-en", single_en_info)
            self.assertEqual(meta_de.audio_options[0].label, "Englisch — 131 kbps")

            # Missing or unknown language falls back cleanly to Default Audio
            for payload in (missing_lang_info, unknown_lang_info):
                for loc, expected_fb in (
                    ("en", "Default Audio"),
                    ("uk", "Аудіо за замовчуванням"),
                    ("de", "Standard-Audio"),
                    ("es", "Audio predeterminado"),
                    ("pl", "Domyślne audio"),
                    ("tr", "Varsayılan Ses"),
                ):
                    set_language(loc)
                    fb = parse_metadata("https://youtu.be/no-lang", payload)
                    self.assertEqual(len(fb.audio_options), 1)
                    self.assertEqual(fb.audio_options[0].best_format_id, "bestaudio")
                    self.assertEqual(fb.audio_options[0].label, expected_fb)

            # Runtime UI language switch refreshes single-language label, popup, & Default Audio fallback
            with tempfile.TemporaryDirectory() as td:
                tmp_path = Path(td)
                cfg = AppConfig(settings_path=tmp_path / "settings.json")
                cfg.set_language("en")
                app = YTSniperApp(cfg, start_hidden=True)
                try:
                    set_language("en")
                    tok = app.media_card.begin_loading("https://youtu.be/single-en")
                    app.media_card.show_metadata(tok, parse_metadata("https://youtu.be/single-en", single_en_info))
                    app.update()
                    self.assertIn("English — 131 kbps", app.media_card.audio_picker.cget("text"))

                    app._on_language_changed("uk")
                    app.update()
                    self.assertIn("Англійська — 131 kbps", app.media_card.audio_picker.cget("text"))
                    app.media_card.audio_picker._toggle_popup()
                    app.update()
                    self.assertEqual(
                        app.media_card.audio_picker._checkboxes[0][0].cget("text"),
                        "Англійська — 131 kbps",
                    )
                    app.media_card.audio_picker.close_popup()

                    app._on_language_changed("de")
                    app.update()
                    self.assertIn("Englisch — 131 kbps", app.media_card.audio_picker.cget("text"))

                    app._on_language_changed("en")
                    app.update()
                    self.assertIn("English — 131 kbps", app.media_card.audio_picker.cget("text"))

                    # Load missing-language video and verify Default Audio runtime switch
                    tok_fb = app.media_card.begin_loading("https://youtu.be/no-lang")
                    app.media_card.show_metadata(tok_fb, parse_metadata("https://youtu.be/no-lang", missing_lang_info))
                    app.update()
                    self.assertIn("Default Audio", app.media_card.audio_picker.cget("text"))

                    app._on_language_changed("uk")
                    app.update()
                    self.assertIn("Аудіо за замовчуванням", app.media_card.audio_picker.cget("text"))

                    app._on_language_changed("de")
                    app.update()
                    self.assertIn("Standard-Audio", app.media_card.audio_picker.cget("text"))

                    app._on_language_changed("en")
                    app.update()
                    self.assertIn("Default Audio", app.media_card.audio_picker.cget("text"))
                finally:
                    app.on_close()
        finally:
            set_language(prev_lang)

    def test_remove_embedded_ads_sponsorblock_toggle_and_command(self) -> None:
        locales_dir = get_locales_dir()
        en_data = json.loads((locales_dir / "en.json").read_text(encoding="utf-8"))
        uk_data = json.loads((locales_dir / "uk.json").read_text(encoding="utf-8"))
        self.assertEqual(
            en_data["media.remove_ads"],
            "Remove embedded ads (accuracy depends on the SponsorBlock community)",
        )
        self.assertEqual(
            uk_data["media.remove_ads"],
            "Прибрати вбудовану рекламу (якість залежить від спільноти SponsorBlock)",
        )
        for code, _ in SUPPORTED_LANGUAGES:
            loc_data = json.loads((locales_dir / f"{code}.json").read_text(encoding="utf-8"))
            self.assertIn("SponsorBlock", loc_data["media.remove_ads"], f"Missing SponsorBlock note in {code}.json")

        parsed = parse_progress_line("[ModifyChapters] Removing chapters from video.mkv")
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed[0], "merging")
        parsed_sb = parse_progress_line("[SponsorBlock] Fetching SponsorBlock segments")
        self.assertIsNone(parsed_sb)

        sample_info = {
            "id": "sb-test",
            "title": "SponsorBlock Test",
            "uploader": "Channel",
            "duration": 120,
            "language": "en",
            "formats": [
                {"format_id": "137", "vcodec": "avc1.640028", "acodec": "none", "ext": "mp4", "height": 1080, "fps": 30},
                {"format_id": "248", "vcodec": "vp9", "acodec": "none", "ext": "webm", "height": 1080, "fps": 30},
                {"format_id": "140", "vcodec": "none", "acodec": "mp4a.40.2", "ext": "m4a", "language": "en", "abr": 128},
                {"format_id": "251", "vcodec": "none", "acodec": "opus", "ext": "webm", "language": "en", "abr": 131},
            ],
            "subtitles": {
                "en": [{"name": "English", "ext": "vtt"}],
            },
        }

        prev_lang = get_language()
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            cfg = AppConfig(settings_path=tmp_path / "settings.json")
            cfg.set_language("en")
            app = YTSniperApp(cfg, start_hidden=True)
            emitted: list[tuple[DownloadJob, bool]] = []
            app.media_card.on_add = lambda job, sep: emitted.append((job, sep))
            try:
                # Default OFF state and runtime localization switch
                self.assertEqual(app.media_card.sponsorblock_switch.get(), 0)
                self.assertEqual(
                    app.media_card.sponsorblock_switch.cget("text"),
                    "Remove embedded ads (accuracy depends on the SponsorBlock community)",
                )
                self.assertFalse(app.media_card.get_batch_preset()["remove_sponsors"])

                app._on_language_changed("uk")
                app.update()
                self.assertEqual(
                    app.media_card.sponsorblock_switch.cget("text"),
                    "Прибрати вбудовану рекламу (якість залежить від спільноти SponsorBlock)",
                )
                app._on_language_changed("en")
                app.update()
                self.assertEqual(
                    app.media_card.sponsorblock_switch.cget("text"),
                    "Remove embedded ads (accuracy depends on the SponsorBlock community)",
                )

                tok = app.media_card.begin_loading("https://youtu.be/sb-test")
                app.media_card.show_metadata(tok, parse_metadata("https://youtu.be/sb-test", sample_info))
                app.update()
                app.media_card.sub_picker._vars[0].set(True)
                app.media_card.sub_picker._update_summary()

                engine = YTDLPEngine(cfg)
                fake_env = EnvironmentStatus(
                    yt_dlp_ok=True, ffmpeg_ok=True, ffprobe_ok=True,
                    cookies_ok=False, cookies_path=tmp_path / "cookies.txt", base_dir=tmp_path,
                )

                # Switch OFF: --sponsorblock-remove omitted
                app.media_card._add()
                job_off, sep_off = emitted[-1]
                self.assertFalse(job_off.remove_sponsors)
                with patch.object(cfg, "check_environment", return_value=fake_env):
                    cmd_off = engine.build_download_command(job_off, has_separate_audio=sep_off)
                self.assertNotIn("--sponsorblock-remove", cmd_off)

                # Switch ON + MKV (compat OFF): appends --sponsorblock-remove sponsor,selfpromo cleanly
                app.media_card.sponsorblock_switch.select()
                self.assertTrue(app.media_card.get_batch_preset()["remove_sponsors"])
                app.media_card._add()
                job_mkv, sep_mkv = emitted[-1]
                self.assertTrue(job_mkv.remove_sponsors)
                with patch.object(cfg, "check_environment", return_value=fake_env):
                    cmd_mkv = engine.build_download_command(job_mkv, has_separate_audio=sep_mkv)
                self.assertIn("--sponsorblock-remove", cmd_mkv)
                idx = cmd_mkv.index("--sponsorblock-remove")
                self.assertEqual(cmd_mkv[idx + 1], "sponsor,selfpromo")
                self.assertEqual(cmd_mkv[cmd_mkv.index("--merge-output-format") + 1], "mkv")

                # Switch ON + MP4 compat mode + subtitles
                app.media_card.mkv_switch.select()
                app.media_card._add()
                job_mp4, sep_mp4 = emitted[-1]
                self.assertTrue(job_mp4.remove_sponsors)
                self.assertFalse(job_mp4.keep_mkv)
                with patch.object(cfg, "check_environment", return_value=fake_env):
                    cmd_mp4 = engine.build_download_command(job_mp4, has_separate_audio=sep_mp4)
                self.assertIn("--sponsorblock-remove", cmd_mp4)
                idx_mp4 = cmd_mp4.index("--sponsorblock-remove")
                self.assertEqual(cmd_mp4[idx_mp4 + 1], "sponsor,selfpromo")
                self.assertEqual(cmd_mp4[cmd_mp4.index("--merge-output-format") + 1], "mp4")
                self.assertEqual(cmd_mp4[cmd_mp4.index("--sub-format") + 1], "srt")

                # Switch ON + Audio Only mode
                audio_only_lbl = next(o.label for o in app.media_card.meta.video_options if o.is_audio_only)
                app.media_card.video_menu.set(audio_only_lbl)
                app.media_card._add()
                job_audio, sep_audio = emitted[-1]
                self.assertTrue(job_audio.remove_sponsors)
                with patch.object(cfg, "check_environment", return_value=fake_env):
                    cmd_audio = engine.build_download_command(job_audio, has_separate_audio=sep_audio)
                self.assertIn("--sponsorblock-remove", cmd_audio)
                self.assertEqual(cmd_audio[cmd_audio.index("--sponsorblock-remove") + 1], "sponsor,selfpromo")

                # Batch enqueue propagates remove_sponsors=True
                queued_jobs: list[DownloadJob] = []
                with patch.object(app, "_ensure_download_deps", return_value=True):
                    with patch("yt_sniper.ui.app.check_disk_space", return_value=(True, None)):
                        with patch.object(app.queue, "enqueue", side_effect=lambda j, _s: queued_jobs.append(j)):
                            app.add_batch_urls([
                                "https://youtu.be/11111111111",
                                "https://youtu.be/22222222222",
                            ])
                self.assertEqual(len(queued_jobs), 2)
                self.assertTrue(all(j.remove_sponsors for j in queued_jobs))
            finally:
                set_language(prev_lang)
                app.on_close(force=True)

    def test_sponsorblock_progress_does_not_jump_to_99_early(self) -> None:
        class _FakeStdout:
            def __init__(self, lines: list[str]) -> None:
                self._data = ("\n".join(lines) + "\n").encode("utf-8")
                self._pos = 0

            def read1(self, n: int = 1024) -> bytes:
                if self._pos >= len(self._data):
                    return b""
                chunk = self._data[self._pos:self._pos + n]
                self._pos += len(chunk)
                return chunk

            def read(self, n: int = 64) -> bytes:
                return self.read1(n)

        class _FakeProc:
            def __init__(self, lines: list[str]) -> None:
                self.stdout = _FakeStdout(lines)
                self.pid = 12345

            def wait(self) -> int:
                return 0

            def poll(self) -> int:
                return 0

        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            cfg = AppConfig(settings_path=tmp_path / "settings.json")
            engine = YTDLPEngine(cfg)
            job = DownloadJob(
                job_id="sb-prog-1",
                url="https://youtu.be/sb-prog",
                title="SB Progress",
                video_option=VideoFormatOption("1080p", 1080, 30, "248", "137"),
                selected_audios=[AudioTrackOption("English", "en", "Original", "251", "140")],
                keep_mkv=False,
                remove_sponsors=True,
            )
            fake_lines = [
                "[SponsorBlock] Fetching SponsorBlock segments",
                "[SponsorBlock] Found 2 segments in the SponsorBlock database",
                "[Merger] Unexpected pre-download notice should not spike",
                r"[download] Destination: C:\temp\video.f248.webm",
                "[#56f3ac 14MiB/88MiB(15%) CN:16 DL:12MiB ETA:6s]",
                "[download] 100.0% of 88.00MiB at 14.00MiB/s ETA 00:00",
                r"[download] Destination: C:\temp\video.f251.webm",
                "[#abc123 2MiB/5MiB(40%) CN:16 DL:8MiB ETA:0s]",
                "[download] 100.0% of 5.00MiB at 9.00MiB/s ETA 00:00",
                r'[Merger] Merging formats into "C:\temp\video.mp4"',
                r"[ModifyChapters] Removing chapters from C:\temp\video.mp4",
            ]
            events: list[DownloadProgress] = []
            fake_env = EnvironmentStatus(
                yt_dlp_ok=True, ffmpeg_ok=True, ffprobe_ok=True,
                cookies_ok=False, cookies_path=tmp_path / "cookies.txt", base_dir=tmp_path,
            )
            cfg.yt_dlp_path = tmp_path / "yt-dlp.exe"
            with patch.object(cfg, "check_environment", return_value=fake_env):
                with patch("yt_sniper.engine.subprocess.Popen", return_value=_FakeProc(fake_lines)):
                    status, _msg, _diag = engine._execute_download_attempt(
                        job,
                        has_separate_audio=True,
                        staging_dir=tmp_path / "stage",
                        use_cookies=False,
                        on_progress=events.append,
                        on_log=lambda _line: None,
                    )

            self.assertEqual(status, JobStatus.COMPLETED)
            downloading = [e for e in events if e.stage == "Downloading"]
            merging = [e for e in events if e.stage == "Merging"]
            self.assertGreaterEqual(len(downloading), 3)
            self.assertAlmostEqual(downloading[0].percent, 12.75, places=1)
            self.assertTrue(all(e.percent < 99.0 for e in downloading[:2]))
            self.assertTrue(any(abs(e.percent - 91.0) < 0.2 for e in downloading))
            # Monotonic non-decreasing percentages throughout the whole run
            pcts = [e.percent for e in events]
            self.assertEqual(pcts, sorted(pcts))
            self.assertGreaterEqual(len(merging), 1)
            self.assertGreaterEqual(merging[0].percent, 99.0)

    def test_queue_height_bounded_with_completed_items_and_clear_all(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            cfg = AppConfig(settings_path=tmp_path / "settings.json")
            cfg.language = "en"
            cfg.log_collapsed = False
            app = YTSniperApp(cfg, start_hidden=True)
            try:
                app.update()
                start_h = app.winfo_height()
                start_min = tk.Tk.minsize(app)
                list_outer = getattr(app.queue_panel.list, "_parent_frame", app.queue_panel.list)
                self.assertEqual(list_outer.winfo_manager(), "")

                for i in range(8):
                    job = DownloadJob(
                        f"done-{i}",
                        f"https://youtu.be/{i:011d}",
                        f"Completed Video {i}",
                        VideoFormatOption("1080p", 1080, 30, "137", "137"),
                        status=JobStatus.COMPLETED,
                    )
                    with app.queue._lock:
                        app.queue._jobs[job.job_id] = job
                    app.queue_panel.update_job(job)
                app.update()

                self.assertEqual(list_outer.winfo_manager(), "grid")
                self.assertLessEqual(list_outer.winfo_height(), 150)
                self.assertLessEqual(list_outer.winfo_reqheight(), 150)
                self.assertFalse(hasattr(app.queue_panel, "log"))
                self.assertFalse(hasattr(app.queue_panel, "log_toggle_btn"))

                win_h = app.winfo_height()
                list_bottom = (
                    list_outer.winfo_rooty()
                    + list_outer.winfo_height()
                    - app.winfo_rooty()
                )
                self.assertLessEqual(list_bottom, win_h)

                sb = getattr(app.queue_panel.list, "_scrollbar", None)
                if sb is not None:
                    self.assertEqual(sb.winfo_manager(), "grid")

                # Clear All collapses list cleanly and restores original compact height & minsize
                cleared = app.queue_panel._clear_all()
                app.update()
                self.assertEqual(len(cleared), 8)
                self.assertEqual(list_outer.winfo_manager(), "")
                self.assertEqual(app.winfo_height(), start_h)
                self.assertEqual(tk.Tk.minsize(app), start_min)
            finally:
                app.on_close()

    def test_compatibility_mode_succeeds_with_existing_mkv_and_clears_staging(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            dl_dir = tmp_path / "Downloads"
            dl_dir.mkdir()
            existing_mkv = dl_dir / "Sample Video.mkv"
            existing_mkv.write_bytes(b"existing-mkv-data")

            cfg = AppConfig(settings_path=tmp_path / "settings.json")
            cfg.set_downloads_dir(dl_dir)
            engine = YTDLPEngine(cfg)

            job = DownloadJob(
                job_id="mkv-col-1",
                url="https://youtu.be/mkvcol12345",
                title="Sample Video",
                video_option=VideoFormatOption("1080p", 1080, 30, "248", "137"),
                selected_audios=[AudioTrackOption("English", "en", "Original", "251", "140")],
                selected_subtitles=[SubtitleTrackOption("English (en)", "en", False)],
                keep_mkv=False,
            )

            fake_env = EnvironmentStatus(
                yt_dlp_ok=True, ffmpeg_ok=True, ffprobe_ok=True,
                cookies_ok=False, cookies_path=tmp_path / "cookies.txt", base_dir=tmp_path,
            )
            cfg.yt_dlp_path = tmp_path / "yt-dlp.exe"
            stage_root = tmp_path / "stage_root"
            with patch.object(cfg, "check_environment", return_value=fake_env):
                cmd = engine.build_download_command(job, has_separate_audio=True, staging_dir=stage_root)

            # Command routes output strictly to isolated stage/out (never touching Downloads/*.mkv)
            self.assertIn("--force-overwrites", cmd)
            self.assertIn("--remux-video", cmd)
            self.assertEqual(cmd[cmd.index("--remux-video") + 1], "mp4")
            self.assertIn("--merge-output-format", cmd)
            self.assertEqual(cmd[cmd.index("--merge-output-format") + 1], "mp4")
            home_arg = next(arg for arg in cmd if arg.startswith("home:"))
            temp_arg = next(arg for arg in cmd if arg.startswith("temp:"))
            self.assertEqual(Path(home_arg[5:]), stage_root / "out")
            self.assertEqual(Path(temp_arg[5:]), stage_root / "tmp")
            f_expr = cmd[cmd.index("-f") + 1]
            self.assertIn("137+140", f_expr)
            self.assertIn("248+251", f_expr)
            self.assertIn("bv*[height<=1080]+ba", f_expr)

            # Staging output move creates Sample Video.mp4 beside untouched Sample Video.mkv
            stage_job = tmp_path / "run_stage"
            stage_out = stage_job / "out"
            stage_out.mkdir(parents=True)
            (stage_out / "Sample Video.mp4").write_bytes(b"mp4-content")

            def fake_attempt(j, _sep, sdir, _ck, _op, _ol):
                (sdir / "out").mkdir(parents=True, exist_ok=True)
                (sdir / "out" / "Sample Video.mp4").write_bytes(b"mp4-content")
                return JobStatus.COMPLETED, "", ""

            with patch("yt_sniper.engine.get_job_staging_dir", return_value=stage_job):
                with patch.object(engine, "_execute_download_attempt", side_effect=fake_attempt):
                    status, _msg = engine.run_download(job, lambda _p: None, lambda _l: None)

            self.assertEqual(status, JobStatus.COMPLETED)
            self.assertTrue((dl_dir / "Sample Video.mp4").is_file())
            self.assertTrue(existing_mkv.is_file())
            self.assertEqual(existing_mkv.read_bytes(), b"existing-mkv-data")
            self.assertEqual(Path(job.output_path), dl_dir / "Sample Video.mp4")
            self.assertFalse(stage_job.exists())

            # Live check against local yt-dlp.exe + ffmpeg.exe if present in project root
            repo_root = Path(__file__).resolve().parent.parent
            real_yt = repo_root / "yt-dlp.exe"
            real_ff = repo_root / "ffmpeg.exe"
            if real_yt.is_file() and real_ff.is_file():
                import http.server
                import subprocess
                import threading

                media_dir = tmp_path / "media"
                media_dir.mkdir()
                vwebm = media_dir / "v.webm"
                awebm = media_dir / "a.webm"
                subprocess.run(
                    [str(real_ff), "-y", "-f", "lavfi", "-i", "color=c=black:s=64x64:d=1", "-c:v", "libvpx-vp9", str(vwebm)],
                    capture_output=True, check=True,
                )
                subprocess.run(
                    [str(real_ff), "-y", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono", "-t", "1", "-c:a", "libopus", str(awebm)],
                    capture_output=True, check=True,
                )

                class _Handler(http.server.SimpleHTTPRequestHandler):
                    def __init__(self, *a, **kw):
                        super().__init__(*a, directory=str(media_dir), **kw)
                    def log_message(self, *a):
                        pass

                srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
                port = srv.server_address[1]
                threading.Thread(target=srv.serve_forever, daemon=True).start()
                try:
                    info_path = media_dir / "info.json"
                    info_path.write_text(json.dumps({
                        "id": "livecompat",
                        "title": "Sample Video",
                        "formats": [
                            {"format_id": "248", "url": f"http://127.0.0.1:{port}/v.webm", "ext": "webm", "vcodec": "vp9", "acodec": "none", "height": 1080, "protocol": "https"},
                            {"format_id": "251", "url": f"http://127.0.0.1:{port}/a.webm", "ext": "webm", "vcodec": "none", "acodec": "opus", "abr": 128, "protocol": "https"},
                        ],
                    }), encoding="utf-8")

                    real_stage = tmp_path / "real_stage"
                    real_job = DownloadJob(
                        job_id="real-compat-1",
                        url=f"http://127.0.0.1:{port}/unused",
                        title="Sample Video",
                        # Request missing mp4 IDs 137/140 alongside real webm IDs 248/251 to verify fallback chain
                        video_option=VideoFormatOption("1080p", 1080, 30, "248", "137"),
                        selected_audios=[AudioTrackOption("English", "en", "Original", "251", "140")],
                        keep_mkv=False,
                    )
                    cfg.yt_dlp_path = real_yt
                    cfg.ffmpeg_path = real_ff
                    cfg.ffprobe_path = repo_root / "ffprobe.exe"
                    real_env = EnvironmentStatus(
                        yt_dlp_ok=True, ffmpeg_ok=True, ffprobe_ok=(repo_root / "ffprobe.exe").is_file(),
                        cookies_ok=False, cookies_path=tmp_path / "cookies.txt", base_dir=repo_root,
                    )
                    (dl_dir / "Sample Video.mp4").unlink(missing_ok=True)
                    orig_build = engine.build_download_command

                    def build_with_info_json(j, has_separate_audio=True, staging_dir=None, use_cookies=None):
                        c = orig_build(j, has_separate_audio, staging_dir=staging_dir, use_cookies=use_cookies)
                        c = c[:-1] + ["--load-info-json", str(info_path)]
                        return c

                    with patch.object(cfg, "check_environment", return_value=real_env):
                        with patch("yt_sniper.engine.get_job_staging_dir", return_value=real_stage):
                            with patch.object(engine, "build_download_command", side_effect=build_with_info_json):
                                real_status, real_msg = engine.run_download(
                                    real_job, lambda _p: None, lambda _l: None, has_separate_audio=True
                                )
                    self.assertEqual(real_status, JobStatus.COMPLETED, real_msg)
                    self.assertTrue((dl_dir / "Sample Video.mp4").is_file())
                    self.assertTrue(existing_mkv.is_file())
                finally:
                    srv.shutdown()
                    srv.server_close()

    def test_clear_menu_all_first_item_divider_localization_and_behavior(self) -> None:
        locales_dir = get_locales_dir()
        for code, _ in SUPPORTED_LANGUAGES:
            data = json.loads((locales_dir / f"{code}.json").read_text(encoding="utf-8"))
            self.assertIn("queue.clear_menu.all", data)
            self.assertTrue(data["queue.clear_menu.all"].strip())
        self.assertEqual(
            json.loads((locales_dir / "en.json").read_text(encoding="utf-8"))["queue.clear_menu.all"],
            "All",
        )
        self.assertEqual(
            json.loads((locales_dir / "uk.json").read_text(encoding="utf-8"))["queue.clear_menu.all"],
            "Усе",
        )

        prev_lang = get_language()
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            cfg = AppConfig(settings_path=tmp_path / "settings.json")
            cfg.set_language("en")
            app = YTSniperApp(cfg, start_hidden=True)
            try:
                app.queue_panel._toggle_clear_menu()
                app.update()
                popup = app.queue_panel._clear_popup
                self.assertIsNotNone(popup)
                self.assertIsNotNone(app.queue_panel._clear_opt_all)
                self.assertIsNotNone(app.queue_panel._clear_sep_top)

                # "All" at row 0, separator line at row 1, then Finished(2), Cancelled/Failed(3), Pending(4), sep(5), Logs(6)
                self.assertEqual(int(app.queue_panel._clear_opt_all.grid_info()["row"]), 0)
                self.assertEqual(int(app.queue_panel._clear_sep_top.grid_info()["row"]), 1)
                self.assertEqual(int(app.queue_panel._clear_opt_finished.grid_info()["row"]), 2)
                self.assertEqual(int(app.queue_panel._clear_opt_cancelled_failed.grid_info()["row"]), 3)
                self.assertEqual(int(app.queue_panel._clear_opt_pending.grid_info()["row"]), 4)
                self.assertEqual(int(app.queue_panel._clear_opt_logs.grid_info()["row"]), 6)
                self.assertEqual(app.queue_panel._clear_opt_all.cget("text"), "All")
                self.assertEqual(app.queue_panel._clear_opt_all.cget("font").cget("weight"), "bold")
                self.assertEqual(app.queue_panel._clear_sep_top.cget("bg"), "#475569")
                self.assertGreaterEqual(app.queue_panel._clear_sep_top.winfo_height(), 1)

                app._on_language_changed("uk")
                app.update()
                self.assertEqual(app.queue_panel._clear_opt_all.cget("text"), "Усе")

                app._on_language_changed("de")
                app.update()
                self.assertEqual(app.queue_panel._clear_opt_all.cget("text"), "Alle")

                app.queue_panel._close_clear_menu()

                # Clearing All removes completed, cancelled, failed, and pending jobs while preserving active
                j_act = DownloadJob("act-1", "https://youtu.be/00000000001", "Active", VideoFormatOption("1080p", 1080, 30, "137", "137"), status=JobStatus.DOWNLOADING)
                j_q = DownloadJob("q-1", "https://youtu.be/00000000002", "Queued", VideoFormatOption("1080p", 1080, 30, "137", "137"), status=JobStatus.QUEUED)
                j_done = DownloadJob("d-1", "https://youtu.be/00000000003", "Done", VideoFormatOption("1080p", 1080, 30, "137", "137"), status=JobStatus.COMPLETED)
                j_fail = DownloadJob("f-1", "https://youtu.be/00000000004", "Fail", VideoFormatOption("1080p", 1080, 30, "137", "137"), status=JobStatus.FAILED)
                j_canc = DownloadJob("c-1", "https://youtu.be/00000000005", "Canc", VideoFormatOption("1080p", 1080, 30, "137", "137"), status=JobStatus.CANCELLED)

                with app.queue._lock:
                    app.queue._jobs = {j.job_id: j for j in (j_act, j_q, j_done, j_fail, j_canc)}
                    app.queue._active_id = "act-1"
                for j in (j_act, j_q, j_done, j_fail, j_canc):
                    app.queue_panel.update_job(j)
                app.update()

                app.queue_panel._clear_opt_all.invoke()
                app.update()

                self.assertEqual(set(app.queue_panel.rows.keys()), {"act-1"})
                with app.queue._lock:
                    self.assertEqual(set(app.queue._jobs.keys()), {"act-1"})
                self.assertEqual(j_q.status, JobStatus.CANCELLED)
            finally:
                set_language(prev_lang)
                app.on_close(force=True)

    def test_trimmed_bottom_spacing_below_console_log(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            cfg = AppConfig(settings_path=tmp_path / "settings.json")
            cfg.language = "en"
            app = YTSniperApp(cfg, start_hidden=True)
            try:
                app.update()
                ry = app.winfo_rooty()
                win_h = app.winfo_height()
                qp = app.queue_panel
                qp_bot = qp.winfo_rooty() + qp.winfo_height() - ry
                act_bot = qp._active_frame.winfo_rooty() + qp._active_frame.winfo_height() - ry

                # Log-free QueuePanel sits snugly below _active_frame with zero dead gap
                self.assertFalse(hasattr(qp, "log"))
                self.assertLessEqual(qp_bot - act_bot, 16)
                self.assertLessEqual(win_h - act_bot, 28)

                # Adding queued/completed items + snapping taller gives all vertical space to queue list
                for i in range(6):
                    j = DownloadJob(
                        f"snap-{i}",
                        f"https://youtu.be/{i:011d}",
                        f"Snapped Video {i}",
                        VideoFormatOption("1080p", 1080, 30, "137", "137"),
                        status=JobStatus.COMPLETED,
                    )
                    with app.queue._lock:
                        app.queue._jobs[j.job_id] = j
                    qp.update_job(j)
                app.update()
                base_list_h = qp.winfo_height()
                list_outer = getattr(qp.list, "_parent_frame", qp.list)
                base_lo_h = list_outer.winfo_height()

                app._adjust_window_height(150)
                app.update()
                stretched_lo_h = list_outer.winfo_height()
                stretched_qp_bot = qp.winfo_rooty() + qp.winfo_height() - app.winfo_rooty()
                stretched_lo_bot = list_outer.winfo_rooty() + list_outer.winfo_height() - app.winfo_rooty()
                self.assertGreater(qp.winfo_height(), base_list_h)
                self.assertGreater(stretched_lo_h, base_lo_h + 100)
                self.assertLessEqual(stretched_qp_bot - stretched_lo_bot, 16)

                qp._clear_all()
                app.update()
                self.assertEqual(list_outer.winfo_manager(), "")
            finally:
                app.on_close()

    def test_action_button_disabled_and_greyed_for_matching_active_or_queued_config(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            cfg = AppConfig(settings_path=tmp_path / "settings.json")
            cfg.set_language("uk")
            app = YTSniperApp(cfg, start_hidden=True)
            prev_lang = get_language()
            try:
                v1080 = VideoFormatOption("1080p", 1080, 30, "248", "137")
                v720 = VideoFormatOption("720p", 720, 30, "247", "136")
                v_aud = VideoFormatOption("Audio Only", None, None, None, None, is_audio_only=True)
                a_en = AudioTrackOption("English", "en", "Original", "251", "140")
                a_uk = AudioTrackOption("Ukrainian", "uk", "", "251-uk", "140-uk")
                s_en = SubtitleTrackOption("English (en)", "en", False)
                s_uk = SubtitleTrackOption("Ukrainian (uk)", "uk", False)
                meta = VideoMetadata(
                    url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                    title="Duplicate Check Video",
                    channel="Channel",
                    duration_seconds=120,
                    duration_text="2:00",
                    thumbnail_url=None,
                    video_options=[v1080, v720, v_aud],
                    audio_options=[a_en, a_uk],
                    has_separate_audio=True,
                    subtitles=[s_en, s_uk],
                )
                tok = app.media_card.begin_loading(meta.url)
                app.media_card.show_metadata(tok, meta)
                app.update()

                btn = app.media_card.add_btn
                self.assertEqual(btn.cget("state"), "normal")
                self.assertEqual(btn.cget("fg_color"), THEME["accent"])

                # Place an identical active DOWNLOADING job into the queue manager
                active_job = app.media_card.build_current_job()
                self.assertIsNotNone(active_job)
                assert active_job is not None
                active_job.url = "https://youtu.be/dQw4w9WgXcQ"
                active_job.status = JobStatus.DOWNLOADING
                with app.queue._lock:
                    app.queue._jobs = {active_job.job_id: active_job}
                    app.queue._active_id = active_job.job_id
                app._on_job_updated(active_job)
                app.update()

                # Matching active job -> button switches to Add to Queue, disabled & greyed out
                self.assertEqual(btn.cget("text"), t("media.btn.add_queue"))
                self.assertEqual(btn.cget("state"), "disabled")
                self.assertEqual(btn.cget("fg_color"), THEME["secondary"])
                self.assertEqual(btn.cget("hover_color"), THEME["secondary"])

                # Direct _add() invocation must not enqueue a duplicate
                with patch.object(app.queue, "enqueue") as mock_enq:
                    app.media_card._add()
                    mock_enq.assert_not_called()

                # 1) Changing video quality re-enables accent button; reverting disables & greys it
                app.media_card.video_menu.set("720p")
                app.media_card._on_video_changed("720p")
                self.assertEqual(btn.cget("state"), "normal")
                self.assertEqual(btn.cget("fg_color"), THEME["accent"])
                app.media_card.video_menu.set("1080p")
                app.media_card._on_video_changed("1080p")
                self.assertEqual(btn.cget("state"), "disabled")
                self.assertEqual(btn.cget("fg_color"), THEME["secondary"])

                # 2) Changing audio tracks re-enables button; unchecking restores disabled greyed state
                app.media_card.audio_picker._vars[1].set(True)
                app.media_card.audio_picker._on_check(1)
                self.assertEqual(btn.cget("state"), "normal")
                self.assertEqual(btn.cget("fg_color"), THEME["accent"])
                app.media_card.audio_picker._vars[1].set(False)
                app.media_card.audio_picker._on_check(1)
                self.assertEqual(btn.cget("state"), "disabled")
                self.assertEqual(btn.cget("fg_color"), THEME["secondary"])

                # 3) Changing subtitles re-enables button; unchecking restores disabled greyed state
                app.media_card.sub_picker._vars[0].set(True)
                app.media_card.sub_picker._on_check(0)
                self.assertEqual(btn.cget("state"), "normal")
                self.assertEqual(btn.cget("fg_color"), THEME["accent"])
                app.media_card.sub_picker._vars[0].set(False)
                app.media_card.sub_picker._on_check(0)
                self.assertEqual(btn.cget("state"), "disabled")
                self.assertEqual(btn.cget("fg_color"), THEME["secondary"])

                # 4) Toggling compatibility mode re-enables button; toggling back disables & greys it
                app.media_card.mkv_switch.select()
                app.update()
                self.assertEqual(btn.cget("state"), "normal")
                self.assertEqual(btn.cget("fg_color"), THEME["accent"])
                app.media_card.mkv_switch.deselect()
                app.update()
                self.assertEqual(btn.cget("state"), "disabled")
                self.assertEqual(btn.cget("fg_color"), THEME["secondary"])

                # 5) Toggling Remove embedded ads re-enables button; toggling back disables & greys it
                app.media_card.sponsorblock_switch.select()
                app.update()
                self.assertEqual(btn.cget("state"), "normal")
                self.assertEqual(btn.cget("fg_color"), THEME["accent"])
                app.media_card.sponsorblock_switch.deselect()
                app.update()
                self.assertEqual(btn.cget("state"), "disabled")
                self.assertEqual(btn.cget("fg_color"), THEME["secondary"])

                # Transitioning active job to MERGING keeps it disabled; COMPLETED re-enables it
                active_job.status = JobStatus.MERGING
                app._on_job_updated(active_job)
                self.assertEqual(btn.cget("state"), "disabled")
                self.assertEqual(btn.cget("fg_color"), THEME["secondary"])

                active_job.status = JobStatus.COMPLETED
                with app.queue._lock:
                    app.queue._active_id = None
                app._on_job_updated(active_job)
                app.update()
                self.assertEqual(btn.cget("state"), "normal")
                self.assertEqual(btn.cget("fg_color"), THEME["accent"])

                # Matching QUEUED job disables & greys it out; clearing pending re-enables it
                queued_job = app.media_card.build_current_job()
                assert queued_job is not None
                queued_job.status = JobStatus.QUEUED
                with app.queue._lock:
                    app.queue._jobs[queued_job.job_id] = queued_job
                app._on_job_updated(queued_job)
                app.update()
                self.assertEqual(btn.cget("state"), "disabled")
                self.assertEqual(btn.cget("fg_color"), THEME["secondary"])

                app.queue_panel._clear_pending()
                app.update()
                self.assertEqual(btn.cget("state"), "normal")
                self.assertEqual(btn.cget("fg_color"), THEME["accent"])

                # Failed job allows retry; retrying re-disables & greys button while queued
                failed_job = app.media_card.build_current_job()
                assert failed_job is not None
                failed_job.status = JobStatus.FAILED
                with app.queue._lock:
                    app.queue._jobs[failed_job.job_id] = failed_job
                app._sync_queue_mode()
                self.assertEqual(btn.cget("state"), "normal")
                with patch("yt_sniper.ui.app.check_disk_space", return_value=(True, None)):
                    with patch.object(app.queue._queue, "put"):
                        app.retry_job(failed_job.job_id)
                app.update()
                self.assertEqual(btn.cget("state"), "disabled")
                self.assertEqual(btn.cget("fg_color"), THEME["secondary"])

                # Clearing all queue items re-enables action button
                app.queue_panel._clear_all()
                app.update()
                self.assertEqual(btn.cget("state"), "normal")
                self.assertEqual(btn.cget("fg_color"), THEME["accent"])
            finally:
                set_language(prev_lang)
                app.on_close(force=True)

    def test_cancel_all_button_placement_styling_localization_and_behavior(self) -> None:
        locales_dir = get_locales_dir()
        self.assertEqual(
            json.loads((locales_dir / "en.json").read_text(encoding="utf-8"))["queue.btn.cancel_all"],
            "Cancel All",
        )
        self.assertEqual(
            json.loads((locales_dir / "uk.json").read_text(encoding="utf-8"))["queue.btn.cancel_all"],
            "Скасувати всі",
        )

        prev_lang = get_language()
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            cfg = AppConfig(settings_path=tmp_path / "settings.json")
            cfg.set_language("en")
            app = YTSniperApp(cfg, start_hidden=True)
            try:
                app.update()
                qp = app.queue_panel
                # Cancel All sits immediately to the left of Change Folder in Queue header
                col_cancel = int(qp.cancel_all_btn.grid_info()["column"])
                col_change = int(qp.change_folder_btn.grid_info()["column"])
                col_open = int(qp.open_folder_btn.grid_info()["column"])
                col_clear = int(qp.clear_menu_btn.grid_info()["column"])
                self.assertEqual((col_cancel, col_change, col_open, col_clear), (2, 3, 4, 5))
                self.assertLess(qp.cancel_all_btn.winfo_rootx(), qp.change_folder_btn.winfo_rootx())

                # Disabled muted styling on idle
                self.assertEqual(qp.cancel_all_btn.cget("state"), "disabled")
                self.assertEqual(qp.cancel_all_btn.cget("fg_color"), THEME["secondary"])
                self.assertEqual(qp.cancel_all_btn.cget("text"), "Cancel All")
                self.assertEqual(qp.cancel_btn.cget("state"), "disabled")
                self.assertEqual(qp.cancel_btn.cget("fg_color"), THEME["secondary"])
                self.assertEqual(qp.cancel_btn.cget("hover_color"), THEME["secondary"])
                self.assertEqual(qp.cancel_btn.cget("text_color_disabled"), THEME["disabled_text"])

                for code, _ in SUPPORTED_LANGUAGES:
                    app._on_language_changed(code)
                    app.update()
                    self.assertLessEqual(qp.cancel_btn.winfo_reqwidth(), qp.cancel_btn.winfo_width())
                app._on_language_changed("uk")
                app.update()
                self.assertEqual(qp.cancel_all_btn.cget("text"), "Скасувати всі")

                # Add active DOWNLOADING + two QUEUED jobs
                j_act = DownloadJob("ca-act", "https://youtu.be/00000000011", "Active", VideoFormatOption("1080p", 1080, 30, "137", "137"), status=JobStatus.DOWNLOADING)
                j_q1 = DownloadJob("ca-q1", "https://youtu.be/00000000012", "Queued 1", VideoFormatOption("1080p", 1080, 30, "137", "137"), status=JobStatus.QUEUED)
                j_q2 = DownloadJob("ca-q2", "https://youtu.be/00000000013", "Queued 2", VideoFormatOption("1080p", 1080, 30, "137", "137"), status=JobStatus.QUEUED)
                with app.queue._lock:
                    app.queue._jobs = {j.job_id: j for j in (j_act, j_q1, j_q2)}
                    app.queue._active_id = "ca-act"
                for j in (j_act, j_q1, j_q2):
                    qp.update_job(j)
                app._sync_queue_mode()
                app.update()

                self.assertEqual(qp.cancel_all_btn.cget("state"), "normal")
                self.assertEqual(qp.cancel_all_btn.cget("fg_color"), THEME["accent"])
                self.assertEqual(qp.cancel_all_btn.cget("hover_color"), THEME["accent_hover"])
                self.assertEqual(qp.cancel_btn.cget("state"), "normal")
                self.assertEqual(qp.cancel_btn.cget("fg_color"), THEME["error"])
                self.assertEqual(qp.cancel_btn.cget("hover_color"), "#B91C1C")
                self.assertEqual(qp.cancel_btn.cget("text_color"), "#FFFFFF")

                # Clicking Cancel All stops active & cancels all queued items cleanly
                with patch.object(app.engine, "cancel_active_download", return_value=False) as mock_kill:
                    qp.cancel_all_btn.invoke()
                    mock_kill.assert_called_once()
                app.update()

                self.assertEqual(j_act.status, JobStatus.CANCELLED)
                self.assertEqual(j_q1.status, JobStatus.CANCELLED)
                self.assertEqual(j_q2.status, JobStatus.CANCELLED)
                self.assertFalse(app.queue.has_active_or_pending())
                self.assertEqual(qp.cancel_all_btn.cget("state"), "disabled")
                self.assertEqual(qp.cancel_all_btn.cget("fg_color"), THEME["secondary"])
                self.assertEqual(qp.cancel_btn.cget("state"), "disabled")
                self.assertEqual(qp.cancel_btn.cget("fg_color"), THEME["secondary"])
                self.assertEqual(qp.cancel_btn.cget("hover_color"), THEME["secondary"])
            finally:
                set_language(prev_lang)
                app.on_close(force=True)

    def test_standalone_console_window_header_button_streaming_reuse_and_cleanup(self) -> None:
        import time as _t

        locales_dir = get_locales_dir()
        for code, _ in SUPPORTED_LANGUAGES:
            ldata = json.loads((locales_dir / f"{code}.json").read_text(encoding="utf-8"))
            self.assertNotIn("Журнал консолі", (ldata["top.btn.console"], ldata["console.window.title"], ldata["queue.clear_menu.logs"]))
            self.assertNotIn("Console Log", (ldata["top.btn.console"], ldata["console.window.title"], ldata["queue.clear_menu.logs"]))
        self.assertEqual(
            json.loads((locales_dir / "en.json").read_text(encoding="utf-8"))["top.btn.console"],
            "Log",
        )
        self.assertEqual(
            json.loads((locales_dir / "en.json").read_text(encoding="utf-8"))["console.window.title"],
            "YT-Sniper — Log",
        )
        self.assertEqual(
            json.loads((locales_dir / "uk.json").read_text(encoding="utf-8"))["top.btn.console"],
            "Журнал",
        )
        self.assertEqual(
            json.loads((locales_dir / "uk.json").read_text(encoding="utf-8"))["console.window.title"],
            "YT-Sniper — Журнал",
        )

        prev_lang = get_language()
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            cfg = AppConfig(settings_path=tmp_path / "settings.json")
            cfg.set_language("en")
            app = YTSniperApp(cfg, start_hidden=True)
            try:
                app.update()
                # Console button sits immediately to the right of Tools & Cookies
                self.assertGreater(app.top_bar.console_btn.winfo_rootx(), app.top_bar.tools_btn.winfo_rootx())
                self.assertEqual(app.top_bar.console_btn.cget("text"), "Log")

                # Rapid aria2c/info/WARNING and recoverable raw ERROR: lines must NOT trigger console_btn.configure or count
                with patch.object(app.top_bar.console_btn, "configure", wraps=app.top_bar.console_btn.configure) as mock_btn_cfg:
                    for i in range(50):
                        app.log(f"[#56f3ac {i}MiB/100MiB({i}%) CN:16 DL:12MiB ETA:4s]")
                    app.log("WARNING: sample warning message")
                    app.log("ERROR: first error")
                    app.log("ERROR: second error")
                    mock_btn_cfg.assert_not_called()
                    self.assertFalse(app.top_bar.has_console_error_indicator)
                    self.assertEqual(app.critical_error_count, 0)

                    # Critical (unrecovered) error increments count and highlights button
                    app.log("✖ third error", is_error=True)
                    self.assertEqual(mock_btn_cfg.call_count, 1)
                    self.assertEqual(app.critical_error_count, 1)
                app.update()
                self.assertEqual(int(app.top_bar.console_btn.cget("border_width")), 1)
                self.assertEqual(app.top_bar.console_btn.cget("border_color"), THEME["error"])
                self.assertEqual(app.top_bar.console_btn.cget("text_color"), THEME["error"])
                self.assertEqual(app.top_bar.console_btn.cget("text"), "Errors: 1")

                # Invoke header button to open standalone Console window (with smooth reveal)
                from yt_sniper.ui.console_window import ConsoleLogWindow

                app._start_hidden = False
                try:
                    with patch.object(
                        ConsoleLogWindow,
                        "_position_window",
                        autospec=True,
                        side_effect=lambda win: win.geometry("760x460+-32000+-32000"),
                    ):
                        app.top_bar.console_btn.invoke()
                        cwin = app._console_window
                        self.assertIsNotNone(cwin)
                        assert cwin is not None
                        self.assertEqual(cwin.state(), "normal")
                        self.assertEqual(cwin.title(), "YT-Sniper — Log")
                        self.assertEqual(cwin.header_lbl.cget("text"), "Log")
                        self.assertEqual(tk.Tk.minsize(cwin), (520, 300))
                        # Verify smooth deferred alpha reveal timer completes cleanly
                        deadline = _t.monotonic() + 0.5
                        while _t.monotonic() < deadline and cwin._reveal_after_id is not None:
                            app.update()
                            _t.sleep(0.01)
                        self.assertAlmostEqual(float(cwin.attributes("-alpha")), 1.0, places=2)
                finally:
                    app._start_hidden = True

                # Error cue & counter persist when Console is opened until explicitly cleared
                self.assertEqual(int(app.top_bar.console_btn.cget("border_width")), 1)
                self.assertEqual(cwin.error_count, 1)
                self.assertEqual(cwin.error_badge_lbl.cget("text"), "Errors: 1")
                self.assertTrue(bool(cwin.error_badge_lbl.winfo_manager()))
                initial_txt = cwin.textbox.get("1.0", "end-1c")
                self.assertIn("WARNING: sample warning message", initial_txt)
                self.assertIn("ERROR: first error", initial_txt)

                # Re-opening reuses the exact same window instance instead of spawning a duplicate
                with patch.object(cwin, "focus_existing", wraps=cwin.focus_existing) as mock_focus:
                    reused = app.open_console_window()
                    self.assertIs(reused, cwin)
                    mock_focus.assert_called_once()

                # Rapid live log streaming batches cleanly into open window & Copy works cleanly
                for i in range(15):
                    app.log(f"Live streamed log entry {i}")
                app.update()
                self.assertIn("Live streamed log entry 14", cwin.textbox.get("1.0", "end-1c"))
                cwin._select_all()
                cwin._copy_selection()
                self.assertIn("Live streamed log entry 14", cwin.clipboard_get())

                # Runtime language switch updates Console window title, header, badge, and buttons
                app._on_language_changed("uk")
                app.update()
                self.assertEqual(app.top_bar.console_btn.cget("text"), "Помилок: 1")
                self.assertEqual(app.top_bar.console_btn.cget("text_color"), THEME["error"])
                self.assertEqual(app.top_bar.console_btn.cget("border_color"), THEME["error"])
                self.assertEqual(cwin.title(), "YT-Sniper — Журнал")
                self.assertEqual(cwin.header_lbl.cget("text"), "Журнал")
                self.assertEqual(cwin.error_badge_lbl.cget("text"), "Помилок: 1")

                # Clear logs clears open window, internal buffer, error counter, and highlight
                cwin._clear_clicked()
                self.assertEqual(cwin.textbox.get("1.0", "end-1c").strip(), "")
                self.assertEqual(list(app._log_buffer), [])
                self.assertEqual(app.critical_error_count, 0)
                self.assertEqual(int(app.top_bar.console_btn.cget("border_width")), 0)
                self.assertEqual(
                    app.top_bar.console_btn.cget("text_color"),
                    app.top_bar._console_btn_default_text_color,
                )
                self.assertEqual(
                    app.top_bar.console_btn.cget("border_color"),
                    app.top_bar._console_btn_default_border_color,
                )
                self.assertEqual(app.top_bar.console_btn.cget("text"), "Журнал")
                self.assertEqual(cwin.error_count, 0)
                self.assertEqual(cwin.error_badge_lbl.winfo_manager(), "")

                # Graceful close detaches window without breaking subsequent background logging
                cwin.close()
                app.update()
                self.assertIsNone(app._console_window)
                app.log("Post-close buffered line")
                self.assertTrue(any("Post-close buffered line" in line for line in app._log_buffer))

                # Opening again restores buffered post-close lines, and app.on_close() destroys it cleanly
                cwin2 = app.open_console_window()
                app.update()
                self.assertIsNotNone(cwin2)
                assert cwin2 is not None
                self.assertIn("Post-close buffered line", cwin2.textbox.get("1.0", "end-1c"))
                app.on_close()
                self.assertIsNone(app._console_window)
                self.assertTrue(cwin2._destroyed)
                return
            finally:
                set_language(prev_lang)
                if app._window_exists if hasattr(app, "_window_exists") else False:
                    pass
                try:
                    if not app._closing:
                        app.on_close()
                except Exception:
                    pass

    def test_close_confirmation_prompt_active_downloads_stay_and_confirm_exit(self) -> None:
        locales_dir = get_locales_dir()
        exit_keys = (
            "dialog.exit.title",
            "dialog.exit.header",
            "dialog.exit.message",
            "dialog.exit.btn_confirm",
            "dialog.exit.btn_stay",
        )
        for code, _ in SUPPORTED_LANGUAGES:
            data = json.loads((locales_dir / f"{code}.json").read_text(encoding="utf-8"))
            for key in exit_keys:
                self.assertIn(key, data, f"Missing {key} in {code}.json")
                self.assertTrue(str(data[key]).strip(), f"Empty {key} in {code}.json")

        prev_lang = get_language()
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)

            # 1) Closing with no active downloads (idle or finished only) skips prompt and closes cleanly
            cfg_idle = AppConfig(settings_path=tmp_path / "settings_idle.json")
            cfg_idle.set_language("en")
            app_idle = YTSniperApp(cfg_idle, start_hidden=True)
            try:
                app_idle.update()
                done_job = DownloadJob(
                    "idle-done",
                    "https://youtu.be/00000000021",
                    "Done",
                    VideoFormatOption("1080p", 1080, 30, "137", "137"),
                    status=JobStatus.COMPLETED,
                )
                with app_idle.queue._lock:
                    app_idle.queue._jobs[done_job.job_id] = done_job
                self.assertFalse(app_idle.queue.has_active_or_pending())

                with patch("yt_sniper.ui.app.ConfirmExitDialog") as mock_dlg_cls:
                    app_idle.on_close()
                    mock_dlg_cls.assert_not_called()
                self.assertTrue(app_idle._closing)
                with self.assertRaises(tk.TclError):
                    app_idle.winfo_exists()
            finally:
                set_language(prev_lang)
                try:
                    if not app_idle._closing:
                        app_idle.on_close(force=True)
                except Exception:
                    pass

            # 2) Dialog UI + active downloads: Stay leaves downloads untouched; Confirm cancels & closes cleanly
            cfg = AppConfig(settings_path=tmp_path / "settings_active.json")
            cfg.set_language("en")
            app = YTSniperApp(cfg, start_hidden=True)
            try:
                app.update()

                # Verify dialog starts hidden (withdrawn + alpha=0.0), localization and button fit in EN and UK, plus stay/confirm actions
                for code in ("en", "uk"):
                    app._on_language_changed(code)
                    dlg = ConfirmExitDialog(app)
                    self.assertEqual(dlg.state(), "withdrawn")
                    self.assertAlmostEqual(float(dlg.attributes("-alpha")), 0.0, places=2)
                    dlg.update_idletasks()
                    self.assertEqual(dlg.title(), t("dialog.exit.title"))
                    self.assertEqual(dlg.header_lbl.cget("text"), t("dialog.exit.header"))
                    self.assertEqual(dlg.message_lbl.cget("text"), t("dialog.exit.message"))
                    self.assertEqual(dlg.exit_btn.cget("text"), t("dialog.exit.btn_confirm"))
                    self.assertEqual(dlg.stay_btn.cget("text"), t("dialog.exit.btn_stay"))
                    self.assertLessEqual(
                        dlg.exit_btn.winfo_reqwidth() + dlg.stay_btn.winfo_reqwidth() + 8,
                        dlg._modal_w - 64,
                    )
                    if code == "en":
                        dlg.stay_btn.invoke()
                        self.assertEqual(dlg.result, "cancel")
                    else:
                        dlg.exit_btn.invoke()
                        self.assertEqual(dlg.result, "exit")
                    self.assertFalse(bool(dlg.winfo_exists()))

                # Build-then-reveal anti-white-flash lifecycle & rapid close timer cleanup
                import time as _t

                def _offscreen_exit_modal(modal) -> None:
                    modal.geometry(f"{modal._modal_w}x{modal._modal_h}+-32000+-32000")

                app._start_hidden = False
                try:
                    with patch.object(
                        ConfirmExitDialog,
                        "_center_over_master",
                        autospec=True,
                        side_effect=_offscreen_exit_modal,
                    ):
                        dlg_rev = ConfirmExitDialog(app)
                        pre_reveal = {}

                        def _drive_modal_wait(_w) -> None:
                            pre_reveal["state"] = dlg_rev.state()
                            pre_reveal["alpha"] = float(dlg_rev.attributes("-alpha"))
                            pre_reveal["timer"] = dlg_rev._reveal_after_id
                            deadline = _t.monotonic() + 0.5
                            while _t.monotonic() < deadline and dlg_rev._reveal_after_id is not None:
                                dlg_rev.update()
                                _t.sleep(0.01)
                            pre_reveal["post_alpha"] = float(dlg_rev.attributes("-alpha"))
                            pre_reveal["post_timer"] = dlg_rev._reveal_after_id
                            pre_reveal["post_failsafe"] = dlg_rev._failsafe_reveal_after_id
                            dlg_rev.stay_btn.invoke()

                        with patch.object(dlg_rev, "wait_window", side_effect=_drive_modal_wait):
                            res = dlg_rev.show()
                        self.assertEqual(res, "cancel")
                        self.assertEqual(pre_reveal.get("state"), "normal")
                        self.assertAlmostEqual(pre_reveal.get("alpha", -1.0), 0.0, places=2)
                        self.assertIsNotNone(pre_reveal.get("timer"))
                        self.assertAlmostEqual(pre_reveal.get("post_alpha", -1.0), 1.0, places=2)
                        self.assertIsNone(pre_reveal.get("post_timer"))
                        self.assertIsNone(pre_reveal.get("post_failsafe"))

                        # Rapid close before 60ms clears both reveal timers cleanly
                        dlg_rapid = ConfirmExitDialog(app)

                        def _drive_rapid_wait(_w) -> None:
                            pre_reveal["rapid_timer"] = dlg_rapid._reveal_after_id
                            pre_reveal["rapid_failsafe"] = dlg_rapid._failsafe_reveal_after_id
                            dlg_rapid._finish("cancel")

                        with patch.object(dlg_rapid, "wait_window", side_effect=_drive_rapid_wait):
                            self.assertEqual(dlg_rapid.show(), "cancel")
                        self.assertIsNotNone(pre_reveal.get("rapid_timer"))
                        self.assertIsNotNone(pre_reveal.get("rapid_failsafe"))
                        self.assertIsNone(dlg_rapid._reveal_after_id)
                        self.assertIsNone(dlg_rapid._failsafe_reveal_after_id)
                        end_pump = _t.monotonic() + 0.08
                        while _t.monotonic() < end_pump:
                            app.update()
                            _t.sleep(0.01)
                finally:
                    app._start_hidden = True

                dlg_close = ConfirmExitDialog(app)
                dlg_close.update_idletasks()
                dlg_close._finish("cancel")
                self.assertEqual(dlg_close.result, "cancel")
                app.update()

                app._on_language_changed("en")
                j_act = DownloadJob(
                    "exit-act",
                    "https://youtu.be/00000000031",
                    "Active Download",
                    VideoFormatOption("1080p", 1080, 30, "137", "137"),
                    status=JobStatus.DOWNLOADING,
                )
                j_q = DownloadJob(
                    "exit-q",
                    "https://youtu.be/00000000032",
                    "Queued Download",
                    VideoFormatOption("1080p", 1080, 30, "137", "137"),
                    status=JobStatus.QUEUED,
                )
                with app.queue._lock:
                    app.queue._jobs = {j.job_id: j for j in (j_act, j_q)}
                    app.queue._active_id = "exit-act"
                self.assertTrue(app.queue.has_active_or_pending())

                # User clicks Keep Downloading / closes warning dialog -> stays open, downloads untouched
                with patch("yt_sniper.ui.app.ConfirmExitDialog") as mock_dlg_cls:
                    mock_dlg_cls.return_value.show.return_value = "cancel"
                    with patch.object(app.engine, "cancel_active_download", return_value=True) as mock_cancel:
                        app.on_close()
                        mock_dlg_cls.assert_called_once_with(app)
                        mock_dlg_cls.return_value.show.assert_called_once()
                        mock_cancel.assert_not_called()
                app.update()
                self.assertFalse(app._closing)
                self.assertTrue(bool(app.winfo_exists()))
                self.assertEqual(j_act.status, JobStatus.DOWNLOADING)
                self.assertEqual(j_q.status, JobStatus.QUEUED)
                self.assertTrue(app.queue.has_active_or_pending())

                # User confirms Exit & Cancel Downloads -> active downloads stopped/cancelled & window destroyed
                with patch("yt_sniper.ui.app.ConfirmExitDialog") as mock_dlg_cls:
                    mock_dlg_cls.return_value.show.return_value = "exit"
                    with patch.object(app.engine, "cancel_active_download", return_value=True) as mock_cancel:
                        app.on_close()
                        mock_dlg_cls.assert_called_once_with(app)
                        mock_dlg_cls.return_value.show.assert_called_once()
                        mock_cancel.assert_called_once()
                self.assertEqual(j_act.status, JobStatus.CANCELLED)
                self.assertEqual(j_q.status, JobStatus.CANCELLED)
                self.assertFalse(app.queue.has_active_or_pending())
                self.assertTrue(app._closing)
                with self.assertRaises(tk.TclError):
                    app.winfo_exists()
            finally:
                set_language(prev_lang)
                try:
                    if not app._closing:
                        app.on_close(force=True)
                except Exception:
                    pass

    def test_guided_component_install_flow_and_missing_deps_dialog(self) -> None:
        import subprocess
        import time as _t

        locales_dir = get_locales_dir()
        required_new_keys = (
            "dialog.tools.btn_install",
            "dialog.dep.deno.title",
            "dialog.dep.deno.summary",
            "dialog.dep.deno.btn",
            "dialog.dep.deno.instructions",
            "dialog.install.title",
            "dialog.install.message",
            "dialog.install.purpose_line",
            "dialog.install.purpose.ytdlp",
            "dialog.install.purpose.ffmpeg",
            "dialog.install.purpose.aria2c",
            "dialog.install.purpose.deno",
            "dialog.install.btn_manual",
            "dialog.install.btn_auto",
            "dialog.install.btn_waiting",
            "dialog.missing_deps.title",
            "dialog.missing_deps.header",
            "dialog.missing_deps.message",
            "dialog.missing_deps.btn_open_tools",
        )
        for code, _ in SUPPORTED_LANGUAGES:
            data = json.loads((locales_dir / f"{code}.json").read_text(encoding="utf-8"))
            for key in required_new_keys:
                self.assertIn(key, data, f"Missing {key} in {code}.json")
                self.assertTrue(str(data[key]).strip(), f"Empty {key} in {code}.json")
        self.assertEqual(
            json.loads((locales_dir / "en.json").read_text(encoding="utf-8"))["dialog.tools.btn_install"],
            "Install",
        )
        self.assertEqual(
            json.loads((locales_dir / "uk.json").read_text(encoding="utf-8"))["dialog.tools.btn_install"],
            "Встановити",
        )
        self.assertEqual(
            json.loads((locales_dir / "en.json").read_text(encoding="utf-8"))["dialog.install.btn_waiting"],
            "Waiting to finish...",
        )
        self.assertEqual(
            json.loads((locales_dir / "uk.json").read_text(encoding="utf-8"))["dialog.install.btn_waiting"],
            "Очікую завершення...",
        )

        # Verify winget IDs and command construction for all 4 components
        expected_ids = {
            "yt-dlp": "yt-dlp.yt-dlp",
            "ffmpeg": "yt-dlp.FFmpeg",
            "aria2c": "aria2.aria2",
            "deno": "DenoLand.Deno",
        }
        for key, pkg_id in expected_ids.items():
            self.assertEqual(DEPENDENCY_SPECS[key]["winget_id"], pkg_id)
            self.assertEqual(
                build_winget_command(pkg_id),
                ["cmd.exe", "/c", "winget", "install", "--id", pkg_id, "-e"],
            )

        fake_proc_sentinel = object()
        with patch("yt_sniper.ui.dialogs.shutil.which", return_value=r"C:\Windows\System32\winget.exe"):
            with patch("yt_sniper.ui.dialogs.subprocess.Popen", return_value=fake_proc_sentinel) as mock_popen:
                self.assertIs(launch_winget_install("Gyan.FFmpeg"), fake_proc_sentinel)
                mock_popen.assert_called_once_with(
                    ["cmd.exe", "/c", "winget", "install", "--id", "Gyan.FFmpeg", "-e"],
                    creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
                )
        with patch("yt_sniper.ui.dialogs.shutil.which", return_value=None):
            with patch("yt_sniper.ui.dialogs.subprocess.Popen") as mock_popen:
                self.assertIsNone(launch_winget_install("Gyan.FFmpeg"))
                mock_popen.assert_not_called()

        prev_lang = get_language()
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            cfg = AppConfig(settings_path=tmp_path / "settings.json")
            cfg.set_language("en")
            app = YTSniperApp(cfg, start_hidden=True)
            try:
                app.update()

                # 1) ToolsAndCookiesDialog: green -> hidden button; red/yellow -> "Install" / "Встановити"
                opened_guides: list[str] = []
                tools_dlg = ToolsAndCookiesDialog(
                    app,
                    cfg,
                    YTDLPEngine(cfg),
                    app.ui_call,
                    app.log,
                    lambda: cfg.check_environment(),
                    lambda: False,
                    lambda k: (opened_guides.append(k), "cancel")[1],
                )
                self.assertEqual(set(tools_dlg._tool_widgets.keys()), {"yt-dlp", "ffmpeg", "aria2c", "deno"})
                for _k, (_pill, btn) in tools_dlg._tool_widgets.items():
                    self.assertIsNotNone(btn)
                    self.assertEqual(btn.cget("text"), "Install")

                env_mixed = EnvironmentStatus(
                    yt_dlp_ok=True,
                    ffmpeg_ok=False,
                    ffprobe_ok=False,
                    cookies_ok=False,
                    cookies_path=tmp_path / "cookies.txt",
                    base_dir=tmp_path,
                    aria2c_ok=True,
                    deno_ok=False,
                )
                tools_dlg._apply_env_status(env_mixed)
                tools_dlg.update_idletasks()
                self.assertEqual(tools_dlg._tool_widgets["yt-dlp"][1].winfo_manager(), "")
                self.assertEqual(tools_dlg._tool_widgets["aria2c"][1].winfo_manager(), "")
                self.assertEqual(tools_dlg._tool_widgets["ffmpeg"][1].winfo_manager(), "grid")
                self.assertEqual(tools_dlg._tool_widgets["deno"][1].winfo_manager(), "grid")

                # Clicking Install opens InstallComponentDialog; manual choice triggers manual guide callback
                with patch("yt_sniper.ui.dialogs.InstallComponentDialog") as mock_inst_cls:
                    mock_inst_cls.return_value.show.return_value = "manual"
                    with patch.object(tools_dlg, "refresh_view"):
                        tools_dlg._tool_widgets["deno"][1].invoke()
                    mock_inst_cls.assert_called_once_with(tools_dlg, "deno")
                    self.assertEqual(opened_guides, ["deno"])

                with patch("yt_sniper.ui.dialogs.InstallComponentDialog") as mock_inst_cls:
                    mock_inst_cls.return_value.show.return_value = "auto"
                    with patch.object(tools_dlg, "refresh_view"):
                        tools_dlg._tool_widgets["ffmpeg"][1].invoke()
                    mock_inst_cls.assert_called_once_with(tools_dlg, "ffmpeg")
                    self.assertEqual(opened_guides, ["deno"])

                tools_dlg._finish("close")
                app.update()

                # 2) InstallComponentDialog: muted purpose line, 3 buttons with winget & 9-locale fit, 2 without winget
                with patch("yt_sniper.ui.dialogs.shutil.which", return_value=r"C:\Windows\System32\winget.exe"):
                    for dep_key in ("yt-dlp", "ffmpeg", "aria2c", "deno"):
                        d_dep = InstallComponentDialog(app, dep_key)
                        self.assertEqual(d_dep.state(), "withdrawn")
                        self.assertAlmostEqual(float(d_dep.attributes("-alpha")), 0.0, places=2)
                        self.assertEqual(d_dep.purpose_lbl.cget("text_color"), THEME["text_muted"])
                        self.assertIn(DEPENDENCY_SPECS[dep_key]["display_name"], d_dep.message_lbl.cget("text"))
                        d_dep.update_idletasks()
                        self.assertEqual(d_dep.cancel_btn.winfo_manager(), "pack")
                        self.assertEqual(d_dep.manual_btn.winfo_manager(), "pack")
                        self.assertEqual(d_dep.auto_btn.winfo_manager(), "pack")
                        d_dep._finish("cancel")

                    for code, _ in SUPPORTED_LANGUAGES:
                        app._on_language_changed(code)
                        d_loc = InstallComponentDialog(app, "ffmpeg")
                        d_loc.update_idletasks()
                        total_btn_w = (
                            d_loc.cancel_btn.winfo_reqwidth()
                            + d_loc.manual_btn.winfo_reqwidth()
                            + d_loc.auto_btn.winfo_reqwidth()
                            + 16
                        )
                        self.assertLessEqual(
                            total_btn_w,
                            d_loc._modal_w - 64,
                            f"Buttons clipped in InstallComponentDialog for {code}",
                        )
                        d_loc._finish("cancel")

                    app._on_language_changed("en")
                    import threading

                    class _FakeWingetProc:
                        def __init__(self, release_ev: threading.Event) -> None:
                            self._release_ev = release_ev

                        def wait(self) -> int:
                            self._release_ev.wait(timeout=2.0)
                            return 0

                    release_ev = threading.Event()
                    fake_proc = _FakeWingetProc(release_ev)
                    completed_callbacks: list[bool] = []
                    d_auto = InstallComponentDialog(
                        app,
                        "aria2c",
                        on_complete=lambda: completed_callbacks.append(True),
                    )
                    d_auto.update_idletasks()
                    with patch("yt_sniper.ui.dialogs.subprocess.Popen", return_value=fake_proc) as mock_popen:
                        d_auto.auto_btn.invoke()
                        mock_popen.assert_called_once_with(
                            ["cmd.exe", "/c", "winget", "install", "--id", "aria2.aria2", "-e"],
                            creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
                        )
                        # Dialog stays open in disabled muted-gray Waiting state & guards double-click
                        self.assertTrue(bool(d_auto.winfo_exists()))
                        self.assertTrue(d_auto._installing)
                        self.assertEqual(d_auto.auto_btn.cget("state"), "disabled")
                        self.assertEqual(d_auto.auto_btn.cget("text"), "Waiting to finish...")
                        self.assertEqual(d_auto.auto_btn.cget("fg_color"), THEME["secondary"])
                        self.assertEqual(d_auto.auto_btn.cget("hover_color"), THEME["secondary"])
                        self.assertEqual(d_auto.auto_btn.cget("text_color_disabled"), THEME["text_muted"])

                        d_auto._install_automatically()
                        self.assertEqual(mock_popen.call_count, 1)

                    release_ev.set()
                    deadline = _t.monotonic() + 2.0
                    while _t.monotonic() < deadline and bool(d_auto.winfo_exists()):
                        app.update()
                        _t.sleep(0.01)
                    self.assertFalse(bool(d_auto.winfo_exists()))
                    self.assertEqual(d_auto.result, "auto")
                    self.assertEqual(completed_callbacks, [True])

                    # Verify UK waiting text and early manual close safety while process runs
                    app._on_language_changed("uk")
                    early_ev = threading.Event()
                    early_proc = _FakeWingetProc(early_ev)
                    early_cb: list[bool] = []
                    d_early = InstallComponentDialog(
                        app,
                        "ffmpeg",
                        on_complete=lambda: early_cb.append(True),
                    )
                    d_early.update_idletasks()
                    with patch("yt_sniper.ui.dialogs.subprocess.Popen", return_value=early_proc):
                        d_early.auto_btn.invoke()
                        self.assertEqual(d_early.auto_btn.cget("text"), "Очікую завершення...")
                        d_early.cancel_btn.invoke()
                    self.assertFalse(bool(d_early.winfo_exists()))
                    early_ev.set()
                    end_pump = _t.monotonic() + 0.08
                    while _t.monotonic() < end_pump:
                        app.update()
                        _t.sleep(0.01)
                    self.assertEqual(early_cb, [])

                    # End-to-end: ToolsAndCookiesDialog refreshes automatically once tracked winget finishes
                    app._on_language_changed("en")
                    tools_e2e = ToolsAndCookiesDialog(
                        app,
                        cfg,
                        YTDLPEngine(cfg),
                        app.ui_call,
                        app.log,
                        lambda: cfg.check_environment(),
                        lambda: False,
                        lambda _k: "cancel",
                    )
                    tools_e2e._apply_env_status(env_mixed)
                    tools_e2e.update_idletasks()
                    e2e_ev = threading.Event()
                    e2e_proc = _FakeWingetProc(e2e_ev)
                    with patch("yt_sniper.ui.dialogs.subprocess.Popen", return_value=e2e_proc):
                        with patch.object(tools_e2e, "refresh_view") as mock_refresh:
                            orig_wait_window = InstallComponentDialog.wait_window

                            def _drive_e2e_modal(dlg_self, *_a) -> None:
                                dlg_self.auto_btn.invoke()
                                e2e_ev.set()
                                deadline2 = _t.monotonic() + 2.0
                                while _t.monotonic() < deadline2 and bool(dlg_self.winfo_exists()):
                                    app.update()
                                    _t.sleep(0.01)

                            with patch.object(InstallComponentDialog, "wait_window", autospec=True, side_effect=_drive_e2e_modal):
                                tools_e2e._tool_widgets["ffmpeg"][1].invoke()
                            mock_refresh.assert_called_once_with()
                    tools_e2e._finish("close")
                    app.update()

                with patch("yt_sniper.ui.dialogs.shutil.which", return_value=None):
                    d_no_winget = InstallComponentDialog(app, "yt-dlp")
                    d_no_winget.update_idletasks()
                    self.assertEqual(d_no_winget.cancel_btn.winfo_manager(), "pack")
                    self.assertEqual(d_no_winget.manual_btn.winfo_manager(), "pack")
                    self.assertEqual(d_no_winget.auto_btn.winfo_manager(), "")
                    d_no_winget.manual_btn.invoke()
                    self.assertEqual(d_no_winget.result, "manual")

                # Verify deno guide dialog builds and _is_satisfied checks deno_ok
                deno_guide = DependencyGuideDialog(app, "deno", cfg, cfg.check_environment)
                deno_guide.update_idletasks()
                self.assertFalse(DependencyGuideDialog._is_satisfied("deno", env_mixed))
                self.assertTrue(
                    DependencyGuideDialog._is_satisfied(
                        "deno",
                        EnvironmentStatus(True, True, True, False, tmp_path / "cookies.txt", tmp_path, True, True),
                    )
                )
                deno_guide._finish("cancel")

                # 3) MissingDependenciesDialog + URL submit navigation to ToolsAndCookiesDialog
                missing_env = EnvironmentStatus(
                    yt_dlp_ok=False,
                    ffmpeg_ok=False,
                    ffprobe_ok=False,
                    cookies_ok=False,
                    cookies_path=tmp_path / "cookies.txt",
                    base_dir=tmp_path,
                    aria2c_ok=False,
                    deno_ok=False,
                )
                with patch.object(cfg, "check_environment", return_value=missing_env):
                    with patch("yt_sniper.ui.app.MissingDependenciesDialog") as mock_md_cls:
                        mock_md_cls.return_value.show.return_value = "close"
                        with patch.object(app, "open_tools_dialog") as mock_open_tools:
                            app.fetch_metadata("https://youtu.be/dQw4w9WgXcQ")
                            mock_md_cls.assert_called_once_with(app, ["yt-dlp", "ffmpeg / ffprobe"])
                            mock_open_tools.assert_not_called()

                    with patch("yt_sniper.ui.app.MissingDependenciesDialog") as mock_md_cls:
                        mock_md_cls.return_value.show.return_value = "open_tools"
                        with patch.object(app, "open_tools_dialog") as mock_open_tools:
                            app.fetch_metadata("https://youtu.be/dQw4w9WgXcQ")
                            mock_md_cls.assert_called_once_with(app, ["yt-dlp", "ffmpeg / ffprobe"])
                            mock_open_tools.assert_called_once_with()

                    with patch("yt_sniper.ui.app.MissingDependenciesDialog") as mock_md_cls:
                        mock_md_cls.return_value.show.return_value = "open_tools"
                        with patch.object(app, "open_tools_dialog") as mock_open_tools:
                            self.assertFalse(app._ensure_download_deps())
                            mock_md_cls.assert_called_once_with(app, ["yt-dlp", "ffmpeg / ffprobe"])
                            mock_open_tools.assert_called_once_with()

                # 4) Anti-flash reveal & rapid-close cleanup on InstallComponentDialog and MissingDependenciesDialog
                def _offscreen_modal(modal) -> None:
                    modal.geometry(f"{modal._modal_w}x{modal._modal_h}+-32000+-32000")

                app._start_hidden = False
                try:
                    for factory in (
                        lambda: InstallComponentDialog(app, "yt-dlp"),
                        lambda: MissingDependenciesDialog(app, ["yt-dlp", "ffmpeg / ffprobe"]),
                    ):
                        dlg_rev = factory()
                        probe = {}

                        def _drive_rev(_w, d=dlg_rev, p=probe) -> None:
                            p["state"] = d.state()
                            p["alpha"] = float(d.attributes("-alpha"))
                            p["timer"] = d._reveal_after_id
                            deadline = _t.monotonic() + 0.5
                            while _t.monotonic() < deadline and d._reveal_after_id is not None:
                                d.update()
                                _t.sleep(0.01)
                            p["post_alpha"] = float(d.attributes("-alpha"))
                            p["post_timer"] = d._reveal_after_id
                            p["post_failsafe"] = d._failsafe_reveal_after_id
                            d._finish("cancel")

                        with patch.object(dlg_rev, "_center_over_master", side_effect=lambda d=dlg_rev: _offscreen_modal(d)):
                            with patch.object(dlg_rev, "wait_window", side_effect=_drive_rev):
                                dlg_rev.show()
                        self.assertEqual(probe.get("state"), "normal")
                        self.assertAlmostEqual(probe.get("alpha", -1.0), 0.0, places=2)
                        self.assertIsNotNone(probe.get("timer"))
                        self.assertAlmostEqual(probe.get("post_alpha", -1.0), 1.0, places=2)
                        self.assertIsNone(probe.get("post_timer"))
                        self.assertIsNone(probe.get("post_failsafe"))

                        dlg_rapid = factory()
                        rapid = {}

                        def _drive_rapid(_w, d=dlg_rapid, r=rapid) -> None:
                            r["timer"] = d._reveal_after_id
                            r["failsafe"] = d._failsafe_reveal_after_id
                            d._finish("cancel")

                        with patch.object(dlg_rapid, "_center_over_master", side_effect=lambda d=dlg_rapid: _offscreen_modal(d)):
                            with patch.object(dlg_rapid, "wait_window", side_effect=_drive_rapid):
                                dlg_rapid.show()
                        self.assertIsNotNone(rapid.get("timer"))
                        self.assertIsNotNone(rapid.get("failsafe"))
                        self.assertIsNone(dlg_rapid._reveal_after_id)
                        self.assertIsNone(dlg_rapid._failsafe_reveal_after_id)

                    end_pump = _t.monotonic() + 0.08
                    while _t.monotonic() < end_pump:
                        app.update()
                        _t.sleep(0.01)
                finally:
                    app._start_hidden = True
            finally:
                set_language(prev_lang)
                try:
                    if not app._closing:
                        app.on_close(force=True)
                except Exception:
                    pass

    def test_localize_title_toggle_two_tier_live_preview_cache_and_download_filename(self) -> None:
        import sys
        import threading
        import time as _t
        import types

        locales_dir = get_locales_dir()
        for code, _ in SUPPORTED_LANGUAGES:
            data = json.loads((locales_dir / f"{code}.json").read_text(encoding="utf-8"))
            self.assertTrue(str(data.get("media.localize_title", "")).strip(), f"Missing media.localize_title in {code}")
            self.assertTrue(
                str(data.get("log.title_localize_failed", "")).strip(),
                f"Missing log.title_localize_failed in {code}",
            )
        self.assertEqual(
            json.loads((locales_dir / "en.json").read_text(encoding="utf-8"))["media.localize_title"],
            "Localize title",
        )
        self.assertEqual(
            json.loads((locales_dir / "uk.json").read_text(encoding="utf-8"))["media.localize_title"],
            "Локалізувати назву",
        )

        prev_lang = get_language()
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            cfg = AppConfig(settings_path=tmp_path / "settings.json")
            cfg.set_language("uk")
            app = YTSniperApp(cfg, start_hidden=True)
            try:
                app.update()

                # Layout check: localize_title_switch sits horizontally to the right of mkv_switch (same row)
                mc = app.media_card
                self.assertEqual(mc.localize_title_switch.get(), 0)
                self.assertGreater(
                    mc.localize_title_switch.winfo_rootx(),
                    mc.mkv_switch.winfo_rootx() + mc.mkv_switch.winfo_width() - 2,
                )
                self.assertLessEqual(
                    abs(mc.localize_title_switch.winfo_rooty() - mc.mkv_switch.winfo_rooty()),
                    2,
                )
                self.assertGreaterEqual(
                    mc.add_btn.winfo_rootx(),
                    mc._switches_frame.winfo_rootx() + mc._switches_frame.winfo_width(),
                )

                raw_json = {
                    "id": "loc123",
                    "title": "Original English Video Title",
                    "uploader": "Channel",
                    "duration": 90,
                    "language": "en",
                    "thumbnail": "https://i.ytimg.com/vi/orig/hqdefault.jpg",
                    "formats": [
                        {"format_id": "137", "vcodec": "avc1", "acodec": "none", "ext": "mp4", "height": 1080, "fps": 30},
                        {"format_id": "140", "vcodec": "none", "acodec": "mp4a", "ext": "m4a", "language": "en", "abr": 128},
                    ],
                }
                engine = app.engine
                class _FakeMetaPopen:
                    def __init__(self, stdout: bytes, stderr: bytes = b"", returncode: int = 0) -> None:
                        self._stdout = stdout
                        self._stderr = stderr
                        self.returncode = returncode

                    def communicate(self, timeout=None):
                        return self._stdout, self._stderr

                    def poll(self):
                        return self.returncode

                    def terminate(self):
                        pass

                    def kill(self):
                        pass

                fake_proc_ok = _FakeMetaPopen(json.dumps(raw_json).encode("utf-8"))
                env_no_cookies = EnvironmentStatus(
                    yt_dlp_ok=True, ffmpeg_ok=True, ffprobe_ok=True,
                    cookies_ok=False, cookies_path=tmp_path / "cookies.txt", base_dir=tmp_path,
                )
                cookies_file = tmp_path / "cookies.txt"
                cookies_file.write_text(".youtube.com\tTRUE\t/\tTRUE\t2147483647\tSID\tabc\n", encoding="utf-8")
                env_with_cookies = EnvironmentStatus(
                    yt_dlp_ok=True, ffmpeg_ok=True, ffprobe_ok=True,
                    cookies_ok=True, cookies_path=cookies_file, base_dir=tmp_path,
                )

                # 1) Toggle OFF: original yt-dlp title/thumb untouched; neither Tier 1 HTTP nor Tier 2 runs
                with patch.object(cfg, "check_environment", return_value=env_with_cookies):
                    with patch("yt_sniper.engine.subprocess.Popen", return_value=fake_proc_ok):
                        with patch("yt_sniper.title_localizer.requests.get") as mock_get:
                            with patch("yt_sniper.title_localizer.translate_title_tier2") as mock_t2:
                                meta_off = engine.fetch_metadata("https://youtu.be/loc123", localize_title=False, target_lang="uk")
                                mock_get.assert_not_called()
                                mock_t2.assert_not_called()
                self.assertEqual(meta_off.title, "Original English Video Title")
                self.assertEqual(meta_off.original_title, "Original English Video Title")
                self.assertEqual(meta_off.thumbnail_url, "https://i.ytimg.com/vi/orig/hqdefault.jpg")

                # Load metadata into MediaCard with toggle OFF, verify default output filename template
                tok = mc.begin_loading(meta_off.url)
                with patch.object(mc, "_load_thumb"):
                    mc.show_metadata(tok, meta_off)
                    app.update()
                job_off = mc.build_current_job()
                assert job_off is not None
                self.assertFalse(job_off.localize_title)
                with patch.object(cfg, "check_environment", return_value=env_no_cookies):
                    cmd_off = engine.build_download_command(job_off, has_separate_audio=True)
                self.assertEqual(cmd_off[cmd_off.index("-o") + 1], "%(title)s.%(ext)s")

                # 2) Toggle ON WITH active cookies.txt -> Tier 1 HTTP GET og:title & og:image + live preview + cache + toggle OFF restore
                html_uk = (
                    '<html><head>'
                    '<meta property="og:title" content="Локалізована назва: Тест!">'
                    '<meta property="og:image" content="https://i.ytimg.com/vi/loc_uk/hqdefault.jpg">'
                    '</head></html>'
                )
                with patch.object(cfg, "check_environment", return_value=env_with_cookies):
                    with patch("yt_sniper.title_localizer.requests.get") as mock_http:
                        mock_http.return_value = types.SimpleNamespace(status_code=200, text=html_uk)
                        with patch.object(mc, "_load_thumb"):
                            mc.localize_title_switch.select()
                            deadline = _t.monotonic() + 2.0
                            while _t.monotonic() < deadline and mc.title_lbl.cget("text") != "Локалізована назва: Тест!":
                                app.update()
                                _t.sleep(0.01)
                            mock_http.assert_called_once()
                            _call_args, call_kwargs = mock_http.call_args
                            self.assertTrue(call_kwargs["headers"]["Accept-Language"].startswith("uk"))
                            self.assertNotIn("cookies", call_kwargs)

                self.assertEqual(mc.title_lbl.cget("text"), "Локалізована назва: Тест!")
                self.assertEqual(mc.meta.title, "Локалізована назва: Тест!")
                self.assertEqual(mc.meta.original_title, "Original English Video Title")
                self.assertEqual(mc.meta.thumbnail_url, "https://i.ytimg.com/vi/loc_uk/hqdefault.jpg")
                self.assertEqual(mc.meta.original_thumbnail_url, "https://i.ytimg.com/vi/orig/hqdefault.jpg")

                # Build job while localized -> download command uses sanitized localized title
                job_loc = mc.build_current_job()
                assert job_loc is not None
                self.assertTrue(job_loc.localize_title)
                self.assertEqual(job_loc.title, "Локалізована назва: Тест!")
                with patch.object(cfg, "check_environment", return_value=env_with_cookies):
                    cmd_loc = engine.build_download_command(job_loc, has_separate_audio=True)
                self.assertEqual(cmd_loc[cmd_loc.index("-o") + 1], "Локалізована назва_ Тест!.%(ext)s")

                # Toggle OFF -> immediate restore without re-running yt-dlp
                with patch.object(mc, "_load_thumb"):
                    mc.localize_title_switch.deselect()
                    app.update()
                self.assertEqual(mc.title_lbl.cget("text"), "Original English Video Title")
                self.assertEqual(mc.meta.title, "Original English Video Title")
                self.assertEqual(mc.meta.thumbnail_url, "https://i.ytimg.com/vi/orig/hqdefault.jpg")

                # Toggle ON again for same (url, uk) -> hits cache with zero extra HTTP or translator calls
                with patch("yt_sniper.title_localizer.requests.get") as mock_http_cached:
                    with patch("yt_sniper.title_localizer.translate_title_tier2") as mock_t2_cached:
                        with patch.object(mc, "_load_thumb"):
                            mc.localize_title_switch.select()
                            app.update()
                        mock_http_cached.assert_not_called()
                        mock_t2_cached.assert_not_called()
                self.assertEqual(mc.title_lbl.cget("text"), "Локалізована назва: Тест!")
                with patch.object(mc, "_load_thumb"):
                    mc.localize_title_switch.deselect()
                    app.update()

                # 3) Tier 2 (no cookies OR Tier 1 failure): deep_translator mocked; preserves original thumbnail
                translator_calls: list[tuple[str, str, str]] = []

                class _FakeTranslator:
                    def __init__(self, source: str = "auto", target: str = "en") -> None:
                        self.source = source
                        self.target = target

                    def translate(self, text: str) -> str:
                        translator_calls.append((self.source, self.target, text))
                        return "Назва через перекладач"

                fake_dt_mod = types.SimpleNamespace(GoogleTranslator=_FakeTranslator)
                empty_html_resp = types.SimpleNamespace(status_code=200, text="<html></html>")
                mc._localized_cache.clear()
                with patch.dict(sys.modules, {"deep_translator": fake_dt_mod}):
                    with patch("yt_sniper.title_localizer.requests.get", return_value=empty_html_resp):
                        with patch.object(cfg, "check_environment", return_value=env_no_cookies):
                            with patch.object(mc, "_load_thumb"):
                                mc.localize_title_switch.select()
                                deadline = _t.monotonic() + 2.0
                                while _t.monotonic() < deadline and mc.title_lbl.cget("text") != "Назва через перекладач":
                                    app.update()
                                    _t.sleep(0.01)
                self.assertEqual(translator_calls, [("auto", "uk", "Original English Video Title")])
                self.assertEqual(mc.meta.title, "Назва через перекладач")
                self.assertEqual(mc.meta.thumbnail_url, "https://i.ytimg.com/vi/orig/hqdefault.jpg")

                # Tier 1 HTTP failure with cookies falls back cleanly to Tier 2 preserving original thumbnail
                translator_calls.clear()
                mc._localized_cache.clear()
                mc.localize_title_switch.deselect()
                app.update()
                with patch.dict(sys.modules, {"deep_translator": fake_dt_mod}):
                    with patch.object(cfg, "check_environment", return_value=env_with_cookies):
                        with patch("yt_sniper.title_localizer.requests.get", side_effect=TimeoutError("timeout")):
                            res_fallback = engine.localize_metadata(meta_off, target_lang="uk")
                self.assertEqual(res_fallback.tier_used, "tier2")
                self.assertEqual(res_fallback.title, "Назва через перекладач")
                self.assertEqual(res_fallback.thumbnail_url, "https://i.ytimg.com/vi/orig/hqdefault.jpg")

                # Missing deep_translator or exception falls back silently to original title and logs warning
                logged_warnings: list[str] = []
                with patch.dict(sys.modules, {"deep_translator": None}):
                    with patch("yt_sniper.title_localizer.requests.get", return_value=empty_html_resp):
                        with patch.object(cfg, "check_environment", return_value=env_no_cookies):
                            res_missing = engine.localize_metadata(
                                meta_off, target_lang="uk", on_log=logged_warnings.append
                            )
                self.assertEqual(res_missing.tier_used, "original")
                self.assertEqual(res_missing.title, "Original English Video Title")
                self.assertEqual(res_missing.thumbnail_url, "https://i.ytimg.com/vi/orig/hqdefault.jpg")
                self.assertTrue(
                    any("deep_translator" in line or t("log.title_localize_failed", reason="").strip() in line for line in logged_warnings)
                )

                # 4) Tier 1 returning identical/unchanged og:title with cookies.txt MUST fall through
                # to Tier 2, and GoogleTranslator 429 falls back cleanly to Google gtx JSON endpoint,
                # flushing [localize] logs into app._log_buffer and updating -o filename.
                raw_putin = dict(raw_json)
                raw_putin["id"] = "a6tjrduJl-c"
                raw_putin["title"] = "Putin\u2019s MOVES 40.000 Troops West"
                fake_proc_putin = _FakeMetaPopen(json.dumps(raw_putin).encode("utf-8"))
                with patch.object(cfg, "check_environment", return_value=env_no_cookies):
                    with patch("yt_sniper.engine.subprocess.Popen", return_value=fake_proc_putin):
                        meta_putin = engine.fetch_metadata("https://youtu.be/a6tjrduJl-c")

                class _RateLimitedTranslator:
                    def __init__(self, source: str = "auto", target: str = "en") -> None:
                        pass

                    def translate(self, text: str) -> str:
                        raise RuntimeError("TooManyRequests: 429 from google /m")

                html_unchanged = (
                    '<html><head>'
                    '<meta property="og:title" content="Putin&#39;s MOVES  40.000 Troops West">'
                    '<meta property="og:image" content="https://i.ytimg.com/vi/orig/hqdefault.jpg">'
                    '</head></html>'
                )
                gtx_payload = [
                    [
                        ["Путін ПЕРЕМІЩАЄ 40 000 військ на Захід", "Putin\u2019s MOVES 40.000 Troops West", None, None, 10]
                    ],
                    None,
                    "en",
                ]

                def _mock_requests_get(req_url: str, **_kw):
                    if "translate.googleapis.com/translate_a/single" in req_url:
                        return types.SimpleNamespace(status_code=200, json=lambda: gtx_payload)
                    return types.SimpleNamespace(status_code=200, text=html_unchanged)

                fake_dt_429 = types.SimpleNamespace(GoogleTranslator=_RateLimitedTranslator)
                app._log_buffer.clear()
                mc.localize_title_switch.deselect()
                mc._localized_cache.clear()
                tok2 = mc.begin_loading(meta_putin.url)
                with patch.object(mc, "_load_thumb"):
                    mc.show_metadata(tok2, meta_putin)
                    app.update()

                with patch.dict(sys.modules, {"deep_translator": fake_dt_429}):
                    with patch.object(cfg, "check_environment", return_value=env_with_cookies):
                        with patch("yt_sniper.title_localizer.requests.get", side_effect=_mock_requests_get) as mock_get_429:
                            with patch.object(mc, "_load_thumb"):
                                mc.localize_title_switch.select()
                                deadline = _t.monotonic() + 2.0
                                while (
                                    _t.monotonic() < deadline
                                    and mc.title_lbl.cget("text") != "Путін ПЕРЕМІЩАЄ 40 000 військ на Захід"
                                ):
                                    app.update()
                                    _t.sleep(0.01)
                self.assertEqual(mock_get_429.call_count, 2)
                self.assertEqual(mc.title_lbl.cget("text"), "Путін ПЕРЕМІЩАЄ 40 000 військ на Захід")
                self.assertEqual(mc.meta.title, "Путін ПЕРЕМІЩАЄ 40 000 військ на Захід")
                job_putin = mc.build_current_job()
                assert job_putin is not None
                with patch.object(cfg, "check_environment", return_value=env_with_cookies):
                    cmd_putin = engine.build_download_command(job_putin, has_separate_audio=True)
                self.assertEqual(cmd_putin[cmd_putin.index("-o") + 1], "Путін ПЕРЕМІЩАЄ 40 000 військ на Захід.%(ext)s")
                self.assertTrue(any("[localize]" in line and "unchanged title" in line for line in app._log_buffer))
                self.assertTrue(any("[localize]" in line and "gtx" in line for line in app._log_buffer))

                # 5) Failed translation (tier_used="original") is NOT cached so next toggle retries
                mc.localize_title_switch.deselect()
                app.update()
                mc._localized_cache.clear()
                with patch.dict(sys.modules, {"deep_translator": None}):
                    with patch("yt_sniper.title_localizer.requests.get", return_value=empty_html_resp):
                        with patch.object(cfg, "check_environment", return_value=env_no_cookies):
                            with patch.object(mc, "_load_thumb"):
                                mc.localize_title_switch.select()
                                deadline = _t.monotonic() + 2.0
                                while _t.monotonic() < deadline and mc._localize_poll_after_id is not None:
                                    app.update()
                                    _t.sleep(0.01)
                self.assertNotIn((meta_putin.url, "uk"), mc._localized_cache)

                # 6) _normalize_caps_for_translation preserves short acronyms (NATO, USA, USSR, FPV, USB, AI, UK)
                # and lowercases >4-char ALL-CAPS words before Tier 2 translation without altering original_title
                from yt_sniper.title_localizer import (
                    LocalizedMetadataResult,
                    _normalize_caps_for_translation,
                    translate_title_tier2,
                )

                self.assertEqual(
                    _normalize_caps_for_translation("NATO Will CRUSH Russia WITHOUT Firing a SINGLE Shot!"),
                    "NATO Will crush Russia without Firing a single Shot!",
                )
                self.assertEqual(
                    _normalize_caps_for_translation(
                        "Putin\u2019s MOVES 40.000 Troops West (USA, USSR, FPV, USB, AI, UK, Navy)"
                    ),
                    "Putin\u2019s moves 40.000 Troops West (USA, USSR, FPV, USB, AI, UK, Navy)",
                )

                tier2_queries: list[str] = []

                class _CaptureNormalizedTranslator:
                    def __init__(self, source: str = "auto", target: str = "en") -> None:
                        pass

                    def translate(self, text: str) -> str:
                        tier2_queries.append(text)
                        return "NATO розгромить росію без жодного пострілу!"

                with patch.dict(sys.modules, {"deep_translator": types.SimpleNamespace(GoogleTranslator=_CaptureNormalizedTranslator)}):
                    t2_norm = translate_title_tier2("NATO Will CRUSH Russia WITHOUT Firing a SINGLE Shot!", "uk")
                self.assertEqual(tier2_queries, ["NATO Will crush Russia without Firing a single Shot!"])
                self.assertEqual(t2_norm, "NATO розгромить росію без жодного пострілу!")

                # 7) All 9 locale files define non-empty media.localizing_title
                for loc_code, _ in SUPPORTED_LANGUAGES:
                    loc_data = json.loads((locales_dir / f"{loc_code}.json").read_text(encoding="utf-8"))
                    self.assertTrue(loc_data.get("media.localizing_title", "").strip(), f"Missing in {loc_code}")
                self.assertEqual(t("media.localizing_title"), "Локалізую...")
                set_language("en")
                self.assertEqual(t("media.localizing_title"), "Localizing...")
                set_language("uk")

                # 8) download_btn is disabled and shows media.localizing_title during manual post-fetch
                # localization toggle, blocks _add(), and re-enables cleanly on completion AND on mid-flight toggle OFF
                mc.localize_title_switch.deselect()
                app.update()
                mc._localized_cache.clear()
                added_jobs: list[DownloadJob] = []
                orig_on_add = mc.on_add
                mc.on_add = lambda job, has_sep: added_jobs.append(job)

                gate_started = threading.Event()
                gate_release = threading.Event()

                def _gated_localizer(_meta: VideoMetadata, _lang: str) -> LocalizedMetadataResult:
                    gate_started.set()
                    gate_release.wait(timeout=2.0)
                    return LocalizedMetadataResult(
                        "Локалізовано після очікування",
                        meta_putin.original_thumbnail_url,
                        "tier2",
                    )

                mc.set_title_localizer(_gated_localizer)
                try:
                    with patch.object(mc, "_load_thumb"):
                        mc.localize_title_switch.select()
                        self.assertTrue(gate_started.wait(timeout=1.0))
                        self.assertEqual(mc.download_btn.cget("state"), "disabled")
                        self.assertEqual(mc.download_btn.cget("text"), t("media.localizing_title"))
                        mc._add()
                        self.assertEqual(added_jobs, [])

                        gate_release.set()
                        deadline = _t.monotonic() + 2.0
                        while _t.monotonic() < deadline and mc.is_localizing:
                            app.update()
                            _t.sleep(0.01)

                    self.assertFalse(mc.is_localizing)
                    self.assertEqual(mc.download_btn.cget("state"), "normal")
                    self.assertEqual(mc.download_btn.cget("text"), t("media.btn.download"))
                    self.assertEqual(mc.title_lbl.cget("text"), "Локалізовано після очікування")

                    # Mid-flight toggle OFF immediately restores button and ignores stale result
                    mc.localize_title_switch.deselect()
                    app.update()
                    mc._localized_cache.clear()
                    gate_started.clear()
                    gate_release.clear()
                    with patch.object(mc, "_load_thumb"):
                        mc.localize_title_switch.select()
                        self.assertTrue(gate_started.wait(timeout=1.0))
                        self.assertEqual(mc.download_btn.cget("state"), "disabled")
                        self.assertEqual(mc.download_btn.cget("text"), t("media.localizing_title"))

                        mc.localize_title_switch.deselect()
                        app.update()
                        self.assertFalse(mc.is_localizing)
                        self.assertEqual(mc.download_btn.cget("state"), "normal")
                        self.assertEqual(mc.download_btn.cget("text"), t("media.btn.download"))

                        gate_release.set()
                        _t.sleep(0.05)
                        app.update()
                    self.assertEqual(mc.title_lbl.cget("text"), "Putin\u2019s MOVES 40.000 Troops West")
                    self.assertEqual(mc.download_btn.cget("state"), "normal")
                    self.assertEqual(mc.download_btn.cget("text"), t("media.btn.download"))
                finally:
                    mc.set_title_localizer(None)
                    mc.on_add = orig_on_add
            finally:
                set_language(prev_lang)
                try:
                    if not app._closing:
                        app.on_close(force=True)
                except Exception:
                    pass

    def test_title_localizer_tier1_player_response_mymemory_and_segment_caps(self) -> None:
        import sys
        import types

        from yt_sniper.title_localizer import (
            _restore_segment_caps,
            localize_video_metadata,
            to_mymemory_locale,
            translate_title_tier2,
        )

        # 1) Tier 1 extracts localized videoDetails.title from ytInitialPlayerResponse
        # when og:title is unchanged English, and falls through to <title> when both match original.
        original_title = "DIGITAL CIRCUS: SIDESHOW - Ep 1 - The Train One"
        localized_uk = "ЦИФРОВИЙ ЦИРК: САЙДШОУ - Еп 1 - Про поїзд"
        player_json = json.dumps(
            {
                "videoDetails": {
                    "videoId": "HiV4mL3h-eg",
                    "title": localized_uk,
                }
            },
            ensure_ascii=False,
        )
        html_player_resp = (
            "<html><head>"
            f'<meta property="og:title" content="{original_title}">'
            '<meta property="og:image" content="https://i.ytimg.com/vi/HiV4mL3h-eg/maxresdefault.jpg">'
            f"<title>{original_title} - YouTube</title>"
            f"<script>var ytInitialPlayerResponse = {player_json};</script>"
            "</head></html>"
        )
        html_title_fallback = (
            "<html><head>"
            f'<meta property="og:title" content="{original_title}">'
            f"<title>{localized_uk} - YouTube</title>"
            '<script>var ytInitialPlayerResponse = {"videoDetails":{"title":"'
            + original_title
            + '"}};</script>'
            "</head></html>"
        )
        with tempfile.TemporaryDirectory() as td:
            cookies_file = Path(td) / "cookies.txt"
            cookies_file.write_text(".youtube.com\tTRUE\t/\tTRUE\t2147483647\tSID\tabc\n", encoding="utf-8")

            logs_pr: list[str] = []
            with patch(
                "yt_sniper.title_localizer.requests.get",
                return_value=types.SimpleNamespace(status_code=200, text=html_player_resp),
            ):
                res_pr = localize_video_metadata(
                    "https://youtu.be/HiV4mL3h-eg",
                    original_title,
                    "https://i.ytimg.com/vi/orig/hqdefault.jpg",
                    "uk",
                    cookies_path=cookies_file,
                    on_log=logs_pr.append,
                )
            self.assertEqual(res_pr.tier_used, "tier1")
            self.assertEqual(res_pr.title, localized_uk)
            self.assertEqual(res_pr.thumbnail_url, "https://i.ytimg.com/vi/HiV4mL3h-eg/maxresdefault.jpg")
            self.assertTrue(any("[localize]" in line and "ytInitialPlayerResponse" in line for line in logs_pr))

            logs_tag: list[str] = []
            with patch(
                "yt_sniper.title_localizer.requests.get",
                return_value=types.SimpleNamespace(status_code=200, text=html_title_fallback),
            ):
                res_tag = localize_video_metadata(
                    "https://youtu.be/HiV4mL3h-eg",
                    original_title,
                    "https://i.ytimg.com/vi/orig/hqdefault.jpg",
                    "uk",
                    cookies_path=cookies_file,
                    on_log=logs_tag.append,
                )
            self.assertEqual(res_tag.tier_used, "tier1")
            self.assertEqual(res_tag.title, localized_uk)
            self.assertTrue(any("[localize]" in line and "<title>" in line for line in logs_tag))

        # 2) MyMemory locale mapping and Tier 2 fallback when GoogleTranslator errors
        # and gtx returns text equivalent to the original.
        expected_mm_locales = {
            "uk": "uk-UA",
            "en": "en-US",
            "de": "de-DE",
            "es": "es-ES",
            "pl": "pl-PL",
            "pt_BR": "pt-BR",
            "tr": "tr-TR",
            "id": "id-ID",
            "hi": "hi-IN",
        }
        for ui_code, mm_code in expected_mm_locales.items():
            self.assertEqual(to_mymemory_locale(ui_code), mm_code)

        mm_calls: list[tuple[str, str, str]] = []

        class _RateLimitedGoogle:
            def __init__(self, source: str = "auto", target: str = "en") -> None:
                pass

            def translate(self, text: str) -> str:
                raise RuntimeError("429 Too Many Requests")

        class _FakeMyMemory:
            def __init__(self, source: str = "auto", target: str = "en-US") -> None:
                self.source = source
                self.target = target

            def translate(self, text: str) -> str:
                mm_calls.append((self.source, self.target, text))
                return "Цифровий цирк: Сайдшоу - Еп 1 - Про поїзд"

        gtx_unchanged = [[[original_title, original_title, None, None, 10]], None, "en"]
        logs_mm: list[str] = []
        fake_dt_mm = types.SimpleNamespace(
            GoogleTranslator=_RateLimitedGoogle,
            MyMemoryTranslator=_FakeMyMemory,
        )
        with patch.dict(sys.modules, {"deep_translator": fake_dt_mm}):
            with patch(
                "yt_sniper.title_localizer.requests.get",
                return_value=types.SimpleNamespace(status_code=200, json=lambda: gtx_unchanged),
            ):
                t2_mm = translate_title_tier2(original_title, "uk", on_log=logs_mm.append)
        self.assertEqual(len(mm_calls), 1)
        self.assertEqual(mm_calls[0][0], "en-US")
        self.assertEqual(mm_calls[0][1], "uk-UA")
        self.assertEqual(t2_mm, "ЦИФРОВИЙ ЦИРК: САЙДШОУ - Еп 1 - Про поїзд")
        self.assertTrue(any("[localize] Tier 2 (uk, MyMemory):" in line for line in logs_mm))

        # When MyMemory also fails, log error and return None
        class _FailingMyMemory:
            def __init__(self, source: str = "auto", target: str = "en-US") -> None:
                pass

            def translate(self, text: str) -> str:
                raise RuntimeError("MyMemory quota exceeded")

        logs_mm_err: list[str] = []
        fake_dt_mm_err = types.SimpleNamespace(
            GoogleTranslator=_RateLimitedGoogle,
            MyMemoryTranslator=_FailingMyMemory,
        )
        with patch.dict(sys.modules, {"deep_translator": fake_dt_mm_err}):
            with patch(
                "yt_sniper.title_localizer.requests.get",
                return_value=types.SimpleNamespace(status_code=200, json=lambda: gtx_unchanged),
            ):
                t2_mm_none = translate_title_tier2(original_title, "uk", on_log=logs_mm_err.append)
        self.assertIsNone(t2_mm_none)
        self.assertTrue(
            any("[localize] Tier 2 (uk, MyMemory):" in line and "quota exceeded" in line for line in logs_mm_err)
        )

        # 3) _restore_segment_caps(): full-title CAPS, matching segments, edge cases
        self.assertEqual(
            _restore_segment_caps("HELLO WORLD", "привіт світ"),
            "ПРИВІТ СВІТ",
        )
        self.assertEqual(
            _restore_segment_caps("NATO", "нато"),
            "нато",
        )
        self.assertEqual(
            _restore_segment_caps(
                "DIGITAL CIRCUS: SIDESHOW - Ep 1 - The Train One",
                "Цифровий цирк: Сайдшоу - Еп 1 - Про поїзд",
            ),
            "ЦИФРОВИЙ ЦИРК: САЙДШОУ - Еп 1 - Про поїзд",
        )
        self.assertEqual(
            _restore_segment_caps(
                "BREAKING NEWS | How Rockets Work",
                "Термінові новини | Як працюють ракети",
            ),
            "ТЕРМІНОВІ НОВИНИ | Як працюють ракети",
        )
        self.assertEqual(
            _restore_segment_caps("A - Test", "а - тест"),
            "а - тест",
        )
        self.assertEqual(
            _restore_segment_caps("DIGITAL CIRCUS - Episode 1", "Цифровий цирк"),
            "Цифровий цирк",
        )
        self.assertEqual(
            _restore_segment_caps(
                "NATO Will CRUSH Russia WITHOUT Firing a SINGLE Shot!",
                "NATO розгромить росію без жодного пострілу!",
            ),
            "NATO розгромить росію без жодного пострілу!",
        )

    def test_tier2_cooldown_state_reactive_abort_and_same_language_disable(self) -> None:
        import sys
        import time as _t
        import types
        from datetime import datetime

        from yt_sniper.title_localizer import (
            get_tier2_cooldown_state,
            is_title_in_locale,
            record_tier2_rate_limit,
            translate_title_tier2,
        )

        # 0) Verify media.localize_try_tomorrow exists with {time} in all 9 locales
        locales_dir = get_locales_dir()
        expected_hints = {
            "uk": "Спробуйте знову завтра о {time}",
            "en": "Try again tomorrow at {time}",
            "de": "Morgen um {time} erneut versuchen",
            "es": "Inténtalo de nuevo mañana a las {time}",
            "hi": "कल {time} बजे फिर से प्रयास करें",
            "id": "Coba lagi besok pukul {time}",
            "pl": "Spróbuj ponownie jutro o {time}",
            "pt_BR": "Tente novamente amanhã às {time}",
            "tr": "Yarın {time} itibarıyla tekrar deneyin",
        }
        for code, expected_str in expected_hints.items():
            data = json.loads((locales_dir / f"{code}.json").read_text(encoding="utf-8"))
            self.assertEqual(data.get("media.localize_try_tomorrow"), expected_str)

        # 1) state.json persistence, preserving first timestamp, exact HH:MM, and 24-hour expiry clearing
        with tempfile.TemporaryDirectory() as td:
            sp = Path(td) / "state.json"
            self.assertEqual(get_tier2_cooldown_state(state_path=sp), (False, None))

            t0 = datetime(2026, 12, 18, 14, 35, 12)
            self.assertEqual(record_tier2_rate_limit(state_path=sp, now=t0), "14:35")
            raw_state = json.loads(sp.read_text(encoding="utf-8"))
            self.assertEqual(raw_state["tier2_rate_limited_at"], "2026-12-18T14:35:12")

            # Subsequent record during active cooldown keeps the FIRST timestamp
            t1 = datetime(2026, 12, 18, 16, 10, 0)
            self.assertEqual(record_tier2_rate_limit(state_path=sp, now=t1), "14:35")

            # 23h59m47s later -> still active, exact HH:MM of the recorded error timestamp
            almost = datetime(2026, 12, 19, 14, 35, 11)
            self.assertEqual(get_tier2_cooldown_state(state_path=sp, now=almost), (True, "14:35"))

            # Exactly 24h later -> cleared from state.json
            expired = datetime(2026, 12, 19, 14, 35, 12)
            self.assertEqual(get_tier2_cooldown_state(state_path=sp, now=expired), (False, None))
            self.assertNotIn("tier2_rate_limited_at", json.loads(sp.read_text(encoding="utf-8")))

        # 2) Reactive abort when all Tier 2 engines fail with rate limit
        class _Google429:
            def __init__(self, source: str = "auto", target: str = "en") -> None:
                pass

            def translate(self, text: str) -> str:
                raise RuntimeError("TooManyRequests: 429")

        class _MyMemoryQuota:
            def __init__(self, source: str = "auto", target: str = "en-US") -> None:
                pass

            def translate(self, text: str) -> str:
                raise RuntimeError("MYMEMORY WARNING: YOU USED ALL AVAILABLE FREE TRANSLATIONS")

        rl_logs: list[str] = []
        fake_dt_rl = types.SimpleNamespace(
            GoogleTranslator=_Google429,
            MyMemoryTranslator=_MyMemoryQuota,
        )
        with patch.dict(sys.modules, {"deep_translator": fake_dt_rl}):
            with patch(
                "yt_sniper.title_localizer.requests.get",
                return_value=types.SimpleNamespace(status_code=429),
            ):
                res_abort = translate_title_tier2(
                    "Amazing Science Video Explained",
                    "uk",
                    on_log=rl_logs.append,
                )
        self.assertIsNone(res_abort)
        self.assertTrue(self._state_path.is_file())
        cd_active, cd_hhmm = get_tier2_cooldown_state()
        self.assertTrue(cd_active)
        assert cd_hhmm is not None
        self.assertTrue(
            any(
                f"[localize] Tier 2 rate limit recorded; cooldown active until tomorrow at {cd_hhmm}" in line
                for line in rl_logs
            )
        )

        # While cooldown is active, translate_title_tier2 skips ALL network requests immediately
        with patch("yt_sniper.title_localizer.requests.get") as mock_skip_http:
            with patch.dict(sys.modules, {"deep_translator": fake_dt_rl}):
                self.assertIsNone(translate_title_tier2("Another English Video", "uk"))
            mock_skip_http.assert_not_called()

        # 3) is_title_in_locale() heuristics across all 9 locales + negative cases
        self.assertTrue(is_title_in_locale("Як працюють квантові комп'ютери: простий огляд", "uk"))
        self.assertFalse(is_title_in_locale("Как работают квантовые компьютеры: обзор", "uk"))
        self.assertFalse(is_title_in_locale("How Quantum Computers Work", "uk"))
        self.assertTrue(is_title_in_locale("How to Build a Fast PC in 2026", "en"))
        self.assertFalse(is_title_in_locale("Bonjour le monde avec des amis pour la vie", "en"))
        self.assertTrue(is_title_in_locale("Warum das neue Modell für die Zukunft wichtig ist", "de"))
        self.assertTrue(is_title_in_locale("Cómo funciona el nuevo motor para el futuro", "es"))
        self.assertTrue(is_title_in_locale("Dlaczego ten nowy samochód jest tak szybki", "pl"))
        self.assertTrue(is_title_in_locale("Não acredito que isso aconteceu hoje em São Paulo", "pt_BR"))
        self.assertTrue(is_title_in_locale("Yeni bölüm çok güzel oldu ve herkes izledi", "tr"))
        self.assertTrue(is_title_in_locale("Cara membuat aplikasi sederhana dengan mudah untuk pemula", "id"))
        self.assertTrue(is_title_in_locale("नया वीडियो कैसे बनाएं पूरी जानकारी", "hi"))

        # 4) UI behavior in MediaCard: startup cooldown persistence, same-language disable,
        # reactive abort on live toggle, and active cooldown Tier 1 success vs miss.
        prev_lang = get_language()
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            cookies_file = tmp_path / "cookies.txt"
            cookies_file.write_text(".youtube.com\tTRUE\t/\tTRUE\t2147483647\tSID\tabc\n", encoding="utf-8")
            cfg = AppConfig(settings_path=tmp_path / "settings.json")
            cfg.set_cookies_path(cookies_file)
            cfg.set_language("en")

            # Startup with active cooldown already in state.json -> disabled + English hint
            app = YTSniperApp(cfg, start_hidden=True)
            try:
                app.update()
                mc = app.media_card
                self.assertEqual(mc.localize_title_switch.cget("state"), "disabled")
                self.assertEqual(mc.localize_hint_lbl.cget("text"), f"Try again tomorrow at {cd_hhmm}")

                # Switching UI language to uk updates hint immediately
                app._on_language_changed("uk")
                app.update()
                self.assertEqual(mc.localize_title_switch.cget("state"), "disabled")
                self.assertEqual(mc.localize_hint_lbl.cget("text"), f"Спробуйте знову завтра о {cd_hhmm}")

                # Same-language title (Ukrainian while UI is uk) -> disabled, OFF, EMPTY hint text
                uk_meta = VideoMetadata(
                    url="https://youtu.be/ukvid123456",
                    title="Як працюють ракети: детальний огляд",
                    channel="Канал",
                    duration_seconds=120,
                    duration_text="2:00",
                    thumbnail_url="https://i.ytimg.com/vi/uk/hqdefault.jpg",
                    video_options=[VideoFormatOption("1080p", 1080, 30, "137", "137")],
                    audio_options=[AudioTrackOption("UK", "uk", "Original", "140", "140")],
                    has_separate_audio=True,
                )
                tok = mc.begin_loading(uk_meta.url)
                with patch.object(mc, "_load_thumb"):
                    mc.show_metadata(tok, uk_meta)
                    app.update()
                self.assertEqual(mc.localize_title_switch.get(), 0)
                self.assertEqual(mc.localize_title_switch.cget("state"), "disabled")
                self.assertEqual(mc.localize_hint_lbl.cget("text"), "")
                self.assertEqual(mc.localize_hint_lbl.winfo_manager(), "")

                # Active cooldown + English video while UI is uk:
                # Case A: Tier 1 finds official Ukrainian title -> toggle stays ENABLED, empty hint
                en_meta = VideoMetadata(
                    url="https://youtu.be/HiV4mL3h-eg",
                    title="DIGITAL CIRCUS: SIDESHOW - Ep 1 - The Train One",
                    channel="GLITCH",
                    duration_seconds=180,
                    duration_text="3:00",
                    thumbnail_url="https://i.ytimg.com/vi/HiV4mL3h-eg/hqdefault.jpg",
                    video_options=[VideoFormatOption("1080p", 1080, 30, "137", "137")],
                    audio_options=[AudioTrackOption("EN", "en", "Original", "140", "140")],
                    has_separate_audio=True,
                )
                official_uk = "ЦИФРОВИЙ ЦИРК: САЙДШОУ - Еп 1 - Про поїзд"
                player_json = json.dumps({"videoDetails": {"title": official_uk}}, ensure_ascii=False)
                html_has_t1 = (
                    '<html><head><meta property="og:title" content="'
                    + en_meta.title
                    + f'"><script>var ytInitialPlayerResponse = {player_json};</script></head></html>'
                )
                env_with_cookies = EnvironmentStatus(
                    yt_dlp_ok=True, ffmpeg_ok=True, ffprobe_ok=True,
                    cookies_ok=True, cookies_path=cookies_file, base_dir=tmp_path,
                )
                with patch.object(cfg, "check_environment", return_value=env_with_cookies):
                    with patch(
                        "yt_sniper.title_localizer.requests.get",
                        return_value=types.SimpleNamespace(status_code=200, text=html_has_t1),
                    ):
                        with patch.object(mc, "_load_thumb"):
                            tok_a = mc.begin_loading(en_meta.url)
                            mc.show_metadata(tok_a, en_meta)
                            deadline = _t.monotonic() + 2.0
                            while _t.monotonic() < deadline and mc._is_probing_tier1:
                                app.update()
                                _t.sleep(0.01)
                self.assertEqual(mc.localize_title_switch.cget("state"), "normal")
                self.assertEqual(mc.localize_hint_lbl.cget("text"), "")

                # Case B: Tier 1 misses (unchanged English) -> toggle DISABLED & OFF, shows hint
                mc._localized_cache.clear()
                en_meta_miss = VideoMetadata(
                    url="https://youtu.be/miss1234567",
                    title="Random Unlocalized Science Video",
                    channel="Sci",
                    duration_seconds=180,
                    duration_text="3:00",
                    thumbnail_url="https://i.ytimg.com/vi/miss/hqdefault.jpg",
                    video_options=[VideoFormatOption("1080p", 1080, 30, "137", "137")],
                    audio_options=[AudioTrackOption("EN", "en", "Original", "140", "140")],
                    has_separate_audio=True,
                )
                html_no_t1 = (
                    f'<html><head><meta property="og:title" content="{en_meta_miss.title}"></head></html>'
                )
                with patch.object(cfg, "check_environment", return_value=env_with_cookies):
                    with patch(
                        "yt_sniper.title_localizer.requests.get",
                        return_value=types.SimpleNamespace(status_code=200, text=html_no_t1),
                    ):
                        with patch.object(mc, "_load_thumb"):
                            tok_b = mc.begin_loading(en_meta_miss.url)
                            mc.show_metadata(tok_b, en_meta_miss)
                            deadline = _t.monotonic() + 2.0
                            while _t.monotonic() < deadline and mc._is_probing_tier1:
                                app.update()
                                _t.sleep(0.01)
                self.assertEqual(mc.localize_title_switch.get(), 0)
                self.assertEqual(mc.localize_title_switch.cget("state"), "disabled")
                self.assertEqual(mc.localize_hint_lbl.cget("text"), f"Спробуйте знову завтра о {cd_hhmm}")

                # Switching UI language to en on this English video -> Priority 1 (same language) wins: empty hint!
                app._on_language_changed("en")
                app.update()
                self.assertEqual(mc.localize_title_switch.get(), 0)
                self.assertEqual(mc.localize_title_switch.cget("state"), "disabled")
                self.assertEqual(mc.localize_hint_lbl.cget("text"), "")

                # Live Tier 2 rate-limit abort: clear cooldown, toggle ON, hit 429 -> abort, OFF, disabled, hint shown
                self._state_path.unlink(missing_ok=True)
                app._on_language_changed("uk")
                app.update()
                mc._localized_cache.clear()
                en_meta_live = VideoMetadata(
                    url="https://youtu.be/live429abcd",
                    title="How Black Holes Actually Work",
                    channel="Space",
                    duration_seconds=200,
                    duration_text="3:20",
                    thumbnail_url="https://i.ytimg.com/vi/bh/hqdefault.jpg",
                    video_options=[VideoFormatOption("1080p", 1080, 30, "137", "137")],
                    audio_options=[AudioTrackOption("EN", "en", "Original", "140", "140")],
                    has_separate_audio=True,
                )
                with patch.object(mc, "_load_thumb"):
                    tok_c = mc.begin_loading(en_meta_live.url)
                    mc.show_metadata(tok_c, en_meta_live)
                    app.update()
                self.assertEqual(mc.localize_title_switch.cget("state"), "normal")
                self.assertEqual(mc.localize_hint_lbl.cget("text"), "")

                env_no_cookies = EnvironmentStatus(
                    yt_dlp_ok=True, ffmpeg_ok=True, ffprobe_ok=True,
                    cookies_ok=False, cookies_path=tmp_path / "missing.txt", base_dir=tmp_path,
                )
                with patch.dict(sys.modules, {"deep_translator": fake_dt_rl}):
                    with patch.object(cfg, "check_environment", return_value=env_no_cookies):
                        with patch(
                            "yt_sniper.title_localizer.requests.get",
                            return_value=types.SimpleNamespace(status_code=429),
                        ):
                            with patch.object(mc, "_load_thumb"):
                                mc.localize_title_switch.select()
                                deadline = _t.monotonic() + 2.0
                                while _t.monotonic() < deadline and mc.is_localizing:
                                    app.update()
                                    _t.sleep(0.01)
                cd_live_active, cd_live_hhmm = get_tier2_cooldown_state()
                self.assertTrue(cd_live_active)
                assert cd_live_hhmm is not None
                self.assertEqual(mc.meta.title, "How Black Holes Actually Work")
                self.assertEqual(mc.title_lbl.cget("text"), "How Black Holes Actually Work")
                self.assertEqual(mc.localize_title_switch.get(), 0)
                self.assertEqual(mc.localize_title_switch.cget("state"), "disabled")
                self.assertEqual(mc.localize_hint_lbl.cget("text"), f"Спробуйте знову завтра о {cd_live_hhmm}")
            finally:
                set_language(prev_lang)
                try:
                    if not app._closing:
                        app.on_close(force=True)
                except Exception:
                    pass

    def test_tier1_yt_initial_data_and_cookieless_fetch(self) -> None:
        import types

        from yt_sniper.title_localizer import (
            extract_tier1_candidates,
            localize_video_metadata,
        )

        original_title = "DIGITAL CIRCUS: SIDESHOW - Ep 1 -  The Train One"
        official_uk = "ЦИФРОВИЙ ЦИРК: САЙДШОУ - Епізод 1 - Той Самий Потяг"
        sidebar_compact = "Інше рекомендоване відео (compactVideoRenderer)"
        sidebar_lockup = "Ще одне відео з бічної панелі (lockupViewModel)"

        yt_initial_data = {
            "contents": {
                "twoColumnWatchNextResults": {
                    "results": {
                        "results": {
                            "contents": [
                                {
                                    "videoPrimaryInfoRenderer": {
                                        "title": {
                                            "runs": [
                                                {"text": "ЦИФРОВИЙ ЦИРК: САЙДШОУ "},
                                                {"text": "- Епізод 1 - Той Самий Потяг"},
                                            ]
                                        }
                                    }
                                }
                            ]
                        }
                    },
                    "secondaryResults": {
                        "secondaryResults": {
                            "results": [
                                {
                                    "compactVideoRenderer": {
                                        "title": {"simpleText": sidebar_compact}
                                    }
                                },
                                {
                                    "lockupViewModel": {
                                        "metadata": {
                                            "lockupMetadataViewModel": {
                                                "title": {"content": sidebar_lockup}
                                            }
                                        }
                                    }
                                },
                            ]
                        }
                    },
                }
            }
        }
        player_json = json.dumps({"videoDetails": {"title": original_title}}, ensure_ascii=False)
        html_doc = (
            "<html><head>"
            f'<meta property="og:title" content="{original_title}">'
            '<meta property="og:image" content="https://i.ytimg.com/vi/HiV4mL3h-eg/maxresdefault.jpg">'
            f"<title>{original_title} - YouTube</title>"
            f"<script>var ytInitialPlayerResponse = {player_json};</script>"
            f"<script>var ytInitialData = {json.dumps(yt_initial_data, ensure_ascii=False)};</script>"
            "</head></html>"
        )

        candidates, thumb = extract_tier1_candidates(html_doc)
        self.assertEqual(candidates[0], ("ytInitialData", official_uk))
        self.assertEqual(thumb, "https://i.ytimg.com/vi/HiV4mL3h-eg/maxresdefault.jpg")
        all_titles = [title for _src, title in candidates]
        self.assertNotIn(sidebar_compact, all_titles)
        self.assertNotIn(sidebar_lockup, all_titles)

        # Sidebar-only ytInitialData MUST NOT produce a ytInitialData candidate
        sidebar_only_data = {
            "contents": {
                "twoColumnWatchNextResults": {
                    "results": {"results": {"contents": []}},
                    "secondaryResults": {
                        "secondaryResults": {
                            "results": [
                                {"compactVideoRenderer": {"title": {"simpleText": sidebar_compact}}},
                                {"lockupViewModel": {"title": {"simpleText": sidebar_lockup}}},
                            ]
                        }
                    },
                }
            }
        }
        html_sidebar_only = (
            "<html><head>"
            f"<script>var ytInitialData = {json.dumps(sidebar_only_data, ensure_ascii=False)};</script>"
            "</head></html>"
        )
        sb_candidates, _sb_thumb = extract_tier1_candidates(html_sidebar_only)
        self.assertEqual(sb_candidates, [])

        # simpleText inside videoPrimaryInfoRenderer.title is also supported
        simple_data = {
            "contents": {
                "twoColumnWatchNextResults": {
                    "results": {
                        "results": {
                            "contents": [
                                {"videoPrimaryInfoRenderer": {"title": {"simpleText": official_uk}}}
                            ]
                        }
                    }
                }
            }
        }
        html_simple = (
            "<html><head>"
            f"<script>var ytInitialData = {json.dumps(simple_data, ensure_ascii=False)};</script>"
            "</head></html>"
        )
        simple_candidates, _ = extract_tier1_candidates(html_simple)
        self.assertEqual(simple_candidates, [("ytInitialData", official_uk)])

        # Cookie-less Tier 1 fetch sends hl=uk and Accept-Language starting with uk-UA, no cookies
        logs: list[str] = []
        with patch(
            "yt_sniper.title_localizer.requests.get",
            return_value=types.SimpleNamespace(status_code=200, text=html_doc),
        ) as mock_get:
            res = localize_video_metadata(
                "https://www.youtube.com/watch?v=HiV4mL3h-eg",
                original_title,
                "https://i.ytimg.com/vi/orig/hqdefault.jpg",
                "uk",
                cookies_path=None,
                on_log=logs.append,
            )
        mock_get.assert_called_once()
        args, kwargs = mock_get.call_args
        self.assertEqual(args[0], "https://www.youtube.com/watch?v=HiV4mL3h-eg&hl=uk")
        self.assertNotIn("cookies", kwargs)
        self.assertNotIn("params", kwargs)
        self.assertTrue(kwargs["headers"]["Accept-Language"].startswith("uk-UA"))
        self.assertEqual(res.tier_used, "tier1")
        self.assertEqual(res.title, official_uk)
        self.assertTrue(any("[localize] Tier 1 (uk, ytInitialData):" in line for line in logs))

    def test_tier1_url_canonicalization_recursive_yt_initial_data_and_unified_search_ui(self) -> None:
        import threading
        import time as _t
        import types

        from yt_sniper.title_localizer import (
            build_tier1_watch_url,
            extract_tier1_candidates,
            localize_video_metadata,
        )

        # 1) Canonical URL construction across youtu.be, watch, shorts, embed
        self.assertEqual(
            build_tier1_watch_url("https://youtu.be/HiV4mL3h-eg", "uk"),
            "https://www.youtube.com/watch?v=HiV4mL3h-eg&hl=uk",
        )
        self.assertEqual(
            build_tier1_watch_url("https://youtu.be/HiV4mL3h-eg?si=abc123", "uk"),
            "https://www.youtube.com/watch?v=HiV4mL3h-eg&hl=uk",
        )
        self.assertEqual(
            build_tier1_watch_url("https://www.youtube.com/shorts/HiV4mL3h-eg", "de"),
            "https://www.youtube.com/watch?v=HiV4mL3h-eg&hl=de",
        )
        self.assertEqual(
            build_tier1_watch_url("https://www.youtube.com/embed/HiV4mL3h-eg", "es"),
            "https://www.youtube.com/watch?v=HiV4mL3h-eg&hl=es",
        )

        # 2) Verify all 9 locales define url.btn.searching
        locales_dir = get_locales_dir()
        for code, _ in SUPPORTED_LANGUAGES:
            loc_data = json.loads((locales_dir / f"{code}.json").read_text(encoding="utf-8"))
            self.assertTrue(loc_data.get("url.btn.searching", "").strip(), f"Missing url.btn.searching in {code}")
        self.assertEqual(
            json.loads((locales_dir / "en.json").read_text(encoding="utf-8"))["url.btn.searching"],
            "Searching...",
        )
        self.assertEqual(
            json.loads((locales_dir / "uk.json").read_text(encoding="utf-8"))["url.btn.searching"],
            "Шукаю...",
        )

        # 3) Recursive videoPrimaryInfoRenderer lookup in non-standard ytInitialData structure
        official_uk = "ЦИФРОВИЙ ЦИРК: САЙДШОУ - Епізод 1 - Той Самий Потяг"
        sidebar_bad = "НЕПРАВИЛЬНЕ БОКОВЕ ВІДЕО"
        nested_data = {
            "secondaryResults": {
                "compactVideoRenderer": {
                    "videoPrimaryInfoRenderer": {
                        "title": {"simpleText": sidebar_bad}
                    }
                }
            },
            "customRoot": [
                {
                    "lockupViewModel": {
                        "videoPrimaryInfoRenderer": {
                            "title": {"simpleText": sidebar_bad}
                        }
                    }
                },
                {
                    "nestedWrapper": {
                        "items": [
                            {
                                "videoPrimaryInfoRenderer": {
                                    "title": {
                                        "runs": [
                                            {"text": "ЦИФРОВИЙ ЦИРК: САЙДШОУ - "},
                                            {"text": "Епізод 1 - Той Самий Потяг"},
                                        ]
                                    }
                                }
                            }
                        ]
                    }
                },
            ],
        }
        html_nested = (
            "<html><head>"
            f"<script>var ytInitialData = {json.dumps(nested_data, ensure_ascii=False)};</script>"
            "</head></html>"
        )
        candidates, _ = extract_tier1_candidates(html_nested)
        self.assertEqual(candidates, [("ytInitialData", official_uk)])

        # 4) Regex fallback when ytInitialData JSON is malformed / truncated
        html_malformed = (
            "<html><head><script>var ytInitialData = "
            '{"broken": [1, 2, "videoPrimaryInfoRenderer":{"title":{"runs":[{"text":"'
            + official_uk
            + '"}]}}'
            ";</script></head></html>"
        )
        regex_candidates, _ = extract_tier1_candidates(html_malformed)
        self.assertEqual(regex_candidates, [("ytInitialData", official_uk)])

        # 5) Diagnostic logging when ytInitialData is missing or unchanged
        orig_en = "DIGITAL CIRCUS: SIDESHOW - Ep 1 -  The Train One"
        logs_missing: list[str] = []
        with patch(
            "yt_sniper.title_localizer.requests.get",
            return_value=types.SimpleNamespace(status_code=200, text="<html></html>"),
        ) as mock_get_missing:
            with patch("yt_sniper.title_localizer.translate_title_tier2", return_value=None):
                localize_video_metadata(
                    "https://youtu.be/HiV4mL3h-eg",
                    orig_en,
                    None,
                    "uk",
                    on_log=logs_missing.append,
                )
        self.assertEqual(mock_get_missing.call_args.args[0], "https://www.youtube.com/watch?v=HiV4mL3h-eg&hl=uk")
        self.assertTrue(any("ytInitialData=missing" in line for line in logs_missing))

        logs_unchanged: list[str] = []
        html_unchanged = (
            "<html><head><script>var ytInitialData = "
            + json.dumps({"videoPrimaryInfoRenderer": {"title": {"runs": [{"text": orig_en}]}}})
            + ";</script></head></html>"
        )
        with patch(
            "yt_sniper.title_localizer.requests.get",
            return_value=types.SimpleNamespace(status_code=200, text=html_unchanged),
        ):
            with patch("yt_sniper.title_localizer.translate_title_tier2", return_value=None):
                localize_video_metadata(
                    "https://youtu.be/HiV4mL3h-eg",
                    orig_en,
                    None,
                    "uk",
                    on_log=logs_unchanged.append,
                )
        self.assertTrue(
            any("videoPrimaryInfoRenderer=unchanged:" in line and orig_en in line for line in logs_unchanged)
        )

        # 5b) Cookie-less primary Tier 1 fetch even when cookies.txt is provided,
        # and conditional retry WITH cookies only on HTTP error or consent/missing-ytInitialData gate
        with tempfile.TemporaryDirectory() as ck_td:
            ck_path = Path(ck_td) / "cookies.txt"
            ck_path.write_text(".youtube.com\tTRUE\t/\tTRUE\t2147483647\tSID\tabc\n", encoding="utf-8")

            logs_no_ck: list[str] = []
            with patch(
                "yt_sniper.title_localizer.requests.get",
                return_value=types.SimpleNamespace(status_code=200, text=html_nested),
            ) as mock_primary:
                res_no_ck = localize_video_metadata(
                    "https://youtu.be/HiV4mL3h-eg",
                    orig_en,
                    None,
                    "uk",
                    cookies_path=ck_path,
                    on_log=logs_no_ck.append,
                )
            mock_primary.assert_called_once()
            self.assertNotIn("cookies", mock_primary.call_args.kwargs)
            self.assertEqual(res_no_ck.tier_used, "tier1")
            self.assertEqual(res_no_ck.title, official_uk)
            self.assertTrue(any("cookies=no" in line for line in logs_no_ck))

            # Retry with cookies when primary returns HTTP 403
            logs_http_retry: list[str] = []
            seen_cookies_flag: list[bool] = []

            def _http_403_then_ok(_url, **kw):
                has_ck = "cookies" in kw
                seen_cookies_flag.append(has_ck)
                if not has_ck:
                    return types.SimpleNamespace(status_code=403, text="")
                return types.SimpleNamespace(status_code=200, text=html_nested)

            with patch("yt_sniper.title_localizer.requests.get", side_effect=_http_403_then_ok):
                res_403 = localize_video_metadata(
                    "https://youtu.be/HiV4mL3h-eg",
                    orig_en,
                    None,
                    "uk",
                    cookies_path=ck_path,
                    on_log=logs_http_retry.append,
                )
            self.assertEqual(seen_cookies_flag, [False, True])
            self.assertEqual(res_403.tier_used, "tier1")
            self.assertEqual(res_403.title, official_uk)
            self.assertTrue(any("cookies=no" in line and "retrying with cookies" in line for line in logs_http_retry))
            self.assertTrue(any("cookies=yes" in line and official_uk in line for line in logs_http_retry))

            # Retry with cookies when primary returns consent/missing-ytInitialData gate
            logs_gate_retry: list[str] = []
            seen_gate_flag: list[bool] = []
            consent_html = "<html><head><title>Before you continue to YouTube</title></head><body>consent.youtube.com</body></html>"

            def _consent_then_ok(_url, **kw):
                has_ck = "cookies" in kw
                seen_gate_flag.append(has_ck)
                if not has_ck:
                    return types.SimpleNamespace(status_code=200, text=consent_html)
                return types.SimpleNamespace(status_code=200, text=html_nested)

            with patch("yt_sniper.title_localizer.requests.get", side_effect=_consent_then_ok):
                res_gate = localize_video_metadata(
                    "https://youtu.be/HiV4mL3h-eg",
                    orig_en,
                    None,
                    "uk",
                    cookies_path=ck_path,
                    on_log=logs_gate_retry.append,
                )
            self.assertEqual(seen_gate_flag, [False, True])
            self.assertEqual(res_gate.tier_used, "tier1")
            self.assertEqual(res_gate.title, official_uk)
            self.assertTrue(any("cookies=no" in line and "gate/missing data" in line for line in logs_gate_retry))
            self.assertTrue(any("cookies=yes" in line and official_uk in line for line in logs_gate_retry))

        # 6) Unified search button state: Searching... ONLY on the clicked button,
        # other button disabled with normal text, Download disabled without Localizing...
        prev_lang = get_language()
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            cfg = AppConfig(settings_path=tmp_path / "settings.json")
            cfg.set_language("uk")
            app = YTSniperApp(cfg, start_hidden=True)
            try:
                app.update()
                env_ok = EnvironmentStatus(
                    yt_dlp_ok=True, ffmpeg_ok=True, ffprobe_ok=True,
                    cookies_ok=False, cookies_path=tmp_path / "missing.txt", base_dir=tmp_path,
                )
                sample_meta = VideoMetadata(
                    url="https://youtu.be/HiV4mL3h-eg",
                    title=official_uk,
                    channel="GLITCH",
                    duration_seconds=180,
                    duration_text="3:00",
                    thumbnail_url="https://i.ytimg.com/vi/HiV4mL3h-eg/hqdefault.jpg",
                    video_options=[VideoFormatOption("1080p", 1080, 30, "137", "137")],
                    audio_options=[AudioTrackOption("EN", "en", "Original", "140", "140")],
                    has_separate_audio=True,
                    original_title=orig_en,
                    original_thumbnail_url="https://i.ytimg.com/vi/HiV4mL3h-eg/hqdefault.jpg",
                )

                import queue as _q

                ui_tasks: _q.Queue = _q.Queue()

                def _drain_ui() -> None:
                    while True:
                        try:
                            fn = ui_tasks.get_nowait()
                        except _q.Empty:
                            break
                        fn()
                    app.update()

                started = threading.Event()
                release = threading.Event()

                def _slow_fetch(_url, **_kw):
                    started.set()
                    release.wait(timeout=2.0)
                    return sample_meta

                # Case A: User clicks Find (url_bar.fetch)
                app.url_bar._set_text("https://youtu.be/HiV4mL3h-eg")
                with patch.object(app, "ui_call", side_effect=ui_tasks.put):
                    with patch.object(cfg, "check_environment", return_value=env_ok):
                        with patch.object(app.engine, "fetch_metadata", side_effect=_slow_fetch):
                            with patch.object(app.media_card, "_load_thumb"):
                                app.url_bar.fetch()
                                self.assertTrue(started.wait(timeout=1.0))
                                _drain_ui()
                                self.assertEqual(app.url_bar.fetch_btn.cget("state"), "disabled")
                                self.assertEqual(app.url_bar.fetch_btn.cget("text"), "Шукаю...")
                                self.assertEqual(app.url_bar.paste_btn.cget("state"), "disabled")
                                self.assertEqual(app.url_bar.paste_btn.cget("text"), t("url.btn.paste_fetch"))
                                self.assertEqual(app.media_card.download_btn.cget("state"), "disabled")
                                self.assertEqual(app.media_card.download_btn.cget("text"), t("media.btn.download"))

                                release.set()
                                deadline = _t.monotonic() + 2.0
                                while _t.monotonic() < deadline and app._is_fetching:
                                    _drain_ui()
                                    _t.sleep(0.01)

                self.assertEqual(app.url_bar.fetch_btn.cget("state"), "normal")
                self.assertEqual(app.url_bar.fetch_btn.cget("text"), t("url.btn.fetch"))
                self.assertEqual(app.url_bar.paste_btn.cget("state"), "normal")
                self.assertEqual(app.url_bar.paste_btn.cget("text"), t("url.btn.paste_fetch"))
                self.assertEqual(app.media_card.download_btn.cget("state"), "normal")
                self.assertEqual(app.media_card.download_btn.cget("text"), t("media.btn.download"))
                self.assertEqual(app.media_card.title_lbl.cget("text"), official_uk)

                # Case B: User clicks Paste & Find (url_bar.paste_and_fetch)
                started.clear()
                release.clear()
                with patch.object(app, "ui_call", side_effect=ui_tasks.put):
                    with patch("yt_sniper.ui.url_bar.get_clipboard_text", return_value="https://youtu.be/HiV4mL3h-eg"):
                        with patch.object(cfg, "check_environment", return_value=env_ok):
                            with patch.object(app.engine, "fetch_metadata", side_effect=_slow_fetch):
                                with patch.object(app.media_card, "_load_thumb"):
                                    app.url_bar.paste_and_fetch()
                                    self.assertTrue(started.wait(timeout=1.0))
                                    _drain_ui()
                                    self.assertEqual(app.url_bar.paste_btn.cget("state"), "disabled")
                                    self.assertEqual(app.url_bar.paste_btn.cget("text"), "Шукаю...")
                                    self.assertEqual(app.url_bar.fetch_btn.cget("state"), "disabled")
                                    self.assertEqual(app.url_bar.fetch_btn.cget("text"), t("url.btn.fetch"))
                                    self.assertEqual(app.media_card.download_btn.cget("state"), "disabled")
                                    self.assertEqual(app.media_card.download_btn.cget("text"), t("media.btn.download"))

                                    release.set()
                                    deadline = _t.monotonic() + 2.0
                                    while _t.monotonic() < deadline and app._is_fetching:
                                        _drain_ui()
                                        _t.sleep(0.01)

                self.assertEqual(app.url_bar.fetch_btn.cget("state"), "normal")
                self.assertEqual(app.url_bar.fetch_btn.cget("text"), t("url.btn.fetch"))
                self.assertEqual(app.url_bar.paste_btn.cget("state"), "normal")
                self.assertEqual(app.url_bar.paste_btn.cget("text"), t("url.btn.paste_fetch"))
                self.assertEqual(app.media_card.download_btn.cget("state"), "normal")
            finally:
                set_language(prev_lang)
                try:
                    if not app._closing:
                        app.on_close(force=True)
                except Exception:
                    pass

    def test_metadata_fetch_cancel_button_token_and_subprocess_cleanup(self) -> None:
        import queue as _q
        import threading
        import time as _t

        prev_lang = get_language()
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            cfg = AppConfig(settings_path=tmp_path / "settings.json")
            cfg.set_language("uk")
            cfg.yt_dlp_path = tmp_path / "yt-dlp.exe"
            app = YTSniperApp(cfg, start_hidden=True)
            try:
                app.update()
                env_ok = EnvironmentStatus(
                    yt_dlp_ok=True,
                    ffmpeg_ok=True,
                    ffprobe_ok=True,
                    cookies_ok=False,
                    cookies_path=tmp_path / "missing.txt",
                    base_dir=tmp_path,
                )
                ui_tasks: _q.Queue = _q.Queue()

                def _drain_ui() -> None:
                    while True:
                        try:
                            fn = ui_tasks.get_nowait()
                        except _q.Empty:
                            break
                        fn()
                    app.update()

                raw_json = json.dumps({
                    "id": "cancel123",
                    "title": "Should Never Appear After Cancel",
                    "uploader": "Channel",
                    "duration": 60,
                    "language": "en",
                    "formats": [
                        {"format_id": "137", "vcodec": "avc1", "acodec": "none", "ext": "mp4", "height": 1080, "fps": 30},
                        {"format_id": "140", "vcodec": "none", "acodec": "mp4a", "ext": "m4a", "language": "en", "abr": 128},
                    ],
                }).encode("utf-8")

                proc_started = threading.Event()
                proc_release = threading.Event()

                class _BlockingFakePopen:
                    def __init__(self, *_a, **_kw) -> None:
                        self.pid = 99999
                        self.terminated = False
                        self.killed = False
                        self.returncode: int | None = None

                    def communicate(self, timeout=None):
                        proc_started.set()
                        proc_release.wait(timeout=2.0)
                        if self.returncode is None:
                            self.returncode = 0
                        return raw_json, b""

                    def poll(self):
                        return self.returncode

                    def terminate(self):
                        self.terminated = True
                        self.returncode = -15
                        proc_release.set()

                    def kill(self):
                        self.killed = True
                        self.returncode = -9
                        proc_release.set()

                active_procs: list[_BlockingFakePopen] = []

                def _make_popen(*args, **kwargs):
                    p = _BlockingFakePopen(*args, **kwargs)
                    active_procs.append(p)
                    return p

                # 1) Click × button during Fetching metadata...
                app._log_buffer.clear()
                app.url_bar._set_text("https://youtu.be/cancel123")
                gen_before = app._fetch_gen
                with patch.object(app, "ui_call", side_effect=ui_tasks.put):
                    with patch.object(cfg, "check_environment", return_value=env_ok):
                        with patch("yt_sniper.engine.subprocess.Popen", side_effect=_make_popen):
                            with patch("yt_sniper.ui.app.ErrorDialog") as mock_err_dlg:
                                app.url_bar.fetch()
                                self.assertTrue(proc_started.wait(timeout=1.0))
                                _drain_ui()
                                self.assertEqual(app._fetch_gen, gen_before + 1)
                                self.assertEqual(app.media_card._state, "loading")
                                self.assertEqual(app.media_card.reset_btn.winfo_manager(), "grid")
                                self.assertEqual(app.media_card.reset_btn.cget("state"), "normal")
                                self.assertEqual(app.url_bar.fetch_btn.cget("state"), "disabled")
                                self.assertEqual(app.url_bar.fetch_btn.cget("text"), "Шукаю...")
                                self.assertEqual(app.url_bar.paste_btn.cget("state"), "disabled")

                                # Click × button while fetching
                                gen_during = app._fetch_gen
                                app.media_card.reset_btn.invoke()
                                _drain_ui()

                                self.assertEqual(app._fetch_gen, gen_during + 1)
                                self.assertFalse(app._is_fetching)
                                self.assertTrue(active_procs[0].terminated or active_procs[0].killed)
                                self.assertEqual(app.url_bar.fetch_btn.cget("state"), "normal")
                                self.assertEqual(app.url_bar.fetch_btn.cget("text"), t("url.btn.fetch"))
                                self.assertEqual(app.url_bar.paste_btn.cget("state"), "normal")
                                self.assertEqual(app.url_bar.paste_btn.cget("text"), t("url.btn.paste_fetch"))
                                self.assertEqual(app.media_card._state, "idle")
                                self.assertEqual(app.media_card.reset_btn.winfo_manager(), "")
                                self.assertEqual(app.media_card.title_lbl.cget("text"), t("media.no_video"))
                                self.assertTrue(any("[fetch] Cancelled by user" in line for line in app._log_buffer))

                                # Wait briefly and drain any late callbacks from aborted worker
                                _t.sleep(0.05)
                                _drain_ui()
                                self.assertEqual(app.media_card._state, "idle")
                                self.assertEqual(app.media_card.title_lbl.cget("text"), t("media.no_video"))
                                mock_err_dlg.assert_not_called()

                # 2) Stale late result/error from an aborted worker is silently ignored
                late_started = threading.Event()
                late_release = threading.Event()
                late_done = threading.Event()

                def _late_error_fetch(_url, **_kw):
                    late_started.set()
                    late_release.wait(timeout=2.0)
                    late_done.set()
                    raise RuntimeError("late worker failure after cancel")

                with patch.object(app, "ui_call", side_effect=ui_tasks.put):
                    with patch.object(cfg, "check_environment", return_value=env_ok):
                        with patch.object(app.engine, "fetch_metadata", side_effect=_late_error_fetch):
                            with patch("yt_sniper.ui.app.ErrorDialog") as mock_err_dlg:
                                app.url_bar._set_text("https://youtu.be/latefail123")
                                app.url_bar.fetch()
                                self.assertTrue(late_started.wait(timeout=1.0))
                                _drain_ui()
                                # Cancel via Esc key
                                app._on_escape_key()
                                _drain_ui()
                                self.assertFalse(app._is_fetching)
                                self.assertEqual(app.media_card._state, "idle")
                                self.assertEqual(app.url_bar.fetch_btn.cget("state"), "normal")
                                self.assertEqual(app.url_bar.paste_btn.cget("state"), "normal")

                                late_release.set()
                                self.assertTrue(late_done.wait(timeout=1.0))
                                _t.sleep(0.05)
                                _drain_ui()
                                self.assertEqual(app.media_card._state, "idle")
                                self.assertEqual(app.media_card.title_lbl.cget("text"), t("media.no_video"))
                                mock_err_dlg.assert_not_called()
            finally:
                set_language(prev_lang)
                try:
                    if not app._closing:
                        app.on_close(force=True)
                except Exception:
                    pass

    def test_language_switch_async_no_freeze_original_fastpath_and_queue_header_fit(self) -> None:
        import threading
        import time as _t
        import tkinter.font as tkfont

        from yt_sniper.title_localizer import LocalizedMetadataResult

        prev_lang = get_language()
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            long_dl = tmp_path / "VeryLongCustomDownloadsFolderNameForHeaderFitCheck"
            long_dl.mkdir()
            cfg = AppConfig(settings_path=tmp_path / "settings.json")
            cfg.set_language("uk")
            cfg.set_downloads_dir(long_dl)
            app = YTSniperApp(cfg, start_hidden=True)
            try:
                app.update()
                mc = app.media_card
                qp = app.queue_panel

                # 1) Queue header controls auto-size cleanly across ALL 9 locales (including Spanish)
                # at both default width and MIN_WIDTH with a long downloads folder path.
                for win_w in (980, MIN_WIDTH):
                    app.geometry(f"{win_w}x700+-32000+-32000")
                    for code, _label in SUPPORTED_LANGUAGES:
                        app._on_language_changed(code)
                        app.update()
                        hdr_w = qp._header_frame.winfo_width()
                        for name, is_btn in (
                            ("header_lbl", False),
                            ("cancel_all_btn", True),
                            ("change_folder_btn", True),
                            ("open_folder_btn", True),
                            ("clear_menu_btn", True),
                        ):
                            w = getattr(qp, name)
                            lbl = getattr(w, "_text_label", None) or getattr(w, "_label", w)
                            txt = w.cget("text")
                            measured = tkfont.Font(root=app, font=lbl.cget("font")).measure(txt)
                            min_w = measured + (12 if is_btn else 0)
                            self.assertGreaterEqual(
                                w.winfo_width(),
                                min_w,
                                f"{name} clipped in {code} at width={win_w}: {w.winfo_width()} < {min_w} ({txt!r})",
                            )
                            self.assertLessEqual(
                                w.winfo_x() + w.winfo_width(),
                                hdr_w + 1,
                                f"{name} overflows header in {code} at width={win_w}",
                            )
                        if code == "es":
                            self.assertEqual(qp.header_lbl.cget("text"), "Cola de descargas")
                            self.assertEqual(qp.cancel_all_btn.cget("text"), "Cancelar todo")
                            self.assertEqual(qp.change_folder_btn.cget("text"), "Cambiar carpeta")
                            self.assertEqual(qp.open_folder_btn.cget("text"), "Abrir carpeta")
                            self.assertEqual(qp.clear_menu_btn.cget("text"), "Limpiar ▾")

                # 2) Language switch runs re-localization strictly on a background thread (never blocks UI),
                # shows media.localizing_title on disabled download_btn, protects against stale rapid switches,
                # and reverts immediately to original_title with zero network calls when switching to original lang.
                app._on_language_changed("uk")
                app.update()
                orig_en = "How Quantum Computers Actually Work"
                meta_en = VideoMetadata(
                    url="https://youtu.be/langsw12345",
                    title="Як насправді працюють квантові комп'ютери",
                    channel="SciChannel",
                    duration_seconds=300,
                    duration_text="5:00",
                    thumbnail_url="https://i.ytimg.com/vi/langsw/hqdefault.jpg",
                    video_options=[VideoFormatOption("1080p", 1080, 30, "137", "137")],
                    audio_options=[AudioTrackOption("English", "en", "Original", "140", "140")],
                    has_separate_audio=True,
                    original_language="en",
                    original_title=orig_en,
                    original_thumbnail_url="https://i.ytimg.com/vi/langsw/hqdefault.jpg",
                )
                mc._localized_cache[(meta_en.url, "uk")] = (meta_en.title, meta_en.thumbnail_url)
                with patch.object(mc, "_load_thumb"):
                    mc._suppress_localize_trace = True
                    try:
                        mc._localize_title_var.set(1)
                    finally:
                        mc._suppress_localize_trace = False
                    tok = mc.begin_loading(meta_en.url)
                    mc.show_metadata(tok, meta_en)
                    app.update()

                es_started = threading.Event()
                es_release = threading.Event()
                de_started = threading.Event()
                de_release = threading.Event()
                seen_threads: dict[str, bool] = {}

                def _gated_multi_lang(_meta: VideoMetadata, lang: str) -> LocalizedMetadataResult:
                    seen_threads[lang] = threading.current_thread() is not threading.main_thread()
                    if lang == "es":
                        es_started.set()
                        es_release.wait(timeout=2.0)
                        return LocalizedMetadataResult(
                            "Cómo funcionan realmente las computadoras cuánticas",
                            meta_en.original_thumbnail_url,
                            "tier2",
                        )
                    if lang == "de":
                        de_started.set()
                        de_release.wait(timeout=2.0)
                        return LocalizedMetadataResult(
                            "Wie Quantencomputer wirklich funktionieren",
                            meta_en.original_thumbnail_url,
                            "tier2",
                        )
                    raise AssertionError(f"Unexpected localizer call for {lang}")

                mc.set_title_localizer(_gated_multi_lang)
                try:
                    with patch.object(mc, "_load_thumb"):
                        t0 = _t.monotonic()
                        app._on_language_changed("es")
                        elapsed = _t.monotonic() - t0
                        # Returned immediately without waiting for the background localizer
                        self.assertLess(elapsed, 0.5)
                        self.assertTrue(es_started.wait(timeout=1.0))
                        self.assertTrue(seen_threads["es"])
                        self.assertEqual(mc.download_btn.cget("state"), "disabled")
                        self.assertEqual(mc.download_btn.cget("text"), t("media.localizing_title"))

                        # Rapid switch es -> de while es is still in flight; stale es must be ignored
                        app._on_language_changed("de")
                        self.assertTrue(de_started.wait(timeout=1.0))
                        self.assertTrue(seen_threads["de"])
                        es_release.set()
                        _t.sleep(0.03)
                        app.update()
                        # Still waiting for de, stale es did NOT overwrite
                        self.assertTrue(mc.is_localizing)
                        self.assertNotEqual(
                            mc.title_lbl.cget("text"),
                            "Cómo funcionan realmente las computadoras cuánticas",
                        )

                        de_release.set()
                        deadline = _t.monotonic() + 2.0
                        while _t.monotonic() < deadline and mc.is_localizing:
                            app.update()
                            _t.sleep(0.01)

                    self.assertEqual(mc.title_lbl.cget("text"), "Wie Quantencomputer wirklich funktionieren")
                    self.assertEqual(mc.download_btn.cget("state"), "normal")
                    self.assertEqual(mc.download_btn.cget("text"), t("media.btn.download"))

                    # Switching back to original video language (de -> en): zero network / localizer calls!
                    with patch("yt_sniper.title_localizer.requests.get") as mock_net:
                        with patch("yt_sniper.title_localizer.translate_title_tier2") as mock_t2:
                            with patch.object(mc, "_load_thumb"):
                                app._on_language_changed("en")
                                app.update()
                            mock_net.assert_not_called()
                            mock_t2.assert_not_called()
                    self.assertEqual(mc.title_lbl.cget("text"), orig_en)
                    self.assertEqual(mc.meta.title, orig_en)
                    self.assertEqual(mc.localize_title_switch.get(), 0)
                    self.assertEqual(mc.localize_title_switch.cget("state"), "disabled")
                    self.assertEqual(mc.localize_hint_lbl.cget("text"), "")
                finally:
                    mc.set_title_localizer(None)
            finally:
                set_language(prev_lang)
                try:
                    if not app._closing:
                        app.on_close(force=True)
                except Exception:
                    pass

    def test_language_switch_updates_ui_without_win32_setredraw(self) -> None:
        from unittest.mock import MagicMock

        prev_lang = get_language()
        with tempfile.TemporaryDirectory() as td:
            cfg = AppConfig(settings_path=Path(td) / "settings.json")
            cfg.set_language("es")
            app = YTSniperApp(cfg, start_hidden=True)
            try:
                app.update()
                # Lazy creation: not allocated until first language switch
                self.assertIsNone(app._lang_overlay)

                fake_user32 = MagicMock()
                fake_windll = MagicMock()
                fake_windll.user32 = fake_user32

                seen_managers: list[str] = []
                orig_qp_apply = app.queue_panel.apply_language

                def _spy_apply() -> None:
                    seen_managers.append(
                        app._lang_overlay.winfo_manager() if app._lang_overlay is not None else ""
                    )
                    orig_qp_apply()

                with patch("yt_sniper.ui.app.ctypes.windll", fake_windll):
                    with patch.object(app.queue_panel, "apply_language", side_effect=_spy_apply):
                        app._on_language_changed("uk")
                        first_overlay = app._lang_overlay
                        self.assertIsNotNone(first_overlay)
                        self.assertEqual(seen_managers[-1], "place")
                        self.assertEqual(first_overlay.winfo_manager(), "")
                        self.assertEqual(get_language(), "uk")
                        self.assertEqual(app.queue_panel.header_lbl.cget("text"), t("queue.header"))

                        app._on_language_changed("en")
                        self.assertIs(app._lang_overlay, first_overlay)
                        self.assertEqual(seen_managers[-1], "place")
                        self.assertEqual(first_overlay.winfo_manager(), "")
                        self.assertEqual(get_language(), "en")
                        self.assertEqual(app.queue_panel.header_lbl.cget("text"), "Download Queue")

                        app._on_language_changed("es")
                        self.assertIs(app._lang_overlay, first_overlay)
                        self.assertEqual(seen_managers[-1], "place")
                        self.assertEqual(first_overlay.winfo_manager(), "")
                        self.assertEqual(get_language(), "es")
                        self.assertEqual(app.queue_panel.header_lbl.cget("text"), "Cola de descargas")

                    # Even if apply_language() raises, overlay MUST be unmapped in finally
                    with patch.object(
                        app.queue_panel, "apply_language", side_effect=RuntimeError("boom")
                    ):
                        with self.assertRaises(RuntimeError):
                            app._on_language_changed("de")
                    self.assertEqual(first_overlay.winfo_manager(), "")

                fake_user32.SendMessageW.assert_not_called()
                fake_user32.RedrawWindow.assert_not_called()
            finally:
                set_language(prev_lang)
                try:
                    if not app._closing:
                        app.on_close(force=True)
                except Exception:
                    pass

    def test_detect_system_language_and_first_launch_only(self) -> None:
        from unittest.mock import MagicMock

        from yt_sniper.i18n import detect_system_language

        def _fake_win_lang(lcid: int):
            fake_windll = MagicMock()
            fake_windll.kernel32.GetUserDefaultUILanguage.return_value = lcid
            return fake_windll

        # Exact match (pt_BR -> pt-BR when supported, pt_BR in SUPPORTED_CODES, pt fallback)
        with patch("yt_sniper.i18n.ctypes.windll", _fake_win_lang(0x0416)):
            self.assertEqual(detect_system_language(["en", "pt-BR"]), "pt-BR")
            self.assertEqual(detect_system_language(SUPPORTED_CODES), "pt_BR")
            self.assertEqual(detect_system_language(["en", "pt"]), "pt")

        # Base language fallback (uk_UA -> uk, es_MX -> es)
        with patch("yt_sniper.i18n.ctypes.windll", _fake_win_lang(0x0422)):
            self.assertEqual(detect_system_language(SUPPORTED_CODES), "uk")
        with patch("yt_sniper.i18n.ctypes.windll", _fake_win_lang(0x080A)):
            self.assertEqual(detect_system_language(SUPPORTED_CODES), "es")

        # Unsupported locale fallback (ja_JP -> en)
        with patch("yt_sniper.i18n.ctypes.windll", _fake_win_lang(0x0411)):
            self.assertEqual(detect_system_language(SUPPORTED_CODES), "en")

        # Failure safety when all OS locale probes raise
        failing_windll = MagicMock()
        failing_windll.kernel32.GetUserDefaultUILanguage.side_effect = OSError("kernel32 fail")
        with patch("yt_sniper.i18n.ctypes.windll", failing_windll):
            with patch("yt_sniper.i18n.locale.getlocale", side_effect=RuntimeError("no locale")):
                with patch("yt_sniper.i18n.locale.getdefaultlocale", side_effect=RuntimeError("no default")):
                    with patch.dict("os.environ", {}, clear=True):
                        self.assertEqual(detect_system_language(SUPPORTED_CODES, fallback="en"), "en")

        # First-launch vs existing saved language in config
        prev_lang = get_language()
        with tempfile.TemporaryDirectory() as td:
            sp_new = Path(td) / "fresh_settings.json"
            cfg_new = AppConfig(settings_path=sp_new)
            self.assertIsNone(cfg_new.language)
            with patch("yt_sniper.ui.app.detect_system_language", return_value="es") as mock_detect:
                app_new = YTSniperApp(cfg_new, start_hidden=True)
                try:
                    mock_detect.assert_called_once()
                    self.assertEqual(get_language(), "es")
                finally:
                    app_new.on_close(force=True)

            sp_saved = Path(td) / "saved_settings.json"
            sp_saved.write_text(json.dumps({"language": "de"}), encoding="utf-8")
            cfg_saved = AppConfig(settings_path=sp_saved)
            self.assertEqual(cfg_saved.language, "de")
            with patch("yt_sniper.ui.app.detect_system_language", return_value="uk") as mock_detect_saved:
                app_saved = YTSniperApp(cfg_saved, start_hidden=True)
                try:
                    mock_detect_saved.assert_not_called()
                    self.assertEqual(get_language(), "de")
                finally:
                    app_saved.on_close(force=True)
        set_language(prev_lang)

    def test_tool_auto_update_detection_config_intervals_ui_and_tooltip(self) -> None:
        from yt_sniper.config import THEME, get_locales_dir
        from yt_sniper.models import EnvironmentStatus, ToolUpdateInfo
        from yt_sniper.tool_updater import (
            clear_updatability_cache,
            detect_tool_updatability,
            is_update_due,
            run_background_auto_updates,
        )
        from yt_sniper.ui.dialogs import ToolsAndCookiesDialog

        # 1) All 9 locale files have non-empty auto-update, per-module tooltip, and 5-state subtitle keys
        locales_dir = get_locales_dir()
        required_keys = (
            "tools.auto_update_on",
            "tools.auto_update_off",
            "tools.tooltip.ytdlp",
            "tools.tooltip.ffmpeg",
            "tools.tooltip.aria2c",
            "tools.tooltip.deno",
            "dialog.tools.subtitle.all_auto_on",
            "dialog.tools.subtitle.all_auto_some_off",
            "dialog.tools.subtitle.none_updatable",
            "dialog.tools.subtitle.some_auto_all_on",
            "dialog.tools.subtitle.some_auto_some_off",
        )
        for code in SUPPORTED_CODES:
            raw = json.loads((locales_dir / f"{code}.json").read_text(encoding="utf-8"))
            self.assertNotIn("tools.auto_update_tooltip", raw, f"obsolete key still in {code}.json")
            for key in required_keys:
                self.assertIn(key, raw, f"{key} missing in {code}.json")
                self.assertTrue(str(raw[key]).strip(), f"{key} empty in {code}.json")

        # 2) Updatability detection
        clear_updatability_cache()
        self.assertEqual(
            detect_tool_updatability("yt-dlp", Path("C:/app/yt-dlp.exe"), "local"),
            ToolUpdateInfo(True, "local-self"),
        )
        self.assertEqual(
            detect_tool_updatability("ffmpeg", Path("C:/app/ffmpeg.exe"), "local"),
            ToolUpdateInfo(True, "local-download"),
        )
        self.assertEqual(
            detect_tool_updatability("aria2c", None, "missing"),
            ToolUpdateInfo(False, None),
        )

        # Fast-path winget & choco
        with patch("yt_sniper.tool_updater.shutil.which", side_effect=lambda name: f"C:/bin/{name}.exe" if name == "winget" else None):
            self.assertEqual(
                detect_tool_updatability(
                    "ffmpeg",
                    Path("C:/Users/u/AppData/Local/Microsoft/WinGet/Links/ffmpeg.exe"),
                    "PATH",
                ),
                ToolUpdateInfo(True, "winget"),
            )
        with patch("yt_sniper.tool_updater.shutil.which", side_effect=lambda name: f"C:/bin/{name}.exe" if name == "choco" else None):
            self.assertEqual(
                detect_tool_updatability("aria2c", Path("C:/ProgramData/chocolatey/bin/aria2c.exe"), "PATH"),
                ToolUpdateInfo(True, "choco"),
            )

        # Fast-path pipx & pip for yt-dlp
        with patch("yt_sniper.tool_updater.shutil.which", side_effect=lambda name: f"C:/bin/{name}.exe" if name == "pipx" else None):
            self.assertEqual(
                detect_tool_updatability("yt-dlp", Path("C:/Users/u/.local/pipx/venvs/yt-dlp/Scripts/yt-dlp.exe"), "PATH"),
                ToolUpdateInfo(True, "pipx"),
            )

        with tempfile.TemporaryDirectory() as td:
            scripts_dir = Path(td) / "Python312" / "Scripts"
            scripts_dir.mkdir(parents=True)
            ytdlp_exe = scripts_dir / "yt-dlp.exe"
            pip_exe = scripts_dir / "pip.exe"
            ytdlp_exe.write_bytes(b"")
            pip_exe.write_bytes(b"")
            self.assertEqual(
                detect_tool_updatability("yt-dlp", ytdlp_exe, "PATH"),
                ToolUpdateInfo(True, "pip"),
            )

            # Unmanaged PATH without probe_managers -> False
            portable_exe = Path(td) / "custom" / "deno.exe"
            portable_exe.parent.mkdir(parents=True)
            portable_exe.write_bytes(b"")
            with patch("yt_sniper.tool_updater.shutil.which", return_value=None):
                self.assertEqual(
                    detect_tool_updatability("deno", portable_exe, "PATH", probe_managers=False),
                    ToolUpdateInfo(False, None),
                )
                self.assertEqual(
                    detect_tool_updatability("deno", portable_exe, "PATH", probe_managers=True),
                    ToolUpdateInfo(False, None),
                )

            # Subprocess probe finds winget for arbitrary PATH binary
            clear_updatability_cache()
            arbitrary_ffmpeg = Path(td) / "bin" / "ffmpeg.exe"
            arbitrary_ffmpeg.parent.mkdir(parents=True)
            arbitrary_ffmpeg.write_bytes(b"")
            with patch("yt_sniper.tool_updater.shutil.which", side_effect=lambda n: "C:/bin/winget.exe" if n == "winget" else None):
                with patch("yt_sniper.tool_updater._run_quiet_cmd", return_value=(0, "FFmpeg Gyan.FFmpeg 7.1")) as mock_cmd:
                    self.assertEqual(
                        detect_tool_updatability("ffmpeg", arbitrary_ffmpeg, "PATH", probe_managers=True),
                        ToolUpdateInfo(True, "winget"),
                    )
                    # Cached on subsequent calls
                    self.assertEqual(
                        detect_tool_updatability("ffmpeg", arbitrary_ffmpeg, "PATH", probe_managers=False),
                        ToolUpdateInfo(True, "winget"),
                    )
                    self.assertEqual(mock_cmd.call_count, 2)

            # 3) Config defaults, persistence, intervals, and background update runner
            settings_path = Path(td) / "settings.json"
            cfg = AppConfig(settings_path=settings_path)
            self.assertTrue(cfg.is_tool_auto_update_enabled("yt-dlp"))
            self.assertTrue(cfg.is_tool_auto_update_enabled("ffmpeg"))
            self.assertFalse(cfg.is_tool_auto_update_enabled("aria2c"))
            self.assertFalse(cfg.is_tool_auto_update_enabled("deno"))

            cfg.set_tool_auto_update("yt-dlp", False)
            cfg.set_tool_auto_update("aria2c", True)
            cfg.set_tool_last_update_check("ffmpeg", timestamp=1000.0)
            cfg2 = AppConfig(settings_path=settings_path)
            self.assertFalse(cfg2.is_tool_auto_update_enabled("yt-dlp"))
            self.assertTrue(cfg2.is_tool_auto_update_enabled("ffmpeg"))
            self.assertTrue(cfg2.is_tool_auto_update_enabled("aria2c"))
            self.assertFalse(cfg2.is_tool_auto_update_enabled("deno"))
            self.assertEqual(cfg2.last_update_check.get("ffmpeg"), 1000.0)

            # Interval gating
            self.assertTrue(is_update_due("yt-dlp", 1_000_000.0, now=1_000_001.0))
            self.assertFalse(is_update_due("ffmpeg", 1000.0, now=1000.0 + 5 * 86400.0))
            self.assertTrue(is_update_due("ffmpeg", 1000.0, now=1000.0 + 10 * 86400.0))
            self.assertFalse(is_update_due("aria2c", 1000.0, now=1000.0 + 20 * 86400.0))
            self.assertTrue(is_update_due("aria2c", 1000.0, now=1000.0 + 30 * 86400.0))
            self.assertFalse(is_update_due("deno", 1000.0, now=1000.0 + 29 * 86400.0))
            self.assertTrue(is_update_due("deno", 1000.0, now=1000.0 + 30 * 86400.0))

            # Background runner updates last_update_check ONLY on success and never raises
            bg_cfg = AppConfig(settings_path=Path(td) / "bg_settings.json")
            bg_cfg.yt_dlp_path = ytdlp_exe
            bg_cfg.yt_dlp_source = "local"
            bg_cfg.ffmpeg_path = arbitrary_ffmpeg
            bg_cfg.ffmpeg_source = "local"
            bg_cfg.ffprobe_path = arbitrary_ffmpeg
            bg_cfg.ffprobe_source = "local"
            bg_cfg.aria2c_path = portable_exe
            bg_cfg.aria2c_source = "PATH"
            bg_cfg.deno_path = portable_exe
            bg_cfg.deno_source = "local"

            bg_env = EnvironmentStatus(
                yt_dlp_ok=True,
                ffmpeg_ok=True,
                ffprobe_ok=True,
                cookies_ok=False,
                cookies_path=Path(td) / "cookies.txt",
                base_dir=Path(td),
                aria2c_ok=True,
                deno_ok=True,
                tool_update_info={
                    "yt-dlp": ToolUpdateInfo(True, "local-self"),
                    "ffmpeg": ToolUpdateInfo(True, "local-download"),
                    "aria2c": ToolUpdateInfo(False, None),
                    "deno": ToolUpdateInfo(True, "local-download"),
                },
            )
            logs: list[str] = []
            updated_cb = []

            def _fake_update(key, _path, _method, _base):
                if key == "yt-dlp":
                    return True, "up to date"
                if key == "ffmpeg":
                    return False, "offline"
                raise AssertionError(f"Unexpected update attempt for {key}")

            with patch.object(bg_cfg, "check_environment", return_value=bg_env):
                with patch.object(bg_cfg, "probe_tool_updatability", return_value=dict(bg_env.tool_update_info)):
                    with patch("yt_sniper.tool_updater.run_tool_update", side_effect=_fake_update):
                        res = run_background_auto_updates(
                            bg_cfg,
                            on_log=logs.append,
                            on_updated=lambda: updated_cb.append(True),
                            now=5000.0,
                        )
            self.assertEqual(res, {"yt-dlp": True, "ffmpeg": False})
            self.assertEqual(bg_cfg.last_update_check.get("yt-dlp"), 5000.0)
            self.assertNotIn("ffmpeg", bg_cfg.last_update_check)
            self.assertEqual(len(updated_cb), 1)
            self.assertTrue(any("offline" in line for line in logs))

            # 4) UI toggle visibility, coral/grey styling, persistence, and [?] tooltip
            prev_lang = get_language()
            set_language("uk")
            ui_cfg = AppConfig(settings_path=Path(td) / "ui_settings.json")
            ui_cfg.yt_dlp_source = "local"
            ui_cfg.ffmpeg_source = "PATH"
            ui_cfg.aria2c_source = "PATH"
            ui_cfg.deno_source = "missing"
            app = YTSniperApp(ui_cfg, start_hidden=True)
            dlg = None
            try:
                dlg = ToolsAndCookiesDialog(
                    app,
                    ui_cfg,
                    app.engine,
                    ui_call=lambda fn: fn(),
                    on_log=lambda _m: None,
                    on_refresh_env=ui_cfg.check_environment,
                    on_select_cookies=lambda: False,
                    on_open_dep_guide=lambda _k: "",
                )
                # Backwards-compat: _tool_widgets remains (pill, guide_btn)
                for key in ("yt-dlp", "ffmpeg", "aria2c", "deno"):
                    self.assertEqual(len(dlg._tool_widgets[key]), 2)

                # Dialog width, wraplengths, Components-tab subtitle placement, and right-aligned close button
                self.assertEqual(dlg._modal_w, 560)
                self.assertIs(dlg.subtitle_lbl.master, dlg.tabview.tab(dlg._tab_titles["components"]))
                self.assertEqual(dlg.subtitle_lbl.cget("wraplength"), 460)
                self.assertEqual(dlg.cookies_path_lbl.cget("wraplength"), 435)
                self.assertEqual(dlg.close_btn.pack_info().get("side"), "right")

                # Single section '?' badge removed; per-module '?' badges and tooltips present
                self.assertFalse(hasattr(dlg, "auto_update_help_badge"))
                self.assertEqual(set(dlg._tool_help_badges.keys()), {"yt-dlp", "ffmpeg", "aria2c", "deno"})
                self.assertEqual(set(dlg._tool_tooltips.keys()), {"yt-dlp", "ffmpeg", "aria2c", "deno"})
                for key, tip_key in (
                    ("yt-dlp", "tools.tooltip.ytdlp"),
                    ("ffmpeg", "tools.tooltip.ffmpeg"),
                    ("aria2c", "tools.tooltip.aria2c"),
                    ("deno", "tools.tooltip.deno"),
                ):
                    self.assertEqual(dlg._tool_tooltips[key]._text, t(tip_key))
                    self.assertIs(dlg._tool_tooltips[key]._bounds_widget, dlg)

                # State 4: some installed support auto-update & all updatable enabled
                ui_env = EnvironmentStatus(
                    yt_dlp_ok=True,
                    ffmpeg_ok=True,
                    ffprobe_ok=True,
                    cookies_ok=False,
                    cookies_path=Path(td) / "cookies.txt",
                    base_dir=Path(td),
                    aria2c_ok=True,
                    deno_ok=False,
                    tool_update_info={
                        "yt-dlp": ToolUpdateInfo(True, "local-self"),
                        "ffmpeg": ToolUpdateInfo(True, "winget"),
                        "aria2c": ToolUpdateInfo(False, None),
                        "deno": ToolUpdateInfo(False, None),
                    },
                )
                dlg._apply_env_status(ui_env)
                dlg.update_idletasks()
                self.assertEqual(dlg.subtitle_lbl.cget("text"), t("dialog.tools.subtitle.some_auto_all_on"))

                ytdlp_btn = dlg._auto_update_buttons["yt-dlp"]
                ffmpeg_btn = dlg._auto_update_buttons["ffmpeg"]
                aria_btn = dlg._auto_update_buttons["aria2c"]
                deno_btn = dlg._auto_update_buttons["deno"]

                # Visible for updatable tools, completely hidden for non-updatable/missing tools
                self.assertEqual(ytdlp_btn.winfo_manager(), "grid")
                self.assertEqual(ffmpeg_btn.winfo_manager(), "grid")
                self.assertEqual(aria_btn.winfo_manager(), "")
                self.assertEqual(deno_btn.winfo_manager(), "")

                # Default ON state -> coral/accent + checkmark label
                self.assertEqual(ytdlp_btn.cget("text"), t("tools.auto_update_on"))
                self.assertEqual(ytdlp_btn.cget("fg_color"), THEME["accent"])

                # State 5: some support auto-update & 1+ updatable disabled
                dlg._toggle_tool_auto_update("yt-dlp")
                self.assertFalse(ui_cfg.is_tool_auto_update_enabled("yt-dlp"))
                self.assertEqual(ytdlp_btn.cget("text"), t("tools.auto_update_off"))
                self.assertEqual(ytdlp_btn.cget("fg_color"), THEME["secondary"])
                self.assertEqual(dlg.subtitle_lbl.cget("text"), t("dialog.tools.subtitle.some_auto_some_off"))

                # Toggle back ON -> State 4 restored immediately
                dlg._toggle_tool_auto_update("yt-dlp")
                self.assertTrue(ui_cfg.is_tool_auto_update_enabled("yt-dlp"))
                self.assertEqual(ytdlp_btn.cget("text"), t("tools.auto_update_on"))
                self.assertEqual(ytdlp_btn.cget("fg_color"), THEME["accent"])
                self.assertEqual(dlg.subtitle_lbl.cget("text"), t("dialog.tools.subtitle.some_auto_all_on"))

                # State 1: all installed support auto-update & all enabled
                all_auto_env = EnvironmentStatus(
                    yt_dlp_ok=True,
                    ffmpeg_ok=True,
                    ffprobe_ok=True,
                    cookies_ok=False,
                    cookies_path=Path(td) / "cookies.txt",
                    base_dir=Path(td),
                    aria2c_ok=False,
                    deno_ok=False,
                    tool_update_info={
                        "yt-dlp": ToolUpdateInfo(True, "local-self"),
                        "ffmpeg": ToolUpdateInfo(True, "winget"),
                    },
                )
                dlg._apply_env_status(all_auto_env)
                self.assertEqual(dlg.subtitle_lbl.cget("text"), t("dialog.tools.subtitle.all_auto_on"))

                # State 2: all installed support auto-update & 1+ disabled
                dlg._toggle_tool_auto_update("ffmpeg")
                self.assertEqual(dlg.subtitle_lbl.cget("text"), t("dialog.tools.subtitle.all_auto_some_off"))
                dlg._toggle_tool_auto_update("ffmpeg")
                self.assertEqual(dlg.subtitle_lbl.cget("text"), t("dialog.tools.subtitle.all_auto_on"))

                # State 3: none support auto-update
                none_auto_env = EnvironmentStatus(
                    yt_dlp_ok=True,
                    ffmpeg_ok=True,
                    ffprobe_ok=True,
                    cookies_ok=False,
                    cookies_path=Path(td) / "cookies.txt",
                    base_dir=Path(td),
                    aria2c_ok=True,
                    deno_ok=False,
                    tool_update_info={
                        "yt-dlp": ToolUpdateInfo(False, None),
                        "ffmpeg": ToolUpdateInfo(False, None),
                        "aria2c": ToolUpdateInfo(False, None),
                    },
                )
                dlg._apply_env_status(none_auto_env)
                self.assertEqual(dlg.subtitle_lbl.cget("text"), t("dialog.tools.subtitle.none_updatable"))
                self.assertEqual(ytdlp_btn.winfo_manager(), "")
                self.assertEqual(ffmpeg_btn.winfo_manager(), "")
                self.assertEqual(aria_btn.winfo_manager(), "")

                # Per-module hover tooltip opens, stays clamped within dialog bounds, and hides cleanly
                tip = dlg._tool_tooltips["ffmpeg"]
                self.assertIsNone(tip._win)
                with patch.object(dlg, "winfo_rootx", return_value=100), \
                     patch.object(dlg, "winfo_width", return_value=505), \
                     patch.object(tip._widget, "winfo_rootx", return_value=620):
                    tip._show()
                    self.assertIsNotNone(tip._win)
                    self.assertTrue(tip._win.winfo_exists())
                    self.assertIsNotNone(tip._last_geometry)
                    tx, _ty, tw, _th = tip._last_geometry
                    self.assertGreaterEqual(tx, 108)
                    self.assertLessEqual(tx + tw, 100 + 505 - 8)
                tip.hide()
                self.assertIsNone(tip._win)
            finally:
                if dlg is not None:
                    dlg.destroy()
                set_language(prev_lang)
                try:
                    if not app._closing:
                        app.on_close(force=True)
                except Exception:
                    pass
                clear_updatability_cache()

    def test_playlist_show_urls_parsing_dialogs_batch_individual_and_winget(self) -> None:
        from unittest.mock import MagicMock

        from yt_sniper.clipboard import (
            extract_playlist_id,
            extract_urls,
            is_playlist_url,
            is_show_url,
            normalize_youtube_url,
            to_ytdlp_playlist_url,
        )
        from yt_sniper.engine import parse_metadata
        from yt_sniper.models import PlaylistEntry, VideoFormatOption
        from yt_sniper.tool_updater import run_tool_update
        from yt_sniper.ui.dialogs import PlaylistModeDialog, PlaylistSelectDialog

        # 1) URL validation, normalization (preserving /show/ origin), and helpers
        pl_url = "https://www.youtube.com/playlist?list=PLabc123456"
        show_url = "https://www.youtube.com/show/VLPLxyz987654"
        self.assertEqual(normalize_youtube_url(pl_url), pl_url)
        self.assertEqual(normalize_youtube_url(show_url), show_url)
        self.assertEqual(to_ytdlp_playlist_url(show_url), "https://www.youtube.com/playlist?list=PLxyz987654")
        self.assertEqual(to_ytdlp_playlist_url(pl_url), pl_url)
        self.assertEqual(extract_playlist_id(pl_url), "PLabc123456")
        self.assertEqual(extract_playlist_id(show_url), "PLxyz987654")
        self.assertTrue(is_playlist_url(pl_url))
        self.assertTrue(is_playlist_url(show_url))
        self.assertTrue(is_show_url(show_url))
        self.assertFalse(is_show_url(pl_url))
        self.assertFalse(is_playlist_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ"))
        self.assertEqual(
            extract_urls(f"watch {show_url} and {pl_url}"),
            [show_url, pl_url],
        )

        # 2) _type == "playlist" and entries-without-formats parsing (never livestream/audio-only)
        raw_pl = {
            "_type": "playlist",
            "title": "My Test Show",
            "uploader": "ShowChannel",
            "thumbnail": "https://i.ytimg.com/vi/ep1/hqdefault.jpg",
            "entries": [
                {"id": "ep1", "title": "Episode 1", "duration": 600, "url": "ep1"},
                {"id": "ep2", "title": "Episode 2", "duration": 900, "webpage_url": "https://www.youtube.com/watch?v=ep2"},
                {"id": "ep3", "title": "Episode 3", "duration": 300, "url": "https://www.youtube.com/watch?v=ep3"},
            ],
        }
        pl_meta = parse_metadata(pl_url, raw_pl)
        self.assertTrue(pl_meta.is_playlist)
        self.assertFalse(pl_meta.is_show)
        self.assertEqual(pl_meta.playlist_kind, "playlist")
        self.assertEqual(pl_meta.entry_count, 3)
        self.assertEqual(len(pl_meta.entries), 3)
        self.assertEqual(pl_meta.channel, "ShowChannel")
        self.assertEqual(pl_meta.duration_seconds, 1800)
        self.assertEqual(pl_meta.entries[0].url, "https://www.youtube.com/watch?v=ep1")
        self.assertEqual(pl_meta.entries[0].duration_text, "10:00")
        self.assertFalse(all(o.is_audio_only for o in pl_meta.video_options))
        heights = [o.height for o in pl_meta.video_options if not o.is_audio_only]
        self.assertEqual(heights, [None, 2160, 1440, 1080, 720, 480])
        self.assertEqual(pl_meta.subtitles, [])

        # Also detect playlist when entries exist without formats even if _type is omitted
        pl_meta_no_type = parse_metadata(
            show_url,
            {"title": "No Type Show", "entries": [{"id": "a1", "title": "Part 1", "duration": 120}]},
        )
        self.assertTrue(pl_meta_no_type.is_playlist)
        self.assertTrue(pl_meta_no_type.is_show)
        self.assertEqual(pl_meta_no_type.playlist_kind, "show")
        self.assertEqual(pl_meta_no_type.entry_count, 1)

        # --flat-playlist -J used when fetching a /show/VLPL... URL
        with tempfile.TemporaryDirectory() as td:
            cfg = AppConfig(settings_path=Path(td) / "settings.json")
            fake_ytdlp = Path(td) / "yt-dlp.exe"
            fake_ytdlp.write_bytes(b"")
            cfg.yt_dlp_path = fake_ytdlp
            cfg.yt_dlp_source = "local"
            app = YTSniperApp(cfg, start_hidden=True)
            prev_lang = get_language()
            set_language("uk")
            try:
                fake_proc = MagicMock()
                fake_proc.returncode = 0
                fake_proc.communicate.return_value = (json.dumps(raw_pl).encode("utf-8"), b"")
                fake_proc.poll.return_value = 0
                with patch.object(cfg, "check_environment") as mock_env, \
                     patch("yt_sniper.engine.subprocess.Popen", return_value=fake_proc) as mock_popen:
                    mock_env.return_value = MagicMock(
                        yt_dlp_ok=True, ffmpeg_ok=True, ffprobe_ok=True, cookies_ok=False, deno_ok=False, aria2c_ok=False
                    )
                    parsed = app.engine._run_metadata_attempt(show_url, use_cookies=False)
                cmd = mock_popen.call_args[0][0]
                self.assertIn("--flat-playlist", cmd)
                self.assertIn("-J", cmd)
                self.assertIn("https://www.youtube.com/playlist?list=PLxyz987654", cmd)
                self.assertNotIn("--no-playlist", cmd)
                self.assertTrue(parsed.is_playlist)
                self.assertTrue(parsed.is_show)
                self.assertEqual(parsed.playlist_kind, "show")
                show_meta = parsed

                # 3) All 9 locales contain playlist keys
                from yt_sniper.config import get_locales_dir
                pl_keys = (
                    "dialog.playlist_mode.title",
                    "dialog.playlist_mode.message",
                    "dialog.playlist_mode.summary",
                    "dialog.playlist_mode.btn_individual",
                    "dialog.playlist_mode.btn_batch",
                    "dialog.playlist_mode.mixed_playlist_note",
                    "dialog.playlist_select.title",
                    "dialog.playlist_select.btn_select_all",
                    "dialog.playlist_select.btn_deselect_all",
                    "dialog.playlist_select.selected_count",
                    "dialog.playlist_select.btn_continue",
                    "media.btn.next",
                    "media.localize_title",
                    "media.localize_titles_plural",
                    "media.playlist_videos_prefix",
                    "media.tooltip.skip_video",
                    "media.tooltip.exit_playlist",
                    "log.playlist_loaded",
                    "log.playlist_cancelled",
                    "log.playlist_skipped",
                    "log.playlist_finished",
                )
                locales_dir = get_locales_dir()
                for code in SUPPORTED_CODES:
                    data = json.loads((locales_dir / f"{code}.json").read_text(encoding="utf-8"))
                    for k in pl_keys:
                        self.assertIn(k, data, f"{k} missing in {code}.json")
                        self.assertTrue(str(data[k]).strip(), f"{k} empty in {code}.json")

                # 4) Step 1 mode dialog: single-author playlists allow both; multi-author disables batch mode
                for btn_attr, expected in (
                    ("cancel_btn", "cancel"),
                    ("individual_btn", "individual"),
                    ("batch_btn", "batch"),
                ):
                    md = PlaylistModeDialog(app, show_meta)
                    self.assertEqual(md.message_lbl.cget("text"), t("dialog.playlist_mode.message"))
                    self.assertEqual(md.batch_btn.cget("state"), "normal")
                    self.assertEqual(md.mixed_playlist_note_lbl.winfo_manager(), "")
                    getattr(md, btn_attr).invoke()
                    self.assertEqual(md.result, expected)

                # Single-author regular /playlist also allows batch mode
                md_single_pl = PlaylistModeDialog(app, pl_meta)
                self.assertEqual(md_single_pl.batch_btn.cget("state"), "normal")
                self.assertEqual(md_single_pl.mixed_playlist_note_lbl.winfo_manager(), "")
                md_single_pl.batch_btn.invoke()
                self.assertEqual(md_single_pl.result, "batch")

                # Multi-author playlist disables batch mode and displays note
                mixed_pl_meta = parse_metadata(
                    pl_url,
                    {
                        "_type": "playlist",
                        "title": "Mixed Playlist",
                        "uploader": "Curator",
                        "entries": [
                            {"id": "m1", "title": "Track 1", "duration": 180, "channel_id": "UC111", "uploader": "Artist A"},
                            {"id": "m2", "title": "Track 2", "duration": 200, "channel_id": "UC222", "uploader": "Artist B"},
                        ],
                    },
                )
                md_pl = PlaylistModeDialog(app, mixed_pl_meta)
                self.assertEqual(md_pl.batch_btn.cget("state"), "disabled")
                self.assertEqual(md_pl.individual_btn.cget("state"), "normal")
                self.assertEqual(md_pl.mixed_playlist_note_lbl.winfo_manager(), "grid")
                self.assertEqual(
                    md_pl.mixed_playlist_note_lbl.cget("text"),
                    t("dialog.playlist_mode.mixed_playlist_note"),
                )
                md_pl._choose_batch()
                self.assertEqual(md_pl.result, "cancel")
                md_pl.individual_btn.invoke()
                self.assertEqual(md_pl.result, "individual")

                sd = PlaylistSelectDialog(app, show_meta, mode="batch")
                # All checked by default
                self.assertEqual(len(sd.get_selected_entries()), 3)
                self.assertEqual(sd.continue_btn.cget("state"), "normal")
                sd.deselect_all()
                self.assertEqual(len(sd.get_selected_entries()), 0)
                self.assertEqual(sd.continue_btn.cget("state"), "disabled")
                sd.select_all()
                self.assertEqual(len(sd.get_selected_entries()), 3)
                self.assertEqual(sd.continue_btn.cget("state"), "normal")
                sd.destroy()

                # 5) Batch mode for /show/ keeps loading card visible until entries[0] probe finishes,
                # swaps in one step, and handles cancel/error/timeout cleanly.
                import threading
                import time as _time

                from yt_sniper.models import SubtitleTrackOption

                enqueued: list[tuple[DownloadJob, bool]] = []
                probed_urls: list[str] = []
                ui_q: list[Callable] = []
                probe_started = threading.Event()
                probe_release = threading.Event()
                first_ep_meta = VideoMetadata(
                    url=show_meta.entries[0].url,
                    title="Episode 1",
                    channel="ShowChannel",
                    duration_seconds=600,
                    duration_text="10:00",
                    thumbnail_url="https://i.ytimg.com/vi/ep1/hqdefault.jpg",
                    video_options=[VideoFormatOption("1080p", 1080, 30, "137", "137")],
                    audio_options=[
                        AudioTrackOption("English (Original)", "en", "Original", "140", "140", bitrate_kbps=128),
                        AudioTrackOption("Ukrainian (Dubbed)", "uk", "", "251-uk", "140-uk", bitrate_kbps=128),
                    ],
                    has_separate_audio=True,
                    subtitles=[
                        SubtitleTrackOption("en", "English (en)"),
                        SubtitleTrackOption("uk", "Ukrainian (uk)"),
                    ],
                )

                def _gated_probe(url: str, **_kwargs) -> VideoMetadata:
                    probed_urls.append(url)
                    probe_started.set()
                    probe_release.wait(timeout=2.0)
                    return first_ep_meta

                with patch.object(app.media_card, "_load_thumb"), \
                     patch.object(app, "ui_call", side_effect=ui_q.append), \
                     patch.object(app.engine, "fetch_metadata", side_effect=_gated_probe), \
                     patch.object(app, "_prompt_playlist_mode", return_value="batch"), \
                     patch.object(app, "_prompt_playlist_selection", return_value=show_meta.entries[:2]), \
                     patch.object(app, "_ensure_download_deps", return_value=True), \
                     patch("yt_sniper.ui.app.check_disk_space", return_value=(True, None)), \
                     patch.object(app.queue, "enqueue", side_effect=lambda j, h: enqueued.append((j, h))):
                    app._handle_playlist_loaded(show_meta)
                    self.assertTrue(probe_started.wait(timeout=1.0))
                    # Loading card MUST stay active until probe completes (no empty card flash)
                    self.assertTrue(app.media_card.is_fetching)
                    self.assertIsNone(app.media_card.meta)
                    self.assertEqual(app.media_card.title_lbl.cget("text"), t("media.fetching"))
                    self.assertEqual(app.media_card.add_btn.cget("state"), "disabled")
                    self.assertEqual(app.media_card.reset_btn.winfo_manager(), "grid")

                    probe_release.set()
                    deadline = _time.monotonic() + 2.0
                    while _time.monotonic() < deadline and not ui_q:
                        _time.sleep(0.01)
                    self.assertTrue(ui_q, "Expected show first-episode probe to complete")
                    while ui_q:
                        ui_q.pop(0)()
                    self.assertFalse(app.media_card.is_fetching)
                    self.assertEqual(app.media_card.duration_lbl.cget("text"), t("media.playlist_videos_prefix", count=2))
                    self.assertNotIn("Трансляція", app.media_card.duration_lbl.cget("text"))
                    self.assertEqual(probed_urls, [show_meta.entries[0].url])
                    # Real probed dubs & subtitles populated in one step; NO duplicate generic default audio!
                    self.assertEqual(
                        [a.language for a in app.media_card.meta.audio_options],
                        ["en", "uk"],
                    )
                    self.assertEqual([a.language for a in app.media_card.audio_picker.get_selected()], ["en"])
                    self.assertNotIn(
                        t("media.audio_auto"),
                        [a.label for a in app.media_card.meta.audio_options],
                    )
                    self.assertEqual({s.lang_code for s in app.media_card.meta.subtitles}, {"en", "uk"})
                    self.assertEqual(app.media_card.add_btn.cget("state"), "normal")
                    # Plural toggle label for >= 2 selected entries in /show/ batch mode
                    self.assertEqual(
                        app.media_card.localize_title_switch.cget("text"),
                        t("media.localize_titles_plural"),
                    )
                    # Select Ukrainian dub and enable title localization for the batch
                    app.media_card.audio_picker._vars[0].set(False)
                    app.media_card.audio_picker._vars[1].set(True)
                    app.media_card.video_menu.set("720p")
                    app.media_card._suppress_localize_trace = True
                    try:
                        app.media_card._localize_title_var.set(1)
                    finally:
                        app.media_card._suppress_localize_trace = False
                    app.media_card._add()
                self.assertEqual(len(enqueued), 2)
                self.assertEqual([j.url for j, _ in enqueued], [e.url for e in show_meta.entries[:2]])
                self.assertTrue(all(j.video_option.height == 720 for j, _ in enqueued))
                self.assertEqual([a.language for a in enqueued[0][0].selected_audios], ["uk"])
                self.assertTrue(all(j.localize_title and j.needs_title_localization for j, _ in enqueued))

                # Batch title localization localizes EVERY queued item & updates filename template + JobRow
                from yt_sniper.queue_manager import DownloadQueueManager
                from yt_sniper.title_localizer import LocalizedMetadataResult

                loc_updates: list[DownloadJob] = []
                fake_loc_engine = MagicMock()
                fake_loc_engine.localize_metadata.side_effect = lambda stub, target_lang, on_log=None: (
                    LocalizedMetadataResult(f"Локалізовано: {stub.title}", None, "tier2")
                )
                qm_loc = DownloadQueueManager(fake_loc_engine, loc_updates.append, lambda _l: None)
                try:
                    qm_loc._worker.join(timeout=0.05)  # harmless check; pause via _stopping not needed
                    batch_jobs = [
                        DownloadJob(
                            job_id=f"loc-{i}",
                            url=e.url,
                            title=f"English Title {i}",
                            video_option=VideoFormatOption("720p", 720, None, "bv*[height<=720]", "bv*[height<=720]"),
                            localize_title=True,
                            needs_title_localization=True,
                        )
                        for i, e in enumerate(show_meta.entries[:2], 1)
                    ]
                    for j in batch_jobs:
                        qm_loc._localize_job_title_if_needed(j)
                    self.assertEqual(batch_jobs[0].title, "Локалізовано: English Title 1")
                    self.assertEqual(batch_jobs[1].title, "Локалізовано: English Title 2")
                    self.assertFalse(any(j.needs_title_localization for j in batch_jobs))
                    # Queue UI row updates displayed title cleanly
                    app.queue_panel.update_job(batch_jobs[0])
                    self.assertEqual(
                        app.queue_panel.rows[batch_jobs[0].job_id].title.cget("text"),
                        "Локалізовано: English Title 1",
                    )
                    # Download command uses localized filename template
                    fake_env_loc = EnvironmentStatus(
                        yt_dlp_ok=True, ffmpeg_ok=True, ffprobe_ok=True, cookies_ok=False,
                        cookies_path=Path(td) / "cookies.txt", base_dir=Path(td),
                    )
                    with patch.object(cfg, "check_environment", return_value=fake_env_loc):
                        loc_cmd = app.engine.build_download_command(batch_jobs[0], has_separate_audio=True)
                    o_arg = loc_cmd[loc_cmd.index("-o") + 1]
                    self.assertIn("Локалізовано", o_arg)
                finally:
                    qm_loc.shutdown()

                # Singular toggle label when only 1 entry is selected in /show/ batch mode
                one_ui_q: list[Callable] = []
                with patch.object(app.media_card, "_load_thumb"), \
                     patch.object(app, "ui_call", side_effect=one_ui_q.append), \
                     patch.object(app.engine, "fetch_metadata", return_value=first_ep_meta), \
                     patch.object(app, "_prompt_playlist_mode", return_value="batch"), \
                     patch.object(app, "_prompt_playlist_selection", return_value=show_meta.entries[:1]):
                    app._handle_playlist_loaded(show_meta)
                    deadline = _time.monotonic() + 2.0
                    while _time.monotonic() < deadline and not one_ui_q:
                        _time.sleep(0.01)
                    while one_ui_q:
                        one_ui_q.pop(0)()
                    self.assertEqual(
                        app.media_card.localize_title_switch.cget("text"),
                        t("media.localize_title"),
                    )
                    app.media_card.reset_preview(clear_url=False)

                # 5b) Clicking × during pending /show/ batch probe cancels cleanly & ignores late result
                cancel_started = threading.Event()
                cancel_release = threading.Event()
                cancel_ui_q: list[Callable] = []

                def _blocked_probe(_url: str, **_kwargs) -> VideoMetadata:
                    cancel_started.set()
                    cancel_release.wait(timeout=2.0)
                    return first_ep_meta

                with patch.object(app.media_card, "_load_thumb"), \
                     patch.object(app, "ui_call", side_effect=cancel_ui_q.append), \
                     patch.object(app.engine, "fetch_metadata", side_effect=_blocked_probe), \
                     patch.object(app.engine, "cancel_fetch") as mock_cancel_sub, \
                     patch.object(app, "_prompt_playlist_mode", return_value="batch"), \
                     patch.object(app, "_prompt_playlist_selection", return_value=show_meta.entries[:2]):
                    app._handle_playlist_loaded(show_meta)
                    self.assertTrue(cancel_started.wait(timeout=1.0))
                    self.assertTrue(app.media_card.is_fetching)
                    app.media_card.reset_btn.invoke()
                    mock_cancel_sub.assert_called()
                    self.assertFalse(app._is_fetching)
                    self.assertEqual(app.media_card._state, "idle")
                    cancel_release.set()
                    _time.sleep(0.05)
                    while cancel_ui_q:
                        cancel_ui_q.pop(0)()
                    self.assertEqual(app.media_card._state, "idle")
                    self.assertIsNone(app.media_card.meta)

                # 5c) Probe error falls back cleanly to default audio and shows playlist card
                err_ui_q: list[Callable] = []
                with patch.object(app.media_card, "_load_thumb"), \
                     patch.object(app, "ui_call", side_effect=err_ui_q.append), \
                     patch.object(app.engine, "fetch_metadata", side_effect=RuntimeError("boom")), \
                     patch.object(app, "_prompt_playlist_mode", return_value="batch"), \
                     patch.object(app, "_prompt_playlist_selection", return_value=show_meta.entries[:2]):
                    app._handle_playlist_loaded(show_meta)
                    deadline = _time.monotonic() + 2.0
                    while _time.monotonic() < deadline and len(err_ui_q) < 2:
                        _time.sleep(0.01)
                    while err_ui_q:
                        err_ui_q.pop(0)()
                    self.assertFalse(app.media_card.is_fetching)
                    self.assertIsNotNone(app.media_card.meta)
                    self.assertTrue(app.media_card.meta.is_playlist)
                    self.assertEqual([a.language for a in app.media_card.meta.audio_options], [""])
                    self.assertEqual(app.media_card.add_btn.cget("state"), "normal")

                # 5d) Safety timeout falls back cleanly to default audio without hanging
                to_release = threading.Event()
                to_ui_q: list[Callable] = []
                prev_timeout = app._show_probe_timeout_s
                app._show_probe_timeout_s = 0.05
                try:
                    with patch.object(app.media_card, "_load_thumb"), \
                         patch.object(app, "ui_call", side_effect=to_ui_q.append), \
                         patch.object(
                             app.engine,
                             "fetch_metadata",
                             side_effect=lambda _u, **_kw: (to_release.wait(timeout=2.0), first_ep_meta)[1],
                         ), \
                         patch.object(app.engine, "cancel_fetch") as mock_to_cancel, \
                         patch.object(app, "_prompt_playlist_mode", return_value="batch"), \
                         patch.object(app, "_prompt_playlist_selection", return_value=show_meta.entries[:2]):
                        app._handle_playlist_loaded(show_meta)
                        self.assertTrue(app.media_card.is_fetching)
                        deadline = _time.monotonic() + 1.5
                        while _time.monotonic() < deadline and app.media_card.is_fetching:
                            app.update()
                            _time.sleep(0.01)
                        self.assertFalse(app.media_card.is_fetching)
                        mock_to_cancel.assert_called()
                        self.assertIsNotNone(app.media_card.meta)
                        self.assertTrue(app.media_card.meta.is_playlist)
                        self.assertEqual([a.language for a in app.media_card.meta.audio_options], [""])
                        self.assertEqual(app.media_card.add_btn.cget("state"), "normal")
                        to_release.set()
                        _time.sleep(0.05)
                        while to_ui_q:
                            to_ui_q.pop(0)()
                finally:
                    app._show_probe_timeout_s = prev_timeout

                # Build download command for an episode lacking Ukrainian dub -> safe fallback to ba / b[height<=720]
                fake_env = EnvironmentStatus(
                    yt_dlp_ok=True,
                    ffmpeg_ok=True,
                    ffprobe_ok=True,
                    cookies_ok=False,
                    cookies_path=Path(td) / "cookies.txt",
                    base_dir=Path(td),
                    aria2c_ok=False,
                    deno_ok=False,
                )
                with patch.object(cfg, "check_environment", return_value=fake_env):
                    batch_cmd = app.engine.build_download_command(enqueued[0][0], has_separate_audio=True)
                fmt_arg = batch_cmd[batch_cmd.index("-f") + 1]
                self.assertIn("bv*[height<=720]+ba[language^=uk]", fmt_arg)
                self.assertIn("bv*[height<=720]+ba", fmt_arg)
                self.assertIn("b[height<=720]", fmt_arg)

                # Multi-audio fallback chain also falls back cleanly to single track and +ba
                multi_job = DownloadJob(
                    job_id="multi-fb",
                    url=show_meta.entries[0].url,
                    title="Episode 1",
                    video_option=enqueued[0][0].video_option,
                    selected_audios=[
                        AudioTrackOption("EN", "en", "", "ba[language^=en]", "ba[language^=en][ext=m4a]"),
                        AudioTrackOption("UK", "uk", "", "ba[language^=uk]", "ba[language^=uk][ext=m4a]"),
                    ],
                    keep_mkv=False,
                )
                with patch.object(cfg, "check_environment", return_value=fake_env):
                    multi_cmd = app.engine.build_download_command(multi_job, has_separate_audio=True)
                multi_fmt = multi_cmd[multi_cmd.index("-f") + 1]
                self.assertIn("bv*[height<=720]+ba[language^=en][ext=m4a]", multi_fmt)
                self.assertIn("bv*[height<=720]+ba/", multi_fmt)

                # 6) Individual mode ("Для кожного окремо"): Next advances, trash skips current only, × exits cleanly
                indiv_enqueued: list[DownloadJob] = []

                def _fake_meta_for(url: str) -> VideoMetadata:
                    idx = next(i for i, e in enumerate(pl_meta.entries, 1) if e.url == url)
                    return VideoMetadata(
                        url=url,
                        title=f"Full Episode {idx}",
                        channel="ShowChannel",
                        duration_seconds=600,
                        duration_text="10:00",
                        thumbnail_url="https://i.ytimg.com/vi/ep1/hqdefault.jpg",
                        video_options=[VideoFormatOption("1080p", 1080, 30, "137", "137")],
                        audio_options=[AudioTrackOption("English", "en", "Original", "140", "140")],
                        has_separate_audio=True,
                    )

                with patch.object(app.media_card, "_load_thumb"), \
                     patch.object(app, "_prompt_playlist_mode", return_value="individual"), \
                     patch.object(app, "_prompt_playlist_selection", return_value=list(pl_meta.entries)), \
                     patch.object(app, "_ensure_download_deps", return_value=True), \
                     patch("yt_sniper.ui.app.check_disk_space", return_value=(True, None)), \
                     patch.object(app, "_schedule_next_playlist_prefetch"), \
                     patch.object(app, "_start_metadata_fetch", side_effect=lambda u, allow_playlist_flow=False: (
                         app.media_card.show_metadata(app.media_card._token, _fake_meta_for(u))
                     )), \
                     patch.object(app.queue, "enqueue", side_effect=lambda j, _h: indiv_enqueued.append(j)):
                    app._handle_playlist_loaded(pl_meta)
                    self.assertTrue(app._playlist_wizard_active)
                    self.assertEqual(app.media_card.playlist_progress_lbl.cget("text"), "1 / 3")
                    self.assertEqual(app.media_card.skip_btn.winfo_manager(), "grid")
                    self.assertEqual(app.media_card.reset_btn.winfo_manager(), "grid")
                    self.assertEqual(app.media_card.add_btn.cget("text"), t("media.btn.next"))

                    # Click Next -> enqueues ep1, advances to 2 / 3
                    app.media_card._add()
                    self.assertEqual(len(indiv_enqueued), 1)
                    self.assertEqual(indiv_enqueued[0].url, pl_meta.entries[0].url)
                    self.assertEqual(app.media_card.playlist_progress_lbl.cget("text"), "2 / 3")
                    self.assertEqual(app.media_card.add_btn.cget("text"), t("media.btn.next"))

                    # Click trash -> skips ep2 WITHOUT enqueueing, ep3 becomes 2 / 2 (last item -> Download label)
                    app.media_card.skip_btn.invoke()
                    self.assertEqual(len(indiv_enqueued), 1)
                    self.assertEqual(app.media_card.playlist_progress_lbl.cget("text"), "2 / 2")
                    self.assertEqual(app.media_card.add_btn.cget("text"), t("media.btn.download"))

                    # Click × -> exits remaining playlist wizard cleanly without enqueueing ep3
                    app.media_card.reset_btn.invoke()
                    self.assertFalse(app._playlist_wizard_active)
                    self.assertEqual(len(indiv_enqueued), 1)
                    self.assertEqual(app.media_card.skip_btn.winfo_manager(), "")
                    self.assertEqual(app.media_card.playlist_progress_lbl.winfo_manager(), "")
                    self.assertEqual(
                        app.media_card.localize_title_switch.cget("text"),
                        t("media.localize_title"),
                    )

                # 6b) Fast cancel during "Starting yt-dlp..." marks CANCELLED immediately & never resumes;
                # Windows SetErrorMode suppresses 0xc0000142 popups.
                from yt_sniper.engine import _suppress_windows_error_dialogs
                fake_k32 = MagicMock()
                fake_k32.SetErrorMode.return_value = 0
                fake_windll = MagicMock()
                fake_windll.kernel32 = fake_k32
                with patch("yt_sniper.engine.sys.platform", "win32"), \
                     patch("yt_sniper.engine.ctypes.windll", fake_windll):
                    _suppress_windows_error_dialogs()
                self.assertEqual(fake_k32.SetErrorMode.call_args_list[-1][0][0] & 0x0003, 0x0003)

                fast_job = DownloadJob(
                    job_id="fast-cancel-1",
                    url=show_meta.entries[0].url,
                    title="Fast Cancel Episode",
                    video_option=VideoFormatOption("720p", 720, None, "bv*[height<=720]", "bv*[height<=720]"),
                )
                run_entered = threading.Event()
                run_release = threading.Event()
                statuses_seen: list[JobStatus] = []

                def _slow_start_download(job, on_progress, _on_log, _has_sep, on_auth_required=None, is_cancelled=None, is_soft_interrupted=None):
                    on_progress(DownloadProgress(stage="Starting", detail=t("queue.starting_ytdlp"), detail_key="queue.starting_ytdlp"))
                    run_entered.set()
                    run_release.wait(timeout=2.0)
                    return JobStatus.COMPLETED, ""

                fast_engine = MagicMock()
                fast_engine.run_download.side_effect = _slow_start_download
                fast_engine.cancel_active_download.return_value = True
                qm_fast = DownloadQueueManager(
                    fast_engine,
                    lambda j: statuses_seen.append(j.status),
                    lambda _l: None,
                )
                try:
                    qm_fast.enqueue(fast_job, True)
                    self.assertTrue(run_entered.wait(timeout=1.5))
                    qm_fast.cancel_job(fast_job.job_id)
                    self.assertEqual(fast_job.status, JobStatus.CANCELLED)
                    fast_engine.cancel_active_download.assert_called()
                    run_release.set()
                    _time.sleep(0.08)
                    self.assertEqual(fast_job.status, JobStatus.CANCELLED)
                    # Once cancelled, no COMPLETED/DOWNLOADING status follows
                    last_cancel_idx = statuses_seen.index(JobStatus.CANCELLED)
                    self.assertTrue(
                        all(s == JobStatus.CANCELLED for s in statuses_seen[last_cancel_idx:]),
                        f"Cancelled job resumed: {statuses_seen}",
                    )
                finally:
                    qm_fast.shutdown()

                # Also verify cancel_active_download() sets _cancelled=True even before _active_proc is set
                eng_race = YTDLPEngine(cfg)
                self.assertFalse(eng_race.cancel_active_download())
                with patch.object(cfg, "check_environment", return_value=fake_env), \
                     patch("yt_sniper.engine.subprocess.Popen") as mock_race_popen:
                    st, _msg, _diag = eng_race._execute_download_attempt(
                        fast_job, True, Path(td) / "race_stage", False, lambda _p: None, lambda _l: None
                    )
                self.assertEqual(st, JobStatus.CANCELLED)
                mock_race_popen.assert_not_called()

                # 7) winget upgrade up-to-date / not-installed logs cleanly without failure
                with patch(
                    "yt_sniper.tool_updater._run_quiet_cmd",
                    return_value=(-1978335189, "No available upgrade found.\nNo newer package versions are available."),
                ):
                    ok, msg = run_tool_update(
                        "ffmpeg",
                        Path(td) / "Microsoft" / "WinGet" / "Packages" / "Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe" / "ffmpeg.exe",
                        "winget",
                        Path(td),
                    )
                    self.assertTrue(ok)
                    self.assertIn("up to date", msg.lower())

                with patch(
                    "yt_sniper.tool_updater._run_quiet_cmd",
                    return_value=(-1978335212, "No installed package found matching input criteria."),
                ):
                    ok, msg = run_tool_update("aria2c", Path(td) / "aria2c.exe", "winget", Path(td))
                    self.assertTrue(ok)
                    self.assertIn("skipped", msg.lower())
            finally:
                set_language(prev_lang)
                try:
                    if not app._closing:
                        app.on_close(force=True)
                except Exception:
                    pass

    def test_live_wait_pause_resume_and_download_now_preemption(self) -> None:
        import threading
        import time as _time
        from unittest.mock import MagicMock

        from yt_sniper.engine import get_job_staging_dir, parse_metadata
        from yt_sniper.models import DownloadProgress
        from yt_sniper.queue_manager import DownloadQueueManager

        # 1) All 9 locales have the 7 new keys non-empty
        locales_dir = get_locales_dir()
        new_keys = (
            "media.btn.download_when_finished",
            "queue.waiting_live",
            "queue.status.paused",
            "queue.status.waiting_live",
            "queue.btn.pause",
            "queue.btn.resume",
            "queue.btn.download_now",
        )
        for code in SUPPORTED_CODES:
            ldata = json.loads((locales_dir / f"{code}.json").read_text(encoding="utf-8"))
            for k in new_keys:
                self.assertIn(k, ldata, f"{k} missing in {code}.json")
                self.assertTrue(str(ldata[k]).strip(), f"{k} empty in {code}.json")

        # 2) live_status parsing & MediaCard button text
        with tempfile.TemporaryDirectory() as td:
            cfg = AppConfig(settings_path=Path(td) / "settings.json")
            fake_ytdlp = Path(td) / "yt-dlp.exe"
            fake_ytdlp.write_bytes(b"")
            cfg.yt_dlp_path = fake_ytdlp
            cfg.yt_dlp_source = "local"
            prev_lang = get_language()
            set_language("uk")
            app = YTSniperApp(cfg, start_hidden=True)
            try:
                fake_env = EnvironmentStatus(
                    yt_dlp_ok=True,
                    ffmpeg_ok=True,
                    ffprobe_ok=True,
                    cookies_ok=False,
                    cookies_path=Path(td) / "cookies.txt",
                    base_dir=Path(td),
                    aria2c_ok=False,
                    deno_ok=False,
                )
                for st in ("is_live", "is_upcoming"):
                    raw_title = f"Live {st} 2026-12-19 18:30"
                    expected_title = f"Live {st}"
                    m = parse_metadata(
                        "https://www.youtube.com/live/live1234567",
                        {"title": raw_title, "uploader": "Ch", "live_status": st, "formats": []},
                    )
                    self.assertEqual(m.live_status, st)
                    self.assertEqual(m.title, expected_title)
                    self.assertEqual(m.original_title, expected_title)
                    with patch.object(app.media_card, "_load_thumb"):
                        tok = app.media_card.begin_loading(m.url)
                        app.media_card.show_metadata(tok, m)
                    self.assertEqual(
                        app.media_card.add_btn.cget("text"),
                        t("media.btn.download_when_finished"),
                    )
                    built = app.media_card.build_current_job()
                    self.assertIsNotNone(built)
                    self.assertEqual(built.title, expected_title)
                    self.assertTrue(built.wait_for_live_end)
                    self.assertEqual(built.live_status, st)

                for st in ("was_live", "post_live", "not_live"):
                    raw_title = f"VOD {st} 2026-12-19 18:30"
                    m = parse_metadata(
                        "https://www.youtube.com/watch?v=vod12345678",
                        {
                            "title": raw_title,
                            "uploader": "Ch",
                            "live_status": st,
                            "duration": 120,
                            "formats": [
                                {"format_id": "137", "ext": "mp4", "vcodec": "avc1", "acodec": "none", "height": 1080},
                                {"format_id": "140", "ext": "m4a", "vcodec": "none", "acodec": "mp4a", "abr": 128},
                            ],
                        },
                    )
                    self.assertEqual(m.live_status, st)
                    self.assertEqual(m.title, raw_title)
                    self.assertEqual(m.original_title, raw_title)
                    with patch.object(app.media_card, "_load_thumb"):
                        tok = app.media_card.begin_loading(m.url)
                        app.media_card.show_metadata(tok, m)
                    self.assertEqual(app.media_card.add_btn.cget("text"), t("media.btn.download"))
                    built = app.media_card.build_current_job()
                    self.assertIsNotNone(built)
                    self.assertEqual(built.title, raw_title)
                    self.assertFalse(built.wait_for_live_end)

                # 3) Live watcher polls without blocking normal queued jobs & auto-downloads on post_live
                live_job = DownloadJob(
                    job_id="live-wait-1",
                    url="https://www.youtube.com/live/live1234567",
                    title="Live Stream",
                    video_option=VideoFormatOption("1080p", 1080, None, "bv*[height<=1080]", "bv*[height<=1080]"),
                    live_status="is_live",
                    wait_for_live_end=True,
                )
                normal_job = DownloadJob(
                    job_id="normal-1",
                    url="https://youtu.be/norm1234567",
                    title="Normal Video",
                    video_option=VideoFormatOption("720p", 720, None, "bv*[height<=720]", "bv*[height<=720]"),
                )
                probe_count = [0]
                downloaded_ids: list[str] = []
                normal_done = threading.Event()
                live_done = threading.Event()

                def _live_probe(_url: str, use_cookies: bool = False):
                    probe_count[0] += 1
                    return "is_live" if probe_count[0] < 2 else "post_live"

                def _live_run_dl(job, on_progress, _on_log, _has_sep, **_kw):
                    downloaded_ids.append(job.job_id)
                    if job.job_id == "normal-1":
                        normal_done.set()
                    elif job.job_id == "live-wait-1":
                        live_done.set()
                    return JobStatus.COMPLETED, ""

                live_engine = MagicMock()
                live_engine.probe_live_status.side_effect = _live_probe
                live_engine.run_download.side_effect = _live_run_dl
                qm_live = DownloadQueueManager(live_engine, lambda _j: None, lambda _l: None)
                qm_live.live_poll_interval_s = 0.04
                try:
                    qm_live.enqueue(live_job, True)
                    self.assertEqual(live_job.status, JobStatus.WAITING_LIVE)
                    self.assertEqual(live_job.progress.detail, t("queue.waiting_live"))
                    # Normal job runs immediately even though live job is waiting
                    qm_live.enqueue(normal_job, True)
                    self.assertTrue(normal_done.wait(timeout=1.5))
                    # Live job transitions automatically once probe returns post_live
                    self.assertTrue(live_done.wait(timeout=2.0))
                    self.assertEqual(downloaded_ids, ["normal-1", "live-wait-1"])
                    self.assertEqual(live_job.status, JobStatus.COMPLETED)
                finally:
                    qm_live.shutdown()

                # 4) Soft interrupt preserves .part files & build_download_command switches to --continue
                part_job = DownloadJob(
                    job_id="part-keep-1",
                    url="https://youtu.be/part1234567",
                    title="Partial Video",
                    video_option=VideoFormatOption("720p", 720, None, "bv*[height<=720]", "bv*[height<=720]"),
                )
                stage_dir = get_job_staging_dir(part_job.job_id)
                tmp_dir = stage_dir / "tmp"
                tmp_dir.mkdir(parents=True, exist_ok=True)
                part_file = tmp_dir / "Partial Video.f136.mp4.part"
                part_file.write_bytes(b"partial-bytes")
                try:
                    soft_engine = YTDLPEngine(cfg)
                    with patch.object(cfg, "check_environment", return_value=fake_env), \
                         patch.object(
                             soft_engine,
                             "_execute_download_attempt",
                             return_value=(JobStatus.PAUSED, "", ""),
                         ):
                        st, _msg = soft_engine.run_download(
                            part_job,
                            lambda _p: None,
                            lambda _l: None,
                            is_soft_interrupted=lambda: True,
                        )
                    self.assertEqual(st, JobStatus.PAUSED)
                    self.assertTrue(part_job.is_resuming)
                    self.assertTrue(part_file.is_file(), "Soft interrupt MUST preserve .part files")

                    with patch.object(cfg, "check_environment", return_value=fake_env):
                        resume_cmd = soft_engine.build_download_command(part_job, has_separate_audio=True)
                    self.assertIn("--continue", resume_cmd)
                    self.assertNotIn("--force-overwrites", resume_cmd)
                finally:
                    import shutil as _sh
                    _sh.rmtree(stage_dir, ignore_errors=True)

                # 5) Pause holds next queued job; Resume continues paused job first; Cancel cleans .part
                p_j1 = DownloadJob(
                    job_id="pause-1",
                    url="https://youtu.be/p1",
                    title="Pause Job 1",
                    video_option=VideoFormatOption("720p", 720, None, "bv*[height<=720]", "bv*[height<=720]"),
                )
                p_j2 = DownloadJob(
                    job_id="pause-2",
                    url="https://youtu.be/p2",
                    title="Pause Job 2",
                    video_option=VideoFormatOption("720p", 720, None, "bv*[height<=720]", "bv*[height<=720]"),
                )
                p1_started = threading.Event()
                p1_release = threading.Event()
                p1_resumed = threading.Event()
                p2_started = threading.Event()
                exec_order: list[tuple[str, bool]] = []

                def _pause_dl(job, on_progress, _on_log, _has_sep, is_soft_interrupted=None, **_kw):
                    exec_order.append((job.job_id, job.is_resuming))
                    if job.job_id == "pause-1" and not job.is_resuming:
                        on_progress(DownloadProgress(percent=42.0, stage="Downloading"))
                        p1_started.set()
                        p1_release.wait(timeout=2.0)
                        if is_soft_interrupted is not None and is_soft_interrupted():
                            return JobStatus.PAUSED, ""
                        return JobStatus.COMPLETED, ""
                    if job.job_id == "pause-1" and job.is_resuming:
                        p1_resumed.set()
                        return JobStatus.COMPLETED, ""
                    if job.job_id == "pause-2":
                        p2_started.set()
                        return JobStatus.COMPLETED, ""
                    return JobStatus.COMPLETED, ""

                pause_engine = MagicMock()
                pause_engine.run_download.side_effect = _pause_dl
                pause_engine.soft_interrupt_active_download.side_effect = lambda: (p1_release.set(), True)[1]
                qm_pause = DownloadQueueManager(pause_engine, lambda _j: None, lambda _l: None)
                try:
                    qm_pause.enqueue(p_j1, True)
                    qm_pause.enqueue(p_j2, True)
                    self.assertTrue(p1_started.wait(timeout=1.5))
                    self.assertTrue(qm_pause.pause_job("pause-1"))
                    self.assertEqual(p_j1.status, JobStatus.PAUSED)
                    # Wait briefly — pause-2 MUST NOT auto-start while pause-1 is paused!
                    self.assertFalse(p2_started.wait(timeout=0.2))
                    # UI shows Resume button on active frame
                    app.queue_panel.on_pause = qm_pause.pause_job
                    app.queue_panel.on_resume = qm_pause.resume_job
                    app.queue_panel.update_job(p_j1)
                    self.assertEqual(app.queue_panel.pause_resume_btn.winfo_manager(), "grid")
                    self.assertEqual(app.queue_panel.pause_resume_btn.cget("text"), t("queue.btn.resume"))
                    # Resume pause-1 -> runs to completion before pause-2
                    self.assertTrue(qm_pause.resume_job("pause-1"))
                    self.assertTrue(p1_resumed.wait(timeout=1.5))
                    self.assertTrue(p2_started.wait(timeout=1.5))
                    self.assertEqual(exec_order, [("pause-1", False), ("pause-1", True), ("pause-2", False)])
                finally:
                    qm_pause.shutdown()

                # 6) "Download now" preempts active job, reorders it right behind prioritized job, and resumes it
                pr_a = DownloadJob(
                    job_id="pr-a",
                    url="https://youtu.be/pra",
                    title="Job A",
                    video_option=VideoFormatOption("720p", 720, None, "bv*[height<=720]", "bv*[height<=720]"),
                )
                pr_b = DownloadJob(
                    job_id="pr-b",
                    url="https://youtu.be/prb",
                    title="Job B",
                    video_option=VideoFormatOption("720p", 720, None, "bv*[height<=720]", "bv*[height<=720]"),
                )
                pr_c = DownloadJob(
                    job_id="pr-c",
                    url="https://youtu.be/prc",
                    title="Job C",
                    video_option=VideoFormatOption("720p", 720, None, "bv*[height<=720]", "bv*[height<=720]"),
                )
                pra_started = threading.Event()
                pra_release = threading.Event()
                prc_done = threading.Event()
                pra_resumed_done = threading.Event()
                prb_done = threading.Event()
                pr_log: list[tuple[str, bool]] = []

                def _preempt_dl(job, on_progress, _on_log, _has_sep, is_soft_interrupted=None, **_kw):
                    pr_log.append((job.job_id, job.is_resuming))
                    if job.job_id == "pr-a" and not job.is_resuming:
                        on_progress(DownloadProgress(percent=30.0, stage="Downloading"))
                        pra_started.set()
                        pra_release.wait(timeout=2.0)
                        if is_soft_interrupted is not None and is_soft_interrupted():
                            return JobStatus.PAUSED, ""
                        return JobStatus.COMPLETED, ""
                    if job.job_id == "pr-c":
                        _time.sleep(0.03)
                        prc_done.set()
                        return JobStatus.COMPLETED, ""
                    if job.job_id == "pr-a" and job.is_resuming:
                        pra_resumed_done.set()
                        return JobStatus.COMPLETED, ""
                    if job.job_id == "pr-b":
                        prb_done.set()
                        return JobStatus.COMPLETED, ""
                    return JobStatus.COMPLETED, ""

                pr_engine = MagicMock()
                pr_engine.run_download.side_effect = _preempt_dl
                pr_engine.soft_interrupt_active_download.side_effect = lambda: (pra_release.set(), True)[1]
                qm_pr = DownloadQueueManager(pr_engine, lambda _j: None, lambda _l: None)
                try:
                    qm_pr.enqueue(pr_a, True)
                    qm_pr.enqueue(pr_b, True)
                    qm_pr.enqueue(pr_c, True)
                    self.assertTrue(pra_started.wait(timeout=1.5))
                    self.assertTrue(qm_pr.prioritize_job("pr-c"))
                    self.assertTrue(prc_done.wait(timeout=1.5))
                    self.assertTrue(pra_resumed_done.wait(timeout=1.5))
                    self.assertTrue(prb_done.wait(timeout=1.5))
                    self.assertEqual(
                        pr_log,
                        [("pr-a", False), ("pr-c", False), ("pr-a", True), ("pr-b", False)],
                    )
                finally:
                    qm_pr.shutdown()
            finally:
                set_language(prev_lang)
                try:
                    if not app._closing:
                        app.on_close(force=True)
                except Exception:
                    pass

    def test_aria2c_403_anonymous_native_retry_resume_threads_and_strict_cookies_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            cfg = AppConfig(settings_path=tmp_path / "settings.json")
            fake_ytdlp = tmp_path / "yt-dlp.exe"
            fake_aria2c = tmp_path / "aria2c.exe"
            fake_cookies = tmp_path / "cookies.txt"
            fake_ytdlp.write_bytes(b"")
            fake_aria2c.write_bytes(b"")
            fake_cookies.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
            cfg.yt_dlp_path = fake_ytdlp
            cfg.yt_dlp_source = "local"
            cfg.aria2c_path = fake_aria2c
            cfg.aria2c_source = "local"
            cfg.cookies_path = fake_cookies
            cfg.downloads_dir = tmp_path / "dl"
            cfg.downloads_dir.mkdir(parents=True, exist_ok=True)
            fake_env = EnvironmentStatus(
                yt_dlp_ok=True,
                ffmpeg_ok=True,
                ffprobe_ok=True,
                cookies_ok=True,
                cookies_path=fake_cookies,
                base_dir=tmp_path,
                aria2c_ok=True,
                deno_ok=False,
            )
            engine = YTDLPEngine(cfg)
            prev_lang = get_language()
            set_language("en")
            try:
                job = DownloadJob(
                    job_id="aria-403-test",
                    url="https://youtu.be/abc12345678",
                    title="Test 1440p Dub",
                    video_option=VideoFormatOption("1440p", 1440, 60, "400", "400"),
                    selected_audios=[AudioTrackOption("Ukrainian", "uk", "Dubbed", "251-uk", "251-uk")],
                    keep_mkv=False,
                )

                # 1) aria2c threads: 8 on default ('normal'), 16 on 'max', 4 (+ -c) on resume, omitted when use_aria2c=False
                stage_dir = tmp_path / "stage_cmd"
                with patch.object(cfg, "check_environment", return_value=fake_env):
                    default_cmd = engine.build_download_command(job, has_separate_audio=True, staging_dir=stage_dir)
                    self.assertIn("--downloader", default_cmd)
                    self.assertIn("aria2c", default_cmd)
                    default_args = default_cmd[default_cmd.index("--downloader-args") + 1]
                    self.assertIn("-x 8 -s 8", default_args)
                    self.assertNotIn("-c ", default_args)

                    cfg.set_download_acceleration("max")
                    fresh_cmd = engine.build_download_command(job, has_separate_audio=True, staging_dir=stage_dir)
                    self.assertIn("--downloader", fresh_cmd)
                    self.assertIn("aria2c", fresh_cmd)
                    fresh_args = fresh_cmd[fresh_cmd.index("--downloader-args") + 1]
                    self.assertIn("-x 16 -s 16", fresh_args)
                    self.assertNotIn("-c ", fresh_args)

                    job.is_resuming = True
                    res_cmd = engine.build_download_command(job, has_separate_audio=True, staging_dir=stage_dir)
                    res_args = res_cmd[res_cmd.index("--downloader-args") + 1]
                    self.assertIn("-c ", res_args)
                    self.assertIn("-x 4 -s 4", res_args)
                    self.assertNotIn("-x 16", res_args)

                    job.is_resuming = False
                    stage_tmp = stage_dir / "tmp"
                    stage_tmp.mkdir(parents=True, exist_ok=True)
                    (stage_tmp / "vid.f400.mp4.part").write_bytes(b"partial")
                    part_cmd = engine.build_download_command(job, has_separate_audio=True, staging_dir=stage_dir)
                    part_args = part_cmd[part_cmd.index("--downloader-args") + 1]
                    self.assertIn("-c ", part_args)
                    self.assertIn("-x 4 -s 4", part_args)

                    native_cmd = engine.build_download_command(
                        job, has_separate_audio=True, staging_dir=stage_dir, use_aria2c=False
                    )
                    self.assertNotIn("--downloader", native_cmd)
                    self.assertNotIn("--downloader-args", native_cmd)

                # Strict cookies format selector preserves 1440p + Ukrainian dub with no 360p fallback
                with patch.object(cfg, "check_environment", return_value=fake_env):
                    strict_cmd = engine.build_download_command(
                        job,
                        has_separate_audio=True,
                        staging_dir=stage_dir,
                        use_cookies=True,
                        use_aria2c=False,
                        strict_quality=True,
                    )
                self.assertNotIn("--downloader", strict_cmd)
                f_expr = strict_cmd[strict_cmd.index("-f") + 1]
                f_parts = f_expr.split("/")
                self.assertIn("400+251-uk", f_parts)
                self.assertIn("bv*[height=1440]+ba[language^=uk]", f_parts)
                self.assertNotIn("b[height<=1440]", f_expr)
                self.assertNotIn("b", f_parts)
                self.assertFalse(any(p.startswith("b[") for p in f_parts), f"Unexpected muxed fallback in {f_expr}")
                self.assertNotIn("+bestaudio", f_expr)
                for p in f_parts:
                    if "+ba" in p:
                        self.assertIn("[language^=uk]", p, f"Unexpected unconstrained audio fallback: {p}")

                # 2) Anonymous aria2c exit 22 / HTTP 403 retries natively without cookies, keeps .part, removes .aria2
                s2 = tmp_path / "stage_native_ok"
                s2_tmp = s2 / "tmp"
                s2_tmp.mkdir(parents=True, exist_ok=True)
                p_file = s2_tmp / "vid.f400.mp4.part"
                a_file = s2_tmp / "vid.f400.mp4.aria2"
                p_file.write_bytes(b"partial-data")
                a_file.write_bytes(b"aria2-state")
                calls_2: list[tuple[bool, bool, bool, bool]] = []
                logs_2: list[str] = []

                def _attempt_native_ok(j, _sep, sdir, use_ck, _op, _ol, use_aria2c=True, strict_quality=False, allow_resume=True):
                    calls_2.append((use_ck, use_aria2c, strict_quality, allow_resume))
                    if len(calls_2) == 1:
                        return JobStatus.FAILED, "ERROR: aria2c exited with code 22", "status=403 errorCode=22\nERROR: aria2c exited with code 22"
                    self.assertTrue(p_file.is_file(), ".part must be preserved for native resume")
                    self.assertFalse(a_file.exists(), ".aria2 sidecar must be deleted before native retry")
                    (sdir / "out").mkdir(parents=True, exist_ok=True)
                    (sdir / "out" / "Test 1440p Dub.mp4").write_bytes(b"ok")
                    return JobStatus.COMPLETED, "", ""

                with patch.object(cfg, "check_environment", return_value=fake_env), \
                     patch("yt_sniper.engine.get_job_staging_dir", return_value=s2), \
                     patch.object(engine, "_execute_download_attempt", side_effect=_attempt_native_ok):
                    st2, _msg2 = engine.run_download(job, lambda _p: None, logs_2.append)
                self.assertEqual(st2, JobStatus.COMPLETED)
                self.assertEqual(calls_2, [(False, True, False, True), (False, False, False, True)])
                self.assertIn(t("log.aria2_native_retry"), logs_2)

                # 3) HTTP 416 during anonymous native retry clears .part and retries with allow_resume=False before cookies
                s3 = tmp_path / "stage_416"
                s3_tmp = s3 / "tmp"
                s3_tmp.mkdir(parents=True, exist_ok=True)
                p3 = s3_tmp / "vid.f400.mp4.part"
                p3.write_bytes(b"bad-partial")
                calls_3: list[tuple[bool, bool, bool, bool]] = []

                def _attempt_416(j, _sep, sdir, use_ck, _op, _ol, use_aria2c=True, strict_quality=False, allow_resume=True):
                    calls_3.append((use_ck, use_aria2c, strict_quality, allow_resume))
                    if len(calls_3) == 1:
                        return JobStatus.FAILED, "ERROR: aria2c exited with code 22", "ERROR: aria2c exited with code 22"
                    if len(calls_3) == 2:
                        return JobStatus.FAILED, "ERROR: HTTP Error 416: Requested Range Not Satisfiable", "ERROR: HTTP Error 416: Requested Range Not Satisfiable"
                    self.assertFalse(p3.exists(), ".part should be cleared after HTTP 416")
                    (sdir / "out").mkdir(parents=True, exist_ok=True)
                    (sdir / "out" / "Test 1440p Dub.mp4").write_bytes(b"ok")
                    return JobStatus.COMPLETED, "", ""

                with patch.object(cfg, "check_environment", return_value=fake_env), \
                     patch("yt_sniper.engine.get_job_staging_dir", return_value=s3), \
                     patch.object(engine, "_execute_download_attempt", side_effect=_attempt_416):
                    st3, _msg3 = engine.run_download(job, lambda _p: None, lambda _l: None)
                self.assertEqual(st3, JobStatus.COMPLETED)
                self.assertEqual(
                    calls_3,
                    [
                        (False, True, False, True),
                        (False, False, False, True),
                        (False, False, False, False),
                    ],
                )

                # 4) Native retry also gets 403 -> cookies.txt fallback with strict_quality=True & use_aria2c=False
                #    SABR format unavailable -> clear err.cookies_sabr_downgrade error instead of silent 360p
                s4 = tmp_path / "stage_sabr"
                calls_4: list[tuple[bool, bool, bool, bool]] = []
                logs_4: list[str] = []

                def _attempt_sabr(j, _sep, sdir, use_ck, _op, _ol, use_aria2c=True, strict_quality=False, allow_resume=True):
                    calls_4.append((use_ck, use_aria2c, strict_quality, allow_resume))
                    if len(calls_4) == 1:
                        return JobStatus.FAILED, "ERROR: aria2c exited with code 22", "status=403\nERROR: aria2c exited with code 22"
                    if len(calls_4) == 2:
                        return JobStatus.FAILED, "ERROR: HTTP Error 403: Forbidden", "ERROR: HTTP Error 403: Forbidden"
                    return (
                        JobStatus.FAILED,
                        "ERROR: Requested format is not available",
                        "WARNING: Some web client https formats have been skipped as they are missing a url. YouTube is forcing SABR streaming for this client.\nERROR: Requested format is not available",
                    )

                with patch.object(cfg, "check_environment", return_value=fake_env), \
                     patch("yt_sniper.engine.get_job_staging_dir", return_value=s4), \
                     patch.object(engine, "_execute_download_attempt", side_effect=_attempt_sabr):
                    st4, msg4 = engine.run_download(job, lambda _p: None, logs_4.append)
                self.assertEqual(st4, JobStatus.FAILED)
                self.assertEqual(
                    calls_4,
                    [
                        (False, True, False, True),
                        (False, False, False, True),
                        (True, False, True, True),
                    ],
                )
                self.assertEqual(job.error_key, "err.cookies_sabr_downgrade")
                self.assertEqual(msg4, t("err.cookies_sabr_downgrade"))
                self.assertIn(t("err.cookies_sabr_downgrade"), logs_4)

                # 5) Genuine AUTH_REQUIRED skips anonymous native retry and falls back directly to cookies.txt (strict)
                s5 = tmp_path / "stage_auth"
                calls_5: list[tuple[bool, bool, bool, bool]] = []

                def _attempt_auth(j, _sep, sdir, use_ck, _op, _ol, use_aria2c=True, strict_quality=False, allow_resume=True):
                    calls_5.append((use_ck, use_aria2c, strict_quality, allow_resume))
                    if len(calls_5) == 1:
                        return JobStatus.FAILED, "ERROR: Sign in to confirm your age", "ERROR: Sign in to confirm your age"
                    (sdir / "out").mkdir(parents=True, exist_ok=True)
                    (sdir / "out" / "Test 1440p Dub.mp4").write_bytes(b"ok")
                    return JobStatus.COMPLETED, "", ""

                with patch.object(cfg, "check_environment", return_value=fake_env), \
                     patch("yt_sniper.engine.get_job_staging_dir", return_value=s5), \
                     patch.object(engine, "_execute_download_attempt", side_effect=_attempt_auth):
                    st5, _msg5 = engine.run_download(job, lambda _p: None, lambda _l: None)
                self.assertEqual(st5, JobStatus.COMPLETED)
                self.assertEqual(calls_5, [(False, True, False, True), (True, True, True, True)])
            finally:
                set_language(prev_lang)

    def test_critical_error_counter_ignores_recoverable_fallbacks_counts_fatals_and_resets_on_clear(self) -> None:
        from yt_sniper.ui.app import _is_critical_auto_update_log

        # 1) All 9 locales have console.errors_count with {count} placeholder
        locales_dir = get_locales_dir()
        for code, _ in SUPPORTED_LANGUAGES:
            ldata = json.loads((locales_dir / f"{code}.json").read_text(encoding="utf-8"))
            self.assertIn("console.errors_count", ldata, f"Missing console.errors_count in {code}.json")
            self.assertIn("{count}", ldata["console.errors_count"], f"Missing {{count}} in {code}.json")
        self.assertEqual(
            json.loads((locales_dir / "en.json").read_text(encoding="utf-8"))["console.errors_count"],
            "Errors: {count}",
        )
        self.assertEqual(
            json.loads((locales_dir / "uk.json").read_text(encoding="utf-8"))["console.errors_count"],
            "Помилок: {count}",
        )

        prev_lang = get_language()
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            cfg = AppConfig(settings_path=tmp_path / "settings.json")
            cfg.set_language("en")
            fake_ytdlp = tmp_path / "yt-dlp.exe"
            fake_aria2c = tmp_path / "aria2c.exe"
            fake_cookies = tmp_path / "cookies.txt"
            fake_ytdlp.write_bytes(b"")
            fake_aria2c.write_bytes(b"")
            fake_cookies.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
            cfg.yt_dlp_path = fake_ytdlp
            cfg.yt_dlp_source = "local"
            cfg.aria2c_path = fake_aria2c
            cfg.aria2c_source = "local"
            cfg.cookies_path = fake_cookies
            cfg.downloads_dir = tmp_path / "dl"
            cfg.downloads_dir.mkdir(parents=True, exist_ok=True)
            fake_env = EnvironmentStatus(
                yt_dlp_ok=True,
                ffmpeg_ok=True,
                ffprobe_ok=True,
                cookies_ok=True,
                cookies_path=fake_cookies,
                base_dir=tmp_path,
                aria2c_ok=True,
                deno_ok=False,
            )

            app = YTSniperApp(cfg, start_hidden=True)
            try:
                app.update()
                default_text_color = app.top_bar.console_btn.cget("text_color")
                default_border_color = app.top_bar.console_btn.cget("border_color")
                self.assertEqual(app.critical_error_count, 0)
                self.assertEqual(app.top_bar.console_error_count, 0)
                self.assertEqual(int(app.top_bar.console_btn.cget("border_width")), 0)

                # 2a) Recoverable aria2c exit 22 / HTTP 403 -> anonymous native retry succeeds
                rec_job = DownloadJob(
                    job_id="rec-aria-1",
                    url="https://youtu.be/rec12345678",
                    title="Recoverable Video",
                    video_option=VideoFormatOption("1080p", 1080, 30, "137", "137"),
                )
                calls_aria: list[bool] = []

                def _aria_then_ok(j, _sep, sdir, _ck, _op, on_log, **_kw):
                    calls_aria.append(True)
                    if len(calls_aria) == 1:
                        on_log("ERROR: aria2c exited with code 22")
                        on_log("status=403 errorCode=22")
                        return JobStatus.FAILED, "ERROR: aria2c exited with code 22", "status=403\nERROR: aria2c exited with code 22"
                    (sdir / "out").mkdir(parents=True, exist_ok=True)
                    (sdir / "out" / "Recoverable Video.mp4").write_bytes(b"ok")
                    return JobStatus.COMPLETED, "", ""

                with patch.object(cfg, "check_environment", return_value=fake_env), \
                     patch("yt_sniper.engine.get_job_staging_dir", return_value=tmp_path / "s_rec1"), \
                     patch.object(app.engine, "_execute_download_attempt", side_effect=_aria_then_ok):
                    st_rec, _ = app.engine.run_download(rec_job, lambda _p: None, app.log)
                self.assertEqual(st_rec, JobStatus.COMPLETED)
                self.assertEqual(app.critical_error_count, 0)

                # 2b) Recoverable auth error -> cookies.txt fallback succeeds
                calls_auth: list[bool] = []

                def _auth_then_ok(j, _sep, sdir, _ck, _op, on_log, **_kw):
                    calls_auth.append(True)
                    if len(calls_auth) == 1:
                        on_log("ERROR: Sign in to confirm your age")
                        return JobStatus.FAILED, "ERROR: Sign in to confirm your age", "ERROR: Sign in to confirm your age"
                    (sdir / "out").mkdir(parents=True, exist_ok=True)
                    (sdir / "out" / "Recoverable Video.mp4").write_bytes(b"ok")
                    return JobStatus.COMPLETED, "", ""

                with patch.object(cfg, "check_environment", return_value=fake_env), \
                     patch("yt_sniper.engine.get_job_staging_dir", return_value=tmp_path / "s_rec2"), \
                     patch.object(app.engine, "_execute_download_attempt", side_effect=_auth_then_ok):
                    st_auth, _ = app.engine.run_download(rec_job, lambda _p: None, app.log)
                self.assertEqual(st_auth, JobStatus.COMPLETED)
                self.assertEqual(app.critical_error_count, 0)

                # 2c) winget "no update available" / up-to-date / skipped messages do NOT count
                for benign in (
                    "[auto-update] yt-dlp: up to date",
                    "[auto-update] ffmpeg: skipped (not installed via winget)",
                    "[auto-update] deno update failed: No available upgrade found.",
                    "[auto-update] aria2c update failed: No newer package versions",
                    "[auto-update] deno update failed: No installed package found matching input criteria",
                ):
                    self.assertFalse(_is_critical_auto_update_log(benign), benign)
                    app.log(benign, is_error=_is_critical_auto_update_log(benign))
                self.assertEqual(app.critical_error_count, 0)
                self.assertEqual(app.top_bar.console_error_count, 0)
                self.assertEqual(int(app.top_bar.console_btn.cget("border_width")), 0)

                # 3) Unrecovered/fatal errors DO increment counter and update both TopBar and ConsoleLogWindow
                cwin = app.open_console_window()
                self.assertIsNotNone(cwin)
                assert cwin is not None
                app.update()
                self.assertEqual(cwin.error_count, 0)
                self.assertEqual(cwin.error_badge_lbl.winfo_manager(), "")

                failed_job = DownloadJob(
                    job_id="fatal-job-1",
                    url="https://youtu.be/fatal123456",
                    title="Fatal Video",
                    video_option=VideoFormatOption("1440p", 1440, 60, "400", "400"),
                    status=JobStatus.FAILED,
                    error_key="err.cookies_sabr_downgrade",
                )
                with patch("yt_sniper.ui.app.ErrorDialog.show"):
                    app._on_job_updated(failed_job)
                app.update()
                self.assertEqual(app.critical_error_count, 1)
                self.assertEqual(app.top_bar.console_btn.cget("text"), "Errors: 1")
                self.assertEqual(app.top_bar.console_btn.cget("text_color"), THEME["error"])
                self.assertEqual(app.top_bar.console_btn.cget("border_color"), THEME["error"])
                self.assertEqual(int(app.top_bar.console_btn.cget("border_width")), 1)
                self.assertEqual(cwin.error_count, 1)
                self.assertEqual(cwin.error_badge_lbl.cget("text"), "Errors: 1")
                self.assertTrue(bool(cwin.error_badge_lbl.winfo_manager()))
                self.assertEqual(cwin.toolbar.cget("border_color"), THEME["error"])

                # Switch to Ukrainian -> labels localize immediately while keeping count
                app._on_language_changed("uk")
                app.update()
                self.assertEqual(app.top_bar.console_btn.cget("text"), "Помилок: 1")
                self.assertEqual(app.top_bar.console_btn.cget("text_color"), THEME["error"])
                self.assertEqual(cwin.error_badge_lbl.cget("text"), "Помилок: 1")
                app._on_language_changed("en")
                app.update()

                # Tool-check crash counts as critical
                crash_msg = "[auto-update] Environment probe failed: boom"
                self.assertTrue(_is_critical_auto_update_log(crash_msg))
                app.log(crash_msg, is_error=_is_critical_auto_update_log(crash_msg))
                self.assertEqual(app.critical_error_count, 2)
                self.assertEqual(app.top_bar.console_btn.cget("text"), "Errors: 2")
                self.assertEqual(cwin.error_badge_lbl.cget("text"), "Errors: 2")

                # Unrecovered fetch failure counts as critical
                app.log(t("log.fetch_failed", reason="boom"), is_error=True)
                self.assertEqual(app.critical_error_count, 3)
                self.assertEqual(app.top_bar.console_btn.cget("text"), "Errors: 3")
                self.assertEqual(cwin.error_badge_lbl.cget("text"), "Errors: 3")

                # 4) Clearing log resets counter to 0, removes highlight border, and hides badge
                app.clear_logs()
                app.update()
                self.assertEqual(app.critical_error_count, 0)
                self.assertEqual(app.top_bar.console_error_count, 0)
                self.assertEqual(int(app.top_bar.console_btn.cget("border_width")), 0)
                self.assertEqual(app.top_bar.console_btn.cget("text_color"), default_text_color)
                self.assertEqual(app.top_bar.console_btn.cget("border_color"), default_border_color)
                self.assertEqual(app.top_bar.console_btn.cget("text"), "Log")
                self.assertEqual(cwin.error_count, 0)
                self.assertEqual(cwin.error_badge_lbl.winfo_manager(), "")
                self.assertEqual(cwin.toolbar.cget("border_color"), THEME["border"])
            finally:
                set_language(prev_lang)
                try:
                    if not app._closing:
                        app.on_close(force=True)
                except Exception:
                    pass

    def test_modal_clamping_to_screen_work_area_and_escape_grab_release(self) -> None:
        from yt_sniper.ui.dialogs import clamp_window_position

        # 1) Direct clamping tests (centered, bottom/taskbar overflow, right, negative, multi-monitor, oversized)
        wa = (0, 0, 1920, 1040)
        self.assertEqual(clamp_window_position(600, 300, 540, 240, wa), (600, 300))
        self.assertEqual(clamp_window_position(600, 900, 540, 240, wa), (600, 1040 - 240 - 48))
        self.assertEqual(clamp_window_position(1700, 300, 540, 240, wa), (1920 - 540 - 12, 300))
        self.assertEqual(clamp_window_position(-50, -40, 540, 240, wa), (12, 12))
        self.assertEqual(clamp_window_position(-1000, 900, 540, 240, (-1920, 0, 0, 1040)), (-1000, 752))
        self.assertEqual(clamp_window_position(-2500, -100, 540, 240, (-1920, 0, 0, 1040)), (-1908, 12))
        self.assertEqual(clamp_window_position(100, 500, 540, 1200, wa), (100, 12))

        with tempfile.TemporaryDirectory() as td:
            cfg = AppConfig(settings_path=Path(td) / "settings.json")
            cfg.set_language("en")
            app = YTSniperApp(cfg, start_hidden=True)
            try:
                app.update()

                # 2) ErrorDialog._center_over_master() updates idletasks and clamps within work area
                err = TranslatedError(ErrorCategory.NETWORK_ERROR, "Test error", "RAW")
                dlg = ErrorDialog(app, err)
                captured_geom: list[str] = []
                app._start_hidden = False
                try:
                    with patch.object(dlg, "update_idletasks", wraps=dlg.update_idletasks) as mock_idle, \
                         patch.object(dlg, "geometry", side_effect=captured_geom.append), \
                         patch.object(dlg, "_get_window_scaling", return_value=1.0), \
                         patch.object(dlg, "winfo_width", return_value=540), \
                         patch.object(dlg, "winfo_height", return_value=240), \
                         patch.object(dlg, "winfo_reqwidth", return_value=540), \
                         patch.object(dlg, "winfo_reqheight", return_value=240), \
                         patch.object(app, "winfo_rootx", return_value=1700), \
                         patch.object(app, "winfo_rooty", return_value=980), \
                         patch.object(app, "winfo_width", return_value=900), \
                         patch.object(app, "winfo_height", return_value=650), \
                         patch("yt_sniper.ui.dialogs.get_screen_work_area", return_value=(0, 0, 1920, 1040)):
                        dlg._center_over_master()
                    mock_idle.assert_called()
                finally:
                    app._start_hidden = True
                    dlg.destroy()
                    app.update()

                self.assertEqual(len(captured_geom), 1)
                m_geom = re.match(r"^540x240\+(\-?\d+)\+(\-?\d+)$", captured_geom[0])
                self.assertIsNotNone(m_geom, f"Unexpected geometry: {captured_geom[0]}")
                assert m_geom is not None
                gx, gy = int(m_geom.group(1)), int(m_geom.group(2))
                self.assertEqual(gx, 1920 - 540 - 12)
                self.assertEqual(gy, 1040 - 240 - 48)

                # 3a) <Escape> closes ErrorDialog cleanly and releases Windows overlay without grab_release()
                import sys
                from yt_sniper.ui.dialogs import _MODAL_LOCK_ATTR, _MODAL_OVERLAY_ATTR

                with patch.object(sys, "platform", "win32"):
                    dlg_esc = ErrorDialog(app, err)
                    app.update()
                    dlg_esc._acquire_modal_block()
                    self.assertEqual(getattr(app, _MODAL_LOCK_ATTR, 0), 1)
                    self.assertIsNotNone(getattr(app, _MODAL_OVERLAY_ATTR, None))
                    with patch.object(dlg_esc, "grab_release", wraps=dlg_esc.grab_release) as mock_rel:
                        esc_cmd = dlg_esc.bind("<Escape>")
                        self.assertTrue(bool(esc_cmd), "ErrorDialog must bind <Escape>")
                        m_esc = re.search(r"\[(\S+)", esc_cmd)
                        self.assertIsNotNone(m_esc, f"Unexpected <Escape> binding: {esc_cmd!r}")
                        assert m_esc is not None
                        dlg_esc.tk.call(m_esc.group(1), *(["0"] * esc_cmd.count("%")))
                        app.update()
                        self.assertEqual(dlg_esc.result, "cancel")
                        mock_rel.assert_not_called()
                        self.assertEqual(getattr(app, _MODAL_LOCK_ATTR, 0), 0)
                        self.assertIsNone(getattr(app, _MODAL_OVERLAY_ATTR, None))
                        self.assertFalse(dlg_esc.winfo_exists())

                    # 3b) WM_DELETE_WINDOW closes ErrorDialog cleanly and releases Windows overlay
                    dlg_wm = ErrorDialog(app, err)
                    app.update()
                    dlg_wm._acquire_modal_block()
                    self.assertEqual(getattr(app, _MODAL_LOCK_ATTR, 0), 1)
                    self.assertIsNotNone(getattr(app, _MODAL_OVERLAY_ATTR, None))
                    with patch.object(dlg_wm, "grab_release", wraps=dlg_wm.grab_release) as mock_rel_wm:
                        wm_cmd = dlg_wm.protocol("WM_DELETE_WINDOW")
                        dlg_wm.tk.call(wm_cmd)
                        app.update()
                        self.assertEqual(dlg_wm.result, "cancel")
                        mock_rel_wm.assert_not_called()
                        self.assertEqual(getattr(app, _MODAL_LOCK_ATTR, 0), 0)
                        self.assertIsNone(getattr(app, _MODAL_OVERLAY_ATTR, None))
                        self.assertFalse(dlg_wm.winfo_exists())

                # 3c) Non-Windows path still calls grab_release() when closing via <Escape>
                with patch.object(sys, "platform", "linux"):
                    dlg_linux = ErrorDialog(app, err)
                    app.update()
                    dlg_linux._acquire_modal_block()
                    with patch.object(dlg_linux, "grab_release", wraps=dlg_linux.grab_release) as mock_rel_linux:
                        esc_cmd = dlg_linux.bind("<Escape>")
                        self.assertTrue(bool(esc_cmd), "ErrorDialog must bind <Escape>")
                        m_esc = re.search(r"\[(\S+)", esc_cmd)
                        self.assertIsNotNone(m_esc, f"Unexpected <Escape> binding: {esc_cmd!r}")
                        assert m_esc is not None
                        dlg_linux.tk.call(m_esc.group(1), *(["0"] * esc_cmd.count("%")))
                        app.update()
                        self.assertEqual(dlg_linux.result, "cancel")
                        self.assertTrue(mock_rel_linux.called)
                        self.assertFalse(dlg_linux.winfo_exists())
            finally:
                try:
                    if not app._closing:
                        app.on_close(force=True)
                except Exception:
                    pass

    def test_channel_urls_classification_tabs_and_50_item_pagination(self) -> None:
        import threading
        import time as _t

        from yt_sniper.clipboard import (
            build_channel_tab_url,
            classify_youtube_url,
            extract_channel_base_and_tab,
            is_flat_list_url,
        )
        from yt_sniper.engine import DEFAULT_PLAYLIST_LIMIT
        from yt_sniper.ui.dialogs import PlaylistSelectDialog

        # 1) URL classification & helpers
        cases = [
            ("https://www.youtube.com/@mkbhd", "channel_root"),
            ("youtube.com/@mkbhd", "channel_root"),
            ("https://www.youtube.com/@mkbhd/featured", "channel_root"),
            ("https://www.youtube.com/channel/UCBJycsmduvYEL83R_U4JriQ", "channel_root"),
            ("https://www.youtube.com/c/Veritasium", "channel_root"),
            ("https://www.youtube.com/user/Vsauce", "channel_root"),
            ("https://www.youtube.com/@mkbhd/videos", "channel_tab"),
            ("https://www.youtube.com/@mkbhd/shorts", "channel_tab"),
            ("https://www.youtube.com/@mkbhd/streams", "channel_tab"),
            ("https://www.youtube.com/channel/UCBJycsmduvYEL83R_U4JriQ/videos", "channel_tab"),
            ("https://www.youtube.com/c/Veritasium/shorts", "channel_tab"),
            ("https://www.youtube.com/user/Vsauce/streams", "channel_tab"),
            ("https://www.youtube.com/@mkbhd/playlists", "channel_playlists"),
            ("https://www.youtube.com/channel/UCBJycsmduvYEL83R_U4JriQ/playlists", "channel_playlists"),
            ("https://www.youtube.com/c/Veritasium/playlists", "channel_playlists"),
            ("https://www.youtube.com/user/Vsauce/playlists", "channel_playlists"),
            ("https://www.youtube.com/playlist?list=PL1234567890", "playlist"),
            ("https://www.youtube.com/show/VLPLxyz987654", "show"),
            ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "single"),
            ("https://youtu.be/dQw4w9WgXcQ", "single"),
            ("https://www.youtube.com/shorts/abcdefghijk", "single"),
            ("https://www.youtube.com/live/dQw4w9WgXcQ", "single"),
        ]
        for raw_url, expected in cases:
            self.assertEqual(classify_youtube_url(raw_url), expected, f"Misclassified {raw_url!r}")
            self.assertTrue(is_valid_youtube_url(raw_url), f"Should be valid: {raw_url!r}")

        self.assertEqual(
            extract_channel_base_and_tab("https://www.youtube.com/@mkbhd/videos"),
            ("https://www.youtube.com/@mkbhd", "videos"),
        )
        self.assertEqual(
            extract_channel_base_and_tab("https://www.youtube.com/@mkbhd"),
            ("https://www.youtube.com/@mkbhd", None),
        )
        self.assertEqual(
            extract_channel_base_and_tab("https://www.youtube.com/c/Veritasium/playlists"),
            ("https://www.youtube.com/c/Veritasium", "playlists"),
        )
        self.assertEqual(
            build_channel_tab_url("https://www.youtube.com/@mkbhd", "shorts"),
            "https://www.youtube.com/@mkbhd/shorts",
        )
        self.assertTrue(is_flat_list_url("https://www.youtube.com/@mkbhd/videos"))
        self.assertTrue(is_flat_list_url("https://www.youtube.com/@mkbhd"))
        self.assertTrue(is_flat_list_url("https://www.youtube.com/playlist?list=PL123456"))
        self.assertTrue(is_flat_list_url("https://www.youtube.com/show/VLPL123456"))
        self.assertFalse(is_flat_list_url("https://www.youtube.com/@mkbhd/playlists"))
        self.assertFalse(is_flat_list_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ"))

        prev_lang = get_language()
        with tempfile.TemporaryDirectory() as td:
            cfg = AppConfig(settings_path=Path(td) / "settings.json")
            fake_ytdlp = Path(td) / "yt-dlp.exe"
            fake_ytdlp.write_bytes(b"")
            cfg.yt_dlp_path = fake_ytdlp
            cfg.yt_dlp_source = "local"
            cfg.set_language("en")
            fake_env = EnvironmentStatus(
                yt_dlp_ok=True,
                ffmpeg_ok=True,
                ffprobe_ok=True,
                cookies_ok=False,
                cookies_path=Path(td) / "cookies.txt",
                base_dir=Path(td),
                aria2c_ok=False,
                deno_ok=False,
            )
            app = YTSniperApp(cfg, start_hidden=True)
            try:
                app.update()

                # 2) /playlists index URL shows localized prompt without triggering fetch/yt-dlp
                playlists_url = "https://www.youtube.com/@user/playlists"
                with patch.object(app.url_bar, "on_fetch") as mock_fetch:
                    app.url_bar._set_text(playlists_url)
                    app.url_bar.fetch()
                    mock_fetch.assert_not_called()
                    self.assertEqual(app.url_bar.validation_lbl.cget("text"), "Please select a specific playlist")
                    self.assertNotEqual(app.url_bar.validation_lbl.cget("text"), t("url.invalid_input"))

                    app._on_language_changed("uk")
                    self.assertEqual(app.url_bar.validation_lbl.cget("text"), "Оберіть якийсь певний плейлист")
                    app._on_language_changed("en")

                # 3) Engine --playlist-end 50 default vs playlist_limit=None (Show all)
                with patch.object(cfg, "check_environment", return_value=fake_env):
                    for target in (
                        "https://www.youtube.com/playlist?list=PL123456",
                        "https://www.youtube.com/show/VLPL123456",
                        "https://www.youtube.com/@mkbhd/videos",
                    ):
                        cmd_capped = app.engine.build_metadata_command(target)
                        self.assertIn("--flat-playlist", cmd_capped)
                        self.assertIn("-J", cmd_capped)
                        self.assertIn("--playlist-end", cmd_capped)
                        idx_end = cmd_capped.index("--playlist-end")
                        self.assertEqual(cmd_capped[idx_end + 1], str(DEFAULT_PLAYLIST_LIMIT))

                        cmd_all = app.engine.build_metadata_command(target, playlist_limit=None)
                        self.assertIn("--flat-playlist", cmd_all)
                        self.assertIn("-J", cmd_all)
                        self.assertNotIn("--playlist-end", cmd_all)

                def _make_entries(prefix: str, count: int) -> list[dict]:
                    return [
                        {"id": f"{prefix}{i:03d}", "title": f"{prefix} Item {i}", "duration": 60 + i}
                        for i in range(1, count + 1)
                    ]

                meta_49 = parse_metadata(
                    "https://www.youtube.com/@mkbhd/videos",
                    {"_type": "playlist", "title": "Tab 49", "entries": _make_entries("v", 49)},
                    playlist_limit=50,
                )
                self.assertEqual(meta_49.playlist_kind, "channel_tab")
                self.assertFalse(meta_49.has_more_entries)

                meta_50 = parse_metadata(
                    "https://www.youtube.com/@mkbhd/videos",
                    {"_type": "playlist", "title": "Tab 50", "entries": _make_entries("v", 50)},
                    playlist_limit=50,
                )
                self.assertEqual(meta_50.playlist_kind, "channel_tab")
                self.assertTrue(meta_50.has_more_entries)

                # 4) Direct channel tab / playlist defaults to all checked; < 50 hides pagination bar
                dlg_tab = PlaylistSelectDialog(app, meta_49, mode="individual")
                try:
                    self.assertTrue(dlg_tab.default_select_all)
                    self.assertEqual(len(dlg_tab.get_selected_entries()), 49)
                    self.assertEqual(dlg_tab.pagination_bar.winfo_manager(), "")
                finally:
                    dlg_tab.destroy()
                    app.update()

                # 5) Channel root starts unchecked, shows Videos/Shorts/Streams tabs, preserves cross-tab selections
                ch_root_meta = parse_metadata(
                    "https://www.youtube.com/@mkbhd",
                    {"_type": "playlist", "title": "MKBHD", "entries": _make_entries("vid", 3)},
                    playlist_limit=50,
                )
                ch_root_meta.playlist_kind = "channel_root"
                shorts_meta = parse_metadata(
                    "https://www.youtube.com/@mkbhd/shorts",
                    {"_type": "playlist", "title": "MKBHD Shorts", "entries": _make_entries("sh", 2)},
                    playlist_limit=50,
                )
                fetched_tabs: list[tuple[str, int | None]] = []

                def _fetch_tab(tab_url: str, limit: int | None) -> VideoMetadata:
                    fetched_tabs.append((tab_url, limit))
                    return shorts_meta

                dlg_ch = PlaylistSelectDialog(
                    app,
                    ch_root_meta,
                    mode="individual",
                    channel_base_url="https://www.youtube.com/@mkbhd",
                    on_fetch_tab=_fetch_tab,
                )
                try:
                    self.assertFalse(dlg_ch.default_select_all)
                    self.assertEqual(len(dlg_ch.get_selected_entries()), 0)
                    self.assertEqual(set(dlg_ch.tab_buttons.keys()), {"videos", "shorts", "streams"})
                    # Select first video on Videos tab
                    dlg_ch._entry_vars[0][1].set(True)
                    dlg_ch._on_entry_toggled()
                    self.assertEqual(len(dlg_ch.get_selected_entries()), 1)

                    # Switch to Shorts tab (lazy fetch with limit=50)
                    dlg_ch.switch_tab("shorts")
                    deadline = _t.monotonic() + 2.0
                    while _t.monotonic() < deadline and dlg_ch._loading_active:
                        app.update()
                        _t.sleep(0.01)
                    self.assertEqual(fetched_tabs, [("https://www.youtube.com/@mkbhd/shorts", 50)])
                    self.assertEqual(len(dlg_ch.get_selected_entries()), 1)
                    # Check first Short too -> both tabs' selections preserved
                    dlg_ch._entry_vars[0][1].set(True)
                    dlg_ch._on_entry_toggled()
                    selected_ids = {e.id for e in dlg_ch.get_selected_entries()}
                    self.assertEqual(selected_ids, {"vid001", "sh001"})
                finally:
                    dlg_ch.destroy()
                    app.update()

                # 6) 50-item cap shows "Showing first 50" / "Show all" (EN & UK), keeps Cancel active,
                #    loads all entries on toggle, and calls on_cancel_load if cancelled while loading
                meta_75 = parse_metadata(
                    "https://www.youtube.com/@mkbhd/videos",
                    {"_type": "playlist", "title": "Tab 50", "entries": _make_entries("v", 75)},
                    playlist_limit=None,
                )
                load_started = threading.Event()
                load_release = threading.Event()
                load_calls: list[str] = []

                def _slow_load_all(target_url: str) -> VideoMetadata:
                    load_calls.append(target_url)
                    load_started.set()
                    load_release.wait(timeout=2.0)
                    return meta_75

                dlg_50 = PlaylistSelectDialog(
                    app,
                    meta_50,
                    mode="individual",
                    on_load_all=_slow_load_all,
                )
                try:
                    self.assertEqual(dlg_50.pagination_bar.winfo_manager(), "grid")
                    self.assertEqual(dlg_50.showing_first_lbl.cget("text"), "Showing first 50")
                    self.assertEqual(dlg_50.show_all_cb.cget("text"), "Show all")

                    dlg_50.show_all_var.set(True)
                    dlg_50._on_show_all_toggled()
                    self.assertTrue(load_started.wait(timeout=1.5))
                    self.assertEqual(dlg_50.cancel_btn.cget("state"), "normal")
                    load_release.set()
                    deadline = _t.monotonic() + 2.0
                    while _t.monotonic() < deadline and dlg_50._loading_active:
                        app.update()
                        _t.sleep(0.01)
                    self.assertEqual(load_calls, [meta_50.url])
                    self.assertEqual(len(dlg_50._entry_vars), 75)
                    self.assertEqual(dlg_50.pagination_bar.winfo_manager(), "")
                finally:
                    dlg_50.destroy()
                    app.update()

                # Cancel during Show all calls on_cancel_load
                cancel_called = [False]
                c_started = threading.Event()
                c_release = threading.Event()

                def _blocking_load(_url: str) -> VideoMetadata:
                    c_started.set()
                    c_release.wait(timeout=2.0)
                    return meta_75

                set_language("uk")
                dlg_cancel = PlaylistSelectDialog(
                    app,
                    meta_50,
                    mode="individual",
                    on_load_all=_blocking_load,
                    on_cancel_load=lambda: cancel_called.__setitem__(0, True),
                )
                try:
                    self.assertEqual(dlg_cancel.showing_first_lbl.cget("text"), "Показано перші 50")
                    self.assertEqual(dlg_cancel.show_all_cb.cget("text"), "Показати усі")
                    dlg_cancel.show_all_var.set(True)
                    dlg_cancel._on_show_all_toggled()
                    self.assertTrue(c_started.wait(timeout=1.5))
                    self.assertEqual(dlg_cancel.cancel_btn.cget("state"), "normal")
                    dlg_cancel.cancel_btn.invoke()
                    self.assertTrue(cancel_called[0])
                finally:
                    c_release.set()
                    if dlg_cancel.winfo_exists():
                        dlg_cancel.destroy()
                    app.update()
            finally:
                set_language(prev_lang)
                try:
                    if not app._closing:
                        app.on_close(force=True)
                except Exception:
                    pass

    def test_channel_mode_dialog_list_localize_show_all_and_relative_cooldown(self) -> None:
        from datetime import datetime
        import time as _t

        from yt_sniper.title_localizer import (
            LocalizedMetadataResult,
            format_tier2_cooldown_hint,
            get_tier2_cooldown_details,
            record_tier2_rate_limit,
        )
        from yt_sniper.ui.dialogs import PlaylistModeDialog, PlaylistSelectDialog

        prev_lang = get_language()
        with tempfile.TemporaryDirectory() as td:
            sp = Path(td) / "state.json"

            # 1) Relative day cooldown formatting: yesterday -> today, today -> tomorrow
            yday = datetime(2026, 12, 19, 18, 30, 0)
            record_tier2_rate_limit(state_path=sp, now=yday)
            now_today = datetime(2026, 12, 20, 10, 0, 0)
            self.assertEqual(get_tier2_cooldown_details(state_path=sp, now=now_today), (True, "18:30", True))
            set_language("en")
            self.assertEqual(format_tier2_cooldown_hint(state_path=sp, now=now_today), "Try again today at 18:30")
            set_language("uk")
            self.assertEqual(format_tier2_cooldown_hint(state_path=sp, now=now_today), "Спробуйте знову сьогодні о 18:30")

            # Clear stale & record today
            sp.unlink(missing_ok=True)
            today_err = datetime(2026, 12, 20, 14, 15, 0)
            record_tier2_rate_limit(state_path=sp, now=today_err)
            later_today = datetime(2026, 12, 20, 16, 0, 0)
            self.assertEqual(get_tier2_cooldown_details(state_path=sp, now=later_today), (True, "14:15", False))
            set_language("en")
            self.assertEqual(format_tier2_cooldown_hint(state_path=sp, now=later_today), "Try again tomorrow at 14:15")
            set_language("uk")
            self.assertEqual(format_tier2_cooldown_hint(state_path=sp, now=later_today), "Спробуйте знову завтра о 14:15")
            sp.unlink(missing_ok=True)

            cfg = AppConfig(settings_path=Path(td) / "settings.json")
            cfg.set_language("en")
            app = YTSniperApp(cfg, start_hidden=True)
            try:
                app.update()

                def _entries(prefix: str, n: int) -> list[dict]:
                    return [{"id": f"{prefix}{i:03d}", "title": f"Original {prefix} {i}", "duration": 90} for i in range(1, n + 1)]

                ch_root_meta = parse_metadata(
                    "https://www.youtube.com/@OpenSciLab",
                    {"_type": "playlist", "title": "OpenSciLab - Videos", "uploader": "OpenSciLab", "entries": _entries("v", 50)},
                    playlist_limit=50,
                )
                ch_root_meta.playlist_kind = "channel_root"
                ch_root_meta.url = "https://www.youtube.com/@OpenSciLab"

                ch_tab_meta = parse_metadata(
                    "https://www.youtube.com/@OpenSciLab/videos",
                    {"_type": "playlist", "title": "OpenSciLab - Videos", "uploader": "OpenSciLab", "entries": _entries("t", 50)},
                    playlist_limit=50,
                )
                self.assertEqual(ch_tab_meta.playlist_kind, "channel_tab")

                # 2) Channel confirmation dialog (both channel_root and channel_tab)
                for meta_obj in (ch_root_meta, ch_tab_meta):
                    set_language("en")
                    md_en = PlaylistModeDialog(app, meta_obj)
                    try:
                        self.assertEqual(md_en.title(), "Channel detected")
                        self.assertEqual(md_en.summary_lbl.cget("text"), meta_obj.title)
                        self.assertNotIn("50", md_en.summary_lbl.cget("text"))
                        self.assertIsNone(md_en.batch_btn)
                        self.assertEqual(md_en.individual_btn.cget("text"), "Go to video selection")
                        self.assertEqual(
                            md_en.message_lbl.cget("text"),
                            "You are about to download content belonging to the channel OpenSciLab",
                        )
                        self.assertTrue(md_en.cancel_btn.winfo_exists())
                    finally:
                        md_en.destroy()
                        app.update()

                    set_language("uk")
                    md_uk = PlaylistModeDialog(app, meta_obj)
                    try:
                        self.assertEqual(md_uk.title(), "Виявлено канал")
                        self.assertEqual(md_uk.summary_lbl.cget("text"), meta_obj.title)
                        self.assertNotIn("50", md_uk.summary_lbl.cget("text"))
                        self.assertIsNone(md_uk.batch_btn)
                        self.assertEqual(md_uk.individual_btn.cget("text"), "Перейти до вибору відео")
                        self.assertEqual(
                            md_uk.message_lbl.cget("text"),
                            "Ви збираєтесь завантажити контент, що належить каналу OpenSciLab",
                        )
                    finally:
                        md_uk.destroy()
                        app.update()

                # Verify _handle_playlist_loaded does NOT skip mode dialog for channel_root
                set_language("en")
                with patch.object(app, "_prompt_playlist_mode", return_value="cancel") as mock_mode:
                    app._handle_playlist_loaded(ch_root_meta)
                    mock_mode.assert_called_once_with(ch_root_meta)

                # 3) Visual hierarchy: channel tab buttons are taller than Select All / Deselect All
                ch_root_small = parse_metadata(
                    "https://www.youtube.com/@OpenSciLab",
                    {"_type": "playlist", "title": "OpenSciLab - Videos", "uploader": "OpenSciLab", "entries": _entries("s", 3)},
                    playlist_limit=50,
                )
                ch_root_small.playlist_kind = "channel_root"
                ch_root_small.url = "https://www.youtube.com/@OpenSciLab"
                dlg_hier = PlaylistSelectDialog(
                    app,
                    ch_root_small,
                    mode="individual",
                    channel_base_url=ch_root_small.url,
                )
                try:
                    app.update()
                    tab_h = int(dlg_hier.tab_buttons["videos"].cget("height"))
                    sel_h = int(dlg_hier.select_all_btn.cget("height"))
                    desel_h = int(dlg_hier.deselect_all_btn.cget("height"))
                    self.assertGreater(tab_h, sel_h)
                    self.assertGreater(tab_h, desel_h)
                finally:
                    dlg_hier.destroy()
                    app.update()

                # 4a) Localize titles + Show all (Tier 2/3 used -> OFF, disabled, reverted to original)
                set_language("uk")
                meta_all_60 = parse_metadata(
                    ch_tab_meta.url,
                    {"_type": "playlist", "title": "All 60", "uploader": "OpenSciLab", "entries": _entries("t", 60)},
                    playlist_limit=None,
                )

                def _loc_tier2(entry: PlaylistEntry, _lang: str) -> LocalizedMetadataResult:
                    return LocalizedMetadataResult(
                        title=f"Переклад {entry.id}",
                        thumbnail_url=entry.thumbnail_url,
                        tier_used="tier2",
                    )

                dlg_t2 = PlaylistSelectDialog(
                    app,
                    ch_tab_meta,
                    mode="individual",
                    on_load_all=lambda _u: meta_all_60,
                    on_localize_entry=_loc_tier2,
                )
                try:
                    dlg_t2.localize_var.set(True)
                    dlg_t2._on_localize_toggled()
                    deadline = _t.monotonic() + 3.0
                    while _t.monotonic() < deadline and dlg_t2._localize_active:
                        app.update()
                        _t.sleep(0.01)
                    first_key = dlg_t2._entry_key(ch_tab_meta.entries[0])
                    self.assertIn("Переклад t001", dlg_t2.get_displayed_row_title(first_key) or "")
                    self.assertTrue(dlg_t2._tab_used_tier2.get("videos"))

                    dlg_t2.show_all_var.set(True)
                    dlg_t2._on_show_all_toggled()
                    deadline = _t.monotonic() + 3.0
                    while _t.monotonic() < deadline and dlg_t2._loading_active:
                        app.update()
                        _t.sleep(0.01)
                    # Paginated Show all preserves localization toggle ON/enabled and keeps cached titles
                    self.assertTrue(dlg_t2.localize_var.get())
                    self.assertEqual(dlg_t2.localize_switch.cget("state"), "normal")
                    self.assertIn("Переклад t001", dlg_t2.get_displayed_row_title(first_key) or "")
                finally:
                    dlg_t2.destroy()
                    app.update()

                # 4b) Localize titles + Show all (Tier 1 ONLY -> stays ON and enabled)
                def _loc_tier1(entry: PlaylistEntry, _lang: str) -> LocalizedMetadataResult:
                    return LocalizedMetadataResult(
                        title=f"Офіційна назва {entry.id}",
                        thumbnail_url=entry.thumbnail_url,
                        tier_used="tier1",
                    )

                dlg_t1 = PlaylistSelectDialog(
                    app,
                    ch_tab_meta,
                    mode="individual",
                    on_load_all=lambda _u: meta_all_60,
                    on_localize_entry=_loc_tier1,
                )
                try:
                    dlg_t1.localize_var.set(True)
                    dlg_t1._on_localize_toggled()
                    deadline = _t.monotonic() + 3.0
                    while _t.monotonic() < deadline and dlg_t1._localize_active:
                        app.update()
                        _t.sleep(0.01)
                    self.assertFalse(dlg_t1._tab_used_tier2.get("videos", False))

                    dlg_t1.show_all_var.set(True)
                    dlg_t1._on_show_all_toggled()
                    deadline = _t.monotonic() + 3.0
                    while _t.monotonic() < deadline and dlg_t1._loading_active:
                        app.update()
                        _t.sleep(0.01)
                    self.assertTrue(dlg_t1.localize_var.get())
                    self.assertEqual(dlg_t1.localize_switch.cget("state"), "normal")

                    # 5) State handoff after clicking Continue / Next
                    dlg_t1._confirm()
                    self.assertTrue(dlg_t1.localize_titles_enabled)
                finally:
                    if dlg_t1.winfo_exists():
                        dlg_t1.destroy()
                    app.update()

                # Verify _prompt_playlist_selection propagates localize_titles_enabled to media_card
                app.media_card.set_localize_titles_enabled(False)
                self.assertFalse(bool(app.media_card.localize_title_switch.get()))

                def _fake_show(self_dlg) -> str:
                    self_dlg.localize_titles_enabled = True
                    self_dlg.selected_entries = [ch_tab_meta.entries[0]]
                    return "ok"

                with patch.object(PlaylistSelectDialog, "show", _fake_show):
                    chosen = app._prompt_playlist_selection(ch_tab_meta, "individual")
                self.assertEqual(len(chosen), 1)
                self.assertTrue(bool(app.media_card.localize_title_switch.get()))

                # 6) Active 24h cooldown + Tier 1 miss disables toggle & shows relative hint
                set_language("uk")
                record_tier2_rate_limit(state_path=self._state_path, now=datetime.now())
                expected_hint = format_tier2_cooldown_hint(state_path=self._state_path)
                dlg_cd = PlaylistSelectDialog(
                    app,
                    ch_root_small,
                    mode="individual",
                    on_check_tier1_entry=lambda _e, _l: (None, None),
                )
                try:
                    deadline = _t.monotonic() + 2.0
                    while _t.monotonic() < deadline and not dlg_cd._localize_blocked_by_cooldown:
                        app.update()
                        _t.sleep(0.01)
                    self.assertTrue(dlg_cd._localize_blocked_by_cooldown)
                    self.assertFalse(dlg_cd.localize_var.get())
                    self.assertEqual(dlg_cd.localize_switch.cget("state"), "disabled")
                    self.assertEqual(dlg_cd.localize_hint_lbl.cget("text"), expected_hint)
                    self.assertTrue(bool(dlg_cd.localize_hint_lbl.winfo_manager()))
                finally:
                    dlg_cd.destroy()
                    app.update()
            finally:
                set_language(prev_lang)
                try:
                    if not app._closing:
                        app.on_close(force=True)
                except Exception:
                    pass

    def test_channel_select_dialog_title_and_large_list_pagination(self) -> None:
        import time as _t
        from tkinter import ttk

        from yt_sniper.ui.dialogs import PlaylistSelectDialog

        prev_lang = get_language()
        with tempfile.TemporaryDirectory() as td:
            cfg = AppConfig(settings_path=Path(td) / "settings.json")
            cfg.set_language("en")
            app = YTSniperApp(cfg, start_hidden=True)
            try:
                app.update()

                def _entries(prefix: str, n: int) -> list[dict]:
                    return [
                        {"id": f"{prefix}{i:04d}", "title": f"Video {prefix} #{i}", "duration": 120}
                        for i in range(1, n + 1)
                    ]

                ch_root_meta = parse_metadata(
                    "https://www.youtube.com/@OpenSciLab",
                    {"_type": "playlist", "title": "OpenSciLab", "uploader": "OpenSciLab", "entries": _entries("r", 3)},
                    playlist_limit=50,
                )
                ch_root_meta.playlist_kind = "channel_root"
                ch_root_meta.url = "https://www.youtube.com/@OpenSciLab"

                ch_tab_50 = parse_metadata(
                    "https://www.youtube.com/@OpenSciLab/videos",
                    {"_type": "playlist", "title": "OpenSciLab - Videos", "uploader": "OpenSciLab", "entries": _entries("v", 50)},
                    playlist_limit=50,
                )
                ch_tab_1897 = parse_metadata(
                    "https://www.youtube.com/@OpenSciLab/videos",
                    {"_type": "playlist", "title": "OpenSciLab - Videos", "uploader": "OpenSciLab", "entries": _entries("v", 1897)},
                    playlist_limit=None,
                )
                pl_meta = parse_metadata(
                    "https://www.youtube.com/playlist?list=PL1234567890",
                    {"_type": "playlist", "title": "Regular Playlist", "uploader": "Someone", "entries": _entries("p", 3)},
                    playlist_limit=50,
                )
                show_meta = parse_metadata(
                    "https://www.youtube.com/show/VLPL1234567890",
                    {"_type": "playlist", "title": "Show Title", "uploader": "Studio", "entries": _entries("s", 3)},
                    playlist_limit=50,
                )

                # 1) Dialog title: channel vs playlist/show in EN and UK
                for meta_obj, exp_en, exp_uk in (
                    (ch_root_meta, "Select videos from channel", "Оберіть відео з каналу"),
                    (ch_tab_50, "Select videos from channel", "Оберіть відео з каналу"),
                    (pl_meta, "Select Playlist Videos", "Оберіть відео з плейлиста"),
                    (show_meta, "Select Playlist Videos", "Оберіть відео з плейлиста"),
                ):
                    set_language("en")
                    dlg_en = PlaylistSelectDialog(
                        app,
                        meta_obj,
                        mode="individual",
                        channel_base_url=meta_obj.url if meta_obj.playlist_kind == "channel_root" else None,
                    )
                    try:
                        self.assertEqual(dlg_en.title(), exp_en)
                    finally:
                        dlg_en.destroy()
                        app.update()

                    set_language("uk")
                    dlg_uk = PlaylistSelectDialog(
                        app,
                        meta_obj,
                        mode="individual",
                        channel_base_url=meta_obj.url if meta_obj.playlist_kind == "channel_root" else None,
                    )
                    try:
                        self.assertEqual(dlg_uk.title(), exp_uk)
                    finally:
                        dlg_uk.destroy()
                        app.update()

                # 2) Direct load of 1,897 items uses a single ttk.Treeview with 50 rows/page & editable page jump
                set_language("en")
                dlg_direct = PlaylistSelectDialog(app, ch_tab_1897, mode="individual")
                try:
                    app.update()
                    self.assertEqual(dlg_direct.title(), "Select videos from channel")
                    self.assertIsInstance(dlg_direct.tree, ttk.Treeview)
                    self.assertEqual(len(dlg_direct.tree.winfo_children()), 0)
                    self.assertEqual(len(dlg_direct._entry_vars), 1897)
                    self.assertEqual(len(dlg_direct.get_selected_entries()), 1897)
                    self.assertEqual(len(dlg_direct.tree.get_children()), 50)
                    self.assertEqual(dlg_direct.page_nav_bar.winfo_manager(), "grid")
                    self.assertEqual(dlg_direct.page_entry.cget("state"), "normal")
                    self.assertEqual(dlg_direct.page_entry_var.get(), "1")
                    self.assertEqual(dlg_direct.total_pages, 38)
                    self.assertEqual(dlg_direct.current_page, 0)
                    self.assertEqual(dlg_direct.prev_page_btn.cget("state"), "disabled")
                    self.assertEqual(dlg_direct.next_page_btn.cget("state"), "normal")

                    # Verify crisp custom PhotoImage checkbox icons & toggle row #1 (click) / #2 (Space)
                    self.assertIsNot(dlg_direct._img_checked, dlg_direct._img_unchecked)
                    self.assertGreaterEqual(dlg_direct._img_checked.width(), 16)
                    self.assertGreaterEqual(dlg_direct._img_unchecked.width(), 16)
                    self.assertEqual(dlg_direct._img_checked.width(), dlg_direct._img_checked.height())

                    iid_0 = dlg_direct._key_to_iid[dlg_direct._entry_key(ch_tab_1897.entries[0])]
                    self.assertEqual(dlg_direct.tree.item(iid_0, "image"), (str(dlg_direct._img_checked),))
                    dlg_direct._toggle_entry_by_iid(iid_0)
                    self.assertEqual(dlg_direct.tree.item(iid_0, "image"), (str(dlg_direct._img_unchecked),))
                    self.assertEqual(len(dlg_direct.get_selected_entries()), 1896)

                    iid_1 = dlg_direct._key_to_iid[dlg_direct._entry_key(ch_tab_1897.entries[1])]
                    dlg_direct.tree.focus(iid_1)
                    dlg_direct.tree.selection_set(iid_1)
                    dlg_direct._on_tree_space()
                    self.assertEqual(dlg_direct.tree.item(iid_1, "image"), (str(dlg_direct._img_unchecked),))
                    self.assertEqual(len(dlg_direct.get_selected_entries()), 1895)

                    # Navigate via next_page()
                    dlg_direct.next_page()
                    app.update()
                    self.assertEqual(dlg_direct.current_page, 1)
                    self.assertEqual(dlg_direct.page_entry_var.get(), "2")
                    self.assertEqual(len(dlg_direct.tree.get_children()), 50)
                    self.assertEqual(dlg_direct.prev_page_btn.cget("state"), "normal")
                    key_51 = dlg_direct._entry_key(ch_tab_1897.entries[50])
                    self.assertTrue((dlg_direct.get_displayed_row_title(key_51) or "").startswith("51. "))

                    # Jump to valid page 12 via editable page_entry commit (preserves selections & moves focus)
                    dlg_direct.page_entry_var.set("12")
                    with patch.object(dlg_direct.tree, "focus_set") as mock_focus:
                        dlg_direct._on_page_entry_commit()
                        mock_focus.assert_called()
                    app.update()
                    self.assertEqual(dlg_direct.current_page, 11)
                    self.assertEqual(dlg_direct.page_entry_var.get(), "12")
                    self.assertEqual(len(dlg_direct.get_selected_entries()), 1895)

                    # Clamp out-of-range page numbers: 0 -> 1, -5 -> 1, 999 -> 38
                    dlg_direct.page_entry_var.set("0")
                    dlg_direct._on_page_entry_commit()
                    self.assertEqual(dlg_direct.current_page, 0)
                    self.assertEqual(dlg_direct.page_entry_var.get(), "1")
                    dlg_direct.page_entry_var.set("-5")
                    dlg_direct._on_page_entry_commit()
                    self.assertEqual(dlg_direct.current_page, 0)
                    self.assertEqual(dlg_direct.page_entry_var.get(), "1")
                    dlg_direct.page_entry_var.set("999")
                    dlg_direct._on_page_entry_commit()
                    self.assertEqual(dlg_direct.current_page, 37)
                    self.assertEqual(dlg_direct.page_entry_var.get(), "38")
                    self.assertEqual(len(dlg_direct.tree.get_children()), 47)
                    self.assertEqual(dlg_direct.next_page_btn.cget("state"), "disabled")
                    key_1897 = dlg_direct._entry_key(ch_tab_1897.entries[1896])
                    self.assertTrue((dlg_direct.get_displayed_row_title(key_1897) or "").startswith("1897. "))

                    # Revert non-numeric & empty input without changing page
                    dlg_direct.page_entry_var.set("abc")
                    dlg_direct._on_page_entry_commit()
                    self.assertEqual(dlg_direct.current_page, 37)
                    self.assertEqual(dlg_direct.page_entry_var.get(), "38")
                    dlg_direct.page_entry_var.set("")
                    dlg_direct._on_page_entry_commit()
                    self.assertEqual(dlg_direct.current_page, 37)
                    self.assertEqual(dlg_direct.page_entry_var.get(), "38")

                    # FocusOut reverts edit without switching page
                    dlg_direct.page_entry_var.set("25")
                    dlg_direct._on_page_entry_focus_out()
                    self.assertEqual(dlg_direct.current_page, 37)
                    self.assertEqual(dlg_direct.page_entry_var.get(), "38")

                    # Escape on focused page_entry reverts text without closing dialog
                    dlg_direct.page_entry_var.set("10")
                    with patch.object(dlg_direct, "focus_get", return_value=dlg_direct.page_entry._entry):
                        res = dlg_direct._on_dialog_escape()
                    self.assertEqual(res, "break")
                    self.assertTrue(dlg_direct.winfo_exists())
                    self.assertEqual(dlg_direct.current_page, 37)
                    self.assertEqual(dlg_direct.page_entry_var.get(), "38")

                    # Uncheck #1897, navigate back to page 0, verify selection persists across pages
                    iid_1897 = dlg_direct._key_to_iid[key_1897]
                    dlg_direct._toggle_entry_by_iid(iid_1897)
                    dlg_direct.go_to_page(0)
                    app.update()
                    chosen = dlg_direct.get_selected_entries()
                    self.assertEqual(len(chosen), 1894)
                    chosen_ids = {e.id for e in chosen}
                    self.assertNotIn("v0001", chosen_ids)
                    self.assertNotIn("v0002", chosen_ids)
                    self.assertIn("v0003", chosen_ids)
                    self.assertNotIn("v1897", chosen_ids)

                    # Bulk select/deselect affect all 1,897 entries and sync visible checkmarks
                    dlg_direct.deselect_all()
                    self.assertEqual(len(dlg_direct.get_selected_entries()), 0)
                    self.assertEqual(dlg_direct.tree.item("row_0", "image"), (str(dlg_direct._img_unchecked),))
                    dlg_direct.select_all()
                    self.assertEqual(len(dlg_direct.get_selected_entries()), 1897)
                    self.assertEqual(dlg_direct.tree.item("row_0", "image"), (str(dlg_direct._img_checked),))
                finally:
                    t0 = _t.monotonic()
                    dlg_direct.destroy()
                    app.update()
                    self.assertLess(_t.monotonic() - t0, 2.0)

                # 3) "Show all" transition from 50 -> 1,897 keeps single Treeview with 50 rows & enables page_entry
                dlg_show_all = PlaylistSelectDialog(
                    app,
                    ch_tab_50,
                    mode="individual",
                    on_load_all=lambda _u: ch_tab_1897,
                )
                try:
                    self.assertEqual(dlg_show_all.page_nav_bar.winfo_manager(), "")
                    self.assertEqual(dlg_show_all.page_entry.cget("state"), "disabled")
                    dlg_show_all.show_all_var.set(True)
                    dlg_show_all._on_show_all_toggled()
                    deadline = _t.monotonic() + 3.0
                    while _t.monotonic() < deadline and dlg_show_all._loading_active:
                        app.update()
                        _t.sleep(0.01)
                    self.assertEqual(len(dlg_show_all._entry_vars), 1897)
                    self.assertEqual(len(dlg_show_all.tree.get_children()), 50)
                    self.assertEqual(dlg_show_all.page_nav_bar.winfo_manager(), "grid")
                    self.assertEqual(dlg_show_all.page_entry.cget("state"), "normal")
                    self.assertEqual(dlg_show_all.total_pages, 38)
                    self.assertEqual(len(dlg_show_all.get_selected_entries()), 1897)
                finally:
                    t0 = _t.monotonic()
                    dlg_show_all.destroy()
                    app.update()
                    self.assertLess(_t.monotonic() - t0, 2.0)
            finally:
                set_language(prev_lang)
                try:
                    if not app._closing:
                        app.on_close(force=True)
                except Exception:
                    pass

    def test_keyboard_navigation_focus_rings_and_global_hotkeys(self) -> None:
        from types import SimpleNamespace
        import customtkinter as ctk
        from yt_sniper.ui.dialogs import PlaylistModeDialog, PlaylistSelectDialog
        from yt_sniper.ui.keyboard import focus_target

        prev_lang = get_language()
        with tempfile.TemporaryDirectory() as td:
            cfg = AppConfig(settings_path=Path(td) / "settings.json")
            cfg.set_language("en")
            app = YTSniperApp(cfg, start_hidden=True)
            try:
                app.update()

                # 1) Focus rings: highlight on <FocusIn>, restore on <FocusOut>, zero geometry jump
                def _fire_bind(widget, seq: str) -> None:
                    cmd = tk.Misc.bind(widget, seq)
                    if not cmd:
                        return
                    for m in re.finditer(r"\[(\S+)([^\]]*)\]", cmd):
                        widget.tk.call(m.group(1), *(["0"] * m.group(2).count("%")))

                for w in (
                    app.url_bar.entry,
                    app.url_bar.fetch_btn,
                    app.url_bar.paste_btn,
                    app.url_bar.auto_switch,
                ):
                    tgt = focus_target(w)
                    w1, h1 = w.winfo_reqwidth(), w.winfo_reqheight()
                    orig_bc = w.cget("border_color")
                    orig_bw = w.cget("border_width")
                    _fire_bind(tgt, "<FocusIn>")
                    app.update_idletasks()
                    self.assertEqual(str(w.cget("border_color")).lower(), "#ffffff")
                    if isinstance(w, (ctk.CTkButton, ctk.CTkEntry)):
                        self.assertEqual(int(w.cget("border_width")), 2)
                    self.assertEqual((w.winfo_reqwidth(), w.winfo_reqheight()), (w1, h1))
                    _fire_bind(tgt, "<FocusOut>")
                    app.update_idletasks()
                    self.assertEqual(w.cget("border_color"), orig_bc)
                    self.assertEqual(w.cget("border_width"), orig_bw)

                # FocusOut does NOT clobber active validation error border on url_bar.entry
                entry_tgt = focus_target(app.url_bar.entry)
                _fire_bind(entry_tgt, "<FocusIn>")
                app.url_bar._show_validation_error("url.invalid_input")
                _fire_bind(entry_tgt, "<FocusOut>")
                self.assertEqual(str(app.url_bar.entry.cget("border_color")).lower(), THEME["error"].lower())
                app.url_bar._clear_validation_error()

                # LanguageDropdownButton (lang_menu) focus ring highlights solid white border with zero geometry jump
                lm = app.top_bar.lang_menu
                lm_tgt = focus_target(lm)
                lm_w1, lm_h1 = lm.winfo_reqwidth(), lm.winfo_reqheight()
                _fire_bind(lm_tgt, "<FocusIn>")
                app.update_idletasks()
                self.assertEqual(str(lm.cget("border_color")).lower(), "#ffffff")
                self.assertEqual((lm.winfo_reqwidth(), lm.winfo_reqheight()), (lm_w1, lm_h1))
                _fire_bind(lm_tgt, "<FocusOut>")
                app.update_idletasks()
                self.assertEqual(str(lm.cget("border_color")).lower(), THEME["border"].lower())

                # 2) Real <Key-Tab> / <Shift-Key-Tab> event dispatch cycles cleanly through ALL visible enabled controls
                expected_chain = [
                    app.top_bar.theme_btn,
                    app.top_bar.lang_menu,
                    app.top_bar.tools_btn,
                    app.top_bar.console_btn,
                    app.url_bar.entry,
                    app.url_bar.fetch_btn,
                    app.url_bar.paste_btn,
                    app.url_bar.auto_switch,
                    app.media_card.mkv_switch,
                    app.media_card.localize_title_switch,
                    app.media_card.sponsorblock_switch,
                    app.queue_panel.change_folder_btn,
                    app.queue_panel.open_folder_btn,
                    app.queue_panel.clear_menu_btn,
                ]
                expected_targets = [focus_target(w) for w in expected_chain]

                # Test with real Tk event dispatch (blocks <<NextWindow>> / <<PrevWindow>> hijack)
                expected_targets[0].focus_force()
                app.update()
                visited_forward = []
                for _ in range(len(expected_targets)):
                    cur_f = app.focus_get()
                    self.assertIsNotNone(cur_f)
                    cur_f.event_generate("<Key-Tab>")
                    app.update()
                    visited_forward.append(app.focus_get())
                self.assertEqual(visited_forward, expected_targets[1:] + [expected_targets[0]])

                visited_backward = []
                for _ in range(len(expected_targets)):
                    cur_f = app.focus_get()
                    self.assertIsNotNone(cur_f)
                    cur_f.event_generate("<Shift-Key-Tab>")
                    app.update()
                    visited_backward.append(app.focus_get())
                self.assertEqual(visited_backward, list(reversed(expected_targets)))

                # Verify disabled/hidden widgets are never visited
                self.assertNotIn(focus_target(app.media_card.download_btn), visited_forward)
                self.assertNotIn(focus_target(app.media_card.reset_btn), visited_forward)
                self.assertNotIn(focus_target(app.queue_panel.cancel_btn), visited_forward)

                # 2b) Arrow keys navigate controls outside text entries, stay in Entry, and respect open dropdowns
                focus_target(app.top_bar.lang_menu).focus_force()
                app.update()
                app.focus_get().event_generate("<Right>")
                app.update()
                self.assertIs(app.focus_get(), focus_target(app.top_bar.tools_btn))
                app.focus_get().event_generate("<Down>")
                app.update()
                self.assertIs(app.focus_get(), focus_target(app.top_bar.console_btn))
                app.focus_get().event_generate("<Up>")
                app.update()
                self.assertIs(app.focus_get(), focus_target(app.top_bar.tools_btn))
                app.focus_get().event_generate("<Left>")
                app.update()
                self.assertIs(app.focus_get(), focus_target(app.top_bar.lang_menu))

                # Inside URL CTkEntry, Left/Right move text cursor while Up/Down escape focus
                app.url_bar.entry.delete(0, "end")
                app.url_bar.entry.insert(0, "abc")
                focus_target(app.url_bar.entry).focus_force()
                app.url_bar.entry.icursor(2)
                app.update()
                app.focus_get().event_generate("<Left>")
                app.update()
                self.assertIs(app.focus_get(), focus_target(app.url_bar.entry))
                self.assertEqual(app.url_bar.entry.index("insert"), 1)
                app.focus_get().event_generate("<Right>")
                app.update()
                self.assertIs(app.focus_get(), focus_target(app.url_bar.entry))
                self.assertEqual(app.url_bar.entry.index("insert"), 2)
                app.focus_get().event_generate("<Up>")
                app.update()
                self.assertIs(app.focus_get(), focus_target(app.top_bar.console_btn))
                focus_target(app.url_bar.entry).focus_force()
                app.update()
                app.focus_get().event_generate("<Down>")
                app.update()
                self.assertIs(app.focus_get(), focus_target(app.url_bar.fetch_btn))
                app.url_bar.entry.delete(0, "end")

                # When a dropdown is open, arrow keys do NOT jump focus between main-window controls
                focus_target(app.top_bar.tools_btn).focus_force()
                app.update()
                with patch.object(app, "_has_open_dropdown", return_value=True):
                    app.focus_get().event_generate("<Down>")
                    app.update()
                self.assertIs(app.focus_get(), focus_target(app.top_bar.tools_btn))

                # 3) PlaylistSelectDialog keyboard controls: Up/Down, Space, Enter, Escape, Tab, focus restore
                ch_entries = [
                    {"id": f"k{i:03d}", "title": f"Item {i}", "duration": 90}
                    for i in range(1, 61)
                ]
                ch_meta = parse_metadata(
                    "https://www.youtube.com/@OpenSciLab/videos",
                    {"_type": "playlist", "title": "OpenSciLab - Videos", "uploader": "OpenSciLab", "entries": ch_entries},
                    playlist_limit=None,
                )
                dlg = PlaylistSelectDialog(app, ch_meta, mode="individual")
                try:
                    dlg._center_over_master()
                    tk.Toplevel.deiconify(dlg)
                    app.update()
                    # Treeview container lights up solid white (#FFFFFF, border_width=2) on FocusIn
                    lc_w1, lc_h1 = dlg.list_container.winfo_reqwidth(), dlg.list_container.winfo_reqheight()
                    _fire_bind(dlg.tree, "<FocusIn>")
                    app.update_idletasks()
                    self.assertEqual(str(dlg.list_container.cget("border_color")).lower(), "#ffffff")
                    self.assertEqual(int(dlg.list_container.cget("border_width")), 2)
                    self.assertEqual((dlg.list_container.winfo_reqwidth(), dlg.list_container.winfo_reqheight()), (lc_w1, lc_h1))
                    _fire_bind(dlg.tree, "<FocusOut>")
                    app.update_idletasks()
                    self.assertEqual(str(dlg.list_container.cget("border_color")).lower(), THEME["border"].lower())
                    self.assertEqual(int(dlg.list_container.cget("border_width")), 1)

                    self.assertEqual(dlg.tree.focus(), "row_0")
                    dlg.tree.focus_force()
                    app.update()
                    dlg.tree.event_generate("<Down>")
                    app.update()
                    self.assertEqual(dlg.tree.focus(), "row_1")
                    dlg.tree.event_generate("<Up>")
                    app.update()
                    self.assertEqual(dlg.tree.focus(), "row_0")
                    # Left/Right escape Treeview to adjacent controls
                    dlg.tree.event_generate("<Left>")
                    app.update()
                    self.assertIs(dlg.focus_get(), focus_target(dlg.localize_switch))
                    # Arrow navigation works across top utility controls & bottom Cancel/Next
                    dlg.focus_get().event_generate("<Up>")
                    app.update()
                    self.assertIs(dlg.focus_get(), focus_target(dlg.deselect_all_btn))
                    dlg.focus_get().event_generate("<Left>")
                    app.update()
                    self.assertIs(dlg.focus_get(), focus_target(dlg.select_all_btn))
                    focus_target(dlg.cancel_btn).focus_force()
                    app.update()
                    dlg.focus_get().event_generate("<Right>")
                    app.update()
                    self.assertIs(dlg.focus_get(), focus_target(dlg.continue_btn))

                    # Return focus to tree and test Space toggle + key-repeat guard + FocusOut reset
                    dlg.tree.focus_force()
                    app.update()
                    dlg._on_tree_space()
                    dlg._on_tree_space()  # repeated KeyPress before KeyRelease must be ignored
                    dlg._on_tree_space()
                    self.assertEqual(dlg.tree.item("row_0", "image"), (str(dlg._img_unchecked),))
                    self.assertEqual(len(dlg.get_selected_entries()), 59)
                    self.assertIn("59 / 60", dlg.selected_count_lbl.cget("text"))
                    dlg._on_tree_space_release()
                    dlg._on_tree_space()
                    self.assertEqual(dlg.tree.item("row_0", "image"), (str(dlg._img_checked),))
                    self.assertEqual(len(dlg.get_selected_entries()), 60)
                    # FocusOut resets _space_held so guard never gets stuck
                    self.assertTrue(dlg._space_held)
                    dlg._on_tree_focus_out()
                    self.assertFalse(dlg._space_held)

                    # Ctrl+A (EN) and Ctrl+Ф (UK) with NumLock (0x8) set toggle Select All / Deselect All
                    with patch.object(dlg, "focus_get", return_value=dlg.tree):
                        self.assertEqual(
                            dlg._on_dialog_ctrl_key(SimpleNamespace(state=0xC, keycode=65, keysym="a")),
                            "break",
                        )
                    self.assertEqual(len(dlg.get_selected_entries()), 0)
                    self.assertEqual(dlg.tree.item("row_0", "image"), (str(dlg._img_unchecked),))
                    with patch.object(dlg, "focus_get", return_value=dlg.tree):
                        self.assertEqual(
                            dlg._on_dialog_ctrl_key(SimpleNamespace(state=0xC, keycode=65, keysym="Cyrillic_ef")),
                            "break",
                        )
                    self.assertEqual(len(dlg.get_selected_entries()), 60)
                    self.assertEqual(dlg.tree.item("row_0", "image"), (str(dlg._img_checked),))
                    # Also match Cyrillic_ef keysym even if keycode is 0
                    with patch.object(dlg, "focus_get", return_value=dlg.tree):
                        self.assertEqual(
                            dlg._on_dialog_ctrl_key(SimpleNamespace(state=0xC, keycode=0, keysym="Cyrillic_ef")),
                            "break",
                        )
                    self.assertEqual(len(dlg.get_selected_entries()), 0)
                    with patch.object(dlg, "focus_get", return_value=dlg.tree):
                        self.assertEqual(dlg._on_dialog_ctrl_a(), "break")
                    self.assertEqual(len(dlg.get_selected_entries()), 60)
                    # Inside page_entry, both Ctrl+A and Ctrl+Ф select text without toggling video list
                    dlg.page_entry_var.set("12")
                    with patch.object(dlg, "focus_get", return_value=dlg.page_entry._entry):
                        self.assertEqual(
                            dlg._on_dialog_ctrl_key(SimpleNamespace(state=0xC, keycode=65, keysym="a")),
                            "break",
                        )
                        self.assertEqual(dlg.page_entry._entry.selection_get(), "12")
                        dlg.page_entry._entry.selection_clear()
                        self.assertEqual(
                            dlg._on_dialog_ctrl_key(SimpleNamespace(state=0xC, keycode=65, keysym="Cyrillic_ef")),
                            "break",
                        )
                        self.assertEqual(dlg.page_entry._entry.selection_get(), "12")
                    self.assertEqual(len(dlg.get_selected_entries()), 60)
                    dlg.page_entry_var.set("1")

                    # Keyboard-only focus ring: mouse click suppresses white border, keyboard restores it
                    dlg._on_tree_focus_out()
                    dlg._on_tree_click(SimpleNamespace(y=10))
                    dlg._on_tree_focus_in()
                    self.assertEqual(str(dlg.list_container.cget("border_color")).lower(), THEME["border"].lower())
                    self.assertEqual(int(dlg.list_container.cget("border_width")), 1)
                    dlg._on_tree_arrow(1)
                    self.assertEqual(str(dlg.list_container.cget("border_color")).lower(), "#ffffff")
                    self.assertEqual(int(dlg.list_container.cget("border_width")), 2)
                    # Restore row_0 selected for downstream assertions
                    if not dlg._entry_vars[0][1].get():
                        dlg._toggle_entry_by_iid("row_0")
                    dlg._on_tree_space_release()
                    dlg._toggle_entry_by_iid("row_0")
                    self.assertEqual(len(dlg.get_selected_entries()), 59)

                    # Enter inside page_entry jumps page without confirming
                    dlg.page_entry_var.set("2")
                    with patch.object(dlg, "focus_get", return_value=dlg.page_entry._entry):
                        dlg._on_dialog_return()
                    self.assertEqual(dlg.current_page, 1)
                    self.assertTrue(dlg.winfo_exists())

                    # Up/Down inside page_entry escape page_entry; Left/Right keep focus inside
                    focus_target(dlg.page_entry).focus_force()
                    app.update()
                    dlg.focus_get().event_generate("<Left>")
                    app.update()
                    self.assertIs(dlg.focus_get(), focus_target(dlg.page_entry))
                    dlg.focus_get().event_generate("<Down>")
                    app.update()
                    self.assertIs(dlg.focus_get(), focus_target(dlg.cancel_btn))

                    # Escape inside page_entry cancels edit only without closing dialog
                    dlg.page_entry_var.set("1")
                    with patch.object(dlg, "focus_get", return_value=dlg.page_entry._entry):
                        dlg._on_dialog_escape()
                    self.assertEqual(dlg.page_entry_var.get(), "2")
                    self.assertEqual(dlg.current_page, 1)
                    self.assertTrue(dlg.winfo_exists())

                    # Tab skips disabled next_page_btn on last page
                    with patch.object(dlg, "focus_get", return_value=focus_target(dlg.page_entry)):
                        nxt_dlg = dlg._step_focus(1)
                    self.assertIsNot(nxt_dlg, focus_target(dlg.next_page_btn))
                    self.assertIs(nxt_dlg, focus_target(dlg.cancel_btn))

                    # Enter on tree confirms dialog
                    with patch.object(dlg, "focus_get", return_value=dlg.tree):
                        dlg._on_dialog_return()
                    self.assertEqual(dlg.result, "ok")
                    self.assertEqual(len(dlg.selected_entries), 59)
                finally:
                    if dlg.winfo_exists():
                        dlg.destroy()
                    app.update()

                # 3b) PlaylistModeDialog arrow navigation & white focus ring
                pmd = PlaylistModeDialog(app, ch_meta)
                try:
                    pmd._center_over_master()
                    tk.Toplevel.deiconify(pmd)
                    app.update()
                    focus_target(pmd.cancel_btn).focus_force()
                    app.update()
                    _fire_bind(focus_target(pmd.cancel_btn), "<FocusIn>")
                    self.assertEqual(str(pmd.cancel_btn.cget("border_color")).lower(), "#ffffff")
                    self.assertEqual(int(pmd.cancel_btn.cget("border_width")), 2)
                    pmd.focus_get().event_generate("<Right>")
                    app.update()
                    self.assertIs(pmd.focus_get(), focus_target(pmd.individual_btn))
                    pmd.focus_get().event_generate("<Left>")
                    app.update()
                    self.assertIs(pmd.focus_get(), focus_target(pmd.cancel_btn))
                finally:
                    if pmd.winfo_exists():
                        pmd.destroy()
                    app.update()

                # Escape outside page_entry closes dialog and calls restore_focus
                dlg_esc = PlaylistSelectDialog(app, ch_meta, mode="individual")
                try:
                    app.update()
                    with patch("yt_sniper.ui.dialogs.restore_focus") as mock_restore, \
                         patch.object(dlg_esc, "focus_get", return_value=dlg_esc.tree):
                        dlg_esc._on_dialog_escape()
                        self.assertEqual(dlg_esc.result, "cancel")
                        mock_restore.assert_called()
                finally:
                    if dlg_esc.winfo_exists():
                        dlg_esc.destroy()
                    app.update()

                # 4) Global hotkeys, tooltips & modal safety
                self.assertEqual(app.url_bar._fetch_tooltip._text, "Enter")
                self.assertEqual(app.url_bar._paste_tooltip._text, "Ctrl+Shift+V")
                self.assertEqual(app.media_card._download_tooltip._text, "Ctrl+Enter")

                with patch.object(app.url_bar, "fetch") as mock_fetch, \
                     patch.object(app.url_bar, "paste_and_fetch") as mock_paste_fetch:
                    # Plain Enter inside URL bar still triggers Fetch; Ctrl+Enter does not
                    self.assertEqual(app.url_bar._on_entry_return(SimpleNamespace(state=0)), "break")
                    mock_fetch.assert_called_once()
                    mock_fetch.reset_mock()
                    self.assertIsNone(app.url_bar._on_entry_return(SimpleNamespace(state=0x4)))
                    mock_fetch.assert_not_called()

                    # Ctrl+Enter is a no-op when no metadata is loaded / Download button is disabled
                    app.media_card.meta = None
                    app.media_card.download_btn.configure(state="disabled")
                    with patch.object(app.media_card.download_btn, "invoke") as mock_dl_noop:
                        app._on_hotkey_ctrl_enter()
                        mock_dl_noop.assert_not_called()
                        mock_fetch.assert_not_called()

                    # Ctrl+Enter downloads regardless of focus when metadata is ready & button is enabled
                    sample_meta = VideoMetadata(
                        url="https://youtu.be/abc12345678",
                        title="Sample Video",
                        channel="Lab",
                        duration_seconds=60,
                        duration_text="01:00",
                        thumbnail_url=None,
                        video_options=[VideoFormatOption("1080p", 1080, 30, "137", "137")],
                        audio_options=[AudioTrackOption("English", "en", "en", "140", "140")],
                        has_separate_audio=True,
                        subtitles=[],
                    )
                    app.media_card.meta = sample_meta
                    app.media_card.download_btn.configure(state="normal")
                    with patch.object(app, "focus_get", return_value=focus_target(app.media_card.download_btn)), \
                         patch.object(app.media_card.download_btn, "invoke") as mock_dl:
                        app._on_hotkey_ctrl_enter()
                        mock_dl.assert_called_once()
                        mock_fetch.assert_not_called()

                    with patch.object(app, "focus_get", return_value=focus_target(app.url_bar.entry)), \
                         patch.object(app.media_card.download_btn, "invoke") as mock_dl:
                        app._on_hotkey_ctrl_enter()
                        mock_dl.assert_called_once()
                        mock_fetch.assert_not_called()

                    # Ctrl+Shift+V (EN) / Ctrl+Shift+М (UK) with NumLock (0x8) set call paste_and_fetch
                    app._on_global_ctrl_key(SimpleNamespace(state=0x5, keycode=86, keysym="V"))
                    self.assertEqual(mock_paste_fetch.call_count, 1)
                    app._on_global_ctrl_key(SimpleNamespace(state=0xD, keycode=86, keysym="Cyrillic_EM"))
                    self.assertEqual(mock_paste_fetch.call_count, 2)
                    res_ev = app.url_bar._on_entry_ctrl_key(SimpleNamespace(state=0xD, keycode=86, keysym="Cyrillic_EM"))
                    self.assertEqual(res_ev, "break")
                    self.assertEqual(mock_paste_fetch.call_count, 3)

                    # Ctrl+L (EN) / Ctrl+Д (UK) with NumLock (0x8) set opens, reuses, and closes Log window
                    app._on_global_ctrl_key(SimpleNamespace(state=0xC, keycode=76, keysym="Cyrillic_de"))
                    cwin1 = app._console_window
                    self.assertIsNotNone(cwin1)
                    self.assertTrue(cwin1.winfo_exists())
                    with patch.object(app, "focus_get", return_value=focus_target(app.url_bar.entry)):
                        app._on_global_ctrl_key(SimpleNamespace(state=0xC, keycode=76, keysym="l"))
                    self.assertIs(app._console_window, cwin1)
                    with patch.object(app, "focus_get", return_value=focus_target(cwin1.textbox)):
                        app._on_global_ctrl_key(SimpleNamespace(state=0xC, keycode=76, keysym="Cyrillic_de"))
                    self.assertIsNone(app._console_window)
                    app.update()

                    # Ctrl+T (EN) / Ctrl+Е (UK) with NumLock (0x8) set opens, reuses, and closes Tools dialog
                    app._on_global_ctrl_key(SimpleNamespace(state=0xC, keycode=84, keysym="Cyrillic_ie"))
                    tdlg1 = app._tools_dialog
                    self.assertIsNotNone(tdlg1)
                    self.assertTrue(tdlg1.winfo_exists())
                    with patch.object(app, "focus_get", return_value=focus_target(app.url_bar.entry)):
                        app._on_global_ctrl_key(SimpleNamespace(state=0xC, keycode=84, keysym="t"))
                    self.assertIs(app._tools_dialog, tdlg1)
                    with patch.object(app, "focus_get", return_value=focus_target(tdlg1.close_btn)):
                        app._on_global_ctrl_key(SimpleNamespace(state=0xC, keycode=84, keysym="Cyrillic_ie"))
                    self.assertIsNone(app._tools_dialog)
                    app.update()

                    # AltGr/Alt combinations are ignored
                    from yt_sniper.ui.keyboard import ALT_STATE_MASK
                    self.assertIsNone(
                        app._on_global_ctrl_key(SimpleNamespace(state=ALT_STATE_MASK | 0x4, keycode=76, keysym="l"))
                    )
                    self.assertIsNone(app._console_window)

                    # Modal safety: Ctrl+Enter, Ctrl+Shift+V, Ctrl+T blocked behind an open modal
                    mock_fetch.reset_mock()
                    mock_paste_fetch.reset_mock()
                    modal = PlaylistModeDialog(app, ch_meta)
                    try:
                        app.update()
                        self.assertTrue(app._has_active_modal())
                        with patch.object(app.media_card.download_btn, "invoke") as mock_dl_modal:
                            app._on_hotkey_ctrl_enter()
                            app._on_hotkey_ctrl_shift_v()
                            app._on_hotkey_ctrl_t()
                            mock_dl_modal.assert_not_called()
                        mock_fetch.assert_not_called()
                        mock_paste_fetch.assert_not_called()
                        self.assertIsNone(app._tools_dialog)
                    finally:
                        modal.destroy()
                        app.update()
            finally:
                set_language(prev_lang)
                try:
                    if not app._closing:
                        app.on_close(force=True)
                except Exception:
                    pass

    def test_tier1_title_localization_prefetch_single_playlist_channel_and_cancel(self) -> None:
        from datetime import datetime
        import threading
        import time as _t

        from yt_sniper.title_localizer import (
            LocalizedMetadataResult,
            Tier1CacheStatus,
            Tier1PrefetchCache,
            record_tier2_rate_limit,
        )
        from yt_sniper.ui.dialogs import PlaylistModeDialog, PlaylistSelectDialog

        # 1) All 9 locales define dialog.playlist_mode.btn_searching
        locales_dir = get_locales_dir()
        for code, _label in SUPPORTED_LANGUAGES:
            data = json.loads((locales_dir / f"{code}.json").read_text(encoding="utf-8"))
            self.assertTrue(
                str(data.get("dialog.playlist_mode.btn_searching", "")).strip(),
                f"Missing dialog.playlist_mode.btn_searching in {code}",
            )
        self.assertEqual(
            json.loads((locales_dir / "en.json").read_text(encoding="utf-8"))["dialog.playlist_mode.btn_searching"],
            "Searching...",
        )
        self.assertEqual(
            json.loads((locales_dir / "uk.json").read_text(encoding="utf-8"))["dialog.playlist_mode.btn_searching"],
            "Шукаємо...",
        )

        # 2) Tier1PrefetchCache: 3-state semantics, in-flight deduplication, 50-item batch cap
        cache = Tier1PrefetchCache()
        self.assertEqual(cache.get_status("https://youtu.be/abc12345", "uk"), Tier1CacheStatus.NOT_FETCHED)

        dedup_started = threading.Event()
        dedup_release = threading.Event()
        dedup_calls = 0
        dedup_lock = threading.Lock()

        def _dedup_fetcher(url: str, lang: str, _orig: str) -> tuple[str | None, str | None]:
            nonlocal dedup_calls
            with dedup_lock:
                dedup_calls += 1
            dedup_started.set()
            dedup_release.wait(timeout=2.0)
            return ("Офіційна назва", "https://i.ytimg.com/vi/abc12345/uk.jpg")

        results: list = []

        def _caller() -> None:
            results.append(
                cache.get_or_fetch(
                    "https://youtu.be/abc12345",
                    "uk",
                    "Official Title",
                    fetcher=_dedup_fetcher,
                )
            )

        t1 = threading.Thread(target=_caller)
        t2 = threading.Thread(target=_caller)
        t1.start()
        self.assertTrue(dedup_started.wait(timeout=1.0))
        self.assertTrue(cache.is_inflight("https://www.youtube.com/watch?v=abc12345", "uk"))
        t2.start()
        _t.sleep(0.05)
        dedup_release.set()
        t1.join(timeout=2.0)
        t2.join(timeout=2.0)
        self.assertEqual(dedup_calls, 1)
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0].status, Tier1CacheStatus.HIT)
        self.assertEqual(results[1].status, Tier1CacheStatus.HIT)
        self.assertEqual(
            cache.get_status("https://www.youtube.com/watch?v=abc12345", "uk"),
            Tier1CacheStatus.HIT,
        )

        # Batch prefetch capped strictly at entries[:50]; items 51+ stay NOT_FETCHED
        batch_cache = Tier1PrefetchCache()
        batch_items = [(f"https://youtu.be/vid{i:03d}xyz", f"Video {i} Title") for i in range(1, 61)]
        seen_batch_urls: list[str] = []
        seen_lock = threading.Lock()

        def _batch_fetcher(url: str, _lang: str, _orig: str) -> tuple[str | None, str | None]:
            with seen_lock:
                seen_batch_urls.append(url)
            if url.endswith("001xyz") or url.endswith("050xyz"):
                return (f"Локалізоване {url[-9:]}", None)
            return (None, None)

        done_count = batch_cache.prefetch_batch(
            batch_items,
            "uk",
            max_items=50,
            max_workers=6,
            fetcher=_batch_fetcher,
        )
        self.assertEqual(done_count, 50)
        self.assertEqual(len(seen_batch_urls), 50)
        self.assertEqual(batch_cache.get_status(batch_items[0][0], "uk"), Tier1CacheStatus.HIT)
        self.assertEqual(batch_cache.get_status(batch_items[1][0], "uk"), Tier1CacheStatus.MISS)
        self.assertEqual(batch_cache.get_status(batch_items[49][0], "uk"), Tier1CacheStatus.HIT)
        for idx in range(50, 60):
            self.assertEqual(
                batch_cache.get_status(batch_items[idx][0], "uk"),
                Tier1CacheStatus.NOT_FETCHED,
            )

        # 3) Single-video prefetch (HIT, MISS, in-flight reuse) + dialogs
        prev_lang = get_language()
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            cfg = AppConfig(settings_path=tmp_path / "settings.json")
            cfg.set_language("uk")
            app = YTSniperApp(cfg, start_hidden=True)
            try:
                app.update()
                mc = app.media_card

                # 3a) Single-video HIT prefetch -> instant display on toggle ON with zero extra Tier 1 call
                t1_hit_calls = 0
                t1_hit_done = threading.Event()
                hit_meta = VideoMetadata(
                    url="https://youtu.be/hitvid0123",
                    title="Deep Space Secrets Explained",
                    channel="AstroLab",
                    duration_seconds=180,
                    duration_text="3:00",
                    thumbnail_url="https://i.ytimg.com/vi/hitvid0123/orig.jpg",
                    video_options=[VideoFormatOption("1080p", 1080, 30, "137", "137")],
                    audio_options=[AudioTrackOption("EN", "en", "Original", "140", "140")],
                    has_separate_audio=True,
                    original_title="Deep Space Secrets Explained",
                    original_thumbnail_url="https://i.ytimg.com/vi/hitvid0123/orig.jpg",
                )

                def _hit_checker(_m: VideoMetadata, _l: str) -> tuple[str | None, str | None]:
                    nonlocal t1_hit_calls
                    t1_hit_calls += 1
                    try:
                        return ("Таємниці глибокого космосу", "https://i.ytimg.com/vi/hitvid0123/uk.jpg")
                    finally:
                        t1_hit_done.set()

                mc.set_tier1_checker(_hit_checker)
                mc.set_title_localizer(lambda _m, _l: (_ for _ in ()).throw(AssertionError("Localizer must not run on Tier 1 HIT")))
                with patch.object(mc, "_load_thumb"):
                    tok = mc.begin_loading(hit_meta.url)
                    mc.show_metadata(tok, hit_meta, prefetch_tier1=True)
                    self.assertTrue(t1_hit_done.wait(timeout=2.0))
                    deadline = _t.monotonic() + 1.0
                    while _t.monotonic() < deadline and app.tier1_cache.get_status(hit_meta.url, "uk") == Tier1CacheStatus.NOT_FETCHED:
                        _t.sleep(0.01)
                    mc.localize_title_switch.select()
                    # Instant synchronous update without waiting on a worker thread
                    self.assertFalse(mc.is_localizing)
                    self.assertEqual(mc.title_lbl.cget("text"), "Таємниці глибокого космосу")
                    self.assertEqual(mc.meta.thumbnail_url, "https://i.ytimg.com/vi/hitvid0123/uk.jpg")
                    self.assertEqual(t1_hit_calls, 1)
                    # Toggle OFF restores original title and thumbnail immediately
                    mc.localize_title_switch.deselect()
                    self.assertEqual(mc.title_lbl.cget("text"), "Deep Space Secrets Explained")
                    self.assertEqual(mc.meta.thumbnail_url, "https://i.ytimg.com/vi/hitvid0123/orig.jpg")

                # 3b) Single-video MISS prefetch -> toggle ON falls back directly to Tier 2 (no second Tier 1 HTTP)
                t1_miss_calls = 0
                t1_miss_done = threading.Event()
                miss_meta = VideoMetadata(
                    url="https://youtu.be/missvid123",
                    title="Random Science Experiment Today",
                    channel="Lab",
                    duration_seconds=120,
                    duration_text="2:00",
                    thumbnail_url="https://i.ytimg.com/vi/missvid123/orig.jpg",
                    video_options=[VideoFormatOption("1080p", 1080, 30, "137", "137")],
                    audio_options=[AudioTrackOption("EN", "en", "Original", "140", "140")],
                    has_separate_audio=True,
                    original_title="Random Science Experiment Today",
                    original_thumbnail_url="https://i.ytimg.com/vi/missvid123/orig.jpg",
                )

                def _miss_checker(_m: VideoMetadata, _l: str) -> tuple[str | None, str | None]:
                    nonlocal t1_miss_calls
                    t1_miss_calls += 1
                    try:
                        return (None, None)
                    finally:
                        t1_miss_done.set()

                mc.set_tier1_checker(_miss_checker)
                mc.set_title_localizer(None)
                with patch.object(mc, "_load_thumb"):
                    tok_m = mc.begin_loading(miss_meta.url)
                    mc.show_metadata(tok_m, miss_meta, prefetch_tier1=True)
                    self.assertTrue(t1_miss_done.wait(timeout=2.0))
                    deadline = _t.monotonic() + 1.0
                    while _t.monotonic() < deadline and app.tier1_cache.get_status(miss_meta.url, "uk") == Tier1CacheStatus.NOT_FETCHED:
                        _t.sleep(0.01)
                    self.assertEqual(app.tier1_cache.get_status(miss_meta.url, "uk"), Tier1CacheStatus.MISS)
                    with patch("yt_sniper.title_localizer._fetch_localized_meta_tier1_with_source") as mock_t1_http, \
                         patch("yt_sniper.title_localizer.translate_title_tier2", return_value="Випадковий науковий експеримент") as mock_t2:
                        mc.localize_title_switch.select()
                        deadline = _t.monotonic() + 2.0
                        while _t.monotonic() < deadline and mc.title_lbl.cget("text") != "Випадковий науковий експеримент":
                            app.update()
                            _t.sleep(0.01)
                        mock_t1_http.assert_not_called()
                        mock_t2.assert_called_once()
                    self.assertEqual(t1_miss_calls, 1)
                    self.assertEqual(mc.title_lbl.cget("text"), "Випадковий науковий експеримент")

                # 3c) Single-video in-flight reuse: toggle ON while prefetch is running -> only 1 Tier 1 call
                mc.localize_title_switch.deselect()
                app.update()
                inf_started = threading.Event()
                inf_release = threading.Event()
                inf_calls = 0
                inf_meta = VideoMetadata(
                    url="https://youtu.be/inflight01",
                    title="Future Of Quantum Chips",
                    channel="Tech",
                    duration_seconds=150,
                    duration_text="2:30",
                    thumbnail_url="https://i.ytimg.com/vi/inflight01/orig.jpg",
                    video_options=[VideoFormatOption("1080p", 1080, 30, "137", "137")],
                    audio_options=[AudioTrackOption("EN", "en", "Original", "140", "140")],
                    has_separate_audio=True,
                    original_title="Future Of Quantum Chips",
                    original_thumbnail_url="https://i.ytimg.com/vi/inflight01/orig.jpg",
                )

                def _inf_http(_url: str, _lang: str, **_kw):
                    nonlocal inf_calls
                    inf_calls += 1
                    inf_started.set()
                    inf_release.wait(timeout=2.0)
                    return ("Майбутнє квантових чипів", None, "ytInitialData", False)

                mc.set_tier1_checker(None)
                with patch("yt_sniper.title_localizer._fetch_localized_meta_tier1_with_source", side_effect=_inf_http):
                    mc.set_tier1_checker(
                        lambda m, l: _inf_http(m.url, l)[:2]
                    )
                    with patch.object(mc, "_load_thumb"):
                        tok_i = mc.begin_loading(inf_meta.url)
                        mc.show_metadata(tok_i, inf_meta, prefetch_tier1=True)
                        self.assertTrue(inf_started.wait(timeout=1.0))
                        # Now toggle ON while prefetch is still blocked in flight
                        mc.localize_title_switch.select()
                        self.assertTrue(mc.is_localizing)
                        inf_release.set()
                        deadline = _t.monotonic() + 2.0
                        while _t.monotonic() < deadline and mc.title_lbl.cget("text") != "Майбутнє квантових чипів":
                            app.update()
                            _t.sleep(0.01)
                self.assertEqual(inf_calls, 1)
                self.assertEqual(mc.title_lbl.cget("text"), "Майбутнє квантових чипів")
                mc.localize_title_switch.deselect()
                mc.set_tier1_checker(None)
                app.update()

                # 4) PlaylistModeDialog button transitions + auto-proceed + cancel
                def _mk_entries(n: int) -> list[dict]:
                    return [{"id": f"ep{i:03d}abcd", "title": f"Episode {i} in English", "duration": 100} for i in range(1, n + 1)]

                ch_meta = parse_metadata(
                    "https://www.youtube.com/@OpenSciLab/videos",
                    {"_type": "playlist", "title": "OpenSciLab - Videos", "uploader": "OpenSciLab", "entries": _mk_entries(60)},
                    playlist_limit=50,
                )
                set_language("uk")
                pm_started = threading.Event()
                pm_release = threading.Event()

                def _pm_runner(cancel_ev: threading.Event) -> None:
                    pm_started.set()
                    pm_release.wait(timeout=2.0)

                pmd = PlaylistModeDialog(app, ch_meta, prefetch_runner=_pm_runner)
                try:
                    app.update()
                    self.assertTrue(pm_started.wait(timeout=1.0))
                    self.assertEqual(pmd.individual_btn.cget("text"), "Шукаємо...")
                    self.assertEqual(pmd.individual_btn.cget("state"), "disabled")
                    self.assertEqual(pmd.individual_btn.cget("fg_color"), THEME["secondary"])
                    self.assertEqual(pmd.cancel_btn.cget("state"), "normal")
                    pm_release.set()
                    deadline = _t.monotonic() + 2.0
                    while _t.monotonic() < deadline and pmd._prefetch_running:
                        app.update()
                        _t.sleep(0.01)
                    self.assertEqual(pmd.individual_btn.cget("text"), "Перейти до вибору відео")
                    self.assertEqual(pmd.individual_btn.cget("state"), "normal")
                    self.assertEqual(pmd.individual_btn.cget("fg_color"), THEME["accent"])
                finally:
                    pmd.destroy()
                    app.update()

                # Clicking confirm while Searching... is ignored (does not slip through)
                set_language("en")
                pm2_started = threading.Event()
                pm2_release = threading.Event()

                def _pm2_runner(_cancel_ev: threading.Event) -> None:
                    pm2_started.set()
                    pm2_release.wait(timeout=2.0)

                pmd2 = PlaylistModeDialog(app, ch_meta, prefetch_runner=_pm2_runner)
                try:
                    app.update()
                    self.assertTrue(pm2_started.wait(timeout=1.0))
                    self.assertEqual(pmd2.individual_btn.cget("text"), "Searching...")
                    self.assertEqual(pmd2.individual_btn.cget("state"), "disabled")
                    self.assertEqual(pmd2.individual_btn.cget("fg_color"), THEME["secondary"])
                    pmd2._choose_individual()
                    self.assertIsNone(pmd2._pending_choice)
                    pm2_release.set()
                    deadline = _t.monotonic() + 2.0
                    while _t.monotonic() < deadline and pmd2._prefetch_running:
                        app.update()
                        _t.sleep(0.01)
                    self.assertTrue(pmd2.winfo_exists())
                    self.assertEqual(pmd2.individual_btn.cget("state"), "normal")
                    self.assertEqual(pmd2.individual_btn.cget("fg_color"), THEME["accent"])
                    self.assertEqual(pmd2.result, "cancel")
                finally:
                    if pmd2.winfo_exists():
                        pmd2.destroy()
                        app.update()

                # Closing via X (WM_DELETE_WINDOW) while Searching... behaves identically to Cancel
                cancel_seen = threading.Event()

                def _pm3_runner(cancel_ev: threading.Event) -> None:
                    cancel_ev.wait(timeout=2.0)
                    if cancel_ev.is_set():
                        cancel_seen.set()

                pmd3 = PlaylistModeDialog(app, ch_meta, prefetch_runner=_pm3_runner)
                try:
                    app.update()
                    self.assertEqual(pmd3.individual_btn.cget("text"), "Searching...")
                    self.assertEqual(pmd3.individual_btn.cget("fg_color"), THEME["secondary"])
                    close_cmd = pmd3.protocol("WM_DELETE_WINDOW")
                    self.assertTrue(bool(close_cmd))
                    pmd3._finish("cancel")
                    self.assertEqual(pmd3.result, "cancel")
                    self.assertTrue(cancel_seen.wait(timeout=1.0))
                finally:
                    if pmd3.winfo_exists():
                        pmd3.destroy()
                        app.update()

                # 5) PlaylistSelectDialog: instant batch Tier 1 HITs on page 1, Tier 2/3 ONLY for MISSes,
                #    and page 2 (items 51+) remains NOT_FETCHED -> standard 1 -> 2 -> 3 pipeline.
                set_language("uk")
                list_meta = parse_metadata(
                    "https://www.youtube.com/playlist?list=PLprefTest",
                    {"_type": "playlist", "title": "Mixed 60", "uploader": "Ch", "entries": _mk_entries(60)},
                    playlist_limit=None,
                )
                list_meta.playlist_limit_applied = 50
                list_meta.has_more_entries = False
                sel_cache = Tier1PrefetchCache()
                for idx in range(50):
                    e = list_meta.entries[idx]
                    if idx % 2 == 0:
                        sel_cache.put_hit(e.url, "uk", f"Офіційна {idx + 1}")
                    else:
                        sel_cache.put_miss(e.url, "uk")

                tier2_only_calls: list[str] = []
                full_loc_calls: list[str] = []

                def _on_t2_only(entry: PlaylistEntry, _lang: str) -> LocalizedMetadataResult:
                    tier2_only_calls.append(entry.id)
                    return LocalizedMetadataResult(f"Переклад {entry.id}", None, "tier2")

                def _on_full_loc(entry: PlaylistEntry, _lang: str) -> LocalizedMetadataResult:
                    full_loc_calls.append(entry.id)
                    return LocalizedMetadataResult(f"Повний123 {entry.id}", None, "tier1")

                dlg_sel = PlaylistSelectDialog(
                    app,
                    list_meta,
                    mode="individual",
                    tier1_cache=sel_cache,
                    on_localize_entry=_on_full_loc,
                    on_translate_tier2_entry=_on_t2_only,
                )
                try:
                    app.update()
                    dlg_sel.localize_var.set(True)
                    dlg_sel._on_localize_toggled()
                    # Immediately after toggle (before pumping worker queue), ALL Tier 1 HITs are already visible!
                    hit_key_0 = dlg_sel._entry_key(list_meta.entries[0])
                    hit_key_48 = dlg_sel._entry_key(list_meta.entries[48])
                    self.assertIn("Офіційна 1", dlg_sel.get_displayed_row_title(hit_key_0) or "")
                    self.assertIn("Офіційна 49", dlg_sel.get_displayed_row_title(hit_key_48) or "")

                    deadline = _t.monotonic() + 3.0
                    while _t.monotonic() < deadline and dlg_sel._localize_active:
                        app.update()
                        _t.sleep(0.01)
                    # Only the 25 MISS entries on page 1 went through Tier 2; ZERO page-1 entries ran full 1->2->3
                    self.assertEqual(len(tier2_only_calls), 25)
                    self.assertEqual(full_loc_calls, [])
                    miss_key_1 = dlg_sel._entry_key(list_meta.entries[1])
                    self.assertIn("Переклад ep002abcd", dlg_sel.get_displayed_row_title(miss_key_1) or "")

                    # Now navigate to page 2 (items 51-60, NOT_FETCHED) -> uses standard 1->2->3 pipeline
                    dlg_sel.go_to_page(1)
                    deadline = _t.monotonic() + 3.0
                    while _t.monotonic() < deadline and dlg_sel._localize_active:
                        app.update()
                        _t.sleep(0.01)
                    self.assertEqual(len(full_loc_calls), 10)
                    p2_key = dlg_sel._entry_key(list_meta.entries[50])
                    self.assertIn("Повний123 ep051abcd", dlg_sel.get_displayed_row_title(p2_key) or "")
                finally:
                    dlg_sel.destroy()
                    app.update()

                # Respect active 24h cooldown: cached HITs still apply and are NOT reverted by MISSes
                record_tier2_rate_limit(state_path=self._state_path, now=datetime.now())
                cd_t2_calls: list[str] = []

                def _cd_t2_only(entry: PlaylistEntry, _lang: str) -> LocalizedMetadataResult:
                    cd_t2_calls.append(entry.id)
                    return LocalizedMetadataResult(entry.title, None, "original", rate_limited_until="23:59")

                dlg_cd = PlaylistSelectDialog(
                    app,
                    list_meta,
                    mode="individual",
                    tier1_cache=sel_cache,
                    on_translate_tier2_entry=_cd_t2_only,
                )
                try:
                    app.update()
                    self.assertFalse(dlg_cd._localize_blocked_by_cooldown)
                    self.assertEqual(dlg_cd.localize_switch.cget("state"), "normal")
                    dlg_cd.localize_var.set(True)
                    dlg_cd._on_localize_toggled()
                    deadline = _t.monotonic() + 2.0
                    while _t.monotonic() < deadline and dlg_cd._localize_active:
                        app.update()
                        _t.sleep(0.01)
                    self.assertIn("Офіційна 1", dlg_cd.get_displayed_row_title(hit_key_0) or "")
                    self.assertTrue(dlg_cd.localize_var.get())
                    self.assertEqual(len(cd_t2_calls), 1)
                finally:
                    dlg_cd.destroy()
                    app.update()
            finally:
                set_language(prev_lang)
                try:
                    if not app._closing:
                        app.on_close(force=True)
                except Exception:
                    pass

    def test_mkv_enrichment_flags_embedded_for_mkv_and_omitted_for_mp4(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            cfg = AppConfig(settings_path=tmp_path / "settings.json")
            engine = YTDLPEngine(cfg)
            env = EnvironmentStatus(
                yt_dlp_ok=True,
                ffmpeg_ok=True,
                ffprobe_ok=True,
                cookies_ok=False,
                cookies_path=tmp_path / "cookies.txt",
                base_dir=tmp_path,
            )
            video_opt = VideoFormatOption("1080p", 1080, 30, "137", "137")
            audio_only_opt = VideoFormatOption("Audio Only", None, None, None, None, is_audio_only=True)
            audio_en = AudioTrackOption("English", "en", "Original", "251", "140")
            audio_uk = AudioTrackOption("Ukrainian", "uk", "", "251-1", "140-1")
            sub_en = SubtitleTrackOption("English", "en")

            with patch.object(cfg, "check_environment", return_value=env):
                # 1) MKV video with subtitles + SponsorBlock -> embeds chapters & thumbnail once
                job_mkv = DownloadJob(
                    job_id="mkv1",
                    url="https://youtu.be/mkvenrich1",
                    title="MKV Test",
                    video_option=video_opt,
                    selected_audios=[audio_en],
                    selected_subtitles=[sub_en],
                    keep_mkv=True,
                    remove_sponsors=True,
                )
                cmd_mkv = engine.build_download_command(job_mkv, has_separate_audio=True)
                self.assertEqual(cmd_mkv[cmd_mkv.index("--merge-output-format") + 1], "mkv")
                self.assertEqual(cmd_mkv.count("--embed-chapters"), 1)
                self.assertEqual(cmd_mkv.count("--embed-thumbnail"), 1)
                self.assertIn("--embed-subs", cmd_mkv)
                self.assertIn("--sponsorblock-remove", cmd_mkv)

                # 2) MKV multi-track audio -> embeds chapters & thumbnail
                job_mkv_multi_audio = DownloadJob(
                    job_id="mkva",
                    url="https://youtu.be/mkvaudio2",
                    title="MKV Multi Audio",
                    video_option=audio_only_opt,
                    selected_audios=[audio_en, audio_uk],
                    keep_mkv=True,
                )
                cmd_mkv_multi_audio = engine.build_download_command(job_mkv_multi_audio, has_separate_audio=True)
                self.assertEqual(cmd_mkv_multi_audio[cmd_mkv_multi_audio.index("--merge-output-format") + 1], "mkv")
                self.assertEqual(cmd_mkv_multi_audio.count("--embed-chapters"), 1)
                self.assertEqual(cmd_mkv_multi_audio.count("--embed-thumbnail"), 1)

                # 3) MP4 video (even if preserve_metadata=True) -> completely sterile, no enrichment flags
                job_mp4 = DownloadJob(
                    job_id="mp41",
                    url="https://youtu.be/mp4sterile",
                    title="MP4 Test",
                    video_option=video_opt,
                    selected_audios=[audio_en],
                    selected_subtitles=[sub_en],
                    keep_mkv=False,
                    remove_sponsors=True,
                )
                setattr(job_mp4, "preserve_metadata", True)
                cmd_mp4 = engine.build_download_command(job_mp4, has_separate_audio=True)
                self.assertEqual(cmd_mp4[cmd_mp4.index("--merge-output-format") + 1], "mp4")
                self.assertIn("--remux-video", cmd_mp4)
                self.assertNotIn("--embed-chapters", cmd_mp4)
                self.assertNotIn("--embed-thumbnail", cmd_mp4)
                self.assertIn("--embed-subs", cmd_mp4)
                self.assertIn("--sponsorblock-remove", cmd_mp4)

                # 4) Single-track audio (keep_mkv=False and keep_mkv=True) -> non-MKV output, flags omitted
                for keep in (False, True):
                    job_single_audio = DownloadJob(
                        job_id=f"sa_{keep}",
                        url="https://youtu.be/singleaud",
                        title="Single Audio",
                        video_option=audio_only_opt,
                        selected_audios=[audio_en],
                        keep_mkv=keep,
                    )
                    cmd_sa = engine.build_download_command(job_single_audio, has_separate_audio=True)
                    self.assertNotIn("--embed-chapters", cmd_sa)
                    self.assertNotIn("--embed-thumbnail", cmd_sa)

    def test_log_sanitizer_redaction_progress_filtering_verbose_and_task_separator(self) -> None:
        from datetime import datetime
        import threading
        import time as _t

        from yt_sniper.log_sanitizer import (
            LogFormatter,
            format_task_separator,
            is_progress_noise,
            is_verbose_noise,
            sanitize_log_text,
        )
        from yt_sniper.queue_manager import DownloadQueueManager

        # 1) Redaction: videoplayback query string and Windows user profile paths
        raw_url = (
            "https://rr2---sn-abcd.googlevideo.com/videoplayback"
            "?expire=1766320000&ip=203.0.113.42&sig=SECRET_TOKEN&id=o-123"
        )
        redacted_url = sanitize_log_text(f"Downloading from {raw_url}")
        self.assertEqual(
            redacted_url,
            "Downloading from https://rr2---sn-abcd.googlevideo.com/videoplayback?[REDACTED]",
        )
        self.assertNotIn("203.0.113.42", redacted_url)
        self.assertNotIn("SECRET_TOKEN", redacted_url)

        self.assertEqual(
            sanitize_log_text(r"Saving to C:\Users\Alice\Downloads\video.mkv"),
            r"Saving to %USERPROFILE%\Downloads\video.mkv",
        )
        self.assertEqual(
            sanitize_log_text("Saving to C:/Users/Alice/AppData/Local/Temp/job.part"),
            "Saving to %USERPROFILE%/AppData/Local/Temp/job.part",
        )
        # Sensitive headers, bearer tokens, and auth query params are redacted cleanly
        self.assertEqual(
            sanitize_log_text("Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.secret"),
            "Authorization: [REDACTED]",
        )
        self.assertEqual(
            sanitize_log_text("Cookie: SID=abc123; SAPISID=xyz789"),
            "Cookie: [REDACTED]",
        )
        self.assertEqual(
            sanitize_log_text("GET https://example.com/api?access_token=SECRET123&page=1"),
            "GET https://example.com/api?access_token=[REDACTED]&page=1",
        )

        # 2) Progress noise filtering (while preserving parse_progress_line behavior)
        aria_tick = "[#ed3aa5 1.5MiB/226MiB(0%) CN:16 DL:12MiB ETA:18s]"
        ytdlp_mid = "[download]   0.7% of  226.00MiB at   10.00MiB/s ETA 00:22"
        ytdlp_done = "[download] 100% of  226.00MiB in 00:00:18 at 12.50MiB/s"
        self.assertTrue(is_progress_noise(aria_tick))
        self.assertTrue(is_progress_noise(ytdlp_mid))
        self.assertFalse(is_progress_noise(ytdlp_done))
        # Ensure engine progress parser still parses intermediate yt-dlp ticks cleanly
        self.assertIsNotNone(parse_progress_line(ytdlp_mid))

        # 3) Structured formatting, level tags, GoogleTranslator compaction, and verbose flag
        fixed_clock = lambda: datetime(2026, 12, 21, 12, 40, 9)
        fmt = LogFormatter(verbose=False, clock=fixed_clock)
        self.assertIsNone(fmt.format_line(aria_tick))
        self.assertIsNone(fmt.format_line(ytdlp_mid))
        self.assertEqual(
            fmt.format_line(ytdlp_done),
            "[12:40:09] [  OK ] [download] 100% of  226.00MiB in 00:00:18 at 12.50MiB/s",
        )
        glued_done = (
            "[#2c150e 64MiB/64MiB(99%) CN:2 DL:1.1MiB]"
            "[download] 100% of   64.37MiB in 00:00:57 at 1.12MiB/s"
        )
        self.assertEqual(
            fmt.format_line(glued_done),
            "[12:40:09] [  OK ] [download] 100% of   64.37MiB in 00:00:57 at 1.12MiB/s",
        )
        glued_mid = (
            "[#2c150e 32MiB/64MiB(50%) CN:4 DL:1.5MiB]"
            "[download]  50.5% of   64.37MiB at   1.50MiB/s ETA 00:21"
        )
        self.assertIsNone(fmt.format_line(glued_mid))
        self.assertEqual(
            fmt.format_line("WARNING: Some streams missing"),
            "[12:40:09] [ WARN] WARNING: Some streams missing",
        )
        self.assertEqual(
            fmt.format_line("ERROR: HTTP Error 403: Forbidden", is_error=True),
            "[12:40:09] [ERROR] ERROR: HTTP Error 403: Forbidden",
        )
        self.assertEqual(
            fmt.format_line(r"Destination: C:\Users\Alice\Downloads\test.mkv"),
            r"[12:40:09] [ INFO] Destination: %USERPROFILE%\Downloads\test.mkv",
        )
        multiline_gt = (
            "[localize] Tier 2 (uk): GoogleTranslator error "
            "(RequestException: 429 Too Many Requests\n"
            "You made too many requests to the server.\n"
            "Please try again later.) — trying Google gtx fallback"
        )
        self.assertEqual(
            fmt.format_line(multiline_gt),
            "[12:40:09] [ WARN] [localize] GoogleTranslator rate limit — falling back to Google gtx",
        )

        # Routine extraction lines hidden when verbose=False, kept when verbose=True
        noisy_lines = [
            "[youtube] Extracting URL: https://youtu.be/abc123",
            "[youtube] abc123: Downloading webpage",
            "[youtube] abc123: Downloading tv client config",
            "[youtube] abc123: Downloading android vr player API JSON",
            r"[info] Writing video subtitles to: C:\Users\Alice\Downloads\sub.uk.vtt",
            r"Deleting original file C:\Users\Alice\Downloads\tmp.f137.mp4 (pass -k to keep)",
            r"Deleting existing file C:\Users\Alice\Downloads\old.mkv",
        ]
        kept_lines = [
            "[youtube] [jsc:deno] Solving JS challenges using deno",
            "WARNING: n challenge solving failed",
            "ERROR: Sign in to confirm your age",
            "[download] aria2c returned HTTP 403 / exit 22 — retrying anonymously...",
            "[info] abc123: Downloading 1 format(s): 400+251-en",
            r"[MoveFiles] Moving file to C:\Users\Alice\Downloads\final.mkv",
        ]
        for nl in noisy_lines:
            self.assertTrue(is_verbose_noise(nl), f"Expected verbose noise: {nl}")
            self.assertIsNone(fmt.format_line(nl), f"Expected filtered when verbose=False: {nl}")
        for kl in kept_lines:
            self.assertFalse(is_verbose_noise(kl), f"Expected kept line: {kl}")
            self.assertIsNotNone(fmt.format_line(kl), f"Expected kept when verbose=False: {kl}")

        fmt_verbose = LogFormatter(verbose=True, clock=fixed_clock)
        for nl in noisy_lines:
            self.assertIsNotNone(fmt_verbose.format_line(nl), f"Expected kept when verbose=True: {nl}")

        # 4) Task separator banner passes through without extra timestamp prefix
        sep = format_task_separator("0abebd9a9999", r"Demo from C:\Users\Alice\Video")
        self.assertEqual(sep, "─── [0abebd9a] Demo from %USERPROFILE%\\Video ───")
        self.assertEqual(fmt.format_line(sep), sep)

        # 5) Queue manager emits task separator, and ErrorDialog / ConsoleLogWindow copy sanitized text
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            cfg = AppConfig(settings_path=tmp_path / "settings.json")
            app = YTSniperApp(cfg, start_hidden=True)
            try:
                app.update()
                logged_qm: list[str] = []
                done_ev = threading.Event()
                qm = DownloadQueueManager(
                    app.engine,
                    on_job_updated=lambda j: done_ev.set() if j.status == JobStatus.COMPLETED else None,
                    on_log=logged_qm.append,
                )
                try:
                    job = DownloadJob(
                        job_id="0abebd9affff",
                        url="https://youtu.be/sep123456",
                        title="Sample Task Title",
                        video_option=VideoFormatOption("1080p", 1080, 30, "137", "137"),
                    )
                    with patch.object(app.engine, "run_download", return_value=(JobStatus.COMPLETED, "")):
                        qm.enqueue(job, True)
                        self.assertTrue(done_ev.wait(timeout=2.0))
                finally:
                    qm.shutdown()
                self.assertIn("─── [0abebd9a] Sample Task Title ───", logged_qm)

                # ErrorDialog sanitizes raw_log for Copy Raw Log
                err = TranslatedError(
                    ErrorCategory.HTTP_BLOCKED,
                    "Blocked",
                    f"Failed at {raw_url} for C:\\Users\\Bob\\Downloads\\out.mp4",
                )
                edlg = ErrorDialog(app, err)
                try:
                    app.update()
                    edlg._copy_raw_log()
                    copied_err = edlg.clipboard_get()
                    self.assertIn("videoplayback?[REDACTED]", copied_err)
                    self.assertIn("%USERPROFILE%", copied_err)
                    self.assertNotIn("203.0.113.42", copied_err)
                    self.assertNotIn("Bob", copied_err)
                finally:
                    edlg.destroy()
                    app.update()

                # ConsoleLogWindow sanitizes Copy All even if textbox contained unredacted text
                cwin = app.open_console_window()
                assert cwin is not None
                app.update()
                cwin.textbox.configure(state="normal")
                cwin.textbox.delete("1.0", "end")
                cwin.textbox.insert("end", f"{raw_url}\nC:\\Users\\Carol\\Downloads\\a.mkv\n")
                cwin.textbox.configure(state="disabled")
                cwin._copy_all_logs()
                copied_console = cwin.clipboard_get()
                self.assertIn("videoplayback?[REDACTED]", copied_console)
                self.assertIn("%USERPROFILE%", copied_console)
                self.assertNotIn("SECRET_TOKEN", copied_console)
                self.assertNotIn("Carol", copied_console)
                cwin.close()
                app.update()
            finally:
                try:
                    if not app._closing:
                        app.on_close(force=True)
                except Exception:
                    pass

    def test_mkv_audio_track_language_and_title_metadata_ppa_and_mp4_sterile(self) -> None:
        import shlex

        from yt_sniper.engine import to_iso639_2

        # 1) BCP-47 / ISO 639-1 normalization to ISO 639-2
        self.assertEqual(to_iso639_2("en-US"), "eng")
        self.assertEqual(to_iso639_2("uk"), "ukr")
        self.assertEqual(to_iso639_2("pt_BR"), "por")
        self.assertEqual(to_iso639_2("es-419"), "spa")
        self.assertEqual(to_iso639_2("de"), "deu")
        self.assertEqual(to_iso639_2("fr"), "fra")
        self.assertEqual(to_iso639_2("pl"), "pol")
        self.assertEqual(to_iso639_2("ja"), "jpn")
        self.assertEqual(to_iso639_2("ru"), "rus")
        self.assertEqual(to_iso639_2("fil"), "fil")
        self.assertEqual(to_iso639_2("zz"), "und")

        prev_lang = get_language()
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            cfg = AppConfig(settings_path=tmp_path / "settings.json")
            engine = YTDLPEngine(cfg)
            env = EnvironmentStatus(
                yt_dlp_ok=True,
                ffmpeg_ok=True,
                ffprobe_ok=True,
                cookies_ok=False,
                cookies_path=tmp_path / "cookies.txt",
                base_dir=tmp_path,
            )
            video_opt = VideoFormatOption("1080p", 1080, 30, "247", "137")
            audio_en = AudioTrackOption("English", "en-US", "Original", "140-17", "140-17")
            audio_uk = AudioTrackOption("Ukrainian", "uk", "", "140-5", "140-5")
            audio_de = AudioTrackOption("German", "de", "", "140-7", "140-7")
            audio_default = AudioTrackOption("Default Audio", "", "", "bestaudio", "bestaudio[ext=m4a]")
            sub_en = SubtitleTrackOption("en", "English")
            sub_uk = SubtitleTrackOption("uk", "Ukrainian")
            sub_de = SubtitleTrackOption("de", "German")

            try:
                with patch.object(cfg, "check_environment", return_value=env):
                    # 2) 3-track MKV (en-US + uk + de) in Ukrainian UI locale:
                    #    uses native autonyms for both audio (Merger+ffmpeg:) and subtitles (EmbedSubtitle+ffmpeg:)
                    set_language("uk")
                    job_mkv_2 = DownloadJob(
                        job_id="mkva2",
                        url="https://youtu.be/dualtrack",
                        title="Dual Track MKV",
                        video_option=video_opt,
                        selected_audios=[audio_en, audio_uk, audio_de],
                        selected_subtitles=[sub_en, sub_uk, sub_de],
                        keep_mkv=True,
                        remove_sponsors=True,
                    )
                    cmd_mkv_2 = engine.build_download_command(job_mkv_2, has_separate_audio=True)
                    ppa_entries = [
                        cmd_mkv_2[i + 1]
                        for i in range(len(cmd_mkv_2) - 1)
                        if cmd_mkv_2[i] == "--postprocessor-args"
                    ]
                    merger_entries = [p for p in ppa_entries if p.startswith("Merger+ffmpeg:")]
                    sub_entries = [p for p in ppa_entries if p.startswith("EmbedSubtitle+ffmpeg:")]
                    self.assertEqual(len(merger_entries), 1)
                    self.assertEqual(len(sub_entries), 1)
                    payload = merger_entries[0][len("Merger+ffmpeg:"):]
                    self.assertIn("-disposition:a:0 default -disposition:a:1 0 -disposition:a:2 0", payload)
                    self.assertIn('-metadata:s:a:0 language=eng -metadata:s:a:0 title="English"', payload)
                    self.assertIn('-metadata:s:a:1 language=ukr -metadata:s:a:1 title="Українська"', payload)
                    self.assertIn('-metadata:s:a:2 language=deu -metadata:s:a:2 title="Deutsch"', payload)
                    tokens = shlex.split(payload, posix=True)
                    self.assertIn("title=English", tokens)
                    self.assertIn("title=Українська", tokens)
                    self.assertIn("title=Deutsch", tokens)

                    sub_payload = sub_entries[0][len("EmbedSubtitle+ffmpeg:"):]
                    self.assertIn('-metadata:s:s:0 language=eng -metadata:s:s:0 title="English"', sub_payload)
                    self.assertIn('-metadata:s:s:1 language=ukr -metadata:s:s:1 title="Українська"', sub_payload)
                    self.assertIn('-metadata:s:s:2 language=deu -metadata:s:s:2 title="Deutsch"', sub_payload)
                    self.assertIn("--embed-chapters", cmd_mkv_2)
                    self.assertIn("--embed-thumbnail", cmd_mkv_2)
                    self.assertIn("--embed-subs", cmd_mkv_2)
                    self.assertIn("--sponsorblock-remove", cmd_mkv_2)

                    # 3) Single-track MKV (en) in English UI locale
                    set_language("en")
                    job_mkv_1 = DownloadJob(
                        job_id="mkva1",
                        url="https://youtu.be/singletrack",
                        title="Single Track MKV",
                        video_option=video_opt,
                        selected_audios=[audio_en],
                        keep_mkv=True,
                    )
                    cmd_mkv_1 = engine.build_download_command(job_mkv_1, has_separate_audio=True)
                    self.assertEqual(cmd_mkv_1.count("--postprocessor-args"), 1)
                    self.assertEqual(
                        cmd_mkv_1[cmd_mkv_1.index("--postprocessor-args") + 1],
                        'Merger+ffmpeg:-metadata:s:a:0 language=eng -metadata:s:a:0 title="English"',
                    )

                    # 4) Single-track MKV with empty language (Default Audio) -> no spurious metadata arg
                    job_mkv_def = DownloadJob(
                        job_id="mkvdef",
                        url="https://youtu.be/defaultaud",
                        title="Default Audio MKV",
                        video_option=video_opt,
                        selected_audios=[audio_default],
                        keep_mkv=True,
                    )
                    cmd_mkv_def = engine.build_download_command(job_mkv_def, has_separate_audio=True)
                    self.assertNotIn("--postprocessor-args", cmd_mkv_def)

                    # 5) 2-track MP4 (even with preserve_metadata=True) -> no audio or subtitle metadata injected
                    set_language("uk")
                    job_mp4_2 = DownloadJob(
                        job_id="mp4a2",
                        url="https://youtu.be/dualmp4",
                        title="Dual Track MP4",
                        video_option=video_opt,
                        selected_audios=[audio_en, audio_uk],
                        selected_subtitles=[sub_en, sub_uk],
                        keep_mkv=False,
                    )
                    setattr(job_mp4_2, "preserve_metadata", True)
                    cmd_mp4_2 = engine.build_download_command(job_mp4_2, has_separate_audio=True)
                    ppa_mp4 = cmd_mp4_2[cmd_mp4_2.index("--postprocessor-args") + 1]
                    self.assertEqual(ppa_mp4, "Merger+ffmpeg:-disposition:a:0 default -disposition:a:1 0")
                    self.assertNotIn("-metadata:s:a:", ppa_mp4)
                    self.assertNotIn("--embed-metadata", cmd_mp4_2)
                    self.assertFalse(any("EmbedSubtitle+ffmpeg:" in arg for arg in cmd_mp4_2))
                    self.assertFalse(any("Metadata+ffmpeg:" in arg for arg in cmd_mp4_2))

                    # 6) Extended MKV container metadata: --embed-metadata + Metadata+ffmpeg overrides
                    parsed_meta = parse_metadata(
                        "https://youtu.be/extmeta1",
                        {
                            "id": "extmeta1",
                            "title": "Original Video Title",
                            "uploader": "Open Science Lab",
                            "upload_date": "20261223",
                            "description": "Line 1\nLine 2 description",
                            "duration": 120,
                            "formats": [
                                {"format_id": "247", "vcodec": "vp9", "acodec": "none", "ext": "webm", "height": 720, "fps": 30},
                                {"format_id": "251", "vcodec": "none", "acodec": "opus", "ext": "webm", "language": "en", "abr": 128},
                            ],
                        },
                    )
                    self.assertEqual(parsed_meta.upload_date, "20261223")
                    self.assertEqual(parsed_meta.description, "Line 1\nLine 2 description")

                    job_ext = DownloadJob(
                        job_id="ext1",
                        url=parsed_meta.url,
                        title="Локалізована назва",
                        video_option=video_opt,
                        selected_audios=[audio_default],
                        keep_mkv=True,
                        localize_title=True,
                        channel=parsed_meta.channel,
                        upload_date=parsed_meta.upload_date,
                        description=parsed_meta.description,
                    )
                    cmd_ext = engine.build_download_command(job_ext, has_separate_audio=True)
                    self.assertIn("--embed-metadata", cmd_ext)
                    meta_entries = [
                        cmd_ext[i + 1]
                        for i in range(len(cmd_ext) - 1)
                        if cmd_ext[i] == "--postprocessor-args" and cmd_ext[i + 1].startswith("Metadata+ffmpeg:")
                    ]
                    self.assertEqual(len(meta_entries), 1)
                    meta_payload = meta_entries[0][len("Metadata+ffmpeg:"):]
                    self.assertIn('-metadata title="Локалізована назва"', meta_payload)
                    self.assertIn('-metadata artist="Open Science Lab"', meta_payload)
                    self.assertIn('-metadata author="Open Science Lab"', meta_payload)
                    self.assertIn('-metadata date="2026-12-23"', meta_payload)

                    # Missing/unknown/invalid fields produce no broken Metadata+ffmpeg: flags
                    job_sparse = DownloadJob(
                        job_id="sparse1",
                        url="https://youtu.be/sparse1",
                        title="Plain Video",
                        video_option=video_opt,
                        selected_audios=[audio_default],
                        keep_mkv=True,
                        localize_title=False,
                        channel="Unknown Channel",
                        upload_date="not-a-date",
                        description="",
                    )
                    cmd_sparse = engine.build_download_command(job_sparse, has_separate_audio=True)
                    self.assertIn("--embed-metadata", cmd_sparse)
                    self.assertFalse(any("Metadata+ffmpeg:" in arg for arg in cmd_sparse))
            finally:
                set_language(prev_lang)

    def test_ffmpeg_winget_whitelist_detection_and_exact_upgrade(self) -> None:
        from yt_sniper.tool_updater import (
            DEFAULT_FFMPEG_WINGET_ID,
            FFMPEG_WINGET_IDS,
            detect_installed_winget_id,
            run_tool_update,
        )

        self.assertEqual(FFMPEG_WINGET_IDS, ("yt-dlp.FFmpeg", "Gyan.FFmpeg"))
        self.assertEqual(DEFAULT_FFMPEG_WINGET_ID, "yt-dlp.FFmpeg")
        self.assertEqual(DEPENDENCY_SPECS["ffmpeg"]["winget_id"], "yt-dlp.FFmpeg")

        # Path inspection detects both whitelisted IDs without invoking winget list
        with patch("yt_sniper.tool_updater._run_quiet_cmd") as mock_cmd:
            self.assertEqual(
                detect_installed_winget_id(
                    "ffmpeg",
                    Path(r"C:\Users\u\AppData\Local\Microsoft\WinGet\Packages\yt-dlp.FFmpeg_Microsoft.Winget.Source_abc\bin\ffmpeg.exe"),
                ),
                "yt-dlp.FFmpeg",
            )
            self.assertEqual(
                detect_installed_winget_id(
                    "ffmpeg",
                    Path(r"C:\Users\u\AppData\Local\Microsoft\WinGet\Packages\Gyan.FFmpeg_Microsoft.Winget.Source_abc\bin\ffmpeg.exe"),
                ),
                "Gyan.FFmpeg",
            )
            mock_cmd.assert_not_called()

        # winget list --id <id> --exact detects Gyan.FFmpeg and upgrade strictly uses Gyan.FFmpeg
        calls: list[list[str]] = []

        def _fake_winget(cmd: list[str], timeout: float = 6.0) -> tuple[int, str]:
            calls.append(cmd)
            if cmd[:2] == ["winget", "list"]:
                if "Gyan.FFmpeg" in cmd:
                    return 0, "FFmpeg Gyan.FFmpeg 7.1"
                return -1978335212, "No installed package found matching input criteria."
            if cmd[:2] == ["winget", "upgrade"]:
                return 0, "Successfully installed"
            return 1, "unexpected"

        with patch("yt_sniper.tool_updater.shutil.which", return_value=r"C:\Windows\System32\winget.exe"), \
             patch("yt_sniper.tool_updater._run_quiet_cmd", side_effect=_fake_winget):
            ok, msg = run_tool_update("ffmpeg", Path(r"C:\Tools\ffmpeg.exe"), "winget", Path(r"C:\Tools"))
        self.assertTrue(ok)
        self.assertEqual(msg, "Successfully installed")
        self.assertIn(
            ["winget", "list", "--id", "yt-dlp.FFmpeg", "--exact", "--accept-source-agreements"],
            calls,
        )
        self.assertIn(
            ["winget", "list", "--id", "Gyan.FFmpeg", "--exact", "--accept-source-agreements"],
            calls,
        )
        self.assertIn(
            [
                "winget", "upgrade", "--id", "Gyan.FFmpeg", "--exact",
                "--accept-package-agreements", "--accept-source-agreements", "--silent",
            ],
            calls,
        )

        # Neither whitelisted ID installed -> skip cleanly without running upgrade
        with patch("yt_sniper.tool_updater.shutil.which", return_value=r"C:\Windows\System32\winget.exe"), \
             patch("yt_sniper.tool_updater._run_quiet_cmd", return_value=(-1978335212, "Not found")) as mock_none:
            ok_none, msg_none = run_tool_update("ffmpeg", Path(r"C:\Tools\ffmpeg.exe"), "winget", Path(r"C:\Tools"))
        self.assertTrue(ok_none)
        self.assertIn("skipped", msg_none.lower())
        self.assertFalse(any(c.args[0][:2] == ["winget", "upgrade"] for c in mock_none.call_args_list))

    def test_unified_author_based_playlist_batch_and_modal_close(self) -> None:
        from yt_sniper.engine import is_single_author_playlist, parse_metadata
        from yt_sniper.models import PlaylistEntry

        # Prefer stable author_id (channel_id / uploader_id) over display names
        self.assertTrue(
            is_single_author_playlist(
                [
                    PlaylistEntry("1", "Ep 1", "https://youtu.be/1", channel="Alias A", author_id="UC_SAME"),
                    PlaylistEntry("2", "Ep 2", "https://youtu.be/2", channel="Alias B", author_id="UC_SAME"),
                ]
            )
        )
        self.assertFalse(
            is_single_author_playlist(
                [
                    PlaylistEntry("1", "Ep 1", "https://youtu.be/1", channel="SameName", author_id="UC_ONE"),
                    PlaylistEntry("2", "Ep 2", "https://youtu.be/2", channel="SameName", author_id="UC_TWO"),
                ]
            )
        )
        # Fallback to channel/uploader name when IDs are absent
        self.assertTrue(
            is_single_author_playlist(
                [
                    PlaylistEntry("1", "Ep 1", "https://youtu.be/1", channel="SoloChannel"),
                    PlaylistEntry("2", "Ep 2", "https://youtu.be/2", channel="solochannel"),
                ]
            )
        )
        self.assertFalse(
            is_single_author_playlist(
                [
                    PlaylistEntry("1", "Ep 1", "https://youtu.be/1", channel="Channel A"),
                    PlaylistEntry("2", "Ep 2", "https://youtu.be/2", channel="Channel B"),
                ]
            )
        )
        # Empty/generic names fall back to playlist channel
        self.assertTrue(
            is_single_author_playlist(
                [PlaylistEntry("1", "Ep 1", "https://youtu.be/1", channel="YouTube")],
                fallback_channel="CreatorHub",
            )
        )
        self.assertFalse(
            is_single_author_playlist(
                [PlaylistEntry("1", "Ep 1", "https://youtu.be/1", channel="")],
                fallback_channel="YouTube",
            )
        )

        # parse_metadata populates PlaylistEntry.author_id from channel_id / uploader_id
        meta = parse_metadata(
            "https://www.youtube.com/playlist?list=PLAuthorIds",
            {
                "_type": "playlist",
                "title": "Author IDs Playlist",
                "uploader": "PlaylistOwner",
                "entries": [
                    {"id": "a1", "title": "V1", "channel_id": "UC100", "uploader": "One"},
                    {"id": "a2", "title": "V2", "uploader_id": "@two", "uploader": "Two"},
                ],
            },
        )
        self.assertEqual(meta.entries[0].author_id, "UC100")
        self.assertEqual(meta.entries[1].author_id, "@two")
        self.assertFalse(is_single_author_playlist(meta.entries, meta.channel))

        # PlaylistModeDialog hides Individual while Searching... runs, then reveals it on completion
        import threading
        import time as _t
        from yt_sniper.config import THEME, AppConfig
        from yt_sniper.i18n import get_language, set_language
        from yt_sniper.ui.app import YTSniperApp
        from yt_sniper.ui.dialogs import PlaylistModeDialog

        prev_lang = get_language()
        with tempfile.TemporaryDirectory() as td:
            cfg = AppConfig(settings_path=Path(td) / "settings.json")
            app = YTSniperApp(cfg, start_hidden=True)
            try:
                set_language("uk")
                for allow_author in (True, False):
                    pl_started = threading.Event()
                    pl_release = threading.Event()

                    def _runner(_ev: threading.Event) -> None:
                        pl_started.set()
                        pl_release.wait(timeout=2.0)

                    dlg = PlaylistModeDialog(
                        app,
                        meta,
                        prefetch_runner=_runner,
                        author_check=lambda res=allow_author: res,
                    )
                    try:
                        app.update()
                        self.assertTrue(pl_started.wait(timeout=1.0))
                        # While searching: Individual is hidden; Batch displays disabled gray Searching...
                        self.assertEqual(dlg.individual_btn.winfo_manager(), "")
                        self.assertEqual(dlg.batch_btn.winfo_manager(), "pack")
                        self.assertEqual(dlg.batch_btn.cget("text"), "Шукаємо...")
                        self.assertEqual(dlg.batch_btn.cget("state"), "disabled")
                        self.assertEqual(dlg.batch_btn.cget("fg_color"), THEME["secondary"])
                        self.assertEqual(dlg.cancel_btn.cget("state"), "normal")

                        pl_release.set()
                        deadline = _t.monotonic() + 2.0
                        while _t.monotonic() < deadline and dlg._prefetch_running:
                            app.update()
                            _t.sleep(0.01)

                        # After completion: Individual is revealed with proper active/secondary styling
                        self.assertEqual(dlg.individual_btn.winfo_manager(), "pack")
                        self.assertEqual(dlg.individual_btn.cget("state"), "normal")
                        if allow_author:
                            self.assertEqual(dlg.batch_btn.cget("state"), "normal")
                            self.assertEqual(dlg.batch_btn.cget("fg_color"), THEME["accent"])
                            self.assertEqual(dlg.individual_btn.cget("fg_color"), THEME["secondary"])
                        else:
                            self.assertEqual(dlg.batch_btn.cget("state"), "disabled")
                            self.assertEqual(dlg.batch_btn.cget("fg_color"), THEME["secondary"])
                            self.assertEqual(dlg.individual_btn.cget("fg_color"), THEME["accent"])
                    finally:
                        if dlg.winfo_exists():
                            dlg.destroy()
                            app.update()
            finally:
                set_language(prev_lang)
                app.destroy()

    def test_channel_apply_to_remaining_and_uniform_startup_logs(self) -> None:
        from yt_sniper.config import AppConfig, get_locales_dir
        from yt_sniper.i18n import SUPPORTED_CODES, get_language, set_language
        from yt_sniper.models import AudioTrackOption, PlaylistEntry, SubtitleTrackOption, VideoFormatOption, VideoMetadata
        from yt_sniper.ui.app import YTSniperApp

        # 1) All 9 locales define media.btn.apply_remaining
        locales_dir = get_locales_dir()
        for code in SUPPORTED_CODES:
            data = json.loads((locales_dir / f"{code}.json").read_text(encoding="utf-8"))
            self.assertIn("media.btn.apply_remaining", data, f"Missing key in {code}.json")
            self.assertTrue(str(data["media.btn.apply_remaining"]).strip())
        uk_data = json.loads((locales_dir / "uk.json").read_text(encoding="utf-8"))
        en_data = json.loads((locales_dir / "en.json").read_text(encoding="utf-8"))
        self.assertEqual(uk_data["media.btn.apply_remaining"], "Застосувати до решти обраних")
        self.assertEqual(en_data["media.btn.apply_remaining"], "Apply to Remaining Selected")

        prev_lang = get_language()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg = AppConfig(settings_path=root / "settings.json")
            cfg.language = "uk"
            cfg.downloads_dir = root / "downloads"
            cfg.downloads_dir.mkdir(parents=True, exist_ok=True)
            app = YTSniperApp(cfg, start_hidden=True)
            try:
                app.update()
                # 2) Startup logs are uniform English even when UI language is Ukrainian
                joined_logs = "\n".join(app._log_buffer)
                self.assertIn("[init] Base folder:", joined_logs)
                self.assertIn("[deps] yt-dlp", joined_logs)
                self.assertIn("[deps] ffmpeg", joined_logs)
                self.assertNotIn("Базова тека", joined_logs)
                self.assertNotIn("yt-dlp готовий", joined_logs)

                # 3) Apply to Remaining Selected button visibility & manual copy behavior
                set_language("uk")
                app.media_card.apply_language()
                self.assertEqual(app.media_card.apply_remaining_btn.cget("text"), "Застосувати до решти обраних")

                entries = [
                    PlaylistEntry("v1", "Video 1", "https://www.youtube.com/watch?v=v1"),
                    PlaylistEntry("v2", "Video 2", "https://www.youtube.com/watch?v=v2"),
                    PlaylistEntry("v3", "Video 3", "https://www.youtube.com/watch?v=v3"),
                ]
                meta_v1 = VideoMetadata(
                    url=entries[0].url,
                    title=entries[0].title,
                    channel="TestCh",
                    duration_seconds=120,
                    duration_text="2:00",
                    thumbnail_url=None,
                    video_options=[
                        VideoFormatOption("1080p MP4", 1080, 30, "137", "137"),
                        VideoFormatOption("720p MP4", 720, 30, "136", "136"),
                    ],
                    audio_options=[
                        AudioTrackOption("English (Original)", "en", "original", "251", "140"),
                        AudioTrackOption("Ukrainian", "uk", "dub", "251-1", "140-1"),
                    ],
                    has_separate_audio=True,
                    subtitles=[SubtitleTrackOption("uk", "Ukrainian", False)],
                )

                # Hidden in regular (non-channel) playlist wizard
                app._playlist_wizard_active = True
                app._playlist_wizard_is_channel = False
                app._playlist_wizard_entries = list(entries)
                app._playlist_wizard_index = 0
                app.media_card.set_playlist_wizard_state(1, 3, allow_apply_remaining=False)
                app.media_card.show_metadata(app.media_card._token, meta_v1)
                self.assertEqual(app.media_card.apply_remaining_btn.winfo_manager(), "")

                # Hidden on last item of channel wizard (current == total)
                app._playlist_wizard_is_channel = True
                app.media_card.set_playlist_wizard_state(3, 3, allow_apply_remaining=True)
                self.assertEqual(app.media_card.apply_remaining_btn.winfo_manager(), "")

                # Visible and enabled on item 1 / 3 of channel wizard inside right-hand action column
                app._playlist_wizard_index = 0
                app.media_card.set_playlist_wizard_state(1, 3, allow_apply_remaining=True)
                app.media_card.set_engine_ready(True)
                app.media_card.video_menu.set("720p MP4")
                app.media_card.audio_picker.set_options(
                    meta_v1.audio_options,
                    [a.label for a in meta_v1.audio_options],
                    [1],
                )
                app.media_card.sub_picker.set_options(
                    meta_v1.subtitles,
                    [s.label for s in meta_v1.subtitles],
                    [0],
                )
                app.media_card.mkv_switch.deselect()  # keep_mkv = True
                app.media_card.sponsorblock_switch.select()  # remove_sponsors = True
                self.assertEqual(app.media_card.apply_remaining_btn.winfo_manager(), "grid")
                self.assertEqual(app.media_card.apply_remaining_btn.cget("state"), "normal")
                self.assertIs(app.media_card.apply_remaining_btn.master, app.media_card.add_btn.master)
                self.assertEqual(int(app.media_card.add_btn.cget("height")), 56)
                self.assertEqual(int(app.media_card.apply_remaining_btn.grid_info()["row"]), 1)
                self.assertEqual(int(app.media_card.add_btn.grid_info()["row"]), 0)

                with patch.object(app, "_ensure_download_deps", return_value=True), \
                     patch("yt_sniper.ui.app.check_disk_space", return_value=(True, None)), \
                     patch.object(app.queue, "enqueue") as mock_enqueue, \
                     patch.object(app.queue, "localize_queued_jobs_async"):
                    app.media_card.apply_remaining_btn.invoke()

                self.assertEqual(mock_enqueue.call_count, 3)
                queued_jobs = [call.args[0] for call in mock_enqueue.call_args_list]
                self.assertEqual([j.url for j in queued_jobs], [e.url for e in entries])
                for j in queued_jobs:
                    self.assertEqual(j.video_option.height, 720)
                    self.assertEqual([a.language for a in j.selected_audios], ["uk"])
                    self.assertEqual([s.lang_code for s in j.selected_subtitles], ["uk"])
                    self.assertTrue(j.keep_mkv)
                    self.assertTrue(j.remove_sponsors)
                self.assertFalse(app._playlist_wizard_active)
                self.assertEqual(app.media_card.apply_remaining_btn.winfo_manager(), "")
                self.assertEqual(int(app.media_card.add_btn.cget("height")), 94)
            finally:
                set_language(prev_lang)
                app.on_close(force=True)

            # Spanish UI also keeps uniform English technical startup logs (sequential CTk root)
            cfg_es = AppConfig(settings_path=root / "settings_es.json")
            cfg_es.language = "es"
            app_es = YTSniperApp(cfg_es, start_hidden=True)
            try:
                es_logs = "\n".join(app_es._log_buffer)
                self.assertIn("[init] Base folder:", es_logs)
                self.assertNotIn("Carpeta base", es_logs)
            finally:
                set_language(prev_lang)
                app_es.on_close(force=True)

    def test_bulk_playlist_channel_prefetch_uses_tier1_only_not_tier2_tier3(self) -> None:
        import time as _t
        from yt_sniper.config import AppConfig
        from yt_sniper.i18n import get_language, set_language
        from yt_sniper.models import PlaylistEntry, VideoMetadata
        from yt_sniper.title_localizer import (
            Tier1PrefetchCache,
            localize_video_metadata,
            translate_title_tier2,
        )
        from yt_sniper.ui.app import YTSniperApp
        from yt_sniper.ui.dialogs import PlaylistSelectDialog

        prev_lang = get_language()
        with tempfile.TemporaryDirectory() as td:
            cfg = AppConfig(settings_path=Path(td) / "settings.json")
            app = YTSniperApp(cfg, start_hidden=True)
            try:
                set_language("uk")
                entries = [
                    PlaylistEntry("vid00000001", "Original English Title 1", "https://www.youtube.com/watch?v=vid00000001"),
                    PlaylistEntry("vid00000002", "Original English Title 2", "https://www.youtube.com/watch?v=vid00000002"),
                ]
                meta = VideoMetadata(
                    url="https://www.youtube.com/playlist?list=PLtier1Only",
                    title="Bulk Test",
                    channel="TestCh",
                    duration_seconds=None,
                    duration_text="",
                    thumbnail_url=None,
                    video_options=[],
                    audio_options=[],
                    has_separate_audio=True,
                    is_playlist=True,
                    playlist_kind="playlist",
                    entry_count=2,
                    entries=entries,
                )

                # 1) Prefetch phase calls Tier 1 only (never Tier 2/3 translators)
                prefetch_cache = Tier1PrefetchCache()
                with patch("yt_sniper.title_localizer.translate_title_tier2") as mock_prefetch_t2:
                    prefetch_cache.prefetch_batch(
                        [(e.url, e.title) for e in entries],
                        "uk",
                        fetcher=lambda u, _l, _t: ("Офіційна 1", None) if u.endswith("vid00000001") else (None, None),
                    )
                mock_prefetch_t2.assert_not_called()

                # 2) App wires PlaylistSelectDialog with both Tier 1 check and progressive Tier 2/3 callbacks
                captured_kwargs: dict = {}

                class _StubDlg:
                    def __init__(self, _master, _meta, **kwargs) -> None:
                        captured_kwargs.update(kwargs)
                        self.localize_titles_enabled = False
                        self.selected_entries = []

                    def show(self) -> str:
                        return "cancel"

                with patch("yt_sniper.ui.app.PlaylistSelectDialog", _StubDlg):
                    app._prompt_playlist_selection(meta, "individual")
                self.assertIsNotNone(captured_kwargs.get("on_check_tier1_entry"))
                self.assertIsNotNone(captured_kwargs.get("on_localize_entry"))
                self.assertIsNotNone(captured_kwargs.get("on_translate_tier2_entry"))

                # 3) Explicit [translate] logs for Tier 1, Tier 2, Tier 3, and Failed
                logs: list[str] = []
                res_t1 = localize_video_metadata(
                    entries[0].url,
                    entries[0].title,
                    None,
                    "uk",
                    tier1_cache=prefetch_cache,
                    on_log=logs.append,
                )
                self.assertEqual(res_t1.title, "Офіційна 1")
                self.assertTrue(any(l.startswith("[translate] Tier 1 (yt-dlp): vid00000001 -> Офіційна 1") for l in logs))

                logs_t2: list[str] = []
                with patch("deep_translator.GoogleTranslator") as mock_gt, \
                     patch("yt_sniper.title_localizer.get_tier2_cooldown_state", return_value=(False, None)):
                    mock_gt.return_value.translate.return_value = "Переклад гугл"
                    out_t2 = translate_title_tier2(
                        "English title", "uk", on_log=logs_t2.append, video_id="abc12345678"
                    )
                self.assertEqual(out_t2, "Переклад гугл")
                self.assertIn("[translate] Tier 2 (deep-translator): abc12345678 -> Переклад гугл", logs_t2)

                logs_t3: list[str] = []
                with patch("deep_translator.GoogleTranslator") as mock_gt, \
                     patch("deep_translator.MyMemoryTranslator") as mock_mm, \
                     patch("yt_sniper.title_localizer._translate_via_google_gtx", return_value=None), \
                     patch("yt_sniper.title_localizer.get_tier2_cooldown_state", return_value=(False, None)):
                    mock_gt.return_value.translate.side_effect = RuntimeError("fail")
                    mock_mm.return_value.translate.return_value = "Переклад маймеморі"
                    out_t3 = translate_title_tier2(
                        "English title", "uk", on_log=logs_t3.append, video_id="xyz98765432"
                    )
                self.assertEqual(out_t3, "Переклад маймеморі")
                self.assertTrue(any(l.startswith("[translate] Failed (deep-translator): xyz98765432 ->") for l in logs_t3))
                self.assertIn("[translate] Tier 3 (MyMemory): xyz98765432 -> Переклад маймеморі", logs_t3)

                # 4) Toggle ON triggers progressive Tier 2/3 fallback only on MISS items
                t2_called: list[str] = []

                def _on_t2(entry: PlaylistEntry, _lang: str):
                    t2_called.append(entry.id)
                    return localize_video_metadata(
                        entry.url, entry.title, None, "uk", tier1_cache=prefetch_cache, skip_tier1=True
                    )

                with patch("yt_sniper.title_localizer.translate_title_tier2", return_value="Перекладено v2"):
                    dlg = PlaylistSelectDialog(
                        app,
                        meta,
                        mode="individual",
                        tier1_cache=prefetch_cache,
                        on_translate_tier2_entry=_on_t2,
                    )
                    try:
                        app.update()
                        dlg.localize_var.set(True)
                        dlg._on_localize_toggled()
                        deadline = _t.monotonic() + 2.0
                        while _t.monotonic() < deadline and dlg._localize_active:
                            app.update()
                            _t.sleep(0.01)
                        k0 = dlg._entry_key(entries[0])
                        k1 = dlg._entry_key(entries[1])
                        self.assertIn("Офіційна 1", dlg.get_displayed_row_title(k0) or "")
                        self.assertIn("Перекладено v2", dlg.get_displayed_row_title(k1) or "")
                        self.assertEqual(t2_called, ["vid00000002"])
                    finally:
                        dlg.destroy()
                        app.update()
            finally:
                set_language(prev_lang)
                app.on_close(force=True)

    def test_translate_short_cooldown_mymemory_unchanged_and_cancel_guard(self) -> None:
        import threading
        from yt_sniper.title_localizer import (
            reset_gt_short_cooldown,
            translate_title_tier2,
        )

        reset_gt_short_cooldown()
        try:
            # 1) GoogleTranslator rate limit triggers 60s short cooldown -> second call skips it completely
            logs_1: list[str] = []
            with patch("deep_translator.GoogleTranslator") as mock_gt, \
                 patch("yt_sniper.title_localizer._translate_via_google_gtx", return_value="Гугл gtx переклад") as mock_gtx, \
                 patch("yt_sniper.title_localizer.get_tier2_cooldown_state", return_value=(False, None)):
                mock_gt.return_value.translate.side_effect = RuntimeError("Server Error: You made too many requests")
                out1 = translate_title_tier2("Title One", "uk", on_log=logs_1.append, video_id="vid00000011")
                out2 = translate_title_tier2("Title Two", "uk", on_log=logs_1.append, video_id="vid00000012")
            self.assertEqual(out1, "Гугл gtx переклад")
            self.assertEqual(out2, "Гугл gtx переклад")
            self.assertEqual(mock_gt.return_value.translate.call_count, 1)
            self.assertEqual(mock_gtx.call_count, 2)
            self.assertTrue(any("skipping for 60s" in line for line in logs_1))

            # 2) MyMemory "unchanged translation" does NOT trigger 24h cooldown even after GoogleTranslator 429
            reset_gt_short_cooldown()
            logs_2: list[str] = []
            with patch("deep_translator.GoogleTranslator") as mock_gt, \
                 patch("deep_translator.MyMemoryTranslator") as mock_mm, \
                 patch("yt_sniper.title_localizer._translate_via_google_gtx", return_value=None), \
                 patch("yt_sniper.title_localizer.get_tier2_cooldown_state", return_value=(False, None)), \
                 patch("yt_sniper.title_localizer.record_tier2_rate_limit") as mock_record:
                mock_gt.return_value.translate.side_effect = RuntimeError("429 Too Many Requests")
                mock_mm.return_value.translate.return_value = "Title Unchanged"
                out_miss = translate_title_tier2(
                    "Title Unchanged", "uk", on_log=logs_2.append, video_id="vid00000013"
                )
            self.assertIsNone(out_miss)
            mock_record.assert_not_called()
            self.assertTrue(any("unchanged translation" in line for line in logs_2))

            # 2b) Actual MyMemory quota / 429 error DOES record 24h cooldown
            reset_gt_short_cooldown()
            with patch("deep_translator.GoogleTranslator") as mock_gt, \
                 patch("deep_translator.MyMemoryTranslator") as mock_mm, \
                 patch("yt_sniper.title_localizer._translate_via_google_gtx", return_value=None), \
                 patch("yt_sniper.title_localizer.get_tier2_cooldown_state", return_value=(False, None)), \
                 patch("yt_sniper.title_localizer.record_tier2_rate_limit", return_value="15:30") as mock_record:
                mock_gt.return_value.translate.side_effect = RuntimeError("fail")
                mock_mm.return_value.translate.return_value = "MYMEMORY WARNING: YOU USED ALL AVAILABLE FREE TRANSLATIONS"
                out_quota = translate_title_tier2("Title Quota", "uk", video_id="vid00000014")
            self.assertIsNone(out_quota)
            mock_record.assert_called_once()

            # 3) Cancelled event stops Tier 2/3 immediately with zero network/provider calls
            reset_gt_short_cooldown()
            cancel_ev = threading.Event()
            cancel_ev.set()
            with patch("deep_translator.GoogleTranslator") as mock_gt, \
                 patch("yt_sniper.title_localizer._translate_via_google_gtx") as mock_gtx, \
                 patch("deep_translator.MyMemoryTranslator") as mock_mm:
                out_cancel = translate_title_tier2(
                    "Title Cancelled", "uk", video_id="vid00000015", cancel_event=cancel_ev
                )
            self.assertIsNone(out_cancel)
            mock_gt.assert_not_called()
            mock_gtx.assert_not_called()
            mock_mm.assert_not_called()
        finally:
            reset_gt_short_cooldown()

    def test_batch_translation_summary_report_and_index_markers(self) -> None:
        import time as _t
        from yt_sniper.config import AppConfig
        from yt_sniper.i18n import get_language, set_language
        from yt_sniper.models import PlaylistEntry, VideoMetadata
        from yt_sniper.title_localizer import (
            LocalizedMetadataResult,
            Tier1PrefetchCache,
            format_translation_summary,
            reset_gt_short_cooldown,
        )
        from yt_sniper.ui.app import YTSniperApp
        from yt_sniper.ui.dialogs import PlaylistSelectDialog

        summary = format_translation_summary(
            tier1_indices=[1, 4],
            clean_indices=[2],
            fallback_indices=[3],
            failed_indices=[5],
            skipped_indices=[6, 7],
        )
        self.assertEqual(
            summary,
            "[translate] Summary: Tier 1: 2 (#1, #4) | Tier 2/3 clean: 1 (#2) | Fallback: 1 (#3) | Failed: 1 (#5) | Skipped/cancelled: 2",
        )

        reset_gt_short_cooldown()
        prev_lang = get_language()
        with tempfile.TemporaryDirectory() as td:
            cfg = AppConfig(settings_path=Path(td) / "settings.json")
            app = YTSniperApp(cfg, start_hidden=True)
            try:
                set_language("uk")
                entries = [
                    PlaylistEntry("vid00000021", "One", "https://www.youtube.com/watch?v=vid00000021"),
                    PlaylistEntry("vid00000022", "Two", "https://www.youtube.com/watch?v=vid00000022"),
                    PlaylistEntry("vid00000023", "Three", "https://www.youtube.com/watch?v=vid00000023"),
                    PlaylistEntry("vid00000024", "Four", "https://www.youtube.com/watch?v=vid00000024"),
                ]
                meta = VideoMetadata(
                    url="https://www.youtube.com/playlist?list=PLsummary",
                    title="Summary Test",
                    channel="Ch",
                    duration_seconds=None,
                    duration_text="",
                    thumbnail_url=None,
                    video_options=[],
                    audio_options=[],
                    has_separate_audio=True,
                    is_playlist=True,
                    playlist_kind="playlist",
                    entry_count=4,
                    entries=entries,
                )
                cache = Tier1PrefetchCache()
                cache.put_hit(entries[0].url, "uk", "Один")
                cache.put_miss(entries[1].url, "uk")
                cache.put_miss(entries[2].url, "uk")
                cache.put_miss(entries[3].url, "uk")

                captured_logs: list[str] = []
                t2_seen: list[tuple[str, int | None]] = []

                def _on_t2(entry: PlaylistEntry, _lang: str, _cancel_ev=None, entry_index: int | None = None):
                    t2_seen.append((entry.id, entry_index))
                    if entry.id == "vid00000022":
                        return LocalizedMetadataResult("Два", None, "tier2")
                    if entry.id == "vid00000023":
                        return LocalizedMetadataResult("Три", None, "tier3_fallback")
                    return LocalizedMetadataResult(entry.title, None, "original")

                dlg = PlaylistSelectDialog(
                    app,
                    meta,
                    mode="individual",
                    tier1_cache=cache,
                    on_translate_tier2_entry=_on_t2,
                    on_log=captured_logs.append,
                )
                try:
                    app.update()
                    dlg.localize_var.set(True)
                    dlg._on_localize_toggled()
                    deadline = _t.monotonic() + 2.0
                    while _t.monotonic() < deadline and dlg._localize_active:
                        app.update()
                        _t.sleep(0.01)
                finally:
                    dlg.destroy()
                    app.update()

                # Strict Tier 1 -> Tier 2/3 gating: entry #1 (Tier 1 HIT) was never sent to Tier 2/3
                self.assertEqual(
                    t2_seen,
                    [("vid00000022", 2), ("vid00000023", 3), ("vid00000024", 4)],
                )
                self.assertIn("-" * 60, captured_logs)
                self.assertIn("[translate] Page 1/1 (#1–#4) started", captured_logs)
                from yt_sniper.log_sanitizer import LogFormatter
                fmt = LogFormatter()
                self.assertEqual(fmt.format_line("-" * 60), "-" * 60)
                started_fmt = fmt.format_line("[translate] Page 1/1 (#1–#4) started")
                self.assertIsNotNone(started_fmt)
                self.assertIn("[ INFO] [translate] Page 1/1 (#1–#4) started", started_fmt)
                summary_lines = [line for line in captured_logs if line.startswith("[translate] Summary:")]
                self.assertEqual(len(summary_lines), 1)
                self.assertEqual(
                    summary_lines[0],
                    "[translate] Summary: Tier 1: 1 (#1) | Tier 2/3 clean: 1 (#2) | Fallback: 1 (#3) | Failed: 1 (#4)",
                )
            finally:
                set_language(prev_lang)
                app.on_close(force=True)
                reset_gt_short_cooldown()

    def test_playlist_select_page_switch_preserves_localize_switch_and_cache(self) -> None:
        import time as _t
        from yt_sniper.config import AppConfig
        from yt_sniper.i18n import get_language, set_language
        from yt_sniper.models import PlaylistEntry, VideoMetadata
        from yt_sniper.title_localizer import LocalizedMetadataResult
        from yt_sniper.ui.app import YTSniperApp
        from yt_sniper.ui.dialogs import PlaylistSelectDialog

        prev_lang = get_language()
        with tempfile.TemporaryDirectory() as td:
            cfg = AppConfig(settings_path=Path(td) / "settings.json")
            app = YTSniperApp(cfg, start_hidden=True)
            try:
                set_language("uk")
                entries_50 = [
                    PlaylistEntry(f"ep{i:03d}abcdef", f"Original {i}", f"https://www.youtube.com/watch?v=ep{i:03d}abcdef")
                    for i in range(1, 51)
                ]
                entries_120 = [
                    PlaylistEntry(f"ep{i:03d}abcdef", f"Original {i}", f"https://www.youtube.com/watch?v=ep{i:03d}abcdef")
                    for i in range(1, 121)
                ]
                meta_50 = VideoMetadata(
                    url="https://www.youtube.com/@testch/videos",
                    title="TestCh - Videos",
                    channel="TestCh",
                    duration_seconds=None,
                    duration_text="",
                    thumbnail_url=None,
                    video_options=[],
                    audio_options=[],
                    has_separate_audio=True,
                    is_playlist=True,
                    playlist_kind="channel_tab",
                    entry_count=50,
                    entries=entries_50,
                    playlist_limit_applied=50,
                    has_more_entries=True,
                )
                meta_120 = VideoMetadata(
                    url="https://www.youtube.com/@testch/videos",
                    title="TestCh - Videos",
                    channel="TestCh",
                    duration_seconds=None,
                    duration_text="",
                    thumbnail_url=None,
                    video_options=[],
                    audio_options=[],
                    has_separate_audio=True,
                    is_playlist=True,
                    playlist_kind="channel_tab",
                    entry_count=120,
                    entries=entries_120,
                    playlist_limit_applied=None,
                    has_more_entries=False,
                )

                translated_calls: list[str] = []

                def _loc(entry: PlaylistEntry, _lang: str, _cancel=None, _idx=None) -> LocalizedMetadataResult:
                    translated_calls.append(entry.id)
                    return LocalizedMetadataResult(f"Локалізовано {entry.id}", None, "tier2")

                dlg = PlaylistSelectDialog(
                    app,
                    meta_50,
                    mode="individual",
                    on_load_all=lambda _u: meta_120,
                    on_localize_entry=_loc,
                )
                try:
                    app.update()
                    # Enable localize on page 1 (first 50)
                    dlg.localize_var.set(True)
                    dlg._on_localize_toggled()
                    deadline = _t.monotonic() + 3.0
                    while _t.monotonic() < deadline and dlg._localize_active:
                        app.update()
                        _t.sleep(0.01)
                    self.assertEqual(len(translated_calls), 50)
                    k1 = dlg._entry_key(entries_120[0])
                    self.assertIn("Локалізовано ep001abcdef", dlg.get_displayed_row_title(k1) or "")

                    # Show all (120 items -> 3 pages): switch must stay ON and enabled
                    dlg.show_all_var.set(True)
                    dlg._on_show_all_toggled()
                    deadline = _t.monotonic() + 3.0
                    while _t.monotonic() < deadline and dlg._loading_active:
                        app.update()
                        _t.sleep(0.01)
                    self.assertEqual(dlg.total_pages, 3)
                    self.assertTrue(dlg.localize_var.get())
                    self.assertEqual(dlg.localize_switch.cget("state"), "normal")

                    # Switch to page 2 (items 51-100): triggers progressive localization for uncached page 2
                    dlg.go_to_page(1)
                    deadline = _t.monotonic() + 3.0
                    while _t.monotonic() < deadline and dlg._localize_active:
                        app.update()
                        _t.sleep(0.01)
                    self.assertTrue(dlg.localize_var.get())
                    self.assertEqual(dlg.localize_switch.cget("state"), "normal")
                    self.assertEqual(len(translated_calls), 100)
                    k51 = dlg._entry_key(entries_120[50])
                    self.assertIn("Локалізовано ep051abcdef", dlg.get_displayed_row_title(k51) or "")

                    # Return to page 1: switch stays ON/enabled, cached titles stay visible, no duplicate calls
                    dlg.go_to_page(0)
                    app.update()
                    self.assertTrue(dlg.localize_var.get())
                    self.assertEqual(dlg.localize_switch.cget("state"), "normal")
                    self.assertIn("Локалізовано ep001abcdef", dlg.get_displayed_row_title(k1) or "")
                    self.assertEqual(len(translated_calls), 100)
                finally:
                    dlg.destroy()
                    app.update()
            finally:
                set_language(prev_lang)
                app.on_close(force=True)

    def test_clipboard_history_fallback_and_url_bar_integration(self) -> None:
        import sys
        import types
        from yt_sniper.clipboard import get_latest_url_from_clipboard_history
        from yt_sniper.config import AppConfig
        from yt_sniper.ui.app import YTSniperApp

        class _FakeContent:
            def __init__(self, text: str | None) -> None:
                self._text = text

            def contains(self, fmt: str) -> bool:
                return fmt == "Text" and self._text is not None

            async def get_text_async(self) -> str:
                return self._text or ""

        class _FakeItem:
            def __init__(self, text: str | None) -> None:
                self.content = _FakeContent(text)

        class _FakeHistoryResult:
            def __init__(self, items: list[_FakeItem]) -> None:
                self.items = items

        def _make_fake_winrt(enabled: bool, texts: list[str | None]):
            class _FakeClipboard:
                @staticmethod
                def is_history_enabled() -> bool:
                    return enabled

                @staticmethod
                async def get_history_items_async():
                    return _FakeHistoryResult([_FakeItem(t) for t in texts])

            class _FakeFormats:
                text = "Text"

            mod = types.ModuleType("winrt.windows.applicationmodel.datatransfer")
            mod.Clipboard = _FakeClipboard
            mod.StandardDataFormats = _FakeFormats
            return mod

        # 1) History disabled -> returns None cleanly
        with patch.dict(sys.modules, {"winrt.windows.applicationmodel.datatransfer": _make_fake_winrt(False, ["https://youtu.be/dQw4w9WgXcQ"])}):
            self.assertIsNone(get_latest_url_from_clipboard_history())

        # 2) WinRT unavailable -> returns None cleanly
        with patch.dict(sys.modules, {"winrt.windows.applicationmodel.datatransfer": None}):
            self.assertIsNone(get_latest_url_from_clipboard_history())

        # 3) Plain text newest, YouTube URL older -> returns newest valid YouTube URL
        fake_mod = _make_fake_winrt(
            True,
            ["just plain text", None, "check https://youtu.be/dQw4w9WgXcQ out", "https://youtu.be/older123456"],
        )
        with patch.dict(sys.modules, {"winrt.windows.applicationmodel.datatransfer": fake_mod}):
            self.assertEqual(
                get_latest_url_from_clipboard_history(),
                "https://youtu.be/dQw4w9WgXcQ",
            )

        # 4) UrlBar.paste_and_fetch integration
        with tempfile.TemporaryDirectory() as td:
            cfg = AppConfig(settings_path=Path(td) / "settings.json")
            app = YTSniperApp(cfg, start_hidden=True)
            try:
                app.update()
                fetched: list[str] = []
                app.url_bar.on_fetch = fetched.append

                # 4a) Active clipboard already has a valid URL -> prefers active clipboard, skips history
                with patch("yt_sniper.ui.url_bar.get_clipboard_text", return_value="https://youtu.be/active12345"), \
                     patch("yt_sniper.ui.url_bar.get_latest_url_from_clipboard_history") as mock_hist:
                    app.url_bar.paste_and_fetch()
                self.assertEqual(fetched, ["https://youtu.be/active12345"])
                mock_hist.assert_not_called()

                # 4b) Active clipboard has plain text, history has YouTube URL -> falls back to history
                fetched.clear()
                with patch("yt_sniper.ui.url_bar.get_clipboard_text", return_value="some plain text"), \
                     patch("yt_sniper.ui.url_bar.get_latest_url_from_clipboard_history", return_value="https://youtu.be/fromhist123") as mock_hist:
                    app.url_bar.paste_and_fetch()
                self.assertEqual(fetched, ["https://youtu.be/fromhist123"])
                mock_hist.assert_called_once()

                # 4c) Active clipboard has plain text and history has nothing -> no fetch, shows error
                fetched.clear()
                with patch("yt_sniper.ui.url_bar.get_clipboard_text", return_value="plain text only"), \
                     patch("yt_sniper.ui.url_bar.get_latest_url_from_clipboard_history", return_value=None):
                    app.url_bar.paste_and_fetch()
                self.assertEqual(fetched, [])
                self.assertTrue(bool(app.url_bar._validation_error_key))
            finally:
                app.on_close(force=True)

    def test_journal_button_progress_ticker_and_channel_log_tags(self) -> None:
        from yt_sniper.config import AppConfig
        from yt_sniper.i18n import get_language, set_language, t
        from yt_sniper.models import PlaylistEntry, VideoMetadata
        from yt_sniper.ui.app import YTSniperApp
        from yt_sniper.ui.dialogs import PlaylistSelectDialog

        prev_lang = get_language()
        set_language("uk")
        try:
            # 1) Percentage progress label formatting & reset across page sizes
            base = t("media.localize_titles_plural")
            self.assertEqual(PlaylistSelectDialog.format_localize_progress_label(None, None), base)
            self.assertEqual(PlaylistSelectDialog.format_localize_progress_label(17, 50), f"{base} (34%)")
            self.assertEqual(PlaylistSelectDialog.format_localize_progress_label(1, 2), f"{base} (50%)")
            self.assertEqual(PlaylistSelectDialog.format_localize_progress_label(10, 10), f"{base} (100%)")

            with tempfile.TemporaryDirectory() as td:
                cfg = AppConfig(settings_path=Path(td) / "settings.json")
                app = YTSniperApp(cfg, start_hidden=True)
                try:
                    app.update()
                    ch_meta = VideoMetadata(
                        url="https://www.youtube.com/@somech",
                        title="SomeCh",
                        channel="SomeCh",
                        duration_seconds=None,
                        duration_text="",
                        thumbnail_url=None,
                        video_options=[],
                        audio_options=[],
                        has_separate_audio=True,
                        is_playlist=True,
                        playlist_kind="channel_root",
                        entry_count=1,
                        entries=[PlaylistEntry("vid00000099", "Ep", "https://www.youtube.com/watch?v=vid00000099")],
                    )
                    pl_meta = VideoMetadata(
                        url="https://www.youtube.com/playlist?list=PLsome",
                        title="SomePL",
                        channel="SomeCh",
                        duration_seconds=None,
                        duration_text="",
                        thumbnail_url=None,
                        video_options=[],
                        audio_options=[],
                        has_separate_audio=True,
                        is_playlist=True,
                        playlist_kind="playlist",
                        entry_count=1,
                        entries=[PlaylistEntry("vid00000098", "Ep", "https://www.youtube.com/watch?v=vid00000098")],
                    )
                    # 2) [channel] vs [playlist] log tags
                    self.assertEqual(app._list_log_tag(ch_meta), "channel")
                    self.assertEqual(app._list_log_tag(pl_meta), "playlist")
                    with patch.object(app, "_prompt_playlist_mode", return_value="cancel"):
                        app._handle_playlist_loaded(ch_meta)
                        app._handle_playlist_loaded(pl_meta)
                    joined = "\n".join(app._log_buffer)
                    self.assertIn("[channel] Loaded: SomeCh", joined)
                    self.assertIn("[channel] Cancelled", joined)
                    self.assertIn("[playlist] Loaded: SomePL", joined)
                    self.assertIn("[playlist] Cancelled", joined)

                    # 3) Journal button inside PlaylistSelectDialog opens/raises Journal
                    console_calls: list[bool] = []
                    dlg = PlaylistSelectDialog(
                        app,
                        ch_meta,
                        mode="individual",
                        channel_base_url=ch_meta.url,
                        on_open_console=lambda: console_calls.append(True),
                    )
                    try:
                        app.update()
                        self.assertEqual(dlg.journal_btn.cget("text"), t("top.btn.console"))
                        dlg.journal_btn.invoke()
                        self.assertEqual(console_calls, [True])
                    finally:
                        dlg.destroy()
                        app.update()
                finally:
                    app.on_close(force=True)
        finally:
            set_language(prev_lang)

    def test_win32_modal_blocks_main_window_without_grab_set(self) -> None:
        import sys
        from types import SimpleNamespace
        from yt_sniper.ui.dialogs import DarkModal, _MODAL_LOCK_ATTR

        parent = SimpleNamespace()
        calls: list[tuple[object, bool]] = []
        grabs: list[str] = []

        m1 = SimpleNamespace(
            master=parent,
            grab_set=lambda: grabs.append("set1"),
            grab_release=lambda: grabs.append("rel1"),
        )
        m2 = SimpleNamespace(
            master=parent,
            grab_set=lambda: grabs.append("set2"),
            grab_release=lambda: grabs.append("rel2"),
        )

        # Windows path: ref-counted overlay on main window only, zero grab_set() and zero EnableWindow()
        with patch.object(sys, "platform", "win32"), \
             patch("yt_sniper.ui.dialogs._show_modal_overlay", side_effect=lambda w: calls.append((w, True))), \
             patch("yt_sniper.ui.dialogs._hide_modal_overlay", side_effect=lambda w: calls.append((w, False))):
            DarkModal._acquire_modal_block(m1)
            self.assertEqual(getattr(parent, _MODAL_LOCK_ATTR), 1)
            self.assertEqual(calls, [(parent, True)])
            self.assertEqual(grabs, [])

            # Nested modal increments depth without recreating overlay
            DarkModal._acquire_modal_block(m2)
            self.assertEqual(getattr(parent, _MODAL_LOCK_ATTR), 2)
            self.assertEqual(calls, [(parent, True)])
            self.assertEqual(grabs, [])

            # Closing inner modal leaves overlay active
            DarkModal._release_modal_block(m2)
            self.assertEqual(getattr(parent, _MODAL_LOCK_ATTR), 1)
            self.assertEqual(calls, [(parent, True)])

            # Closing outer modal removes overlay; repeated release is idempotent
            DarkModal._release_modal_block(m1)
            DarkModal._release_modal_block(m1)
            self.assertEqual(getattr(parent, _MODAL_LOCK_ATTR), 0)
            self.assertEqual(calls, [(parent, True), (parent, False)])

        # Non-Windows path: falls back to grab_set() / grab_release()
        m3 = SimpleNamespace(
            master=SimpleNamespace(),
            grab_set=lambda: grabs.append("set3"),
            grab_release=lambda: grabs.append("rel3"),
        )
        with patch.object(sys, "platform", "linux"):
            DarkModal._acquire_modal_block(m3)
            DarkModal._release_modal_block(m3)
        self.assertEqual(grabs, ["set3", "rel3"])

    def test_reveal_modal_chain_overlay_refcount_and_no_grab_set(self) -> None:
        import sys
        from yt_sniper.ui.dialogs import _MODAL_LOCK_ATTR, _MODAL_OVERLAY_ATTR

        with tempfile.TemporaryDirectory() as td:
            cfg = AppConfig(settings_path=Path(td) / "settings.json")
            cfg.set_language("en")
            app = YTSniperApp(cfg, start_hidden=True)
            try:
                app.update()
                with patch.object(sys, "platform", "win32"):
                    # 1) MissingDependenciesDialog acquires and releases overlay on main window without grab_set
                    md = MissingDependenciesDialog(app, ["yt-dlp"])
                    with patch.object(md, "grab_set") as mock_md_grab, \
                         patch.object(md, "wait_window", side_effect=lambda _w: (
                             self.assertEqual(getattr(app, _MODAL_LOCK_ATTR, 0), 1),
                             self.assertIsNotNone(getattr(app, _MODAL_OVERLAY_ATTR, None)),
                             md._finish("open_tools"),
                         )):
                        res = md.show()
                    self.assertEqual(res, "open_tools")
                    mock_md_grab.assert_not_called()
                    self.assertEqual(getattr(app, _MODAL_LOCK_ATTR, 0), 0)
                    self.assertIsNone(getattr(app, _MODAL_OVERLAY_ATTR, None))
                    self.assertIsNone(getattr(app, "_active_modal", None))

                    # 2) ToolsAndCookiesDialog is modeless (no overlay on main window)
                    tools_dlg = ToolsAndCookiesDialog(
                        app,
                        cfg,
                        app.engine,
                        app.ui_call,
                        app.log,
                        app._reload_environment,
                        lambda: False,
                        lambda _k: "cancel",
                    )
                    tools_dlg.show()
                    app.update()
                    self.assertEqual(getattr(app, _MODAL_LOCK_ATTR, 0), 0)
                    self.assertIsNone(getattr(app, _MODAL_OVERLAY_ATTR, None))

                    # 3) InstallComponentDialog opened from ToolsAndCookiesDialog blocks only ToolsAndCookiesDialog
                    inst_dlg = InstallComponentDialog(tools_dlg, "yt-dlp")
                    with patch.object(inst_dlg, "grab_set") as mock_inst_grab, \
                         patch.object(inst_dlg, "wait_window", side_effect=lambda _w: (
                             self.assertEqual(getattr(tools_dlg, _MODAL_LOCK_ATTR, 0), 1),
                             self.assertIsNotNone(getattr(tools_dlg, _MODAL_OVERLAY_ATTR, None)),
                             self.assertEqual(getattr(app, _MODAL_LOCK_ATTR, 0), 0),
                             inst_dlg._finish("cancel"),
                         )):
                        res_inst = inst_dlg.show()
                    self.assertEqual(res_inst, "cancel")
                    mock_inst_grab.assert_not_called()
                    self.assertEqual(getattr(tools_dlg, _MODAL_LOCK_ATTR, 0), 0)
                    self.assertIsNone(getattr(tools_dlg, _MODAL_OVERLAY_ATTR, None))
                    self.assertIsNone(getattr(tools_dlg, "_active_modal", None))

                    # 4) Exception during wait_window still releases overlay and clears _active_modal
                    inst_err = InstallComponentDialog(tools_dlg, "ffmpeg")
                    try:
                        with patch.object(inst_err, "grab_set") as mock_err_grab, \
                             patch.object(inst_err, "wait_window", side_effect=RuntimeError("boom")):
                            with self.assertRaises(RuntimeError):
                                inst_err.show()
                        mock_err_grab.assert_not_called()
                        self.assertEqual(getattr(tools_dlg, _MODAL_LOCK_ATTR, 0), 0)
                        self.assertIsNone(getattr(tools_dlg, _MODAL_OVERLAY_ATTR, None))
                        self.assertIsNone(getattr(tools_dlg, "_active_modal", None))
                    finally:
                        if inst_err.winfo_exists():
                            inst_err.destroy()

                    tools_dlg.destroy()
                    app.update()
            finally:
                try:
                    if not app._closing:
                        app.on_close(force=True)
                except Exception:
                    pass

    def test_standalone_journal_tailer_parent_pid_and_icon(self) -> None:
        import os
        from PIL import Image
        from yt_sniper.bridge import parse_cli_args
        from yt_sniper.config import get_journal_icon_path
        from yt_sniper.ui.journal_viewer import (
            JournalLogTailer,
            append_log_line,
            is_parent_process_alive,
            truncate_log_file,
        )

        # 1) Custom icon exists with multi-resolution sizes
        ico = get_journal_icon_path()
        self.assertIsNotNone(ico)
        assert ico is not None
        self.assertTrue(ico.is_file())
        with Image.open(ico) as im:
            self.assertEqual(im.size, (256, 256))

        # 2) CLI flags parse cleanly
        args = parse_cli_args(["--journal-viewer", "C:\\tmp\\s.log", "--parent-pid", "1234", "--lang", "uk"])
        self.assertEqual(args.journal_viewer, "C:\\tmp\\s.log")
        self.assertEqual(args.parent_pid, 1234)
        self.assertEqual(args.lang, "uk")

        # 3) Parent PID liveness check
        self.assertTrue(is_parent_process_alive(0))
        self.assertTrue(is_parent_process_alive(os.getpid()))
        self.assertFalse(is_parent_process_alive(99999999))

        # 4) Tailer reads incremental lines, preserves raw divider, detects clear/truncate
        with tempfile.TemporaryDirectory() as td:
            log_file = Path(td) / "session.log"
            tailer = JournalLogTailer(log_file)
            self.assertEqual(tailer.poll(), (False, []))

            append_log_line(log_file, "-" * 60)
            append_log_line(log_file, "[12:00:00] [ INFO] [translate] Page 1/2 (#1–#50) started")
            cleared, lines = tailer.poll()
            self.assertFalse(cleared)
            self.assertEqual(lines, ["-" * 60, "[12:00:00] [ INFO] [translate] Page 1/2 (#1–#50) started"])
            self.assertEqual(tailer.poll(), (False, []))

            truncate_log_file(log_file)
            cleared2, lines2 = tailer.poll()
            self.assertTrue(cleared2)
            self.assertEqual(lines2, [])

        # 5) Centered level badges and regex color-tag matching
        from yt_sniper.log_sanitizer import LogFormatter
        from yt_sniper.ui.journal_viewer import _line_tag

        fmt = LogFormatter()
        ok_line = fmt.format_line("[meta] Loaded: Example")
        assert ok_line is not None
        self.assertIn("[  OK ]", ok_line)
        self.assertEqual(_line_tag(ok_line), "ok")
        self.assertEqual(_line_tag("[12:00:00] [ INFO] hello"), None)
        self.assertEqual(_line_tag("[12:00:00] [ WARN] caution"), "warn")
        self.assertEqual(_line_tag("[12:00:00] [ ERR ] boom"), "error")
        self.assertEqual(_line_tag("[12:00:00] [ERROR] boom"), "error")
        self.assertEqual(_line_tag("ERROR: yt-dlp failed"), "error")
        self.assertEqual(_line_tag("Traceback (most recent call last):"), "error")
        self.assertEqual(_line_tag("-" * 60), "sep")

        # 6) Export filename formatting, UTF-8 export helper, and locale keys
        from datetime import datetime
        from yt_sniper.config import get_locales_dir
        from yt_sniper.i18n import SUPPORTED_CODES
        from yt_sniper.ui.journal_viewer import build_export_filename, export_journal_text

        fixed_dt = datetime(2026, 12, 27, 16, 20, 5)
        self.assertEqual(build_export_filename(".log", fixed_dt), "yt-sniper-journal-20261227-162005.log")
        self.assertEqual(build_export_filename("txt", fixed_dt), "yt-sniper-journal-20261227-162005.txt")
        with tempfile.TemporaryDirectory() as td:
            out_log = Path(td) / "sub" / "journal.log"
            sample = "[12:00:00] [ INFO] Привіт світ\n"
            export_journal_text(out_log, sample)
            self.assertEqual(out_log.read_text(encoding="utf-8"), sample)
        locales_dir = get_locales_dir()
        for code in SUPPORTED_CODES:
            data = json.loads((locales_dir / f"{code}.json").read_text(encoding="utf-8"))
            for key in (
                "queue.log.export",
                "queue.log.export_log",
                "queue.log.export_txt",
                "queue.log.exported",
                "queue.log.filter_all",
                "queue.log.filter_errors",
                "queue.log.filter_warnings",
            ):
                self.assertIn(key, data, f"{key} missing in {code}.json")
                self.assertTrue(str(data[key]).strip())

        # 7) Display path shortening, filter matching, and real tk.Text configuration (no invalid lmargin options)
        import customtkinter as ctk
        from yt_sniper.ui.journal_viewer import (
            _configure_journal_textbox,
            _format_display_line,
            _matches_log_filter,
        )

        self.assertEqual(
            _format_display_line(r"[12:00:00] [ INFO] C:\Users\Alice\Videos\clip.mkv"),
            r"[12:00:00] [ INFO] %USERPROFILE%\Videos\clip.mkv",
        )
        self.assertEqual(
            _format_display_line("[12:00:00] [ INFO] C:/Users/Bob/Downloads/a.mp4"),
            "[12:00:00] [ INFO] %USERPROFILE%/Downloads/a.mp4",
        )
        info_line = "[12:00:00] [ INFO] started"
        warn_line = "[12:00:00] [ WARN] retry"
        err_line = "[12:00:00] [ERROR] failed"
        self.assertTrue(_matches_log_filter(info_line, "all"))
        self.assertFalse(_matches_log_filter(info_line, "errors"))
        self.assertFalse(_matches_log_filter(info_line, "warnings"))
        self.assertTrue(_matches_log_filter(warn_line, "warnings"))
        self.assertFalse(_matches_log_filter(warn_line, "errors"))
        self.assertTrue(_matches_log_filter(err_line, "errors"))
        self.assertFalse(_matches_log_filter(err_line, "warnings"))

        tb_root = ctk.CTk()
        tb_root.withdraw()
        try:
            tb = ctk.CTkTextbox(tb_root, wrap="word")
            _configure_journal_textbox(tb._textbox)
            self.assertEqual(str(tb._textbox.tag_cget("body", "lmargin2")), "24")
            self.assertEqual(str(tb._textbox.tag_cget("error", "lmargin2")), "24")
            self.assertEqual(str(tb._textbox.tag_cget("warn", "lmargin2")), "24")
            self.assertEqual(str(tb._textbox.tag_cget("ok", "lmargin2")), "24")
            self.assertEqual(str(tb._textbox.tag_cget("sep", "lmargin2")), "0")
            self.assertEqual(str(tb._textbox.cget("padx")), "12")
            self.assertEqual(str(tb._textbox.cget("pady")), "10")
        finally:
            tb_root.destroy()

    def test_media_dropdown_prefers_downward_and_clamps_height(self) -> None:
        from types import SimpleNamespace
        from yt_sniper.ui.media_card import _MediaDropdownBase

        idle_calls: list[str] = []
        placed: list[tuple[float, float]] = []
        configured: list[tuple[int, int]] = []
        lifted: list[bool] = []

        def make_fake_dd(btn_y: int, btn_h: int, root_h: int, scale: float = 1.0):
            root = SimpleNamespace(
                winfo_rootx=lambda: 100,
                winfo_rooty=lambda: 100,
                winfo_width=lambda: 900,
                winfo_height=lambda: root_h,
                winfo_x=lambda: 100,
                winfo_y=lambda: 100,
                update_idletasks=lambda: idle_calls.append("root"),
            )
            popup = SimpleNamespace(
                configure=lambda width, height: configured.append((width, height)),
                place=lambda x, y: placed.append((x, y)),
                lift=lambda: lifted.append(True),
                place_forget=lambda: None,
                winfo_exists=lambda: True,
            )
            dd = SimpleNamespace(
                _ensure_root_bindings=lambda _r: None,
                _get_scale=lambda: scale,
                close_popup=lambda: None,
                _set_chevron_open=lambda _o: None,
                _cached_size=(0, 0),
                _is_open=False,
                _open_root_geom=None,
                _popup=popup,
                winfo_toplevel=lambda: root,
                winfo_rootx=lambda: 150,
                winfo_rooty=lambda: 100 + btn_y,
                winfo_height=lambda: btn_h,
                update_idletasks=lambda: idle_calls.append("btn"),
            )
            return dd, popup

        prev_active = _MediaDropdownBase._active_instance
        _MediaDropdownBase._active_instance = None
        try:
            # 1) Tight below (200 px available >= 120 px): stays BELOW and clamps height instead of flipping up
            dd1, p1 = make_fake_dd(btn_y=360, btn_h=32, root_h=608, scale=1.0)
            _MediaDropdownBase._place_popup(dd1, p1, 260, 296)
            self.assertEqual(idle_calls, ["btn", "root"])
            self.assertEqual(placed[-1], (50.0, 396.0))
            self.assertEqual(configured[-1], (260, 200))
            self.assertTrue(lifted[-1])

            # 2) Genuinely cramped below (80 px available < 120 px) with ample room above: flips UPWARD
            idle_calls.clear()
            dd2, p2 = make_fake_dd(btn_y=512, btn_h=32, root_h=636, scale=1.0)
            _MediaDropdownBase._place_popup(dd2, p2, 260, 240)
            self.assertEqual(idle_calls, ["btn", "root"])
            self.assertEqual(placed[-1], (50.0, 268.0))
            self.assertEqual(configured[-1], (260, 240))

            # 3) Plenty of room below: stays below with full logical height
            idle_calls.clear()
            dd3, p3 = make_fake_dd(btn_y=200, btn_h=32, root_h=700, scale=1.0)
            _MediaDropdownBase._place_popup(dd3, p3, 260, 296)
            self.assertEqual(placed[-1], (50.0, 236.0))
            self.assertEqual(configured[-1], (260, 296))
        finally:
            _MediaDropdownBase._active_instance = prev_active

    def test_light_theme_tokens_persistence_chevrons_and_journal_sync(self) -> None:
        import customtkinter as ctk
        from yt_sniper.bridge import parse_cli_args
        from yt_sniper.config import get_locales_dir
        from yt_sniper.i18n import SUPPORTED_CODES
        from yt_sniper.theme import THEMES, get_focus_ring_color, read_theme_from_settings, set_theme
        from yt_sniper.ui.journal_viewer import _configure_journal_textbox

        try:
            # 1) Token completeness & high-contrast Light focus ring
            dark_keys = set(THEMES["dark"].keys())
            light_keys = set(THEMES["light"].keys())
            self.assertEqual(dark_keys, light_keys)
            for mode in ("dark", "light"):
                for k, v in THEMES[mode].items():
                    self.assertRegex(v, r"^#[0-9A-Fa-f]{6}$", f"Invalid hex for {mode}.{k}: {v}")
            self.assertNotEqual(THEMES["light"]["focus_ring"].lower(), "#ffffff")

            # 2) All 9 locale JSON files define theme, follow_windows_theme, & Settings rename keys
            locales_dir = get_locales_dir()
            for code in SUPPORTED_CODES:
                data = json.loads((locales_dir / f"{code}.json").read_text(encoding="utf-8"))
                for key in (
                    "dialog.tools.section_appearance",
                    "dialog.tools.appearance_desc",
                    "dialog.tools.follow_windows_theme",
                ):
                    self.assertIn(key, data, f"{key} missing in {code}.json")
                    self.assertTrue(str(data[key]).strip())
                self.assertNotIn("dialog.tools.theme_label", data)
                self.assertNotIn("dialog.tools.theme_dark", data)
                self.assertNotIn("dialog.tools.theme_light", data)
                self.assertNotIn("top.tooltip.theme_to_light", data)
                self.assertNotIn("top.tooltip.theme_to_dark", data)
                self.assertEqual(data["top.btn.tools_cookies"], data["dialog.tools.title"])
                self.assertNotIn("Tools & Cookies", data["top.btn.tools_cookies"])
                self.assertNotIn("Tools & Cookies", data["dialog.missing_deps.btn_open_tools"])

            # 2b) Light splash asset exists at 520x240 and get_splash_path resolves both modes
            from PIL import Image
            from yt_sniper.config import get_splash_path
            from yt_sniper.theme import resolve_startup_theme

            sp_dark = get_splash_path("dark")
            sp_light = get_splash_path("light")
            self.assertIsNotNone(sp_dark)
            self.assertIsNotNone(sp_light)
            assert sp_dark is not None and sp_light is not None
            self.assertEqual(sp_dark.name, "splash.png")
            self.assertEqual(sp_light.name, "splash_light.png")
            with Image.open(sp_light) as im_sp:
                self.assertEqual(im_sp.size, (520, 240))

            # 3) CLI args for Journal theme sync parse cleanly
            args = parse_cli_args([
                "--journal-viewer", "C:\\tmp\\s.log",
                "--parent-pid", "42",
                "--lang", "uk",
                "--theme", "light",
                "--settings-path", "C:\\tmp\\settings.json",
            ])
            self.assertEqual(args.theme, "light")
            self.assertEqual(args.settings_path, "C:\\tmp\\settings.json")

            # 4) follow_system_theme default (True), OS sync, and manual override
            with tempfile.TemporaryDirectory() as td:
                s_path = Path(td) / "settings.json"
                with patch("yt_sniper.config.detect_windows_app_theme", return_value="light"), \
                     patch("yt_sniper.theme.detect_windows_app_theme", return_value="light"):
                    cfg_first = AppConfig(settings_path=s_path)
                    self.assertTrue(cfg_first.follow_system_theme)
                    self.assertEqual(cfg_first.theme, "light")
                    self.assertEqual(resolve_startup_theme(s_path), "light")
                    cfg_first.set_language("en")
                    self.assertTrue(json.loads(s_path.read_text(encoding="utf-8"))["follow_system_theme"])
                    self.assertEqual(resolve_startup_theme(s_path), "light")

                with patch("yt_sniper.config.detect_windows_app_theme", return_value="dark"), \
                     patch("yt_sniper.theme.detect_windows_app_theme", return_value="dark"):
                    cfg_first_dark = AppConfig(settings_path=s_path)
                    self.assertTrue(cfg_first_dark.follow_system_theme)
                    self.assertEqual(cfg_first_dark.theme, "dark")
                    self.assertEqual(resolve_startup_theme(s_path), "dark")

                # Manual choice disables follow_system_theme and overrides OS detection
                cfg = AppConfig(settings_path=s_path)
                cfg.set_theme("light", disable_follow=True)
                self.assertFalse(cfg.follow_system_theme)
                self.assertEqual(read_theme_from_settings(s_path), "light")
                with patch("yt_sniper.config.detect_windows_app_theme", return_value="dark"), \
                     patch("yt_sniper.theme.detect_windows_app_theme", return_value="dark"):
                    cfg2 = AppConfig(settings_path=s_path)
                    self.assertFalse(cfg2.follow_system_theme)
                    self.assertEqual(cfg2.theme, "light")
                    self.assertEqual(resolve_startup_theme(s_path), "light")

                cfg2.set_follow_system_theme(True)
                cfg2.set_theme("dark", disable_follow=False)
                app = YTSniperApp(cfg2, start_hidden=True)
                try:
                    app.update()
                    tb_btn = app.top_bar.theme_btn
                    self.assertEqual(int(tb_btn.cget("width")), 30)
                    self.assertEqual(int(tb_btn.cget("height")), 30)
                    self.assertIs(tb_btn.cget("image"), app.top_bar._moon_icon)
                    self.assertFalse(hasattr(app.top_bar, "_theme_tooltip"))

                    # _HoverTooltip uses compact padding and keeps showing when pointer stays inside target
                    tip = app.top_bar._tools_tooltip
                    tip._show()
                    self.assertIsNotNone(tip._win)
                    inner = tip._win.winfo_children()[0]
                    self.assertEqual(int(inner.cget("padx")), 6)
                    self.assertEqual(int(inner.cget("pady")), 3)
                    with patch.object(tip, "_pointer_over_target", return_value=True):
                        tip._check_leave_hide()
                        self.assertIsNotNone(tip._win)
                    tip.hide()

                    lm = app.top_bar.lang_menu
                    vm = app.media_card.video_menu
                    dark_lang_chev = lm._chev_closed
                    dark_vid_chev = vm._chev_closed
                    self.assertEqual(get_focus_ring_color().lower(), "#ffffff")

                    # OS theme poll updates live when follow_system_theme is True
                    app._closing = False
                    app._start_hidden = False
                    with patch("yt_sniper.ui.app.detect_windows_app_theme", return_value="light"):
                        app._poll_windows_theme()
                    app._start_hidden = True
                    app.update()
                    self.assertEqual(cfg2.theme, "light")
                    self.assertTrue(cfg2.follow_system_theme)
                    self.assertIs(tb_btn.cget("image"), app.top_bar._sun_icon)

                    # Click square top-bar sun button -> switches to Dark and disables follow_system_theme
                    tb_btn.invoke()
                    app.update()
                    self.assertEqual(cfg2.theme, "dark")
                    self.assertFalse(cfg2.follow_system_theme)
                    self.assertIs(tb_btn.cget("image"), app.top_bar._moon_icon)

                    # Re-enable Follow Windows theme -> syncs to mocked OS theme ("light")
                    with patch("yt_sniper.config.detect_windows_app_theme", return_value="light"):
                        app._on_follow_theme_changed(True)
                    app.update()
                    self.assertTrue(cfg2.follow_system_theme)
                    self.assertEqual(cfg2.theme, "light")
                    self.assertIs(tb_btn.cget("image"), app.top_bar._sun_icon)

                    # Settings dialog moves theme controls into the Appearance card (no header theme toggle)
                    dlg = ToolsAndCookiesDialog(
                        app,
                        cfg2,
                        app.engine,
                        app.ui_call,
                        app.log,
                        app._reload_environment,
                        lambda: False,
                        lambda _k: "cancel",
                        on_theme_changed=app._on_theme_changed,
                        on_follow_theme_changed=app._on_follow_theme_changed,
                    )
                    app._tools_dialog = dlg
                    dlg.show()
                    app.update()
                    self.assertFalse(hasattr(dlg, "theme_frame"))
                    self.assertFalse(hasattr(dlg, "theme_dark_btn"))
                    self.assertFalse(hasattr(dlg, "theme_light_btn"))
                    self.assertIn(dlg.follow_theme_switch, dlg._get_focus_order())

                    # Toggling Follow Windows theme off via Appearance card persists preference
                    dlg._follow_theme_var.set(0)
                    dlg._on_follow_theme_toggled()
                    app.update()
                    self.assertFalse(cfg2.follow_system_theme)

                    # Switch to Dark then Light via top-bar button while Settings dialog is open
                    tb_btn.invoke()
                    app.update()
                    self.assertEqual(cfg2.theme, "dark")
                    self.assertIs(tb_btn.cget("image"), app.top_bar._moon_icon)

                    tb_btn.invoke()
                    app.update()
                    self.assertEqual(cfg2.theme, "light")
                    self.assertEqual(THEME["bg"], THEMES["light"]["bg"])
                    self.assertEqual(get_focus_ring_color(), THEMES["light"]["focus_ring"])
                    self.assertIsNot(lm._chev_closed, dark_lang_chev)
                    self.assertIsNot(vm._chev_closed, dark_vid_chev)
                    # Disabled media chevron remains hidden
                    self.assertEqual(vm.cget("state"), "disabled")
                    self.assertEqual(vm._chev_lbl.winfo_manager(), "")

                    # Light-mode secondary & disabled button contrast check
                    self.assertEqual(app.url_bar.fetch_btn.cget("text_color"), THEMES["light"]["on_secondary"])
                    self.assertEqual(app.url_bar.fetch_btn.cget("text_color_disabled"), THEMES["light"]["disabled_text"])
                    from yt_sniper.models import VideoMetadata
                    from yt_sniper.ui.dialogs import PlaylistModeDialog

                    pm = PlaylistModeDialog(
                        app,
                        VideoMetadata(
                            url="https://www.youtube.com/playlist?list=PLtest123",
                            title="Test PL",
                            channel="Test",
                            duration_text="10:00",
                            duration_seconds=600,
                            thumbnail_url=None,
                            video_options=[],
                            audio_options=[],
                            has_separate_audio=False,
                            is_playlist=True,
                            entry_count=2,
                            playlist_kind="playlist",
                        ),
                    )
                    try:
                        self.assertEqual(pm.cancel_btn.cget("text_color"), THEMES["light"]["on_secondary"])
                        self.assertEqual(pm.individual_btn.cget("text_color"), THEMES["light"]["on_secondary"])
                        self.assertEqual(pm.batch_btn.cget("text_color"), THEMES["light"]["on_accent"])
                    finally:
                        pm.destroy()

                    # Journal textbox applies Light-mode high-contrast log colors cleanly
                    tb = ctk.CTkTextbox(app, wrap="word")
                    _configure_journal_textbox(tb._textbox)
                    self.assertEqual(str(tb._textbox.tag_cget("ok", "foreground")), THEMES["light"]["log_ok"])
                    self.assertEqual(str(tb._textbox.tag_cget("warn", "foreground")), THEMES["light"]["log_warn"])
                    self.assertEqual(str(tb._textbox.tag_cget("error", "foreground")), THEMES["light"]["log_error"])
                    self.assertEqual(str(tb._textbox.tag_cget("sep", "foreground")), THEMES["light"]["log_sep"])
                    tb.destroy()

                    # Switch back to Dark mode live
                    tb_btn.invoke()
                    app.update()
                    self.assertEqual(cfg2.theme, "dark")
                    self.assertEqual(THEME["bg"], THEMES["dark"]["bg"])
                    self.assertEqual(get_focus_ring_color().lower(), "#ffffff")

                    dlg.destroy()
                finally:
                    try:
                        if not app._closing:
                            app.on_close(force=True)
                    except Exception:
                        pass
        finally:
            set_theme("dark")
            ctk.set_appearance_mode("dark")

    def test_new_settings_persistence_clamping_and_engine_flags(self) -> None:
        from yt_sniper.config import (
            DEFAULT_CLIPBOARD_HISTORY_DEPTH,
            DEFAULT_DOWNLOAD_ACCELERATION,
            DEFAULT_FILENAME_TEMPLATE,
            DEFAULT_PLAYLIST_PREVIEW_LIMIT,
            DEFAULT_SPONSORBLOCK_CATEGORIES,
            ensure_ytdlp_ext,
            normalize_download_acceleration,
            normalize_filename_template,
            normalize_speed_limit,
            normalize_sponsorblock_categories,
        )
        from yt_sniper.ui.url_bar import UrlBar

        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            sp = tmp_path / "settings.json"
            cfg = AppConfig(settings_path=sp)

            # Defaults
            self.assertEqual(cfg.clipboard_history_depth, DEFAULT_CLIPBOARD_HISTORY_DEPTH)
            self.assertEqual(cfg.playlist_preview_limit, DEFAULT_PLAYLIST_PREVIEW_LIMIT)
            self.assertEqual(cfg.filename_template, DEFAULT_FILENAME_TEMPLATE)
            self.assertEqual(cfg.download_acceleration, DEFAULT_DOWNLOAD_ACCELERATION)
            self.assertEqual(cfg.speed_limit, "")
            self.assertEqual(cfg.sponsorblock_categories, list(DEFAULT_SPONSORBLOCK_CATEGORIES))

            # Clamping & normalization
            self.assertEqual(cfg.set_clipboard_history_depth(0), 1)
            self.assertEqual(cfg.set_clipboard_history_depth(999), 100)
            self.assertEqual(cfg.set_clipboard_history_depth(42), 42)
            self.assertEqual(cfg.set_playlist_preview_limit(-5), 1)
            self.assertEqual(cfg.set_playlist_preview_limit(1200), 500)
            self.assertEqual(cfg.set_playlist_preview_limit(120), 120)

            self.assertEqual(DEFAULT_FILENAME_TEMPLATE, "%(title)s")
            self.assertEqual(ensure_ytdlp_ext("%(title)s"), "%(title)s.%(ext)s")
            self.assertEqual(ensure_ytdlp_ext("%(title)s.%(ext)s"), "%(title)s.%(ext)s")
            self.assertEqual(normalize_filename_template(""), DEFAULT_FILENAME_TEMPLATE)
            self.assertEqual(normalize_filename_template("../evil/%(title)s.%(ext)s"), DEFAULT_FILENAME_TEMPLATE)
            self.assertEqual(normalize_filename_template("%(title.%(ext)s"), DEFAULT_FILENAME_TEMPLATE)
            self.assertEqual(cfg.set_filename_template("%(uploader)s - %(title)s [%(id)s]"), "%(uploader)s - %(title)s [%(id)s]")

            self.assertEqual(normalize_download_acceleration("auto"), "normal")
            self.assertEqual(normalize_download_acceleration("bogus"), "normal")
            self.assertEqual(cfg.set_download_acceleration("conservative"), "conservative")

            self.assertEqual(normalize_speed_limit(""), "")
            self.assertEqual(normalize_speed_limit("0"), "")
            self.assertEqual(normalize_speed_limit("-5M"), "")
            self.assertEqual(normalize_speed_limit("500 kb/s"), "500K")
            self.assertEqual(normalize_speed_limit("2.5MB/s"), "2.5M")
            self.assertEqual(cfg.set_speed_limit("5M"), "5M")

            self.assertEqual(normalize_sponsorblock_categories(["sponsor", "music_offtopic", "interaction", "sponsor"]), ["sponsor", "interaction"])
            self.assertEqual(normalize_sponsorblock_categories([]), [])
            self.assertEqual(cfg.set_sponsorblock_categories(["interaction"]), ["interaction"])

            # Persistence round-trip
            cfg2 = AppConfig(settings_path=sp)
            self.assertEqual(cfg2.clipboard_history_depth, 42)
            self.assertEqual(cfg2.playlist_preview_limit, 120)
            self.assertEqual(cfg2.filename_template, "%(uploader)s - %(title)s [%(id)s]")
            self.assertEqual(cfg2.download_acceleration, "conservative")
            self.assertEqual(cfg2.speed_limit, "5M")
            self.assertEqual(cfg2.sponsorblock_categories, ["interaction"])

            # Engine command generation
            fake_ytdlp = tmp_path / "yt-dlp.exe"
            fake_aria2c = tmp_path / "aria2c.exe"
            fake_ytdlp.write_bytes(b"")
            fake_aria2c.write_bytes(b"")
            cfg2.yt_dlp_path = fake_ytdlp
            cfg2.yt_dlp_source = "local"
            cfg2.aria2c_path = fake_aria2c
            cfg2.aria2c_source = "local"
            fake_env = EnvironmentStatus(
                yt_dlp_ok=True, ffmpeg_ok=True, ffprobe_ok=True,
                cookies_ok=False, cookies_path=tmp_path / "cookies.txt",
                base_dir=tmp_path, aria2c_ok=True, deno_ok=False,
            )
            engine = YTDLPEngine(cfg2)
            job = DownloadJob(
                job_id="settings-test",
                url="https://youtu.be/abc12345678",
                title="Localized Title",
                video_option=VideoFormatOption("1080p", 1080, 30, "137", "137"),
                selected_audios=[AudioTrackOption("English", "en", "Original", "140", "140")],
                keep_mkv=True,
                remove_sponsors=True,
                localize_title=True,
            )
            with patch.object(cfg2, "check_environment", return_value=fake_env):
                # Metadata playlist preview limit from config
                meta_cmd = engine.build_metadata_command("https://www.youtube.com/playlist?list=PL1234567890")
                self.assertIn("--playlist-end", meta_cmd)
                self.assertEqual(meta_cmd[meta_cmd.index("--playlist-end") + 1], "120")

                # conservative -> 4 threads, aria2c enabled, speed limit on both yt-dlp & aria2c, custom template, interaction SB
                cmd_cons = engine.build_download_command(job, has_separate_audio=True, staging_dir=tmp_path / "st")
                self.assertEqual(cmd_cons[cmd_cons.index("--concurrent-fragments") + 1], "4")
                self.assertIn("--downloader", cmd_cons)
                aria_cons = cmd_cons[cmd_cons.index("--downloader-args") + 1]
                self.assertIn("-x 4 -s 4", aria_cons)
                self.assertIn("--max-download-limit=5M", aria_cons)
                self.assertEqual(cmd_cons[cmd_cons.index("--limit-rate") + 1], "5M")
                self.assertEqual(cmd_cons[cmd_cons.index("-o") + 1], "%(uploader)s - Localized Title [%(id)s].%(ext)s")
                self.assertEqual(cmd_cons[cmd_cons.index("--sponsorblock-remove") + 1], "interaction")

                # off -> no aria2c
                cfg2.set_download_acceleration("off")
                cmd_off = engine.build_download_command(job, has_separate_audio=True, staging_dir=tmp_path / "st")
                self.assertNotIn("--downloader", cmd_off)
                self.assertNotIn("--downloader-args", cmd_off)

                # normal -> 8 threads; max -> 16 threads; resume -> capped at 4
                cfg2.set_download_acceleration("normal")
                cmd_norm = engine.build_download_command(job, has_separate_audio=True, staging_dir=tmp_path / "st")
                self.assertIn("-x 8 -s 8", cmd_norm[cmd_norm.index("--downloader-args") + 1])

                cfg2.set_download_acceleration("max")
                cmd_max = engine.build_download_command(job, has_separate_audio=True, staging_dir=tmp_path / "st")
                self.assertIn("-x 16 -s 16", cmd_max[cmd_max.index("--downloader-args") + 1])
                job.is_resuming = True
                cmd_res = engine.build_download_command(job, has_separate_audio=True, staging_dir=tmp_path / "st")
                self.assertIn("-x 4 -s 4", cmd_res[cmd_res.index("--downloader-args") + 1])
                job.is_resuming = False

                # Empty SponsorBlock categories -> omit flag even when remove_sponsors=True
                cfg2.set_sponsorblock_categories([])
                cmd_no_sb = engine.build_download_command(job, has_separate_audio=True, staging_dir=tmp_path / "st")
                self.assertNotIn("--sponsorblock-remove", cmd_no_sb)

            # UrlBar passes configured clipboard_history_depth
            root = tk.Tk()
            root.withdraw()
            try:
                bar = UrlBar(root, lambda _u: None, app_config=cfg2)
                with patch("yt_sniper.ui.url_bar.get_clipboard_text", return_value="plain text"), \
                     patch("yt_sniper.ui.url_bar.get_latest_url_from_clipboard_history", return_value=None) as mock_hist:
                    bar.paste_and_fetch()
                mock_hist.assert_called_once_with(max_items=42)
            finally:
                root.destroy()

    def test_cookies_validator_states_and_guide_dialog(self) -> None:
        import customtkinter as ctk
        from yt_sniper.config import validate_cookies_file
        from yt_sniper.theme import set_theme
        from yt_sniper.ui.dialogs import CookieGuideDialog

        now_ts = 1_800_000_000.0
        with tempfile.TemporaryDirectory() as td:
            tmp_path = Path(td)
            missing_ck = tmp_path / "missing.txt"
            self.assertEqual(validate_cookies_file(missing_ck, now=now_ts), "not_set")
            self.assertEqual(validate_cookies_file(missing_ck, cleared=True, now=now_ts), "not_set")

            empty_ck = tmp_path / "empty.txt"
            empty_ck.write_text("", encoding="utf-8")
            self.assertEqual(validate_cookies_file(empty_ck, now=now_ts), "invalid")

            malformed_ck = tmp_path / "bad.txt"
            malformed_ck.write_text("not a netscape cookie file\n", encoding="utf-8")
            self.assertEqual(validate_cookies_file(malformed_ck, now=now_ts), "invalid")

            expired_ck = tmp_path / "expired.txt"
            expired_ck.write_text(
                ".youtube.com\tTRUE\t/\tTRUE\t1000\tSAPISID\tabc\n", encoding="utf-8"
            )
            self.assertEqual(validate_cookies_file(expired_ck, now=now_ts), "invalid")

            valid_ck = tmp_path / "valid.txt"
            valid_ck.write_text(
                "# Netscape HTTP Cookie File\n"
                "#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t1999999999\t__Secure-3PSID\txyz\n",
                encoding="utf-8",
            )
            self.assertEqual(validate_cookies_file(valid_ck, now=now_ts), "valid")

            session_ck = tmp_path / "session.txt"
            session_ck.write_text(
                ".youtube.com\tTRUE\t/\tTRUE\t0\tSID\tsessval\n", encoding="utf-8"
            )
            self.assertEqual(validate_cookies_file(session_ck, now=now_ts), "valid")

            # Verify all 9 locales contain every new Settings + CookieGuide key
            new_keys = (
                "dialog.tools.tab_general",
                "dialog.tools.tab_downloads",
                "dialog.tools.tab_components",
                "dialog.tools.tab_bridge",
                "dialog.tools.section_clipboard_history",
                "dialog.tools.clipboard_history_desc",
                "dialog.tools.section_playlist_limit",
                "dialog.tools.playlist_limit_note",
                "dialog.tools.section_filename_template",
                "dialog.tools.filename_preview",
                "dialog.tools.chip_title",
                "dialog.tools.chip_uploader",
                "dialog.tools.chip_date",
                "dialog.tools.chip_id",
                "dialog.tools.chip_resolution",
                "dialog.tools.section_acceleration",
                "dialog.tools.accel_off",
                "dialog.tools.accel_conservative",
                "dialog.tools.accel_normal",
                "dialog.tools.accel_max",
                "dialog.tools.section_speed_limit",
                "dialog.tools.speed_unlimited",
                "dialog.tools.speed_unit_kb",
                "dialog.tools.speed_unit_mb",
                "dialog.tools.section_sponsorblock",
                "dialog.tools.sb_sponsor",
                "dialog.tools.sb_selfpromo",
                "dialog.tools.sb_interaction",
                "dialog.tools.cookies_status_valid",
                "dialog.tools.cookies_status_invalid",
                "dialog.tools.cookies_status_not_set",
                "dialog.cookies_guide.title",
                "dialog.cookies_guide.step1_heading",
                "dialog.cookies_guide.step1_body",
                "dialog.cookies_guide.btn_got_it",
                "dialog.cookies_guide.btn_get_temp",
                "dialog.cookies_guide.btn_get_perm",
                "dialog.cookies_guide.temp_heading",
                "dialog.cookies_guide.temp_steps",
                "dialog.cookies_guide.privacy_note",
                "dialog.cookies_guide.temp_warning",
                "dialog.cookies_guide.perm_heading",
                "dialog.cookies_guide.perm_steps",
                "dialog.cookies_guide.btn_back",
                "dialog.cookies_guide.btn_choose_file",
                "dialog.tools.btn_reset",
                "dialog.tools.btn_reset_all",
                "dialog.tools.reset_all_done",
                "dialog.tools.reset_setting_tooltip",
                "dialog.tools.btn_refreshed",
            )
            loc_dir = get_locales_dir()
            for code in SUPPORTED_CODES:
                fname = "pt_BR.json" if code == "pt-BR" else f"{code}.json"
                data = json.loads((loc_dir / fname).read_text(encoding="utf-8"))
                for key in new_keys:
                    self.assertIn(key, data, f"{key} missing in {fname}")
                    self.assertTrue(str(data[key]).strip(), f"{key} empty in {fname}")
                self.assertIn("https://www.youtube.com/robots.txt", data["dialog.cookies_guide.perm_steps"])

            # 4-tab ToolsAndCookiesDialog + 3-state cookies badges + CookieGuideDialog navigation
            set_language("en")
            set_theme("dark")
            cfg = AppConfig(settings_path=tmp_path / "settings.json")
            app = YTSniperApp(cfg, start_hidden=True)
            try:
                dlg = ToolsAndCookiesDialog(
                    app,
                    cfg,
                    app.engine,
                    app.ui_call,
                    app.log,
                    cfg.check_environment,
                    lambda: "valid",
                    lambda _k: "cancel",
                )
                try:
                    # 4 tabs exist in order; Update yt-dlp & feedback_lbl removed from footer, Reset all added
                    self.assertEqual(list(dlg._tab_titles.keys()), ["general", "downloads", "components", "bridge"])
                    self.assertFalse(hasattr(dlg, "update_btn"))
                    self.assertFalse(hasattr(dlg, "feedback_lbl"))
                    self.assertTrue(hasattr(dlg, "reset_all_btn"))

                    # Refresh Status flashes green "Updated!" and restores back to default
                    dlg._refresh_clicked()
                    self.assertEqual(dlg.refresh_btn.cget("text"), t("dialog.tools.btn_refreshed"))
                    self.assertEqual(dlg.refresh_btn.cget("fg_color"), THEME["success"])
                    self.assertIsNotNone(dlg._refresh_flash_after_id)
                    dlg._restore_refresh_btn()
                    self.assertEqual(dlg.refresh_btn.cget("text"), t("dialog.tools.btn_refresh"))
                    self.assertEqual(dlg.refresh_btn.cget("fg_color"), THEME["secondary"])
                    self.assertIsNone(dlg._refresh_flash_after_id)
                    # All 7 per-card reset buttons start hidden at default values
                    expected_reset_keys = (
                        "appearance",
                        "clipboard",
                        "playlist_limit",
                        "filename",
                        "acceleration",
                        "speed",
                        "sponsorblock",
                    )
                    self.assertEqual(set(dlg._card_reset_buttons.keys()), set(expected_reset_keys))
                    for rk in expected_reset_keys:
                        self.assertEqual(dlg._card_reset_buttons[rk].winfo_manager(), "")

                    # Cookie status pill states
                    env_base = dict(yt_dlp_ok=True, ffmpeg_ok=True, ffprobe_ok=True, base_dir=tmp_path, aria2c_ok=True, deno_ok=True)
                    dlg._apply_env_status(EnvironmentStatus(cookies_ok=True, cookies_path=valid_ck, cookies_status="valid", **env_base))
                    self.assertEqual(dlg.cookies_pill.cget("text"), t("dialog.tools.cookies_status_valid"))
                    self.assertEqual(dlg.cookies_pill.cget("fg_color"), THEME["success"])
                    dlg._apply_env_status(EnvironmentStatus(cookies_ok=False, cookies_path=expired_ck, cookies_status="invalid", **env_base))
                    self.assertEqual(dlg.cookies_pill.cget("text"), t("dialog.tools.cookies_status_invalid"))
                    self.assertEqual(dlg.cookies_pill.cget("fg_color"), THEME["error"])
                    dlg._apply_env_status(EnvironmentStatus(cookies_ok=False, cookies_path=missing_ck, cookies_status="not_set", **env_base))
                    self.assertEqual(dlg.cookies_pill.cget("text"), t("dialog.tools.cookies_status_not_set"))
                    self.assertEqual(dlg.cookies_pill.cget("fg_color"), THEME["secondary"])

                    # Downloads tab controls persist cleanly & show contextual per-card reset buttons
                    dlg.select_tab("downloads")
                    dlg._select_acceleration("max")
                    self.assertEqual(cfg.download_acceleration, "max")
                    self.assertEqual(dlg._card_reset_buttons["acceleration"].winfo_manager(), "grid")
                    dlg.speed_limit_entry.insert(0, "10")
                    dlg._select_speed_unit("M")
                    self.assertEqual(cfg.speed_limit, "10M")
                    self.assertEqual(dlg._card_reset_buttons["speed"].winfo_manager(), "grid")
                    dlg._sb_vars["interaction"].set(True)
                    dlg._on_sb_changed()
                    self.assertEqual(cfg.sponsorblock_categories, ["sponsor", "selfpromo", "interaction"])
                    self.assertEqual(dlg._card_reset_buttons["sponsorblock"].winfo_manager(), "grid")
                    dlg._insert_filename_token("%(uploader)s")
                    self.assertEqual(cfg.filename_template, "%(title)s - %(uploader)s")
                    self.assertEqual(dlg._card_reset_buttons["filename"].winfo_manager(), "grid")
                    self.assertIn("YT-Sniper", dlg.filename_preview_lbl.cget("text"))
                    self.assertIn(".mkv", dlg.filename_preview_lbl.cget("text"))

                    # Clicking one per-card reset button resets ONLY that setting and hides its icon
                    dlg._card_reset_buttons["speed"].invoke()
                    self.assertEqual(cfg.speed_limit, "")
                    self.assertEqual(dlg.speed_limit_entry.get(), "")
                    self.assertEqual(dlg._card_reset_buttons["speed"].winfo_manager(), "")
                    self.assertEqual(cfg.download_acceleration, "max")
                    self.assertEqual(cfg.filename_template, "%(title)s - %(uploader)s")
                    self.assertEqual(dlg._card_reset_buttons["acceleration"].winfo_manager(), "grid")
                    self.assertEqual(dlg._card_reset_buttons["filename"].winfo_manager(), "grid")

                    dlg._card_reset_buttons["filename"].invoke()
                    self.assertEqual(cfg.filename_template, "%(title)s")
                    self.assertEqual(dlg.filename_template_entry.get(), "%(title)s")
                    self.assertEqual(dlg._card_reset_buttons["filename"].winfo_manager(), "")

                    # Reset all restores defaults, refreshes controls, and hides all reset buttons
                    cfg.set_clipboard_history_depth(77)
                    cfg.set_playlist_preview_limit(150)
                    dlg._reset_all_settings()
                    self.assertEqual(cfg.clipboard_history_depth, 25)
                    self.assertEqual(cfg.playlist_preview_limit, 50)
                    self.assertEqual(cfg.filename_template, "%(title)s")
                    self.assertEqual(cfg.download_acceleration, "normal")
                    self.assertEqual(cfg.speed_limit, "")
                    self.assertEqual(cfg.sponsorblock_categories, ["sponsor", "selfpromo"])
                    self.assertTrue(cfg.follow_system_theme)
                    self.assertEqual(dlg.clipboard_depth_entry.get(), "25")
                    self.assertEqual(dlg.playlist_limit_entry.get(), "50")
                    self.assertEqual(dlg.speed_limit_entry.get(), "")
                    for rk in expected_reset_keys:
                        self.assertEqual(dlg._card_reset_buttons[rk].winfo_manager(), "")

                    # Light theme tabview & apply_theme
                    set_theme("light")
                    ctk.set_appearance_mode("light")
                    dlg.apply_theme()
                    self.assertEqual(dlg.card.cget("fg_color"), THEME["surface"])

                    # CookieGuideDialog in-place steps
                    picked = [False]

                    def _mock_pick() -> str:
                        picked[0] = True
                        return "valid"

                    wiz = CookieGuideDialog(dlg, on_pick_file=_mock_pick)
                    try:
                        self.assertEqual(wiz._current_step, "intro")
                        wiz.show_step("temporary")
                        self.assertEqual(wiz._current_step, "temporary")
                        self.assertEqual(wiz.warning_lbl.cget("fg_color"), "transparent")
                        self.assertEqual(wiz.warning_lbl.cget("text_color"), THEME["error"])
                        wiz.show_step("intro")
                        self.assertEqual(wiz._current_step, "intro")
                        wiz.show_step("permanent")
                        self.assertEqual(wiz._current_step, "permanent")
                        wiz._choose_file()
                        self.assertTrue(picked[0])
                        self.assertEqual(wiz.result, "selected")
                    finally:
                        if wiz.winfo_exists():
                            wiz.destroy()
                finally:
                    dlg.destroy()
            finally:
                try:
                    if not app._closing:
                        app.on_close(force=True)
                except Exception:
                    pass
                set_theme("dark")
                ctk.set_appearance_mode("dark")


if __name__ == "__main__":
    unittest.main()
