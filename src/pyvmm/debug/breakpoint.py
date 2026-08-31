"""x86 breakpoint bookkeeping."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class HardwareBreakpoint:
    slot: int
    address_gva: int


@dataclass(frozen=True, slots=True)
class SoftwareBreakpoint:
    address_gva: int
    original_byte: int
