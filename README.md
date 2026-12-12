# YT-Sniper

A modern, dark-themed Windows desktop GUI for [`yt-dlp`](https://github.com/yt-dlp/yt-dlp) and [`ffmpeg`](https://ffmpeg.org/), built with Python and `CustomTkinter`.

## Overview & Features

- **Dark Modern UI** powered by `CustomTkinter`.
- **Automatic Environment Detection**: Checks for `yt-dlp` and `ffmpeg` in the application folder first, then falls back to your system `PATH`.
- **URL Input & Clipboard Watcher**: Includes a **Paste & Fetch** button and an **Auto-detect URL from Clipboard** toggle.
- **Async Metadata & Stream Selection**:
  - Fetches video thumbnail, title, channel name, and duration without freezing the UI.
  - Populates **Video Quality** (e.g., `2160p 60fps`, `1080p`, `720p`, `Audio Only`) and **Audio Track / Language** (original vs. dubbed tracks when available).
  - Optional **Keep original codecs / MKV** switch (defaults to `.mp4` / `.m4a`).
- **Non-Blocking Download Queue**:
  - Real-time progress bar, download speed, and ETA.
  - Saves finished files directly to your Windows `Downloads` folder (`%USERPROFILE%\Downloads`).
  - **Cancel** terminates the entire `yt-dlp` / `ffmpeg` process tree cleanly.
- **Optional Cookies Support**: Supports Netscape `cookies.txt` for members-only or age-restricted videos, while running seamlessly without cookies for public videos.

## Prerequisites

- **Windows 10 / 11**
- **Python 3.10+** (for running from source or building the standalone `.exe`)
- **`yt-dlp`** and **`ffmpeg`** (plus `ffprobe` for certain post-processing tasks)

You can provide `yt-dlp` and `ffmpeg` in either of two ways:

1. **System `PATH` (Recommended)** using `winget`:
   ```powershell
   winget install yt-dlp.yt-dlp
   winget install Gyan.FFmpeg
   ```
2. **Portable binaries**: Download `yt-dlp.exe`, `ffmpeg.exe`, and `ffprobe.exe` and place them directly in the `YT-Sniper` root folder alongside `main.py` (or `YT-Sniper.exe`).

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

Run `build.bat` to package the app with PyInstaller into `YT-Sniper.exe` in the project root:

```cmd
build.bat
```

Place `YT-Sniper.exe` alongside `yt-dlp.exe` and `ffmpeg.exe`, or ensure both tools are available on your system `PATH`.

## Usage

1. Check the top status bar to confirm `yt-dlp` and `ffmpeg` show **Ready**.
2. Paste a YouTube URL and click **Paste & Fetch** (or enable **Auto-detect URL from Clipboard**).
3. Choose your desired **Video Quality**, **Audio Track / Language**, and whether to **Keep original codecs / MKV**.
4. Click **Download** to add the job to the queue. Files are saved to your `Downloads` folder; click **Open Folder** to open it directly.
5. Click **Cancel** at any time to stop the active download and clean up child processes.

## Optional Cookies Configuration

YT-Sniper runs normally without any cookies file (`Cookies: Not Found` in the top bar) for all public videos.

If you want to download **members-only** or **age-restricted** videos:

1. See [`example.cookies.txt`](example.cookies.txt) for instructions and format details.
2. Export your YouTube cookies in Netscape format to `cookies.txt` in the project root folder, or click **Select Cookies** in the top bar to load a cookies file from another location.
3. Click **Reload** to refresh the status indicator to `Cookies: Active`.

> **Security note:** Never commit or share your `cookies.txt` file—it grants access to your session. `.gitignore` already excludes `*cookies*` and `*.txt` (except `requirements.txt` and `example.cookies.txt`).

## Keeping `yt-dlp` Updated

YouTube frequently updates its player scripts, so keeping `yt-dlp` up to date prevents extraction errors:

- **In-app:** Click **Update yt-dlp** in the top bar (runs `yt-dlp -U` in the background; works with portable binaries or self-updating installs).
- **Via `winget`:**
  ```powershell
  winget upgrade yt-dlp.yt-dlp
  ```
- **Via CLI (portable binary):**
  ```powershell
  yt-dlp -U
  ```
