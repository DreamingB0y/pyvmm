import unittest
from pathlib import Path

from pyvmm.cli import build_parser
from pyvmm.config import VmConfig, parse_mac_address, parse_memory_size
from pyvmm.errors import ConfigurationError


class ConfigTests(unittest.TestCase):
    def test_memory_suffixes(self) -> None:
        self.assertEqual(parse_memory_size("256M"), 256 << 20)
        self.assertEqual(parse_memory_size("0x1000"), 4096)
        with self.assertRaises(ConfigurationError):
            parse_memory_size("many")

    def test_vm_exit_log_argument(self) -> None:
        arguments = build_parser().parse_args(
            ["run", "--kernel", "bzImage", "--vm-exit-log", "vm-exits.log"]
        )
        self.assertEqual(str(arguments.vm_exit_log), "vm-exits.log")

    def test_shell_port_argument(self) -> None:
        arguments = build_parser().parse_args(
            ["run", "--kernel", "bzImage", "--shell-port", "2323"]
        )
        self.assertEqual(arguments.shell_port, 2323)
        with self.assertRaises(SystemExit):
            build_parser().parse_args(
                ["run", "--kernel", "bzImage", "--shell-port", "65534"]
            )

        shell = build_parser().parse_args(["shell", "--port", "2323"])
        self.assertEqual(shell.host, "127.0.0.1")
        self.assertEqual(shell.port, 2323)

    def test_network_arguments(self) -> None:
        arguments = build_parser().parse_args(
            ["run", "--kernel", "bzImage", "--tap", "tap0", "--mac", "02:00:00:00:00:01"]
        )
        self.assertEqual(arguments.tap_name, "tap0")
        self.assertEqual(arguments.mac_address, b"\x02\x00\x00\x00\x00\x01")
        self.assertEqual(parse_mac_address("52:54:00:12:34:56"), b"RT\x00\x12\x34\x56")
        with self.assertRaises(ConfigurationError):
            parse_mac_address("ff:ff:ff:ff:ff:ff")

    def test_nested_argument(self) -> None:
        arguments = build_parser().parse_args(
            ["run", "--kernel", "bzImage", "--nested"]
        )
        self.assertTrue(arguments.nested)

        test_arguments = build_parser().parse_args(
            ["run", "--kernel", "bzImage", "--nested-test", "--nested-test-timeout", "30"]
        )
        self.assertTrue(test_arguments.nested_test)
        self.assertEqual(test_arguments.nested_test_timeout, 30.0)

    def test_nested_initramfs_arguments(self) -> None:
        arguments = build_parser().parse_args(
            [
                "build-nested-initramfs",
                "--busybox",
                "busybox",
                "--vmm",
                "lkvm",
                "--vmm-kind",
                "kvmtool",
                "--l2-kernel",
                "bzImage",
                "--l2-shell",
                "--output",
                "nested.cpio",
            ]
        )
        self.assertEqual(arguments.vmm_kind, "kvmtool")
        self.assertEqual(arguments.l2_memory, 128)
        self.assertTrue(arguments.l2_shell)

    def test_memory_allows_nested_workloads(self) -> None:
        config = VmConfig(kernel=Path(__file__), memory_size=2 << 30, nested=True)
        config.validate()
