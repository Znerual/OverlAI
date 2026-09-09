"""The Overlay window and its settings dialog."""

import threading
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from .chat import fetch_models, stream_reply
from .clipboard import copy_reply, read_text
from .config import CONFIG_PATH, Config, load_config, resolve_api_key, save_config
from .conversation import Conversation
from .prompt import build_messages
from .stream import describe_error

SEPARATOR = "\n\n────────\n\n"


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


def _field(label: str, child: Gtk.Widget) -> Gtk.Box:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    heading = Gtk.Label(label=label, xalign=0)
    heading.add_css_class("dim-label")
    box.append(heading)
    box.append(child)
    return box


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
        self._scroll_queued = False

        self.set_default_size(800, 600)
        self._build()
        self._install_font_provider()
        self.apply_font()

        self.connect("close-request", self._on_close_request)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_window_key)
        self.add_controller(keys)

    # ---------------------------------------------------------------- building

    def _build(self) -> None:
        header = Gtk.HeaderBar()
        gear = Gtk.Button(icon_name="emblem-system-symbolic")
        gear.set_tooltip_text("Settings")
        gear.connect("clicked", lambda _button: SettingsDialog(self).present())
        header.pack_end(gear)
        self.set_titlebar(header)

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        body.set_margin_top(10)
        body.set_margin_bottom(10)
        body.set_margin_start(10)
        body.set_margin_end(10)

        self.context_view = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self.context_view.add_css_class("overlai-text")
        body.append(_field("Context", _scrolled(self.context_view, min_height=110)))

        self.question_view = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self.question_view.add_css_class("overlai-text")
        question_keys = Gtk.EventControllerKey()
        question_keys.connect("key-pressed", self._on_question_key)
        self.question_view.add_controller(question_keys)
        body.append(
            _field(
                "Question — Enter to send, Shift+Enter for a newline",
                _scrolled(self.question_view, min_height=70),
            )
        )

        self.reply_view = Gtk.TextView(
            editable=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR
        )
        self.reply_view.add_css_class("overlai-text")
        self.reply_scroll = _scrolled(self.reply_view, expand=True)
        body.append(_field("Reply", self.reply_scroll))

        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.status = Gtk.Label(xalign=0, hexpand=True, wrap=True, selectable=True)
        self.status.add_css_class("dim-label")
        footer.append(self.status)
        self.copy_button = Gtk.Button(label="Copy")
        self.copy_button.set_sensitive(False)
        self.copy_button.connect("clicked", lambda _button: self.copy_last_reply())
        footer.append(self.copy_button)
        body.append(footer)

        self.set_child(body)

    def _install_font_provider(self) -> None:
        self._css = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(),
            self._css,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )

    def apply_font(self) -> None:
        css = f".overlai-text {{ font-size: {self.config.font_size}pt; }}"
        if hasattr(self._css, "load_from_string"):
            self._css.load_from_string(css)
        else:  # pragma: no cover - older GTK
            self._css.load_from_data(css.encode("utf-8"), -1)

    # --------------------------------------------------------------- lifecycle

    def toggle(self) -> None:
        """The Hotkey's only action: Show if hidden, Hide if visible."""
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

    def close_overlay(self) -> None:
        """Escape and the window's close button: Hide and Clear."""
        self.set_visible(False)
        self.clear()

    def clear(self) -> None:
        self.conversation.clear()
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

    # ------------------------------------------------------------------- input

    def _on_window_key(self, _controller, keyval, _keycode, _state) -> bool:
        if keyval != Gdk.KEY_Escape:
            return False
        if self._streaming:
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

        context = _text(self.context_view) if self.conversation.is_first_turn else ""
        messages = build_messages(
            system=self.config.system_prompt,
            context=context,
            question=question,
            history=list(self.conversation.messages),
        )
        self.conversation.add_user(messages[-1]["content"], now=time.monotonic())

        self._begin_turn(question)
        api_key = resolve_api_key(self.config)
        threading.Thread(
            target=self._worker, args=(messages, api_key), daemon=True
        ).start()

    def _begin_turn(self, question: str) -> None:
        self._streaming = True
        self._cancelled = False
        self._pending_question = question
        _set_text(self.question_view, "")
        self.copy_button.set_sensitive(False)
        self.status.set_text(f"Asking {self.config.model_id}…")

        prefix = SEPARATOR if _text(self.reply_view) else ""
        self._append(f"{prefix}› {question}\n\n")

    def _worker(self, messages: list[dict[str, str]], api_key: str) -> None:
        try:
            reply = stream_reply(
                self.config,
                messages,
                api_key=api_key,
                on_delta=lambda text: GLib.idle_add(self._append, text),
                should_cancel=lambda: self._cancelled,
            )
        except Exception as error:  # noqa: BLE001 - every failure is reportable
            GLib.idle_add(self._fail, describe_error(error))
        else:
            GLib.idle_add(self._finish, reply)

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

    def _finish(self, reply: str) -> bool:
        self._streaming = False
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

    def _fail(self, message: str) -> bool:
        self._streaming = False
        # The failed turn was never answered: drop it, or the next request
        # sends two consecutive user messages and carries the orphan forever.
        self.conversation.discard_last_user()
        self.conversation.touch(now=time.monotonic())
        if not _text(self.question_view).strip():
            _set_text(self.question_view, self._pending_question)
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


class SettingsDialog(Gtk.Window):
    """The gear button's panel. Editing the one Preset."""

    def __init__(self, overlay: Overlay):
        super().__init__(title="OverlAI Settings", transient_for=overlay, modal=True)
        self.overlay = overlay
        config = overlay.config
        self._models: dict[str, list[str]] = {config.model: [config.quant]}
        self.set_default_size(520, -1)

        grid = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for margin in ("top", "bottom", "start", "end"):
            getattr(grid, f"set_margin_{margin}")(14)

        self.model_drop = Gtk.DropDown.new_from_strings([config.model])
        self.quant_drop = Gtk.DropDown.new_from_strings([config.quant or "—"])
        self.model_drop.connect("notify::selected", self._on_model_selected)
        refresh = Gtk.Button(icon_name="view-refresh-symbolic")
        refresh.set_tooltip_text("Re-fetch the model list from the server")
        refresh.connect("clicked", lambda _button: self.refresh_models())

        picker = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.model_drop.set_hexpand(True)
        picker.append(self.model_drop)
        picker.append(self.quant_drop)
        picker.append(refresh)
        grid.append(_field("Model and quantization", picker))

        self.base_url = Gtk.Entry(text=config.base_url)
        grid.append(_field("Base URL", self.base_url))

        self.api_key = Gtk.Entry(
            text=config.api_key,
            visibility=False,
            placeholder_text="empty: falls back to $LM_STUDIO_API_KEY",
        )
        grid.append(_field("API token", self.api_key))

        self.system_prompt = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR)
        _set_text(self.system_prompt, config.system_prompt)
        grid.append(
            _field("System prompt", _scrolled(self.system_prompt, min_height=70))
        )

        self.temperature = Gtk.SpinButton.new_with_range(0.0, 2.0, 0.05)
        self.temperature.set_value(config.temperature)
        self.max_tokens = Gtk.SpinButton.new_with_range(64, 32768, 64)
        self.max_tokens.set_value(config.max_tokens)
        sampling = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        sampling.append(_field("Temperature", self.temperature))
        sampling.append(_field("Max tokens", self.max_tokens))
        grid.append(sampling)

        self.thinking = Gtk.Switch(active=config.thinking, halign=Gtk.Align.START)
        grid.append(
            _field("Let the model think before answering (slower)", self.thinking)
        )

        self.font_size = Gtk.Scale.new_with_range(
            Gtk.Orientation.HORIZONTAL, 8, 24, 1
        )
        self.font_size.set_value(config.font_size)
        self.font_size.set_draw_value(True)
        grid.append(_field("Font size", self.font_size))

        self.status = Gtk.Label(xalign=0, wrap=True)
        self.status.add_css_class("dim-label")
        grid.append(self.status)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        buttons.set_halign(Gtk.Align.END)
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda _button: self.close())
        save = Gtk.Button(label="Save")
        save.add_css_class("suggested-action")
        save.connect("clicked", lambda _button: self.save())
        buttons.append(cancel)
        buttons.append(save)
        grid.append(buttons)

        self.set_child(grid)
        self.refresh_models()

    # ------------------------------------------------------------------ models

    def refresh_models(self) -> None:
        self.status.set_text("Fetching models…")
        config = self._collect(self.overlay.config)
        api_key = resolve_api_key(config)

        def work() -> None:
            try:
                grouped = fetch_models(config, api_key=api_key)
            except Exception as error:  # noqa: BLE001
                GLib.idle_add(self.status.set_text, describe_error(error))
            else:
                GLib.idle_add(self._populate, grouped)

        threading.Thread(target=work, daemon=True).start()

    def _populate(self, grouped: dict[str, list[str]]) -> bool:
        self._models = grouped
        current = self.overlai_model()
        names = list(grouped)
        if not names:
            self.status.set_text(
                "The server has no usable chat models loaded "
                "(embedding models cannot answer). Keeping the current one."
            )
            return False
        self.model_drop.set_model(Gtk.StringList.new(names))
        if current in names:
            self.model_drop.set_selected(names.index(current))
            self.status.set_text(f"{len(names)} models available.")
        elif names:
            self.model_drop.set_selected(0)
            self.status.set_text(
                f"'{current}' is no longer on the server; showing {names[0]}."
            )
        self._sync_quants()
        return False

    def overlai_model(self) -> str:
        model = self.model_drop.get_selected_item()
        return model.get_string() if model else self.overlay.config.model

    def _on_model_selected(self, *_args) -> None:
        self._sync_quants()

    def _sync_quants(self) -> None:
        # An unknown model means we never got a list for it; keep the saved
        # quant rather than silently saving a bare base-model id.
        quants = self._models.get(self.overlai_model())
        if quants is None:
            quants = [self.overlay.config.quant] if self.overlay.config.quant else []
        self.quant_drop.set_model(Gtk.StringList.new(quants or ["—"]))
        self.quant_drop.set_sensitive(bool(quants))
        if self.overlay.config.quant in quants:
            self.quant_drop.set_selected(quants.index(self.overlay.config.quant))

    def _selected_quant(self) -> str:
        if not self.quant_drop.get_sensitive():
            return ""
        item = self.quant_drop.get_selected_item()
        value = item.get_string() if item else ""
        return "" if value == "—" else value

    # ------------------------------------------------------------------ saving

    def _collect(self, base: Config) -> Config:
        return Config(
            base_url=self.base_url.get_text().strip(),
            api_key=self.api_key.get_text().strip(),
            model=self.overlai_model(),
            quant=self._selected_quant(),
            temperature=self.temperature.get_value(),
            max_tokens=int(self.max_tokens.get_value()),
            timeout=base.timeout,
            thinking=self.thinking.get_active(),
            font_size=int(self.font_size.get_value()),
            idle_timeout=base.idle_timeout,
            system_prompt=_text(self.system_prompt),
        )

    def save(self) -> None:
        self.overlay.config = self._collect(self.overlay.config)
        save_config(self.overlay.config, self.overlay.config_path)
        self.overlay.apply_font()
        self.close()
