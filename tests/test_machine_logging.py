import io
import types
import unittest

from pyvmm.events import DebugExit, ExitKind
from pyvmm.kvm.constants import KVM_EXIT_DEBUG
from pyvmm.machine import Machine


class _FakeVcpu:
    def get_regs(self) -> object:
        return types.SimpleNamespace(rip=0x1234, rsp=0x2000, rflags=0x202)

    def get_sregs(self) -> object:
        return types.SimpleNamespace(cs=types.SimpleNamespace(selector=0x10))


class MachineExitLoggingTests(unittest.TestCase):
    def test_hardware_breakpoint_log_identifies_slot_and_address(self) -> None:
        machine = object.__new__(Machine)
        machine._vcpu = _FakeVcpu()  # type: ignore[assignment]
        event = DebugExit(ExitKind.DEBUG, KVM_EXIT_DEBUG, 1, 0x1234, 1 << 2, 0x410)
        output = io.StringIO()
        machine._vm_exit_log = output

        machine._log_vm_exit(event)

        line = output.getvalue()
        self.assertIn("reason=KVM_EXIT_DEBUG(4)", line)
        self.assertIn("cause=hardware-breakpoint", line)
        self.assertIn("breakpoint_slots=2", line)
        self.assertIn("breakpoint_address=0x0000000000001234", line)
        self.assertIn("exception=1", line)
        self.assertIn("dr6=0x0000000000000004", line)
        self.assertIn("dr7=0x0000000000000410", line)
        self.assertIn("cs:rip=0010:0000000000001234", line)


if __name__ == "__main__":
    unittest.main()
