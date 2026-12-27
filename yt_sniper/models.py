from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path


class ErrorCategory(str, Enum):
    AUTH_REQUIRED = "auth_required"
    COOKIES_INVALID = "cookies_invalid"
    HTTP_BLOCKED = "http_blocked"
    FORMAT_UNAVAILABLE = "format_unavailable"
    VIDEO_UNAVAILABLE = "video_unavailable"
    NETWORK_ERROR = "network_error"
    DEPENDENCY_MISSING = "dependency_missing"
    DISK_SPACE = "disk_space"
    UNKNOWN = "unknown"


@dataclass
class TranslatedError:
    category: ErrorCategory
    reason: str
    raw_log: str = ""
    reason_key: str = ""
    reason_kwargs: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ToolUpdateInfo:
    can_auto_update: bool = False
    update_method: str | None = None


@dataclass
class EnvironmentStatus:
    yt_dlp_ok: bool
    ffmpeg_ok: bool
    ffprobe_ok: bool
    cookies_ok: bool
    cookies_path: Path
    base_dir: Path
    aria2c_ok: bool = False
    deno_ok: bool = False
    tool_update_info: dict[str, ToolUpdateInfo] = field(default_factory=dict)
    cookies_status: str = "not_set"

    def __post_init__(self) -> None:
        if self.cookies_ok and self.cookies_status == "not_set":
            self.cookies_status = "valid"


@dataclass
class VideoFormatOption:
    label: str
    height: int | None
    fps: int | None
    best_format_id: str | None
    mp4_format_id: str | None
    is_audio_only: bool = False
    best_size_bytes: int | None = None
    mp4_size_bytes: int | None = None


@dataclass
class AudioTrackOption:
    label: str
    language: str
    role: str
    best_format_id: str
    m4a_format_id: str | None
    bitrate_kbps: int | None = None
    filesize_bytes: int | None = None
    note_label: str = ""
    is_auto_dub: bool = False


@dataclass
class SubtitleTrackOption:
    lang_code: str
    label: str
    is_auto: bool = False
    raw_name: str = ""


@dataclass
class PlaylistEntry:
    id: str
    title: str
    url: str
    duration_seconds: int | None = None
    duration_text: str = ""
    thumbnail_url: str | None = None
    channel: str = ""
    author_id: str = ""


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
    subtitles: list[SubtitleTrackOption] = field(default_factory=list)
    original_language: str = ""
    original_title: str = ""
    original_thumbnail_url: str | None = None
    is_playlist: bool = False
    is_show: bool = False
    playlist_kind: str = ""
    entry_count: int = 0
    entries: list[PlaylistEntry] = field(default_factory=list)
    live_status: str = ""
    playlist_limit_applied: int | None = None
    has_more_entries: bool = False
    upload_date: str = ""
    description: str = ""

    def __post_init__(self) -> None:
        if not self.original_title:
            self.original_title = self.title
        if self.original_thumbnail_url is None and self.thumbnail_url is not None:
            self.original_thumbnail_url = self.thumbnail_url
        if self.is_show and not self.playlist_kind:
            self.playlist_kind = "show"
        elif self.playlist_kind == "show":
            self.is_show = True
        elif self.is_playlist and not self.playlist_kind:
            self.playlist_kind = "playlist"


class JobStatus(str, Enum):
    QUEUED = "Queued"
    WAITING_LIVE = "Waiting"
    DOWNLOADING = "Downloading"
    MERGING = "Merging"
    PAUSED = "Paused"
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
    detail_key: str = ""
    detail_kwargs: dict[str, str] = field(default_factory=dict)


@dataclass
class DownloadJob:
    job_id: str
    url: str
    title: str
    video_option: VideoFormatOption
    selected_audios: list[AudioTrackOption] = field(default_factory=list)
    selected_subtitles: list[SubtitleTrackOption] = field(default_factory=list)
    keep_mkv: bool = False
    status: JobStatus = JobStatus.QUEUED
    progress: DownloadProgress = field(default_factory=DownloadProgress)
    error_message: str = ""
    error_key: str = ""
    error_kwargs: dict[str, str] = field(default_factory=dict)
    output_path: str = ""
    has_separate_audio: bool = True
    force_cookies: bool = False
    raw_error_log: str = ""
    remove_sponsors: bool = False
    localize_title: bool = False
    needs_title_localization: bool = False
    live_status: str = ""
    wait_for_live_end: bool = False
    is_resuming: bool = False
    channel: str = ""
    upload_date: str = ""
    description: str = ""
