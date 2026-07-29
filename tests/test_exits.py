import ctypes
import unittest

from pyvmm.events import DebugExit, ExitKind
from pyvmm.kvm.abi import KvmRunDebug, KvmRunHeader, KvmRunMmio, structure_bytes
from pyvmm.kvm.constants import KVM_EXIT_DEBUG
from pyvmm.kvm.exits import decode_exit
from pyvmm.kvm.vcpu import KvmVcpu


class ExitDecodeTests(unittest.TestCase):
    def test_decode_debug_exit_payload(self) -> None:
        header = KvmRunHeader(exit_reason=KVM_EXIT_DEBUG)
        payload = KvmRunDebug(exception=1, pc=0xFFFF800012345678, dr6=0xFFFF0FF1, dr7=0x401)
        run_mapping = bytearray(structure_bytes(header) + structure_bytes(payload))

        event = decode_exit(run_mapping)  # type: ignore[arg-type]

        self.assertEqual(
            event,
            DebugExit(
                ExitKind.DEBUG,
                KVM_EXIT_DEBUG,
                1,
                0xFFFF800012345678,
                0xFFFF0FF1,
                0x401,
            ),
        )
        self.assertEqual(ctypes.sizeof(KvmRunDebug), 32)

    def test_complete_mmio_read_writes_kvm_run_payload(self) -> None:
        header = KvmRunHeader()
        payload = KvmRunMmio(phys_addr=0xD0000000, length=4, is_write=0)
        run_mapping = bytearray(structure_bytes(header) + structure_bytes(payload))
        vcpu = object.__new__(KvmVcpu)
        vcpu._run = run_mapping  # type: ignore[assignment]

        vcpu.complete_mmio_read(b"virt")

        completed = KvmRunMmio.from_buffer_copy(run_mapping, ctypes.sizeof(KvmRunHeader))
        self.assertEqual(bytes(completed.data[:4]), b"virt")


if __name__ == "__main__":
    unittest.main()
