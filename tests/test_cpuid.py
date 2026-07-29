import struct
import unittest

from pyvmm.errors import KvmError
from pyvmm.kvm.cpuid import configure_nested_virtualization, nested_virtualization_mode


def _cpuid(*entries: tuple[int, int]) -> bytearray:
    table = bytearray(8 + len(entries) * 40)
    table[:4] = len(entries).to_bytes(4, "little")
    for index, (function, ecx) in enumerate(entries):
        struct.pack_into("<10I", table, 8 + index * 40, function, 0, 0, 0, 0, ecx, 0, 0, 0, 0)
    return table


class CpuidTests(unittest.TestCase):
    def test_detects_vmx_and_svm(self) -> None:
        self.assertEqual(nested_virtualization_mode(_cpuid((1, 1 << 5))), "vmx")
        self.assertEqual(
            nested_virtualization_mode(_cpuid((0x80000001, 1 << 2))),
            "svm",
        )

    def test_opt_out_clears_virtualization_features_only(self) -> None:
        cpuid = _cpuid((1, (1 << 5) | (1 << 12)), (0x80000001, (1 << 2) | (1 << 5)))

        self.assertIsNone(configure_nested_virtualization(cpuid, False))

        self.assertIsNone(nested_virtualization_mode(cpuid))
        first = struct.unpack_from("<10I", cpuid, 8)
        extended = struct.unpack_from("<10I", cpuid, 48)
        self.assertEqual(first[5], 1 << 12)
        self.assertEqual(extended[5], 1 << 5)

    def test_opt_in_preserves_supported_interface(self) -> None:
        cpuid = _cpuid((1, 1 << 5))

        self.assertEqual(configure_nested_virtualization(cpuid, True), "vmx")
        self.assertEqual(nested_virtualization_mode(cpuid), "vmx")

    def test_rejects_malformed_table(self) -> None:
        with self.assertRaises(KvmError):
            nested_virtualization_mode(bytearray(7))


if __name__ == "__main__":
    unittest.main()
