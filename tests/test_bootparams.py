import unittest

from pyvmm.errors import ImageFormatError
from pyvmm.linux.bios import BIOS_PORTS, BIOS_STUB_GPA, BIOS_STUB_SIZE
from pyvmm.linux.bootparams import COMMAND_LINE_GPA, SETUP_GPA, load_linux
from pyvmm.linux.bzimage import BzImage
from pyvmm.memory import GuestMemory
from tests.test_bzimage import make_image


class BootParamsTests(unittest.TestCase):
    def test_loads_all_boot_objects(self) -> None:
        with GuestMemory(128 << 20) as memory:
            layout = load_linux(memory, BzImage.parse(make_image()), "console=ttyS0", b"initrd")
            self.assertEqual(memory.read(COMMAND_LINE_GPA, 14), b"console=ttyS0\0")
            image = BzImage.parse(make_image())
            self.assertEqual(memory.read(SETUP_GPA + 0x2D0, 64), image.setup[0x2D0:0x310])
            self.assertIsNotNone(layout.initrd_gpa)
            assert layout.initrd_gpa is not None
            self.assertEqual(memory.read(layout.initrd_gpa, 6), b"initrd")

    def test_installs_bios_interrupt_stubs(self) -> None:
        with GuestMemory(128 << 20) as memory:
            load_linux(memory, BzImage.parse(make_image()), "quiet")
            for interrupt, port in BIOS_PORTS.items():
                vector = memory.read(interrupt * 4, 4)
                stub_gpa = int.from_bytes(vector[:2], "little")
                self.assertEqual(stub_gpa, BIOS_STUB_GPA + interrupt * BIOS_STUB_SIZE)
                expected = (
                    bytes((0x66, 0x52, 0x66, 0xBA))
                    + port.to_bytes(4, "little")
                    + bytes((0xEE, 0x66, 0x5A, 0xCF))
                )
                self.assertEqual(memory.read(stub_gpa, len(expected)), expected)

    def test_rejects_oversize_command_line(self) -> None:
        with GuestMemory(128 << 20) as memory:
            with self.assertRaises(ImageFormatError):
                load_linux(memory, BzImage.parse(make_image()), "x" * 2048)

    def test_uses_relocatable_kernel_preferred_address(self) -> None:
        content = bytearray(make_image())
        content[0x206:0x208] = (0x020A).to_bytes(2, "little")
        content[0x230:0x234] = (16 << 20).to_bytes(4, "little")
        content[0x234] = 1
        content[0x258:0x260] = (16 << 20).to_bytes(8, "little")
        content[0x260:0x264] = (8 << 20).to_bytes(4, "little")
        with GuestMemory(128 << 20) as memory:
            layout = load_linux(memory, BzImage.parse(bytes(content)), "quiet")
            self.assertEqual(layout.kernel_gpa, 16 << 20)
