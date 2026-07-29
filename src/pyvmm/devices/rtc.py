"""Stable CMOS values sufficient for early Linux probing."""

from ..errors import DeviceError


class RtcCmos:
    def __init__(self, index_port: int = 0x70) -> None:
        self.index_port = index_port
        self._index = 0
        self._registers = {
            0x00: 0x00,
            0x02: 0x00,
            0x04: 0x00,
            0x06: 0x06,
            0x07: 0x01,
            0x08: 0x01,
            0x09: 0x00,
            0x0A: 0x26,
            0x0B: 0x02,
            0x0C: 0x00,
            0x0D: 0x80,
            0x32: 0x20,
        }

    def io_in(self, port: int, size: int) -> int:
        if size != 1:
            raise DeviceError("RTC supports byte accesses only")
        if port == self.index_port:
            return self._index
        if port == self.index_port + 1:
            return self._registers.get(self._index, 0)
        raise DeviceError("RTC access is outside its port range")

    def io_out(self, port: int, size: int, value: int) -> None:
        if size != 1:
            raise DeviceError("RTC supports byte accesses only")
        if port == self.index_port:
            self._index = value & 0x7F
        elif port != self.index_port + 1:
            raise DeviceError("RTC access is outside its port range")
