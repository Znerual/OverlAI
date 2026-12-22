"""The Overlay window, drawn with Raven.

Everything here runs on the UI thread (rv.start's thread). Worker threads hand
results back with ``ui_call``; anything that needs GLib — the screenshot
portal, the desktop's colour scheme, the indicator — goes through the
GLibThread the Daemon passes in.
"""

import os
import threading
import time
from contextlib import suppress
from dataclasses import replace

from . import trace
from . import widgets as w
from .audioagent import (
    AudioAgentError,
    listen_start,
    listen_stop,
    probe,
    rename_speaker,
)
from .capture import take_shot
from .chat import fetch_catalog, stream_reply
from .clipboard import copy_reply, read_text
from .config import CONFIG_PATH, Preset, load_config
from .conversation import Conversation
from .desktop import desktop_prefers_dark, watch_color_scheme
from .document import Document, DocumentError, read_file
from .indicator import MenuActions, build_indicator
from .models import ModelInfo
from .prompt import build_messages, user_text
from .rv import color, r, ui_call
from .shot import Shot
from .stream import describe_error
from .theme import Rendering, render
from .transcript import Transcript

SEPARATOR = "\n\n────────\n\n"
WIDTH, HEIGHT = 900, 560


def pt_to_px(points: float) -> float:
    """GNOME sizes text in points; Raven in logical pixels."""
    return round(points * 4 / 3)


class InlineGLib:
    """Stands in for the GLib thread where there is none (the tests)."""

    def call(self, function, *args) -> None:
        function(*args)

    def call_and_wait(self, function, *args, timeout: float = 5.0):
        return function(*args)


class Overlay:
    """One window, reused for the life of the Daemon."""

    def __init__(self, glib=None, config_path: str = CONFIG_PATH):
        self.glib = glib or InlineGLib()
        self.config_path = config_path
        self.config = load_config(config_path)
        self.conversation = Conversation()
        self._streaming = False
        self._cancelled = False
        self._last_reply = ""
        self._last_copied = ""
        self._reply_text = ""
        self._pending_question = ""
        self._pending_shot: Shot | None = None
        self._pending_documents: list[Document] = []
        self._turn_id = 0
        self._scroll_in = 0
        self.shot: Shot | None = None
        self.documents: list[Document] = []
        # Moves on every Clear, so files still being read can tell they were
        # added to a sheet the user has since thrown away.
        self._sheet_id = 0
        self._picking = False
        self._capture_cancellable = None
        # The picker is gone but its file may still arrive; see take_shot.
        self._capture_late = False
        self._catalog: dict[str, ModelInfo] = {}
        # Which Backend the catalog describes, and which fetch may replace it.
        self._catalog_source: tuple[str, str] | None = None
        self._catalog_id = 0
        self._capturing = False
        self.transcript: Transcript | None = None
        self._listen_id: str | None = None
        self._listening = False
        self._transcribing = False
        self._starting = False
        self._indicator = None
        self._visible = False
        self._trace_frames = 0
        # Show asks for the clipboard once the window holds the keyboard: the
        # compositor offers the clipboard only to the focused window.
        self._fill_pending = False
        self._seen_unfocused = False
        self._fill_deadline = 0.0
        self._speakers: dict[int, object] = {}
        self.settings = None
        self._rendering: Rendering | None = None
        self._interface_settings = None

        self.window = r.Rwindow_create(
            "OverlAI",
            WIDTH,
            HEIGHT,
            r.R_WINDOW_CUSTOM_HEADER | r.R_WINDOW_TRANSPARENT | r.R_WINDOW_HIDDEN,
        )
        r.Rwindow_set_min_size(self.window, 520, 420)
        self._build()
        self._prefers_dark = desktop_prefers_dark()
        self.apply_appearance()
        self.glib.call(self._watch_desktop)

        w.connect(
            "close",
            "RWindowCloseCallback",
            r.Rwindow_set_close_callback,
            self.window,
            self._on_close_request,
            returns=True,
        )
        # The whole window takes files dropped from the file manager: no widget
        # in it has a drop target of its own, and a window-sized target is
        # the easiest one to hit.
        w.connect(
            "drop",
            "RDropCallback",
            r.Rwindow_set_drop_callback,
            self.window,
            self._on_drop,
            returns=True,
        )
        w.connect(
            "hook",
            "RWindowEventHook",
            r.Rwindow_set_event_hook,
            self.window,
            self._on_window_event,
            returns=True,
        )
        r.Rset_frame_callback(self._on_frame)

    # ---------------------------------------------------------------- building

    def _build(self) -> None:
        root = w.Box.vertical(0)

        header = w.Widget(r.Rwidget_create(r.R_WIDGET_HEADER_BAR))
        r.Rheader_bar_set_title(header.id, "")
        r.Rheader_bar_set_buttons(header.id, r.R_HEADER_CLOSE)
        r.Rheader_bar_set_background(header.id, 0)
        gear = w.Button("Settings", self.open_settings)
        gear.set_tooltip_text("Settings")
        self.mic_button = w.Button("Listen", self.listen_toggle)
        # Insensitive until a probe says otherwise: a Listen needs AudioAgent,
        # and offering the control before we know would turn an absent service
        # into an error after the fact. See docs/adr/0010.
        self.mic_button.set_sensitive(False)
        self.mic_button.set_tooltip_text("Checking for AudioAgent…")
        camera = w.Button("Screenshot", self.capture)
        camera.set_tooltip_text("Take a screenshot as Context (Ctrl+Shift+S)")
        add_file = w.Button("Add file", self.pick_files)
        add_file.set_tooltip_text(
            "Add PDFs, text files or an image as Context (Ctrl+O), "
            "or drop them on this window"
        )
        # The buttons sit on a Panel of their own rather than on the header:
        # the header is the see-through frame, and text there has whatever
        # happens to be behind the window as its background (ADR-0008).
        header_row = w.Box.horizontal(2)
        for button in (add_file, camera, self.mic_button, gear):
            header_row.add(button, valign=r.R_VALIGN_CENTER)
        self.header_group = w.Panel(header_row, padding=(3, 3, 3, 3))
        header.add(
            self.header_group,
            halign=r.R_HALIGN_RIGHT,
            valign=r.R_VALIGN_CENTER,
            padding=(0, 4, 6, 4),
        )
        self.header = header
        self.header_buttons = [gear, self.mic_button, camera, add_file]
        root.add(header)

        body = w.Box.vertical(14)
        root.add(body, fill=1.0, padding=(16, 6, 16, 16))

        self._panels: list[w.Panel] = [self.header_group]
        self._labels: list[w.Label] = []
        self._hints: list[w.Label] = []
        self._buttons: list[w.Button] = list(self.header_buttons)

        # Shot strip
        self.shot_strip = w.Box.horizontal(8)
        self.shot_strip.set_visible(False)
        self.shot_picture = w.Image(160, 90)
        self.shot_strip.add(self.shot_picture, valign=r.R_VALIGN_CENTER)
        self.shot_label = self._hint("")
        self.shot_strip.add(self.shot_label, fill=1.0, valign=r.R_VALIGN_CENTER)
        discard = w.Button("Discard", lambda: self.set_shot(None))
        discard.set_tooltip_text("Discard this screenshot")
        self._buttons.append(discard)
        self.shot_strip.add(discard, valign=r.R_VALIGN_CENTER)
        body.add(self.shot_strip)

        # Transcript
        self.transcript_label = self._hint("")
        drop_transcript = w.Button("Discard", lambda: self.set_transcript(None))
        drop_transcript.set_tooltip_text("Discard this transcript")
        self._buttons.append(drop_transcript)
        self.transcript_list = w.Box.vertical(4)
        transcript_scroll = w.Scroll(self.transcript_list)
        transcript_scroll.set_min_size(0, 110)
        self.transcript_panel = self._panel(
            "Transcript",
            transcript_scroll,
            hint=self.transcript_label,
            extra=drop_transcript,
        )
        self.transcript_panel.set_visible(False)
        body.add(self.transcript_panel)

        # Documents
        self.documents_label = self._hint("")
        drop_documents = w.Button("Discard all", lambda: self.set_documents([]))
        drop_documents.set_tooltip_text("Discard every file")
        self._buttons.append(drop_documents)
        self.documents_list = w.Box.vertical(2)
        self.documents_panel = self._panel(
            "Files",
            self.documents_list,
            hint=self.documents_label,
            extra=drop_documents,
        )
        self.documents_panel.set_visible(False)
        body.add(self.documents_panel)

        # Context
        self.context_view = w.Editor()
        # Fixed heights, as GTK's were: an editor otherwise asks for every
        # line it might hold and squeezes the Reply to nothing.
        self.context_view.set_size(-1, 96)
        body.add(self._panel("Context", self.context_view))

        # Question
        self.question_view = w.Editor()
        self.question_view.set_size(-1, 64)
        self.question_view.on_event(self._on_question_event)
        body.add(
            self._panel(
                "Question",
                self.question_view,
                hint=self._hint("Enter to send · Shift+Enter for a newline"),
            )
        )

        # Reply
        self.reply_view = w.Label("", wrap=True, selectable=True, markdown=True)
        self.reply_scroll = w.Scroll(self.reply_view)
        body.add(self._panel("Reply", self.reply_scroll), fill=1.0)

        # Footer
        footer_row = w.Box.horizontal(8)
        self.status = w.Label("", wrap=True, selectable=True)
        footer_row.add(self.status, fill=1.0, valign=r.R_VALIGN_CENTER)
        self.copy_button = w.Button("Copy", self.copy_last_reply)
        self._set_copy_ready(False)
        self._buttons.append(self.copy_button)
        footer_row.add(self.copy_button, valign=r.R_VALIGN_CENTER)
        footer = w.Panel(footer_row, padding=(12, 4, 10, 4))
        self._panels.append(footer)
        body.add(footer)

        r.Rwindow_set_content(self.window, root.id)

    def _hint(self, text: str) -> w.Label:
        label = w.Label(text)
        self._hints.append(label)
        return label

    def _panel(
        self,
        title: str,
        child: w.Widget,
        *,
        hint: w.Label | None = None,
        extra: w.Widget | None = None,
    ) -> w.Panel:
        """A Panel: heading and text together on one surface.

        The heading sits *inside* the Panel deliberately. Outside it lands on
        the translucent frame, where whatever is behind the window shows
        through the letters — the opposite of the contrast this UI needs.
        """
        column = w.Box.vertical(4)
        heading_row = w.Box.horizontal(8)
        heading = w.Label(title.upper())
        self._labels.append(heading)
        heading_row.add(heading, valign=r.R_VALIGN_CENTER)
        if hint is not None:
            heading_row.add(hint, fill=1.0, valign=r.R_VALIGN_CENTER)
        if extra is not None:
            heading_row.add(extra, halign=r.R_HALIGN_RIGHT, valign=r.R_VALIGN_CENTER)
        column.add(heading_row)
        column.add(child, fill=1.0)
        panel = w.Panel(column)
        self._panels.append(panel)
        return panel

    # -------------------------------------------------------------- appearance

    def _watch_desktop(self) -> None:
        """On the GLib thread: follow the desktop's dark/light switch.

        The Settings object is kept: it must outlive this call for its signal
        to keep firing.
        """
        self._interface_settings = watch_color_scheme(
            lambda dark: ui_call(self._on_desktop_scheme, dark)
        )

    def _on_desktop_scheme(self, prefers_dark: bool) -> None:
        # A Daemon resident for days would otherwise stay light for a week
        # after the desktop went dark.
        self._prefers_dark = prefers_dark
        self.apply_appearance()

    def apply_appearance(self) -> None:
        """Restyle everything from the Appearance and the desktop."""
        look = render(self.config.appearance, desktop_prefers_dark=self._prefers_dark)
        self._rendering = look
        colours = look.colours
        material = getattr(r, f"R_MATERIAL_{look.material}")

        r.Rlook_set(getattr(r, f"R_LOOK_{look.look}"))
        r.Rtheme_set_material(material)
        r.Rtheme_set_accent(*color(colours["accent"])[:3])
        r.Rtheme_set_metric(r.R_METRIC_FONT_SIZE, pt_to_px(look.ui_font_size))

        if look.own_backdrop:
            # Raven's own wallpaper behind everything: opaque, but the glass
            # has something to refract.
            r.Rwindow_set_backdrop(self.window, r.R_BACKDROP_NONE)
        else:
            r.Rwindow_set_backdrop(self.window, r.R_BACKDROP_TRANSPARENT)
            r.Rwindow_set_clear_color(
                self.window, *color(colours["frame"], look.frame_alpha)
            )

        panel = color(colours["panel"], look.panel_alpha)
        for surface in self._panels:
            surface.set_radius(12)
            surface.set_material(material)
            if look.material == "SOLID":
                surface.set_background(panel)
            else:
                # The glass's tint: the Panel stays the more opaque layer.
                surface.set_colour(r.R_COLOR_PANEL, panel)

        text = color(colours["text"])
        for label in self._labels:
            label.set_text_colour(color(colours["label"]))
            label.set_size(max(9, pt_to_px(look.ui_font_size - 2)))
        for label in self._hints:
            label.set_text_colour(color(colours["muted"]))
            label.set_size(max(9, pt_to_px(look.ui_font_size - 2)))
        self.status.set_text_colour(color(colours["muted"]))
        # The header bar draws the close glyph in its own text colour.
        self.header.set_colour(r.R_COLOR_TEXT, text)
        for button in self._buttons:
            self._paint_button(button)
        text_px = pt_to_px(look.text_font_size)
        self.context_view.set_font_size(text_px)
        self.question_view.set_font_size(text_px)
        self.reply_view.set_size(text_px)
        self.reply_view.set_text_colour(text)
        if self.settings is not None:
            self.settings.apply_appearance(look)

    def _paint_button(self, button: w.Button) -> None:
        """Give a button the Scheme's colours instead of the look's.

        Raven's glass looks pick their own text colours, which over a
        see-through window can land dark on dark.
        """
        look = self._rendering
        if look is None:
            return
        colours = look.colours
        button.set_colour(r.R_COLOR_TEXT, color(colours["text"]))
        button.set_colour(r.R_COLOR_TEXT_DISABLED, color(colours["muted"]))
        button.set_colour(r.R_COLOR_ACCENT_TEXT, color(colours["on_accent"]))

    # --------------------------------------------------------------- lifecycle

    def get_visible(self) -> bool:
        return self._visible

    def set_visible(self, visible: bool) -> None:
        if visible == self._visible:
            return
        self._visible = visible
        if visible:
            trace.mark("ui: showing the window")
            r.Rwindow_show(self.window)
            trace.mark("ui: Rwindow_show returned")
            self._trace_frames = 3
        else:
            self._fill_pending = False
            r.Rwindow_hide(self.window)

    def _present(self) -> None:
        self.set_visible(True)
        self.question_view.grab_focus()

    def toggle(self) -> None:
        """The Hotkey's only action: Show if hidden, Hide if visible.

        While a Capture is pending the Overlay is hidden and the picker owns
        the screen, so the Hotkey is the only way left to abandon it.
        """
        if (
            self._capturing
            and not self._capture_late
            and self._capture_cancellable is not None
        ):
            self._capture_cancellable.cancel()
            return
        if self.get_visible():
            self.set_visible(False)
        else:
            self.show_overlay()

    def show_overlay(self) -> None:
        """Show the Overlay, Clearing it first if the Conversation is Stale."""
        if self.conversation.is_stale(
            now=time.monotonic(), idle_timeout=self.config.idle_timeout
        ):
            self.clear()
        self.refresh_audio_status()
        self._present()
        self._fill_context_from_clipboard()

    def restore_overlay(self) -> None:
        """Show the Overlay after a Capture, without refilling Context text.

        A Show refills Context from the clipboard; here the user has just
        chosen what the Context should be, so that would fight them.
        """
        self.refresh_audio_status()
        self._present()

    def close_overlay(self) -> None:
        """Escape and the window's close button: Hide and Clear."""
        self.set_visible(False)
        self.clear()

    def clear(self) -> None:
        self.conversation.clear()
        if self._capture_late:
            # The Shot still on its way belongs to the sheet being emptied.
            self._capture_cancellable.cancel()
        self.set_shot(None)
        self.set_transcript(None)
        self.set_documents([])
        # Abandon any in-flight turn: its reply must not land in the
        # Conversation we just emptied, and its Shot must not come back.
        self._turn_id += 1
        self._sheet_id += 1
        self._pending_shot = None
        self._pending_documents = []
        self._pending_question = ""
        self._last_reply = ""
        self.context_view.set_text("")
        self.question_view.set_text("")
        self._set_reply("")
        self._set_copy_ready(False)
        self.status.set_text("")

    def _on_close_request(self) -> bool:
        # The Daemon outlives the window, so closing means Close, not destroy.
        self.close_overlay()
        return False

    def _fill_context_from_clipboard(self) -> None:
        """Refill Context on Show, unless the clipboard is empty.

        Waits for the keyboard (see _on_frame). The one exception is our own
        output: every Reply is auto-copied, so without this guard a
        hide-then-show would replace the user's pasted Context with the
        model's last answer.
        """
        self._fill_pending = True
        self._seen_unfocused = not r.Rwindow_is_active(self.window)
        # A window that never reported losing the keyboard (its first Show)
        # gets the benefit of the doubt after this long.
        self._fill_deadline = time.monotonic() + 0.4

    def _apply_clipboard(self) -> None:
        trace.mark("clipboard: reading")
        text = read_text()
        trace.mark(f"clipboard: read {len(text)} chars")
        if text.strip() and text != self._last_copied:
            self.context_view.set_text(text)

    def _on_frame(self, _seconds: float, _user_data=None) -> None:
        if self._trace_frames:
            self._trace_frames -= 1
            trace.mark(
                f"frame after show (keyboard: {bool(r.Rwindow_is_active(self.window))})"
            )
        if self._fill_pending:
            active = r.Rwindow_is_active(self.window)
            if not active:
                self._seen_unfocused = True
            elif self._seen_unfocused or time.monotonic() >= self._fill_deadline:
                self._fill_pending = False
                self._apply_clipboard()
        if self._scroll_in:
            # Scrolled a frame late: the reply must be laid out at its new
            # height first, or "the end" is where it used to be.
            self._scroll_in -= 1
            if not self._scroll_in:
                self.reply_scroll.scroll_to_end()

    # ----------------------------------------------------------------- capture

    def capture_and_show(self) -> None:
        """The Capture hotkey: capture with the Overlay never shown first.

        The staleness rule is applied here as it is on Show, so a Shot taken
        hours later does not join a conversation about something else.
        """
        if self.conversation.is_stale(
            now=time.monotonic(), idle_timeout=self.config.idle_timeout
        ):
            self.clear()
        self.capture()

    def capture(self) -> None:
        """Hide the Overlay, run GNOME's picker, come back with the Shot."""
        if self._capturing or self._streaming:
            return
        from gi.repository import Gio

        self._capturing = True
        self._capture_late = False
        cancellable = self._capture_cancellable = Gio.Cancellable()
        waiting = "Waiting for the screenshot…"
        self.status.set_text("Select an area…")
        self.set_visible(False)

        def late() -> None:
            # Come back now rather than after the wait: if the user pressed
            # Escape in the picker, no file is ever going to arrive.
            self._capture_late = True
            self.status.set_text(waiting)
            self.restore_overlay()

        def done(shot: Shot | None, error: str | None) -> None:
            was_late, self._capture_late = self._capture_late, False
            self._capturing = False
            if was_late:
                # Already Restored, and perhaps Hidden, Cleared or sent since.
                if shot is not None and not cancellable.is_cancelled():
                    self.set_shot(shot)
                    error = f"Screenshot attached ({shot.label()})."
                if self.status.get_text() == waiting:
                    self.status.set_text(error or "")
                return
            if shot is not None:
                self.set_shot(shot)
                self.status.set_text(f"Screenshot attached ({shot.label()}).")
            elif error:
                self.status.set_text(error)
            else:
                self.status.set_text("")
            self.restore_overlay()

        def failed(error: Exception) -> None:
            # Nothing async was started, so nothing else will give the window
            # back. Without this the Overlay stays hidden and the camera
            # button is dead for the rest of the Daemon's life.
            self._capturing = False
            self.status.set_text(f"Screenshot failed: {error}")
            self.restore_overlay()

        def start() -> None:
            # On the GLib thread: the portal answers on GLib's main loop.
            try:
                take_shot(
                    lambda *result: ui_call(done, *result),
                    cancellable,
                    lambda: ui_call(late),
                )
            except Exception as error:
                ui_call(failed, error)

        self.glib.call(start)

    def set_shot(self, shot: Shot | None) -> None:
        self.shot = shot
        self.shot_strip.set_visible(shot is not None)
        if shot is None:
            self.shot_picture.set_png(None)
            self.shot_label.set_text("")
            return
        self.shot_label.set_text(shot.label())
        self.shot_picture.set_png(shot.png)

    # ------------------------------------------------------------------- files

    def pick_files(self) -> None:
        """Open GNOME's file chooser and add whatever is picked."""
        if self._picking:
            return
        self._picking = True

        def picked(paths: list[str], error: str | None) -> None:
            self._picking = False
            if error:
                self.status.set_text(error)
            elif paths:
                self.add_files(paths)

        def start() -> None:
            # On the GLib thread: the portal answers on GLib's main loop.
            from .picker import pick_files

            try:
                pick_files(lambda *result: ui_call(picked, *result))
            except Exception as error:
                ui_call(picked, [], f"Could not open the file chooser: {error}")

        self.glib.call(start)

    def add_files(self, paths: list[str]) -> None:
        """Read files in the background and attach them as Context.

        Text and PDFs become Documents; an image becomes the Shot.
        """
        if not paths:
            return
        sheet = self._sheet_id
        names = ", ".join(os.path.basename(path) for path in paths)
        self.status.set_text(f"Reading {names}…")

        def work() -> None:
            results: list[Document | Shot] = []
            errors: list[str] = []
            for path in paths:
                try:
                    results.append(read_file(path))
                except DocumentError as error:
                    errors.append(str(error))
                except Exception as error:
                    errors.append(f"Could not read {os.path.basename(path)}: {error}")
            ui_call(self._files_read, results, errors, sheet)

        threading.Thread(target=work, daemon=True).start()

    def _files_read(
        self, results: list[Document | Shot], errors: list[str], sheet: int
    ) -> None:
        if sheet != self._sheet_id:
            # Cleared while reading: the files belong to a sheet that is gone.
            return
        documents = [item for item in results if isinstance(item, Document)]
        shots = [item for item in results if isinstance(item, Shot)]
        known = {(document.name, document.text) for document in self.documents}
        added = [d for d in documents if (d.name, d.text) not in known]
        if added:
            self.set_documents([*self.documents, *added])
        notes = []
        if added:
            unit = "file" if len(added) == 1 else "files"
            notes.append(f"{len(added)} {unit} attached.")
        if shots:
            # One Shot at a time, as with a Capture: the last image wins.
            self.set_shot(shots[-1])
            notes.append(f"Image attached ({shots[-1].label()}).")
            if len(shots) > 1:
                notes.append("Only one image can be attached; kept the last.")
        notes.extend(errors)
        if not notes and documents:
            notes.append("Already attached.")
        refusal = self._shot_refusal() if shots else None
        self.status.set_text(refusal or " ".join(notes))

    def set_documents(self, documents: list[Document]) -> None:
        self.documents = list(documents)
        self.documents_panel.set_visible(bool(self.documents))
        self.documents_list.clear()
        if not self.documents:
            self.documents_label.set_text("")
            return
        total = sum(len(document.text) for document in self.documents)
        unit = "file" if len(self.documents) == 1 else "files"
        # ~4 characters per token is close enough to warn about a full window.
        self.documents_label.set_text(
            f"{len(self.documents)} {unit}, ~{total / 4000:.0f}k tokens"
            if total >= 4000
            else f"{len(self.documents)} {unit}"
        )
        for document in self.documents:
            self.documents_list.add(self._document_row(document))

    def _document_row(self, document: Document) -> w.Widget:
        row = w.Box.horizontal(6)
        name = w.Label(document.label())
        row.add(name, fill=1.0, valign=r.R_VALIGN_CENTER)
        remove = w.Button("Remove")
        self._paint_button(remove)
        remove.set_tooltip_text(f"Remove {document.name}")
        remove.on_click(lambda d=document: self._remove_document(d))
        row.add(remove, valign=r.R_VALIGN_CENTER)
        return row

    def _remove_document(self, document: Document) -> None:
        self.set_documents([d for d in self.documents if d is not document])

    def _on_drop(self, event) -> bool:
        """Files dropped on the window become Context; dropped text, Context text.

        Every drag is accepted while it hovers: what it carries is only known
        once it is dropped.
        """
        if event is None:
            return False
        if event.phase != r.R_DROP_DROPPED:
            return event.phase != r.R_DROP_LEAVE
        paths = [
            os.fsdecode(event.paths[index]) for index in range(event.path_count)
        ]
        if paths:
            self.add_files(paths)
            return True
        if event.text:
            text = os.fsdecode(event.text)
            current = self.context_view.get_text()
            joined = f"{current.rstrip()}\n\n{text}" if current.strip() else text
            self.context_view.set_text(joined)
            return True
        return False

    # --------------------------------------------------------------- listening

    def listen_and_show(self) -> None:
        """The Listen hotkey: begin or end a Listen, Overlay never shown first.

        The staleness rule is applied here as it is on Show, so a Transcript
        taken hours later does not join a conversation about something else.
        """
        if not self._listening and self.conversation.is_stale(
            now=time.monotonic(), idle_timeout=self.config.idle_timeout
        ):
            self.clear()
        self.listen_toggle()

    def listen_toggle(self) -> None:
        """One control for both ends of a Listen: start, then stop."""
        if self._transcribing:
            return
        if self._listening:
            self._stop_listening()
        else:
            self._start_listening()

    def _start_listening(self) -> None:
        if self._streaming:
            self.status.set_text("Wait for the reply to finish first.")
            return
        if self._capturing:
            # The picker owns the screen; presenting the window over it would
            # fight the Capture, and its own callback presents it again.
            return
        if not self.config.listen_enabled:
            self.status.set_text("Listening is switched off in settings.")
            return

        endpoint = self.config.audio_endpoint
        preroll = self.config.preroll_seconds
        self._listening = True
        self._starting = True
        self._set_mic_state()
        self.status.set_text("Starting to listen…")

        def work() -> None:
            try:
                listening = listen_start(endpoint, preroll_seconds=preroll)
            except AudioAgentError as error:
                ui_call(self._listen_failed, str(error))
            except Exception as error:
                # Anything unhandled here would kill the thread with nothing
                # handed back, leaving the button insensitive for the
                # Daemon's whole life. capture() guards the same way.
                ui_call(self._listen_failed, f"Could not listen: {error}")
            else:
                ui_call(self._listen_began, listening)

        threading.Thread(target=work, daemon=True).start()

    def _listen_began(self, listening) -> None:
        self._starting = False
        self._listen_id = listening.listen_id
        if not self._listening:
            # Stopped while the start was still in flight. Without this the
            # Listen is orphaned: AudioAgent records on to its own length cap,
            # and the next press opens a second one or is refused for no
            # visible reason.
            self._listening = True
            self._stop_listening()
            return
        if listening.source == "session":
            self.status.set_text("Listening — a recording was already running.")
        elif listening.short_preroll:
            # A restart empties the ring buffer; better said than silently
            # missing the thirty seconds the user was counting on.
            self.status.set_text(
                "Listening — no buffered audio yet, so this starts from now."
            )
        else:
            self.status.set_text(
                f"Listening — {listening.preroll_seconds:.0f}s of history included."
            )

    def _stop_listening(self) -> None:
        listen_id = self._listen_id
        if listen_id is None:
            # Either the start failed, or it has not answered yet. Mark the
            # intent and let _listen_began stop the Listen it is about to
            # learn the id of.
            self._listening = False
            self.status.set_text("Stopping…" if self._starting else "Not listening.")
            self._set_mic_state()
            return

        endpoint = self.config.audio_endpoint
        self._listening = False
        self._transcribing = True
        self._listen_id = None
        self._set_mic_state()
        self.status.set_text("Transcribing…")
        self.restore_overlay()

        def work() -> None:
            try:
                transcript = listen_stop(endpoint, listen_id=listen_id)
            except AudioAgentError as error:
                ui_call(self._listen_failed, str(error))
            except Exception as error:
                ui_call(self._listen_failed, f"Could not read the transcript: {error}")
            else:
                ui_call(self._listen_done, transcript)

        threading.Thread(target=work, daemon=True).start()

    def _listen_done(self, transcript: Transcript) -> None:
        self._transcribing = False
        self._set_mic_state()
        if transcript.is_empty:
            self.status.set_text("Nothing was said.")
        else:
            self.set_transcript(transcript)
            self.status.set_text(f"Transcript attached ({transcript.label()}).")
        self.restore_overlay()

    def _listen_failed(self, message: str) -> None:
        self._listening = False
        self._transcribing = False
        self._starting = False
        self._listen_id = None
        self._set_mic_state()
        self.status.set_text(message)
        self.restore_overlay()

    def _show_indicator(self, *, listening: bool, transcribing: bool) -> None:
        """On the GLib thread: something visible whenever audio is listened to.

        A Listen runs with this window off screen, so without this there is
        nothing at all to see. Built on first use rather than in the
        constructor: acquiring it touches the session bus, and constructing
        the Overlay is meant to do no I/O.
        """
        self.start_indicator()
        self._indicator.set_state(listening=listening, transcribing=transcribing)

    def start_indicator(self) -> None:
        """On the GLib thread: put the indicator, and its tray menu, up.

        The Daemon calls this at startup so the menu is there from login; a
        Listen would otherwise be the first thing to build it.
        """
        if self._indicator is not None:
            return
        self._indicator = build_indicator(
            MenuActions(
                show=lambda: ui_call(self.show_overlay),
                capture=lambda: ui_call(self.capture_and_show),
                listen=lambda: ui_call(self.listen_and_show),
                settings=lambda: ui_call(self.open_settings),
                quit=lambda: ui_call(r.Rquit, 0),
            )
        )
        self._indicator.set_state(
            listening=self._listening, transcribing=self._transcribing
        )

    def abandon_listen(self) -> None:
        """End any open Listen, for a Daemon that is shutting down.

        Withdrawing the indicator without this leaves AudioAgent recording the
        room with nothing at all on screen to say so - the exact invisibility
        the indicator exists to prevent, made worse by removing the only sign.
        Synchronous on purpose: the process is about to exit, so a worker
        thread would not outlive it.
        """
        listen_id = self._listen_id
        self._listen_id = None
        self._listening = False
        if listen_id is None:
            return
        # Nothing useful is left to do about a failure during shutdown, and
        # the length cap stops the Listen on AudioAgent's side regardless.
        with suppress(Exception):
            listen_stop(self.config.audio_endpoint, listen_id=listen_id, timeout=5.0)

    def close_indicator(self) -> None:
        """Withdraw the indicator, if one was ever built."""

        def close() -> None:
            if self._indicator is not None:
                self._indicator.close()
                self._indicator = None

        with suppress(Exception):
            self.glib.call_and_wait(close)

    def _set_mic_state(self) -> None:
        self.glib.call(
            lambda listening=self._listening, transcribing=self._transcribing: (
                self._show_indicator(listening=listening, transcribing=transcribing)
            )
        )
        listening = self._listening or self._transcribing
        self.mic_button.set_label("Stop" if listening else "Listen")
        self.mic_button.set_sensitive(not self._transcribing)
        if self._listening:
            self.mic_button.set_tooltip_text("Stop listening (Ctrl+Shift+L)")
        elif self._transcribing:
            self.mic_button.set_tooltip_text("Transcribing…")
        else:
            self.mic_button.set_tooltip_text(
                "Listen and attach the transcript as Context (Ctrl+Shift+L)"
            )

    def refresh_audio_status(self) -> None:
        """Learn in the background whether a Listen can be offered at all.

        An absent AudioAgent is a disabled button with a reason, not an error
        after the fact.
        """
        if not self.config.listen_enabled:
            self.mic_button.set_visible(False)
            return
        endpoint = self.config.audio_endpoint

        def work() -> None:
            ui_call(self._apply_audio_status, probe(endpoint))

        threading.Thread(target=work, daemon=True).start()

    def _apply_audio_status(self, status) -> None:
        self.mic_button.set_visible(True)
        if self._listening or self._transcribing:
            return
        self.mic_button.set_sensitive(status.available)
        if not status.available:
            self.mic_button.set_tooltip_text(status.reason)
        else:
            self._set_mic_state()

    # ------------------------------------------------------------- transcripts

    def set_transcript(self, transcript: Transcript | None) -> None:
        self.transcript = transcript
        visible = transcript is not None and not transcript.is_empty
        self.transcript_panel.set_visible(visible)
        self.transcript_list.clear()
        self._speakers.clear()
        if not visible:
            self.transcript_label.set_text("")
            return

        self.transcript_label.set_text(transcript.label())
        for turn in transcript.turns:
            self.transcript_list.add(self._turn_row(turn))

    def _turn_row(self, turn) -> w.Widget:
        row = w.Box.horizontal(6)
        clock = self._hint(turn.clock)
        row.add(clock, valign=r.R_VALIGN_TOP)

        if turn.can_be_named:
            # The only Speakers worth offering to name are the ones with a
            # voice print and no name on it.
            speaker = w.Button(turn.label)
            self._paint_button(speaker)
            speaker.set_tooltip_text(f"Name this voice ({turn.label})")
            # The Turn itself, not its label: the label is what identifies a
            # voice print least well, and naming the wrong one is permanent.
            speaker.on_click(lambda t=turn: self._ask_speaker_name(t))
        else:
            speaker = self._hint(turn.label)
        row.add(speaker, valign=r.R_VALIGN_TOP)
        self._speakers[len(self._speakers)] = speaker

        said = w.Label(turn.text, wrap=True, selectable=True)
        row.add(said, fill=1.0)
        return row

    def speaker_widgets(self) -> list[w.Widget]:
        """The speaker cell of each transcript row, in order."""
        return [self._speakers[i] for i in sorted(self._speakers)]

    def _ask_speaker_name(self, turn) -> None:
        if self.transcript is None:
            return
        content = w.Box.vertical(10)
        heading = w.Label(f"Name {turn.label}")
        heading.set_size(pt_to_px(self.config.ui_font_size + 2))
        content.add(heading)
        content.add(
            w.Label(
                "This names the voice itself, in AudioAgent, so every later "
                "recording recognises it. It also renames this transcript's "
                "own recording. Recordings already stored keep the old label.",
                wrap=True,
            )
        )
        entry = w.Entry(placeholder="Name")
        content.add(entry)
        buttons = w.Box.horizontal(8)
        buttons.add(
            w.Button("Cancel", lambda: w.close_dialog(content, 0)),
            fill=1.0,
            halign=r.R_HALIGN_RIGHT,
        )
        buttons.add(
            w.Button(
                "Name", lambda: w.close_dialog(content, 1), style=r.R_BUTTON_PRIMARY
            )
        )
        entry.on_commit(lambda: w.close_dialog(content, 1))
        content.add(buttons)
        content.set_min_size(380, 0)

        def answered(result: int) -> None:
            name = entry.get_text().strip()
            if result == 1 and name:
                self._rename_speaker(turn, name)

        w.open_dialog(self.window, content, answered)
        entry.grab_focus()

    def _rename_speaker(self, turn, name: str) -> None:
        transcript = self.transcript
        if transcript is None or transcript.session_id is None:
            self.status.set_text("This transcript has no recording to rename in.")
            return
        if not turn.entry_id or not turn.centroid_id:
            self.status.set_text(f"{turn.label} has no voice print to name.")
            return

        endpoint = self.config.audio_endpoint
        session_id = transcript.session_id
        entry_id = turn.entry_id
        centroid_id = turn.centroid_id
        speaker = turn.speaker
        self.status.set_text(f"Naming {speaker} as {name}…")

        def work() -> None:
            try:
                rename_speaker(
                    endpoint,
                    session_id=session_id,
                    entry_id=entry_id,
                    speaker=speaker,
                    name=name,
                )
            except Exception as error:
                ui_call(self.status.set_text, f"Could not name {speaker}: {error}")
            else:
                ui_call(self._speaker_renamed, centroid_id, speaker, name)

        threading.Thread(target=work, daemon=True).start()

    def _speaker_renamed(self, centroid_id: str, speaker: str, name: str) -> None:
        if self.transcript is not None:
            self.set_transcript(self.transcript.renamed(centroid_id, name))
        # Deliberately not "for every recording": AudioAgent renames the voice
        # print and this recording's entries, and leaves recordings already
        # stored alone.
        self.status.set_text(
            f"{speaker} is now {name}. Later recordings will recognise the voice."
        )

    # ----------------------------------------------------------------- catalog

    @property
    def catalog(self) -> dict[str, ModelInfo]:
        """What is known about the server's Models; empty until first fetched."""
        return self._catalog

    def set_catalog(self, catalog: dict[str, ModelInfo]) -> None:
        # Replaced wholesale, not merged: a Model removed from the server
        # should stop appearing here.
        self._catalog = catalog

    def refresh_catalog(self) -> None:
        """Learn in the background which Models can read a Shot."""
        preset, timeout = replace(self.config.preset), self.config.timeout
        # Another Backend's Models say nothing about this one's: unknown is
        # honest, the previous server's word is not.
        source = (preset.base_url, preset.api_key)
        if source != self._catalog_source:
            self._catalog = {}
            self._catalog_source = source
        self._catalog_id += 1
        catalog_id = self._catalog_id

        def work() -> None:
            try:
                catalog = fetch_catalog(preset, timeout=timeout)
            except Exception:
                return
            ui_call(self._catalog_arrived, catalog, catalog_id)

        threading.Thread(target=work, daemon=True).start()

    def _catalog_arrived(self, catalog: dict[str, ModelInfo], catalog_id: int) -> None:
        # A slower fetch for the Preset switched away from must not land last.
        if catalog_id == self._catalog_id:
            self.set_catalog(catalog)

    def _shot_refusal(self) -> str | None:
        """Why this Shot cannot be sent to this Model, if it cannot.

        Silence when the catalog is unknown: guessing would block a Model the
        server may well be able to use.
        """
        if self.shot is None:
            return None
        model = self.config.preset.model
        info = self._catalog.get(model)
        if info is None or info.vision is not False:
            return None
        return (
            f"{model} cannot read images. Pick a vision model in "
            "settings, or discard the screenshot."
        )

    # ------------------------------------------------------------------- input

    def _on_window_event(self, event) -> bool:
        if event is None or event.type != r.R_EVENT_KEY_DOWN:
            return False
        if r.Rwindow_has_dialog(self.window):
            # The dialog's own keys: Escape dismisses it, not the Overlay.
            return False
        wanted = r.R_MOD_CTRL | r.R_MOD_SHIFT
        if event.key == r.R_KEY_S and event.modifiers & wanted == wanted:
            self.capture()
            return True
        if event.key == r.R_KEY_L and event.modifiers & wanted == wanted:
            self.listen_toggle()
            return True
        if event.key == r.R_KEY_O and event.modifiers & wanted == r.R_MOD_CTRL:
            self.pick_files()
            return True
        if event.key != r.R_KEY_ESCAPE:
            return False
        if self._streaming and not self._cancelled:
            # First press cancels the request, a second one closes.
            self._cancelled = True
            self.status.set_text("Cancelled.")
            return True
        self.close_overlay()
        return True

    def _on_question_event(self, event) -> bool:
        if event is None or event.type != r.R_EVENT_KEY_DOWN:
            return False
        if event.key not in (r.R_KEY_ENTER, r.R_KEY_KP_ENTER):
            return False
        if event.modifiers & r.R_MOD_SHIFT:
            return False
        self.ask()
        return True

    # ------------------------------------------------------------------ asking

    def ask(self) -> None:
        if self._streaming:
            return
        question = self.question_view.get_text().strip()
        if not question:
            return
        refusal = self._shot_refusal()
        if refusal:
            self.status.set_text(refusal)
            return

        history = list(self.conversation.messages)
        first_turn = self.conversation.is_first_turn
        context = self.context_view.get_text() if first_turn else ""
        transcript = ""
        if first_turn and self.transcript is not None:
            transcript = self.transcript.as_text()
        documents = list(self.documents)
        messages = build_messages(
            system=self.config.preset.system_prompt,
            context=context,
            question=question,
            history=history,
            first_turn=first_turn,
            shot=self.shot,
            transcript=transcript,
            documents=documents,
        )
        # History keeps the text of the turn but not the image: a Shot travels
        # with its own message once, and is never re-sent (ADR-0006). The text
        # of a Document stays, as text does (ADR-0013).
        self.conversation.add_user(
            user_text(
                context=context,
                question=question,
                first_turn=first_turn,
                transcript=transcript,
                documents=documents,
            ),
            now=time.monotonic(),
        )

        # A copy of the Preset as it is now: settings may edit it mid-Reply.
        preset = replace(self.config.preset)
        self._begin_turn(question)
        threading.Thread(
            target=self._worker, args=(messages, preset, self._turn_id), daemon=True
        ).start()

    def _begin_turn(self, question: str) -> None:
        # A Shot is consumed here: it goes with this message and no later one,
        # so the thumbnail must not keep implying it is still attached.
        self._streaming = True
        self._cancelled = False
        self._turn_id += 1
        self._pending_question = question
        self._pending_shot = self.shot
        self.set_shot(None)
        # Documents too: once sent, they live on in the history as text.
        self._pending_documents = list(self.documents)
        self.set_documents([])
        self.question_view.set_text("")
        self._set_copy_ready(False)
        # Naming the Preset makes a switch mid-Conversation visible.
        preset = self.config.preset
        self.status.set_text(f"Asking {preset.name} · {preset.model_id}…")

        prefix = SEPARATOR if self._reply_text else ""
        self._append(f"{prefix}› {question}\n\n")

    def _worker(
        self, messages: list[dict[str, str]], preset: Preset, turn: int
    ) -> None:
        try:
            reply = stream_reply(
                preset,
                messages,
                timeout=self.config.timeout,
                on_delta=lambda text: ui_call(self._append, text),
                should_cancel=lambda: self._cancelled or turn != self._turn_id,
            )
        except Exception as error:
            ui_call(self._fail, describe_error(error), turn)
        else:
            ui_call(self._finish, reply, turn)

    def _set_reply(self, text: str) -> None:
        self._reply_text = text
        self.reply_view.set_text(text)

    def reply_text(self) -> str:
        return self._reply_text

    def _append(self, text: str) -> None:
        # Follow the stream only while the user is already at the bottom.
        following = self.reply_scroll.at_bottom()
        self._set_reply(self._reply_text + text)
        if following:
            self._scroll_in = 2

    def _abandoned(self, turn: int) -> bool:
        """Whether this turn was Cleared while its request was in flight.

        Its reply belongs to a Conversation that no longer exists, so it must
        not be appended, copied, or have its Shot handed back.
        """
        if turn == self._turn_id:
            return False
        self._streaming = False
        return True

    def _finish(self, reply: str, turn: int) -> None:
        if self._abandoned(turn):
            return
        self._streaming = False
        self._pending_shot = None
        self._pending_documents = []
        self.conversation.add_assistant(reply, now=time.monotonic())
        self._last_reply = reply
        self._set_copy_ready(bool(reply.strip()))
        if self._cancelled:
            # Never overwrite the clipboard with a reply the user aborted:
            # what it would replace is usually the Context they started from.
            self.status.set_text("Cancelled.")
        elif reply.strip():
            self._copy(reply)
        else:
            self.status.set_text("The model returned nothing.")

    def _fail(self, message: str, turn: int) -> None:
        if self._abandoned(turn):
            return
        self._streaming = False
        # The failed turn was never answered: drop it, or the next request
        # sends two consecutive user messages and carries the orphan forever.
        self.conversation.discard_last_user()
        self.conversation.touch(now=time.monotonic())
        if not self.question_view.get_text().strip():
            self.question_view.set_text(self._pending_question)
        if self.shot is None and self._pending_shot is not None:
            self.set_shot(self._pending_shot)
        if self._pending_documents:
            # Files added while the request ran go after the ones it carried.
            self.set_documents([*self._pending_documents, *self.documents])
            self._pending_documents = []
        self._set_copy_ready(bool(self._last_reply.strip()))
        self._append(f"\n[{message}]\n")
        self.status.set_text(message)

    def _set_copy_ready(self, ready: bool) -> None:
        """Copy is the accent button only while there is a Reply to copy.

        A disabled accent button is a washed-out blue whose label no colour
        reads well on, in either Scheme; a plain one just looks unavailable.
        """
        self.copy_button.set_sensitive(ready)
        self.copy_button.set_style(r.R_BUTTON_PRIMARY if ready else r.R_BUTTON_DEFAULT)

    def copy_last_reply(self) -> None:
        if self._last_reply:
            self._copy(self._last_reply)

    def _copy(self, reply: str) -> None:
        copy_reply(reply)
        self._last_copied = reply
        self.status.set_text("Copied to clipboard.")

    # ---------------------------------------------------------------- settings

    def open_settings(self) -> None:
        from .settings import SettingsWindow

        if self.settings is None:
            self.settings = SettingsWindow(self)
            if self._rendering is not None:
                self.settings.apply_appearance(self._rendering)
        self.settings.present()

    def settings_closed(self) -> None:
        self.settings = None
