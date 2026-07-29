import unittest

from pyvmm.errors import ImageFormatError
from pyvmm.linux.bzimage import BzImage


def make_image() -> bytes:
    image = bytearray(3072)
    image[0x1F1] = 4
    image[0x1FE:0x200] = (0xAA55).to_bytes(2, "little")
    image[0x202:0x206] = b"HdrS"
    image[0x206:0x208] = (0x0206).to_bytes(2, "little")
    image[0x22C:0x230] = (0x37FFFFFF).to_bytes(4, "little")
    image[0x238:0x23C] = (2048).to_bytes(4, "little")
    image[2560:] = b"K" * 512
    return bytes(image)


class BzImageTests(unittest.TestCase):
    def test_parse_and_split(self) -> None:
        image = BzImage.parse(make_image())
        self.assertEqual(len(image.setup), 2560)
        self.assertEqual(image.payload, b"K" * 512)

    def test_rejects_truncation_and_magic(self) -> None:
        with self.assertRaises(ImageFormatError):
            BzImage.parse(b"short")
        content = bytearray(make_image())
        content[0x202] = 0
        with self.assertRaises(ImageFormatError):
            BzImage.parse(bytes(content))
