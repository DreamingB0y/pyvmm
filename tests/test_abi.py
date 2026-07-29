import ctypes
import unittest

from pyvmm.kvm.abi import (
    KVM_GET_REGS,
    KVM_RUN,
    KVM_SET_GUEST_DEBUG,
    KVM_SET_USER_MEMORY_REGION,
    KvmDtable,
    KvmGuestDebug,
    KvmRegs,
    KvmRunDebug,
    KvmRunFailEntry,
    KvmRunInternalError,
    KvmRunMmio,
    KvmSegment,
    KvmSregs,
    KvmUserspaceMemoryRegion,
)


class AbiTests(unittest.TestCase):
    def test_x86_structure_sizes(self) -> None:
        self.assertEqual(ctypes.sizeof(KvmUserspaceMemoryRegion), 32)
        self.assertEqual(ctypes.sizeof(KvmRegs), 144)
        self.assertEqual(ctypes.sizeof(KvmSegment), 24)
        self.assertEqual(ctypes.sizeof(KvmDtable), 16)
        self.assertEqual(ctypes.sizeof(KvmSregs), 312)
        self.assertEqual(ctypes.sizeof(KvmGuestDebug), 72)
        self.assertEqual(ctypes.sizeof(KvmRunDebug), 32)
        self.assertEqual(ctypes.sizeof(KvmRunMmio), 24)
        self.assertEqual(ctypes.sizeof(KvmRunFailEntry), 16)
        self.assertEqual(ctypes.sizeof(KvmRunInternalError), 136)

    def test_ioctl_numbers(self) -> None:
        self.assertEqual(KVM_RUN, 0xAE80)
        self.assertEqual(KVM_GET_REGS, 0x8090AE81)
        self.assertEqual(KVM_SET_USER_MEMORY_REGION, 0x4020AE46)
        self.assertEqual(KVM_SET_GUEST_DEBUG, 0x4048AE9B)
