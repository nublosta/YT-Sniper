# YT-Sniper

A modern, dark-themed Windows desktop GUI for [`yt-dlp`](https://github.com/yt-dlp/yt-dlp) and [`ffmpeg`](https://ffmpeg.org/) (with optional [`aria2c`](https://aria2.github.io/) acceleration), built with Python and `CustomTkinter`.

## Overview & Features

- **Dark Modern UI**: Built with `CustomTkinter`, featuring borderless embedded multi-select dropdown panels.
- **Automatic Environment Detection**: Checks for `yt-dlp`, `ffmpeg`, `ffprobe`, and optional `aria2c` / `deno` in the application folder first, then falls back to your system `PATH`.
- **URL Input & Clipboard Watcher**: Includes **Paste & Fetch**, **Auto-detect URL from Clipboard**, layout-independent keyboard shortcuts (`Ctrl+V`, `Ctrl+C`, `Ctrl+X`, `Ctrl+A` regardless of active Windows keyboard layout), and dark right-click context menus.
- **Multi-Track Audio Selection**: Select one or multiple audio streams (`--audio-multistreams`), automatically setting the first checked track as the default audio stream in the output file.
- **Embedded Multi-Language Subtitles**: Multi-select human-authored subtitle tracks (`--embed-subs`). Automatically converts subtitles to `srt`/`mov_text` for `.mp4` compatibility, or keeps native streams when **Keep original codecs / MKV** is enabled.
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
- **Guided Dependency Onboarding**: Missing `yt-dlp`, `ffmpeg`/`ffprobe`, or `aria2c` triggers a dark guided modal with direct links to official GitHub releases, exact filenames/archives to extract, a one-click **Open YT-Sniper Folder** button, and **Reload & Check Again**. Clicking any **Missing** status badge in the top bar opens its guide directly.
- **Optional `aria2c` Acceleration**: Automatically detects `aria2c.exe` (local folder or `PATH`) to split direct HTTPS streams across 8/16 parallel connections, with a quality-aware speed hint in the UI.
- **Isolated `%TEMP%` Staging & Clean Cancel**: Stages all intermediate video, audio, subtitle, and partial files in `%TEMP%\YT-Sniper\<job_id>` and places only the final merged file in `%USERPROFILE%\Downloads`. Clicking **Cancel** terminates the full `yt-dlp`/`ffmpeg`/`aria2c` process tree and deletes the staging folder immediately; stale temp folders older than 24 hours are purged on startup.
- **Copyable, Collapsible Console Log & Clear Logs**: Read-only live log console supporting `Ctrl+C` / `Ctrl+A`, right-click `Copy Selected` / `Copy All Logs`, a **Clear Logs** button, and a **Console Log** collapse/expand toggle (shrinking the window height cleanly and surfacing an error badge if an error occurs while collapsed).
- **Multi-Language Runtime UI Localization (9 Languages)**: Switch live without restarting via the top header dropdown (`English`, `Українська`, `Español`, `Português (BR)`, `हिन्दी`, `Bahasa Indonesia`, `Türkçe`, `Polski`, `Deutsch`). Auto-detects your OS language on first launch and saves preferences cleanly across launches.

## Prerequisites

- **Windows 10 / 11**
- **Python 3.10+** (for running from source or building the standalone `.exe`)
- **`yt-dlp`**, **`ffmpeg`**, and **`ffprobe`** (both `ffmpeg` and `ffprobe` are required for merging and post-processing)
- **Optional: `aria2c` & `deno`** (`aria2c` enables multi-connection HTTPS boost on 1440p/4K streams; `deno` provides a JS runtime for `yt-dlp` when needed)

You can install the tools via `winget` on system `PATH`, or place portable `.exe` binaries next to `main.py` / `YT-Sniper.exe`:

1. **System `PATH` (Recommended)** using `winget`:
   ```powershell
   winget install yt-dlp.yt-dlp
   winget install Gyan.FFmpeg
   winget install -e --id aria2.aria2   # Optional, for multi-connection acceleration
   ```
2. **Portable binaries**: Place `yt-dlp.exe`, `ffmpeg.exe`, `ffprobe.exe`, and (optionally) `aria2c.exe` directly in the `YT-Sniper` root folder alongside `main.py` (or `YT-Sniper.exe`).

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

### Building a Standalone Executable (Optional)

Run `build.bat` to package the app with PyInstaller into `YT-Sniper.exe` in the project root, embedding the custom multi-resolution application icon (`assets/yt_sniper.ico`) into both the executable and all app/dialog windows:

```cmd
build.bat
```

Place `YT-Sniper.exe` alongside `yt-dlp.exe`, `ffmpeg.exe` (and optionally `aria2c.exe`), or ensure those tools are available on your system `PATH`.

## Usage

1. Check the top status pill to confirm tools show **Ready** (hover for tool breakdown, or click **Tools & Cookies** to inspect `yt-dlp`, `ffmpeg`, `aria2c`, `deno`, update `yt-dlp`, or configure `cookies.txt`).
2. Paste a YouTube URL and click **Paste & Fetch** (or enable **Auto-detect URL from Clipboard**).
3. Choose **Video Quality**, **Audio Tracks** (multi-select), **Subtitles** (multi-select), and whether to **Keep original codecs / MKV**.
4. Click **Download** to queue the job. Finished files are saved to your Windows `Downloads` folder; use **Open Folder** to open it directly, or **Clear Logs** / **Clear Finished** to tidy the panel.
5. Click **Cancel** at any time to terminate child processes and delete the job's temporary staging files immediately.

## Optional Cookies Configuration

YT-Sniper runs anonymously by default (`Cookies: Not Found` in the top bar) for all public videos.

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
