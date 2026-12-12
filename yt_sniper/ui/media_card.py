from __future__ import annotations

import io
import threading
import uuid
from typing import Callable

import customtkinter as ctk
import requests
from PIL import Image

from ..config import THEME
from ..models import DownloadJob, VideoMetadata

THUMB_SIZE = (256, 144)


class MediaCard(ctk.CTkFrame):
    def __init__(self, master, ui_call: Callable[[Callable], None],
                 on_add: Callable[[DownloadJob, bool], None]) -> None:
        super().__init__(master, fg_color=THEME["surface"], corner_radius=12,
                         border_width=1, border_color=THEME["border"])
        self.ui_call = ui_call
        self.on_add = on_add
        self.meta: VideoMetadata | None = None
        self._token = 0
        self._engine_ready = True

        self.columnconfigure(1, weight=1)
        placeholder = Image.new("RGB", THUMB_SIZE, THEME["surface_alt"])
        self._placeholder = ctk.CTkImage(placeholder, size=THUMB_SIZE)
        self.thumb = ctk.CTkLabel(self, text="", image=self._placeholder, width=THUMB_SIZE[0], height=THUMB_SIZE[1])
        self.thumb.grid(row=0, column=0, rowspan=2, padx=16, pady=16, sticky="n")

        info = ctk.CTkFrame(self, fg_color="transparent")
        info.grid(row=0, column=1, padx=(0, 16), pady=(16, 0), sticky="nsew")
        info.columnconfigure(0, weight=1)
        self.title_lbl = ctk.CTkLabel(info, text="No video loaded", anchor="w", justify="left", wraplength=480,
                                      font=ctk.CTkFont(size=16, weight="bold"))
        self.title_lbl.grid(row=0, column=0, sticky="ew")
        self.channel_lbl = ctk.CTkLabel(info, text="Paste a URL above to begin.", anchor="w",
                                        text_color=THEME["text_muted"])
        self.channel_lbl.grid(row=1, column=0, sticky="ew", pady=(4, 0))
        self.duration_lbl = ctk.CTkLabel(info, text="", anchor="w", text_color=THEME["text_muted"])
        self.duration_lbl.grid(row=2, column=0, sticky="ew")
        self.loading = ctk.CTkProgressBar(info, mode="indeterminate", progress_color=THEME["accent"], height=6)
        self.loading.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        self.loading.grid_remove()
        self.status_lbl = ctk.CTkLabel(info, text="", anchor="w", justify="left", wraplength=480,
                                       text_color=THEME["error"])
        self.status_lbl.grid(row=4, column=0, sticky="ew", pady=(6, 0))

        opts = ctk.CTkFrame(self, fg_color="transparent")
        opts.grid(row=1, column=1, padx=(0, 16), pady=(8, 16), sticky="sew")
        opts.columnconfigure((0, 1), weight=1)
        ctk.CTkLabel(opts, text="Video Quality", text_color=THEME["text_muted"], anchor="w").grid(
            row=0, column=0, sticky="w")
        ctk.CTkLabel(opts, text="Audio Track / Language", text_color=THEME["text_muted"], anchor="w").grid(
            row=0, column=1, sticky="w", padx=(10, 0))
        self.video_menu = ctk.CTkOptionMenu(opts, values=["—"], height=32, dynamic_resizing=False,
                                            fg_color=THEME["surface_alt"], button_color=THEME["secondary"],
                                            button_hover_color=THEME["secondary_hover"])
        self.video_menu.grid(row=1, column=0, sticky="ew", pady=(2, 8))
        self.audio_menu = ctk.CTkOptionMenu(opts, values=["—"], height=32, dynamic_resizing=False,
                                            fg_color=THEME["surface_alt"], button_color=THEME["secondary"],
                                            button_hover_color=THEME["secondary_hover"])
        self.audio_menu.grid(row=1, column=1, sticky="ew", padx=(10, 0), pady=(2, 8))

        self.mkv_switch = ctk.CTkSwitch(opts, text="Keep original codecs / MKV", progress_color=THEME["accent"])
        self.mkv_switch.grid(row=2, column=0, sticky="w")
        self.add_btn = ctk.CTkButton(opts, text="Download", height=36, width=150, state="disabled",
                                     fg_color=THEME["accent"], hover_color=THEME["accent_hover"],
                                     font=ctk.CTkFont(weight="bold"), command=self._add)
        self.add_btn.grid(row=2, column=1, sticky="e")

    # ------------------------------------------------------------------ state
    def set_engine_ready(self, ready: bool) -> None:
        self._engine_ready = ready
        self._update_add_state()

    def _update_add_state(self) -> None:
        ok = self.meta is not None and self._engine_ready
        self.add_btn.configure(state="normal" if ok else "disabled")

    def begin_loading(self, url: str) -> int:
        self._token += 1
        self.meta = None
        self.title_lbl.configure(text="Fetching metadata…")
        self.channel_lbl.configure(text=url)
        self.duration_lbl.configure(text="")
        self.status_lbl.configure(text="")
        self.thumb.configure(image=self._placeholder)
        self.loading.grid()
        self.loading.start()
        self._update_add_state()
        return self._token

    def _stop_loading(self) -> None:
        self.loading.stop()
        self.loading.grid_remove()

    def show_error(self, token: int, message: str) -> None:
        if token != self._token:
            return
        self._stop_loading()
        self.title_lbl.configure(text="Could not load video")
        self.channel_lbl.configure(text="")
        self.status_lbl.configure(text=message)

    def show_metadata(self, token: int, meta: VideoMetadata) -> None:
        if token != self._token:
            return
        self._stop_loading()
        self.meta = meta
        self.title_lbl.configure(text=meta.title)
        self.channel_lbl.configure(text=f"Channel: {meta.channel}")
        self.duration_lbl.configure(text=f"Duration: {meta.duration_text}")
        v_labels = [o.label for o in meta.video_options]
        a_labels = [o.label for o in meta.audio_options]
        self.video_menu.configure(values=v_labels)
        self.video_menu.set(v_labels[0])
        self.audio_menu.configure(values=a_labels)
        self.audio_menu.set(a_labels[0])
        self._update_add_state()
        if meta.thumbnail_url:
            threading.Thread(target=self._load_thumb, args=(token, meta.thumbnail_url), daemon=True).start()

    def _load_thumb(self, token: int, url: str) -> None:
        try:
            r = requests.get(url, timeout=15)
            r.raise_for_status()
            img = Image.open(io.BytesIO(r.content)).convert("RGB")
            img.thumbnail((640, 360))
            # Center-crop to 16:9
            w, h = img.size
            target_h = int(w * 9 / 16)
            if target_h < h:
                top = (h - target_h) // 2
                img = img.crop((0, top, w, top + target_h))
            img = img.resize(THUMB_SIZE, Image.LANCZOS)
        except Exception:
            return

        def apply() -> None:
            if token != self._token:
                return
            self._thumb_img = ctk.CTkImage(img, size=THUMB_SIZE)
            self.thumb.configure(image=self._thumb_img)

        self.ui_call(apply)

    def _add(self) -> None:
        if not self.meta:
            return
        v = next(o for o in self.meta.video_options if o.label == self.video_menu.get())
        a = next(o for o in self.meta.audio_options if o.label == self.audio_menu.get())
        job = DownloadJob(job_id=uuid.uuid4().hex[:8], url=self.meta.url, title=self.meta.title,
                          video_option=v, audio_option=a, keep_mkv=bool(self.mkv_switch.get()))
        self.on_add(job, self.meta.has_separate_audio)
