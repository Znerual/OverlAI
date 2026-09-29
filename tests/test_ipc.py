import os
import socket

import pytest

from overlai import ipc


def test_no_socket_file_means_no_daemon(monkeypatch, tmp_path):
    monkeypatch.setattr(ipc, "socket_path", lambda: str(tmp_path / "absent.sock"))
    assert ipc.probe() == "dead"
    assert not ipc.daemon_is_running()


def test_a_socket_file_with_nothing_listening_is_dead(monkeypatch, tmp_path):
    path = tmp_path / "stale.sock"
    path.write_bytes(b"")
    monkeypatch.setattr(ipc, "socket_path", lambda: str(path))
    assert ipc.probe() == "dead"


def test_a_listener_that_never_answers_is_busy_not_dead(monkeypatch, tmp_path):
    # A daemon whose main loop is briefly blocked must not be mistaken for a
    # corpse: unlinking its socket would leave two daemons and split the
    # clipboard ownership ADR-0002 relies on.
    path = str(tmp_path / "busy.sock")
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(path)
    server.listen(1)
    monkeypatch.setattr(ipc, "socket_path", lambda: path)
    try:
        assert ipc.probe(timeout=0.2) == "busy"
        assert ipc.daemon_is_running(timeout=0.2)
    finally:
        server.close()


def test_a_stale_socket_is_removed_but_a_busy_one_is_kept(monkeypatch, tmp_path):
    stale = tmp_path / "stale.sock"
    stale.write_bytes(b"")
    monkeypatch.setattr(ipc, "socket_path", lambda: str(stale))
    ipc.clear_stale_socket()
    assert not stale.exists()

    path = str(tmp_path / "busy.sock")
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(path)
    server.listen(1)
    monkeypatch.setattr(ipc, "socket_path", lambda: path)
    try:
        ipc.clear_stale_socket(timeout=0.2)
        assert os.path.exists(path)
    finally:
        server.close()


def test_a_request_carries_its_times_and_a_bare_one_still_parses():
    line = ipc.format_request("toggle", 100.0, 110.0)
    assert ipc.parse_request(line) == ipc.Request("toggle", 100.0, 110.0)
    # An older Client sends the bare word; it must still be acted on.
    assert ipc.parse_request("toggle\n") == ipc.Request("toggle")
    assert ipc.parse_request("") == ipc.Request("")


def test_a_press_the_client_gave_up_on_is_not_acted_on():
    presses = ipc.PressFilter()
    request = ipc.Request("toggle", sent=100.0, deadline=110.0)
    assert presses.refusal(request, now=109.0) is None
    assert presses.refusal(request, now=111.0) == "expired"


def test_presses_queued_behind_a_stalled_daemon_do_not_cancel_out():
    # Pressed at 30, 31 and 34 while the Daemon was swapped out; it wakes at
    # 38 and takes all three. The first Shows; the other two were pressed
    # because nothing had appeared yet, not to Hide it again.
    presses = ipc.PressFilter()
    first, second, third = (
        ipc.Request("toggle", sent=t, deadline=t + 10) for t in (30.0, 31.0, 34.0)
    )
    assert presses.refusal(first, now=38.0) is None
    presses.settle("toggle", now=38.0)
    assert presses.refusal(second, now=38.1) == "repeat"
    assert presses.refusal(third, now=38.2) == "repeat"


def test_a_press_after_the_last_one_took_effect_flips_back():
    presses = ipc.PressFilter()
    presses.settle("toggle", now=38.0)
    later = ipc.Request("toggle", sent=39.0, deadline=49.0)
    assert presses.refusal(later, now=39.0) is None


def test_only_flipping_commands_are_ever_repeats():
    presses = ipc.PressFilter()
    presses.settle("show", now=38.0)
    presses.settle("toggle", now=38.0)
    assert presses.refusal(ipc.Request("show", 30.0, 40.0), now=38.1) is None
    # Each Hotkey has its own history: a Summon does not swallow a Listen.
    assert presses.refusal(ipc.Request("listen", 30.0, 40.0), now=38.1) is None


def test_a_daemon_too_slow_to_answer_is_a_timeout_not_a_missing_daemon(
    monkeypatch, tmp_path
):
    # The Client tells these apart: TimeoutError means the press was dropped
    # by a Daemon that is there, anything else that there is no Daemon.
    path = str(tmp_path / "slow.sock")
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(path)
    server.listen(1)
    monkeypatch.setattr(ipc, "socket_path", lambda: path)
    try:
        with pytest.raises(TimeoutError):
            ipc.send("toggle", timeout=0.2)
    finally:
        server.close()
