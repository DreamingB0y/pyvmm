"""Debugger operations that require a paused vCPU."""

from __future__ import annotations

from ..errors import PyVmmError
from ..events import DebugExit
from ..kvm.abi import KvmGuestDebug
from ..kvm.constants import (
    KVM_GUESTDBG_ENABLE,
    KVM_GUESTDBG_SINGLESTEP,
    KVM_GUESTDBG_USE_HW_BP,
    KVM_GUESTDBG_USE_SW_BP,
)
from ..machine import Machine, VmState
from .breakpoint import HardwareBreakpoint, SoftwareBreakpoint
from .models import RegisterSnapshot


class Debugger:
    def __init__(self, machine: Machine) -> None:
        self.machine = machine
        self._breakpoints: dict[int, HardwareBreakpoint] = {}
        self._software_breakpoints: dict[int, SoftwareBreakpoint] = {}
        self._pending_software_breakpoint: int | None = None
        self._pending_hardware_breakpoint: int | None = None

    def _require_paused(self) -> None:
        if self.machine.state is not VmState.PAUSED:
            raise PyVmmError("debug state is only consistent while the vCPU is paused")

    def read_registers(self) -> RegisterSnapshot:
        self._require_paused()
        self.prepare_stop()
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

    def read_virtual_memory_without_breakpoints(self, gva: int, size: int) -> bytes:
        """Read guest memory while presenting inserted INT3 bytes as their originals."""
        content = bytearray(self.read_virtual_memory(gva, size))
        for address, breakpoint in self._software_breakpoints.items():
            if gva <= address < gva + size:
                content[address - gva] = breakpoint.original_byte
        return bytes(content)

    def _write_virtual_memory(self, gva: int, content: bytes) -> None:
        self._require_paused()
        if self.machine.memory is None:
            raise PyVmmError("guest memory is not initialized")
        written = 0
        while written < len(content):
            current_gva = gva + written
            chunk_size = min(len(content) - written, 0x1000 - (current_gva & 0xFFF))
            current_gpa = self.virtual_to_physical(current_gva)
            self.machine.memory.write(current_gpa, content[written : written + chunk_size])
            written += chunk_size

    def prepare_stop(self) -> bool:
        """Record a breakpoint stop and normalize RIP after an INT3 instruction."""
        self._require_paused()
        if (
            self._pending_software_breakpoint is not None
            or self._pending_hardware_breakpoint is not None
        ):
            return True
        vm_exit = getattr(self.machine, "last_exit", None)
        if not isinstance(vm_exit, DebugExit):
            return False
        for slot in self._breakpoints:
            if vm_exit.dr6 & (1 << slot):
                self._pending_hardware_breakpoint = slot
                return True
        if vm_exit.exception != 3:
            return False
        regs = self.machine.vcpu.get_regs()
        address = int(regs.rip) - 1
        if address not in self._software_breakpoints:
            return False
        regs.rip = address
        self.machine.vcpu.set_regs(regs)
        self._pending_software_breakpoint = address
        return True

    def single_step(self) -> None:
        self._require_paused()
        self.prepare_stop()
        pending = self._pending_software_breakpoint
        self._pending_hardware_breakpoint = None
        if pending is not None:
            breakpoint = self._software_breakpoints[pending]
            self._write_virtual_memory(pending, bytes((breakpoint.original_byte,)))
            self._pending_software_breakpoint = None
        else:
            breakpoint = None
        # An x86 execution breakpoint traps before its instruction executes.
        # Keeping DR7 enabled while single-stepping from that stop would hit
        # the same breakpoint again, leaving RIP unchanged forever.  The
        # single-step trap is sufficient to stop after one instruction, so
        # temporarily omit hardware breakpoints and restore them afterwards.
        control = KVM_GUESTDBG_ENABLE | KVM_GUESTDBG_SINGLESTEP
        if self._software_breakpoints:
            control |= KVM_GUESTDBG_USE_SW_BP
        self.machine.vcpu.set_guest_debug(KvmGuestDebug(control=control))
        try:
            self.machine.resume()
            if not self.machine.wait_for_state(VmState.PAUSED, timeout=5):
                raise PyVmmError("single-step did not produce a debug exit within five seconds")
        finally:
            if (
                breakpoint is not None
                and pending is not None
                and pending in self._software_breakpoints
            ):
                self._write_virtual_memory(pending, b"\xcc")
            self.machine.vcpu.set_guest_debug(self._debug_configuration())
        self.prepare_stop()

    def continue_execution(self) -> None:
        """Resume, stepping over a just-hit software breakpoint when necessary."""
        self._require_paused()
        self.prepare_stop()
        if self._pending_software_breakpoint is not None:
            self.single_step()
            if self._pending_software_breakpoint is not None:
                return
        elif self._pending_hardware_breakpoint is not None:
            self.single_step()
        if self.machine.state is VmState.PAUSED:
            self.machine.resume()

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
        if self._pending_hardware_breakpoint == slot:
            self._pending_hardware_breakpoint = None
        self.machine.vcpu.set_guest_debug(self._debug_configuration())

    def add_software_breakpoint(self, address_gva: int) -> SoftwareBreakpoint:
        self._require_paused()
        if address_gva < 0:
            raise PyVmmError("breakpoint address cannot be negative")
        if address_gva in self._software_breakpoints:
            raise PyVmmError(f"software breakpoint at 0x{address_gva:x} is already set")
        original_byte = self.read_virtual_memory(address_gva, 1)[0]
        breakpoint = SoftwareBreakpoint(address_gva, original_byte)
        self._write_virtual_memory(address_gva, b"\xcc")
        self._software_breakpoints[address_gva] = breakpoint
        self.machine.vcpu.set_guest_debug(self._debug_configuration())
        return breakpoint

    def remove_software_breakpoint(self, address_gva: int) -> None:
        self._require_paused()
        try:
            breakpoint = self._software_breakpoints.pop(address_gva)
        except KeyError as exc:
            raise PyVmmError(f"software breakpoint at 0x{address_gva:x} is not set") from exc
        self._write_virtual_memory(address_gva, bytes((breakpoint.original_byte,)))
        if self._pending_software_breakpoint == address_gva:
            self._pending_software_breakpoint = None
        self.machine.vcpu.set_guest_debug(self._debug_configuration())

    def _debug_configuration(self, extra_control: int = 0) -> KvmGuestDebug:
        control = KVM_GUESTDBG_ENABLE | extra_control
        debug = KvmGuestDebug(control=control)
        if self._software_breakpoints:
            debug.control |= KVM_GUESTDBG_USE_SW_BP
        if self._breakpoints:
            debug.control |= KVM_GUESTDBG_USE_HW_BP
            dr7 = 0x400
            for slot, breakpoint in self._breakpoints.items():
                debug.arch.debugreg[slot] = breakpoint.address_gva
                dr7 |= 1 << (slot * 2)
            debug.arch.debugreg[7] = dr7
        return debug
