import os
import socket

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
