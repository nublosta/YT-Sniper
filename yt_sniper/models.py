from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path


@dataclass
class EnvironmentStatus:
    yt_dlp_ok: bool
    ffmpeg_ok: bool
    ffprobe_ok: bool
    cookies_ok: bool
    cookies_path: Path
    base_dir: Path


@dataclass
class VideoFormatOption:
    label: str
    height: int | None
    fps: int | None
    best_format_id: str | None
    mp4_format_id: str | None
    is_audio_only: bool = False


@dataclass
class AudioTrackOption:
    label: str
    language: str
    role: str
    best_format_id: str
    m4a_format_id: str | None
    bitrate_kbps: int | None = None


@dataclass
class VideoMetadata:
    url: str
    title: str
    channel: str
    duration_seconds: int | None
    duration_text: str
    thumbnail_url: str | None
    video_options: list[VideoFormatOption]
    audio_options: list[AudioTrackOption]
    has_separate_audio: bool


class JobStatus(str, Enum):
    QUEUED = "Queued"
    DOWNLOADING = "Downloading"
    MERGING = "Merging"
    COMPLETED = "Completed"
    CANCELLED = "Cancelled"
    FAILED = "Failed"


@dataclass
class DownloadProgress:
    percent: float = 0.0
    total_size: str = ""
    speed: str = ""
    eta: str = ""
    stage: str = "Queued"
    detail: str = ""


@dataclass
class DownloadJob:
    job_id: str
    url: str
    title: str
    video_option: VideoFormatOption
    audio_option: AudioTrackOption
    keep_mkv: bool
    status: JobStatus = JobStatus.QUEUED
    progress: DownloadProgress = field(default_factory=DownloadProgress)
    error_message: str = ""
    output_path: str = ""
    has_separate_audio: bool = True
