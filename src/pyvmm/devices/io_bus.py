"""Port I/O range registration and dispatch."""

from __future__ import annotations

from dataclasses import dataclass

from ..errors import DeviceError
from ..memory import ranges_overlap
from .base import PortDevice


@dataclass(frozen=True, slots=True)
class PortRange:
    start: int
    size: int
    device: PortDevice


class IoBus:
    def __init__(self) -> None:
        self._ranges: list[PortRange] = []

    def register(self, start: int, size: int, device: PortDevice) -> None:
        if start < 0 or size <= 0 or start + size > 0x10000:
            raise DeviceError("I/O port range must lie within 0x0000..0xffff")
        if any(ranges_overlap(start, size, item.start, item.size) for item in self._ranges):
            raise DeviceError(
                f"I/O port range 0x{start:04x}+0x{size:x} overlaps an existing device"
            )
        self._ranges.append(PortRange(start, size, device))
        self._ranges.sort(key=lambda item: item.start)

    def _find(self, port: int, size: int) -> PortDevice | None:
        if size not in {1, 2, 4}:
            raise DeviceError(f"unsupported I/O access width {size}")
        if port < 0 or port + size > 0x10000:
            raise DeviceError(f"I/O access outside port space: 0x{port:x}+{size}")
        for item in self._ranges:
            if item.start <= port and port + size <= item.start + item.size:
                return item.device
        return None

    def io_in(self, port: int, size: int) -> int:
        device = self._find(port, size)
        return (1 << (size * 8)) - 1 if device is None else device.io_in(port, size)

    def io_out(self, port: int, size: int, value: int) -> None:
        if value < 0 or value >= 1 << (size * 8):
            raise DeviceError(f"value 0x{value:x} does not fit in a {size}-byte I/O access")
        device = self._find(port, size)
        if device is not None:
            device.io_out(port, size, value)
