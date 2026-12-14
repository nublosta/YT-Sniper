from __future__ import annotations

import io
import threading
import tkinter as tk
import uuid
from typing import Callable

import customtkinter as ctk
import requests
from PIL import Image

from ..config import THEME
from ..engine import sort_subtitle_options
from ..models import DownloadJob, VideoMetadata

THUMB_SIZE = (256, 144)


def _widget_inside(widget: tk.Misc | None, container: tk.Misc | None) -> bool:
    if widget is None or container is None:
        return False
    try:
        w_path = str(widget)
        c_path = str(container)
        return w_path == c_path or w_path.startswith(c_path + ".")
    except Exception:
        return False


class MultiSelectButton(ctk.CTkButton):
    """Compact button that opens an embedded dark checklist overlay."""

    _active_instance: MultiSelectButton | None = None
    _bound_roots: set[int] = set()

    def __init__(
        self,
        master,
        title: str,
        empty_text: str,
        none_selected_text: str,
        plural_noun: str,
        min_selected: int = 0,
        on_change: Callable[[], None] | None = None,
    ) -> None:
        self._title = title
        self._empty_text = empty_text
        self._none_selected_text = none_selected_text
        self._plural_noun = plural_noun
        self._min_selected = min_selected
        self._on_change = on_change
        self._items: list = []
        self._labels: list[str] = []
        self._search_keys: list[str] = []
        self._vars: list[tk.BooleanVar] = []
        self._checkboxes: list[tuple[ctk.CTkCheckBox, str]] = []
        self._search_entry: ctk.CTkEntry | None = None
        self._forced_disabled = False
        self._popup: ctk.CTkFrame | None = None
        self._is_open: bool = False
        self._cached_size: tuple[int, int] = (0, 0)

        super().__init__(
            master,
            text=empty_text,
            height=32,
            anchor="w",
            fg_color=THEME["surface_alt"],
            hover_color=THEME["secondary_hover"],
            border_width=1,
            border_color=THEME["border"],
            text_color=THEME["text"],
            state="disabled",
            command=self._toggle_popup,
        )

    def set_options(
        self,
        options: list,
        labels: list[str],
        default_indices: list[int],
        search_keys: list[str] | None = None,
    ) -> None:
        self._destroy_popup()
        self._items = list(options)
        self._labels = list(labels)
        self._search_keys = [k.lower() for k in (search_keys if search_keys is not None else labels)]
        defaults = set(default_indices)
        self._vars = [tk.BooleanVar(value=(i in defaults)) for i in range(len(self._items))]
        self._refresh_state()
        self._update_summary()
        if self._items:
            self._build_popup()

    def set_disabled(self, disabled: bool) -> None:
        self._forced_disabled = disabled
        if disabled:
            self.close_popup()
        self._refresh_state()

    def get_selected(self) -> list:
        return [opt for opt, var in zip(self._items, self._vars) if var.get()]

    @classmethod
    def _ensure_root_bindings(cls, root: tk.Misc) -> None:
        rid = id(root)
        if rid not in cls._bound_roots:
            root.bind("<Button-1>", cls._on_root_click, add="+")
            root.bind("<Escape>", cls._on_root_escape, add="+")
            cls._bound_roots.add(rid)

    @classmethod
    def cleanup_root(cls, root: tk.Misc) -> None:
        cls._bound_roots.discard(id(root))

    @classmethod
    def _on_root_click(cls, event) -> None:
        active = cls._active_instance
        if active is None or not active._is_open or active._popup is None:
            return
        if _widget_inside(event.widget, active._popup) or _widget_inside(event.widget, active):
            return
        active.close_popup()
        try:
            active.winfo_toplevel().update_idletasks()
        except Exception:
            pass

    @classmethod
    def _on_root_escape(cls, _event=None) -> None:
        if cls._active_instance is not None:
            cls._active_instance.close_popup()

    def close_popup(self) -> None:
        if MultiSelectButton._active_instance is self:
            MultiSelectButton._active_instance = None
        self._is_open = False
        if self._popup is not None:
            try:
                if self._popup.winfo_exists():
                    self._popup.place_forget()
            except Exception:
                pass
        if self._search_entry is not None:
            try:
                if self._search_entry.winfo_exists():
                    self._search_entry.delete(0, "end")
                    self._apply_filter()
            except Exception:
                pass

    def _destroy_popup(self) -> None:
        self.close_popup()
        if self._popup is not None:
            try:
                if self._popup.winfo_exists():
                    self._popup.destroy()
            except Exception:
                pass
            self._popup = None
        self._checkboxes = []
        self._search_entry = None
        self._cached_size = (0, 0)

    def _refresh_state(self) -> None:
        enabled = bool(self._items) and not self._forced_disabled
        self.configure(state="normal" if enabled else "disabled")

    def _update_summary(self) -> None:
        if not self._items:
            self.configure(text=self._empty_text)
            return
        selected = [lbl for lbl, var in zip(self._labels, self._vars) if var.get()]
        n = len(selected)
        if n == 0:
            text = f"{self._none_selected_text} ▾"
        elif n == 1:
            lbl = selected[0]
            if len(lbl) > 24:
                lbl = lbl[:23] + "…"
            text = f"{lbl} ▾"
        else:
            text = f"{n} {self._plural_noun} selected ▾"
        self.configure(text=text)

    def _get_scale(self) -> float:
        try:
            return float(self._get_widget_scaling()) or 1.0
        except Exception:
            return 1.0

    def _compute_logical_size(self, scale: float) -> tuple[int, int]:
        w = self.winfo_width()
        logical_w = max(260, int(round(w / scale))) if w > 1 else 260
        if len(self._items) > 8:
            logical_h = min(296, 92 + len(self._items) * 32)
        else:
            logical_h = min(260, 56 + len(self._items) * 32)
        return logical_w, logical_h

    def _build_popup(self) -> None:
        self._destroy_popup()
        if not self._items:
            return
        root = self.winfo_toplevel()
        self._ensure_root_bindings(root)
        scale = self._get_scale()
        logical_w, logical_h = self._compute_logical_size(scale)
        has_search = len(self._items) > 8

        popup = ctk.CTkFrame(
            root,
            width=logical_w,
            height=logical_h,
            fg_color=THEME["surface"],
            border_width=1,
            border_color="#2D333F",
            corner_radius=8,
        )
        popup.grid_propagate(False)
        popup.columnconfigure(0, weight=1)
        popup.rowconfigure(2 if has_search else 1, weight=1)

        header = ctk.CTkFrame(popup, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=8, pady=(6, 4))
        header.columnconfigure(0, weight=1)
        ctk.CTkLabel(header, text=self._title, font=ctk.CTkFont(size=11),
                     text_color=THEME["text_muted"], anchor="w").grid(row=0, column=0, sticky="w")
        ctk.CTkButton(header, text="All", width=44, height=22, fg_color=THEME["secondary"],
                      hover_color=THEME["secondary_hover"], command=self._select_all).grid(row=0, column=1, padx=3)
        clear_lbl = "Reset" if self._min_selected >= 1 else "Clear"
        ctk.CTkButton(header, text=clear_lbl, width=52, height=22, fg_color=THEME["secondary"],
                      hover_color=THEME["secondary_hover"], command=self._clear_or_reset).grid(row=0, column=2)

        if has_search:
            self._search_entry = ctk.CTkEntry(
                popup,
                placeholder_text="Filter languages…",
                height=28,
                fg_color=THEME["surface_alt"],
                border_color=THEME["border"],
            )
            self._search_entry.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 6))
            self._search_entry.bind("<KeyRelease>", lambda _e: self._apply_filter())

        scroll = ctk.CTkScrollableFrame(popup, fg_color=THEME["surface_alt"], corner_radius=6)
        scroll.grid(row=2 if has_search else 1, column=0, sticky="nsew", padx=8, pady=(0, 8))
        scroll.columnconfigure(0, weight=1)
        self._checkboxes = []
        for idx, (lbl, var) in enumerate(zip(self._labels, self._vars)):
            cb = ctk.CTkCheckBox(
                scroll,
                text=lbl,
                variable=var,
                fg_color=THEME["accent"],
                hover_color=THEME["accent_hover"],
                command=lambda i=idx: self._on_check(i),
            )
            cb.grid(row=idx, column=0, sticky="ew", padx=8, pady=4)
            key = self._search_keys[idx] if idx < len(self._search_keys) else lbl.lower()
            self._checkboxes.append((cb, key))

        self._popup = popup
        self._cached_size = (logical_w, logical_h)

    def _apply_filter(self) -> None:
        if self._search_entry is None or getattr(self._search_entry, "_placeholder_text_active", False):
            query = ""
        else:
            query = self._search_entry.get().strip().lower()
        for idx, (cb, key) in enumerate(self._checkboxes):
            if not query or query in key:
                cb.grid(row=idx, column=0, sticky="ew", padx=8, pady=4)
            else:
                cb.grid_remove()

    def set_filter(self, query: str) -> None:
        if self._search_entry is None:
            return
        if query and hasattr(self._search_entry, "_deactivate_placeholder"):
            self._search_entry._deactivate_placeholder()
        self._search_entry.delete(0, "end")
        if query:
            self._search_entry.insert(0, query)
        self._apply_filter()

    def _toggle_popup(self) -> None:
        if self._is_open:
            self.close_popup()
            return
        if not self._items:
            return

        root = self.winfo_toplevel()
        self._ensure_root_bindings(root)

        active = MultiSelectButton._active_instance
        if active is not None and active is not self:
            active.close_popup()
            root.update_idletasks()

        if self._popup is None or not self._popup.winfo_exists():
            self._build_popup()
        assert self._popup is not None

        scale = self._get_scale()
        logical_w, logical_h = self._compute_logical_size(scale)
        if (logical_w, logical_h) != self._cached_size:
            self._popup.configure(width=logical_w, height=logical_h)
            self._cached_size = (logical_w, logical_h)

        px_w = int(round(logical_w * scale))
        px_h = int(round(logical_h * scale))
        px_x = self.winfo_rootx() - root.winfo_rootx()
        px_y = self.winfo_rooty() - root.winfo_rooty() + self.winfo_height() + int(round(4 * scale))
        root_w = root.winfo_width()
        root_h = root.winfo_height()
        margin = int(round(8 * scale))
        if root_w > 0 and px_x + px_w > root_w - margin:
            px_x = max(margin, root_w - px_w - margin)
        if root_h > 0 and px_y + px_h > root_h - margin:
            px_y = max(margin, self.winfo_rooty() - root.winfo_rooty() - px_h - int(round(4 * scale)))

        self._is_open = True
        MultiSelectButton._active_instance = self
        self._popup.place(x=px_x / scale, y=px_y / scale)
        self._popup.lift()

    def _on_check(self, idx: int) -> None:
        if self._min_selected >= 1 and sum(1 for v in self._vars if v.get()) < self._min_selected:
            self._vars[idx].set(True)
        self._update_summary()
        if self._on_change:
            self._on_change()

    def _select_all(self) -> None:
        for v in self._vars:
            v.set(True)
        self._update_summary()
        if self._on_change:
            self._on_change()

    def _clear_or_reset(self) -> None:
        if self._min_selected >= 1:
            for i, v in enumerate(self._vars):
                v.set(i == 0)
        else:
            for v in self._vars:
                v.set(False)
        self._update_summary()
        if self._on_change:
            self._on_change()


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
        self._aria2c_ok = False
        self._cookies_ok = False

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
        opts.columnconfigure((0, 1, 2), weight=1)
        ctk.CTkLabel(opts, text="Video Quality", text_color=THEME["text_muted"], anchor="w").grid(
            row=0, column=0, sticky="w")
        ctk.CTkLabel(opts, text="Audio Tracks", text_color=THEME["text_muted"], anchor="w").grid(
            row=0, column=1, sticky="w", padx=(10, 0))
        ctk.CTkLabel(opts, text="Subtitles", text_color=THEME["text_muted"], anchor="w").grid(
            row=0, column=2, sticky="w", padx=(10, 0))

        self.video_menu = ctk.CTkOptionMenu(opts, values=["—"], height=32, dynamic_resizing=False,
                                            fg_color=THEME["surface_alt"], button_color=THEME["secondary"],
                                            button_hover_color=THEME["secondary_hover"],
                                            command=self._on_video_changed)
        self.video_menu.grid(row=1, column=0, sticky="ew", pady=(2, 8))

        self.audio_picker = MultiSelectButton(
            opts,
            title="Audio Tracks (1st = default)",
            empty_text="Best Audio (Auto)",
            none_selected_text="Best Audio (Auto)",
            plural_noun="tracks",
            min_selected=1,
            on_change=self._on_audio_selection_changed,
        )
        self.audio_picker.grid(row=1, column=1, sticky="ew", padx=(10, 0), pady=(2, 8))

        self.sub_picker = MultiSelectButton(
            opts,
            title="Embedded Subtitles",
            empty_text="None available",
            none_selected_text="None selected",
            plural_noun="langs",
            min_selected=0,
        )
        self.sub_picker.grid(row=1, column=2, sticky="ew", padx=(10, 0), pady=(2, 8))

        bottom_row = ctk.CTkFrame(opts, fg_color="transparent")
        bottom_row.grid(row=2, column=0, columnspan=3, sticky="ew")
        bottom_row.columnconfigure(1, weight=1)

        self.mkv_switch = ctk.CTkSwitch(bottom_row, text="Keep original codecs / MKV", progress_color=THEME["accent"])
        self.mkv_switch.grid(row=0, column=0, sticky="w")
        self.speed_hint_lbl = ctk.CTkLabel(
            bottom_row,
            text="",
            anchor="w",
            justify="left",
            wraplength=260,
            font=ctk.CTkFont(size=11),
            text_color=THEME["text_muted"],
        )
        self.speed_hint_lbl.grid(row=0, column=1, sticky="ew", padx=12)
        self.add_btn = ctk.CTkButton(bottom_row, text="Download", height=36, width=150, state="disabled",
                                     fg_color=THEME["accent"], hover_color=THEME["accent_hover"],
                                     font=ctk.CTkFont(weight="bold"), command=self._add)
        self.add_btn.grid(row=0, column=2, sticky="e")

    # ------------------------------------------------------------------ state
    def set_engine_ready(self, ready: bool) -> None:
        self._engine_ready = ready
        self._update_add_state()

    def set_environment(self, yt_dlp_ok: bool, aria2c_ok: bool, cookies_ok: bool) -> None:
        self._engine_ready = yt_dlp_ok
        self._aria2c_ok = aria2c_ok
        self._cookies_ok = cookies_ok
        self._update_add_state()
        self._update_speed_hint()

    def _update_speed_hint(self) -> None:
        if not self.meta:
            self.speed_hint_lbl.configure(text="")
            return
        selected_label = self.video_menu.get()
        v = next((o for o in self.meta.video_options if o.label == selected_label), None)
        height = v.height if (v and not v.is_audio_only and v.height) else 0
        if self._aria2c_ok:
            hint = ("Multi-connection boost active (aria2c • 16 threads, auto-cookie fallback ready)"
                    if self._cookies_ok
                    else "Multi-connection boost active (aria2c • 16 threads)")
            self.speed_hint_lbl.configure(
                text=hint,
                text_color=THEME["success"],
            )
        elif height >= 1440:
            self.speed_hint_lbl.configure(
                text="~1.1 MiB/s YouTube CDN cap on 1440p+ (add aria2c.exe for multi-stream boost)",
                text_color=THEME["warning"],
            )
        else:
            self.speed_hint_lbl.configure(
                text="Standard multi-fragment stream active",
                text_color=THEME["text_muted"],
            )

    def _update_add_state(self) -> None:
        ok = self.meta is not None and self._engine_ready
        self.add_btn.configure(state="normal" if ok else "disabled")

    def begin_loading(self, url: str) -> int:
        self._token += 1
        self.meta = None
        self.audio_picker.set_options([], [], [])
        self.sub_picker.set_options([], [], [])
        self.title_lbl.configure(text="Fetching metadata…")
        self.channel_lbl.configure(text=url)
        self.duration_lbl.configure(text="")
        self.status_lbl.configure(text="", text_color=THEME["error"])
        self.thumb.configure(image=self._placeholder)
        self.speed_hint_lbl.configure(text="")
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
        self.status_lbl.configure(text=message, text_color=THEME["error"])

    def show_cancelled(self, token: int) -> None:
        if token != self._token:
            return
        self._stop_loading()
        self.title_lbl.configure(text="Fetch cancelled")
        self.channel_lbl.configure(text="Paste another URL above to continue.")
        self.status_lbl.configure(text="", text_color=THEME["text_muted"])

    def show_metadata(self, token: int, meta: VideoMetadata) -> None:
        if token != self._token:
            return
        self._stop_loading()
        self.meta = meta
        self.title_lbl.configure(text=meta.title)
        self.channel_lbl.configure(text=f"Channel: {meta.channel}")
        self.duration_lbl.configure(text=f"Duration: {meta.duration_text}")

        v_labels = [o.label for o in meta.video_options]
        self.video_menu.configure(values=v_labels)
        self.video_menu.set(v_labels[0])

        a_labels = [o.label for o in meta.audio_options]
        a_keys = [f"{o.label} {o.language}" for o in meta.audio_options]
        self.audio_picker.set_options(meta.audio_options, a_labels, [0] if meta.audio_options else [], a_keys)

        sel_audio_langs = {a.language for a in self.audio_picker.get_selected() if a.language}
        meta.subtitles = sort_subtitle_options(
            meta.subtitles,
            original_lang=meta.original_language,
            selected_audio_langs=sel_audio_langs,
        )
        s_labels = [s.label for s in meta.subtitles]
        s_keys = [f"{s.label} {s.lang_code}" for s in meta.subtitles]
        self.sub_picker.set_options(meta.subtitles, s_labels, [], s_keys)
        self._on_video_changed(v_labels[0])

        self._update_add_state()
        self._update_speed_hint()
        if meta.thumbnail_url:
            threading.Thread(target=self._load_thumb, args=(token, meta.thumbnail_url), daemon=True).start()

    def _on_audio_selection_changed(self) -> None:
        if not self.meta or not self.meta.subtitles:
            return
        checked_codes = {s.lang_code for s in self.sub_picker.get_selected()}
        sel_audio_langs = {a.language for a in self.audio_picker.get_selected() if a.language}
        new_subs = sort_subtitle_options(
            self.meta.subtitles,
            original_lang=self.meta.original_language,
            selected_audio_langs=sel_audio_langs,
        )
        if [s.lang_code for s in new_subs] == [s.lang_code for s in self.meta.subtitles]:
            return
        self.meta.subtitles = new_subs
        s_labels = [s.label for s in new_subs]
        s_keys = [f"{s.label} {s.lang_code}" for s in new_subs]
        default_indices = [i for i, s in enumerate(new_subs) if s.lang_code in checked_codes]
        self.sub_picker.set_options(new_subs, s_labels, default_indices, s_keys)
        self._on_video_changed()

    def _on_video_changed(self, _value: str = "") -> None:
        if not self.meta:
            return
        selected_label = self.video_menu.get()
        v = next((o for o in self.meta.video_options if o.label == selected_label), None)
        is_audio_only = bool(v and v.is_audio_only)
        self.sub_picker.set_disabled(is_audio_only or not self.meta.subtitles)
        self._update_speed_hint()

    def _load_thumb(self, token: int, url: str) -> None:
        try:
            r = requests.get(url, timeout=15)
            r.raise_for_status()
            img = Image.open(io.BytesIO(r.content)).convert("RGB")
            img.thumbnail((640, 360))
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
        selected_audios = self.audio_picker.get_selected()
        if not selected_audios and self.meta.audio_options:
            selected_audios = [self.meta.audio_options[0]]
        selected_subtitles = [] if v.is_audio_only else self.sub_picker.get_selected()
        job = DownloadJob(
            job_id=uuid.uuid4().hex[:8],
            url=self.meta.url,
            title=self.meta.title,
            video_option=v,
            selected_audios=selected_audios,
            selected_subtitles=selected_subtitles,
            keep_mkv=bool(self.mkv_switch.get()),
        )
        self.on_add(job, self.meta.has_separate_audio)

    def shutdown(self) -> None:
        self.audio_picker._destroy_popup()
        self.sub_picker._destroy_popup()
        try:
            MultiSelectButton.cleanup_root(self.winfo_toplevel())
        except Exception:
            pass
