from __future__ import annotations

import json
import locale
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

from .config import AppConfig
from .models import (
    AudioTrackOption,
    DownloadJob,
    DownloadProgress,
    JobStatus,
    VideoFormatOption,
    VideoMetadata,
)

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

LANGUAGE_NAMES = {
    "en": "English", "es": "Spanish", "fr": "French", "de": "German", "pt": "Portuguese",
    "ja": "Japanese", "ko": "Korean", "zh": "Chinese", "hi": "Hindi", "ar": "Arabic",
    "ru": "Russian", "it": "Italian", "tr": "Turkish", "uk": "Ukrainian", "pl": "Polish",
    "nl": "Dutch", "id": "Indonesian", "vi": "Vietnamese", "th": "Thai", "sv": "Swedish",
}

PROGRESS_RE = re.compile(
    r"\[download\]\s+(?P<pct>\d+(?:\.\d+)?)%\s+of\s+~?\s*(?P<total>\S+)"
    r"(?:\s+in\s+\S+)?(?:\s+at\s+(?P<speed>.+?))?(?:\s+ETA\s+(?P<eta>\S+))?(?:\s+\(frag.*\))?\s*$"
)
DEST_RE = re.compile(r"\[download\]\s+Destination:\s+(?P<path>.+)$")
ALREADY_RE = re.compile(r"\[download\]\s+(?P<path>.+)\s+has already been downloaded")
MERGER_RE = re.compile(r'\[Merger\]\s+Merging formats into\s+"(?P<path>.+)"')
EXTRACT_RE = re.compile(r"\[ExtractAudio\]\s+Destination:\s+(?P<path>.+)$")


def _decode_console_bytes(raw: bytes) -> str:
    """Decode console output: UTF-8 first, then locale / cp1251 / cp866 fallbacks."""
    encodings = ["utf-8"]
    pref = (locale.getpreferredencoding(False) or "").lower()
    if pref and pref.replace("-", "") != "utf8":
        encodings.append(pref)
    encodings += ["cp1251", "cp866"]
    for enc in encodings:
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def sanitize_windows_filename(title: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", title or "")
    name = re.sub(r"\s+", " ", name).strip().rstrip(". ")
    return name or "video"


def _is_unknown_metric(value: str) -> bool:
    if not value:
        return True
    return "unknown" in value.lower() or value.strip().upper() in ("N/A", "NA", "--:--")


def format_duration(seconds: int | float | None) -> str:
    if not seconds or seconds <= 0:
        return "Live / Unknown"
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _num(value, default=0.0) -> float:
    return float(value) if isinstance(value, (int, float)) else default


def _is_video(f: dict) -> bool:
    vc = f.get("vcodec")
    h = f.get("height")
    return bool(vc) and vc != "none" and isinstance(h, int) and h > 0


def _is_audio_only(f: dict) -> bool:
    ac = f.get("acodec")
    vc = f.get("vcodec")
    return bool(ac) and ac != "none" and (not vc or vc == "none")


def _video_rank(f: dict) -> tuple:
    video_only = f.get("acodec") in (None, "none")
    return (1 if video_only else 0, _num(f.get("vbr")) or _num(f.get("tbr")))


def _is_mp4_friendly(f: dict) -> bool:
    vc = str(f.get("vcodec") or "").lower()
    return vc.startswith(("avc1", "h264")) or f.get("ext") == "mp4"


def _language_name(code: str) -> str:
    primary = code.split("-")[0].lower()
    return LANGUAGE_NAMES.get(primary, code.upper())


def _parse_video_options(formats: list[dict]) -> list[VideoFormatOption]:
    buckets: dict[tuple[int, int], dict] = {}
    for f in formats:
        if not _is_video(f):
            continue
        fps = int(_num(f.get("fps")))
        key = (f["height"], fps if fps > 30 else 0)
        b = buckets.setdefault(key, {"best": None, "mp4": None})
        if b["best"] is None or _video_rank(f) > _video_rank(b["best"]):
            b["best"] = f
        if _is_mp4_friendly(f) and (b["mp4"] is None or _video_rank(f) > _video_rank(b["mp4"])):
            b["mp4"] = f

    options: list[VideoFormatOption] = []
    for (height, fps), b in sorted(buckets.items(), key=lambda kv: kv[0], reverse=True):
        label = f"{height}p {fps}fps" if fps else f"{height}p"
        best_id = str(b["best"]["format_id"])
        mp4_id = str(b["mp4"]["format_id"]) if b["mp4"] else best_id
        options.append(VideoFormatOption(label, height, fps or None, best_id, mp4_id))
    options.append(VideoFormatOption("Audio Only", None, None, None, None, is_audio_only=True))
    return options


def _parse_audio_options(formats: list[dict]) -> tuple[list[AudioTrackOption], bool]:
    audio = [f for f in formats if _is_audio_only(f)]
    default = AudioTrackOption("Best Audio (Auto)", "", "", "bestaudio", "bestaudio[ext=m4a]")
    if not audio:
        return [default], False

    groups: dict[tuple[str, str], dict] = {}
    for f in audio:
        lang = str(f.get("language") or "").strip()
        note = str(f.get("format_note") or "").lower()
        if "original" in note or "default" in note:
            role = "Original"
        elif "dubbed" in note:
            role = "Dubbed"
        elif "descriptive" in note:
            role = "Audio Description"
        else:
            role = ""
        g = groups.setdefault((lang.lower(), role), {"lang": lang, "role": role, "best": None, "m4a": None})
        is_drc = "drc" in note or "drc" in str(f.get("format_id") or "").lower()
        rate = _num(f.get("abr")) or _num(f.get("tbr"))
        rank = (0 if is_drc else 1, rate)
        if g["best"] is None or rank > g["best_rank"]:
            g["best"], g["best_rank"] = f, rank
        is_m4a = f.get("ext") == "m4a" or str(f.get("acodec") or "").startswith("mp4a")
        if is_m4a and (g["m4a"] is None or rank > g["m4a_rank"]):
            g["m4a"], g["m4a_rank"] = f, rank

    if len(groups) < 2 or all(not k[0] and not k[1] for k in groups):
        return [default], True

    options: list[AudioTrackOption] = []
    for g in groups.values():
        name = _language_name(g["lang"]) if g["lang"] else "Unknown"
        label = name + (f" ({g['role']})" if g["role"] else "")
        rate = int(_num(g["best"].get("abr")) or _num(g["best"].get("tbr")))
        if rate:
            label += f" — {rate} kbps"
        options.append(
            AudioTrackOption(
                label=label,
                language=g["lang"],
                role=g["role"],
                best_format_id=str(g["best"]["format_id"]),
                m4a_format_id=str(g["m4a"]["format_id"]) if g["m4a"] else None,
                bitrate_kbps=rate or None,
            )
        )
    options.sort(key=lambda o: (o.role != "Original", o.label))
    return options, True


def parse_metadata(url: str, data: dict) -> VideoMetadata:
    formats = data.get("formats") or []
    thumb = data.get("thumbnail")
    if not thumb:
        for t in reversed(data.get("thumbnails") or []):
            if t.get("url"):
                thumb = t["url"]
                break
    video_options = _parse_video_options(formats)
    audio_options, has_sep = _parse_audio_options(formats)
    duration = data.get("duration")
    return VideoMetadata(
        url=url,
        title=data.get("title") or "Untitled",
        channel=data.get("uploader") or data.get("channel") or "Unknown Channel",
        duration_seconds=int(duration) if isinstance(duration, (int, float)) else None,
        duration_text=format_duration(duration),
        thumbnail_url=thumb,
        video_options=video_options,
        audio_options=audio_options,
        has_separate_audio=has_sep,
    )


def parse_progress_line(line: str) -> tuple[str, dict] | None:
    line = line.strip()
    if not line:
        return None
    m = PROGRESS_RE.search(line)
    if m:
        return "progress", {
            "percent": float(m.group("pct")),
            "total": m.group("total"),
            "speed": (m.group("speed") or "").strip(),
            "eta": m.group("eta") or "",
        }
    m = MERGER_RE.search(line)
    if m:
        return "merging", {"detail": line, "output_path": m.group("path")}
    m = EXTRACT_RE.search(line)
    if m:
        return "merging", {"detail": line, "output_path": m.group("path").strip()}
    if line.startswith(("[Merger]", "[Fixup", "[ExtractAudio]", "[VideoRemuxer]", "[VideoConvertor]")):
        return "merging", {"detail": line, "output_path": ""}
    m = DEST_RE.search(line)
    if m:
        return "destination", {"output_path": m.group("path").strip()}
    m = ALREADY_RE.search(line)
    if m:
        return "destination", {"output_path": m.group("path").strip(), "already": True}
    return None


class YTDLPEngine:
    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self._lock = threading.Lock()
        self._active_proc: subprocess.Popen | None = None
        self._cancelled = False

    # ------------------------------------------------------------------ helpers
    def _env(self) -> dict:
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        return env

    def _base_cmd(self) -> list[str]:
        env = self.config.check_environment()
        if not env.yt_dlp_ok or self.config.yt_dlp_path is None:
            raise RuntimeError("yt-dlp was not found in the application folder or system PATH.")
        cmd = [str(self.config.yt_dlp_path), "--encoding", "utf-8"]
        if env.ffmpeg_ok and self.config.ffmpeg_path is not None:
            cmd += ["--ffmpeg-location", str(self.config.ffmpeg_path.parent)]
        if env.cookies_ok:
            cmd += ["--cookies", str(self.config.cookies_path)]
        return cmd

    # ----------------------------------------------------------------- metadata
    def fetch_metadata(self, url: str) -> VideoMetadata:
        cmd = self._base_cmd() + ["--dump-single-json", "--no-playlist", "--no-warnings", url]
        try:
            proc = subprocess.run(
                cmd, capture_output=True,
                creationflags=CREATE_NO_WINDOW, env=self._env(), timeout=120,
            )
        except FileNotFoundError:
            raise RuntimeError(f"yt-dlp.exe not found at {self.config.yt_dlp_path}")
        except subprocess.TimeoutExpired:
            raise RuntimeError("Timed out while fetching video metadata.")
        out_text = _decode_console_bytes(proc.stdout or b"")
        err_text = _decode_console_bytes(proc.stderr or b"")
        if proc.returncode != 0 or not out_text.strip():
            err = err_text.strip().splitlines()
            msg = "\n".join(err[-3:]) if err else f"yt-dlp exited with code {proc.returncode}"
            raise RuntimeError(msg)
        try:
            data = json.loads(out_text)
        except json.JSONDecodeError as e:
            raise RuntimeError(f"Could not parse yt-dlp output: {e}")
        return parse_metadata(url, data)

    # ------------------------------------------------------------------- update
    def update_engine(self, on_output: Callable[[str], None] | None = None) -> tuple[bool, str]:
        env = self.config.check_environment()
        if not env.yt_dlp_ok or self.config.yt_dlp_path is None:
            return False, "yt-dlp was not found in the application folder or system PATH."
        try:
            proc = subprocess.Popen(
                [str(self.config.yt_dlp_path), "-U"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                creationflags=CREATE_NO_WINDOW, env=self._env(),
            )
        except OSError as e:
            return False, f"Could not run yt-dlp: {e}"
        lines: list[str] = []
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            line = _decode_console_bytes(raw_line).strip()
            if line:
                lines.append(line)
                if on_output:
                    on_output(line)
        code = proc.wait()
        summary = lines[-1] if lines else ("Update finished." if code == 0 else f"Exited with code {code}")
        return code == 0, summary

    # ----------------------------------------------------------------- download
    def build_download_command(self, job: DownloadJob, has_separate_audio: bool = True) -> list[str]:
        cmd = self._base_cmd() + [
            "--newline", "--progress", "--no-playlist", "--windows-filenames",
            "-o", str(self.config.downloads_dir / "%(title)s.%(ext)s"),
        ]
        a = job.audio_option
        v = job.video_option
        if v.is_audio_only:
            audio_id = a.best_format_id if job.keep_mkv else (a.m4a_format_id or a.best_format_id)
            cmd += ["-f", f"{audio_id}/bestaudio/best"]
            if not job.keep_mkv:
                cmd += ["-x", "--audio-format", "m4a"]
        else:
            video_id = v.best_format_id if job.keep_mkv else (v.mp4_format_id or v.best_format_id)
            if has_separate_audio:
                if a.best_format_id == "bestaudio":
                    if job.keep_mkv:
                        fmt = f"{video_id}+bestaudio/{video_id}"
                    else:
                        fmt = f"{video_id}+bestaudio[ext=m4a]/{video_id}+bestaudio/{video_id}"
                else:
                    audio_id = a.best_format_id if job.keep_mkv else (a.m4a_format_id or a.best_format_id)
                    fmt = f"{video_id}+{audio_id}/{video_id}+bestaudio/{video_id}"
            else:
                fmt = str(video_id)
            cmd += ["-f", fmt, "--merge-output-format", "mkv" if job.keep_mkv else "mp4"]
        cmd.append(job.url)
        return cmd

    def resolve_output_path(self, job: DownloadJob, started_at: float | None = None) -> str:
        """Build the final path from the known output dir + sanitized title (not console output)."""
        if job.video_option.is_audio_only:
            ext = "" if job.keep_mkv else ".m4a"
        else:
            ext = ".mkv" if job.keep_mkv else ".mp4"
        out_dir = self.config.downloads_dir
        expected = out_dir / f"{sanitize_windows_filename(job.title)}{ext}"
        if ext and expected.is_file():
            return str(expected)
        if job.output_path and "\ufffd" not in job.output_path and Path(job.output_path).is_file():
            return job.output_path
        if started_at is not None and out_dir.is_dir():
            audio_exts = {".webm", ".opus", ".m4a", ".mp3", ".ogg"}
            best: Path | None = None
            best_mtime = 0.0
            try:
                for p in out_dir.iterdir():
                    if not p.is_file() or p.suffix.lower() in (".part", ".ytdl"):
                        continue
                    if ext:
                        if p.suffix.lower() != ext:
                            continue
                    elif p.suffix.lower() not in audio_exts:
                        continue
                    mtime = p.stat().st_mtime
                    if mtime >= started_at - 2.0 and mtime > best_mtime:
                        best, best_mtime = p, mtime
            except OSError:
                pass
            if best is not None:
                return str(best)
        return str(expected)

    def run_download(
        self,
        job: DownloadJob,
        on_progress: Callable[[DownloadProgress], None],
        on_log: Callable[[str], None],
        has_separate_audio: bool = True,
    ) -> tuple[JobStatus, str]:
        try:
            cmd = self.build_download_command(job, has_separate_audio)
        except RuntimeError as e:
            return JobStatus.FAILED, str(e)
        started_at = time.time()
        with self._lock:
            self._cancelled = False
        try:
            proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                creationflags=CREATE_NO_WINDOW, env=self._env(),
            )
        except OSError as e:
            return JobStatus.FAILED, f"Could not start yt-dlp.exe: {e}"
        with self._lock:
            self._active_proc = proc

        # Weighted overall progress: video stream dominates, audio stream is small.
        expect_two = (not job.video_option.is_audio_only) and has_separate_audio
        weights = [0.88, 0.12] if expect_two else [1.0]
        stream_idx = 0
        progress = DownloadProgress(stage="Starting", detail="Starting yt-dlp…")
        on_progress(progress)
        last_error = ""
        last_speed = ""
        last_eta = ""
        assert proc.stdout is not None
        try:
            for raw in proc.stdout:
                line = _decode_console_bytes(raw).rstrip()
                if not line:
                    continue
                on_log(line)
                if line.startswith("ERROR"):
                    last_error = line
                parsed = parse_progress_line(line)
                if not parsed:
                    continue
                kind, info = parsed
                if kind == "destination":
                    if info.get("output_path"):
                        job.output_path = info["output_path"]
                    if progress.percent > 0 and stream_idx < len(weights) - 1 and not info.get("already"):
                        stream_idx += 1
                elif kind == "progress":
                    base = sum(weights[:stream_idx])
                    w = weights[min(stream_idx, len(weights) - 1)]
                    overall = min(100.0, (base + w * info["percent"] / 100.0) * 100.0)
                    total = "" if _is_unknown_metric(info["total"]) else info["total"]
                    if not _is_unknown_metric(info["speed"]):
                        last_speed = info["speed"]
                    if not _is_unknown_metric(info["eta"]):
                        last_eta = info["eta"]
                    detail = ("Starting stream..." if not (last_speed or last_eta)
                              else f"Stream {min(stream_idx + 1, len(weights))}/{len(weights)}")
                    progress = DownloadProgress(
                        percent=max(overall, progress.percent if stream_idx else 0.0),
                        total_size=total, speed=last_speed, eta=last_eta,
                        stage="Downloading", detail=detail,
                    )
                    on_progress(progress)
                elif kind == "merging":
                    if info.get("output_path"):
                        job.output_path = info["output_path"]
                    progress = DownloadProgress(
                        percent=99.0 if progress.percent < 99.0 else progress.percent,
                        stage="Merging", detail=info["detail"],
                    )
                    on_progress(progress)
        finally:
            code = proc.wait()
            with self._lock:
                self._active_proc = None
                cancelled = self._cancelled

        if cancelled:
            return JobStatus.CANCELLED, "Cancelled by user."
        if code == 0:
            job.output_path = self.resolve_output_path(job, started_at=started_at)
            return JobStatus.COMPLETED, ""
        return JobStatus.FAILED, last_error or f"yt-dlp exited with code {code}"

    def cancel_active_download(self) -> bool:
        """Kill the active yt-dlp process tree (including child ffmpeg.exe)."""
        with self._lock:
            proc = self._active_proc
            if proc is None or proc.poll() is not None:
                return False
            self._cancelled = True
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"], creationflags=CREATE_NO_WINDOW,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5,
            )
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        return True
