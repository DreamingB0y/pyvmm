"""Validated VMM configuration."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .errors import ConfigurationError

DEFAULT_COMMAND_LINE = (
    "console=ttyS0,115200 earlycon=uart8250,io,0x3f8,115200n8 "
    "nosmp noapic acpi=off pci=off rdinit=/init panic=-1"
)


def parse_memory_size(value: str) -> int:
    """Parse a byte count with an optional K/M/G binary suffix."""
    normalized = value.strip().upper()
    multipliers = {"K": 1 << 10, "M": 1 << 20, "G": 1 << 30}
    multiplier = 1
    if normalized and normalized[-1] in multipliers:
        multiplier = multipliers[normalized[-1]]
        normalized = normalized[:-1]
    try:
        amount = int(normalized, 0)
    except ValueError as exc:
        raise ConfigurationError(f"invalid memory size: {value!r}") from exc
    if amount <= 0:
        raise ConfigurationError("memory size must be positive")
    return amount * multiplier


def parse_mac_address(value: str) -> bytes:
    """Parse a six-octet unicast Ethernet address."""
    parts = value.split(":")
    try:
        address = bytes(int(part, 16) for part in parts)
    except (ValueError, OverflowError) as exc:
        raise ConfigurationError(f"invalid MAC address: {value!r}") from exc
    if len(parts) != 6 or any(len(part) != 2 for part in parts) or len(address) != 6:
        raise ConfigurationError(f"invalid MAC address: {value!r}")
    if address[0] & 1:
        raise ConfigurationError("network MAC address must be unicast")
    if not any(address):
        raise ConfigurationError("network MAC address cannot be all zeroes")
    return address


@dataclass(frozen=True, slots=True)
class VmConfig:
    kernel: Path
    initrd: Path | None = None
    vmlinux: Path | None = None
    memory_size: int = 256 << 20
    command_line: str = DEFAULT_COMMAND_LINE
    tap_name: str | None = None
    mac_address: bytes = b"\x52\x54\x00\x12\x34\x56"
    nested: bool = False

    def validate(self) -> None:
        if not 128 << 20 <= self.memory_size <= 3 << 30:
            raise ConfigurationError("guest memory must be between 128M and 3G")
        if "\x00" in self.command_line:
            raise ConfigurationError("kernel command line contains a NUL byte")
        if len(self.command_line.encode()) + 1 > 4096:
            raise ConfigurationError("kernel command line is larger than 4096 bytes")
        if self.tap_name is not None:
            try:
                encoded_tap = self.tap_name.encode("ascii")
            except UnicodeEncodeError as exc:
                raise ConfigurationError("TAP interface name must be ASCII") from exc
            if not 0 < len(encoded_tap) < 16:
                raise ConfigurationError("TAP interface name must contain 1 to 15 ASCII bytes")
        if len(self.mac_address) != 6 or self.mac_address[0] & 1 or not any(self.mac_address):
            raise ConfigurationError("network MAC address must be a non-zero unicast address")
        image_paths = (("kernel", self.kernel), ("initrd", self.initrd), ("vmlinux", self.vmlinux))
        for label, path in image_paths:
            if path is not None and not path.is_file():
                raise ConfigurationError(f"{label} is not a regular file: {path}")
