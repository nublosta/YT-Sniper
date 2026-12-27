<div align="center">
  <img src="assets/icon.png" alt="YT-Sniper" width="96">
  <h1>YT-Sniper</h1>
  <p>A modern Windows desktop GUI for <a href="https://github.com/yt-dlp/yt-dlp">yt-dlp</a> and <a href="https://ffmpeg.org/">ffmpeg</a> (with optional <a href="https://aria2.github.io/">aria2c</a> acceleration), supporting Dark &amp; Light themes.</p>

  <p>
    English |
    <a href="translate/ReadMe_uk.md">Українська</a> |
    <a href="translate/ReadMe_es.md">Español</a> |
    <a href="translate/ReadMe_pt-BR.md">Português (BR)</a> |
    <a href="translate/ReadMe_hi.md">हिन्दी</a> |
    <a href="translate/ReadMe_id.md">Bahasa Indonesia</a> |
    <a href="translate/ReadMe_tr.md">Türkçe</a> |
    <a href="translate/ReadMe_pl.md">Polski</a> |
    <a href="translate/ReadMe_de.md">Deutsch</a>
  </p>

  <p>
    <img src="https://img.shields.io/badge/version-v3.0.0-blue" alt="Version">
    <img src="https://img.shields.io/badge/platform-Windows%2010%2F11-0078D6" alt="Platform">
    <img src="https://img.shields.io/badge/python-3.10%2B-3776AB" alt="Python">
    <img src="https://img.shields.io/badge/tests-41%2B%20passing-brightgreen" alt="Tests">
  </p>
</div>

Built with Python and `CustomTkinter`.

<img src="docs/screenshots/en/main.png" alt="YT-Sniper main window" width="760">

*Preview rendered with demo metadata.*

<details>
<summary>More screenshots</summary>

<table>
  <tr>
    <td align="center"><img src="docs/screenshots/en/audio-dropdown.png" alt="Audio Tracks Dropdown" width="420"><br><sub>Audio Tracks Dropdown</sub></td>
    <td align="center"><img src="docs/screenshots/en/settings-general.png" alt="Settings — General" width="380"><br><sub>Settings — General</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="docs/screenshots/en/settings-downloads.png" alt="Settings — Downloads" width="380"><br><sub>Settings — Downloads</sub></td>
    <td align="center"><img src="docs/screenshots/en/settings-components.png" alt="Settings — Components" width="380"><br><sub>Settings — Components</sub></td>
  </tr>
  <tr>
    <td align="center" colspan="2"><img src="docs/screenshots/en/settings-bridge.png" alt="Settings — Bridge" width="380"><br><sub>Settings — Bridge</sub></td>
  </tr>
</table>

</details>

### Light & Dark Theme

Switch seamlessly between Light and Dark themes from the top bar or follow your Windows app theme automatically.

<img src="docs/screenshots/theme-wipe.gif" alt="YT-Sniper Light & Dark theme transition" width="760">

## Overview & Features

- **Modern Dark & Light UI**: Custom `CustomTkinter` interface with **Dark & Light themes** (live switching via the top-bar sun/moon toggle or **Settings**, with optional automatic Windows app theme syncing), downward-opening scrollable dropdowns, a theme-adaptive Win32 cold-start splash screen with flicker-free atomic reveal, and a Windows single-instance guard.
- **Auto Environment Detection**: Detects `yt-dlp`, `ffmpeg`, `ffprobe`, and optional `aria2c` / `deno` automatically with a compact traffic-light status pill (**Ready** / **Limited Mode** / **Missing Critical**).
- **Smart URL Input & Clipboard Watcher**: Supports auto-detecting URLs from the clipboard, **Paste & Fetch** fallback to Windows Clipboard History (`Win + V`), multi-URL queueing, validation, and theme-adaptive context menus.
- **Multi-Track Audio & Subtitles**: Multi-select audio streams (with `(Original)` and `(AI)` badges) and embedded subtitles with rich MKV metadata (chapters, thumbnail, unified track labels) or a sterile MP4 **Make compatible with non-PC devices** toggle.
- **Smart Title Localization**: Optionally localizes video titles into your active UI language with instant caching, Tier 1 prefetching, and silent fallback.
- **SponsorBlock Integration**: One-click **Remove embedded ads** toggle to strip sponsored and self-promotion segments automatically.
- **Anonymous-First Downloading**: Downloads public videos anonymously at up to 16 threads, falling back to `cookies.txt` (8 threads) only when restricted.
- **Live Streams & Premieres**: Monitors active broadcasts and upcoming premieres in the background and starts downloading automatically once they end.
- **YouTube Channels, Playlists & Shows**: Fast discovery with **Videos / Shorts / Streams** tabs, 50-item default previews with **Show all**, virtualized pagination, and **One by one** / **One for all** modes.
- **Queue, Staging & Clean Logs**: Isolated `%TEMP%` staging, disk-space checks, **Pause / Resume**, **Download Now**, **Retry**, human-readable error diagnostics, and a standalone **Journal / Log** window running in a **separate OS process** with its own taskbar entry, custom matching icon (`assets/journal.ico`), **All / Errors / Warnings** filter pills, an **Export** menu (`.log` / `.txt`), and redacted structured logs safe for bug reports.
- **Guided Tool Management**: In-app installation and silent background auto-updates for `yt-dlp`, `ffmpeg / ffprobe`, `aria2c`, and `deno` via **Settings**.
- **9 Runtime Languages**: Live UI switching across English, Українська, Español, Português (BR), हिन्दी, Bahasa Indonesia, Türkçe, Polski, and Deutsch without restarting.

<details>
<summary>Under the hood / Technical details</summary>

- **Environment & Status Pill**: Checks for `yt-dlp`, `ffmpeg`, `ffprobe`, and optional `aria2c` / `deno` in the application folder first, then falls back to system `PATH`. Hovering the header status pill reveals full component details.
- **URL Input & Clipboard Watcher**: Contextual **Fetch** / **Paste & Fetch** (switching to **Schedule** / **Paste & Schedule** while downloads are queued or active), layout-independent shortcuts (`Ctrl+V`, `Ctrl+C`, `Ctrl+X`, `Ctrl+A`), and dark right-click context menus. When the active clipboard is empty or holds plain text, **Paste & Fetch** falls back to Windows Clipboard History (`Win + V`) via WinRT (`winrt-Windows.ApplicationModel.DataTransfer`), returning the newest valid YouTube URL and skipping gracefully if disabled or unavailable.
- **Multi-Track Audio Selection**: Uses `--audio-multistreams` with localized language names, an `(Original)` marker on primary tracks, and localized `(AI)` badges on auto-dubbed tracks, automatically setting the first checked track as the default audio stream. In MKV, preserves ISO 639-2 language tags (`eng`, `ukr`, `deu`, etc.) and native autonym titles across both multi-audio streams (`Merger+ffmpeg:`) and embedded subtitles (`EmbedSubtitle+ffmpeg:`) so players like VLC render unified `Autonym - [OS-localized]` labels without duplication.
- **Embedded Subtitles, MKV Enrichment & Compatibility Toggle**: Uses `--embed-subs` with localized language names. Keeps original codecs in `.mkv` by default and automatically embeds chapters (`--embed-chapters`) and cover thumbnail (`--embed-thumbnail`) when metadata preservation is enabled. Enabling **Make compatible with non-PC devices** remuxes to a sterile `.mp4`/`.m4a` (no embedded chapters, thumbnails, or metadata enrichment flags) and converts subtitles to `srt`/`mov_text`.
- **Two-Tier Title Localization & Prefetching**: Per-`(url, locale)` caching with instant restoration of original `yt-dlp` title/thumbnail when toggled off:
  - **Tier 1 (author-provided):** HTTP GET with configured `cookies.txt` and `Accept-Language` header to extract localized `og:title` (and `og:image` when available). Prefetched in the background for single videos and the first 50 items of lists/channel tabs (`"Searching..."` feedback on the dialog confirm button).
  - **Tier 2 (fallback):** Translates via `deep-translator` (`GoogleTranslator`), preserving the original thumbnail and falling back silently to the original title on failure.
- **SponsorBlock Ad & Self-Promo Removal**: Enables `yt-dlp`'s built-in `--sponsorblock-remove sponsor,selfpromo`.
- **Locale-Aware Dynamic Track Sorting & Quick Search**: Orders tracks by: (1) video's original language, (2) currently checked audio track languages (live re-sorting), (3) active Windows OS locale language, (4) alphabetical order. Dropdowns with >8 tracks automatically display a quick-search filter box.
- **Anonymous-First Strategy & Cookie Fallback**:
  - Uses the `tv,visionos` extractor strategy (with `deno` JS runtime when available) for complete format, audio, and subtitle tracks.
  - Downloads public videos anonymously at up to **16 threads**, preferring direct HTTPS streams (`-S proto:https`) for full-speed `aria2c` acceleration.
  - On anonymous `aria2c` HTTP `403` / exit `22` errors during resumed/restarted transfers, lowers `aria2c` resume connections from `16` to `4` and retries anonymously with `yt-dlp`'s native downloader first (preserving `.part` files, removing stale `.aria2` sidecars, and retrying fresh on HTTP `416` range errors) before falling back to `cookies.txt`.
  - If age-restricted, members-only, private, or bot-verified (or retries still fail with HTTP `403`): when `cookies.txt` is loaded (`Cookies: Auto-Fallback`), cleans partial temp files and automatically retries at **8 threads** with strict quality/audio constraints — reporting an explicit error if YouTube's SABR experiment blocks requested formats instead of silently downgrading to 360p (format `18`). When `cookies.txt` is missing, prompts with a dark **Select cookies.txt** dialog.
- **Live Streams & Premieres**: Supports `/live/...` and `/watch?v=...` with `is_live` / `is_upcoming`. Polls `live_status` in the background without blocking other queued jobs until finished (`post_live` / `was_live`), strips the trailing `YYYY-MM-DD HH:MM` timestamp from stream/premiere titles, and starts downloading automatically.
- **YouTube Channels, Playlists & Shows**: Fast `--flat-playlist` discovery for `/playlist?list=...`, `/show/VL...`, `/@handle`, `/channel/UC...`, `/c/...`, and `/user/...`:
  - **Channels**: Dedicated **Channel detected** dialog (`PlaylistModeDialog`) and **Select videos from channel** window (`PlaylistSelectDialog`) with **Videos / Shorts / Streams** tabs for channel roots (and direct loading for `/videos`, `/shorts`, `/streams`). Pasting `/playlists` shows an inline prompt (`Please select a specific playlist`).
  - **50-Item Default Preview & "Show all"**: Fetches `--playlist-end 50` by default for responsiveness, with a one-click **Show all** toggle to load the full list in the background while keeping **Cancel** active.
  - **Virtualized List, Pagination & Smart Localization**: Theme-adaptive `ttk.Treeview` with custom Pillow `PhotoImage` checkboxes (50 items per page), editable page-jump input (`Enter` to jump/clamp, `FocusOut` or `Esc` to revert), cross-tab/cross-page selection persistence, a **Journal** button in the top-right header, and page-scoped **Localize titles** (strictly targeting only the visible 50-item page even with **Show all** enabled). Preserves toggle state and cached titles across pages (`1 → 2 → 1`), displays a live percentage progress ticker (`(34%)`) while translating, prints a visual divider line (`"-" * 60`) and a `[translate] Page X/Y (#start–#end) started` header before each page run, emits detailed `[translate] Summary:` reports with item indices, uses a 60s short-term circuit breaker for `deep-translator` rate limits, avoids false-positive 24h cooldowns on unchanged `MyMemory` results, and supports thread-safe cancellation.
  - **One by one** (channels, playlists, and shows): steps through selected videos individually inside the media card (`1 / N`) with background prefetching, queueing via **Next**, skipping with `🗑`, or cancelling with `×`.
  - **One for all** (batch mode for `/show/` series): probes the first selected episode for real audio tracks and subtitles, then enqueues all selected episodes with shared settings.
- **Human-Readable Error Diagnostics**: Translates raw `yt-dlp`, `ffmpeg`, and `aria2c` errors (missing/expired cookies, HTTP 403 / PO-token blocks, SABR restrictions, unavailable tracks, geo-locks, network timeouts) into plain-English modal dialogs with **Copy Raw Log**, clamped to the visible screen work area with clean `grab_release()` on `Escape` or close.
- **Guided Component Installation Flow**: Missing critical tools trigger `MissingDependenciesDialog` with **Go to Settings**. `ToolsAndCookiesDialog` (**Settings**) shows **Auto-update** toggles for supported tools (local installs or `PATH` installs managed by `winget`, `choco`, `pipx`, or `pip`) and **Install** buttons for missing tools (`InstallComponentDialog` with **Manual instructions** and **Install automatically** via `cmd.exe /c winget install --id <ID> -e`).
- **Isolated `%TEMP%` Staging & Queue Controls**: Stages intermediate files in `%TEMP%\YT-Sniper\<job_id>` and moves finished outputs to your destination folder (`%USERPROFILE%\Downloads` by default). Includes soft **Pause / Resume** (preserving `.part` files), **Download Now** (preempting active jobs cleanly), **Cancel**, **Cancel All**, **Retry (`↻`)**, a unified **Clear ▾** menu, duplicate-config guarding, and a close confirmation prompt while active/queued.
- **Standalone Log Window**: Resizable **Log / Journal** window running as a **separate standalone OS process** (`--journal-viewer <log_file> --parent-pid <pid>`) with its own Windows `AppUserModelID` (`YTSniper.Journal`) and matching `assets/journal.ico` icon, completely unaffected by modal dialogs (`DarkModal` / `PlaylistSelectDialog`) or the main window's invisible event-blocking bindtags. Uses `150 ms` shared session log file tailing and a `500 ms` parent-PID watchdog so it auto-exits cleanly when the main app closes. Features airier spacing/hanging indentation (`lmargin2=24` via `tag_configure`), redacted `%USERPROFILE%` paths in sanitized log output (keeping `raw_lines` as written to the session log for **Copy all logs** and **Export** `.log` / `.txt`), and a slim **All / Errors / Warnings** filter bar (live-filtering tailed lines, localized across all 9 locales, keyboard-navigable with theme-adaptive `focus-visible` rings — `#FFFFFF` in Dark, `#18181B` in Light). Supports `Ctrl+C` / `Ctrl+A`, `Tab` / `Shift+Tab` + arrow-key navigation with focus outlines, direct Win32 `CF_UNICODETEXT` clipboard writes on **Copy all logs** (with green `"Copied!"` flash), and a 3-state inline confirmation on **Clear logs** (`Clear logs` → `Confirm` → `Cleared!`). Formats lines in uniform English with `[HH:MM:SS]` timestamps, centered severity badges (`[INFO ]`, `[ OK  ]`, `[WARN ]`, `[ ERR ]` / `[ERROR]`), color-coded lines (including raw error prefixes `ERROR:`, `FATAL:`, `Traceback (most recent call last):`, and `✖` in `#EF4444` red), area prefixes (`[init]`, `[deps]`, `[bridge]`, `[channel]`, `[playlist]`, `[meta]`, `[translate]`, `[download]`), visual task separators (`─── [id] title ───`), progress-tick filtering (including glued `aria2c` prefixes), compacted `GoogleTranslator` rate-limit warnings, and automatic redaction of signed `googlevideo` `videoplayback?...` query strings (`?[REDACTED]`) and local Windows user paths (`%USERPROFILE%`) in both the UI and clipboard copies. Replaces `"Log"` with a red `Errors: N` counter on unrecovered critical errors (recoverable fallbacks and benign `winget` no-update responses do not increment it).

</details>

## Prerequisites

### Python Dependencies (Source / Build)
- **Windows 10 / 11**
- **Python 3.10+**
- Installed via [`requirements.txt`](requirements.txt): `customtkinter`, `pillow`, `requests`, `deep-translator` (for Tier 2 title translation), and `pyinstaller`.

### External CLI Tools
- **Required:** **`yt-dlp`**, **`ffmpeg`**, and **`ffprobe`** (both `ffmpeg` and `ffprobe` are required for merging and post-processing)
- **Optional:** **`aria2c`** (multi-connection HTTPS acceleration) and **`deno`** (JS runtime for YouTube extraction reliability)

You can install the required and optional CLI tools (`yt-dlp`, `ffmpeg`, `ffprobe`, `aria2c`, `deno`) **either before launching** (via `winget` or portable `.exe` binaries) **or directly inside the app** after launch via **Settings → Components → Install**:

1. **System `PATH` (Recommended)** using `winget`:
   ```powershell
   winget install --id yt-dlp.yt-dlp -e
   winget install --id Gyan.FFmpeg -e
   winget install --id aria2.aria2 -e   # Optional, for multi-connection acceleration
   winget install --id DenoLand.Deno -e # Optional, for YouTube JS challenge support
   ```
2. **Portable binaries**: Place `yt-dlp.exe`, `ffmpeg.exe`, `ffprobe.exe`, and optionally `aria2c.exe` / `deno.exe` directly in the `YT-Sniper` root folder alongside `main.py` (or `YT-Sniper.exe`).

## Installation & Setup

<a href="https://nublosta.itch.io/yt-sniper"><img src="docs/buttons/itchio.png" alt="Available on itch.io" width="210"></a>

Grab the prebuilt Windows binary on itch.io (no Python required), or set it up manually from source below.

### Prebuilt Binary (Recommended)

- Download and run `YT-Sniper.exe` directly — no cloning, Python, or `.venv` needed.
- To actually download videos, install the CLI tools (`yt-dlp`, `ffmpeg`, `ffprobe`, plus optional `aria2c` / `deno`) in-app via **Settings → Components → Install**, or place them alongside `YT-Sniper.exe` / on `PATH`.

### From Source (Manual Setup)

1. Clone the repository and enter the project directory:
   ```powershell
   git clone https://github.com/nublosta/YT-Sniper.git
   cd YT-Sniper
   ```
2. Create a local virtual environment and install Python dependencies:
   ```powershell
   python -m venv .venv
   .venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
3. Launch the application:
   ```powershell
   .venv\Scripts\python.exe main.py
   ```

### Running Tests

Run the unit and UI test suite (41+ unit tests) with:

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

### Building a Standalone Executable (Optional)

Run `build.bat` to package the app with PyInstaller (`--noupx`, excluding unused modules such as `PIL._avif`, `PIL._imagingft`, `setuptools`, and `_pyrepl` for a ~16.6 MB standalone binary) into `YT-Sniper.exe` in the project root, bundling the custom icon (`assets/yt_sniper.ico`), Journal icon (`assets/journal.ico`), startup splash (`assets/splash.png`), and locale JSON files:

```cmd
build.bat
```

Place `YT-Sniper.exe` alongside `yt-dlp.exe`, `ffmpeg.exe`, `ffprobe.exe` (and optionally `aria2c.exe` / `deno.exe`), or ensure those tools are available on your system `PATH`.

## Usage

1. Check the top status pill to confirm tools show **Ready** (hover for tool breakdown, or click **Settings** to inspect `yt-dlp`, `ffmpeg`, `aria2c`, `deno`, install missing tools, toggle per-tool **Auto-update** in **Components**, configure **Follow Windows theme** in **General**, or manage `cookies.txt` via the guided wizard in **Components**).
2. Paste a YouTube video, live stream, premiere, channel (`/@handle`, `/channel/UC...`), playlist (`/playlist?list=...`), or show (`/show/VL...`) URL and click **Paste & Fetch** (or enable **Auto-detect URL from Clipboard**). For channels, playlists, and shows, choose **One by one** (or **One for all** for `/show/` series) and pick the videos to download.
3. Choose **Video Quality**, **Audio Tracks** (multi-select), **Subtitles** (multi-select), and optional toggles: **Make compatible with non-PC devices**, **Localize title**, and **Remove embedded ads**.
4. Click **Download** (or **Add to Queue** when busy, **Next** in one-by-one playlist mode, or **Download when finished** for active live streams and upcoming premieres) to queue the job. Finished files are saved to your configured destination folder (`Downloads` by default, changeable via **Change Folder**).
5. Manage queued and active jobs with **Pause / Resume** (preserving `.part` files), **Download Now** (preempting the active job cleanly), **Open Folder**, **Cancel All**, or **Clear ▾**, and click **Log** (or its red **Errors: N** counter) in the top bar to inspect live logs.
6. Click **Cancel** at any time to terminate child processes and delete the job's temporary staging files immediately.

## Keyboard Shortcuts & Accessibility

YT-Sniper supports full keyboard-first navigation across the main window and dialogs:

- **Explicit `Tab` / `Shift+Tab` cycle**: Traverses interactive controls in order, skipping disabled or hidden widgets and eliminating focus traps on the Language dropdown.
- **Arrow-key navigation (`↑` / `↓` / `←` / `→`)**: Moves focus between controls, with `↑` / `↓` escaping single-line text entries (such as the URL bar and page-jump field) while `←` / `→` continue moving the text cursor normally.
- **`focus-visible` keyboard focus rings**: Focus rings stay hidden on initial open and mouse clicks, appear on the first `Tab` / `Shift+Tab`, and use high-contrast theme-adaptive colors (`#FFFFFF` in Dark, `#18181B` in Light; `border_width=2`).
- **Keyboard-friendly list interaction**: Inside playlist and channel lists, the `ttk.Treeview` container shows its theme-adaptive accessibility focus border only on keyboard focus (staying visually clean on mouse clicks), and `Space` includes key-repeat protection so holding the key never causes checkbox flickering.

### Layout-Independent Shortcuts (EN / UA, NumLock-safe)

| Shortcut | Context | Action |
| --- | --- | --- |
| `Enter` | URL bar (or focused **Fetch**) | Fetch metadata |
| `Ctrl+Shift+V` (`Ctrl+Shift+М`) | Main window | Paste & Fetch |
| `Ctrl+Enter` | Main window (global) | Download / Add to Queue (when metadata is loaded and button is enabled) |
| `Ctrl+A` / `Ctrl+Ф` | Playlist / channel list | Toggle Select All / Deselect All (selects text when inside the page-jump input) |
| `Ctrl+L` (`Ctrl+Д`) | Main window | Open / focus Log window |
| `Ctrl+T` (`Ctrl+Е`) | Main window | Open / focus Settings |
| `Space` | Focused list row / control | Toggle focused row selection (with key-repeat protection) or activate focused control |
| `Esc` | Active dialog / page-jump input | Close active dialog (restoring focus) or cancel page-jump edit |

## StreamGrab Bridge Integration

YT-Sniper integrates with the **StreamGrab** browser extension (Chrome / Edge / Chromium / Brave / Vivaldi) for one-click **"Download in YT-Sniper"** handoffs:

- **One-click browser launch**: Sends the active video URL directly from StreamGrab to YT-Sniper via its native messaging host.
- **Safe `bridge.json` registration (`%LOCALAPPDATA%\YT-Sniper\bridge.json`)**: On startup, YT-Sniper auto-creates or repairs `bridge.json` only when it is missing, invalid, or points to a deleted executable. If another valid copy is already registered, startup leaves it untouched so secondary copies never silently hijack the bridge.
- **Clear controls & Journal logging**: Inside **Settings** (and the top header bar when attention is needed), the **StreamGrab Bridge** button shows a disabled green **✓ Ready** state when synced with the running instance, or an enabled coral **Update Bridge** button when mismatched or stale. Startup decisions, explicit `old → new` updates, and incoming `--fetch` URLs are logged concisely to the Journal.
- **Warm-start IPC handoff (`--fetch`)**: When YT-Sniper is already running, a secondary launch forwards the URL over loopback TCP using `%LOCALAPPDATA%\YT-Sniper\ipc.json` (token-authenticated) and focuses the existing window without spawning a duplicate.

## Optional Cookies Configuration

YT-Sniper runs anonymously by default (**Cookies: Not Found** inside **Settings**) for all public videos.

If you also want seamless fallback for **members-only**, **private**, or **age-restricted** videos:

1. See [`example.cookies.txt`](example.cookies.txt) for instructions and Netscape format details.
2. Export your YouTube cookies in Netscape format to `cookies.txt` in the project root folder, or open **Settings** in the top bar and click **Select Cookies** to load a cookies file from another location.
3. Click **Refresh Status** to refresh the status indicator to `Cookies: Auto-Fallback`.
   - Public videos still download **anonymously at 16 threads** first; `cookies.txt` (**8 threads**) is used automatically only when anonymous access is restricted.

> **Security note:** Never commit or share your `cookies.txt` file—it grants access to your session. `.gitignore` excludes `*cookies*` and `*.txt` (except `requirements.txt` and `example.cookies.txt`).

## Keeping Tools & `yt-dlp` Updated

YouTube frequently updates its player scripts, so keeping `yt-dlp` and supporting tools up to date prevents extraction and merging issues:

- **Automatic background updates (`Settings`):** Per-tool **Auto-update** toggles run silently in a background thread on startup without modal popups (shown only for tools YT-Sniper can update automatically):
  - **Defaults & check intervals:** `yt-dlp` is enabled by default and checked on every launch; `ffmpeg / ffprobe` is enabled by default and checked every 10 days; `aria2c` and `deno` are disabled by default and checked every 30 days when enabled.
  - **Update methods:** `local` installs run `yt-dlp -U` for `yt-dlp` and download/replace official GitHub Release binaries for `ffmpeg / ffprobe`, `aria2c`, and `deno`. `PATH` installs managed by `winget`, `choco`, `pipx`, or `pip` run their respective silent upgrade commands; unmanaged `PATH` binaries hide the toggle for manual updates.
  - **Logging & error counter:** Benign `winget` "no available upgrade", "up to date", and "not installed via winget" responses are logged cleanly and do **not** increment the Log button's critical error counter, while real update failures or environment-probe errors are logged and increment the counter without blocking startup.
- **In-app (`Auto-update`):** Open **Settings → Components** in the top bar and toggle **Auto-update** for `yt-dlp` (runs `yt-dlp -U` in the background; works with portable binaries or self-updating installs).
- **Via `winget`:**
  ```powershell
  winget upgrade yt-dlp.yt-dlp
  ```
- **Via CLI (portable binary):**
  ```powershell
  yt-dlp -U
  ```