# YT-Sniper

A modern, dark-themed Windows desktop GUI for [`yt-dlp`](https://github.com/yt-dlp/yt-dlp) and [`ffmpeg`](https://ffmpeg.org/) (with optional [`aria2c`](https://aria2.github.io/) acceleration), built with Python and `CustomTkinter`.

![YT-Sniper main window](docs/screenshots/main-window.png)

*Preview rendered with demo metadata.*

<details>
<summary>More screenshots</summary>

### Multi-Track Audio Selector
![Audio tracks dropdown with search, Original marker, and AI badges](docs/screenshots/audio-dropdown.png)

### Tools & Cookies
![Tools and Cookies dialog](docs/screenshots/tools-dialog.png)

</details>

## Overview & Features

- **Dark Modern UI**: Built with `CustomTkinter`, featuring embedded custom dark rounded dropdown menus, a PyInstaller splash screen (`assets/splash.png`), and a Windows single-instance guard.
- **Automatic Environment Detection & Traffic-Light Status Pill**: Checks for `yt-dlp`, `ffmpeg`, `ffprobe`, and optional `aria2c` / `deno` in the application folder first, then falls back to your system `PATH`. The top header displays a compact three-level status pill (**Ready** / **Limited Mode** / **Missing Critical**) whose tooltip shows full component details.
- **URL Input & Clipboard Watcher**: Includes contextual **Fetch** / **Paste & Fetch** (switching to **Schedule** / **Paste & Schedule** while downloads are queued or active), **Auto-detect URL from Clipboard**, multi-URL batch queueing, URL validation, layout-independent keyboard shortcuts (`Ctrl+V`, `Ctrl+C`, `Ctrl+X`, `Ctrl+A`), and dark right-click context menus.
- **Multi-Track Audio Selection**: Select one or multiple audio streams (`--audio-multistreams`) with localized language names, an `(Original)` marker on primary tracks, and localized `(AI)` badges on auto-dubbed tracks, automatically setting the first checked track as the default audio stream.
- **Embedded Multi-Language Subtitles & Compatibility Toggle**: Multi-select human-authored subtitle tracks (`--embed-subs`) with localized language names. Keeps original codecs in `.mkv` by default, or enable **Make compatible with non-PC devices** to remux to `.mp4`/`.m4a` and convert subtitles to `srt`/`mov_text`.
- **Two-Tier Title Localization ("Localize title")**: Optionally localize video titles into the active UI language (`English`, `Українська`, etc.) with instant live preview in the media card, per-`(url, locale)` caching, instant restoration of the original `yt-dlp` title/thumbnail when toggled off, and localized download output filenames:
  - **Tier 1 (when `cookies.txt` is active):** Sends an HTTP GET with your configured `cookies.txt` and `Accept-Language` header to extract the localized `og:title` (and `og:image` thumbnail when available).
  - **Tier 2 (fallback when no `cookies.txt` is active or Tier 1 yields no localized title):** Translates the title via `deep-translator` (`GoogleTranslator`), preserving the original thumbnail and falling back silently to the original title if translation fails.
- **SponsorBlock Ad & Self-Promo Removal**: Optional **Remove embedded ads** switch enables `yt-dlp`'s built-in SponsorBlock integration (`--sponsorblock-remove sponsor,selfpromo`) to strip sponsored and self-promotion segments.
- **Locale-Aware Dynamic Track Sorting & Quick Search**: Orders tracks dynamically by:
  1. The video's original language
  2. Languages matching currently checked audio tracks (live re-sorting)
  3. Your active Windows OS locale language
  4. Alphabetical order
  Dropdowns with more than 8 tracks automatically show a quick-search filter box.
- **Anonymous-First Downloading (16 Threads) with Automatic Cookie Fallback (8 Threads)**:
  - Uses the `tv,visionos` extractor strategy (with `deno` JS runtime when available) for complete format, audio, and subtitle tracks.
  - Downloads public videos anonymously first at up to **16 threads**, preferring direct HTTPS streams (`-S proto:https`) for full-speed `aria2c` acceleration.
  - On anonymous `aria2c` HTTP `403` / exit `22` errors during resumed or restarted transfers, lowers `aria2c` resume connections from `16` to `4` and retries anonymously with `yt-dlp`'s native downloader first (preserving `.part` files, removing stale `.aria2` sidecars, and retrying fresh on HTTP `416` range errors) before falling back to `cookies.txt`.
  - If a video is age-restricted, members-only, private, or requires bot verification (or anonymous retries still fail with HTTP `403`):
    - When `cookies.txt` is loaded (`Cookies: Auto-Fallback`), cleans partial temp files and automatically retries at **8 threads** with strict quality/audio constraints — reporting an explicit error if YouTube's SABR experiment blocks the requested formats instead of silently downgrading to 360p (format `18`).
    - When `cookies.txt` is not configured, prompts you directly with a dark **Select cookies.txt** dialog.
- **Live Streams & Premieres**: Supports active live streams and upcoming premieres (`/live/...` and `/watch?v=...` with `is_live` / `is_upcoming`). Changes the primary button to **Download when finished**, polls `live_status` in the background without blocking other queued jobs until the broadcast finishes (`post_live` / `was_live`), automatically starts downloading with your selected settings, and strips the trailing `YYYY-MM-DD HH:MM` timestamp that `yt-dlp` appends to active stream and premiere titles.
- **YouTube Channels, Playlists & Shows**: Recognizes standard playlists (`/playlist?list=...`), YouTube shows (`/show/VL...`), and channel URLs (`/@handle`, `/channel/UC...`, `/c/...`, `/user/...`) via fast `--flat-playlist` discovery:
  - **YouTube Channels**: Opens a dedicated **Channel detected** confirmation dialog (`PlaylistModeDialog`) and a **Select videos from channel** window (`PlaylistSelectDialog`) with **Videos / Shorts / Streams** tabs for channel roots (and direct tab loading for `/videos`, `/shorts`, `/streams`). Pasting a channel's `/playlists` index URL shows a helpful inline prompt (`Please select a specific playlist`) instead of a generic error.
  - **50-Item Default Preview & "Show all"**: Fetches the first 50 items by default (`--playlist-end 50`) for fast response on large channels and playlists, with a one-click **Show all** toggle to load the full list in the background while keeping **Cancel** active.
  - **Virtualized List, Pagination & Smart Title Localization**: Renders lists in a dark-styled `ttk.Treeview` with custom Pillow `PhotoImage` checkboxes (50 items per page), an editable page-jump input (`Enter` to jump/clamp, `FocusOut` or `Esc` to revert), cross-tab/cross-page selection persistence, and list-level **Localize titles** backed by a 24-hour Tier 2 rate-limit cooldown (`today` / `tomorrow at HH:MM`; keeps Tier 1 active on **Show all** while disabling/reverting Tier 2/3 fallback).
  - **One by one** (channels, playlists, and shows): steps through selected videos individually inside the media card (`1 / N`) with background prefetching, queueing each via **Next**, skipping only the current item with `🗑`, or cancelling the remaining flow with `×`.
  - **One for all** (batch mode for `/show/` series): keeps the loading card visible while probing the first selected episode for real audio tracks and subtitles, then enqueues all selected episodes with shared settings (including batch title localization and safe default-audio fallback).
- **Human-Readable Error Diagnostics**: Translates raw `yt-dlp`, `ffmpeg`, and `aria2c` errors (missing/expired cookies, HTTP 403 / PO-token blocks, SABR format restrictions, unavailable formats/tracks, geo-locks, live streams, network timeouts) into clear plain-English modal dialogs with a **Copy Raw Log** button. Modal and error dialogs are clamped to the visible screen work area (staying clear of the taskbar) and cleanly release focus (`grab_release()`) on `Escape` or window close to prevent off-screen soft-locks.
- **Guided Component Installation Flow**:
  - Attempting to fetch or download while critical tools (`yt-dlp`, `ffmpeg / ffprobe`) are missing opens a dark **Missing Required Components** dialog (`MissingDependenciesDialog`) with a direct **Go to Tools & Cookies** button.
  - Inside **Tools & Cookies** (`ToolsAndCookiesDialog`), ready components (`yt-dlp`, `ffmpeg / ffprobe`, `aria2c`, `deno`) that support auto-updating (local installs or `PATH` installs managed by `winget`, `choco`, `pipx`, or `pip`) display an **Auto-update** toggle (**`✓ Auto-update`** when enabled, **`Auto-update`** when disabled), while unmanaged `PATH` binaries hide the toggle for manual updates. Missing required and missing optional components display an **Install** button. Each row also includes a `?` hover tooltip explaining the tool's purpose, and a dynamic summary subtitle updates immediately as toggles change.
  - Clicking **Install** opens `InstallComponentDialog` with **Cancel**, **Manual instructions** (official GitHub release links, expected filenames/archives, **Open YT-Sniper Folder**, and **Reload & Check Again**), and **Install automatically** (when `winget` is available on the system) — launching `cmd.exe /c winget install --id <ID> -e` in a tracked console window (`Waiting to finish...`) and automatically refreshing tool statuses when installation exits.
- **Optional `aria2c` Acceleration**: Automatically detects `aria2c.exe` (local folder or `PATH`) to split direct HTTPS streams across 8/16 parallel connections.
- **Isolated `%TEMP%` Staging, Queue Controls & Disk-Space Checks**: Stages intermediate files in `%TEMP%\YT-Sniper\<job_id>` and places finished outputs into your chosen folder (`%USERPROFILE%\Downloads` by default, customizable via **Change Folder**), verifying free disk space before queueing. Includes soft **Pause / Resume** (preserving `.part` files and holding queued jobs while paused), **Download Now** (preempting an active download without deleting `.part` files and resuming it afterward), **Cancel**, **Cancel All**, **Retry (`↻`)** on cancelled/failed jobs, a unified **Clear ▾** menu (**All**, **Clear Finished**, **Clear Cancelled & Failed**, **Clear Pending**, **Clear Log**), duplicate-config button guarding on the media card, and a confirmation prompt when closing the app while downloads are active or queued.
- **Standalone Log Window**: Open a dedicated resizable **Log** window from the top header bar (reusing an open window without duplicates), streaming live buffered output with `Ctrl+C` / `Ctrl+A`, right-click copy options, and **Clear Logs**. When unrecovered critical errors occur, the header button replaces `"Log"` with a red error counter (`Errors: N` / localized) matching the error border color (with a matching badge in the Log window header); recoverable fallback errors and benign `winget` no-update responses do not increment it, and clearing the log resets it to `0`.
- **Multi-Language Runtime UI Localization (9 Languages)**: Switch live without restarting via the top header dropdown (`English`, `Українська`, `Español`, `Português (BR)`, `हिन्दी`, `Bahasa Indonesia`, `Türkçe`, `Polski`, `Deutsch`). Auto-detects your OS language on first launch and saves preferences cleanly across launches.

## Prerequisites

### Python Dependencies (Source / Build)
- **Windows 10 / 11**
- **Python 3.10+**
- Installed via [`requirements.txt`](requirements.txt): `customtkinter`, `pillow`, `requests`, `deep-translator` (for Tier 2 title translation), and `pyinstaller`.

### External CLI Tools
- **Required:** **`yt-dlp`**, **`ffmpeg`**, and **`ffprobe`** (both `ffmpeg` and `ffprobe` are required for merging and post-processing)
- **Optional:** **`aria2c`** (multi-connection HTTPS acceleration) and **`deno`** (JS runtime for YouTube extraction reliability)

You can install the CLI tools automatically from **Tools & Cookies → Install**, via `winget` on system `PATH`, or as portable `.exe` binaries next to `main.py` / `YT-Sniper.exe`:

1. **System `PATH` (Recommended)** using `winget`:
   ```powershell
   winget install --id yt-dlp.yt-dlp -e
   winget install --id Gyan.FFmpeg -e
   winget install --id aria2.aria2 -e   # Optional, for multi-connection acceleration
   winget install --id DenoLand.Deno -e # Optional, for YouTube JS challenge support
   ```
2. **Portable binaries**: Place `yt-dlp.exe`, `ffmpeg.exe`, `ffprobe.exe`, and optionally `aria2c.exe` / `deno.exe` directly in the `YT-Sniper` root folder alongside `main.py` (or `YT-Sniper.exe`).

## Installation & Setup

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

Run the unit and UI test suite (41 unit tests) with:

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

### Building a Standalone Executable (Optional)

Run `build.bat` to package the app with PyInstaller into `YT-Sniper.exe` in the project root, bundling the custom icon (`assets/yt_sniper.ico`), startup splash (`assets/splash.png`), and locale JSON files:

```cmd
build.bat
```

Place `YT-Sniper.exe` alongside `yt-dlp.exe`, `ffmpeg.exe`, `ffprobe.exe` (and optionally `aria2c.exe` / `deno.exe`), or ensure those tools are available on your system `PATH`.

## Usage

1. Check the top status pill to confirm tools show **Ready** (hover for tool breakdown, or click **Tools & Cookies** to inspect `yt-dlp`, `ffmpeg`, `aria2c`, `deno`, install missing tools, toggle per-tool **Auto-update**, update `yt-dlp`, or configure `cookies.txt`).
2. Paste a YouTube video, live stream, premiere, playlist (`/playlist?list=...`), or show (`/show/VL...`) URL and click **Paste & Fetch** (or enable **Auto-detect URL from Clipboard**). For playlists and shows, choose **One by one** (or **One for all** for `/show/` series) and pick the episodes to download.
3. Choose **Video Quality**, **Audio Tracks** (multi-select), **Subtitles** (multi-select), and optional toggles: **Make compatible with non-PC devices**, **Localize title**, and **Remove embedded ads**.
4. Click **Download** (or **Add to Queue** when busy, **Next** in one-by-one playlist mode, or **Download when finished** for active live streams and upcoming premieres) to queue the job. Finished files are saved to your configured destination folder (`Downloads` by default, changeable via **Change Folder**).
5. Manage queued and active jobs with **Pause / Resume** (preserving `.part` files), **Download Now** (preempting the active job cleanly), **Open Folder**, **Cancel All**, or **Clear ▾**, and click **Log** (or its red **Errors: N** counter) in the top bar to inspect live logs.
6. Click **Cancel** at any time to terminate child processes and delete the job's temporary staging files immediately.

## Keyboard Shortcuts & Accessibility

YT-Sniper supports full keyboard-first navigation across the main window and dialogs:

- **Explicit `Tab` / `Shift+Tab` cycle**: Traverses interactive controls in order, skipping disabled or hidden widgets and eliminating focus traps on the Language dropdown.
- **Arrow-key navigation (`↑` / `↓` / `←` / `→`)**: Moves focus between controls, with `↑` / `↓` escaping single-line text entries (such as the URL bar and page-jump field) while `←` / `→` continue moving the text cursor normally.
- **Unified solid white focus rings**: Focusable controls display a consistent solid white border (`#FFFFFF`, `border_width=2`) when focused via keyboard.
- **Keyboard-friendly list interaction**: Inside playlist and channel lists, the `ttk.Treeview` container shows its white accessibility border only on keyboard focus (staying visually clean on mouse clicks), and `Space` includes key-repeat protection so holding the key never causes checkbox flickering.

### Layout-Independent Shortcuts (EN / UA, NumLock-safe)

| Shortcut | Context | Action |
| --- | --- | --- |
| `Enter` | URL bar (or focused **Fetch**) | Fetch metadata |
| `Ctrl+Shift+V` (`Ctrl+Shift+М`) | Main window | Paste & Fetch |
| `Ctrl+Enter` | Main window (global) | Download / Add to Queue (when metadata is loaded and button is enabled) |
| `Ctrl+A` / `Ctrl+Ф` | Playlist / channel list | Toggle Select All / Deselect All (selects text when inside the page-jump input) |
| `Ctrl+L` (`Ctrl+Д`) | Main window | Open / focus Log window |
| `Ctrl+T` (`Ctrl+Е`) | Main window | Open / focus Tools & Cookies |
| `Space` | Focused list row / control | Toggle focused row selection (with key-repeat protection) or activate focused control |
| `Esc` | Active dialog / page-jump input | Close active dialog (restoring focus) or cancel page-jump edit |

## Optional Cookies Configuration

YT-Sniper runs anonymously by default (**Cookies: Not Found** inside **Tools & Cookies**) for all public videos.

If you also want seamless fallback for **members-only**, **private**, or **age-restricted** videos:

1. See [`example.cookies.txt`](example.cookies.txt) for instructions and Netscape format details.
2. Export your YouTube cookies in Netscape format to `cookies.txt` in the project root folder, or open **Tools & Cookies** in the top bar and click **Select Cookies** to load a cookies file from another location.
3. Click **Refresh Status** to refresh the status indicator to `Cookies: Auto-Fallback`.
   - Public videos still download **anonymously at 16 threads** first; `cookies.txt` (**8 threads**) is used automatically only when anonymous access is restricted.

> **Security note:** Never commit or share your `cookies.txt` file—it grants access to your session. `.gitignore` excludes `*cookies*` and `*.txt` (except `requirements.txt` and `example.cookies.txt`).

## Keeping Tools & `yt-dlp` Updated

YouTube frequently updates its player scripts, so keeping `yt-dlp` and supporting tools up to date prevents extraction and merging issues:

- **Automatic background updates (`Tools & Cookies`):** Per-tool **Auto-update** toggles run silently in a background thread on startup without modal popups (shown only for tools YT-Sniper can update automatically):
  - **Defaults & check intervals:** `yt-dlp` is enabled by default and checked on every launch; `ffmpeg / ffprobe` is enabled by default and checked every 10 days; `aria2c` and `deno` are disabled by default and checked every 30 days when enabled.
  - **Update methods:** `local` installs run `yt-dlp -U` for `yt-dlp` and download/replace official GitHub Release binaries for `ffmpeg / ffprobe`, `aria2c`, and `deno`. `PATH` installs managed by `winget`, `choco`, `pipx`, or `pip` run their respective silent upgrade commands; unmanaged `PATH` binaries hide the toggle for manual updates.
  - **Logging & error counter:** Benign `winget` "no available upgrade", "up to date", and "not installed via winget" responses are logged cleanly and do **not** increment the Log button's critical error counter, while real update failures or environment-probe errors are logged and increment the counter without blocking startup.
- **In-app (`Update yt-dlp`):** Open **Tools & Cookies** in the top bar and click **Update yt-dlp** (runs `yt-dlp -U` in the background; works with portable binaries or self-updating installs).
- **Via `winget`:**
  ```powershell
  winget upgrade yt-dlp.yt-dlp
  ```
- **Via CLI (portable binary):**
  ```powershell
  yt-dlp -U
  ```
