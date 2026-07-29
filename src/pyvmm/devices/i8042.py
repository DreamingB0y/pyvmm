"""Minimal i8042 controller with a guest reset command."""

from collections.abc import Callable

from ..errors import DeviceError


class I8042:
    def __init__(self, reset: Callable[[], None] | None = None) -> None:
        self._reset = reset or (lambda: None)
        self._command_byte = 0

    def io_in(self, port: int, size: int) -> int:
        if size != 1 or port not in {0x60, 0x64}:
            raise DeviceError("invalid i8042 access")
        return 0x00 if port == 0x60 else 0x04

    def io_out(self, port: int, size: int, value: int) -> None:
        if size != 1 or port not in {0x60, 0x64}:
            raise DeviceError("invalid i8042 access")
        if port == 0x64 and value == 0xFE:
            self._reset()
        elif port == 0x60:
            self._command_byte = value
