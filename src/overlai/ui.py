"""The Overlay window and its settings dialog."""

import threading
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from .capture import take_shot
from .chat import fetch_catalog, stream_reply
from .clipboard import copy_reply, read_text
from .config import CONFIG_PATH, Config, load_config, resolve_api_key, save_config
from .conversation import Conversation
from .desktop import desktop_prefers_dark, watch_color_scheme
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
        self._capturing = False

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
        self.present()
        self.question_view.grab_focus()

    def restore_overlay(self) -> None:
        """Show the Overlay after a Capture, without refilling Context text.

        A Show refills Context from the clipboard; here the user has just
        chosen what the Context should be, so that would fight them.
        """
        self.present()
        self.question_view.grab_focus()

    def close_overlay(self) -> None:
        """Escape and the window's close button: Hide and Clear."""
        self.set_visible(False)
        self.clear()

    def clear(self) -> None:
        self.conversation.clear()
        self.set_shot(None)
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
        config, api_key = self.config, resolve_api_key(self.config)

        def work() -> None:
            try:
                catalog = fetch_catalog(config, api_key=api_key)
            except Exception:
                return
            GLib.idle_add(self.set_catalog, catalog)

        threading.Thread(target=work, daemon=True).start()

    def _shot_refusal(self) -> str | None:
        """Why this Shot cannot be sent to this Model, if it cannot.

        Silence when the catalog is unknown: guessing would block a Model the
        server may well be able to use.
        """
        if self.shot is None:
            return None
        info = self._catalog.get(self.config.model)
        if info is None or info.vision is not False:
            return None
        return (
            f"{self.config.model} cannot read images. Pick a vision model in "
            "settings, or discard the screenshot."
        )

    # ------------------------------------------------------------------- input

    def _on_window_key(self, _controller, keyval, _keycode, state) -> bool:
        wanted = Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK
        if keyval in (Gdk.KEY_S, Gdk.KEY_s) and state & wanted == wanted:
            self.capture()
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
        messages = build_messages(
            system=self.config.system_prompt,
            context=context,
            question=question,
            history=history,
            first_turn=first_turn,
            shot=self.shot,
        )
        # History keeps the text of the turn but not the image: a Shot travels
        # with its own message once, and is never re-sent (ADR-0006).
        self.conversation.add_user(
            user_text(context=context, question=question, first_turn=first_turn),
            now=time.monotonic(),
        )

        self._begin_turn(question)
        api_key = resolve_api_key(self.config)
        threading.Thread(
            target=self._worker, args=(messages, api_key, self._turn_id), daemon=True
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
        self.status.set_text(f"Asking {self.config.model_id}…")

        prefix = SEPARATOR if _text(self.reply_view) else ""
        self._append(f"{prefix}› {question}\n\n")

    def _worker(
        self, messages: list[dict[str, str]], api_key: str, turn: int
    ) -> None:
        try:
            reply = stream_reply(
                self.config,
                messages,
                api_key=api_key,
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
    """The gear button's window, editing the one Preset.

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
        self._loading = True

        self.add(self._backend_page())
        self.add(self._appearance_page())
        self._loading = False
        self.refresh_models()

    # ------------------------------------------------------------------ pages

    def _backend_page(self) -> Adw.PreferencesPage:
        config = self.overlay.config
        page = Adw.PreferencesPage(title="Model", icon_name="network-server-symbolic")

        group = Adw.PreferencesGroup(title="Model")
        self.model_row = Adw.ComboRow(
            title="Model", model=Gtk.StringList.new([config.model])
        )
        self.model_row.connect("notify::selected", self._on_model_selected)
        group.add(self.model_row)

        self.quant_row = Adw.ComboRow(
            title="Quantization", model=Gtk.StringList.new([config.quant or "—"])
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

        server = Adw.PreferencesGroup(
            title="Server",
            description="Committed when you leave the field or press Enter.",
        )
        self.base_url_row = Adw.EntryRow(title="Base URL", text=config.base_url)
        self._commit_on_focus_out(self.base_url_row, self._on_server_changed)
        server.add(self.base_url_row)

        self.api_key_row = Adw.PasswordEntryRow(title="API token", text=config.api_key)
        self._commit_on_focus_out(self.api_key_row, self._on_server_changed)
        server.add(self.api_key_row)
        page.add(server)

        request = Adw.PreferencesGroup(title="Request")
        # An EntryRow would swallow Enter as "commit", so a multi-line system
        # prompt could never be written or repaired again.
        self.system_prompt = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR)
        _set_text(self.system_prompt, config.system_prompt)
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
        self.temperature_row.set_value(config.temperature)
        self.temperature_row.connect("notify::value", self._on_setting_changed)
        request.add(self.temperature_row)

        self.max_tokens_row = Adw.SpinRow.new_with_range(64, 32768, 64)
        self.max_tokens_row.set_title("Max tokens")
        self.max_tokens_row.set_value(config.max_tokens)
        self.max_tokens_row.connect("notify::value", self._on_setting_changed)
        request.add(self.max_tokens_row)

        self.thinking_row = Adw.SwitchRow(
            title="Let the model think first",
            subtitle="Slower, and the reasoning is never shown or copied",
            active=config.thinking,
        )
        self.thinking_row.connect("notify::active", self._on_setting_changed)
        request.add(self.thinking_row)
        page.add(request)
        return page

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
            "1.00 is an ordinary opaque window. Light clamps at "
            f"{LIGHT_MIN_GLASS:.2f}."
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
        """Write the Preset and restyle the Overlay. There is no Save button."""
        self.overlay.config = self._collect(self.overlay.config)
        save_config(self.overlay.config, self.overlay.config_path)
        self.overlay.apply_appearance()
        # The saved server or model may differ from what the vision guard
        # knows, and a catalog that failed at startup has no other way back.
        self.overlay.refresh_catalog()

    def _collect(self, base: Config) -> Config:
        return Config(
            base_url=self.base_url_row.get_text().strip(),
            api_key=self.api_key_row.get_text().strip(),
            model=self._selected_model(),
            quant=self._selected_quant(),
            temperature=self.temperature_row.get_value(),
            max_tokens=int(self.max_tokens_row.get_value()),
            timeout=base.timeout,
            thinking=self.thinking_row.get_active(),
            idle_timeout=base.idle_timeout,
            system_prompt=_text(self.system_prompt),
            scheme=SCHEME_ORDER[self.scheme_row.get_selected()],
            glass=self.glass_row.get_value(),
            ui_font_size=int(self.ui_font_row.get_value()),
            text_font_size=int(self.text_font_row.get_value()),
        )

    # ------------------------------------------------------------------ models

    def refresh_models(self) -> None:
        self.capability_row.set_subtitle("Fetching models…")
        config = self._collect(self.overlay.config)
        api_key = resolve_api_key(config)

        def work() -> None:
            try:
                catalog = fetch_catalog(config, api_key=api_key)
            except Exception as error:
                GLib.idle_add(self.capability_row.set_subtitle, describe_error(error))
            else:
                GLib.idle_add(self._populate, catalog)

        threading.Thread(target=work, daemon=True).start()

    def _populate(self, catalog: dict[str, ModelInfo]) -> bool:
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
        self._loading = True
        self.model_row.set_model(Gtk.StringList.new(names))
        self.model_row.set_selected(names.index(current) if current in names else 0)
        self._sync_quants()
        self._loading = False
        if current in names:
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
        return item.get_string() if item else self.overlay.config.model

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
        info = self._catalog.get(self._selected_model())
        quants = info.quants if info else None
        if quants is None:
            quants = [self.overlay.config.quant] if self.overlay.config.quant else []
        self.quant_row.set_model(Gtk.StringList.new(quants or ["—"]))
        self.quant_row.set_sensitive(bool(quants))
        if self.overlay.config.quant in quants:
            self.quant_row.set_selected(quants.index(self.overlay.config.quant))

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
        loaded = (
            "loaded"
            if info.is_loaded(self._selected_quant())
            else "not loaded — the first request waits for the server"
        )
        self.capability_row.set_subtitle(f"{vision} · {loaded}")
