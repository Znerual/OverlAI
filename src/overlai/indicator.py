"""The indicator: something visible whenever audio is being held or listened to.

Standby means AudioAgent's microphone is open from login and thirty seconds of
everything said near the machine is always in memory. That is the feature, and
it is also why this file is not optional: a Listen happens with the Overlay off
screen, so without an indicator there is nothing at all to see.

Two backends, because neither is guaranteed:

  * **Tray** - a StatusNotifierItem with a menu, spoken directly over D-Bus,
    the menu served by libdbusmenu-glib. It needs a watcher on the session bus
    (GNOME Shell claims one when an AppIndicator extension is enabled), which a
    stock GNOME does not have. No toolkit is involved: AppIndicator3 would
    have wanted a GTK3 ``Gtk.Menu``.
  * **Notifications** - always available, and interrupting, so only the states
    worth interrupting for get one.

Everything here runs on the GLib thread; menu actions are handed to the UI
thread by whoever supplied them. See docs/adr/0011-a-listen-reaches-backwards.md.
"""

import logging
import os
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass

log = logging.getLogger(__name__)

APP_ID = "dev.overlai.OverlAI"

STATES = {
    "idle": "OverlAI is not listening",
    "listening": "OverlAI is listening",
    "transcribing": "OverlAI is transcribing",
}

ICONS = {
    # Not a microphone: idle is also what a machine without AudioAgent shows,
    # and the tray icon is now there for the menu, not only for a Listen.
    "idle": "edit-paste-symbolic",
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
        self.backend.show(state, STATES[state])

    def close(self) -> None:
        if self.backend is not None:
            self.backend.close()


@dataclass(frozen=True)
class MenuActions:
    """What the tray menu does. Each is called on the GLib thread."""

    show: Callable[[], None]
    capture: Callable[[], None]
    listen: Callable[[], None]
    settings: Callable[[], None]
    quit: Callable[[], None]


LISTEN_LABELS = {
    "idle": "Listen",
    "listening": "Stop listening",
    "transcribing": "Transcribing…",
}

SNI_INTERFACE = "org.kde.StatusNotifierItem"
SNI_PATH = "/StatusNotifierItem"
MENU_PATH = "/MenuBar"
WATCHER = "org.kde.StatusNotifierWatcher"
SNI_XML = """
<node>
  <interface name="org.kde.StatusNotifierItem">
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
    <property name="Menu" type="o" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <method name="Activate">
      <arg type="i" direction="in"/>
      <arg type="i" direction="in"/>
    </method>
    <method name="SecondaryActivate">
      <arg type="i" direction="in"/>
      <arg type="i" direction="in"/>
    </method>
    <method name="ContextMenu">
      <arg type="i" direction="in"/>
      <arg type="i" direction="in"/>
    </method>
    <method name="Scroll">
      <arg type="i" direction="in"/>
      <arg type="s" direction="in"/>
    </method>
    <signal name="NewTitle"/>
    <signal name="NewIcon"/>
    <signal name="NewStatus"><arg type="s"/></signal>
    <signal name="NewToolTip"/>
  </interface>
</node>
"""


class TrayBackend:
    """A StatusNotifierItem and its menu, exported on the session bus."""

    kind = "tray"

    def __init__(self, bus, actions: MenuActions):
        from gi.repository import Gio

        self._bus = bus
        self._actions = actions
        self._state = "idle"
        self._title = STATES["idle"]
        info = Gio.DBusNodeInfo.new_for_xml(SNI_XML).interfaces[0]
        self._registration = bus.register_object(
            SNI_PATH, info, self._on_call, self._on_get_property, None
        )
        self._menu, self._listen_item = self._build_menu(actions)
        # A well-known name per process, as the spec suggests: the watcher
        # tracks the item by it and drops it when the name goes away.
        self._name = f"org.kde.StatusNotifierItem-{os.getpid()}-1"
        self._owner = Gio.bus_own_name_on_connection(
            bus, self._name, Gio.BusNameOwnerFlags.NONE, None, None
        )
        bus.call_sync(
            WATCHER,
            "/StatusNotifierWatcher",
            WATCHER,
            "RegisterStatusNotifierItem",
            _variant("(s)", (self._name,)),
            None,
            Gio.DBusCallFlags.NONE,
            2000,
            None,
        )

    def _build_menu(self, actions: MenuActions):
        import gi

        gi.require_version("Dbusmenu", "0.4")
        from gi.repository import Dbusmenu

        server = Dbusmenu.Server.new(MENU_PATH)
        root = Dbusmenu.Menuitem.new()

        def item(label: str, action: Callable[[], None] | None):
            entry = Dbusmenu.Menuitem.new()
            if action is None:
                entry.property_set(Dbusmenu.MENUITEM_PROP_TYPE, "separator")
            else:
                entry.property_set(Dbusmenu.MENUITEM_PROP_LABEL, label)
                entry.connect(
                    Dbusmenu.MENUITEM_SIGNAL_ITEM_ACTIVATED,
                    lambda *_args: action(),
                )
            root.child_append(entry)
            return entry

        item("Show OverlAI", actions.show)
        item("Take a screenshot", actions.capture)
        listen = item(LISTEN_LABELS["idle"], actions.listen)
        item("Settings", actions.settings)
        item("", None)
        item("Quit OverlAI", actions.quit)
        server.set_root(root)
        return server, listen

    def show(self, state: str, label: str) -> None:
        from gi.repository import Dbusmenu

        self._state = state
        self._title = label
        self._listen_item.property_set(
            Dbusmenu.MENUITEM_PROP_LABEL, LISTEN_LABELS[state]
        )
        # Stopping is a request, transcribing is waiting on it: nothing to press.
        self._listen_item.property_set_bool(
            Dbusmenu.MENUITEM_PROP_ENABLED, state != "transcribing"
        )
        for signal in ("NewIcon", "NewTitle", "NewToolTip"):
            self._emit(signal, None)

    def close(self) -> None:
        from gi.repository import Gio

        with suppress(Exception):
            self._emit("NewStatus", _variant("(s)", ("Passive",)))
            self._bus.unregister_object(self._registration)
            Gio.bus_unown_name(self._owner)

    def _emit(self, signal: str, parameters) -> None:
        self._bus.emit_signal(None, SNI_PATH, SNI_INTERFACE, signal, parameters)

    def _on_get_property(self, _bus, _sender, _path, _interface, name):
        values = {
            "Category": ("s", "ApplicationStatus"),
            "Id": ("s", APP_ID),
            "Title": ("s", self._title),
            "Status": ("s", "Active"),
            "IconName": ("s", ICONS[self._state]),
            "ToolTip": ("(sa(iiay)ss)", (ICONS[self._state], [], self._title, "")),
            "Menu": ("o", MENU_PATH),
            "ItemIsMenu": ("b", False),
        }
        kind, value = values.get(name, ("s", ""))
        return _variant(kind, value)

    def _on_call(self, _bus, _sender, _path, _interface, method, _params, invocation):
        # A left click Shows the Overlay; the menu is for everything else.
        if method in ("Activate", "SecondaryActivate"):
            self._actions.show()
        invocation.return_value(None)


def _variant(kind: str, value):
    from gi.repository import GLib

    return GLib.Variant(kind, value)


class NotifyBackend:
    """GNOME notifications: always available, so this is the floor."""

    kind = "notifications"

    def __init__(self, notify):
        self._notify = notify
        self._current = None

    def show(self, state: str, label: str) -> None:
        if state not in NOTIFICATION_STATES:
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


def _tray_backend(actions: MenuActions | None):
    if actions is None:
        raise RuntimeError("a tray without a menu has nothing to offer")
    from gi.repository import Gio

    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    watcher = bus.call_sync(
        "org.freedesktop.DBus",
        "/org/freedesktop/DBus",
        "org.freedesktop.DBus",
        "NameHasOwner",
        _variant("(s)", (WATCHER,)),
        None,
        Gio.DBusCallFlags.NONE,
        2000,
        None,
    )
    if not watcher.unpack()[0]:
        raise RuntimeError("no StatusNotifierWatcher (no AppIndicator extension?)")
    return TrayBackend(bus, actions)


def _notify_backend():
    import gi

    gi.require_version("Notify", "0.7")
    from gi.repository import Notify

    if not Notify.is_initted():
        Notify.init("OverlAI")
    return NotifyBackend(Notify)


def build_indicator(actions: MenuActions | None = None) -> Indicator:
    """The best indicator this desktop can actually show.

    Never raises: a missing typelib or an absent watcher costs the tray icon,
    not the feature.
    """
    for build in (lambda: _tray_backend(actions), _notify_backend):
        try:
            backend = build()
        except Exception as error:
            log.debug("Indicator backend unavailable: %s", error)
            continue
        log.info("Indicator: %s", backend.kind)
        return Indicator(backend)
    log.warning("No indicator backend available: listening will be invisible")
    return Indicator(None)
