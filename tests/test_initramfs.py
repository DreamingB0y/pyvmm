import gzip
import stat
import tempfile
import unittest
from pathlib import Path

from pyvmm.errors import ConfigurationError
from pyvmm.linux.initramfs import (
    ArchiveEntry,
    build_busybox_initramfs,
    build_nested_initramfs,
    build_newc,
)


def _static_x86_64_elf() -> bytes:
    content = bytearray(120)
    content[:6] = b"\x7fELF\x02\x01"
    content[16:18] = (2).to_bytes(2, "little")
    content[18:20] = (62).to_bytes(2, "little")
    content[32:40] = (64).to_bytes(8, "little")
    content[54:56] = (56).to_bytes(2, "little")
    content[56:58] = (1).to_bytes(2, "little")
    content[64:68] = (1).to_bytes(4, "little")
    return bytes(content)


class InitramfsTests(unittest.TestCase):
    def test_newc_is_padded_and_terminated(self) -> None:
        archive = build_newc([ArchiveEntry("hello", stat.S_IFREG | 0o644, b"world")])
        self.assertTrue(archive.startswith(b"070701"))
        self.assertIn(b"TRAILER!!!\0", archive)
        self.assertEqual(len(archive) % 4, 0)

    def test_gzip_build_is_reproducible(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            busybox = root / "busybox"
            first = root / "first.gz"
            second = root / "second.gz"
            busybox.write_bytes(_static_x86_64_elf())
            build_busybox_initramfs(busybox, first)
            build_busybox_initramfs(busybox, second)
            self.assertEqual(first.read_bytes(), second.read_bytes())
            archive = gzip.decompress(first.read_bytes())
            self.assertIn(b"PYVMM_TEST: SHELL_READY", archive)
            self.assertIn(b"nameserver 223.5.5.5", archive)
            self.assertIn(b"nameserver 1.1.1.1", archive)
            network_applets = (b"bin/ip\0", b"bin/ping\0", b"bin/nslookup\0", b"sbin/udhcpc\0")
            for applet in network_applets:
                self.assertIn(applet, archive)
            self.assertIn(b"bin/setsid\0", archive)
            self.assertIn(b"bin/cttyhack\0", archive)
            self.assertIn(b"exec /bin/setsid /bin/cttyhack /bin/sh", archive)
            self.assertIn(b"for tty in ttyS1 ttyS2 ttyS3", archive)
            self.assertIn(b"exec cttyhack sh", archive)

    def test_nested_archive_contains_vmm_l2_and_markers(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            busybox = root / "busybox"
            vmm = root / "lkvm"
            kernel = root / "bzImage"
            output = root / "nested.cpio"
            busybox.write_bytes(_static_x86_64_elf())
            vmm.write_bytes(_static_x86_64_elf())
            kernel.write_bytes(b"fake-bzImage")

            build_nested_initramfs(busybox, vmm, "kvmtool", kernel, output)

            archive = output.read_bytes()
            self.assertIn(b"opt/nested/vmm\0", archive)
            self.assertIn(b"opt/nested/l2-bzImage\0", archive)
            self.assertIn(b"opt/nested/l2-initramfs.cpio\0", archive)
            self.assertIn(b"manual-init\0", archive)
            self.assertIn(b"PYVMM_NESTED_TEST: MANUAL_L1_SHELL", archive)
            self.assertIn(b"PYVMM_NESTED_TEST: L1_STARTED", archive)
            self.assertIn(b"PYVMM_NESTED_TEST: L2_BOOTED", archive)
            self.assertIn(b"reboot -f", archive)
            self.assertIn(b"/opt/nested/vmm run --cpus 1 --mem 128", archive)
            self.assertIn(b"--network mode=none", archive)

            cloud_output = root / "nested-cloud.cpio"
            build_nested_initramfs(
                busybox, vmm, "cloud-hypervisor", kernel, cloud_output, 192
            )
            cloud_archive = cloud_output.read_bytes()
            self.assertIn(b"--memory size=192M", cloud_archive)
            self.assertIn(b"--console off --serial tty", cloud_archive)

            shell_output = root / "nested-shell.cpio"
            build_nested_initramfs(
                busybox, vmm, "kvmtool", kernel, shell_output, l2_shell=True
            )
            shell_archive = shell_output.read_bytes()
            self.assertIn(b"PYVMM_NESTED_TEST: L2_BOOTED", shell_archive)
            self.assertIn(b"PYVMM_NESTED_TEST: L2_SHELL_READY", shell_archive)
            self.assertIn(b"exec /bin/setsid /bin/cttyhack /bin/sh", shell_archive)
            self.assertNotIn(b"reboot -f", shell_archive)

    def test_nested_archive_rejects_dynamic_vmm(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            busybox = root / "busybox"
            vmm = root / "vmm"
            kernel = root / "bzImage"
            output = root / "nested.cpio"
            busybox.write_bytes(_static_x86_64_elf())
            dynamic = bytearray(_static_x86_64_elf())
            dynamic[56:58] = (2).to_bytes(2, "little")
            dynamic.extend((3).to_bytes(4, "little") + bytes(52))
            vmm.write_bytes(dynamic)
            kernel.write_bytes(b"kernel")

            with self.assertRaisesRegex(ConfigurationError, "statically linked"):
                build_nested_initramfs(busybox, vmm, "cloud-hypervisor", kernel, output)
