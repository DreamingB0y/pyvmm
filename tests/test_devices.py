import unittest

from pyvmm.devices.io_bus import IoBus
from pyvmm.devices.uart16550 import (
    UART_IER_THRI,
    UART_LCR_DLAB,
    UART_LSR_DR,
    UART_MCR_OUT2,
    Uart16550,
)
from pyvmm.errors import DeviceError


class DeviceTests(unittest.TestCase):
    def test_bus_defaults_and_overlap(self) -> None:
        bus = IoBus()
        uart = Uart16550()
        bus.register(0x3F8, 8, uart)
        self.assertEqual(bus.io_in(0x1234, 2), 0xFFFF)
        with self.assertRaises(DeviceError):
            bus.register(0x3FF, 2, uart)

    def test_uart_transmit_receive_and_divisor(self) -> None:
        output = bytearray()
        uart = Uart16550(output=output.extend)
        uart.io_out(0x3F8, 1, ord("A"))
        self.assertEqual(output, b"A")
        uart.receive(b"Z")
        self.assertTrue(uart.io_in(0x3FD, 1) & UART_LSR_DR)
        self.assertEqual(uart.io_in(0x3F8, 1), ord("Z"))
        uart.io_out(0x3FB, 1, UART_LCR_DLAB)
        uart.io_out(0x3F8, 1, 2)
        self.assertEqual(uart.io_in(0x3F8, 1), 2)

    def test_uart_receive_irq_tracks_fifo(self) -> None:
        levels: list[bool] = []
        uart = Uart16550(irq=levels.append)
        uart.io_out(0x3FC, 1, UART_MCR_OUT2)
        uart.io_out(0x3F9, 1, 1)
        uart.receive(b"x")
        self.assertEqual(levels, [True])
        uart.io_in(0x3F8, 1)
        self.assertEqual(levels, [True, False])

    def test_uart_transmit_empty_irq(self) -> None:
        levels: list[bool] = []
        uart = Uart16550(irq=levels.append)
        uart.io_out(0x3FC, 1, UART_MCR_OUT2)
        uart.io_out(0x3F9, 1, UART_IER_THRI)
        self.assertEqual(levels, [True])
        self.assertEqual(uart.io_in(0x3FA, 1), 0x02)
        uart.io_out(0x3F9, 1, 0)
        self.assertEqual(levels, [True, False])
