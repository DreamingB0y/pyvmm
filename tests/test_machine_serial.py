import unittest
from pathlib import Path

from pyvmm.config import VmConfig
from pyvmm.devices.uart16550 import UART_IER_RDI, UART_MCR_OUT2
from pyvmm.machine import Machine


class _FakeVm:
    def __init__(self) -> None:
        self.irq_levels: list[tuple[int, bool]] = []

    def set_irq_line(self, irq: int, is_asserted: bool) -> None:
        self.irq_levels.append((irq, is_asserted))


class MachineSerialTests(unittest.TestCase):
    def test_registers_four_legacy_uarts_and_combines_shared_irq(self) -> None:
        outputs = (lambda _content: None,) * 3
        machine = Machine(
            VmConfig(kernel=Path("bzImage")),
            extra_serial_outputs=outputs,
        )
        self.assertEqual([uart.base_port for uart in machine.uarts], [0x3F8, 0x2F8, 0x3E8, 0x2E8])
        fake_vm = _FakeVm()
        machine._vm = fake_vm  # type: ignore[assignment]

        first, third = machine.uarts[0], machine.uarts[2]
        for uart in (first, third):
            uart.io_out(uart.base_port + 4, 1, UART_MCR_OUT2)
            uart.io_out(uart.base_port + 1, 1, UART_IER_RDI)
            uart.receive(b"x")

        first.io_in(first.base_port, 1)
        self.assertEqual(fake_vm.irq_levels[-1], (4, True))
        third.io_in(third.base_port, 1)
        self.assertEqual(fake_vm.irq_levels[-1], (4, False))


if __name__ == "__main__":
    unittest.main()
