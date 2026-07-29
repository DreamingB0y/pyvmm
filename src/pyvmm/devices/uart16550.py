"""Small 8250/16550-compatible serial port model."""

from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable

from ..errors import DeviceError

UART_LSR_DR = 0x01
UART_LSR_THRE = 0x20
UART_LSR_TEMT = 0x40
UART_LCR_DLAB = 0x80
UART_MCR_OUT2 = 0x08
UART_IER_RDI = 0x01
UART_IER_THRI = 0x02


class Uart16550:
    def __init__(
        self,
        base_port: int = 0x3F8,
        output: Callable[[bytes], None] | None = None,
        irq: Callable[[bool], None] | None = None,
    ) -> None:
        self.base_port = base_port
        self._output = output or (lambda _content: None)
        self._irq = irq or (lambda _asserted: None)
        self._receive: deque[int] = deque()
        self._lock = threading.Lock()
        self._ier = 0
        self._lcr = 0
        self._mcr = 0
        self._scratch = 0
        self._divisor = 1
        self._irq_asserted = False

    def _update_irq_locked(self) -> bool | None:
        has_source = bool(
            (self._receive and self._ier & UART_IER_RDI)
            or self._ier & UART_IER_THRI
        )
        asserted = bool(self._mcr & UART_MCR_OUT2 and has_source)
        if asserted == self._irq_asserted:
            return None
        self._irq_asserted = asserted
        return asserted

    def _offset(self, port: int, size: int) -> int:
        offset = port - self.base_port
        if size != 1 or not 0 <= offset < 8:
            raise DeviceError("UART supports only byte accesses to its eight registers")
        return offset

    def receive(self, content: bytes) -> None:
        with self._lock:
            self._receive.extend(content)
            irq_change = self._update_irq_locked()
        if irq_change is not None:
            self._irq(irq_change)

    def io_in(self, port: int, size: int) -> int:
        offset = self._offset(port, size)
        irq_change: bool | None = None
        with self._lock:
            if offset == 0:
                if self._lcr & UART_LCR_DLAB:
                    return self._divisor & 0xFF
                result = self._receive.popleft() if self._receive else 0
                irq_change = self._update_irq_locked()
            elif offset == 1:
                return self._divisor >> 8 if self._lcr & UART_LCR_DLAB else self._ier
            elif offset == 2:
                if self._receive and self._ier & UART_IER_RDI:
                    return 0x04
                if self._ier & UART_IER_THRI:
                    return 0x02
                return 0x01
            elif offset == 3:
                return self._lcr
            elif offset == 4:
                return self._mcr
            elif offset == 5:
                return UART_LSR_THRE | UART_LSR_TEMT | (UART_LSR_DR if self._receive else 0)
            elif offset == 6:
                return 0xB0
            else:
                return self._scratch
        if irq_change is not None:
            self._irq(irq_change)
        return result

    def io_out(self, port: int, size: int, value: int) -> None:
        offset = self._offset(port, size)
        emitted: bytes | None = None
        irq_change: bool | None = None
        with self._lock:
            if offset == 0:
                if self._lcr & UART_LCR_DLAB:
                    self._divisor = (self._divisor & 0xFF00) | value
                else:
                    emitted = bytes((value,))
            elif offset == 1:
                if self._lcr & UART_LCR_DLAB:
                    self._divisor = (self._divisor & 0x00FF) | (value << 8)
                else:
                    self._ier = value & 0x0F
                    irq_change = self._update_irq_locked()
            elif offset == 2:
                if value & 0x02:
                    self._receive.clear()
                    irq_change = self._update_irq_locked()
            elif offset == 3:
                self._lcr = value
            elif offset == 4:
                self._mcr = value & 0x1F
                irq_change = self._update_irq_locked()
            elif offset == 7:
                self._scratch = value
        if emitted is not None:
            self._output(emitted)
        if irq_change is not None:
            self._irq(irq_change)
