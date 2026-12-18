# YT-Sniper

A modern, dark-themed Windows desktop GUI for [`yt-dlp`](https://github.com/yt-dlp/yt-dlp) and [`ffmpeg`](https://ffmpeg.org/) (with optional [`aria2c`](https://aria2.github.io/) acceleration), built with Python and `CustomTkinter`.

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
  - If a video is age-restricted, members-only, private, or requires bot verification:
    - When `cookies.txt` is loaded (`Cookies: Auto-Fallback`), cleans partial temp files and automatically retries at **8 threads**.
    - When `cookies.txt` is not configured, prompts you directly with a dark **Select cookies.txt** dialog.
- **Human-Readable Error Diagnostics**: Translates raw `yt-dlp`, `ffmpeg`, and `aria2c` errors (missing/expired cookies, HTTP 403 / PO-token blocks, unavailable formats/tracks, geo-locks, live streams, network timeouts) into clear plain-English modal dialogs with a **Copy Raw Log** button.
- **Guided Component Installation Flow**:
  - Attempting to fetch or download while critical tools (`yt-dlp`, `ffmpeg / ffprobe`) are missing opens a dark **Missing Required Components** dialog (`MissingDependenciesDialog`) with a direct **Go to Tools & Cookies** button.
  - Inside **Tools & Cookies** (`ToolsAndCookiesDialog`), ready components hide their action button while missing or optional components (`yt-dlp`, `ffmpeg / ffprobe`, `aria2c`, `deno`) show an **Install** button.
  - Clicking **Install** opens `InstallComponentDialog` with **Cancel**, **Manual instructions** (official GitHub release links, expected filenames/archives, **Open YT-Sniper Folder**, and **Reload & Check Again**), and **Install automatically** (when `winget` is available on the system) — launching `cmd.exe /c winget install --id <ID> -e` in a tracked console window (`Waiting to finish...`) and automatically refreshing tool statuses when installation exits.
- **Optional `aria2c` Acceleration**: Automatically detects `aria2c.exe` (local folder or `PATH`) to split direct HTTPS streams across 8/16 parallel connections.
- **Isolated `%TEMP%` Staging, Queue Controls & Disk-Space Checks**: Stages intermediate files in `%TEMP%\YT-Sniper\<job_id>` and places finished outputs into your chosen folder (`%USERPROFILE%\Downloads` by default, customizable via **Change Folder**), verifying free disk space before queueing. Includes **Cancel**, **Cancel All**, **Retry (`↻`)** on cancelled/failed jobs, a unified **Clear ▾** menu (**All**, **Clear Finished**, **Clear Cancelled & Failed**, **Clear Pending**, **Clear Log**), duplicate-config button guarding on the media card, and a confirmation prompt when closing the app while downloads are active or queued.
- **Standalone Log Window**: Open a dedicated resizable **Log** window from the top header bar (reusing an open window without duplicates), streaming live buffered output with `Ctrl+C` / `Ctrl+A`, right-click copy options, and **Clear Logs**.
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
   git clone https://github.com/<your-username>/YT-Sniper.git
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

Run the unit and UI test suite with:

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

1. Check the top status pill to confirm tools show **Ready** (hover for tool breakdown, or click **Tools & Cookies** to inspect `yt-dlp`, `ffmpeg`, `aria2c`, `deno`, install missing tools, update `yt-dlp`, or configure `cookies.txt`).
2. Paste a YouTube URL and click **Paste & Fetch** (or enable **Auto-detect URL from Clipboard**).
3. Choose **Video Quality**, **Audio Tracks** (multi-select), **Subtitles** (multi-select), and optional toggles: **Make compatible with non-PC devices**, **Localize title**, and **Remove embedded ads**.
4. Click **Download** (or **Add to Queue** when busy) to queue the job. Finished files are saved to your configured destination folder (`Downloads` by default, changeable via **Change Folder**); use **Open Folder**, **Cancel All**, or **Clear ▾** to manage the queue, and click **Log** in the top bar to inspect live logs.
5. Click **Cancel** at any time to terminate child processes and delete the job's temporary staging files immediately.

## Optional Cookies Configuration

YT-Sniper runs anonymously by default (**Cookies: Not Found** inside **Tools & Cookies**) for all public videos.

If you also want seamless fallback for **members-only**, **private**, or **age-restricted** videos:

1. See [`example.cookies.txt`](example.cookies.txt) for instructions and Netscape format details.
2. Export your YouTube cookies in Netscape format to `cookies.txt` in the project root folder, or open **Tools & Cookies** in the top bar and click **Select Cookies** to load a cookies file from another location.
3. Click **Refresh Status** to refresh the status indicator to `Cookies: Auto-Fallback`.
   - Public videos still download **anonymously at 16 threads** first; `cookies.txt` (**8 threads**) is used automatically only when anonymous access is restricted.

> **Security note:** Never commit or share your `cookies.txt` file—it grants access to your session. `.gitignore` excludes `*cookies*` and `*.txt` (except `requirements.txt` and `example.cookies.txt`).

## Keeping `yt-dlp` Updated

YouTube frequently updates its player scripts, so keeping `yt-dlp` up to date prevents extraction errors:

- **In-app:** Open **Tools & Cookies** in the top bar and click **Update yt-dlp** (runs `yt-dlp -U` in the background; works with portable binaries or self-updating installs).
- **Via `winget`:**
  ```powershell
  winget upgrade yt-dlp.yt-dlp
  ```
- **Via CLI (portable binary):**
  ```powershell
  yt-dlp -U
  ```
