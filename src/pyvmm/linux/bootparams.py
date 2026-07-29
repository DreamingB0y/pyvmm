"""Place a parsed bzImage, command line, and initramfs in guest memory."""

from __future__ import annotations

from dataclasses import dataclass

from ..errors import ImageFormatError
from ..memory import GuestMemory, align_down, ranges_overlap
from .bzimage import BzImage
from .bios import install_bios_stubs

SETUP_GPA = 0x00010000
COMMAND_LINE_GPA = 0x00020000
KERNEL_GPA = 0x00100000


@dataclass(frozen=True, slots=True)
class LinuxBootLayout:
    setup_gpa: int
    setup_size: int
    command_line_gpa: int
    command_line_size: int
    kernel_gpa: int
    kernel_size: int
    initrd_gpa: int | None
    initrd_size: int


def _put_u16(target: bytearray, offset: int, value: int) -> None:
    target[offset : offset + 2] = value.to_bytes(2, "little")


def _put_u32(target: bytearray, offset: int, value: int) -> None:
    target[offset : offset + 4] = value.to_bytes(4, "little")


def load_linux(
    memory: GuestMemory,
    image: BzImage,
    command_line: str,
    initrd: bytes | None = None,
) -> LinuxBootLayout:
    """Validate and install Linux direct-boot objects into guest physical memory."""
    command_bytes = command_line.encode("utf-8") + b"\0"
    if len(command_bytes) > image.header.command_line_size:
        raise ImageFormatError(
            f"kernel command line is {len(command_bytes)} bytes; "
            f"image permits {image.header.command_line_size}"
        )
    setup = bytearray(image.setup)
    if len(setup) > COMMAND_LINE_GPA - SETUP_GPA:
        raise ImageFormatError("bzImage setup overlaps the kernel command line area")
    kernel_gpa = KERNEL_GPA
    preferred = image.header.preferred_address
    alignment = image.header.kernel_alignment
    required_size = max(len(image.payload), image.header.init_size)
    if (
        image.header.relocatable
        and preferred
        and preferred <= 0xFFFFFFFF
        and (not alignment or preferred % alignment == 0)
        and required_size <= memory.size - preferred
    ):
        kernel_gpa = preferred
    if len(image.payload) > memory.size - kernel_gpa:
        raise ImageFormatError("compressed kernel payload does not fit in guest memory")

    initrd_content = initrd or b""
    initrd_gpa: int | None = None
    if initrd_content:
        highest_end = min(memory.size, image.header.initrd_addr_max + 1)
        if len(initrd_content) > highest_end:
            raise ImageFormatError("initramfs is larger than its permitted address range")
        initrd_gpa = align_down(highest_end - len(initrd_content), 4096)
        if initrd_gpa < kernel_gpa or ranges_overlap(
            kernel_gpa, required_size, initrd_gpa, len(initrd_content)
        ):
            raise ImageFormatError("initramfs does not fit above the kernel without overlap")

    # setup_header fields documented by Documentation/x86/boot.rst.
    setup[0x210] = 0xFF  # type_of_loader: undefined external loader
    setup[0x211] |= 0x80  # CAN_USE_HEAP
    _put_u16(setup, 0x1FA, 0xFFFF)  # normal VGA mode, no interactive mode prompt
    _put_u16(setup, 0x224, 0xFE00)  # heap_end_ptr relative to setup segment
    _put_u32(setup, 0x228, COMMAND_LINE_GPA)
    _put_u32(setup, 0x214, kernel_gpa)
    _put_u32(setup, 0x218, 0)
    _put_u32(setup, 0x21C, 0)
    if initrd_gpa is not None:
        _put_u32(setup, 0x218, initrd_gpa)
        _put_u32(setup, 0x21C, len(initrd_content))

    install_bios_stubs(memory)
    memory.write(SETUP_GPA, setup)
    memory.write(COMMAND_LINE_GPA, command_bytes)
    memory.write(kernel_gpa, image.payload)
    if initrd_gpa is not None:
        memory.write(initrd_gpa, initrd_content)
    return LinuxBootLayout(
        SETUP_GPA,
        len(setup),
        COMMAND_LINE_GPA,
        len(command_bytes),
        kernel_gpa,
        len(image.payload),
        initrd_gpa,
        len(initrd_content),
    )
