"""Bounds-checked guest physical memory."""

from __future__ import annotations

import ctypes
import mmap

from .errors import GuestMemoryError


def align_up(value: int, alignment: int) -> int:
    if value < 0 or alignment <= 0 or alignment & (alignment - 1):
        raise ValueError("value must be non-negative and alignment a positive power of two")
    return (value + alignment - 1) & -alignment


def align_down(value: int, alignment: int) -> int:
    if value < 0 or alignment <= 0 or alignment & (alignment - 1):
        raise ValueError("value must be non-negative and alignment a positive power of two")
    return value & -alignment


def ranges_overlap(first_start: int, first_size: int, second_start: int, second_size: int) -> bool:
    if min(first_start, first_size, second_start, second_size) < 0:
        raise ValueError("ranges cannot be negative")
    return first_start < second_start + second_size and second_start < first_start + first_size


class GuestMemory:
    """One anonymous mmap representing a contiguous GPA range starting at zero."""

    def __init__(self, size: int) -> None:
        if size <= 0:
            raise GuestMemoryError("guest memory size must be positive")
        self.size = size
        self._mapping: mmap.mmap | None = mmap.mmap(-1, size)

    @property
    def host_address(self) -> int:
        mapping = self._require_open()
        return ctypes.addressof(ctypes.c_char.from_buffer(mapping))

    def _require_open(self) -> mmap.mmap:
        if self._mapping is None:
            raise GuestMemoryError("guest memory is closed")
        return self._mapping

    def _check_range(self, gpa: int, size: int) -> None:
        if gpa < 0 or size < 0 or gpa > self.size or size > self.size - gpa:
            raise GuestMemoryError(
                f"guest memory range 0x{gpa:016x}+0x{size:x} exceeds 0x{self.size:x} bytes"
            )

    def read(self, gpa: int, size: int) -> bytes:
        self._check_range(gpa, size)
        return self._require_open()[gpa : gpa + size]

    def write(self, gpa: int, content: bytes | bytearray | memoryview) -> None:
        source = bytes(content)
        self._check_range(gpa, len(source))
        self._require_open()[gpa : gpa + len(source)] = source

    def close(self) -> None:
        if self._mapping is not None:
            self._mapping.close()
            self._mapping = None

    def __enter__(self) -> GuestMemory:
        self._require_open()
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()
