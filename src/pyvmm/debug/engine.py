"""Debugger operations that require a paused vCPU."""

from __future__ import annotations

from ..errors import PyVmmError
from ..kvm.abi import KvmGuestDebug
from ..kvm.constants import KVM_GUESTDBG_ENABLE, KVM_GUESTDBG_SINGLESTEP, KVM_GUESTDBG_USE_HW_BP
from ..machine import Machine, VmState
from .breakpoint import HardwareBreakpoint
from .models import RegisterSnapshot


class Debugger:
    def __init__(self, machine: Machine) -> None:
        self.machine = machine
        self._breakpoints: dict[int, HardwareBreakpoint] = {}

    def _require_paused(self) -> None:
        if self.machine.state is not VmState.PAUSED:
            raise PyVmmError("debug state is only consistent while the vCPU is paused")

    def read_registers(self) -> RegisterSnapshot:
        self._require_paused()
        regs = self.machine.vcpu.get_regs()
        return RegisterSnapshot(
            regs.rax,
            regs.rbx,
            regs.rcx,
            regs.rdx,
            regs.rsi,
            regs.rdi,
            regs.rsp,
            regs.rbp,
            regs.rip,
            regs.rflags,
        )

    def read_physical_memory(self, gpa: int, size: int) -> bytes:
        self._require_paused()
        if self.machine.memory is None:
            raise PyVmmError("guest memory is not initialized")
        return self.machine.memory.read(gpa, size)

    def virtual_to_physical(self, gva: int) -> int:
        """Translate an x86-64 GVA using the paused guest's four-level page tables."""
        self._require_paused()
        if self.machine.memory is None:
            raise PyVmmError("guest memory is not initialized")
        sregs = self.machine.vcpu.get_sregs()
        if not sregs.cr0 & (1 << 31):
            return gva
        table_gpa = int(sregs.cr3) & 0x000FFFFFFFFFF000
        indices = ((gva >> 39) & 0x1FF, (gva >> 30) & 0x1FF, (gva >> 21) & 0x1FF)
        for level, index in enumerate(indices):
            entry = int.from_bytes(self.machine.memory.read(table_gpa + index * 8, 8), "little")
            if not entry & 1:
                raise PyVmmError(f"virtual address 0x{gva:016x} is not mapped")
            if entry & (1 << 7) and level == 1:
                return (entry & 0x000FFFFFC0000000) | (gva & 0x3FFFFFFF)
            if entry & (1 << 7) and level == 2:
                return (entry & 0x000FFFFFFFE00000) | (gva & 0x1FFFFF)
            table_gpa = entry & 0x000FFFFFFFFFF000
        pte_index = (gva >> 12) & 0x1FF
        entry = int.from_bytes(self.machine.memory.read(table_gpa + pte_index * 8, 8), "little")
        if not entry & 1:
            raise PyVmmError(f"virtual address 0x{gva:016x} is not mapped")
        return (entry & 0x000FFFFFFFFFF000) | (gva & 0xFFF)

    def read_virtual_memory(self, gva: int, size: int) -> bytes:
        self._require_paused()
        result = bytearray()
        while len(result) < size:
            current_gva = gva + len(result)
            chunk_size = min(size - len(result), 0x1000 - (current_gva & 0xFFF))
            current_gpa = self.virtual_to_physical(current_gva)
            result.extend(self.read_physical_memory(current_gpa, chunk_size))
        return bytes(result)

    def single_step(self) -> None:
        self._require_paused()
        # An x86 execution breakpoint traps before its instruction executes.
        # Keeping DR7 enabled while single-stepping from that stop would hit
        # the same breakpoint again, leaving RIP unchanged forever.  The
        # single-step trap is sufficient to stop after one instruction, so
        # temporarily omit hardware breakpoints and restore them afterwards.
        debug = KvmGuestDebug(control=KVM_GUESTDBG_ENABLE | KVM_GUESTDBG_SINGLESTEP)
        self.machine.vcpu.set_guest_debug(debug)
        self.machine.resume()
        if not self.machine.wait_for_state(VmState.PAUSED, timeout=5):
            raise PyVmmError("single-step did not produce a debug exit within five seconds")
        self.machine.vcpu.set_guest_debug(self._debug_configuration())

    def add_breakpoint(self, address_gva: int) -> HardwareBreakpoint:
        self._require_paused()
        if address_gva < 0:
            raise PyVmmError("breakpoint address cannot be negative")
        free_slots = set(range(4)) - self._breakpoints.keys()
        if not free_slots:
            raise PyVmmError("all four x86 hardware breakpoint slots are in use")
        slot = min(free_slots)
        breakpoint = HardwareBreakpoint(slot, address_gva)
        self._breakpoints[slot] = breakpoint
        self.machine.vcpu.set_guest_debug(self._debug_configuration())
        return breakpoint

    def remove_breakpoint(self, slot: int) -> None:
        self._require_paused()
        if slot not in self._breakpoints:
            raise PyVmmError(f"hardware breakpoint slot {slot} is not set")
        del self._breakpoints[slot]
        self.machine.vcpu.set_guest_debug(self._debug_configuration())

    def _debug_configuration(self, extra_control: int = 0) -> KvmGuestDebug:
        control = KVM_GUESTDBG_ENABLE | extra_control
        debug = KvmGuestDebug(control=control)
        if self._breakpoints:
            debug.control |= KVM_GUESTDBG_USE_HW_BP
            dr7 = 0x400
            for slot, breakpoint in self._breakpoints.items():
                debug.arch.debugreg[slot] = breakpoint.address_gva
                dr7 |= 1 << (slot * 2)
            debug.arch.debugreg[7] = dr7
        return debug
