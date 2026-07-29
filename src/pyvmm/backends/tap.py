"""Linux TAP backend for Ethernet frames."""

from __future__ import annotations

import fcntl
import os
import select
import struct
import threading
from collections.abc import Callable

from ..errors import DeviceError

TUNSETIFF = 0x400454CA
IFF_TAP = 0x0002
IFF_NO_PI = 0x1000
IFNAMSIZ = 16


class TapBackend:
    """Own one queue of an existing or persistent Linux TAP interface."""

    def __init__(self, fd: int, name: str) -> None:
        self._fd: int | None = fd
        self.name = name
        self.last_error: DeviceError | None = None
        self._stopped = threading.Event()
        self._thread: threading.Thread | None = None

    @classmethod
    def open(cls, name: str) -> TapBackend:
        try:
            encoded = name.encode("ascii")
        except UnicodeEncodeError as exc:
            raise DeviceError("TAP interface name must be ASCII") from exc
        if not encoded or len(encoded) >= IFNAMSIZ:
            raise DeviceError("TAP interface name must contain 1 to 15 ASCII bytes")
        try:
            fd = os.open("/dev/net/tun", os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC)
        except OSError as exc:
            raise DeviceError(f"cannot open /dev/net/tun: {exc}") from exc
        try:
            request = struct.pack("16sH22x", encoded, IFF_TAP | IFF_NO_PI)
            response = fcntl.ioctl(fd, TUNSETIFF, request)
            actual_name = response[:IFNAMSIZ].split(b"\0", 1)[0].decode("ascii")
            return cls(fd, actual_name)
        except OSError as exc:
            os.close(fd)
            raise DeviceError(f"cannot attach TAP interface {name!r}: {exc}") from exc

    @property
    def fd(self) -> int:
        if self._fd is None:
            raise DeviceError("TAP backend is closed")
        return self._fd

    def start(self, receive: Callable[[bytes], None]) -> None:
        if self._thread is not None:
            raise DeviceError("TAP backend is already running")
        self._thread = threading.Thread(
            target=self._read_loop,
            args=(receive,),
            name=f"pyvmm-tap-{self.name}",
            daemon=False,
        )
        self._thread.start()

    def _read_loop(self, receive: Callable[[bytes], None]) -> None:
        while not self._stopped.is_set():
            try:
                readable, _, _ = select.select([self.fd], [], [], 0.1)
                if readable:
                    frame = os.read(self.fd, 65536)
                    if frame:
                        receive(frame)
            except BlockingIOError:
                continue
            except OSError as exc:
                if not self._stopped.is_set():
                    self.last_error = DeviceError(
                        f"cannot read Ethernet frame from {self.name}: {exc}"
                    )
                    self._stopped.set()
            except DeviceError as exc:
                if not self._stopped.is_set():
                    self.last_error = exc
                    self._stopped.set()

    def send(self, frame: bytes) -> None:
        try:
            os.write(self.fd, frame)
        except BlockingIOError:
            # A saturated TAP queue may drop a frame just like a physical NIC.
            return
        except OSError as exc:
            raise DeviceError(f"cannot write Ethernet frame to {self.name}: {exc}") from exc

    def close(self) -> None:
        self._stopped.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=1)
            self._thread = None
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None

    def __enter__(self) -> TapBackend:
        _ = self.fd
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()
