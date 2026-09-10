"""Choosing an indicator, and what it says.

The tray needs a typelib that a stock GNOME may not have, so the choice and
the wording are testable without either backend present.
"""

from overlai.indicator import (
    NOTIFICATION_STATES,
    STATES,
    Indicator,
    state_label,
)


class FakeTray:
    kind = "tray"

    def __init__(self):
        self.label = None
        self.state = None
        self.closed = 0

    def show(self, state, label):
        self.state = state
        self.label = label

    def close(self):
        self.closed += 1


def test_the_label_says_which_state_audio_is_in():
    assert state_label(listening=False, transcribing=False) == STATES["idle"]
    assert state_label(listening=True, transcribing=False) == STATES["listening"]
    assert state_label(listening=False, transcribing=True) == STATES["transcribing"]


def test_transcribing_wins_over_listening():
    """Stopping sets both briefly; the later state is the true one."""
    assert state_label(listening=True, transcribing=True) == STATES["transcribing"]


def test_an_indicator_shows_every_state_change_on_its_backend():
    tray = FakeTray()
    indicator = Indicator(tray)

    indicator.set_state(listening=True, transcribing=False)
    assert tray.label == STATES["listening"]

    indicator.set_state(listening=False, transcribing=False)
    assert tray.label == STATES["idle"]


def test_an_indicator_repeating_a_state_says_nothing_again():
    """A notification backend would pop a toast per repeat otherwise."""
    tray = FakeTray()
    indicator = Indicator(tray)

    indicator.set_state(listening=True, transcribing=False)
    tray.label = None
    indicator.set_state(listening=True, transcribing=False)

    assert tray.label is None


def test_only_the_states_worth_interrupting_for_are_notified():
    """A notification is an interruption, so idle is not one."""
    assert "listening" in NOTIFICATION_STATES
    assert "transcribing" in NOTIFICATION_STATES
    assert "idle" not in NOTIFICATION_STATES


def test_an_indicator_with_no_backend_is_still_usable():
    indicator = Indicator(None)
    indicator.set_state(listening=True, transcribing=False)
    assert indicator.kind == "none"
