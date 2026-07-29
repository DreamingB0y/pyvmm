"""Parser for the x86 Linux boot protocol setup header."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..errors import ImageFormatError

BOOT_FLAG_OFFSET = 0x1FE
HEADER_MAGIC_OFFSET = 0x202
PROTOCOL_VERSION_OFFSET = 0x206
SETUP_SECTS_OFFSET = 0x1F1
INITRD_ADDR_MAX_OFFSET = 0x22C
CMDLINE_SIZE_OFFSET = 0x238
MINIMUM_HEADER_SIZE = 0x23C
MINIMUM_PROTOCOL = 0x0203


def _u16(image: bytes, offset: int) -> int:
    return int.from_bytes(image[offset : offset + 2], "little")


def _u32(image: bytes, offset: int) -> int:
    return int.from_bytes(image[offset : offset + 4], "little")


def _u64(image: bytes, offset: int) -> int:
    return int.from_bytes(image[offset : offset + 8], "little")


@dataclass(frozen=True, slots=True)
class BzImageHeader:
    setup_sects: int
    protocol_version: int
    initrd_addr_max: int
    command_line_size: int
    kernel_alignment: int
    relocatable: bool
    preferred_address: int
    init_size: int

    @property
    def setup_size(self) -> int:
        return (self.setup_sects + 1) * 512


@dataclass(frozen=True, slots=True)
class BzImage:
    content: bytes
    header: BzImageHeader

    @classmethod
    def parse(cls, content: bytes) -> BzImage:
        if len(content) < MINIMUM_HEADER_SIZE:
            raise ImageFormatError(
                f"bzImage is truncated: {len(content)} bytes, need at least {MINIMUM_HEADER_SIZE}"
            )
        if _u16(content, BOOT_FLAG_OFFSET) != 0xAA55:
            raise ImageFormatError("bzImage has an invalid boot flag (expected 0xaa55)")
        if content[HEADER_MAGIC_OFFSET : HEADER_MAGIC_OFFSET + 4] != b"HdrS":
            raise ImageFormatError("bzImage has an invalid setup header magic (expected HdrS)")
        version = _u16(content, PROTOCOL_VERSION_OFFSET)
        if version < MINIMUM_PROTOCOL:
            raise ImageFormatError(
                f"Linux boot protocol 0x{version:04x} is unsupported; "
                f"need at least 0x{MINIMUM_PROTOCOL:04x}"
            )
        setup_sects = content[SETUP_SECTS_OFFSET] or 4
        setup_size = (setup_sects + 1) * 512
        if setup_size >= len(content):
            raise ImageFormatError(
                f"bzImage setup occupies {setup_size} bytes but image is only {len(content)} bytes"
            )
        initrd_addr_max = _u32(content, INITRD_ADDR_MAX_OFFSET) or 0x37FFFFFF
        command_line_size = _u32(content, CMDLINE_SIZE_OFFSET) if version >= 0x0206 else 255
        command_line_size = command_line_size or 255
        return cls(
            bytes(content),
            BzImageHeader(
                setup_sects,
                version,
                initrd_addr_max,
                command_line_size,
                _u32(content, 0x230),
                bool(content[0x234]),
                _u64(content, 0x258) if version >= 0x020A else 0,
                _u32(content, 0x260) if version >= 0x020A else 0,
            ),
        )

    @classmethod
    def from_file(cls, path: Path) -> BzImage:
        try:
            return cls.parse(path.read_bytes())
        except OSError as exc:
            raise ImageFormatError(f"cannot read kernel image {path}: {exc}") from exc

    @property
    def setup(self) -> bytes:
        return self.content[: self.header.setup_size]

    @property
    def payload(self) -> bytes:
        return self.content[self.header.setup_size :]
