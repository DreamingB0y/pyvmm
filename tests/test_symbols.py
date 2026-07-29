import struct
import tempfile
import unittest
from pathlib import Path

from pyvmm.linux.symbols import SymbolTable


def make_elf() -> bytes:
    content = bytearray(0x240)
    ident = b"\x7fELF\x02\x01\x01" + b"\0" * 9
    elf_header = (ident, 2, 62, 1, 0, 0, 0x180, 0, 64, 0, 0, 64, 3, 0)
    struct.pack_into("<16sHHIQQQIHHHHHH", content, 0, *elf_header)
    strings = b"\0start_kernel\0object\0"
    content[0x80 : 0x80 + len(strings)] = strings
    struct.pack_into("<IBBHQQ", content, 0xC0 + 24, 1, 0x12, 0, 1, 0xFFFFFFFF81000000, 42)
    struct.pack_into("<IBBHQQ", content, 0xC0 + 48, 14, 0x11, 0, 1, 0xFFFFFFFF81000100, 8)
    # strtab and symtab section headers
    struct.pack_into("<IIQQQQIIQQ", content, 0x180 + 64, 0, 3, 0, 0, 0x80, len(strings), 0, 0, 1, 0)
    struct.pack_into("<IIQQQQIIQQ", content, 0x180 + 128, 0, 2, 0, 0, 0xC0, 72, 1, 0, 8, 24)
    return bytes(content)


class SymbolTests(unittest.TestCase):
    def test_lookup_by_name_and_address(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "vmlinux"
            path.write_bytes(make_elf())
            table = SymbolTable.from_elf(path)
        symbol = table.by_name("start_kernel")
        self.assertEqual(symbol.address, 0xFFFFFFFF81000000)
        self.assertEqual(table.at_or_before(symbol.address + 3), symbol)
