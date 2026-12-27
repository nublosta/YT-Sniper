from __future__ import annotations

import sys
import tkinter as tk
from tkinter import ttk
from typing import Callable

import customtkinter as ctk

from ..config import THEME
from ..theme import get_focus_ring_color

FOCUS_RING_COLOR = "#FFFFFF"
ALT_STATE_MASK = 0x20000 if sys.platform == "win32" else 0x0008
SHIFT_STATE_MASK = 0x0001


def match_ctrl_letter(
    event,
    *,
    keycode: int,
    letters: tuple[str, ...],
    require_shift: bool = False,
) -> bool:
    """Match a Ctrl+<letter> shortcut independent of active keyboard layout (Latin/Cyrillic)."""
    state = int(getattr(event, "state", 0) or 0)
    if state & ALT_STATE_MASK:
        return False
    if bool(state & SHIFT_STATE_MASK) != require_shift:
        return False
    code = getattr(event, "keycode", None)
    keysym = str(getattr(event, "keysym", "") or "").lower()
    return code == keycode or keysym in letters

_FOCUSABLE_CTK_TYPES = (
    ctk.CTkButton,
    ctk.CTkEntry,
    ctk.CTkCheckBox,
    ctk.CTkSwitch,
    ctk.CTkOptionMenu,
)
_COMPOSITE_CTK_TYPES = (
    ctk.CTkButton,
    ctk.CTkOptionMenu,
    ctk.CTkSwitch,
    ctk.CTkCheckBox,
)
_SINGLE_LINE_ENTRY_TYPES = (
    tk.Entry,
    ctk.CTkEntry,
)
_MULTILINE_TEXT_TYPES = (
    tk.Text,
    ctk.CTkTextbox,
)


def focus_target(widget: tk.Misc) -> tk.Misc:
    """Return the underlying Tk widget that actually receives focus on focus_set()."""
    if isinstance(widget, ctk.CTkEntry):
        inner = getattr(widget, "_entry", None)
        if inner is not None:
            return inner
    elif isinstance(widget, ctk.CTkTextbox):
        inner = getattr(widget, "_textbox", None)
        if inner is not None:
            return inner
    elif isinstance(widget, _COMPOSITE_CTK_TYPES):
        # CustomTkinter delegates focus_set() to _text_label on these widgets.
        lbl = getattr(widget, "_text_label", None)
        if lbl is not None:
            return lbl
        canvas = getattr(widget, "_canvas", None)
        if canvas is not None:
            return canvas
    return widget


def is_widget_focusable(widget: tk.Misc | None, root: tk.Misc | None = None) -> bool:
    """Return True when a widget exists, is enabled, and is mapped inside its window."""
    if widget is None:
        return False
    try:
        if not widget.winfo_exists():
            return False
    except Exception:
        return False

    try:
        if str(widget.cget("state")) == "disabled":
            return False
    except Exception:
        pass

    try:
        stop_at = root if root is not None else widget.winfo_toplevel()
    except Exception:
        stop_at = root

    cur: tk.Misc | None = widget
    while cur is not None and cur is not stop_at:
        try:
            if not cur.winfo_manager():
                return False
        except Exception:
            return False
        try:
            parent_name = cur.winfo_parent()
            cur = cur.nametowidget(parent_name) if parent_name else None
        except Exception:
            return False
    return True


def _colors_equal(a: object, b: object) -> bool:
    return str(a).strip().lower() == str(b).strip().lower()


def is_kbd_focus_visible(widget: tk.Misc) -> bool:
    """Return True when keyboard focus rings should be visible for widget's toplevel."""
    try:
        top = widget.winfo_toplevel()
        return bool(getattr(top, "_kbd_focus_visible", False))
    except Exception:
        return False


def set_kbd_focus_visible(window: tk.Misc, visible: bool) -> None:
    """Toggle focus-visible state for window and hide/show the active widget's ring."""
    try:
        top = window.winfo_toplevel()
    except Exception:
        top = window
    val = bool(visible)
    try:
        top._kbd_focus_visible = val  # type: ignore[attr-defined]
    except Exception:
        pass
    try:
        cur = top.focus_get()
    except Exception:
        cur = None
    if cur is None:
        return
    # Walk up from internal child (_canvas/_entry) to its CTk wrapper if needed.
    node: tk.Misc | None = cur
    for _ in range(4):
        if node is None:
            break
        hook = getattr(node, "_kb_show_ring" if val else "_kb_hide_ring", None)
        if callable(hook):
            try:
                hook()
            except Exception:
                pass
            return
        node = getattr(node, "master", None)


def install_focus_ring(widget: tk.Misc, *, accent_color: str | None = None) -> None:
    """Attach a zero-layout-shift solid white focus ring and keyboard activation bindings."""
    if getattr(widget, "_kb_focus_ring_installed", False):
        return
    widget._kb_focus_ring_installed = True  # type: ignore[attr-defined]
    ring_color = accent_color or FOCUS_RING_COLOR

    target = focus_target(widget)
    if target is not widget and isinstance(widget, _COMPOSITE_CTK_TYPES):
        try:
            tk.Frame.configure(widget, takefocus=0)
        except Exception:
            pass
    try:
        target.configure(takefocus=1)
    except Exception:
        pass

    if isinstance(widget, ctk.CTkOptionMenu):
        try:
            tk.Frame.configure(
                widget,
                highlightthickness=2,
                highlightbackground=THEME["surface"],
                highlightcolor=THEME["surface"],
            )
        except Exception:
            pass

        def _on_opt_focus_in(_event=None) -> None:
            try:
                if not widget.winfo_exists() or str(widget.cget("state")) == "disabled":
                    return
                cur_ring = accent_color or get_focus_ring_color()
                tk.Frame.configure(
                    widget,
                    highlightbackground=cur_ring,
                    highlightcolor=cur_ring,
                )
            except Exception:
                pass

        def _on_opt_focus_out(_event=None) -> None:
            try:
                if not widget.winfo_exists():
                    return
                tk.Frame.configure(
                    widget,
                    highlightbackground=THEME["surface"],
                    highlightcolor=THEME["surface"],
                )
            except Exception:
                pass

        def _open_opt(_event=None) -> str:
            try:
                if str(widget.cget("state")) != "disabled":
                    widget._open_dropdown_menu()
            except Exception:
                pass
            return "break"

        try:
            target.bind("<FocusIn>", _on_opt_focus_in, add="+")
            target.bind("<FocusOut>", _on_opt_focus_out, add="+")
            for seq in ("<space>", "<Return>", "<KP_Enter>"):
                target.bind(seq, _open_opt, add="+")
        except Exception:
            pass
        return

    if not isinstance(widget, (ctk.CTkButton, ctk.CTkEntry, ctk.CTkCheckBox, ctk.CTkSwitch)):
        return

    def _apply_ring() -> None:
        try:
            if not widget.winfo_exists():
                return
            if str(widget.cget("state")) == "disabled":
                return
        except Exception:
            return

        if not getattr(widget, "_kb_ring_active", False):
            try:
                orig_bw = widget.cget("border_width")
            except Exception:
                orig_bw = 0
            try:
                orig_bc = widget.cget("border_color")
            except Exception:
                orig_bc = THEME["border"]
            widget._kb_orig_bw = orig_bw  # type: ignore[attr-defined]
            widget._kb_orig_bc = orig_bc  # type: ignore[attr-defined]
            widget._kb_ring_active = True  # type: ignore[attr-defined]
        cur_ring = accent_color or get_focus_ring_color()
        widget._kb_ring_color = cur_ring  # type: ignore[attr-defined]

        try:
            if isinstance(widget, (ctk.CTkButton, ctk.CTkEntry)):
                orig_bw_val = int(getattr(widget, "_kb_orig_bw", 0) or 0)
                widget.configure(border_width=max(2, orig_bw_val), border_color=cur_ring)
            elif isinstance(widget, ctk.CTkCheckBox):
                widget.configure(border_color=cur_ring)
                # CTkCheckBox._draw paints border_parts with fg_color when checked, hiding border_color.
                canvas = getattr(widget, "_canvas", None)
                if canvas is not None:
                    canvas.itemconfig("border_parts", outline=cur_ring, fill=cur_ring)
            else:
                widget.configure(border_color=cur_ring)
        except Exception:
            pass

    def _on_focus_in(_event=None) -> None:
        if not is_kbd_focus_visible(widget):
            return
        _apply_ring()

    def _on_focus_out(_event=None) -> None:
        if not getattr(widget, "_kb_ring_active", False):
            return
        active_ring = getattr(widget, "_kb_ring_color", ring_color)
        orig_bw = getattr(widget, "_kb_orig_bw", 0)
        orig_bc = getattr(widget, "_kb_orig_bc", THEME["border"])
        widget._kb_ring_active = False  # type: ignore[attr-defined]
        try:
            if not widget.winfo_exists():
                return
            cur_bc = widget.cget("border_color")
        except Exception:
            return
        if _colors_equal(cur_bc, active_ring):
            try:
                if isinstance(widget, (ctk.CTkButton, ctk.CTkEntry)):
                    widget.configure(border_width=orig_bw, border_color=orig_bc)
                elif isinstance(widget, ctk.CTkCheckBox):
                    widget.configure(border_color=orig_bc)
                    if hasattr(widget, "_draw"):
                        widget._draw()
                else:
                    widget.configure(border_color=orig_bc)
            except Exception:
                pass

    widget._kb_show_ring = _apply_ring  # type: ignore[attr-defined]
    widget._kb_hide_ring = _on_focus_out  # type: ignore[attr-defined]
    try:
        target.bind("<FocusIn>", _on_focus_in, add="+")
        target.bind("<FocusOut>", _on_focus_out, add="+")
    except Exception:
        pass

    if isinstance(widget, ctk.CTkButton):
        def _invoke_btn(_event=None) -> str:
            try:
                if str(widget.cget("state")) != "disabled":
                    widget.invoke()
            except Exception:
                pass
            return "break"

        for seq in ("<space>", "<Return>", "<KP_Enter>"):
            try:
                target.bind(seq, _invoke_btn, add="+")
            except Exception:
                pass
    elif isinstance(widget, (ctk.CTkCheckBox, ctk.CTkSwitch)):
        def _toggle_sw(_event=None) -> str:
            try:
                if str(widget.cget("state")) != "disabled":
                    widget.toggle()
                    if isinstance(widget, ctk.CTkCheckBox) and getattr(widget, "_kb_ring_active", False):
                        ring = getattr(widget, "_kb_ring_color", get_focus_ring_color())
                        canvas = getattr(widget, "_canvas", None)
                        if canvas is not None:
                            canvas.itemconfig("border_parts", outline=ring, fill=ring)
            except Exception:
                pass
            return "break"

        try:
            target.bind("<space>", _toggle_sw, add="+")
        except Exception:
            pass


def install_focus_rings_recursive(container: tk.Misc) -> None:
    """Install focus rings on all supported CustomTkinter controls inside container."""
    stack: list[tk.Misc] = [container]
    while stack:
        node = stack.pop()
        if isinstance(node, _FOCUSABLE_CTK_TYPES):
            skip = bool(getattr(node, "_kb_skip_focus", False))
            if not skip:
                try:
                    tf = node.cget("takefocus")
                    if str(tf) == "0":
                        skip = True
                except Exception:
                    pass
            if not skip:
                install_focus_ring(node)
        try:
            children = node.winfo_children()
        except Exception:
            children = []
        if children:
            stack.extend(children)


def bind_tab_traversal(
    window: tk.Misc,
    get_widgets: Callable[[], list[tk.Misc]],
    *,
    enable_arrows: bool = False,
    can_arrow_navigate: Callable[[], bool] | None = None,
) -> Callable[[int], tk.Misc | None]:
    """Bind Tab / Shift+Tab (blocking Tk 9 NextWindow/PrevWindow) and optional Arrow nav."""
    last_serial: list[int] = [0]
    try:
        window._kbd_focus_visible = False  # type: ignore[attr-defined]
    except Exception:
        pass

    def _on_mouse_down(_event=None) -> None:
        set_kbd_focus_visible(window, False)

    try:
        window.bind("<Button-1>", _on_mouse_down, add="+")
    except Exception:
        pass

    def _collect_pairs() -> list[tuple[tk.Misc, tk.Misc]]:
        raw_widgets = get_widgets() or []
        pairs: list[tuple[tk.Misc, tk.Misc]] = []
        seen: set[int] = set()
        for w in raw_widgets:
            if not is_widget_focusable(w, window):
                continue
            t = focus_target(w)
            tid = id(t)
            if tid in seen:
                continue
            seen.add(tid)
            pairs.append((w, t))
        return pairs

    def _find_current_index(pairs: list[tuple[tk.Misc, tk.Misc]]) -> int:
        try:
            cur = window.focus_get()
        except Exception:
            cur = None
        if cur is None:
            return -1
        cur_str = str(cur)
        for idx, (w, t) in enumerate(pairs):
            if cur is t or cur is w or cur_str.startswith(str(w) + "."):
                return idx
        return -1

    def step_focus(direction: int) -> tk.Misc | None:
        pairs = _collect_pairs()
        if not pairs:
            return None

        cur_idx = _find_current_index(pairs)

        if cur_idx >= 0:
            nxt_w, nxt_target = pairs[(cur_idx + direction) % len(pairs)]
        else:
            nxt_w, nxt_target = pairs[0] if direction > 0 else pairs[-1]

        try:
            nxt_target.focus_set()
        except Exception:
            pass
        if is_kbd_focus_visible(window):
            show_hook = getattr(nxt_w, "_kb_show_ring", None)
            if callable(show_hook):
                try:
                    show_hook()
                except Exception:
                    pass

        if isinstance(nxt_target, ttk.Treeview):
            try:
                if not nxt_target.focus():
                    for iid in nxt_target.get_children():
                        if iid != "__empty__":
                            nxt_target.focus(iid)
                            nxt_target.selection_set(iid)
                            break
            except Exception:
                pass
        return nxt_target

    def _handle_tab(direction: int, event=None) -> str:
        serial = int(getattr(event, "serial", 0) or 0)
        if serial and serial == last_serial[0]:
            return "break"
        if serial:
            last_serial[0] = serial
        if not is_kbd_focus_visible(window):
            set_kbd_focus_visible(window, True)
            pairs = _collect_pairs()
            cur_idx = _find_current_index(pairs)
            if cur_idx >= 0:
                cur_w, _cur_t = pairs[cur_idx]
                show_hook = getattr(cur_w, "_kb_show_ring", None)
                if callable(show_hook):
                    try:
                        show_hook()
                    except Exception:
                        pass
                return "break"
        step_focus(direction)
        return "break"

    def _on_tab(event=None) -> str:
        return _handle_tab(1, event)

    def _on_shift_tab(event=None) -> str:
        return _handle_tab(-1, event)

    for seq in ("<Tab>", "<Key-Tab>", "<<NextWindow>>"):
        try:
            window.bind(seq, _on_tab)
        except Exception:
            pass
    for seq in ("<Shift-Tab>", "<Shift-Key-Tab>", "<ISO_Left_Tab>", "<<PrevWindow>>"):
        try:
            window.bind(seq, _on_shift_tab)
        except Exception:
            pass

    if enable_arrows:
        def _on_arrow(direction: int, axis: str, event=None) -> str | None:
            if can_arrow_navigate is not None and not can_arrow_navigate():
                return None
            try:
                cur = window.focus_get()
            except Exception:
                cur = getattr(event, "widget", None)
            if cur is not None and isinstance(cur, _MULTILINE_TEXT_TYPES):
                return None
            if cur is not None and isinstance(cur, _SINGLE_LINE_ENTRY_TYPES) and axis == "horizontal":
                return None
            serial = int(getattr(event, "serial", 0) or 0)
            if serial and serial == last_serial[0]:
                return "break"
            if serial:
                last_serial[0] = serial
            step_focus(direction)
            return "break"

        for seq in ("<Right>",):
            try:
                window.bind(seq, lambda e: _on_arrow(1, "horizontal", e))
            except Exception:
                pass
        for seq in ("<Down>",):
            try:
                window.bind(seq, lambda e: _on_arrow(1, "vertical", e))
            except Exception:
                pass
        for seq in ("<Left>",):
            try:
                window.bind(seq, lambda e: _on_arrow(-1, "horizontal", e))
            except Exception:
                pass
        for seq in ("<Up>",):
            try:
                window.bind(seq, lambda e: _on_arrow(-1, "vertical", e))
            except Exception:
                pass

    return step_focus


def restore_focus(return_widget: tk.Misc | None, master: tk.Misc | None) -> None:
    """Restore keyboard focus to the opener widget, falling back to url_bar.entry or master."""
    if return_widget is not None and is_widget_focusable(return_widget):
        try:
            focus_target(return_widget).focus_set()
            return
        except Exception:
            pass
    if master is not None:
        url_bar = getattr(master, "url_bar", None)
        entry = getattr(url_bar, "entry", None) if url_bar is not None else None
        if entry is not None and is_widget_focusable(entry, master):
            try:
                focus_target(entry).focus_set()
                return
            except Exception:
                pass
        try:
            if master.winfo_exists():
                master.focus_set()
        except Exception:
            pass
