"""Dependency-free ELF64 symbol table reader."""

from __future__ import annotations

import bisect
import struct
from dataclasses import dataclass
from pathlib import Path

from ..errors import ImageFormatError


@dataclass(frozen=True, order=True, slots=True)
class Symbol:
    address: int
    name: str
    size: int = 0


class SymbolTable:
    def __init__(self, symbols: list[Symbol]) -> None:
        self._symbols = sorted(symbols)
        self._addresses = [symbol.address for symbol in self._symbols]
        self._by_name = {symbol.name: symbol for symbol in self._symbols}

    @classmethod
    def from_elf(cls, path: Path) -> SymbolTable:
        try:
            content = path.read_bytes()
        except OSError as exc:
            raise ImageFormatError(f"cannot read ELF file {path}: {exc}") from exc
        if len(content) < 64 or content[:4] != b"\x7fELF":
            raise ImageFormatError("vmlinux is not an ELF file")
        if content[4] != 2 or content[5] != 1:
            raise ImageFormatError("only little-endian ELF64 vmlinux files are supported")
        section_offset = struct.unpack_from("<Q", content, 40)[0]
        section_size, section_count = struct.unpack_from("<HH", content, 58)
        if section_size < 64 or section_offset + section_size * section_count > len(content):
            raise ImageFormatError("ELF section table is truncated")
        sections = [
            struct.unpack_from("<IIQQQQIIQQ", content, section_offset + index * section_size)
            for index in range(section_count)
        ]
        symbols: list[Symbol] = []
        for section in sections:
            section_type = section[1]
            file_offset = section[4]
            size = section[5]
            link = section[6]
            entry_size = section[9]
            if section_type not in {2, 11} or entry_size < 24 or link >= len(sections):
                continue
            string_section = sections[link]
            strings = content[string_section[4] : string_section[4] + string_section[5]]
            if file_offset + size > len(content):
                raise ImageFormatError("ELF symbol table is truncated")
            for offset in range(file_offset, file_offset + size, entry_size):
                name_offset, info, _other, _shndx, value, symbol_size = struct.unpack_from(
                    "<IBBHQQ", content, offset
                )
                if value == 0 or info & 0xF not in {1, 2} or name_offset >= len(strings):
                    continue
                end = strings.find(b"\0", name_offset)
                if end < 0:
                    continue
                name = strings[name_offset:end].decode("utf-8", "replace")
                if name:
                    symbols.append(Symbol(value, name, symbol_size))
        if not symbols:
            raise ImageFormatError("vmlinux contains no usable symbols")
        return cls(symbols)

    def by_name(self, name: str) -> Symbol:
        try:
            return self._by_name[name]
        except KeyError as exc:
            raise ImageFormatError(f"symbol not found: {name}") from exc

    def at_or_before(self, address: int) -> Symbol | None:
        index = bisect.bisect_right(self._addresses, address) - 1
        return self._symbols[index] if index >= 0 else None
