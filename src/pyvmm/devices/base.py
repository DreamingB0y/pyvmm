"""Device protocols."""

from typing import Protocol


class PortDevice(Protocol):
    def io_in(self, port: int, size: int) -> int: ...

    def io_out(self, port: int, size: int, value: int) -> None: ...


class MmioDevice(Protocol):
    def mmio_read(self, offset: int, size: int) -> bytes: ...

    def mmio_write(self, offset: int, content: bytes) -> None: ...
