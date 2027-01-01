"""DDP (Distributed Display Protocol) sender for WLED.

Sends raw RGB pixel data via UDP to a WLED controller using the DDP protocol.
Port 4048, version 1, RGB24 data type.

DDP packet structure (10-byte header + pixel data):
  byte 0: flags (version | push)
  byte 1: sequence number (lower 4 bits, 1-15; 0 = "no sequence")
  byte 2: data type (0x0B = RGB24)
  byte 3: destination (0x01 = display)
  bytes 4-7: channel offset (big-endian uint32)
  bytes 8-9: data length (big-endian uint16)
  bytes 10+: RGB pixel data

Per the DDP spec, all packets that make up a single frame share the same
sequence number, and the sequence cycles 1..15 (0 means "no sequence info").
"""

import logging
import socket
import struct
import time
from collections import deque

log = logging.getLogger(__name__)

DDP_PORT = 4048
DDP_HEADER_LEN = 10
DDP_MAX_CHANNELS_PER_PACKET = 1440  # 480 LEDs * 3 channels

DDP_FLAGS_VER1 = 0x40
DDP_FLAGS_PUSH = 0x01
DDP_TYPE_RGB24 = 0x0B
DDP_ID_DISPLAY = 0x01

_STATS_WINDOW = 200


class DDPSender:
    def __init__(self, host: str, port: int = DDP_PORT, priority: str = "off"):
        self.host = host
        self.port = port
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._priority = self._configure_priority(priority.strip().lower())
        self._send_errors = 0
        self._send_times: deque[float] = deque(maxlen=_STATS_WINDOW)
        self._frames_sent = 0
        self._frames_partial = 0
        self._frames_failed = 0

    def _configure_priority(self, requested: str) -> dict:
        if requested not in ("off", "cs4"):
            log.warning("Invalid DDP_PRIORITY %r, using off", requested)
            requested = "off"
        if requested == "off":
            log.info("DDP priority off")
            return {"requested": "off", "state": "off"}

        try:
            self._sock.setsockopt(socket.IPPROTO_IP, socket.IP_TOS, 0x80)
            if self._sock.getsockopt(socket.IPPROTO_IP, socket.IP_TOS) != 0x80:
                raise OSError("IP_TOS readback mismatch")
        except (AttributeError, NotImplementedError, OSError) as exc:
            log.warning("DDP CS4 unavailable (%s), sending without priority", exc)
            # Readback may have failed after the kernel applied the mark.
            self._sock.close()
            self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            return {"requested": requested, "state": "unavailable"}
        log.info("DDP CS4 priority set locally")
        return {"requested": requested, "state": "set"}

    def send_pixels(self, pixel_data: bytes) -> bool:
        """Send RGB pixel data to WLED via DDP.

        pixel_data: flat bytes of R,G,B,R,G,B,... for all LEDs.
        Automatically splits into multiple packets if > 480 LEDs.
        All packets in this frame share one sequence number (1..15).
        Return True if the socket accepted every packet.
        """
        total = len(pixel_data)
        offset = 0
        errors = 0
        accepted = False

        # One sequence per frame. Values 1..15; 0 is reserved for "no seq".
        seq = (self._frames_sent % 15) + 1

        while offset < total:
            chunk_size = min(DDP_MAX_CHANNELS_PER_PACKET, total - offset)
            is_last = (offset + chunk_size) >= total

            flags = DDP_FLAGS_VER1
            if is_last:
                flags |= DDP_FLAGS_PUSH

            header = struct.pack(
                ">BBBB I H",
                flags,
                seq,
                DDP_TYPE_RGB24,
                DDP_ID_DISPLAY,
                offset,       # channel offset (big-endian)
                chunk_size,   # data length (big-endian)
            )

            packet = header + pixel_data[offset:offset + chunk_size]
            try:
                t0 = time.perf_counter()
                sent = self._sock.sendto(packet, (self.host, self.port))
                if isinstance(sent, int) and sent != len(packet):
                    raise OSError("short UDP send")
                self._send_times.append((time.perf_counter() - t0) * 1e6)
                accepted = True
            except OSError:
                errors += 1

            offset += chunk_size

        self._frames_sent += 1
        self._send_errors += errors
        if errors:
            if accepted:
                self._frames_partial += 1
            else:
                self._frames_failed += 1
        return errors == 0

    def stats(self) -> dict:
        """Rolling DDP send statistics."""
        t = list(self._send_times)
        return {
            "send_us_avg": round(sum(t) / len(t), 1) if t else 0.0,
            "send_us_max": round(max(t), 1) if t else 0.0,
            "send_errors": self._send_errors,
            "frames_sent": self._frames_sent,
            "frames_complete": self._frames_sent - self._frames_partial - self._frames_failed,
            "frames_partial": self._frames_partial,
            "frames_failed": self._frames_failed,
            "priority": self._priority.copy(),
        }

    def close(self):
        self._sock.close()
