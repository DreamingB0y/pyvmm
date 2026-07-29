import unittest

from pyvmm.errors import GuestMemoryError
from pyvmm.memory import GuestMemory, align_down, align_up, ranges_overlap


class MemoryTests(unittest.TestCase):
    def test_alignment_and_overlap(self) -> None:
        self.assertEqual(align_up(0x1001, 0x1000), 0x2000)
        self.assertEqual(align_down(0x1FFF, 0x1000), 0x1000)
        self.assertTrue(ranges_overlap(0, 10, 9, 2))
        self.assertFalse(ranges_overlap(0, 10, 10, 2))

    def test_bounds_checked_access(self) -> None:
        with GuestMemory(4096) as memory:
            memory.write(100, b"abc")
            self.assertEqual(memory.read(100, 3), b"abc")
            with self.assertRaises(GuestMemoryError):
                memory.read(4095, 2)
