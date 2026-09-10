"""The indicator: something visible whenever audio is being held or listened to.

Standby means AudioAgent's microphone is open from login and thirty seconds of
everything said near the machine is always in memory. That is the feature, and
it is also why this file is not optional: a Listen happens with the Overlay off
screen, so without an indicator there is nothing at all to see.

Two backends, because neither is guaranteed:

  * **Tray** - a StatusNotifierItem, which needs both a watcher on the session
    bus (GNOME Shell claims one when an AppIndicator extension is enabled) and
    the AyatanaAppIndicator3 typelib. A stock GNOME has neither.
  * **Notifications** - always available, and interrupting, so only the states
    worth interrupting for get one.

See docs/adr/0011-a-listen-reaches-backwards.md.
"""

import logging
from contextlib import suppress

log = logging.getLogger(__name__)

APP_ID = "dev.overlai.OverlAI"

STATES = {
    "idle": "OverlAI is not listening",
    "listening": "OverlAI is listening",
    "transcribing": "OverlAI is transcribing",
}

ICONS = {
    "idle": "audio-input-microphone-symbolic",
    "listening": "media-record-symbolic",
    "transcribing": "content-loading-symbolic",
}

# Idle is not an interruption: a toast saying nothing is happening is noise.
NOTIFICATION_STATES = {
    "listening": STATES["listening"],
    "transcribing": STATES["transcribing"],
}


def state_name(*, listening: bool, transcribing: bool) -> str:
    # Stopping sets both for a moment; transcribing is the later truth.
    if transcribing:
        return "transcribing"
    if listening:
        return "listening"
    return "idle"


def state_label(*, listening: bool, transcribing: bool) -> str:
    return STATES[state_name(listening=listening, transcribing=transcribing)]


class Indicator:
    """One state, shown on whichever backend is available."""

    def __init__(self, backend):
        self.backend = backend
        self._state: str | None = None

    @property
    def kind(self) -> str:
        return getattr(self.backend, "kind", "none")

    def set_state(self, *, listening: bool, transcribing: bool) -> None:
        state = state_name(listening=listening, transcribing=transcribing)
        if state == self._state:
            # A notification backend would pop a toast per repeat.
            return
        self._state = state
        if self.backend is None:
            return
        self.backend.set_label(STATES[state])

    def close(self) -> None:
        if self.backend is not None:
            self.backend.close()


class TrayBackend:
    """A StatusNotifierItem, when the typelib and a watcher both exist."""

    kind = "tray"

    def __init__(self, indicator, menu):
        self._indicator = indicator
        self._menu = menu  # kept alive: the C side does not own it

    def set_label(self, label: str) -> None:
        state = next(key for key, text in STATES.items() if text == label)
        self._indicator.set_icon_full(ICONS[state], label)
        self._indicator.set_title(label)

    def close(self) -> None:
        pass


class NotifyBackend:
    """GNOME notifications: always available, so this is the floor."""

    kind = "notifications"

    def __init__(self, notify):
        self._notify = notify
        self._current = None

    def set_label(self, label: str) -> None:
        if label not in NOTIFICATION_STATES.values():
            self._withdraw()
            return
        notification = self._notify.Notification.new("OverlAI", label, None)
        notification.set_urgency(self._notify.Urgency.LOW)
        try:
            notification.show()
        except Exception as error:
            # A broken session bus costs the indicator, not the Listen.
            log.debug("Could not show a notification: %s", error)
            return
        self._withdraw()
        self._current = notification

    def _withdraw(self) -> None:
        if self._current is not None:
            with suppress(Exception):
                self._current.close()
            self._current = None

    def close(self) -> None:
        self._withdraw()


def _tray_backend(on_toggle, on_listen, on_quit):
    import gi

    gi.require_version("AyatanaAppIndicator3", "0.1")
    gi.require_version("Gtk", "4.0")
    from gi.repository import AyatanaAppIndicator3 as AppIndicator
    from gi.repository import Gio, Gtk

    menu = Gio.Menu()
    menu.append("Show OverlAI", "indicator.toggle")
    menu.append("Listen", "indicator.listen")
    menu.append("Quit", "indicator.quit")

    indicator = AppIndicator.Indicator.new(
        APP_ID, ICONS["idle"], AppIndicator.IndicatorCategory.APPLICATION_STATUS
    )
    indicator.set_status(AppIndicator.IndicatorStatus.ACTIVE)
    popover = Gtk.PopoverMenu.new_from_model(menu)
    indicator.set_menu(popover)
    return TrayBackend(indicator, (menu, popover, on_toggle, on_listen, on_quit))


def _notify_backend():
    import gi

    gi.require_version("Notify", "0.7")
    from gi.repository import Notify

    if not Notify.is_initted():
        Notify.init("OverlAI")
    return NotifyBackend(Notify)


def build_indicator(on_toggle=None, on_listen=None, on_quit=None) -> Indicator:
    """The best indicator this desktop can actually show.

    Never raises: a missing typelib or an absent watcher costs the tray icon,
    not the feature.
    """
    for build in (
        lambda: _tray_backend(on_toggle, on_listen, on_quit),
        _notify_backend,
    ):
        try:
            backend = build()
        except Exception as error:
            log.debug("Indicator backend unavailable: %s", error)
            continue
        log.info("Indicator: %s", backend.kind)
        return Indicator(backend)
    log.warning("No indicator backend available: listening will be invisible")
    return Indicator(None)
