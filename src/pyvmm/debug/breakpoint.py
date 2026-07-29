"""x86 debug-register breakpoint bookkeeping."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class HardwareBreakpoint:
    slot: int
    address_gva: int
