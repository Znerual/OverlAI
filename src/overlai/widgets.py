"""Small Python objects over Raven's widget ids.

Raven's API is flat C: an id per widget and a function per property. These
wrappers give ui.py and settings.py the handful of shapes they use, with the
methods named the way the rest of OverlAI already thinks (get_text,
set_visible, set_sensitive...).

Callbacks go through one C function per callback type, routed by widget id.
The binding keeps every Python callable it is handed alive forever, so a
fresh closure per transcript row or per dialog would otherwise only grow.
"""

from collections.abc import Callable

from .rv import r

# ------------------------------------------------------------------- routing

_handlers: dict[tuple[str, int], Callable] = {}
_routers: dict[str, object] = {}


def _route(kind: str, ctype_name: str, *, returns: bool = False):
    """The one C callback for ``kind``, created on first use."""
    router = _routers.get(kind)
    if router is not None:
        return router

    def dispatch(wid, *args):
        handler = _handlers.get((kind, wid))
        if handler is None:
            return 0 if returns else None
        result = handler(*args[:-1])  # every Raven callback ends in user_data
        return int(bool(result)) if returns else None

    ctype = getattr(r, ctype_name)
    adapt = getattr(r, f"_adapt_{ctype_name}")
    router = ctype(adapt(dispatch))
    _routers[kind] = router
    return router


def connect(kind: str, ctype_name: str, setter, wid: int, handler, *, returns=False):
    _handlers[(kind, wid)] = handler
    setter(wid, _route(kind, ctype_name, returns=returns))


def _forget(wid: int, _user_data=None) -> None:
    for key in [key for key in _handlers if key[1] == wid]:
        del _handlers[key]


_DESTROYED = None


def _watch_destroy(wid: int) -> None:
    global _DESTROYED
    if _DESTROYED is None:
        _DESTROYED = r.RWidgetDestroyCallback(r._adapt_RWidgetDestroyCallback(_forget))
    r.Rwidget_set_destroy_callback(wid, _DESTROYED)


def after(seconds: float, function: Callable) -> int:
    """Run ``function`` once on the UI thread after ``seconds``. Returns the timer."""
    holder: dict[str, int] = {}

    def fire() -> None:
        _handlers.pop(("timer", holder["id"]), None)
        function()

    router = _route("timer", "RTimerCallback")
    timer = r.Rtimer_create(seconds, 0, router)
    holder["id"] = timer
    _handlers[("timer", timer)] = fire
    return timer


def cancel(timer: int) -> None:
    if timer and r.Rtimer_is_valid(timer):
        r.Rtimer_destroy(timer)
    _handlers.pop(("timer", timer), None)


# ------------------------------------------------------------------ widgets


class Widget:
    def __init__(self, wid: int):
        self.id = wid
        _watch_destroy(wid)

    def add(
        self,
        child: "Widget",
        *,
        fill: float | None = None,
        halign=None,
        valign=None,
        padding: tuple[float, float, float, float] | None = None,
    ) -> "Widget":
        r.Rwidget_add_child(self.id, child.id)
        if fill is not None:
            r.Rslot_set_fill(child.id, fill)
        else:
            r.Rslot_set_auto(child.id)
        if halign is not None:
            r.Rslot_set_halign(child.id, halign)
        if valign is not None:
            r.Rslot_set_valign(child.id, valign)
        if padding is not None:
            r.Rslot_set_padding(child.id, *padding)
        return child

    def clear(self) -> None:
        r.Rwidget_clear_children(self.id)

    def set_visible(self, visible: bool) -> None:
        r.Rwidget_set_visibility(self.id, r.R_VISIBLE if visible else r.R_COLLAPSED)

    def get_visible(self) -> bool:
        return r.Rwidget_get_visibility(self.id) == r.R_VISIBLE

    def set_sensitive(self, sensitive: bool) -> None:
        r.Rwidget_set_enabled(self.id, int(sensitive))

    def get_sensitive(self) -> bool:
        return bool(r.Rwidget_is_enabled(self.id))

    def set_tooltip_text(self, text: str) -> None:
        r.Rwidget_set_tooltip(self.id, text)

    def get_tooltip_text(self) -> str:
        return r.Rwidget_get_tooltip(self.id) or ""

    def set_size(self, width: float, height: float) -> None:
        """A fixed size; -1 leaves that axis to the layout."""
        r.Rwidget_set_size(self.id, width, height)

    def set_min_size(self, width: float, height: float) -> None:
        r.Rwidget_set_min_size(self.id, width, height)

    def set_colour(self, role, rgba: tuple[float, float, float, float]) -> None:
        r.Rwidget_set_color(self.id, role, *rgba)

    def set_material(self, material) -> None:
        r.Rwidget_set_material(self.id, material)

    def grab_focus(self) -> None:
        r.Rwidget_focus(self.id)

    def has_focus(self) -> bool:
        return bool(r.Rwidget_is_focused(self.id))

    def on_event(self, handler: Callable) -> None:
        """``handler(event) -> bool``; True consumes the event."""
        connect(
            "event",
            "RWidgetEventCallback",
            r.Rwidget_set_event_callback,
            self.id,
            handler,
            returns=True,
        )

    def on_focus_out(self, handler: Callable[[], None]) -> None:
        def event(ev) -> bool:
            if ev is not None and ev.type == r.R_EVENT_FOCUS_LOST:
                handler()
            return False

        self.on_event(event)


class Box(Widget):
    @classmethod
    def vertical(cls, spacing: float = 0) -> "Box":
        return cls._make(r.R_WIDGET_VBOX, spacing)

    @classmethod
    def horizontal(cls, spacing: float = 0) -> "Box":
        return cls._make(r.R_WIDGET_HBOX, spacing)

    @classmethod
    def _make(cls, kind, spacing: float) -> "Box":
        box = cls(r.Rwidget_create(kind))
        r.Rpanel_set_spacing(box.id, spacing)
        return box


class Panel(Widget):
    """A Border: the surface a group of widgets sits on."""

    def __init__(self, child: Widget | None = None, *, padding=(12, 8, 12, 10)):
        super().__init__(r.Rwidget_create(r.R_WIDGET_BORDER))
        r.Rborder_set_padding(self.id, *padding)
        if child is not None:
            self.add(child)

    def set_background(self, rgba) -> None:
        r.Rborder_set_background(self.id, *rgba)

    def set_radius(self, radius: float) -> None:
        r.Rborder_set_corner_radius(self.id, radius, radius, radius, radius)

    def set_outline(self, width: float, rgba) -> None:
        r.Rborder_set_outline(self.id, width, *rgba)

    def set_material(self, material) -> None:
        r.Rborder_set_material(self.id, material)


class Scroll(Widget):
    def __init__(self, child: Widget | None = None):
        super().__init__(r.Rwidget_create(r.R_WIDGET_SCROLL_BOX))
        if child is not None:
            self.add(child)
        self.child = child

    def offset(self) -> float:
        _x, y = r.Rscroll_box_get_offset(self.id)
        return y

    def at_bottom(self, slack: float = 40.0) -> bool:
        if self.child is None:
            return True
        _x, _y, _w, view = r.Rwidget_get_rect(self.id)
        _x, _y, _w, content = r.Rwidget_get_rect(self.child.id)
        return self.offset() >= content - view - slack

    def scroll_to_end(self) -> None:
        r.Rscroll_box_scroll_to_end(self.id)


class Label(Widget):
    def __init__(self, text: str = "", *, wrap=False, selectable=False, markdown=False):
        super().__init__(r.Rlabel_create(text))
        if wrap:
            r.Rlabel_set_wrap(self.id, 1)
        if selectable:
            r.Rlabel_set_selectable(self.id, 1)
        if markdown:
            r.Rlabel_set_markdown(self.id, 1)

    def set_text(self, text: str) -> None:
        r.Rlabel_set_text(self.id, text)

    def get_text(self) -> str:
        return r.Rlabel_get_text(self.id) or ""

    def set_size(self, size: float) -> None:
        r.Rlabel_set_text_size(self.id, size)

    def set_text_colour(self, rgba) -> None:
        r.Rlabel_set_color(self.id, *rgba)


class Button(Widget):
    def __init__(
        self, label: str, on_click: Callable[[], None] | None = None, *, style=None
    ):
        super().__init__(r.Rbutton_create(label))
        self._label = label
        self._disabled: tuple[float, float, float, float] | None = None
        r.Rbutton_set_style(self.id, style if style is not None else r.R_BUTTON_FLAT)
        if on_click is not None:
            self.on_click(on_click)

    def on_click(self, handler: Callable[[], None]) -> None:
        connect(
            "click",
            "RButtonClickedCallback",
            r.Rbutton_set_clicked_callback,
            self.id,
            handler,
        )

    def set_label(self, label: str) -> None:
        self._label = label
        r.Rbutton_set_text(self.id, label)
        self._colour_children()

    def set_colour(self, role, rgba: tuple[float, float, float, float]) -> None:
        super().set_colour(role, rgba)
        if role == r.R_COLOR_TEXT_DISABLED:
            # Raven reads a disabled button's text colour from the label
            # inside it, not from the button. Only this role goes down: the
            # label's own text colour would win over the accent text.
            self._disabled = rgba
            self._colour_children()

    def _colour_children(self) -> None:
        if self._disabled is None:
            return
        for index in range(r.Rwidget_get_child_count(self.id)):
            child = r.Rwidget_get_child(self.id, index)
            r.Rwidget_set_color(child, r.R_COLOR_TEXT_DISABLED, *self._disabled)

    def get_label(self) -> str:
        return self._label

    def set_style(self, style) -> None:
        r.Rbutton_set_style(self.id, style)

    def click(self) -> None:
        """What a press does, for tests and keyboard shortcuts."""
        handler = _handlers.get(("click", self.id))
        if handler is not None and self.get_sensitive():
            handler()


class Editor(Widget):
    """Multi-line text: a Raven TextEditor stripped of its code-editor parts."""

    def __init__(self, *, placeholder: str = "", read_only: bool = False):
        super().__init__(r.Rtext_editor_create(""))
        r.Rtext_editor_set_word_wrap(self.id, 1)
        r.Rtext_editor_set_line_numbers(self.id, 0)
        r.Rtext_editor_set_auto_pairs(self.id, 0)
        r.Rtext_editor_set_zoomable(self.id, 0)
        if placeholder:
            r.Rtext_editor_set_placeholder(self.id, placeholder)
        if read_only:
            r.Rtext_editor_set_read_only(self.id, 1)

    def get_text(self) -> str:
        return r.Rtext_editor_get_text(self.id) or ""

    def set_text(self, text: str) -> None:
        r.Rtext_editor_set_text(self.id, text)

    def set_font_size(self, size: float, *, monospace: bool = False) -> None:
        font = r.Rfont_get_monospace() if monospace else r.Rfont_get_default()
        r.Rtext_editor_set_font(self.id, font, size)

    def on_change(self, handler: Callable[[], None]) -> None:
        connect(
            "editor-change",
            "RTextEditorChangedCallback",
            r.Rtext_editor_set_changed_callback,
            self.id,
            handler,
        )


class Entry(Widget):
    """One line of text: a Raven TextInput."""

    def __init__(self, text: str = "", *, placeholder: str = "", password=False):
        super().__init__(r.Rwidget_create(r.R_WIDGET_TEXT_INPUT))
        if placeholder:
            r.Rtext_input_set_placeholder(self.id, placeholder)
        if password:
            r.Rtext_input_set_password(self.id, 1)
        self.set_text(text)

    def get_text(self) -> str:
        return r.Rtext_input_get_text(self.id) or ""

    def set_text(self, text: str) -> None:
        r.Rtext_input_set_text(self.id, text)

    def on_commit(self, handler: Callable[[], None]) -> None:
        """Enter was pressed."""
        connect(
            "commit",
            "RTextChangedCallback",
            r.Rtext_input_set_committed_callback,
            self.id,
            lambda _text: handler(),
        )


class Image(Widget):
    def __init__(self, width: float, height: float):
        super().__init__(r.Rwidget_create(r.R_WIDGET_IMAGE))
        r.Rwidget_set_size(self.id, width, height)
        r.Rimage_set_stretch(self.id, r.R_STRETCH_FIT)
        r.Rimage_set_corner_radius(self.id, 6)
        self._texture = 0

    def set_png(self, png: bytes | None) -> bool:
        """Show a PNG, or nothing. False when the bytes would not decode."""
        old, self._texture = self._texture, 0
        if png:
            texture = r.Rtexture_create(png)
            if texture and texture != r.R_INVALID_ID and r.Rtexture_is_valid(texture):
                self._texture = texture
        r.Rimage_set_texture(self.id, self._texture or r.R_INVALID_ID)
        if old:
            r.Rtexture_destroy(old)
        return bool(self._texture) or not png


class Combo(Widget):
    def __init__(self, items: list[str] | None = None):
        super().__init__(r.Rwidget_create(r.R_WIDGET_COMBO_BOX))
        self._items: list[str] = []
        if items:
            self.set_items(items)

    def set_items(self, items: list[str]) -> None:
        r.Rcombo_box_clear_items(self.id)
        for item in items:
            r.Rcombo_box_add_item(self.id, item)
        self._items = list(items)

    def items(self) -> list[str]:
        return list(self._items)

    def get_selected(self) -> int:
        return r.Rcombo_box_get_selected(self.id)

    def set_selected(self, index: int) -> None:
        r.Rcombo_box_set_selected(self.id, index)

    def selected_text(self) -> str | None:
        index = self.get_selected()
        return self._items[index] if 0 <= index < len(self._items) else None

    def on_change(self, handler: Callable[[], None]) -> None:
        connect(
            "combo",
            "RComboBoxChangedCallback",
            r.Rcombo_box_set_changed_callback,
            self.id,
            lambda _index: handler(),
        )


class Spin(Widget):
    def __init__(self, low: float, high: float, step: float, *, decimals: int = 0):
        super().__init__(r.Rwidget_create(r.R_WIDGET_SPIN_BOX))
        r.Rspin_box_set_range(self.id, low, high)
        r.Rspin_box_set_step(self.id, step)
        r.Rspin_box_set_decimals(self.id, decimals)

    def get_value(self) -> float:
        return r.Rspin_box_get_value(self.id)

    def set_value(self, value: float) -> None:
        r.Rspin_box_set_value(self.id, value)

    def on_change(self, handler: Callable[[], None]) -> None:
        connect(
            "spin",
            "RSpinBoxChangedCallback",
            r.Rspin_box_set_changed_callback,
            self.id,
            lambda _value: handler(),
        )


class Switch(Widget):
    def __init__(self, active: bool = False):
        super().__init__(r.Rcheckbox_create(""))
        r.Rcheckbox_set_style(self.id, r.R_CHECKBOX_SWITCH)
        self.set_active(active)

    def get_active(self) -> bool:
        return bool(r.Rcheckbox_is_checked(self.id))

    def set_active(self, active: bool) -> None:
        r.Rcheckbox_set_checked(self.id, int(active))

    def on_change(self, handler: Callable[[], None]) -> None:
        connect(
            "check",
            "RCheckboxChangedCallback",
            r.Rcheckbox_set_changed_callback,
            self.id,
            lambda _checked: handler(),
        )


class Expander(Widget):
    def __init__(self, title: str, child: Widget):
        super().__init__(r.Rwidget_create(r.R_WIDGET_EXPANDER))
        r.Rexpander_set_title(self.id, title)
        self.add(child)


class Tabs(Widget):
    def __init__(self):
        super().__init__(r.Rwidget_create(r.R_WIDGET_TAB_VIEW))

    def add_tab(self, title: str, content: Widget) -> None:
        r.Rtab_view_add_tab(self.id, title, content.id)


# ------------------------------------------------------------------ dialogs


def open_dialog(window: int, content: Widget, on_closed: Callable[[int], None]) -> None:
    """Show ``content`` as a dialog of ``window``; ``on_closed(result)`` after.

    The content is destroyed when the dialog closes, so ``on_closed`` reads
    whatever it needs from it before returning. Escape gives 0.
    """
    _handlers[("dialog", content.id)] = on_closed
    r.Rdialog_open(window, content.id, _route("dialog", "RDialogClosedCallback"))


def close_dialog(widget: Widget, result: int) -> None:
    r.Rdialog_close(widget.id, result)
