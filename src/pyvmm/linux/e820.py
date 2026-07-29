"""Construct the legacy boot protocol E820 table."""

from __future__ import annotations

import struct
from dataclasses import dataclass

from ..errors import ImageFormatError

E820_RAM = 1
E820_RESERVED = 2
LOW_RAM_END = 0x0009FC00
HIGH_RAM_START = 0x00100000


@dataclass(frozen=True, slots=True)
class E820Entry:
    address: int
    size: int
    kind: int

    def pack(self) -> bytes:
        if self.address < 0 or self.size <= 0:
            raise ImageFormatError("invalid E820 address range")
        return struct.pack("<QQI", self.address, self.size, self.kind)


def standard_e820(memory_size: int) -> tuple[E820Entry, ...]:
    if memory_size <= HIGH_RAM_START:
        raise ImageFormatError("guest memory is too small for the Linux high-memory region")
    return (
        E820Entry(0, LOW_RAM_END, E820_RAM),
        E820Entry(LOW_RAM_END, HIGH_RAM_START - LOW_RAM_END, E820_RESERVED),
        E820Entry(HIGH_RAM_START, memory_size - HIGH_RAM_START, E820_RAM),
    )
