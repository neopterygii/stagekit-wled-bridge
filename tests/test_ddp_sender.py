"""Local packet acceptance, timing and IPv4 priority."""

import runpy
import socket
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from protocol import ddp_sender as ddp


@pytest.fixture
def sockets(monkeypatch):
    factory = Mock(side_effect=lambda *args: Mock(spec=socket.SocketType))
    monkeypatch.setattr(socket, "socket", factory)
    return factory


def test_outage_from_first_frame(sockets):
    sender = ddp.DDPSender("")
    sender._sock.sendto.side_effect = OSError()
    for _ in range(60):
        sender.send_pixels(bytes(3))
    stats = sender.stats()
    assert (stats["frames_sent"], stats["send_errors"]) == (60, 60)
    assert stats["send_us_avg"] == stats["send_us_max"] == 0
    assert stats["frames_failed"] == 60
    sender._sock.sendto.side_effect = None
    assert sender.send_pixels(bytes(3)) is True
    stats = sender.stats()
    assert (stats["frames_sent"], stats["send_errors"]) == (61, 60)
    assert stats["frames_complete"] == 1
    assert stats["frames_partial"] == 0
    assert stats["frames_failed"] == 60


@pytest.mark.parametrize("errors", [[OSError(), None], [None, OSError()], [OSError(), OSError()]])
def test_split_failure_still_pushes_and_advances_sequence(sockets, errors):
    sender = ddp.DDPSender("")
    sender._sock.sendto.side_effect = errors + [None]
    assert sender.send_pixels(bytes(481 * 3)) is False
    assert sender.send_pixels(bytes(3)) is True
    packets = [c.args[0] for c in sender._sock.sendto.call_args_list]
    assert [p[:2] for p in packets] == [b"\x40\x01", b"\x41\x01", b"\x41\x02"]
    stats = sender.stats()
    assert stats["send_errors"] == 2 - errors.count(None)
    assert stats["frames_sent"] == 2
    assert stats["frames_complete"] == 1
    assert stats["frames_partial"] == int(None in errors)
    assert stats["frames_failed"] == int(None not in errors)


def test_short_send_counts_as_packet_error(sockets):
    sender = ddp.DDPSender("")
    sender._sock.sendto.return_value = 0
    assert sender.send_pixels(bytes(3)) is False
    assert sender.stats()["send_errors"] == sender.stats()["frames_failed"] == 1


def test_rolling_window_advances_per_successful_packet(monkeypatch, sockets):
    monkeypatch.setattr(ddp, "_STATS_WINDOW", 2)
    ticks = iter([0, 0.001, 1, 1.000002, 2, 2.000004])
    monkeypatch.setattr(ddp, "time", SimpleNamespace(perf_counter=lambda: next(ticks)))
    sender = ddp.DDPSender("")
    sender.send_pixels(bytes(3))
    sender.send_pixels(bytes(481 * 3))
    assert sender.stats()["send_us_max"] == 4.0
    assert sender.stats()["send_us_avg"] == 3.0


def test_priority_preserves_every_packet(sockets, caplog):
    plain = ddp.DDPSender("")
    marked = Mock(spec=socket.SocketType)
    marked.getsockopt.return_value = 0x80
    sockets.side_effect = None
    sockets.return_value = marked
    sender = ddp.DDPSender("", priority="Cs4")
    for frame in range(16):
        pixels = bytes([frame]) * (481 * 3)
        plain.send_pixels(pixels)
        sender.send_pixels(pixels)
    plain._sock.setsockopt.assert_not_called()
    assert plain.stats()["priority"] == {"requested": "off", "state": "off"}
    assert marked.method_calls[:2] == [
        call.setsockopt(socket.IPPROTO_IP, socket.IP_TOS, 0x80),
        call.getsockopt(socket.IPPROTO_IP, socket.IP_TOS),
    ]
    assert marked.setsockopt.call_count == marked.getsockopt.call_count == 1
    assert marked.sendto.call_args_list == plain._sock.sendto.call_args_list
    assert [c.args[0][1] for c in marked.sendto.call_args_list] == [
        i % 15 + 1 for i in range(16) for _ in range(2)]
    assert sender.stats()["priority"] == {"requested": "cs4", "state": "set"}
    assert not caplog.records
    sender.close()
    replacement = Mock(spec=socket.SocketType)
    replacement.getsockopt.return_value = 0x80
    sockets.return_value = replacement
    restarted = ddp.DDPSender("", priority="cs4")
    assert restarted.send_pixels(bytes(3))
    replacement.setsockopt.assert_called_once_with(socket.IPPROTO_IP, socket.IP_TOS, 0x80)
    replacement.getsockopt.assert_called_once_with(socket.IPPROTO_IP, socket.IP_TOS)


@pytest.mark.parametrize("failure", ["unsupported", "denied", "read", "mismatch"])
def test_unavailable_priority(sockets, caplog, failure):
    candidate = Mock(spec=socket.SocketType)
    clean = Mock(spec=socket.SocketType)
    sockets.side_effect = [candidate, clean]
    if failure == "unsupported":
        candidate.setsockopt.side_effect = AttributeError()
    elif failure == "denied":
        candidate.setsockopt.side_effect = PermissionError()
    elif failure == "read":
        candidate.getsockopt.side_effect = OSError()
    else:
        candidate.getsockopt.return_value = 0
    sender = ddp.DDPSender("", priority="cs4")
    assert sender.stats()["priority"] == {"requested": "cs4", "state": "unavailable"}
    for _ in range(3):
        assert sender.send_pixels(bytes(3)) is True
    assert len(caplog.records) == 1
    candidate.setsockopt.assert_called_once()
    if failure in ("read", "mismatch"):
        candidate.close.assert_called_once()
        candidate.sendto.assert_not_called()
    sender._sock.close.assert_not_called()
    assert sender._sock.sendto.call_count == 3
    if sender._sock is clean:
        clean.setsockopt.assert_not_called()


@pytest.mark.parametrize("value", [None, "OFF", "", "unknown"])
def test_priority_config_defaults_and_invalid_values(monkeypatch, sockets, caplog, value):
    if value is None:
        monkeypatch.delenv("DDP_PRIORITY", raising=False)
    else:
        monkeypatch.setenv("DDP_PRIORITY", value)
    settings = runpy.run_module("config")
    sender = ddp.DDPSender("", priority=settings["DDP_PRIORITY"])
    sender.send_pixels(bytes(3))
    sender.send_pixels(bytes(3))
    assert len(caplog.records) == int(value in ("", "unknown"))
    sender._sock.setsockopt.assert_not_called()
    assert sender.stats()["priority"] == {"requested": "off", "state": "off"}


@pytest.mark.skipif(not hasattr(socket, "IP_RECVTOS"), reason="needs IPv4 ancillary TOS")
def test_loopback_received_tos_and_payload():
    loopback = socket.inet_ntoa(socket.INADDR_LOOPBACK.to_bytes(4, "big"))
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
        receiver.settimeout(2)
        receiver.bind((loopback, 0))
        receiver.setsockopt(socket.IPPROTO_IP, socket.IP_RECVTOS, 1)
        packets = []
        for priority, expected in (("off", 0), ("cs4", 0x80)):
            sender = ddp.DDPSender(*receiver.getsockname(), priority=priority)
            try:
                assert sender.send_pixels(bytes(481 * 3))
                for _ in range(2):
                    packet, options, _, _ = receiver.recvmsg(1500, socket.CMSG_SPACE(4))
                    assert (socket.IPPROTO_IP, socket.IP_TOS, bytes([expected])) in options
                    packets.append(packet)
            finally:
                sender.close()
        assert packets[:2] == packets[2:]
