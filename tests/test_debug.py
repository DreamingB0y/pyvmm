import unittest

from pyvmm.debug.engine import Debugger
from pyvmm.events import DebugExit, ExitKind
from pyvmm.kvm.abi import KvmGuestDebug, KvmRegs, KvmSregs
from pyvmm.kvm.constants import (
    KVM_EXIT_DEBUG,
    KVM_GUESTDBG_ENABLE,
    KVM_GUESTDBG_SINGLESTEP,
    KVM_GUESTDBG_USE_HW_BP,
    KVM_GUESTDBG_USE_SW_BP,
)
from pyvmm.machine import VmState
from pyvmm.memory import GuestMemory


class _FakeVcpu:
    def get_sregs(self) -> KvmSregs:
        return KvmSregs(cr0=1 << 31, cr3=0x1000)


class _FakeMachine:
    def __init__(self, memory: GuestMemory) -> None:
        self.state = VmState.PAUSED
        self.memory = memory
        self.vcpu = _FakeVcpu()


class _SingleStepVcpu:
    def __init__(self) -> None:
        self.debug_configurations: list[KvmGuestDebug] = []

    def set_guest_debug(self, debug: KvmGuestDebug) -> None:
        self.debug_configurations.append(debug)


class _SingleStepMachine:
    def __init__(self) -> None:
        self.state = VmState.PAUSED
        self.vcpu = _SingleStepVcpu()
        self.last_exit = None
        self.resume_count = 0

    def resume(self) -> None:
        # Model a KVM single-step exit synchronously for this unit test.
        self.resume_count += 1
        self.last_exit = DebugExit(ExitKind.DEBUG, KVM_EXIT_DEBUG, 1, 0, 1 << 14, 0)
        self.state = VmState.PAUSED

    def wait_for_state(self, target: VmState, timeout: float | None = None) -> bool:
        return self.state is target


class _SoftwareBreakpointVcpu:
    def __init__(self, rip: int) -> None:
        self.regs = KvmRegs(rip=rip, rflags=2)
        self.debug_configurations: list[KvmGuestDebug] = []
        self.current_debug = KvmGuestDebug()

    def get_sregs(self) -> KvmSregs:
        return KvmSregs(cr0=0)

    def get_regs(self) -> KvmRegs:
        return self.regs

    def set_regs(self, regs: KvmRegs) -> None:
        self.regs = regs

    def set_guest_debug(self, debug: KvmGuestDebug) -> None:
        self.current_debug = debug
        self.debug_configurations.append(debug)


class _SoftwareBreakpointMachine:
    def __init__(self, memory: GuestMemory, rip: int) -> None:
        self.state = VmState.PAUSED
        self.memory = memory
        self.vcpu = _SoftwareBreakpointVcpu(rip)
        self.last_exit = None

    def resume(self) -> None:
        if self.vcpu.current_debug.control & KVM_GUESTDBG_SINGLESTEP:
            self.vcpu.regs.rip += 1
            self.last_exit = DebugExit(
                ExitKind.DEBUG,
                KVM_EXIT_DEBUG,
                1,
                self.vcpu.regs.rip,
                1 << 14,
                0,
            )
            self.state = VmState.PAUSED
        else:
            self.state = VmState.RUNNING

    def wait_for_state(self, target: VmState, timeout: float | None = None) -> bool:
        return self.state is target


class DebugTests(unittest.TestCase):
    def test_four_level_virtual_address_translation(self) -> None:
        with GuestMemory(0x10000) as memory:
            memory.write(0x1000, (0x2001).to_bytes(8, "little"))
            memory.write(0x2000, (0x3001).to_bytes(8, "little"))
            memory.write(0x3000, (0x4001).to_bytes(8, "little"))
            memory.write(0x4008, (0x5001).to_bytes(8, "little"))
            memory.write(0x5234, b"translated")
            debugger = Debugger(_FakeMachine(memory))  # type: ignore[arg-type]
            self.assertEqual(debugger.virtual_to_physical(0x1234), 0x5234)
            self.assertEqual(debugger.read_virtual_memory(0x1234, 10), b"translated")

    def test_single_step_temporarily_disables_hardware_breakpoints(self) -> None:
        machine = _SingleStepMachine()
        debugger = Debugger(machine)  # type: ignore[arg-type]
        debugger.add_breakpoint(0x102BF)
        machine.vcpu.debug_configurations.clear()

        debugger.single_step()

        stepping, restored = machine.vcpu.debug_configurations
        self.assertEqual(stepping.control, KVM_GUESTDBG_ENABLE | KVM_GUESTDBG_SINGLESTEP)
        self.assertEqual(stepping.arch.debugreg[7], 0)
        self.assertEqual(
            restored.control,
            KVM_GUESTDBG_ENABLE | KVM_GUESTDBG_USE_HW_BP,
        )
        self.assertEqual(restored.arch.debugreg[0], 0x102BF)
        self.assertEqual(restored.arch.debugreg[7], 0x401)

    def test_continue_steps_over_hit_hardware_breakpoint(self) -> None:
        machine = _SingleStepMachine()
        debugger = Debugger(machine)  # type: ignore[arg-type]
        breakpoint = debugger.add_breakpoint(0x102BF)
        machine.last_exit = DebugExit(
            ExitKind.DEBUG,
            KVM_EXIT_DEBUG,
            1,
            0x102BF,
            1 << breakpoint.slot,
            0x401,
        )

        debugger.continue_execution()

        self.assertEqual(machine.resume_count, 2)
        self.assertIs(machine.state, VmState.PAUSED)

    def test_software_breakpoint_patches_and_restores_guest_memory(self) -> None:
        with GuestMemory(0x10000) as memory:
            memory.write(0x1234, b"\x90")
            machine = _SoftwareBreakpointMachine(memory, 0x1000)
            debugger = Debugger(machine)  # type: ignore[arg-type]

            breakpoint = debugger.add_software_breakpoint(0x1234)

            self.assertEqual(breakpoint.original_byte, 0x90)
            self.assertEqual(memory.read(0x1234, 1), b"\xcc")
            self.assertEqual(debugger.read_virtual_memory_without_breakpoints(0x1234, 1), b"\x90")
            self.assertEqual(
                machine.vcpu.debug_configurations[-1].control,
                KVM_GUESTDBG_ENABLE | KVM_GUESTDBG_USE_SW_BP,
            )

            debugger.remove_software_breakpoint(0x1234)

            self.assertEqual(memory.read(0x1234, 1), b"\x90")
            self.assertEqual(machine.vcpu.debug_configurations[-1].control, KVM_GUESTDBG_ENABLE)

    def test_continue_steps_over_hit_software_breakpoint_and_reinserts_it(self) -> None:
        with GuestMemory(0x10000) as memory:
            memory.write(0x1234, b"\x90")
            machine = _SoftwareBreakpointMachine(memory, 0x1000)
            debugger = Debugger(machine)  # type: ignore[arg-type]
            debugger.add_software_breakpoint(0x1234)
            machine.vcpu.regs.rip = 0x1235
            machine.last_exit = DebugExit(ExitKind.DEBUG, KVM_EXIT_DEBUG, 3, 0x1235, 0, 0)

            debugger.continue_execution()

            self.assertEqual(machine.vcpu.regs.rip, 0x1235)
            self.assertEqual(memory.read(0x1234, 1), b"\xcc")
            self.assertIs(machine.state, VmState.RUNNING)
            stepping = machine.vcpu.debug_configurations[-2]
            self.assertEqual(
                stepping.control,
                KVM_GUESTDBG_ENABLE | KVM_GUESTDBG_SINGLESTEP | KVM_GUESTDBG_USE_SW_BP,
            )
