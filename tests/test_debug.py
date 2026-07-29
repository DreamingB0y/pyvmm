import unittest

from pyvmm.debug.engine import Debugger
from pyvmm.kvm.abi import KvmSregs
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
