"""Dispatch guest physical MMIO accesses to device models."""

from __future__ import annotations

from dataclasses import dataclass

from ..errors import DeviceError
from ..memory import ranges_overlap
from .base import MmioDevice


@dataclass(frozen=True, slots=True)
class MmioRange:
    start: int
    size: int
    device: MmioDevice


class MmioBus:
    def __init__(self) -> None:
        self._ranges: list[MmioRange] = []

    def register(self, start: int, size: int, device: MmioDevice) -> None:
        if start < 0 or size <= 0:
            raise DeviceError("MMIO range must have a non-negative start and positive size")
        if any(ranges_overlap(start, size, item.start, item.size) for item in self._ranges):
            raise DeviceError(f"MMIO range {start:#x}+{size:#x} overlaps an existing device")
        self._ranges.append(MmioRange(start, size, device))

    def _find(self, address: int, size: int) -> tuple[MmioDevice, int]:
        if address < 0 or size <= 0:
            raise DeviceError("invalid MMIO access")
        for item in self._ranges:
            if item.start <= address and size <= item.start + item.size - address:
                return item.device, address - item.start
        raise DeviceError(f"unmapped MMIO access at {address:#x}+{size:#x}")

    def read(self, address: int, size: int) -> bytes:
        device, offset = self._find(address, size)
        result = device.mmio_read(offset, size)
        if len(result) != size:
            raise DeviceError("MMIO device returned an invalid response length")
        return result

    def write(self, address: int, content: bytes) -> None:
        device, offset = self._find(address, len(content))
        device.mmio_write(offset, content)
