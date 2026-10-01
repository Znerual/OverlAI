"""The Overlay window and its settings dialog."""

import threading
import time
from contextlib import suppress
from dataclasses import replace

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from .audioagent import (
    MAX_PREROLL_SECONDS,
    AudioAgentError,
    listen_start,
    listen_stop,
    probe,
    rename_speaker,
)
from .capture import take_shot
from .chat import fetch_catalog, stream_reply
from .clipboard import copy_reply, read_text
from .config import (
    CONFIG_PATH,
    Config,
    DeletedPreset,
    Preset,
    load_config,
    save_config,
)
from .conversation import Conversation
from .desktop import desktop_prefers_dark, watch_color_scheme
from .indicator import build_indicator
from .models import ModelInfo
from .prompt import build_messages, user_text
from .shot import Shot
from .stream import describe_error
from .theme import (
    LIGHT_MIN_GLASS,
    MAX_GLASS,
    MIN_GLASS,
    SCHEMES,
    TEXT_FONT_RANGE,
    UI_FONT_RANGE,
    build_css,
    scheme_index,
)
from .transcript import Transcript

SEPARATOR = "\n\n────────\n\n"
# The order the Scheme rows appear in, mapping row index to stored value.
SCHEME_ORDER = SCHEMES


def _text(view: Gtk.TextView) -> str:
    buffer = view.get_buffer()
    return buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False)


def _set_text(view: Gtk.TextView, value: str) -> None:
    view.get_buffer().set_text(value)


def _scrolled(child: Gtk.Widget, *, min_height: int = -1, expand: bool = False):
    window = Gtk.ScrolledWindow(vexpand=expand)
    window.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
    window.set_child(child)
    if min_height >= 0:
        window.set_min_content_height(min_height)
    return window


def _field(label: str, child: Gtk.Widget, *, hint: str = "") -> Gtk.Box:
    """A Panel: heading and text together on one near-solid surface.

    The heading sits *inside* the Panel deliberately. Outside it lands on the
    translucent frame, where whatever is behind the window shows through the
    letters — which is the opposite of the contrast this UI is meant to have.
    """
    panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    panel.add_css_class("overlai-panel")

    heading_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    heading = Gtk.Label(label=label, xalign=0)
    heading.add_css_class("overlai-label")
    heading_row.append(heading)
    if hint:
        hint_label = Gtk.Label(label=hint, xalign=0, hexpand=True)
        hint_label.add_css_class("overlai-hint")
        heading_row.append(hint_label)
    panel.append(heading_row)
    panel.append(child)
    return panel


class Overlay(Gtk.ApplicationWindow):
    """One window, reused for the life of the Daemon."""

    def __init__(self, application: Gtk.Application, config_path: str = CONFIG_PATH):
        super().__init__(application=application, title="OverlAI")
        self.config_path = config_path
        self.config = load_config(config_path)
        self.conversation = Conversation()
        self._streaming = False
        self._cancelled = False
        self._last_reply = ""
        self._last_copied = ""
        self._pending_question = ""
        self._pending_shot: Shot | None = None
        self._turn_id = 0
        self._scroll_queued = False
        self.shot: Shot | None = None
        self._capture_cancellable: Gio.Cancellable | None = None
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

        self.add_css_class("overlai")
        self.set_default_size(900, 560)
        self._build()
        self._install_theme()
        self.apply_appearance()

        self.connect("close-request", self._on_close_request)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_window_key)
        self.add_controller(keys)

    # ---------------------------------------------------------------- building

    def _build(self) -> None:
        header = Gtk.HeaderBar()
        camera = Gtk.Button(icon_name="camera-photo-symbolic")
        camera.set_tooltip_text("Take a screenshot as Context (Ctrl+Shift+S)")
        camera.connect("clicked", lambda _button: self.capture())
        header.pack_end(camera)
        self.mic_button = Gtk.Button(icon_name="audio-input-microphone-symbolic")
        # Insensitive until a probe says otherwise: a Listen needs AudioAgent,
        # and offering the control before we know would turn an absent service
        # into an error after the fact. See docs/adr/0010.
        self.mic_button.set_sensitive(False)
        self.mic_button.set_tooltip_text("Checking for AudioAgent…")
        self.mic_button.connect("clicked", lambda _button: self.listen_toggle())
        header.pack_end(self.mic_button)
        gear = Gtk.Button(icon_name="emblem-system-symbolic")
        gear.set_tooltip_text("Settings")
        gear.connect("clicked", lambda _button: SettingsDialog(self).present())
        header.pack_end(gear)
        header.set_title_widget(Gtk.Label(label=""))
        header.set_decoration_layout(":close")
        self.set_titlebar(header)

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        body.set_margin_top(6)
        body.set_margin_bottom(16)
        body.set_margin_start(16)
        body.set_margin_end(16)

        self.shot_strip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.shot_strip.set_visible(False)
        self.shot_picture = Gtk.Picture(
            content_fit=Gtk.ContentFit.CONTAIN, halign=Gtk.Align.START
        )
        self.shot_picture.set_size_request(160, 90)
        frame = Gtk.Frame()
        frame.add_css_class("overlai-shot-frame")
        frame.set_child(self.shot_picture)
        self.shot_strip.append(frame)
        self.shot_label = Gtk.Label(xalign=0, valign=Gtk.Align.CENTER, hexpand=True)
        self.shot_label.add_css_class("overlai-hint")
        self.shot_strip.append(self.shot_label)
        discard = Gtk.Button(icon_name="window-close-symbolic", valign=Gtk.Align.CENTER)
        discard.set_tooltip_text("Discard this screenshot")
        discard.connect("clicked", lambda _button: self.set_shot(None))
        self.shot_strip.append(discard)
        body.append(self.shot_strip)

        self.transcript_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.transcript_box.set_visible(False)
        strip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.transcript_label = Gtk.Label(xalign=0, hexpand=True)
        self.transcript_label.add_css_class("overlai-hint")
        strip.append(self.transcript_label)
        drop_transcript = Gtk.Button(
            icon_name="window-close-symbolic", valign=Gtk.Align.CENTER
        )
        drop_transcript.set_tooltip_text("Discard this transcript")
        drop_transcript.connect("clicked", lambda _button: self.set_transcript(None))
        strip.append(drop_transcript)
        self.transcript_box.append(strip)
        self.transcript_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.transcript_list.add_css_class("overlai-input")
        self.transcript_box.append(_scrolled(self.transcript_list, min_height=110))
        transcript_panel = _field("Transcript", self.transcript_box)
        transcript_panel.add_css_class("overlai-input")
        self.transcript_panel = transcript_panel
        transcript_panel.set_visible(False)
        body.append(transcript_panel)

        self.context_view = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self.context_view.add_css_class("overlai-input")
        context_panel = _field("Context", _scrolled(self.context_view, min_height=96))
        context_panel.add_css_class("overlai-input")
        body.append(context_panel)

        self.question_view = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self.question_view.add_css_class("overlai-input")
        question_keys = Gtk.EventControllerKey()
        question_keys.connect("key-pressed", self._on_question_key)
        self.question_view.add_controller(question_keys)
        question_panel = _field(
            "Question",
            _scrolled(self.question_view, min_height=64),
            hint="Enter to send · Shift+Enter for a newline",
        )
        question_panel.add_css_class("overlai-input")
        body.append(question_panel)

        self.reply_view = Gtk.TextView(
            editable=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR
        )
        self.reply_view.add_css_class("overlai-reply")
        self.reply_scroll = _scrolled(self.reply_view, expand=True)
        reply_panel = _field("Reply", self.reply_scroll)
        reply_panel.add_css_class("overlai-reply")
        body.append(reply_panel)

        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        footer.add_css_class("overlai-panel")
        footer.add_css_class("overlai-bar")
        self.status = Gtk.Label(xalign=0, hexpand=True, wrap=True, selectable=True)
        self.status.add_css_class("overlai-status")
        footer.append(self.status)
        self.copy_button = Gtk.Button(label="Copy")
        self.copy_button.set_sensitive(False)
        self.copy_button.connect("clicked", lambda _button: self.copy_last_reply())
        footer.append(self.copy_button)
        body.append(footer)

        self.set_child(body)

    def _install_theme(self) -> None:
        self._css = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(),
            self._css,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )
        self._prefers_dark = desktop_prefers_dark()
        # Kept as an attribute because the Settings object must outlive this
        # call for its signal to keep firing.
        self._interface_settings = watch_color_scheme(self._on_desktop_scheme)

    def _on_desktop_scheme(self, prefers_dark: bool) -> None:
        # A Daemon resident for days would otherwise stay light for a week
        # after the desktop went dark.
        self._prefers_dark = prefers_dark
        self.apply_appearance()

    def apply_appearance(self) -> None:
        """Rebuild the stylesheet from the Appearance and the desktop."""
        self._css.load_from_string(
            build_css(self.config.appearance, desktop_prefers_dark=self._prefers_dark)
        )
        self._sync_adw_scheme()

    def _sync_adw_scheme(self) -> None:
        """Point libadwaita at the same Scheme the Overlay is using.

        The settings window is Adw-styled and would otherwise follow the
        desktop: forcing the Overlay dark on a light desktop would leave half
        the application light, which reads as a bug rather than a preference.
        """
        if not Adw.is_initialized():
            return
        Adw.StyleManager.get_default().set_color_scheme(
            {
                "dark": Adw.ColorScheme.FORCE_DARK,
                "light": Adw.ColorScheme.FORCE_LIGHT,
            }.get(self.config.scheme, Adw.ColorScheme.DEFAULT)
        )

    # --------------------------------------------------------------- lifecycle

    def toggle(self) -> None:
        """The Hotkey's only action: Show if hidden, Hide if visible.

        While a Capture is pending the Overlay is hidden and the picker owns
        the screen, so the Hotkey is the only way left to abandon it.
        """
        if self._capturing and self._capture_cancellable is not None:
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
        self._fill_context_from_clipboard()
        self.refresh_audio_status()
        self.present()
        self.question_view.grab_focus()

    def restore_overlay(self) -> None:
        """Show the Overlay after a Capture, without refilling Context text.

        A Show refills Context from the clipboard; here the user has just
        chosen what the Context should be, so that would fight them.
        """
        self.refresh_audio_status()
        self.present()
        self.question_view.grab_focus()

    def close_overlay(self) -> None:
        """Escape and the window's close button: Hide and Clear."""
        self.set_visible(False)
        self.clear()

    def clear(self) -> None:
        self.conversation.clear()
        self.set_shot(None)
        self.set_transcript(None)
        # Abandon any in-flight turn: its reply must not land in the
        # Conversation we just emptied, and its Shot must not come back.
        self._turn_id += 1
        self._pending_shot = None
        self._pending_question = ""
        self._last_reply = ""
        _set_text(self.context_view, "")
        _set_text(self.question_view, "")
        _set_text(self.reply_view, "")
        self.copy_button.set_sensitive(False)
        self.status.set_text("")

    def _on_close_request(self, _window: Gtk.Window) -> bool:
        # The Daemon outlives the window, so closing means Close, not destroy.
        self.close_overlay()
        return True

    def _fill_context_from_clipboard(self) -> None:
        """Refill Context on Show, unless the clipboard is empty.

        The one exception is our own output: every Reply is auto-copied, so
        without this guard a hide-then-show would replace the user's pasted
        Context with the model's last answer.
        """

        def apply(text: str) -> None:
            if text.strip() and text != self._last_copied:
                _set_text(self.context_view, text)

        read_text(self.get_clipboard(), apply)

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
        self._capturing = True
        self._capture_cancellable = Gio.Cancellable()
        self.status.set_text("Select an area…")
        self.set_visible(False)

        def done(shot: Shot | None, error: str | None) -> None:
            self._capturing = False
            if shot is not None:
                self.set_shot(shot)
                self.status.set_text(f"Screenshot attached ({shot.label()}).")
            elif error:
                self.status.set_text(error)
            else:
                self.status.set_text("")
            self.restore_overlay()

        try:
            take_shot(done, self._capture_cancellable)
        except Exception as error:
            # Nothing async was started, so nothing else will give the window
            # back. Without this the Overlay stays hidden and the camera
            # button is dead for the rest of the Daemon's life.
            self._capturing = False
            self.status.set_text(f"Screenshot failed: {error}")
            self.restore_overlay()

    def set_shot(self, shot: Shot | None) -> None:
        self.shot = shot
        self.shot_strip.set_visible(shot is not None)
        if shot is None:
            self.shot_picture.set_paintable(None)
            self.shot_label.set_text("")
            return
        self.shot_label.set_text(shot.label())
        try:
            texture = Gdk.Texture.new_from_bytes(GLib.Bytes.new(shot.png))
        except GLib.Error:
            self.shot_picture.set_paintable(None)
        else:
            self.shot_picture.set_paintable(texture)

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
                GLib.idle_add(self._listen_failed, str(error))
            except Exception as error:
                # Anything unhandled here would kill the thread with no
                # idle_add, leaving the button insensitive for the Daemon's
                # whole life. capture() guards the same way.
                GLib.idle_add(self._listen_failed, f"Could not listen: {error}")
            else:
                GLib.idle_add(self._listen_began, listening)

        threading.Thread(target=work, daemon=True).start()

    def _listen_began(self, listening) -> bool:
        self._starting = False
        self._listen_id = listening.listen_id
        if not self._listening:
            # Stopped while the start was still in flight. Without this the
            # Listen is orphaned: AudioAgent records on to its own length cap,
            # and the next press opens a second one or is refused for no
            # visible reason.
            self._listening = True
            self._stop_listening()
            return False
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
        return False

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
                GLib.idle_add(self._listen_failed, str(error))
            except Exception as error:
                GLib.idle_add(
                    self._listen_failed, f"Could not read the transcript: {error}"
                )
            else:
                GLib.idle_add(self._listen_done, transcript)

        threading.Thread(target=work, daemon=True).start()

    def _listen_done(self, transcript: Transcript) -> bool:
        self._transcribing = False
        self._set_mic_state()
        if transcript.is_empty:
            self.status.set_text("Nothing was said.")
        else:
            self.set_transcript(transcript)
            self.status.set_text(f"Transcript attached ({transcript.label()}).")
        self.restore_overlay()
        return False

    def _listen_failed(self, message: str) -> bool:
        self._listening = False
        self._transcribing = False
        self._starting = False
        self._listen_id = None
        self._set_mic_state()
        self.status.set_text(message)
        self.restore_overlay()
        return False

    @property
    def indicator(self):
        """Something visible whenever audio is being listened to.

        A Listen runs with this window off screen, so without this there is
        nothing at all to see. Built on first use rather than in the
        constructor: acquiring it touches the session bus, and constructing
        the Overlay is meant to do no I/O.
        """
        if self._indicator is None:
            self._indicator = build_indicator()
        return self._indicator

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
        """Withdraw the indicator, if one was ever built.

        Not via the property: building one during shutdown to close it would
        be absurd.
        """
        if self._indicator is not None:
            self._indicator.close()
            self._indicator = None

    def _set_mic_state(self) -> None:
        self.indicator.set_state(
            listening=self._listening, transcribing=self._transcribing
        )
        listening = self._listening or self._transcribing
        self.mic_button.set_icon_name(
            "media-playback-stop-symbolic"
            if listening
            else "audio-input-microphone-symbolic"
        )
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
            status = probe(endpoint)
            GLib.idle_add(self._apply_audio_status, status)

        threading.Thread(target=work, daemon=True).start()

    def _apply_audio_status(self, status) -> bool:
        self.mic_button.set_visible(True)
        if self._listening or self._transcribing:
            return False
        self.mic_button.set_sensitive(status.available)
        if not status.available:
            self.mic_button.set_tooltip_text(status.reason)
        else:
            self._set_mic_state()
        return False

    # ------------------------------------------------------------- transcripts

    def set_transcript(self, transcript: Transcript | None) -> None:
        self.transcript = transcript
        visible = transcript is not None and not transcript.is_empty
        self.transcript_panel.set_visible(visible)
        self.transcript_box.set_visible(visible)

        child = self.transcript_list.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self.transcript_list.remove(child)
            child = nxt
        if not visible:
            self.transcript_label.set_text("")
            return

        self.transcript_label.set_text(transcript.label())
        for turn in transcript.turns:
            self.transcript_list.append(self._turn_row(turn))

    def _turn_row(self, turn) -> Gtk.Widget:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        row.set_margin_top(2)
        row.set_margin_bottom(2)
        clock = Gtk.Label(label=turn.clock, xalign=0, valign=Gtk.Align.START)
        clock.add_css_class("overlai-hint")
        row.append(clock)

        if turn.can_be_named:
            # The only Speakers worth offering to name are the ones with a
            # voice print and no name on it.
            speaker = Gtk.Button(label=turn.label)
            speaker.add_css_class("flat")
            speaker.set_valign(Gtk.Align.START)
            speaker.set_tooltip_text(f"Name this voice ({turn.label})")
            # The Turn itself, not its label: the label is what identifies a
            # voice print least well, and naming the wrong one is permanent.
            speaker.connect("clicked", lambda _b, t=turn: self._ask_speaker_name(t))
        else:
            speaker = Gtk.Label(label=turn.label, xalign=0, valign=Gtk.Align.START)
            speaker.add_css_class("overlai-hint")
        row.append(speaker)

        said = Gtk.Label(label=turn.text, xalign=0, hexpand=True, wrap=True)
        said.set_selectable(True)
        row.append(said)
        return row

    def _ask_speaker_name(self, turn) -> None:
        transcript = self.transcript
        if transcript is None:
            return
        dialog = Adw.MessageDialog(
            transient_for=self,
            heading=f"Name {turn.label}",
            body=(
                "This names the voice itself, in AudioAgent, so every later "
                "recording recognises it. It also renames this transcript's "
                "own recording. Recordings already stored keep the old label."
            ),
        )
        entry = Gtk.Entry(placeholder_text="Name")
        entry.set_margin_top(8)
        dialog.set_extra_child(entry)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("name", "Name")
        dialog.set_default_response("name")
        dialog.set_response_appearance("name", Adw.ResponseAppearance.SUGGESTED)

        def answered(_dialog, response: str) -> None:
            if response != "name":
                return
            name = entry.get_text().strip()
            if name:
                self._rename_speaker(turn, name)

        dialog.connect("response", answered)
        dialog.present()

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
            except AudioAgentError as error:
                GLib.idle_add(
                    self.status.set_text, f"Could not name {speaker}: {error}"
                )
            except Exception as error:
                GLib.idle_add(
                    self.status.set_text, f"Could not name {speaker}: {error}"
                )
            else:
                GLib.idle_add(self._speaker_renamed, centroid_id, speaker, name)

        threading.Thread(target=work, daemon=True).start()

    def _speaker_renamed(self, centroid_id: str, speaker: str, name: str) -> bool:
        if self.transcript is not None:
            self.set_transcript(self.transcript.renamed(centroid_id, name))
        # Deliberately not "for every recording": AudioAgent renames the voice
        # print and this recording's entries, and leaves recordings already
        # stored alone.
        self.status.set_text(
            f"{speaker} is now {name}. Later recordings will recognise the voice."
        )
        return False

    @property
    def catalog(self) -> dict[str, ModelInfo]:
        """What is known about the server's Models; empty until first fetched."""
        return self._catalog

    def set_catalog(self, catalog: dict[str, ModelInfo]) -> bool:
        # Replaced wholesale, not merged: a Model removed from the server
        # should stop appearing here.
        self._catalog = catalog
        return False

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
            GLib.idle_add(self._catalog_arrived, catalog, catalog_id)

        threading.Thread(target=work, daemon=True).start()

    def _catalog_arrived(self, catalog: dict[str, ModelInfo], catalog_id: int) -> bool:
        # A slower fetch for the Preset switched away from must not land last.
        if catalog_id == self._catalog_id:
            self.set_catalog(catalog)
        return False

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

    def _on_window_key(self, _controller, keyval, _keycode, state) -> bool:
        wanted = Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK
        if keyval in (Gdk.KEY_S, Gdk.KEY_s) and state & wanted == wanted:
            self.capture()
            return True
        if keyval in (Gdk.KEY_L, Gdk.KEY_l) and state & wanted == wanted:
            self.listen_toggle()
            return True
        if keyval != Gdk.KEY_Escape:
            return False
        if self._streaming and not self._cancelled:
            # First press cancels the request, a second one closes.
            self._cancelled = True
            self.status.set_text("Cancelled.")
            return True
        self.close_overlay()
        return True

    def _on_question_key(self, _controller, keyval, _keycode, state) -> bool:
        if keyval not in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            return False
        if state & Gdk.ModifierType.SHIFT_MASK:
            return False
        self.ask()
        return True

    # ------------------------------------------------------------------ asking

    def ask(self) -> None:
        if self._streaming:
            return
        question = _text(self.question_view).strip()
        if not question:
            return
        refusal = self._shot_refusal()
        if refusal:
            self.status.set_text(refusal)
            return

        history = list(self.conversation.messages)
        first_turn = self.conversation.is_first_turn
        context = _text(self.context_view) if first_turn else ""
        transcript = ""
        if first_turn and self.transcript is not None:
            transcript = self.transcript.as_text()
        messages = build_messages(
            system=self.config.preset.system_prompt,
            context=context,
            question=question,
            history=history,
            first_turn=first_turn,
            shot=self.shot,
            transcript=transcript,
        )
        # History keeps the text of the turn but not the image: a Shot travels
        # with its own message once, and is never re-sent (ADR-0006).
        self.conversation.add_user(
            user_text(
                context=context,
                question=question,
                first_turn=first_turn,
                transcript=transcript,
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
        _set_text(self.question_view, "")
        self.copy_button.set_sensitive(False)
        # Naming the Preset makes a switch mid-Conversation visible.
        preset = self.config.preset
        self.status.set_text(f"Asking {preset.name} · {preset.model_id}…")

        prefix = SEPARATOR if _text(self.reply_view) else ""
        self._append(f"{prefix}› {question}\n\n")

    def _worker(
        self, messages: list[dict[str, str]], preset: Preset, turn: int
    ) -> None:
        try:
            reply = stream_reply(
                preset,
                messages,
                timeout=self.config.timeout,
                on_delta=lambda text: GLib.idle_add(self._append, text),
                should_cancel=lambda: self._cancelled or turn != self._turn_id,
            )
        except Exception as error:
            GLib.idle_add(self._fail, describe_error(error), turn)
        else:
            GLib.idle_add(self._finish, reply, turn)

    def _append(self, text: str) -> bool:
        # Follow the stream only while the user is already at the bottom, and
        # coalesce: one queued scroll, not one per token.
        following = self._at_bottom()
        buffer = self.reply_view.get_buffer()
        buffer.insert(buffer.get_end_iter(), text)
        if following and not self._scroll_queued:
            self._scroll_queued = True
            GLib.idle_add(self._scroll_to_end)
        return False

    def _at_bottom(self, slack: float = 40.0) -> bool:
        adjustment = self.reply_scroll.get_vadjustment()
        distance = adjustment.get_upper() - adjustment.get_page_size()
        return adjustment.get_value() >= distance - slack

    def _scroll_to_end(self) -> bool:
        self._scroll_queued = False
        adjustment = self.reply_scroll.get_vadjustment()
        adjustment.set_value(
            max(0.0, adjustment.get_upper() - adjustment.get_page_size())
        )
        return False

    def _abandoned(self, turn: int) -> bool:
        """Whether this turn was Cleared while its request was in flight.

        Its reply belongs to a Conversation that no longer exists, so it must
        not be appended, copied, or have its Shot handed back.
        """
        if turn == self._turn_id:
            return False
        self._streaming = False
        return True

    def _finish(self, reply: str, turn: int) -> bool:
        if self._abandoned(turn):
            return False
        self._streaming = False
        self._pending_shot = None
        self.conversation.add_assistant(reply, now=time.monotonic())
        self._last_reply = reply
        self.copy_button.set_sensitive(bool(reply.strip()))
        if self._cancelled:
            # Never overwrite the clipboard with a reply the user aborted:
            # what it would replace is usually the Context they started from.
            self.status.set_text("Cancelled.")
        elif reply.strip():
            self._copy(reply)
        else:
            self.status.set_text("The model returned nothing.")
        return False

    def _fail(self, message: str, turn: int) -> bool:
        if self._abandoned(turn):
            return False
        self._streaming = False
        # The failed turn was never answered: drop it, or the next request
        # sends two consecutive user messages and carries the orphan forever.
        self.conversation.discard_last_user()
        self.conversation.touch(now=time.monotonic())
        if not _text(self.question_view).strip():
            _set_text(self.question_view, self._pending_question)
        if self.shot is None and self._pending_shot is not None:
            self.set_shot(self._pending_shot)
        self.copy_button.set_sensitive(bool(self._last_reply.strip()))
        self._append(f"\n[{message}]\n")
        self.status.set_text(message)
        return False

    def copy_last_reply(self) -> None:
        if self._last_reply:
            self._copy(self._last_reply)

    def _copy(self, reply: str) -> None:
        copy_reply(self.get_clipboard(), reply)
        self._last_copied = reply
        self.status.set_text("Copied to clipboard.")


class SettingsDialog(Adw.PreferencesWindow):
    """The gear button's window: the Presets, and the settings they share.

    An Adw.PreferencesWindow, so it follows GNOME's convention and applies
    every change instantly (ADR-0009). Text fields that trigger work commit on
    focus-out rather than per keystroke, so a half-typed URL does not refetch
    the model list on every character.
    """

    def __init__(self, overlay: Overlay):
        super().__init__(transient_for=overlay, modal=True)
        self.overlay = overlay
        self.set_title("OverlAI Settings")
        self.set_default_size(560, 720)
        self._catalog: dict[str, ModelInfo] = dict(overlay.catalog)
        self._committed: dict[Adw.EntryRow, str] = {}
        self._apply_pending = 0
        # Bumped whenever the Preset being edited changes, so a model list
        # still arriving for the previous one is dropped instead of shown.
        self._fetch_id = 0
        self._loading = True

        self.add(self._backend_page())
        self.add(self._audio_page())
        self.add(self._appearance_page())
        self._loading = False
        self.refresh_models()
        self.refresh_audio()

    # ------------------------------------------------------------------ pages

    def _backend_page(self) -> Adw.PreferencesPage:
        preset = self.overlay.config.preset
        page = Adw.PreferencesPage(title="Model", icon_name="network-server-symbolic")

        preset_group = Adw.PreferencesGroup(
            title="Preset",
            description="Everything below belongs to the selected Preset.",
        )
        self.preset_row = Adw.ComboRow(title="Preset")
        self.preset_row.connect("notify::selected", self._on_preset_selected)
        add = Gtk.Button(icon_name="list-add-symbolic", valign=Gtk.Align.CENTER)
        add.set_tooltip_text("Copy this Preset into a new one")
        add.connect("clicked", lambda _button: self._add_preset())
        self.preset_row.add_suffix(add)
        self.delete_button = Gtk.Button(
            icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER
        )
        self.delete_button.set_tooltip_text("Delete this Preset")
        self.delete_button.connect("clicked", lambda _button: self._delete_preset())
        self.preset_row.add_suffix(self.delete_button)
        preset_group.add(self.preset_row)

        self.name_row = Adw.EntryRow(title="Name", text=preset.name)
        self._commit_on_focus_out(self.name_row, self._on_name_changed)
        preset_group.add(self.name_row)
        self._show_preset_names()
        page.add(preset_group)

        server = Adw.PreferencesGroup(
            title="Server",
            description="Committed when you leave the field or press Enter.",
        )
        self.base_url_row = Adw.EntryRow(title="Base URL", text=preset.base_url)
        self._commit_on_focus_out(self.base_url_row, self._on_server_changed)
        server.add(self.base_url_row)

        self.api_key_row = Adw.PasswordEntryRow(title="API token", text=preset.api_key)
        self._commit_on_focus_out(self.api_key_row, self._on_server_changed)
        server.add(self.api_key_row)
        page.add(server)

        group = Adw.PreferencesGroup(title="Model")
        self.model_row = Adw.ComboRow(
            title="Model", model=Gtk.StringList.new([preset.model])
        )
        self.model_row.connect("notify::selected", self._on_model_selected)
        group.add(self.model_row)

        self.quant_row = Adw.ComboRow(
            title="Quantization", model=Gtk.StringList.new([preset.quant or "—"])
        )
        self.quant_row.connect("notify::selected", self._on_setting_changed)
        group.add(self.quant_row)

        self.capability_row = Adw.ActionRow(title="Capability", subtitle="…")
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", valign=Gtk.Align.CENTER)
        refresh.set_tooltip_text("Re-fetch the model list from the server")
        refresh.connect("clicked", lambda _button: self.refresh_models())
        self.capability_row.add_suffix(refresh)
        group.add(self.capability_row)
        page.add(group)

        request = Adw.PreferencesGroup(title="Request")
        # An EntryRow would swallow Enter as "commit", so a multi-line system
        # prompt could never be written or repaired again.
        self.system_prompt = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR)
        _set_text(self.system_prompt, preset.system_prompt)
        prompt_focus = Gtk.EventControllerFocus()
        prompt_focus.connect("leave", lambda _c: self._on_setting_changed())
        self.system_prompt.add_controller(prompt_focus)
        prompt_row = Adw.ExpanderRow(title="System prompt")
        prompt_body = Adw.ActionRow(activatable=False)
        prompt_body.set_child(_scrolled(self.system_prompt, min_height=90))
        prompt_row.add_row(prompt_body)
        request.add(prompt_row)

        self.temperature_row = Adw.SpinRow.new_with_range(0.0, 2.0, 0.05)
        self.temperature_row.set_title("Temperature")
        self.temperature_row.set_value(preset.temperature)
        self.temperature_row.connect("notify::value", self._on_setting_changed)
        request.add(self.temperature_row)

        self.max_tokens_row = Adw.SpinRow.new_with_range(64, 32768, 64)
        self.max_tokens_row.set_title("Max tokens")
        self.max_tokens_row.set_value(preset.max_tokens)
        self.max_tokens_row.connect("notify::value", self._on_setting_changed)
        request.add(self.max_tokens_row)

        self.thinking_row = Adw.SwitchRow(
            title="Let the model think first",
            subtitle="Slower, and the reasoning is never shown or copied",
            active=preset.thinking,
        )
        self.thinking_row.connect("notify::active", self._on_setting_changed)
        request.add(self.thinking_row)
        page.add(request)
        return page

    def _audio_page(self) -> Adw.PreferencesPage:
        config = self.overlay.config
        page = Adw.PreferencesPage(
            title="Listening", icon_name="audio-input-microphone-symbolic"
        )

        group = Adw.PreferencesGroup(
            title="AudioAgent",
            description=(
                "Transcripts come from AudioAgent, which must be running on "
                "this machine — it can only hear what this machine hears."
            ),
        )
        self.listen_row = Adw.SwitchRow(
            title="Offer transcripts as Context",
            subtitle="Hides the microphone button when off",
            active=config.listen_enabled,
        )
        self.listen_row.connect("notify::active", self._on_audio_changed)
        group.add(self.listen_row)

        self.audio_endpoint_row = Adw.EntryRow(
            title="Endpoint", text=config.audio_endpoint
        )
        self._commit_on_focus_out(self.audio_endpoint_row, self._on_audio_changed)
        group.add(self.audio_endpoint_row)

        self.audio_status_row = Adw.ActionRow(title="Status", subtitle="…")
        check = Gtk.Button(icon_name="view-refresh-symbolic", valign=Gtk.Align.CENTER)
        check.set_tooltip_text("Check whether AudioAgent is listening")
        check.connect("clicked", lambda _button: self.refresh_audio())
        self.audio_status_row.add_suffix(check)
        group.add(self.audio_status_row)
        page.add(group)

        listen = Adw.PreferencesGroup(
            title="A Listen",
            description=(
                "History is audio AudioAgent had already buffered, so a "
                "transcript can start before you asked for one."
            ),
        )
        self.preroll_row = Adw.SpinRow.new_with_range(0, MAX_PREROLL_SECONDS, 5)
        self.preroll_row.set_title("History to include")
        self.preroll_row.set_subtitle("Seconds")
        self.preroll_row.set_value(config.preroll_seconds)
        self.preroll_row.connect("notify::value", self._on_setting_changed)
        listen.add(self.preroll_row)
        page.add(listen)
        return page

    def refresh_audio(self) -> None:
        self.audio_status_row.set_subtitle("Checking…")
        endpoint = self.audio_endpoint_row.get_text().strip()

        def work() -> None:
            status = probe(endpoint)
            GLib.idle_add(self._show_audio_status, status)

        threading.Thread(target=work, daemon=True).start()

    def _show_audio_status(self, status) -> bool:
        if status.available:
            self.audio_status_row.set_subtitle(
                f"Listening, {status.preroll_hint}"
                + ("" if status.models_loaded else ", models load on demand")
            )
        else:
            self.audio_status_row.set_subtitle(status.reason)
        return False

    def _on_audio_changed(self, *_args) -> None:
        # apply() before refreshing: _on_setting_changed only *schedules* the
        # write, so both refreshes would otherwise read the previous endpoint
        # and the previous switch position.
        self.apply()
        self.refresh_audio()
        self.overlay.refresh_audio_status()

    def _appearance_page(self) -> Adw.PreferencesPage:
        config = self.overlay.config
        page = Adw.PreferencesPage(
            title="Appearance", icon_name="applications-graphics-symbolic"
        )

        group = Adw.PreferencesGroup(title="Appearance")
        self.scheme_row = Adw.ComboRow(
            title="Colour scheme",
            model=Gtk.StringList.new(["Follow the system", "Dark", "Light"]),
        )
        self.scheme_row.set_selected(scheme_index(config.scheme))
        self.scheme_row.connect("notify::selected", self._on_setting_changed)
        group.add(self.scheme_row)

        self.glass_row = Adw.SpinRow.new_with_range(MIN_GLASS, MAX_GLASS, 0.05)
        self.glass_row.set_title("Glass")
        self.glass_row.set_subtitle(
            f"1.00 is an ordinary opaque window. Light clamps at {LIGHT_MIN_GLASS:.2f}."
        )
        self.glass_row.set_value(config.glass)
        self.glass_row.connect("notify::value", self._on_setting_changed)
        group.add(self.glass_row)
        page.add(group)

        sizes = Adw.PreferencesGroup(title="Text size")
        self.ui_font_row = Adw.SpinRow.new_with_range(*UI_FONT_RANGE, 1)
        self.ui_font_row.set_title("Interface")
        self.ui_font_row.set_subtitle("Labels, buttons and headings")
        self.ui_font_row.set_value(config.ui_font_size)
        self.ui_font_row.connect("notify::value", self._on_setting_changed)
        sizes.add(self.ui_font_row)

        self.text_font_row = Adw.SpinRow.new_with_range(*TEXT_FONT_RANGE, 1)
        self.text_font_row.set_title("Text")
        self.text_font_row.set_subtitle("Context, Question and Reply")
        self.text_font_row.set_value(config.text_font_size)
        self.text_font_row.connect("notify::value", self._on_setting_changed)
        sizes.add(self.text_font_row)
        page.add(sizes)
        return page

    def _commit_on_focus_out(self, row: Adw.EntryRow, handler) -> None:
        """Commit an entry on focus-out or Enter, and only if it changed.

        Focus-out fires for tabbing to the next row and again while the window
        is being torn down, so committing unconditionally would refetch models
        nobody asked for and land the result on a destroyed window.
        """
        self._committed[row] = row.get_text()

        def commit(*_args) -> None:
            text = row.get_text()
            if text == self._committed.get(row):
                return
            self._committed[row] = text
            handler(row, None)

        row.connect("apply", commit)
        row.connect("entry-activated", commit)
        focus = Gtk.EventControllerFocus()
        focus.connect("leave", lambda _controller: commit())
        row.add_controller(focus)

    # --------------------------------------------------------------- applying

    def _on_setting_changed(self, *_args) -> None:
        if self._loading:
            return
        # Holding a spin button auto-repeats; without this each step would
        # rewrite config.toml and reload the stylesheet for the whole display.
        if self._apply_pending:
            GLib.source_remove(self._apply_pending)
        self._apply_pending = GLib.timeout_add(200, self._apply_now)

    def _apply_now(self) -> bool:
        self._apply_pending = 0
        self.apply()
        return False

    def _on_server_changed(self, *_args) -> None:
        if self._loading:
            return
        self.apply()
        self.refresh_models()

    def apply(self) -> None:
        """Write every Preset and restyle the Overlay. There is no Save button."""
        self.overlay.config = self._collect(self.overlay.config)
        save_config(self.overlay.config, self.overlay.config_path)
        self.overlay.apply_appearance()
        # The saved server or model may differ from what the vision guard
        # knows, and a catalog that failed at startup has no other way back.
        self.overlay.refresh_catalog()

    def _collect(self, base: Config) -> Config:
        edited = self._edited_preset(base.preset)
        return replace(
            base,
            presets=[
                edited if preset is base.preset else preset for preset in base.presets
            ],
            audio_endpoint=self.audio_endpoint_row.get_text().strip(),
            preroll_seconds=self.preroll_row.get_value(),
            listen_enabled=self.listen_row.get_active(),
            scheme=SCHEME_ORDER[self.scheme_row.get_selected()],
            glass=self.glass_row.get_value(),
            ui_font_size=int(self.ui_font_row.get_value()),
            text_font_size=int(self.text_font_row.get_value()),
        )

    def _edited_preset(self, base: Preset) -> Preset:
        """The selected Preset as this window's fields currently describe it."""
        return replace(
            base,
            base_url=self.base_url_row.get_text().strip(),
            api_key=self.api_key_row.get_text().strip(),
            model=self._selected_model(),
            quant=self._selected_quant(),
            temperature=self.temperature_row.get_value(),
            max_tokens=int(self.max_tokens_row.get_value()),
            thinking=self.thinking_row.get_active(),
            system_prompt=_text(self.system_prompt),
        )

    # ----------------------------------------------------------------- presets

    def _show_preset_names(self) -> None:
        """Refill the dropdown, keeping the selected Preset selected."""
        config = self.overlay.config
        names = [preset.name for preset in config.presets]
        shown = self.preset_row.get_model()
        was_loading = self._loading
        self._loading = True
        # Replacing the model from inside its own notify::selected handler
        # makes the row notify again, forever; a plain switch keeps the names.
        if (
            shown is None
            or [shown.get_string(i) for i in range(shown.get_n_items())] != names
        ):
            self.preset_row.set_model(Gtk.StringList.new(names))
        index = names.index(config.preset.name)
        if self.preset_row.get_selected() != index:
            self.preset_row.set_selected(index)
        self._loading = was_loading
        # There must always be a Preset to ask.
        self.delete_button.set_sensitive(len(names) > 1)

    def _flush(self) -> None:
        """Write a pending edit now, before the Preset it belongs to changes.

        Only a pending one: applying regardless would save whatever the Model
        row merely displays, such as a stand-in for a Model the server lost.
        """
        if self._apply_pending:
            GLib.source_remove(self._apply_pending)
            self._apply_pending = 0
            self.apply()

    def _on_preset_selected(self, *_args) -> None:
        if self._loading:
            return
        item = self.preset_row.get_selected_item()
        if item is None:
            return
        self._flush()
        self.overlay.config.select_preset(item.get_string())
        self._switched()

    def _add_preset(self) -> None:
        self._flush()
        self.overlay.config.add_preset()
        self._switched()

    def _delete_preset(self) -> None:
        """Ask first, then offer an undo: a Preset holds a token and a prompt."""
        # Written now, so a cancel keeps the edit and an undo restores it.
        self._flush()
        name = self.overlay.config.preset.name
        dialog = Adw.MessageDialog(
            transient_for=self,
            heading=f"Delete {name}?",
            body="Its server, token, model and system prompt go with it.",
        )
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("delete", "Delete")
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)

        def answered(_dialog, response: str) -> None:
            if response == "delete":
                self._confirm_delete()

        dialog.connect("response", answered)
        dialog.present()

    def _confirm_delete(self) -> None:
        try:
            deleted = self.overlay.config.delete_preset()
        except ValueError as error:
            self.add_toast(Adw.Toast(title=str(error)))
            return
        self._switched()
        toast = Adw.Toast(title=f"Deleted {deleted.preset.name}", button_label="Undo")
        toast.connect("button-clicked", lambda _toast: self._undo_delete(deleted))
        self.add_toast(toast)

    def _undo_delete(self, deleted: DeletedPreset) -> None:
        self._flush()
        self.overlay.config.restore_preset(deleted)
        self._switched()

    def _on_name_changed(self, *_args) -> None:
        try:
            self.overlay.config.rename_preset(self.name_row.get_text())
        except ValueError as error:
            self.add_toast(Adw.Toast(title=str(error)))
        # Shown either way: a refused name reverts, an accepted one is trimmed.
        self._load_text(self.name_row, self.overlay.config.preset.name)
        save_config(self.overlay.config, self.overlay.config_path)
        self._show_preset_names()

    def _switched(self) -> None:
        """Show the newly selected Preset and make it the one asked."""
        save_config(self.overlay.config, self.overlay.config_path)
        self._show_preset_names()
        self._show_preset()
        self.overlay.refresh_catalog()
        self.refresh_models()

    def _show_preset(self) -> None:
        preset = self.overlay.config.preset
        self._loading = True
        self._load_text(self.name_row, preset.name)
        self._load_text(self.base_url_row, preset.base_url)
        self._load_text(self.api_key_row, preset.api_key)
        # The Model list is the previous Backend's until the refetch lands.
        self._catalog = {}
        self.model_row.set_model(Gtk.StringList.new([preset.model]))
        self.model_row.set_selected(0)
        self._sync_quants()
        _set_text(self.system_prompt, preset.system_prompt)
        self.temperature_row.set_value(preset.temperature)
        self.max_tokens_row.set_value(preset.max_tokens)
        self.thinking_row.set_active(preset.thinking)
        self._loading = False

    def _load_text(self, row: Adw.EntryRow, text: str) -> None:
        # Recorded as committed, so leaving the field does not write it back.
        self._committed[row] = text
        row.set_text(text)

    # ------------------------------------------------------------------ models

    def refresh_models(self) -> None:
        self.capability_row.set_subtitle("Fetching models…")
        preset = self._edited_preset(self.overlay.config.preset)
        timeout = self.overlay.config.timeout
        self._fetch_id += 1
        fetch_id = self._fetch_id

        def work() -> None:
            try:
                catalog = fetch_catalog(preset, timeout=timeout)
            except Exception as error:
                GLib.idle_add(self._fetch_failed, describe_error(error), fetch_id)
            else:
                GLib.idle_add(self._populate, catalog, fetch_id)

        threading.Thread(target=work, daemon=True).start()

    def _fetch_failed(self, message: str, fetch_id: int) -> bool:
        if fetch_id == self._fetch_id:
            self.capability_row.set_subtitle(message)
        return False

    def _populate(self, catalog: dict[str, ModelInfo], fetch_id: int) -> bool:
        if fetch_id != self._fetch_id:
            return False
        # Deliberately not pushed to the Overlay: this fetch used the window's
        # own fields, which may name a different server. apply() refreshes it.
        self._catalog = catalog
        names = list(catalog)
        if not names:
            self.capability_row.set_subtitle(
                "No usable chat models loaded; keeping the current one."
            )
            return False

        current = self._selected_model()
        saved_quant = self.overlay.config.preset.quant
        self._loading = True
        self.model_row.set_model(Gtk.StringList.new(names))
        self.model_row.set_selected(names.index(current) if current in names else 0)
        self._sync_quants()
        self._loading = False
        if current in names and self._selected_quant() != saved_quant:
            # A Quant this Backend does not offer, typically one copied from
            # another Preset, is a 404 on every Question; nothing else here
            # could be meant, so the fix is saved rather than only shown.
            self.apply()
            self.capability_row.set_subtitle(
                f"'{saved_quant}' is not on this server — now using "
                f"{self._selected_quant() or 'no quantization'}."
            )
        elif current in names:
            self._describe_selection()
        else:
            # Substituting the model silently would persist the replacement on
            # the next unrelated edit, with nothing said anywhere.
            self.capability_row.set_subtitle(
                f"'{current}' is no longer on the server — showing {names[0]}."
            )
        return False

    def _selected_model(self) -> str:
        item = self.model_row.get_selected_item()
        return item.get_string() if item else self.overlay.config.preset.model

    def _selected_quant(self) -> str:
        if not self.quant_row.get_sensitive():
            return ""
        item = self.quant_row.get_selected_item()
        value = item.get_string() if item else ""
        return "" if value == "—" else value

    def _on_model_selected(self, *_args) -> None:
        was_loading = self._loading
        self._loading = True
        self._sync_quants()
        self._loading = was_loading
        self._describe_selection()
        self._on_setting_changed()

    def _sync_quants(self) -> None:
        # An unknown model means we never got a list for it; keep the saved
        # quant rather than silently saving a bare base-model id.
        saved = self.overlay.config.preset.quant
        info = self._catalog.get(self._selected_model())
        quants = info.quants if info else None
        if quants is None:
            quants = [saved] if saved else []
        self.quant_row.set_model(Gtk.StringList.new(quants or ["—"]))
        self.quant_row.set_sensitive(bool(quants))
        if saved in quants:
            self.quant_row.set_selected(quants.index(saved))

    def _describe_selection(self) -> None:
        """Say whether this Model reads images and whether it is resident.

        Residency is the difference between an answer starting immediately and
        one waiting for the server to load the weights.
        """
        info = self._catalog.get(self._selected_model())
        if info is None:
            self.capability_row.set_subtitle("Unknown to the server")
            return
        if info.vision is None:
            vision = "image support unknown"
        else:
            vision = "reads images" if info.vision else "text only"
        loaded = info.is_loaded(self._selected_quant())
        if loaded is None:
            # The server never said; most that cannot say serve only what
            # they have loaded, so a warning would only cry wolf.
            self.capability_row.set_subtitle(vision)
            return
        residency = (
            "loaded"
            if loaded
            else "not loaded — the first request waits for the server"
        )
        self.capability_row.set_subtitle(f"{vision} · {residency}")
