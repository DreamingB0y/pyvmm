import unittest

from pyvmm.debug.engine import Debugger
from pyvmm.kvm.abi import KvmGuestDebug, KvmSregs
from pyvmm.kvm.constants import (
    KVM_GUESTDBG_ENABLE,
    KVM_GUESTDBG_SINGLESTEP,
    KVM_GUESTDBG_USE_HW_BP,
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

    def resume(self) -> None:
        # Model a KVM single-step exit synchronously for this unit test.
        self.state = VmState.PAUSED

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
