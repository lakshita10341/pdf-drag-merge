#!/usr/bin/env python3
"""Native GTK4 + Libadwaita drag-and-drop PDF merger.

Drag one PDF card directly onto another PDF card to merge them instantly,
or drag PDFs from Nautilus/Files straight onto a card or the drop canvas.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
from typing import Optional
import uuid

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk  # noqa: E402

import pdf_core  # noqa: E402

APP_ID = "io.github.pdfdragmerge.App"
APP_TITLE = "PDF Stack"
CARD_DRAG_PREFIX = "pdf-drag-merge-card:"
CONFIG_PATH = Path.home() / ".config" / "pdf-drag-merge" / "settings.json"

APP_CSS = """
.drop-canvas {
  transition: background-color 140ms ease, border-color 140ms ease;
}

.drop-canvas.canvas-drag-hover {
  background-color: alpha(@accent_bg_color, 0.08);
}

.empty-drop-frame {
  border: 2px dashed alpha(@view_fg_color, 0.22);
  border-radius: 18px;
  padding: 36px 28px;
  margin: 24px;
  background-color: alpha(@card_bg_color, 0.65);
  transition: border-color 140ms ease, background-color 140ms ease;
}

.drop-canvas.canvas-drag-hover .empty-drop-frame {
  border-color: @accent_bg_color;
  background-color: alpha(@accent_bg_color, 0.10);
}

.pdf-card {
  background-color: @card_bg_color;
  color: @card_fg_color;
  border-radius: 14px;
  border: 2px solid alpha(@view_fg_color, 0.10);
  box-shadow: 0 2px 8px alpha(black, 0.08);
  padding: 10px;
  transition: border-color 120ms ease, box-shadow 120ms ease, background-color 120ms ease, opacity 120ms ease;
}

.pdf-card:hover {
  border-color: alpha(@view_fg_color, 0.22);
  box-shadow: 0 4px 14px alpha(black, 0.12);
}

.pdf-card.dragging {
  opacity: 0.45;
}

.pdf-card.drop-hover {
  border-color: @accent_bg_color;
  background-color: mix(@card_bg_color, @accent_bg_color, 0.14);
  box-shadow: 0 0 0 3px alpha(@accent_bg_color, 0.28), 0 8px 22px alpha(black, 0.18);
}

.pdf-card.merging {
  opacity: 0.72;
  border-color: @accent_bg_color;
}

.pdf-thumb-frame {
  background-color: @view_bg_color;
  border-radius: 8px;
  border: 1px solid alpha(@view_fg_color, 0.08);
}

.merge-overlay-pill {
  background-color: @accent_bg_color;
  color: @accent_fg_color;
  border-radius: 12px;
  padding: 10px 14px;
  font-weight: 700;
  box-shadow: 0 4px 14px alpha(black, 0.28);
}

.page-badge {
  background-color: alpha(@view_fg_color, 0.10);
  color: @view_fg_color;
  border-radius: 999px;
  padding: 2px 8px;
  font-size: 0.82em;
  font-weight: 600;
}

.pdf-card-title {
  font-weight: 600;
}

.pdf-card-meta {
  font-size: 0.85em;
  opacity: 0.72;
}

.bottom-bar {
  background-color: @headerbar_bg_color;
  border-top: 1px solid alpha(@view_fg_color, 0.10);
  padding: 10px 16px;
}

.card-close-btn {
  min-width: 24px;
  min-height: 24px;
  padding: 0;
  border-radius: 999px;
}

.compact-hint {
  font-size: 0.88em;
  opacity: 0.72;
}

.error-badge {
  background-color: alpha(@error_bg_color, 0.18);
  color: @error_color;
  border-radius: 999px;
  padding: 2px 8px;
  font-size: 0.80em;
  font-weight: 600;
}
"""


@dataclass
class Settings:
    replace_target: bool = False
    remove_source_card: bool = True
    auto_merge_multi_drop: bool = False

    @classmethod
    def load(cls) -> "Settings":
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            return cls(
                replace_target=bool(data.get("replace_target", False)),
                remove_source_card=bool(data.get("remove_source_card", True)),
                auto_merge_multi_drop=bool(data.get("auto_merge_multi_drop", False)),
            )
        except Exception:
            return cls()

    def save(self) -> None:
        try:
            CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
            CONFIG_PATH.write_text(
                json.dumps(
                    {
                        "replace_target": self.replace_target,
                        "remove_source_card": self.remove_source_card,
                        "auto_merge_multi_drop": self.auto_merge_multi_drop,
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
        except OSError:
            pass


@dataclass
class UndoEntry:
    result: pdf_core.MergeResult
    target_card_id: str
    previous_target_path: str
    previous_target_info: Optional[pdf_core.PdfInfo]
    removed_cards: list[tuple[int, str, str, Optional[pdf_core.PdfInfo]]] = field(default_factory=list)
    created_card_id: Optional[str] = None


def _reveal_in_files(path: str) -> None:
    """Open the containing folder and highlight the file if supported."""
    abs_path = os.path.abspath(path)
    uri = Gio.File.new_for_path(abs_path).get_uri()
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        bus.call_sync(
            "org.freedesktop.FileManager1",
            "/org/freedesktop/FileManager1",
            "org.freedesktop.FileManager1",
            "ShowItems",
            GLib.Variant("(ass)", ([uri], "")),
            None,
            Gio.DBusCallFlags.NONE,
            2000,
            None,
        )
        return
    except Exception:
        pass
    parent_uri = Gio.File.new_for_path(os.path.dirname(abs_path)).get_uri()
    try:
        Gio.AppInfo.launch_default_for_uri(parent_uri, None)
    except Exception:
        pass


def _open_file(path: str) -> None:
    uri = Gio.File.new_for_path(os.path.abspath(path)).get_uri()
    try:
        Gio.AppInfo.launch_default_for_uri(uri, None)
    except Exception:
        pass


def _extract_pdf_paths_from_filelist(file_list: Gdk.FileList) -> tuple[list[str], list[str]]:
    """Return (pdf_paths, ignored_names) from a Gdk.FileList."""
    pdfs: list[str] = []
    ignored: list[str] = []
    for gfile in file_list.get_files():
        local_path = gfile.get_path()
        if not local_path:
            ignored.append(gfile.get_basename() or "remote item")
            continue
        if pdf_core.is_pdf(local_path):
            pdfs.append(os.path.abspath(local_path))
        else:
            ignored.append(os.path.basename(local_path))
    return pdfs, ignored


class PdfCard(Gtk.Overlay):
    """Visual PDF card supporting drag-out and drop-onto merging."""

    def __init__(self, window: "PDFStackWindow", path: str, info: Optional[pdf_core.PdfInfo] = None) -> None:
        super().__init__()
        self.window = window
        self.card_id = uuid.uuid4().hex
        self.path = os.path.abspath(path)
        self.info = info
        self._busy = False
        self._hover_count = 0

        self.set_size_request(196, 232)
        self.set_valign(Gtk.Align.START)

        # Card body
        self.container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.container.add_css_class("pdf-card")
        self.container.set_size_request(196, 232)
        self.set_child(self.container)

        # Thumbnail frame with floating remove button
        thumb_overlay = Gtk.Overlay()
        thumb_overlay.set_vexpand(True)

        self.thumb_frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.thumb_frame.add_css_class("pdf-thumb-frame")
        self.thumb_frame.set_size_request(172, 146)
        self.thumb_frame.set_vexpand(True)
        self.thumb_frame.set_halign(Gtk.Align.FILL)
        self.thumb_frame.set_overflow(Gtk.Overflow.HIDDEN)

        self.thumb_stack = Gtk.Stack()
        self.thumb_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.thumb_stack.set_vexpand(True)
        self.thumb_stack.set_hexpand(True)

        placeholder = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        placeholder.set_valign(Gtk.Align.CENTER)
        placeholder.set_halign(Gtk.Align.CENTER)
        icon = Gtk.Image.new_from_icon_name("application-pdf-symbolic")
        icon.set_pixel_size(48)
        icon.set_opacity(0.55)
        placeholder.append(icon)
        self.thumb_stack.add_named(placeholder, "placeholder")

        self.picture = Gtk.Picture()
        self.picture.set_content_fit(Gtk.ContentFit.CONTAIN)
        self.picture.set_can_shrink(True)
        self.picture.set_halign(Gtk.Align.FILL)
        self.picture.set_valign(Gtk.Align.FILL)
        self.thumb_stack.add_named(self.picture, "image")

        self.thumb_frame.append(self.thumb_stack)
        thumb_overlay.set_child(self.thumb_frame)

        # Remove button (top-right corner)
        remove_btn = Gtk.Button.new_from_icon_name("window-close-symbolic")
        remove_btn.add_css_class("card-close-btn")
        remove_btn.add_css_class("osd")
        remove_btn.set_halign(Gtk.Align.END)
        remove_btn.set_valign(Gtk.Align.START)
        remove_btn.set_margin_top(6)
        remove_btn.set_margin_end(6)
        remove_btn.set_tooltip_text("Remove from list (keeps file on disk)")
        remove_btn.connect("clicked", lambda _btn: self.window.remove_card(self))
        thumb_overlay.add_overlay(remove_btn)

        # Page count badge (bottom-left corner)
        self.page_badge = Gtk.Label(label="…")
        self.page_badge.add_css_class("page-badge")
        self.page_badge.set_halign(Gtk.Align.START)
        self.page_badge.set_valign(Gtk.Align.END)
        self.page_badge.set_margin_start(6)
        self.page_badge.set_margin_bottom(6)
        thumb_overlay.add_overlay(self.page_badge)

        self.container.append(thumb_overlay)

        # Filename & metadata
        text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.title_label = Gtk.Label(label=os.path.basename(self.path))
        self.title_label.add_css_class("pdf-card-title")
        self.title_label.set_xalign(0.0)
        self.title_label.set_ellipsize(3)  # Pango.EllipsizeMode.END
        self.title_label.set_lines(1)
        self.title_label.set_max_width_chars(22)
        text_box.append(self.title_label)

        meta_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.meta_label = Gtk.Label(label="")
        self.meta_label.add_css_class("pdf-card-meta")
        self.meta_label.set_xalign(0.0)
        self.meta_label.set_hexpand(True)
        self.meta_label.set_ellipsize(3)
        meta_row.append(self.meta_label)

        open_btn = Gtk.Button.new_from_icon_name("document-open-symbolic")
        open_btn.add_css_class("flat")
        open_btn.add_css_class("card-close-btn")
        open_btn.set_tooltip_text("Open PDF")
        open_btn.connect("clicked", lambda _btn: _open_file(self.path))
        meta_row.append(open_btn)
        text_box.append(meta_row)

        self.container.append(text_box)

        # Overlay pill shown when dragging another PDF over this card
        self.merge_overlay = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.merge_overlay.add_css_class("merge-overlay-pill")
        self.merge_overlay.set_halign(Gtk.Align.CENTER)
        self.merge_overlay.set_valign(Gtk.Align.CENTER)
        self.merge_overlay.set_can_target(False)
        self.merge_overlay.set_visible(False)

        overlay_icon = Gtk.Image.new_from_icon_name("list-add-symbolic")
        overlay_icon.set_pixel_size(22)
        self.merge_overlay.append(overlay_icon)

        self.merge_overlay_label = Gtk.Label(label="Drop to merge")
        self.merge_overlay_label.set_justify(Gtk.Justification.CENTER)
        self.merge_overlay_label.set_wrap(True)
        self.merge_overlay_label.set_max_width_chars(18)
        self.merge_overlay.append(self.merge_overlay_label)
        self.add_overlay(self.merge_overlay)

        # Busy spinner overlay
        self.busy_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.busy_box.add_css_class("osd")
        self.busy_box.set_halign(Gtk.Align.CENTER)
        self.busy_box.set_valign(Gtk.Align.CENTER)
        self.busy_box.set_can_target(False)
        self.busy_box.set_visible(False)
        self.spinner = Gtk.Spinner()
        self.spinner.set_size_request(28, 28)
        self.busy_box.append(self.spinner)
        busy_lbl = Gtk.Label(label="Merging…")
        busy_lbl.set_margin_start(10)
        busy_lbl.set_margin_end(10)
        busy_lbl.set_margin_bottom(6)
        self.busy_box.append(busy_lbl)
        self.add_overlay(self.busy_box)

        self.set_tooltip_text(self.path)
        self._apply_info()
        self._setup_gestures()

    def _apply_info(self) -> None:
        self.title_label.set_label(os.path.basename(self.path))
        self.set_tooltip_text(self.path)
        self.page_badge.remove_css_class("error-badge")
        self.page_badge.add_css_class("page-badge")

        if self.info is None:
            self.page_badge.set_label("…")
            self.meta_label.set_label("Loading…")
            return

        if self.info.error:
            self.page_badge.remove_css_class("page-badge")
            self.page_badge.add_css_class("error-badge")
            self.page_badge.set_label("Locked" if self.info.encrypted else "Error")
            self.meta_label.set_label(self.info.error)
            return

        if self.info.pages is not None:
            unit = "page" if self.info.pages == 1 else "pages"
            self.page_badge.set_label(f"{self.info.pages} {unit}")
        else:
            self.page_badge.set_label("PDF")
        self.meta_label.set_label(pdf_core.format_size(self.info.size_bytes))

    def set_path(self, new_path: str, info: Optional[pdf_core.PdfInfo] = None) -> None:
        self.path = os.path.abspath(new_path)
        self.info = info
        self._apply_info()

    def set_info(self, info: pdf_core.PdfInfo) -> None:
        self.info = info
        self._apply_info()

    def set_thumbnail(self, png_path: Optional[str]) -> None:
        if png_path and os.path.isfile(png_path):
            self.picture.set_file(Gio.File.new_for_path(png_path))
            self.thumb_stack.set_visible_child_name("image")
        else:
            self.thumb_stack.set_visible_child_name("placeholder")

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.busy_box.set_visible(busy)
        if busy:
            self.spinner.start()
            self.container.add_css_class("merging")
        else:
            self.spinner.stop()
            self.container.remove_css_class("merging")

    def _set_hover(self, active: bool, label: str = "Drop to merge") -> None:
        if active:
            self._hover_count += 1
            self.merge_overlay_label.set_label(label)
            self.merge_overlay.set_visible(True)
            self.container.add_css_class("drop-hover")
        else:
            self._hover_count = max(0, self._hover_count - 1)
            if self._hover_count == 0:
                self.merge_overlay.set_visible(False)
                self.container.remove_css_class("drop-hover")

    def _clear_hover(self) -> None:
        self._hover_count = 0
        self.merge_overlay.set_visible(False)
        self.container.remove_css_class("drop-hover")

    def _setup_gestures(self) -> None:
        # Drag source: drag this card onto another card
        drag_source = Gtk.DragSource.new()
        drag_source.set_actions(Gdk.DragAction.MOVE | Gdk.DragAction.COPY)
        drag_source.connect("prepare", self._on_drag_prepare)
        drag_source.connect("drag-begin", self._on_drag_begin)
        drag_source.connect("drag-end", self._on_drag_end)
        self.container.add_controller(drag_source)

        # Drop target 1: internal PDF card dropped onto this card
        card_drop = Gtk.DropTarget.new(GObject.TYPE_STRING, Gdk.DragAction.MOVE | Gdk.DragAction.COPY)
        card_drop.set_preload(True)
        card_drop.connect("enter", self._on_card_drag_enter)
        card_drop.connect("leave", self._on_drag_leave)
        card_drop.connect("drop", self._on_card_drop)
        self.container.add_controller(card_drop)

        # Drop target 2: external PDF file(s) dragged from Nautilus/Desktop onto this card
        file_drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        file_drop.connect("enter", self._on_file_drag_enter)
        file_drop.connect("leave", self._on_drag_leave)
        file_drop.connect("drop", self._on_file_drop)
        self.container.add_controller(file_drop)

        # Double-click opens PDF
        click = Gtk.GestureClick.new()
        click.connect("released", self._on_click_released)
        self.container.add_controller(click)

    def _on_click_released(self, _gesture: Gtk.GestureClick, n_press: int, _x: float, _y: float) -> None:
        if n_press == 2:
            _open_file(self.path)

    def _on_drag_prepare(self, _source: Gtk.DragSource, _x: float, _y: float) -> Optional[Gdk.ContentProvider]:
        if self._busy:
            return None
        payload = f"{CARD_DRAG_PREFIX}{self.card_id}"
        return Gdk.ContentProvider.new_for_value(payload)

    def _on_drag_begin(self, source: Gtk.DragSource, _drag: Gdk.Drag) -> None:
        self.window._active_drag_card_id = self.card_id
        self.container.add_css_class("dragging")
        paintable = Gtk.WidgetPaintable.new(self.container)
        source.set_icon(paintable, 96, 96)

    def _on_drag_end(self, _source: Gtk.DragSource, _drag: Gdk.Drag, _delete_data: bool) -> None:
        self.window._active_drag_card_id = None
        self.container.remove_css_class("dragging")

    def _on_card_drag_enter(self, drop_target: Gtk.DropTarget, _x: float, _y: float) -> Gdk.DragAction:
        source_id: Optional[str] = None
        val = drop_target.get_value()
        if isinstance(val, str) and val.startswith(CARD_DRAG_PREFIX):
            source_id = val[len(CARD_DRAG_PREFIX) :]
        elif self.window._active_drag_card_id:
            source_id = self.window._active_drag_card_id
        if source_id and source_id != self.card_id:
            source_card = self.window.get_card(source_id)
            src_name = os.path.basename(source_card.path) if source_card else "PDF"
            self._set_hover(True, f"Merge with\n{src_name}")
            return Gdk.DragAction.MOVE
        return Gdk.DragAction.NONE

    def _on_file_drag_enter(self, _drop_target: Gtk.DropTarget, _x: float, _y: float) -> Gdk.DragAction:
        self._set_hover(True, f"Drop to merge into\n{os.path.basename(self.path)}")
        return Gdk.DragAction.COPY

    def _on_drag_leave(self, _drop_target: Gtk.DropTarget) -> None:
        self._clear_hover()

    def _on_card_drop(self, _drop_target: Gtk.DropTarget, value: object, _x: float, _y: float) -> bool:
        self._clear_hover()
        if self._busy:
            return False
        if not isinstance(value, str) or not value.startswith(CARD_DRAG_PREFIX):
            return False
        source_id = value[len(CARD_DRAG_PREFIX) :]
        if source_id == self.card_id:
            return False
        source_card = self.window.get_card(source_id)
        if source_card is None or source_card._busy:
            return False
        self.window.merge_card_into(source_card, self)
        return True

    def _on_file_drop(self, _drop_target: Gtk.DropTarget, value: object, _x: float, _y: float) -> bool:
        self._clear_hover()
        if self._busy or not isinstance(value, Gdk.FileList):
            return False
        pdfs, ignored = _extract_pdf_paths_from_filelist(value)
        if ignored:
            self.window.show_toast(f"Skipped non-PDF item(s): {', '.join(ignored[:3])}")
        if not pdfs:
            return False
        self.window.merge_external_into(pdfs, self)
        return True


class PDFStackWindow(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application, temp_dir: str) -> None:
        super().__init__(application=app, title=APP_TITLE)
        self.temp_dir = temp_dir
        self.backup_dir = os.path.join(temp_dir, "backups")
        self.thumb_dir = os.path.join(temp_dir, "thumbs")
        os.makedirs(self.backup_dir, exist_ok=True)
        os.makedirs(self.thumb_dir, exist_ok=True)

        self.settings = Settings.load()
        self.cards: list[PdfCard] = []
        self.undo_stack: list[UndoEntry] = []
        self._thumb_cache: dict[tuple[str, int, int], str] = {}
        self._compact_mode = False
        self._merging_all = False
        self._active_drag_card_id: Optional[str] = None

        self.set_default_size(760, 560)
        self.set_size_request(330, 360)

        self._build_ui()
        self._setup_canvas_drop()
        self._refresh_state()

    def _build_ui(self) -> None:
        self.toast_overlay = Adw.ToastOverlay()
        self.set_content(self.toast_overlay)

        toolbar_view = Adw.ToolbarView()
        self.toast_overlay.set_child(toolbar_view)

        # Header bar
        header = Adw.HeaderBar()
        header.set_title_widget(Adw.WindowTitle(title=APP_TITLE, subtitle="Drag one PDF over another to merge"))
        toolbar_view.add_top_bar(header)

        add_btn = Gtk.Button()
        add_btn.set_icon_name("list-add-symbolic")
        add_btn.set_tooltip_text("Add PDFs (Ctrl+O)")
        add_btn.connect("clicked", lambda _b: self.prompt_add_pdfs())
        header.pack_start(add_btn)

        self.compact_btn = Gtk.ToggleButton()
        self.compact_btn.set_icon_name("view-restore-symbolic")
        self.compact_btn.set_tooltip_text("Toggle compact Quick-Drop window")
        self.compact_btn.connect("toggled", self._on_compact_toggled)
        header.pack_end(self.compact_btn)

        # Options popover button
        options_btn = Gtk.MenuButton()
        options_btn.set_icon_name("open-menu-symbolic")
        options_btn.set_tooltip_text("Merge options")
        options_btn.set_popover(self._build_options_popover())
        header.pack_end(options_btn)

        # Main drop canvas
        self.canvas_stack = Gtk.Stack()
        self.canvas_stack.add_css_class("drop-canvas")
        self.canvas_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.canvas_stack.set_vexpand(True)
        self.canvas_stack.set_hexpand(True)
        toolbar_view.set_content(self.canvas_stack)

        # Empty state
        empty_outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        empty_outer.set_vexpand(True)
        empty_outer.set_hexpand(True)
        empty_outer.set_valign(Gtk.Align.FILL)
        empty_outer.set_halign(Gtk.Align.FILL)

        empty_frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        empty_frame.add_css_class("empty-drop-frame")
        empty_frame.set_vexpand(True)
        empty_frame.set_hexpand(True)
        empty_frame.set_valign(Gtk.Align.CENTER)
        empty_frame.set_halign(Gtk.Align.CENTER)

        empty_icon = Gtk.Image.new_from_icon_name("document-send-symbolic")
        empty_icon.set_pixel_size(64)
        empty_icon.set_opacity(0.65)
        empty_frame.append(empty_icon)

        empty_title = Gtk.Label(label="Drop PDFs Here")
        empty_title.add_css_class("title-1")
        empty_frame.append(empty_title)

        empty_desc = Gtk.Label(
            label="Drop two or more PDFs, then drag one card onto another\n"
            "to merge them instantly — or drop a PDF from Files onto a card."
        )
        empty_desc.add_css_class("dim-label")
        empty_desc.set_justify(Gtk.Justification.CENTER)
        empty_desc.set_wrap(True)
        empty_frame.append(empty_desc)

        empty_btn = Gtk.Button(label="Choose PDFs…")
        empty_btn.add_css_class("pill")
        empty_btn.add_css_class("suggested-action")
        empty_btn.set_halign(Gtk.Align.CENTER)
        empty_btn.set_margin_top(6)
        empty_btn.connect("clicked", lambda _b: self.prompt_add_pdfs())
        empty_frame.append(empty_btn)

        empty_outer.append(empty_frame)
        self.canvas_stack.add_named(empty_outer, "empty")

        # Cards view
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_vexpand(True)
        scrolled.set_hexpand(True)

        self.flowbox = Gtk.FlowBox()
        self.flowbox.set_valign(Gtk.Align.START)
        self.flowbox.set_halign(Gtk.Align.FILL)
        self.flowbox.set_max_children_per_line(8)
        self.flowbox.set_min_children_per_line(1)
        self.flowbox.set_column_spacing(14)
        self.flowbox.set_row_spacing(14)
        self.flowbox.set_margin_top(18)
        self.flowbox.set_margin_bottom(18)
        self.flowbox.set_margin_start(18)
        self.flowbox.set_margin_end(18)
        self.flowbox.set_selection_mode(Gtk.SelectionMode.NONE)
        self.flowbox.set_activate_on_single_click(False)
        scrolled.set_child(self.flowbox)
        self.canvas_stack.add_named(scrolled, "cards")

        # Bottom action bar
        self.bottom_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.bottom_bar.add_css_class("bottom-bar")

        self.status_label = Gtk.Label(label="")
        self.status_label.add_css_class("compact-hint")
        self.status_label.set_xalign(0.0)
        self.status_label.set_hexpand(True)
        self.status_label.set_ellipsize(3)
        self.bottom_bar.append(self.status_label)

        self.clear_btn = Gtk.Button(label="Clear")
        self.clear_btn.add_css_class("flat")
        self.clear_btn.connect("clicked", lambda _b: self.clear_cards())
        self.bottom_bar.append(self.clear_btn)

        self.merge_all_btn = Gtk.Button(label="Merge All")
        self.merge_all_btn.add_css_class("pill")
        self.merge_all_btn.add_css_class("suggested-action")
        self.merge_all_btn.connect("clicked", lambda _b: self.merge_all_cards())
        self.bottom_bar.append(self.merge_all_btn)

        toolbar_view.add_bottom_bar(self.bottom_bar)

    def _build_options_popover(self) -> Gtk.Popover:
        popover = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_margin_top(12)
        box.set_margin_bottom(12)
        box.set_margin_start(12)
        box.set_margin_end(12)
        box.set_size_request(290, -1)

        title = Gtk.Label(label="Merge Behavior")
        title.add_css_class("heading")
        title.set_xalign(0.0)
        box.append(title)

        def add_switch(label: str, subtitle: str, initial: bool, callback) -> None:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            labels = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            labels.set_hexpand(True)
            lbl = Gtk.Label(label=label)
            lbl.set_xalign(0.0)
            sub = Gtk.Label(label=subtitle)
            sub.add_css_class("dim-label")
            sub.add_css_class("caption")
            sub.set_xalign(0.0)
            sub.set_wrap(True)
            sub.set_max_width_chars(28)
            labels.append(lbl)
            labels.append(sub)
            row.append(labels)

            sw = Gtk.Switch()
            sw.set_active(initial)
            sw.set_valign(Gtk.Align.CENTER)
            sw.connect("state-set", lambda _sw, state: (callback(state), False)[1])
            row.append(sw)
            box.append(row)

        add_switch(
            "Replace target PDF",
            "Overwrite target in place (Undo supported) instead of creating *_merged.pdf.",
            self.settings.replace_target,
            self._set_replace_target,
        )
        add_switch(
            "Remove dragged card",
            "Collapse the dragged card after merge (original file stays on disk).",
            self.settings.remove_source_card,
            self._set_remove_source_card,
        )
        add_switch(
            "Auto-merge multi-drop",
            "When 2+ PDFs are dropped together onto the canvas, merge them right away.",
            self.settings.auto_merge_multi_drop,
            self._set_auto_merge_multi_drop,
        )

        sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        box.append(sep)

        reveal_btn = Gtk.Button(label="Show Last Merged in Files")
        reveal_btn.add_css_class("flat")
        reveal_btn.connect("clicked", lambda _b: (popover.popdown(), self.reveal_last_merged()))
        box.append(reveal_btn)

        undo_btn = Gtk.Button(label="Undo Last Merge  (Ctrl+Z)")
        undo_btn.add_css_class("flat")
        undo_btn.connect("clicked", lambda _b: (popover.popdown(), self.undo_last_merge()))
        box.append(undo_btn)

        popover.set_child(box)
        return popover

    def _set_replace_target(self, value: bool) -> None:
        self.settings.replace_target = value
        self.settings.save()
        self._refresh_state()

    def _set_remove_source_card(self, value: bool) -> None:
        self.settings.remove_source_card = value
        self.settings.save()

    def _set_auto_merge_multi_drop(self, value: bool) -> None:
        self.settings.auto_merge_multi_drop = value
        self.settings.save()

    def _on_compact_toggled(self, btn: Gtk.ToggleButton) -> None:
        self._compact_mode = btn.get_active()
        if self._compact_mode:
            self.set_default_size(360, 440)
            self.unmaximize()
            btn.set_icon_name("view-fullscreen-symbolic")
        else:
            self.set_default_size(760, 560)
            btn.set_icon_name("view-restore-symbolic")

    def _setup_canvas_drop(self) -> None:
        canvas_drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        canvas_drop.connect("enter", self._on_canvas_drag_enter)
        canvas_drop.connect("leave", self._on_canvas_drag_leave)
        canvas_drop.connect("drop", self._on_canvas_drop)
        self.canvas_stack.add_controller(canvas_drop)

    def _on_canvas_drag_enter(self, _dt: Gtk.DropTarget, _x: float, _y: float) -> Gdk.DragAction:
        self.canvas_stack.add_css_class("canvas-drag-hover")
        return Gdk.DragAction.COPY

    def _on_canvas_drag_leave(self, _dt: Gtk.DropTarget) -> None:
        self.canvas_stack.remove_css_class("canvas-drag-hover")

    def _on_canvas_drop(self, _dt: Gtk.DropTarget, value: object, _x: float, _y: float) -> bool:
        self.canvas_stack.remove_css_class("canvas-drag-hover")
        if not isinstance(value, Gdk.FileList):
            return False
        pdfs, ignored = _extract_pdf_paths_from_filelist(value)
        if ignored:
            self.show_toast(f"Skipped non-PDF item(s): {', '.join(ignored[:3])}")
        if not pdfs:
            return False
        self.handle_incoming_pdfs(pdfs)
        return True

    def handle_incoming_pdfs(self, paths: list[str]) -> None:
        clean_paths = [os.path.abspath(p) for p in paths if pdf_core.is_pdf(p)]
        if not clean_paths:
            return
        if self.settings.auto_merge_multi_drop and len(clean_paths) >= 2:
            ordered = sorted(clean_paths, key=pdf_core.natural_sort_key)
            self.merge_external_batch(ordered)
            return
        self.add_pdfs(clean_paths)

    def prompt_add_pdfs(self) -> None:
        dialog = Gtk.FileDialog()
        dialog.set_title("Add PDF Files")
        pdf_filter = Gtk.FileFilter()
        pdf_filter.set_name("PDF Documents")
        pdf_filter.add_mime_type("application/pdf")
        pdf_filter.add_pattern("*.pdf")
        pdf_filter.add_pattern("*.PDF")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(pdf_filter)
        dialog.set_filters(filters)
        dialog.set_default_filter(pdf_filter)
        dialog.open_multiple(self, None, self._on_files_chosen)

    def _on_files_chosen(self, dialog: Gtk.FileDialog, res: Gio.AsyncResult) -> None:
        try:
            files = dialog.open_multiple_finish(res)
        except GLib.Error:
            return
        paths: list[str] = []
        for idx in range(files.get_n_items()):
            gfile = files.get_item(idx)
            if isinstance(gfile, Gio.File) and gfile.get_path():
                paths.append(gfile.get_path())
        if paths:
            self.add_pdfs(paths)

    def get_card(self, card_id: str) -> Optional[PdfCard]:
        for card in self.cards:
            if card.card_id == card_id:
                return card
        return None

    def _find_card_index(self, card: PdfCard) -> int:
        for i, c in enumerate(self.cards):
            if c is card:
                return i
        return -1

    def add_pdfs(self, paths: list[str]) -> None:
        added = 0
        for raw_path in paths:
            abs_path = os.path.abspath(raw_path)
            if not pdf_core.is_pdf(abs_path):
                continue
            card = PdfCard(self, abs_path)
            self.cards.append(card)
            self.flowbox.append(card)
            self._load_card_async(card)
            added += 1
        self._refresh_state()
        if added == 1 and len(self.cards) == 1:
            self.show_toast("Drop another PDF onto this card to merge")

    def _load_card_async(self, card: PdfCard) -> None:
        target_path = card.path

        def worker() -> None:
            info = pdf_core.get_pdf_info(target_path)
            thumb_png = None
            if not info.error:
                try:
                    st = os.stat(target_path)
                    cache_key = (target_path, st.st_mtime_ns, st.st_size)
                    thumb_png = self._thumb_cache.get(cache_key)
                    if not thumb_png or not os.path.isfile(thumb_png):
                        prefix = os.path.join(self.thumb_dir, uuid.uuid4().hex)
                        thumb_png = pdf_core.render_thumbnail(target_path, prefix, max_px=300)
                        if thumb_png:
                            self._thumb_cache[cache_key] = thumb_png
                except OSError:
                    thumb_png = None

            def apply() -> bool:
                if card.path == target_path and card in self.cards:
                    card.set_info(info)
                    card.set_thumbnail(thumb_png)
                return GLib.SOURCE_REMOVE

            GLib.idle_add(apply)

        threading.Thread(target=worker, daemon=True).start()

    def remove_card(self, card: PdfCard) -> None:
        idx = self._find_card_index(card)
        if idx < 0:
            return
        self.cards.pop(idx)
        child = card.get_parent()
        if isinstance(child, Gtk.FlowBoxChild):
            self.flowbox.remove(child)
        else:
            self.flowbox.remove(card)
        self._refresh_state()

    def clear_cards(self) -> None:
        while self.cards:
            self.remove_card(self.cards[0])

    def _refresh_state(self) -> None:
        count = len(self.cards)
        self.canvas_stack.set_visible_child_name("empty" if count == 0 else "cards")
        self.bottom_bar.set_visible(count > 0)
        self.merge_all_btn.set_sensitive(count >= 2 and not self._merging_all)
        self.merge_all_btn.set_label(f"Merge All ({count})" if count >= 2 else "Merge All")
        mode_note = "replaces target" if self.settings.replace_target else "saves *_merged.pdf"
        if count == 0:
            self.status_label.set_label("")
        elif count == 1:
            self.status_label.set_label(f"Drop another PDF onto the card ({mode_note})")
        else:
            self.status_label.set_label(f"Drag one PDF onto another to merge ({mode_note})")

    def show_toast(self, message: str, action_label: Optional[str] = None, action_cb=None, timeout: int = 5) -> None:
        toast = Adw.Toast.new(message)
        toast.set_timeout(timeout)
        if action_label and action_cb is not None:
            toast.set_button_label(action_label)
            toast.connect("button-clicked", lambda _t: action_cb())
        self.toast_overlay.add_toast(toast)

    def _show_merge_success_toast(self, entry: UndoEntry) -> None:
        res = entry.result
        out_name = os.path.basename(res.output_path)
        pages_txt = f" ({res.page_count} pages)" if res.page_count else ""
        verb = "Updated" if res.replaced_target else "Created"
        toast = Adw.Toast.new(f"{verb} {out_name}{pages_txt}")
        toast.set_timeout(8)
        toast.set_button_label("Undo")
        toast.connect("button-clicked", lambda _t: self.undo_last_merge(target_entry=entry))
        self.toast_overlay.add_toast(toast)

    def merge_card_into(self, source: PdfCard, target: PdfCard) -> None:
        if source is target or source._busy or target._busy:
            return
        if os.path.realpath(source.path) == os.path.realpath(target.path):
            self.show_toast("Those cards point to the same PDF file")
            return

        source_path = source.path
        target_path = target.path
        prev_target_info = target.info
        source_idx = self._find_card_index(source)
        source_info = source.info
        source_id = source.card_id

        source.set_busy(True)
        target.set_busy(True)
        replace = self.settings.replace_target
        remove_src = self.settings.remove_source_card

        def worker() -> None:
            try:
                result = pdf_core.merge_pdfs(
                    [target_path, source_path],
                    replace_target=replace,
                    backup_dir=self.backup_dir,
                )
            except Exception as exc:
                GLib.idle_add(self._on_card_merge_error, source, target, str(exc))
                return

            def apply() -> bool:
                source.set_busy(False)
                target.set_busy(False)
                entry = UndoEntry(
                    result=result,
                    target_card_id=target.card_id,
                    previous_target_path=target_path,
                    previous_target_info=prev_target_info,
                )
                if remove_src and source in self.cards:
                    entry.removed_cards.append((source_idx, source_id, source_path, source_info))
                    self.remove_card(source)
                target.set_path(result.output_path)
                self._load_card_async(target)
                self.undo_stack.append(entry)
                self._refresh_state()
                self._show_merge_success_toast(entry)
                return GLib.SOURCE_REMOVE

            GLib.idle_add(apply)

        threading.Thread(target=worker, daemon=True).start()

    def merge_external_into(self, external_paths: list[str], target: PdfCard) -> None:
        if target._busy:
            return
        real_target = os.path.realpath(target.path)
        unique_ext = [p for p in external_paths if os.path.realpath(p) != real_target]
        if not unique_ext:
            self.show_toast("That PDF is already on this card")
            return

        target_path = target.path
        prev_target_info = target.info
        replace = self.settings.replace_target
        target.set_busy(True)

        def worker() -> None:
            try:
                result = pdf_core.merge_pdfs(
                    [target_path, *unique_ext],
                    replace_target=replace,
                    backup_dir=self.backup_dir,
                )
            except Exception as exc:
                GLib.idle_add(self._on_card_merge_error, None, target, str(exc))
                return

            def apply() -> bool:
                target.set_busy(False)
                entry = UndoEntry(
                    result=result,
                    target_card_id=target.card_id,
                    previous_target_path=target_path,
                    previous_target_info=prev_target_info,
                )
                target.set_path(result.output_path)
                self._load_card_async(target)
                self.undo_stack.append(entry)
                self._refresh_state()
                self._show_merge_success_toast(entry)
                return GLib.SOURCE_REMOVE

            GLib.idle_add(apply)

        threading.Thread(target=worker, daemon=True).start()

    def merge_external_batch(self, paths: list[str]) -> None:
        replace = self.settings.replace_target

        def worker() -> None:
            try:
                result = pdf_core.merge_pdfs(
                    paths,
                    replace_target=replace,
                    backup_dir=self.backup_dir,
                )
            except Exception as exc:
                GLib.idle_add(self.show_toast, f"Merge failed: {exc}")
                return

            def apply() -> bool:
                card = PdfCard(self, result.output_path)
                self.cards.append(card)
                self.flowbox.append(card)
                self._load_card_async(card)
                entry = UndoEntry(
                    result=result,
                    target_card_id=card.card_id,
                    previous_target_path=paths[0],
                    previous_target_info=None,
                    created_card_id=card.card_id,
                )
                self.undo_stack.append(entry)
                self._refresh_state()
                self._show_merge_success_toast(entry)
                return GLib.SOURCE_REMOVE

            GLib.idle_add(apply)

        threading.Thread(target=worker, daemon=True).start()

    def merge_all_cards(self) -> None:
        if len(self.cards) < 2 or self._merging_all:
            return
        self._merging_all = True
        self._refresh_state()

        snapshot = list(self.cards)
        target = snapshot[0]
        others = snapshot[1:]
        target_path = target.path
        prev_target_info = target.info
        input_paths = [c.path for c in snapshot]
        replace = self.settings.replace_target
        remove_src = self.settings.remove_source_card

        for c in snapshot:
            c.set_busy(True)

        def worker() -> None:
            try:
                result = pdf_core.merge_pdfs(
                    input_paths,
                    replace_target=replace,
                    backup_dir=self.backup_dir,
                )
            except Exception as exc:
                def on_err() -> bool:
                    self._merging_all = False
                    for c in snapshot:
                        c.set_busy(False)
                    self._refresh_state()
                    self.show_toast(f"Merge failed: {exc}", timeout=7)
                    return GLib.SOURCE_REMOVE

                GLib.idle_add(on_err)
                return

            def apply() -> bool:
                self._merging_all = False
                for c in snapshot:
                    c.set_busy(False)
                entry = UndoEntry(
                    result=result,
                    target_card_id=target.card_id,
                    previous_target_path=target_path,
                    previous_target_info=prev_target_info,
                )
                if remove_src:
                    for c in others:
                        idx = self._find_card_index(c)
                        if idx >= 0:
                            entry.removed_cards.append((idx, c.card_id, c.path, c.info))
                            self.remove_card(c)
                target.set_path(result.output_path)
                self._load_card_async(target)
                self.undo_stack.append(entry)
                self._refresh_state()
                self._show_merge_success_toast(entry)
                return GLib.SOURCE_REMOVE

            GLib.idle_add(apply)

        threading.Thread(target=worker, daemon=True).start()

    def _on_card_merge_error(self, source: Optional[PdfCard], target: PdfCard, message: str) -> bool:
        if source is not None:
            source.set_busy(False)
        target.set_busy(False)
        self.show_toast(f"Merge failed: {message}", timeout=7)
        return GLib.SOURCE_REMOVE

    def undo_last_merge(self, target_entry: Optional[UndoEntry] = None) -> None:
        if not self.undo_stack:
            self.show_toast("Nothing to undo")
            return
        if target_entry is not None and target_entry in self.undo_stack:
            entry = target_entry
            self.undo_stack.remove(entry)
        else:
            entry = self.undo_stack.pop()

        try:
            msg = pdf_core.undo_merge(entry.result)
        except Exception as exc:
            self.show_toast(f"Undo failed: {exc}", timeout=7)
            return

        if entry.created_card_id:
            created = self.get_card(entry.created_card_id)
            if created:
                self.remove_card(created)
        else:
            target = self.get_card(entry.target_card_id)
            if target:
                target.set_path(entry.previous_target_path, entry.previous_target_info)
                self._load_card_async(target)

            # Restore removed cards in reverse-safe order
            for idx, card_id, path, info in sorted(entry.removed_cards, key=lambda x: x[0]):
                restored = PdfCard(self, path, info)
                restored.card_id = card_id
                insert_at = max(0, min(idx, len(self.cards)))
                self.cards.insert(insert_at, restored)
                self.flowbox.insert(restored, insert_at)
                self._load_card_async(restored)

        self._refresh_state()
        self.show_toast(f"Undid merge — {msg}")

    def reveal_last_merged(self) -> None:
        if self.undo_stack:
            _reveal_in_files(self.undo_stack[-1].result.output_path)


class PDFStackApp(Adw.Application):
    def __init__(self) -> None:
        super().__init__(
            application_id=APP_ID,
            flags=Gio.ApplicationFlags.HANDLES_OPEN,
        )
        self.window: Optional[PDFStackWindow] = None
        self._temp_dir = tempfile.mkdtemp(prefix="pdf-drag-merge-")

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        provider = Gtk.CssProvider()
        provider.load_from_string(APP_CSS)
        display = Gdk.Display.get_default()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )

        self._add_action("open", lambda: self.window and self.window.prompt_add_pdfs(), ["<Control>o"])
        self._add_action("undo", lambda: self.window and self.window.undo_last_merge(), ["<Control>z"])
        self._add_action("merge-all", lambda: self.window and self.window.merge_all_cards(), ["<Control>m"])
        self._add_action("clear", lambda: self.window and self.window.clear_cards(), ["<Control>l"])
        self._add_action("quit", self.quit, ["<Control>q"])

    def _add_action(self, name: str, callback, accels: list[str]) -> None:
        action = Gio.SimpleAction.new(name, None)
        action.connect("activate", lambda _a, _p: callback())
        self.add_action(action)
        self.set_accels_for_action(f"app.{name}", accels)

    def _ensure_window(self) -> PDFStackWindow:
        if self.window is None:
            self.window = PDFStackWindow(self, self._temp_dir)
        self.window.present()
        return self.window

    def do_activate(self) -> None:
        self._ensure_window()

    def do_open(self, files: list[Gio.File], _n_files: int, _hint: str) -> None:
        win = self._ensure_window()
        paths = [f.get_path() for f in files if f.get_path()]
        if paths:
            win.handle_incoming_pdfs(paths)

    def do_shutdown(self) -> None:
        shutil.rmtree(self._temp_dir, ignore_errors=True)
        Adw.Application.do_shutdown(self)


def main(argv: Optional[list[str]] = None) -> int:
    app = PDFStackApp()
    return app.run(argv if argv is not None else sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())
