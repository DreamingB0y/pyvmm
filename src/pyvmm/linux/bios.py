"""Tiny interrupt stubs used only by the Linux real-mode setup code."""

from __future__ import annotations

from ..memory import GuestMemory

BIOS_STUB_GPA = 0x5000
BIOS_PORT_BASE = 0xE000
BIOS_STUB_SIZE = 16
BIOS_STUB_STACK_BYTES = 4
BIOS_PORTS = {interrupt: BIOS_PORT_BASE + interrupt for interrupt in range(256)}
PORT_TO_INTERRUPT = {port: interrupt for interrupt, port in BIOS_PORTS.items()}


def install_bios_stubs(memory: GuestMemory) -> None:
    """Install IVT entries whose unique OUT ports identify the interrupt vector."""
    for interrupt, port in BIOS_PORTS.items():
        stub_gpa = BIOS_STUB_GPA + interrupt * BIOS_STUB_SIZE
        # Preserve the full EDX value used by E820's SMAP signature, issue
        # `out dx, al` to the vector-specific bridge port, then restore EDX.
        stub = (
            bytes((0x66, 0x52, 0x66, 0xBA))
            + port.to_bytes(4, "little")
            + bytes((0xEE, 0x66, 0x5A, 0xCF))
        )
        memory.write(stub_gpa, stub)
        memory.write(interrupt * 4, (stub_gpa).to_bytes(2, "little") + b"\x00\x00")
