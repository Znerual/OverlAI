"""The settings window: the Presets, and the settings they share.

It follows GNOME's convention and applies every change instantly, with no
Save or Cancel (ADR-0009). Text fields that trigger work commit on focus-out
or Enter rather than per keystroke, so a half-typed URL does not refetch the
model list on every character.
"""

import threading
from dataclasses import replace

from . import widgets as w
from .audioagent import MAX_PREROLL_SECONDS, probe
from .chat import fetch_catalog
from .config import Config, DeletedPreset, Preset, save_config
from .models import ModelInfo
from .rv import color, r, ui_call
from .stream import describe_error
from .theme import (
    GLASS_STYLES,
    LIGHT_MIN_GLASS,
    MAX_GLASS,
    MIN_GLASS,
    SCHEMES,
    TEXT_FONT_RANGE,
    UI_FONT_RANGE,
    Rendering,
    glass_style_index,
    scheme_index,
)

NO_QUANT = "—"
TOAST_SECONDS = 6.0


class Row:
    """A title, an optional subtitle, and the control on the right."""

    def __init__(self, title: str, control: w.Widget | None = None, subtitle: str = ""):
        self.box = w.Box.horizontal(12)
        text = w.Box.vertical(2)
        self.title = w.Label(title)
        text.add(self.title)
        self.subtitle = w.Label(subtitle, wrap=True)
        self.subtitle.set_visible(bool(subtitle))
        text.add(self.subtitle)
        self.box.add(text, fill=1.0, valign=r.R_VALIGN_CENTER)
        self.controls = w.Box.horizontal(6)
        if control is not None:
            self.controls.add(control, valign=r.R_VALIGN_CENTER)
        self.box.add(self.controls, valign=r.R_VALIGN_CENTER)

    def add_suffix(self, widget: w.Widget) -> None:
        self.controls.add(widget, valign=r.R_VALIGN_CENTER)

    def set_subtitle(self, text: str) -> None:
        self.subtitle.set_text(text)
        self.subtitle.set_visible(bool(text))


class SettingsWindow:
    def __init__(self, overlay):
        self.overlay = overlay
        self._catalog: dict[str, ModelInfo] = dict(overlay.catalog)
        self._committed: dict[int, str] = {}
        self._apply_timer = 0
        self._toast_timer = 0
        self._toast_undo = None
        # Bumped whenever the Preset being edited changes, so a model list
        # still arriving for the previous one is dropped instead of shown.
        self._fetch_id = 0
        self._loading = True
        self._titles: list[w.Label] = []
        self._subtitles: list[w.Label] = []
        self._groups: list[w.Panel] = []

        # Raven draws the title bar itself, as it does the Overlay's. A title
        # bar from the OS would come from libdecor on GNOME, and that means
        # GTK3 loaded into the Daemon for one window's frame (ADR-0012).
        self.window = r.Rwindow_create(
            "OverlAI Settings",
            600,
            760,
            r.R_WINDOW_HIDDEN | r.R_WINDOW_CUSTOM_HEADER,
        )
        r.Rwindow_set_min_size(self.window, 480, 480)
        root = w.Box.vertical(0)
        header = w.Widget(r.Rwidget_create(r.R_WIDGET_HEADER_BAR))
        r.Rheader_bar_set_title(header.id, "OverlAI Settings")
        root.add(header)
        tabs = w.Tabs()
        tabs.add_tab("Model", self._page(self._backend_groups()))
        tabs.add_tab("Listening", self._page(self._audio_groups()))
        tabs.add_tab("Appearance", self._page(self._appearance_groups()))
        root.add(tabs, fill=1.0)
        root.add(self._toast_bar(), padding=(12, 0, 12, 12))
        r.Rwindow_set_content(self.window, root.id)
        w.connect(
            "close",
            "RWindowCloseCallback",
            r.Rwindow_set_close_callback,
            self.window,
            self._on_close,
            returns=True,
        )
        self._loading = False
        self.refresh_models()
        self.refresh_audio()

    def present(self) -> None:
        r.Rwindow_show(self.window)

    def _on_close(self) -> bool:
        # Whatever is still waiting on its debounce belongs to this window.
        self._flush()
        w.cancel(self._toast_timer)
        self.overlay.settings_closed()
        return True

    # ------------------------------------------------------------------ layout

    def _page(self, groups: list[w.Widget]) -> w.Widget:
        column = w.Box.vertical(22)
        for group in groups:
            column.add(group)
        scroll = w.Scroll(column)
        r.Rslot_set_padding(column.id, 18, 18, 18, 18)
        return scroll

    def _group(self, title: str, rows: list, description: str = "") -> w.Widget:
        group = w.Box.vertical(6)
        heading = w.Label(title)
        self._titles.append(heading)
        group.add(heading)
        if description:
            hint = w.Label(description, wrap=True)
            self._subtitles.append(hint)
            group.add(hint)
        list_box = w.Box.vertical(10)
        for row in rows:
            widget = row.box if isinstance(row, Row) else row
            list_box.add(widget)
            if isinstance(row, Row):
                self._subtitles.append(row.subtitle)
        card = w.Panel(list_box, padding=(14, 10, 14, 10))
        self._groups.append(card)
        group.add(card)
        return group

    def _toast_bar(self) -> w.Widget:
        row = w.Box.horizontal(8)
        self.toast_label = w.Label("", wrap=True)
        row.add(self.toast_label, fill=1.0, valign=r.R_VALIGN_CENTER)
        self.toast_button = w.Button("Undo", self._on_toast_button)
        row.add(self.toast_button, valign=r.R_VALIGN_CENTER)
        self.toast = w.Panel(row, padding=(14, 6, 8, 6))
        self.toast.set_visible(False)
        return self.toast

    def apply_appearance(self, look: Rendering) -> None:
        colours = look.colours
        for label in self._titles:
            label.set_text_colour(color(colours["label"]))
        for label in self._subtitles:
            label.set_text_colour(color(colours["muted"]))
        for card in self._groups:
            card.set_radius(12)

    # ------------------------------------------------------------------- pages

    def _backend_groups(self) -> list[w.Widget]:
        preset = self.overlay.config.preset

        self.preset_combo = w.Combo()
        self.preset_combo.on_change(self._on_preset_selected)
        self.preset_row = Row("Preset", self.preset_combo)
        add = w.Button("New", self._add_preset)
        add.set_tooltip_text("Copy this Preset into a new one")
        self.preset_row.add_suffix(add)
        self.delete_button = w.Button("Delete", self._delete_preset)
        self.delete_button.set_tooltip_text("Delete this Preset")
        self.preset_row.add_suffix(self.delete_button)

        self.name_entry = w.Entry(preset.name)
        self.name_entry.set_min_size(260, 0)
        self._commit_on_focus_out(self.name_entry, self._on_name_changed)
        self._show_preset_names()
        presets = self._group(
            "Preset",
            [self.preset_row, Row("Name", self.name_entry)],
            "Everything below belongs to the selected Preset.",
        )

        self.base_url_entry = w.Entry(preset.base_url)
        self.base_url_entry.set_min_size(300, 0)
        self._commit_on_focus_out(self.base_url_entry, self._on_server_changed)
        self.api_key_entry = w.Entry(preset.api_key, password=True)
        self.api_key_entry.set_min_size(300, 0)
        self._commit_on_focus_out(self.api_key_entry, self._on_server_changed)
        server = self._group(
            "Server",
            [
                Row("Base URL", self.base_url_entry),
                Row("API token", self.api_key_entry),
            ],
            "Committed when you leave the field or press Enter.",
        )

        self.model_combo = w.Combo([preset.model])
        self.model_combo.set_selected(0)
        self.model_combo.on_change(self._on_model_selected)
        self.quant_combo = w.Combo([preset.quant or NO_QUANT])
        self.quant_combo.set_selected(0)
        self.quant_combo.on_change(self._on_setting_changed)
        self.capability_row = Row("Capability", subtitle="…")
        refresh = w.Button("Refresh", self.refresh_models)
        refresh.set_tooltip_text("Re-fetch the model list from the server")
        self.capability_row.add_suffix(refresh)
        model = self._group(
            "Model",
            [
                Row("Model", self.model_combo),
                Row("Quantization", self.quant_combo),
                self.capability_row,
            ],
        )

        # A one-line entry would swallow Enter as "commit", so a multi-line
        # system prompt could never be written or repaired again.
        self.system_prompt = w.Editor()
        self.system_prompt.set_text(preset.system_prompt)
        self.system_prompt.set_min_size(0, 120)
        self.system_prompt.on_focus_out(self._on_setting_changed)
        prompt = w.Expander("System prompt", self.system_prompt)

        self.temperature_spin = w.Spin(0.0, 2.0, 0.05, decimals=2)
        self.temperature_spin.set_value(preset.temperature)
        self.temperature_spin.on_change(self._on_setting_changed)
        self.max_tokens_spin = w.Spin(64, 32768, 64)
        self.max_tokens_spin.set_value(preset.max_tokens)
        self.max_tokens_spin.on_change(self._on_setting_changed)
        self.thinking_switch = w.Switch(preset.thinking)
        self.thinking_switch.on_change(self._on_setting_changed)
        request = self._group(
            "Request",
            [
                prompt,
                Row("Temperature", self.temperature_spin),
                Row("Max tokens", self.max_tokens_spin),
                Row(
                    "Let the model think first",
                    self.thinking_switch,
                    "Slower, and the reasoning is never shown or copied",
                ),
            ],
        )
        return [presets, server, model, request]

    def _audio_groups(self) -> list[w.Widget]:
        config = self.overlay.config
        self.listen_switch = w.Switch(config.listen_enabled)
        self.listen_switch.on_change(self._on_audio_changed)
        self.audio_endpoint_entry = w.Entry(config.audio_endpoint)
        self.audio_endpoint_entry.set_min_size(260, 0)
        self._commit_on_focus_out(self.audio_endpoint_entry, self._on_audio_changed)
        self.audio_status_row = Row("Status", subtitle="…")
        check = w.Button("Check", self.refresh_audio)
        check.set_tooltip_text("Check whether AudioAgent is listening")
        self.audio_status_row.add_suffix(check)
        agent = self._group(
            "AudioAgent",
            [
                Row(
                    "Offer transcripts as Context",
                    self.listen_switch,
                    "Hides the microphone button when off",
                ),
                Row("Endpoint", self.audio_endpoint_entry),
                self.audio_status_row,
            ],
            "Transcripts come from AudioAgent, which must be running on this "
            "machine — it can only hear what this machine hears.",
        )

        self.preroll_spin = w.Spin(0, MAX_PREROLL_SECONDS, 5)
        self.preroll_spin.set_value(config.preroll_seconds)
        self.preroll_spin.on_change(self._on_setting_changed)
        listen = self._group(
            "A Listen",
            [Row("History to include", self.preroll_spin, "Seconds")],
            "History is audio AudioAgent had already buffered, so a transcript "
            "can start before you asked for one.",
        )
        return [agent, listen]

    def _appearance_groups(self) -> list[w.Widget]:
        config = self.overlay.config
        self.scheme_combo = w.Combo(["Follow the system", "Dark", "Light"])
        self.scheme_combo.set_selected(scheme_index(config.scheme))
        self.scheme_combo.on_change(self._on_setting_changed)
        self.glass_style_combo = w.Combo(
            [style.label for style in GLASS_STYLES.values()]
        )
        self.glass_style_combo.set_selected(glass_style_index(config.glass_style))
        self.glass_style_combo.on_change(self._on_setting_changed)
        self.glass_spin = w.Spin(MIN_GLASS, MAX_GLASS, 0.05, decimals=2)
        self.glass_spin.set_value(config.glass)
        self.glass_spin.on_change(self._on_setting_changed)
        appearance = self._group(
            "Appearance",
            [
                Row("Colour scheme", self.scheme_combo),
                Row(
                    "Glass style",
                    self.glass_style_combo,
                    "What the Panels are made of. None blur the desktop: "
                    "GNOME offers no blur to applications.",
                ),
                Row(
                    "Glass",
                    self.glass_spin,
                    f"1.00 is an ordinary opaque window. Light clamps at "
                    f"{LIGHT_MIN_GLASS:.2f}.",
                ),
            ],
        )

        self.ui_font_spin = w.Spin(*UI_FONT_RANGE, 1)
        self.ui_font_spin.set_value(config.ui_font_size)
        self.ui_font_spin.on_change(self._on_setting_changed)
        self.text_font_spin = w.Spin(*TEXT_FONT_RANGE, 1)
        self.text_font_spin.set_value(config.text_font_size)
        self.text_font_spin.on_change(self._on_setting_changed)
        sizes = self._group(
            "Text size",
            [
                Row("Interface", self.ui_font_spin, "Labels, buttons and headings"),
                Row("Text", self.text_font_spin, "Context, Question and Reply"),
            ],
        )
        return [appearance, sizes]

    def _commit_on_focus_out(self, entry: w.Entry, handler) -> None:
        """Commit an entry on focus-out or Enter, and only if it changed.

        Focus-out fires for tabbing to the next field and again while the
        window is being torn down, so committing unconditionally would refetch
        models nobody asked for.
        """
        self._committed[entry.id] = entry.get_text()

        def commit() -> None:
            text = entry.get_text()
            if text == self._committed.get(entry.id):
                return
            self._committed[entry.id] = text
            handler()

        entry.on_commit(commit)
        entry.on_focus_out(commit)

    # ---------------------------------------------------------------- applying

    def _on_setting_changed(self) -> None:
        if self._loading:
            return
        # Holding a spin button auto-repeats; without this each step would
        # rewrite config.toml and restyle every window.
        w.cancel(self._apply_timer)
        self._apply_timer = w.after(0.2, self._apply_now)

    def _apply_now(self) -> None:
        self._apply_timer = 0
        self.apply()

    def _on_server_changed(self) -> None:
        if self._loading:
            return
        self.apply()
        self.refresh_models()

    def apply(self) -> None:
        """Write every Preset and restyle the Overlay. There is no Save button."""
        overlay = self.overlay
        overlay.config = self._collect(overlay.config)
        save_config(overlay.config, overlay.config_path)
        overlay.apply_appearance()
        # The saved server or model may differ from what the vision guard
        # knows, and a catalog that failed at startup has no other way back.
        overlay.refresh_catalog()

    def _collect(self, base: Config) -> Config:
        edited = self._edited_preset(base.preset)
        styles = list(GLASS_STYLES)
        style_index = self.glass_style_combo.get_selected()
        return replace(
            base,
            presets=[
                edited if preset is base.preset else preset for preset in base.presets
            ],
            audio_endpoint=self.audio_endpoint_entry.get_text().strip(),
            preroll_seconds=self.preroll_spin.get_value(),
            listen_enabled=self.listen_switch.get_active(),
            scheme=SCHEMES[max(0, self.scheme_combo.get_selected())],
            glass=self.glass_spin.get_value(),
            glass_style=(
                styles[style_index]
                if 0 <= style_index < len(styles)
                else base.glass_style
            ),
            ui_font_size=int(self.ui_font_spin.get_value()),
            text_font_size=int(self.text_font_spin.get_value()),
        )

    def _edited_preset(self, base: Preset) -> Preset:
        """The selected Preset as this window's fields currently describe it."""
        return replace(
            base,
            base_url=self.base_url_entry.get_text().strip(),
            api_key=self.api_key_entry.get_text().strip(),
            model=self._selected_model(),
            quant=self._selected_quant(),
            temperature=self.temperature_spin.get_value(),
            max_tokens=int(self.max_tokens_spin.get_value()),
            thinking=self.thinking_switch.get_active(),
            system_prompt=self.system_prompt.get_text(),
        )

    # ----------------------------------------------------------------- presets

    def _show_preset_names(self) -> None:
        """Refill the dropdown, keeping the selected Preset selected."""
        config = self.overlay.config
        names = [preset.name for preset in config.presets]
        was_loading = self._loading
        self._loading = True
        if self.preset_combo.items() != names:
            self.preset_combo.set_items(names)
        index = names.index(config.preset.name)
        if self.preset_combo.get_selected() != index:
            self.preset_combo.set_selected(index)
        self._loading = was_loading
        # There must always be a Preset to ask.
        self.delete_button.set_sensitive(len(names) > 1)

    def _flush(self) -> None:
        """Write a pending edit now, before the Preset it belongs to changes.

        Only a pending one: applying regardless would save whatever the Model
        row merely displays, such as a stand-in for a Model the server lost.
        """
        if self._apply_timer:
            w.cancel(self._apply_timer)
            self._apply_timer = 0
            self.apply()

    def _on_preset_selected(self) -> None:
        if self._loading:
            return
        name = self.preset_combo.selected_text()
        if name is None:
            return
        self._flush()
        self.overlay.config.select_preset(name)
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
        content = w.Box.vertical(10)
        content.add(w.Label(f"Delete {name}?"))
        content.add(
            w.Label("Its server, token, model and system prompt go with it.", wrap=True)
        )
        buttons = w.Box.horizontal(8)
        cancel = w.Button("Cancel", lambda: w.close_dialog(content, 0))
        buttons.add(cancel, fill=1.0, halign=r.R_HALIGN_RIGHT)
        delete = w.Button("Delete", lambda: w.close_dialog(content, 1))
        delete.set_style(r.R_BUTTON_PRIMARY)
        delete.set_colour(r.R_COLOR_ACCENT, color("#c01c28"))
        buttons.add(delete)
        content.add(buttons)
        content.set_min_size(340, 0)

        def answered(result: int) -> None:
            if result == 1:
                self._confirm_delete()

        w.open_dialog(self.window, content, answered)
        # Cancel is the default: Enter on a reflex must not delete.
        cancel.grab_focus()

    def _confirm_delete(self) -> None:
        try:
            deleted = self.overlay.config.delete_preset()
        except ValueError as error:
            self.show_toast(str(error))
            return
        self._switched()
        self.show_toast(
            f"Deleted {deleted.preset.name}", undo=lambda: self._undo_delete(deleted)
        )

    def _undo_delete(self, deleted: DeletedPreset) -> None:
        self._flush()
        self.overlay.config.restore_preset(deleted)
        self._switched()

    def _on_name_changed(self) -> None:
        try:
            self.overlay.config.rename_preset(self.name_entry.get_text())
        except ValueError as error:
            self.show_toast(str(error))
        # Shown either way: a refused name reverts, an accepted one is trimmed.
        self._load_text(self.name_entry, self.overlay.config.preset.name)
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
        self._load_text(self.name_entry, preset.name)
        self._load_text(self.base_url_entry, preset.base_url)
        self._load_text(self.api_key_entry, preset.api_key)
        # The Model list is the previous Backend's until the refetch lands.
        self._catalog = {}
        self.model_combo.set_items([preset.model])
        self.model_combo.set_selected(0)
        self._sync_quants()
        self.system_prompt.set_text(preset.system_prompt)
        self.temperature_spin.set_value(preset.temperature)
        self.max_tokens_spin.set_value(preset.max_tokens)
        self.thinking_switch.set_active(preset.thinking)
        self._loading = False

    def _load_text(self, entry: w.Entry, text: str) -> None:
        # Recorded as committed, so leaving the field does not write it back.
        self._committed[entry.id] = text
        entry.set_text(text)

    # ------------------------------------------------------------------- toast

    def show_toast(self, message: str, *, undo=None) -> None:
        self.toast_label.set_text(message)
        self._toast_undo = undo
        self.toast_button.set_visible(undo is not None)
        self.toast.set_visible(True)
        w.cancel(self._toast_timer)
        self._toast_timer = w.after(TOAST_SECONDS, self._hide_toast)

    def _hide_toast(self) -> None:
        self._toast_timer = 0
        self._toast_undo = None
        self.toast.set_visible(False)

    def _on_toast_button(self) -> None:
        undo = self._toast_undo
        w.cancel(self._toast_timer)
        self._hide_toast()
        if undo is not None:
            undo()

    # ------------------------------------------------------------------ models

    def refresh_audio(self) -> None:
        self.audio_status_row.set_subtitle("Checking…")
        endpoint = self.audio_endpoint_entry.get_text().strip()

        def work() -> None:
            ui_call(self._show_audio_status, probe(endpoint))

        threading.Thread(target=work, daemon=True).start()

    def _show_audio_status(self, status) -> None:
        if self.overlay.settings is not self:
            return
        if status.available:
            self.audio_status_row.set_subtitle(
                f"Listening, {status.preroll_hint}"
                + ("" if status.models_loaded else ", models load on demand")
            )
        else:
            self.audio_status_row.set_subtitle(status.reason)

    def _on_audio_changed(self) -> None:
        if self._loading:
            return
        # apply() before refreshing: _on_setting_changed only *schedules* the
        # write, so both refreshes would otherwise read the previous endpoint
        # and the previous switch position.
        self.apply()
        self.refresh_audio()
        self.overlay.refresh_audio_status()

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
                ui_call(self._fetch_failed, describe_error(error), fetch_id)
            else:
                ui_call(self._populate, catalog, fetch_id)

        threading.Thread(target=work, daemon=True).start()

    def _fetch_failed(self, message: str, fetch_id: int) -> None:
        if fetch_id == self._fetch_id and self.overlay.settings is self:
            self.capability_row.set_subtitle(message)

    def _populate(self, catalog: dict[str, ModelInfo], fetch_id: int) -> None:
        if fetch_id != self._fetch_id or self.overlay.settings is not self:
            return
        # Deliberately not pushed to the Overlay: this fetch used the window's
        # own fields, which may name a different server. apply() refreshes it.
        self._catalog = catalog
        names = list(catalog)
        if not names:
            self.capability_row.set_subtitle(
                "No usable chat models loaded; keeping the current one."
            )
            return

        current = self._selected_model()
        saved_quant = self.overlay.config.preset.quant
        self._loading = True
        self.model_combo.set_items(names)
        self.model_combo.set_selected(names.index(current) if current in names else 0)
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

    def _selected_model(self) -> str:
        return self.model_combo.selected_text() or self.overlay.config.preset.model

    def _selected_quant(self) -> str:
        if not self.quant_combo.get_sensitive():
            return ""
        value = self.quant_combo.selected_text() or ""
        return "" if value == NO_QUANT else value

    def _on_model_selected(self) -> None:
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
        self.quant_combo.set_items(quants or [NO_QUANT])
        self.quant_combo.set_sensitive(bool(quants))
        self.quant_combo.set_selected(quants.index(saved) if saved in quants else 0)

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
