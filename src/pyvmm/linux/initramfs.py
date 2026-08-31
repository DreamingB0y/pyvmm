"""Deterministic BusyBox initramfs builder using the `newc` CPIO format."""

from __future__ import annotations

import gzip
import stat
import struct
from dataclasses import dataclass
from pathlib import Path

from ..errors import ConfigurationError

INIT_SCRIPT = b"""#!/bin/sh
mount -t proc proc /proc
mount -t sysfs sysfs /sys
mount -t devtmpfs devtmpfs /dev 2>/dev/null || mount -t tmpfs tmpfs /dev
hostname pyvmm
printf 'nameserver 223.5.5.5\nnameserver 1.1.1.1\n' > /etc/resolv.conf
for tty in ttyS1 ttyS2 ttyS3; do
    if [ -c /dev/$tty ]; then
        setsid sh -c "
            exec </dev/$tty >/dev/$tty 2>&1
            echo PYVMM_TEST: SHELL_READY $tty
            exec cttyhack sh
        " &
    fi
done
exec </dev/ttyS0 >/dev/ttyS0 2>&1
echo PYVMM_TEST: INIT_STARTED
echo PYVMM_TEST: SHELL_READY
exec /bin/setsid /bin/cttyhack /bin/sh
"""

L2_TEST_INIT_SCRIPT = b"""#!/bin/sh
mount -t proc proc /proc
mount -t sysfs sysfs /sys
mount -t devtmpfs devtmpfs /dev 2>/dev/null || mount -t tmpfs tmpfs /dev
exec </dev/ttyS0 >/dev/ttyS0 2>&1
echo PYVMM_NESTED_TEST: L2_BOOTED
# The minimal test kernel deliberately has ACPI disabled.  A forced poweroff
# therefore only halts the CPUs and leaves kvmtool waiting forever.  Its i8042
# emulation does handle the legacy x86 reset request issued by `reboot -f`, so
# use that as the deterministic L2-to-L1 exit path.
reboot -f
while :; do sleep 3600; done
"""

L2_SHELL_INIT_SCRIPT = b"""#!/bin/sh
mount -t proc proc /proc
mount -t sysfs sysfs /sys
mount -t devtmpfs devtmpfs /dev 2>/dev/null || mount -t tmpfs tmpfs /dev
exec </dev/ttyS0 >/dev/ttyS0 2>&1
echo PYVMM_NESTED_TEST: L2_BOOTED
echo PYVMM_NESTED_TEST: L2_SHELL_READY
exec /bin/setsid /bin/cttyhack /bin/sh
"""

MANUAL_NESTED_INIT_SCRIPT = b"""#!/bin/sh
mount -t proc proc /proc
mount -t sysfs sysfs /sys
mount -t devtmpfs devtmpfs /dev 2>/dev/null || mount -t tmpfs tmpfs /dev
exec </dev/ttyS0 >/dev/ttyS0 2>&1
echo PYVMM_NESTED_TEST: MANUAL_L1_SHELL
exec /bin/setsid /bin/cttyhack /bin/sh
"""


@dataclass(frozen=True, slots=True)
class ArchiveEntry:
    name: str
    mode: int
    content: bytes = b""
    device_major: int = 0
    device_minor: int = 0


def _pad4(content: bytearray) -> None:
    content.extend(b"\0" * (-len(content) % 4))


def build_newc(entries: list[ArchiveEntry]) -> bytes:
    archive = bytearray()
    inode = 1
    for entry in [*entries, ArchiveEntry("TRAILER!!!", stat.S_IFREG)]:
        name = entry.name.encode() + b"\0"
        fields = (
            inode,
            entry.mode,
            0,
            0,
            1,
            0,
            len(entry.content),
            0,
            0,
            entry.device_major,
            entry.device_minor,
            len(name),
            0,
        )
        archive.extend(b"070701" + b"".join(f"{value:08x}".encode() for value in fields))
        archive.extend(name)
        _pad4(archive)
        archive.extend(entry.content)
        _pad4(archive)
        inode += 1
    return bytes(archive)


def _busybox_entries(executable: bytes, init_script: bytes) -> list[ArchiveEntry]:
    directories = ["bin", "sbin", "proc", "sys", "dev", "etc", "tmp"]
    entries = [ArchiveEntry(name, stat.S_IFDIR | 0o755) for name in directories]
    applets = (
        "sh",
        "mount",
        "hostname",
        "ip",
        "ping",
        "nslookup",
        "setsid",
        "cttyhack",
        "grep",
        "poweroff",
        "sleep",
    )
    entries.append(ArchiveEntry("bin/busybox", stat.S_IFREG | 0o755, executable))
    entries.extend(
        ArchiveEntry(f"bin/{applet}", stat.S_IFLNK | 0o777, b"busybox")
        for applet in applets
    )
    entries.extend(
        [
            ArchiveEntry("sbin/udhcpc", stat.S_IFLNK | 0o777, b"../bin/busybox"),
            ArchiveEntry("dev/console", stat.S_IFCHR | 0o600, device_major=5, device_minor=1),
            ArchiveEntry("dev/null", stat.S_IFCHR | 0o666, device_major=1, device_minor=3),
            ArchiveEntry("dev/ttyS0", stat.S_IFCHR | 0o600, device_major=4, device_minor=64),
            ArchiveEntry("init", stat.S_IFREG | 0o755, init_script),
        ]
    )
    return entries


def _read_file(path: Path, label: str) -> bytes:
    if not path.is_file():
        raise ConfigurationError(f"{label} is not a regular file: {path}")
    try:
        return path.read_bytes()
    except OSError as exc:
        raise ConfigurationError(f"cannot read {label} {path}: {exc}") from exc


def _require_static_x86_64_elf(content: bytes, path: Path, label: str) -> None:
    """Reject non-x86-64 and dynamically linked VMMs before sealing the archive."""
    if len(content) < 64 or content[:4] != b"\x7fELF":
        raise ConfigurationError(f"{label} is not an ELF executable: {path}")
    if content[4:6] != b"\x02\x01" or int.from_bytes(content[18:20], "little") != 62:
        raise ConfigurationError(f"{label} must be a little-endian x86-64 ELF: {path}")
    if int.from_bytes(content[16:18], "little") not in {2, 3}:
        raise ConfigurationError(f"{label} must be an executable or PIE ELF: {path}")
    program_offset = int.from_bytes(content[32:40], "little")
    program_size = int.from_bytes(content[54:56], "little")
    program_count = int.from_bytes(content[56:58], "little")
    if program_size < 56 or program_offset > len(content):
        raise ConfigurationError(f"{label} has a malformed ELF program header: {path}")
    has_load_segment = False
    for index in range(program_count):
        offset = program_offset + index * program_size
        if offset + program_size > len(content):
            raise ConfigurationError(f"{label} has a truncated ELF program header: {path}")
        program_type = struct.unpack_from("<I", content, offset)[0]
        has_load_segment |= program_type == 1  # PT_LOAD
        if program_type == 3:  # PT_INTERP
            raise ConfigurationError(
                f"{label} must be statically linked (PT_INTERP found): {path}"
            )
    if not has_load_segment:
        raise ConfigurationError(f"{label} has no loadable ELF segment: {path}")


def _write_archive(entries: list[ArchiveEntry], output: Path) -> None:
    archive = build_newc(entries)
    content = gzip.compress(archive, mtime=0) if output.suffix == ".gz" else archive
    try:
        output.write_bytes(content)
    except OSError as exc:
        raise ConfigurationError(f"cannot write initramfs {output}: {exc}") from exc


def build_busybox_initramfs(busybox: Path, output: Path) -> None:
    executable = _read_file(busybox, "BusyBox")
    _write_archive(_busybox_entries(executable, INIT_SCRIPT), output)


def build_nested_initramfs(
    busybox: Path,
    vmm: Path,
    vmm_kind: str,
    l2_kernel: Path,
    output: Path,
    l2_memory_mib: int = 128,
    l2_shell: bool = False,
) -> None:
    """Build an L1 archive that boots a marker-emitting L2 without a disk."""
    if vmm_kind not in {"kvmtool", "cloud-hypervisor"}:
        raise ConfigurationError(f"unsupported nested VMM kind: {vmm_kind}")
    if not 64 <= l2_memory_mib <= 2048:
        raise ConfigurationError("L2 memory must be between 64 and 2048 MiB")
    busybox_content = _read_file(busybox, "BusyBox")
    vmm_content = _read_file(vmm, "nested VMM")
    _require_static_x86_64_elf(busybox_content, busybox, "BusyBox")
    _require_static_x86_64_elf(vmm_content, vmm, "nested VMM")
    kernel_content = _read_file(l2_kernel, "L2 kernel")
    l2_init = L2_SHELL_INIT_SCRIPT if l2_shell else L2_TEST_INIT_SCRIPT
    l2_initramfs = build_newc(_busybox_entries(busybox_content, l2_init))

    common = (
        "--kernel /opt/nested/l2-bzImage "
        "--initrd /opt/nested/l2-initramfs.cpio "
    )
    if vmm_kind == "kvmtool":
        command = (
            f"/opt/nested/vmm run --cpus 1 --mem {l2_memory_mib} "
            f"--console serial --network mode=none {common}"
            "--params 'console=ttyS0 rdinit=/init panic=-1'"
        )
    else:
        command = (
            f"/opt/nested/vmm {common}--cpus boot=1 --memory size={l2_memory_mib}M "
            "--console off --serial tty "
            "--cmdline 'console=ttyS0 rdinit=/init panic=-1'"
        )
    init_script = f"""#!/bin/sh
mount -t proc proc /proc
mount -t sysfs sysfs /sys
mount -t devtmpfs devtmpfs /dev 2>/dev/null || mount -t tmpfs tmpfs /dev
exec </dev/ttyS0 >/dev/ttyS0 2>&1
echo PYVMM_NESTED_TEST: L1_STARTED
if ! test -c /dev/kvm || ! test -r /dev/kvm || ! test -w /dev/kvm; then
    echo PYVMM_NESTED_TEST: FAIL_NO_KVM
    exec /bin/sh
fi
if ! grep -qE '(^| )(vmx|svm)( |$)' /proc/cpuinfo; then
    echo PYVMM_NESTED_TEST: FAIL_NO_VMX_SVM
    exec /bin/sh
fi
echo PYVMM_NESTED_TEST: STARTING_L2
{command}
status=$?
if test "$status" -eq 0; then
    echo PYVMM_NESTED_TEST: L2_EXITED_CLEANLY
    poweroff -f
fi
echo PYVMM_NESTED_TEST: FAIL_VMM_EXIT_$status
exec /bin/sh
""".encode()
    entries = _busybox_entries(busybox_content, init_script)
    entries.extend(
        [
            ArchiveEntry("opt", stat.S_IFDIR | 0o755),
            ArchiveEntry("opt/nested", stat.S_IFDIR | 0o755),
            ArchiveEntry(
                "manual-init", stat.S_IFREG | 0o755, MANUAL_NESTED_INIT_SCRIPT
            ),
            ArchiveEntry("opt/nested/vmm", stat.S_IFREG | 0o755, vmm_content),
            ArchiveEntry("opt/nested/l2-bzImage", stat.S_IFREG | 0o644, kernel_content),
            ArchiveEntry(
                "opt/nested/l2-initramfs.cpio", stat.S_IFREG | 0o644, l2_initramfs
            ),
        ]
    )
    _write_archive(entries, output)
