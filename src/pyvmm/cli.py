"""Command-line entry points."""

from __future__ import annotations

import argparse
import errno
import os
import platform
import selectors
import socket
import sys
import threading
import time
from contextlib import ExitStack
from pathlib import Path

from .backends.tcp_serial import TcpSerialBackend
from .config import VmConfig, parse_mac_address, parse_memory_size
from .debug.gdbserver import GdbServer
from .errors import ConfigurationError, PyVmmError
from .kvm.constants import (
    KVM_CAP_EXT_CPUID,
    KVM_CAP_GUEST_DEBUG_HW_BPS,
    KVM_CAP_IMMEDIATE_EXIT,
    KVM_CAP_IRQCHIP,
    KVM_CAP_NESTED_STATE,
    KVM_CAP_PIT2,
    KVM_CAP_SET_GUEST_DEBUG,
    KVM_CAP_SET_TSS_ADDR,
    KVM_CAP_USER_MEMORY,
)
from .kvm.cpuid import nested_virtualization_mode
from .kvm.system import KvmSystem
from .linux.initramfs import build_busybox_initramfs, build_nested_initramfs
from .machine import Machine, VmState

REQUIRED_CAPABILITIES = {
    KVM_CAP_USER_MEMORY: "user_memory",
    KVM_CAP_SET_TSS_ADDR: "set_tss_addr",
    KVM_CAP_EXT_CPUID: "ext_cpuid",
    KVM_CAP_IRQCHIP: "irqchip",
    KVM_CAP_PIT2: "pit2",
    KVM_CAP_IMMEDIATE_EXIT: "immediate_exit",
}

OPTIONAL_CAPABILITIES = {
    KVM_CAP_SET_GUEST_DEBUG: "guest_debug",
    KVM_CAP_GUEST_DEBUG_HW_BPS: "hardware_breakpoints",
    KVM_CAP_NESTED_STATE: "nested_state",
}


def _memory_argument(value: str) -> int:
    try:
        return parse_memory_size(value)
    except ConfigurationError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _mac_argument(value: str) -> bytes:
    try:
        return parse_mac_address(value)
    except ConfigurationError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _shell_port_argument(value: str) -> int:
    try:
        port = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("shell port must be an integer") from exc
    if not 1 <= port <= 65533:
        raise argparse.ArgumentTypeError("shell port must be between 1 and 65533")
    return port


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pyvmm", description="A small Linux/KVM VMM")
    parser.add_argument("--debug", action="store_true", help="show tracebacks for errors")
    subcommands = parser.add_subparsers(dest="command", required=True)
    subcommands.add_parser("doctor", help="check host KVM support")
    initramfs = subcommands.add_parser("build-initramfs", help="build a BusyBox initramfs")
    initramfs.add_argument("--busybox", required=True, type=Path)
    initramfs.add_argument("--output", required=True, type=Path)
    nested_initramfs = subcommands.add_parser(
        "build-nested-initramfs",
        help="build an L1 initramfs that boots a marker-emitting L2 guest",
    )
    nested_initramfs.add_argument("--busybox", required=True, type=Path)
    nested_initramfs.add_argument("--vmm", required=True, type=Path)
    nested_initramfs.add_argument(
        "--vmm-kind", required=True, choices=("kvmtool", "cloud-hypervisor")
    )
    nested_initramfs.add_argument("--l2-kernel", required=True, type=Path)
    nested_initramfs.add_argument("--l2-memory", type=int, default=128, metavar="MIB")
    nested_initramfs.add_argument(
        "--l2-shell",
        action="store_true",
        help="enter an interactive BusyBox shell in L2 instead of rebooting it",
    )
    nested_initramfs.add_argument("--output", required=True, type=Path)
    shell = subcommands.add_parser("shell", help="connect a terminal to a TCP guest shell")
    shell.add_argument("--host", default="127.0.0.1")
    shell.add_argument("--port", required=True, type=_shell_port_argument)
    run = subcommands.add_parser("run", help="direct-boot a Linux bzImage")
    run.add_argument("--kernel", required=True, type=Path)
    run.add_argument("--initrd", type=Path)
    run.add_argument("--vmlinux", type=Path)
    run.add_argument("--memory", default=256 << 20, type=_memory_argument, metavar="SIZE")
    run.add_argument("--append", dest="command_line")
    run.add_argument(
        "--nested",
        action="store_true",
        help="expose host VMX/SVM so the guest can run KVM virtual machines",
    )
    run.add_argument(
        "--nested-test",
        action="store_true",
        help="require the nested test initramfs to boot L2 successfully",
    )
    run.add_argument(
        "--nested-test-timeout",
        type=float,
        default=120.0,
        metavar="SECONDS",
        help="nested L2 boot timeout (default: 120)",
    )
    run.add_argument(
        "--tap", dest="tap_name", metavar="IFNAME", help="attach a Linux TAP interface"
    )
    run.add_argument(
        "--mac",
        dest="mac_address",
        type=_mac_argument,
        default=b"\x52\x54\x00\x12\x34\x56",
        metavar="MAC",
        help="guest MAC address (default: 52:54:00:12:34:56)",
    )
    run.add_argument(
        "--vm-exit-log",
        type=Path,
        metavar="FILE",
        help="write detailed KVM exit logs to FILE",
    )
    run.add_argument(
        "--gdbserver",
        action="store_true",
        help="start GDB server on port 1234 instead of running",
    )
    run.add_argument(
        "--gdb-port",
        type=int,
        default=1234,
        metavar="PORT",
        help="GDB server port (default: 1234)",
    )
    run.add_argument(
        "--shell-port",
        type=_shell_port_argument,
        metavar="PORT",
        help="expose ttyS1..ttyS3 on loopback TCP ports PORT..PORT+2",
    )
    return parser


def doctor() -> int:
    print(f"host architecture: {platform.machine()}", flush=True)
    with KvmSystem.open() as system:
        print(f"KVM API version: {system.api_version()}")
        missing = False
        for capability, name in REQUIRED_CAPABILITIES.items():
            value = system.check_extension(capability)
            missing |= value <= 0
            print(f"{name}: {'yes' if value > 0 else 'NO'} ({value})")
        for capability, name in OPTIONAL_CAPABILITIES.items():
            value = system.check_extension(capability)
            print(f"{name} (optional): {'yes' if value > 0 else 'NO'} ({value})")
        nested_mode = nested_virtualization_mode(system.supported_cpuid())
        print(f"nested_virtualization (optional): {nested_mode or 'NO'}")
        if missing:
            raise PyVmmError("one or more required KVM capabilities are unavailable")
    return 0


class _Terminal:
    def __init__(self) -> None:
        self._attributes: list[object] | None = None

    def __enter__(self) -> _Terminal:
        if os.isatty(sys.stdin.fileno()):
            import termios
            import tty

            self._attributes = termios.tcgetattr(sys.stdin.fileno())
            tty.setraw(sys.stdin.fileno())
        return self

    def read(self, timeout: float) -> bytes:
        selector = selectors.DefaultSelector()
        try:
            try:
                selector.register(sys.stdin, selectors.EVENT_READ)
            except OSError as exc:
                if exc.errno != errno.EPERM:
                    raise
                time.sleep(timeout)
                return b""
            return os.read(sys.stdin.fileno(), 1024) if selector.select(timeout) else b""
        finally:
            selector.close()

    def __exit__(self, *_args: object) -> None:
        if self._attributes is not None:
            import termios

            termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, self._attributes)


def _relay_terminal(machine: Machine, terminal: _Terminal, stopped: threading.Event) -> None:
    """Forward the host terminal to the guest UART while GDB owns the main thread."""
    while not stopped.is_set() and not machine.wait(0.05):
        incoming = terminal.read(0.05)
        if b"\x1d" in incoming:  # Ctrl-]
            machine.shutdown()
            return
        if incoming:
            machine.uart.receive(incoming)


def connect_shell(host: str, port: int) -> int:
    """Relay one host terminal to a TCP-backed guest UART in raw mode."""
    try:
        connection = socket.create_connection((host, port), timeout=5)
    except OSError as exc:
        raise PyVmmError(f"cannot connect to guest shell at {host}:{port}: {exc}") from exc
    connection.settimeout(None)
    with connection, _Terminal(), selectors.DefaultSelector() as selector:
        selector.register(connection, selectors.EVENT_READ)
        selector.register(sys.stdin, selectors.EVENT_READ)
        while True:
            for key, _events in selector.select():
                if key.fileobj is connection:
                    content = connection.recv(4096)
                    if not content:
                        return 0
                    sys.stdout.buffer.write(content)
                    sys.stdout.buffer.flush()
                    continue
                content = os.read(sys.stdin.fileno(), 4096)
                if not content:
                    return 0
                escape = content.find(b"\x1d")
                if escape >= 0:
                    if escape:
                        connection.sendall(content[:escape])
                    return 0
                connection.sendall(content)


def _feed_serial_markers(
    tail: bytearray, markers: tuple[bytes, ...], content: bytes
) -> bytes | None:
    """Match serial markers even when the UART delivers one byte at a time."""
    tail.extend(content)
    for marker in markers:
        if marker in tail:
            return marker
    maximum = max(map(len, markers))
    if len(tail) > maximum:
        del tail[:-maximum]
    return None


def run_machine(arguments: argparse.Namespace) -> int:
    if arguments.nested_test_timeout <= 0:
        raise ConfigurationError("nested test timeout must be positive")
    if arguments.nested_test and arguments.gdbserver:
        raise ConfigurationError("--nested-test cannot be combined with --gdbserver")
    if (
        arguments.gdbserver
        and arguments.shell_port is not None
        and arguments.shell_port <= arguments.gdb_port <= arguments.shell_port + 2
    ):
        raise ConfigurationError("GDB port overlaps the guest shell port range")
    options: dict[str, object] = {
        "kernel": arguments.kernel,
        "initrd": arguments.initrd,
        "vmlinux": arguments.vmlinux,
        "memory_size": arguments.memory,
        "tap_name": arguments.tap_name,
        "mac_address": arguments.mac_address,
        "nested": arguments.nested or arguments.nested_test,
    }
    if arguments.command_line is not None:
        options["command_line"] = arguments.command_line
    config = VmConfig(**options)  # type: ignore[arg-type]

    nested_test_passed = threading.Event()
    nested_test_failed = threading.Event()
    nested_success_marker = b"PYVMM_NESTED_TEST: L2_BOOTED"
    nested_failure_marker = b"PYVMM_NESTED_TEST: FAIL_"
    nested_serial_tail = bytearray()

    def serial_output(content: bytes) -> None:
        sys.stdout.buffer.write(content)
        sys.stdout.buffer.flush()
        if arguments.nested_test:
            matched = _feed_serial_markers(
                nested_serial_tail,
                (nested_success_marker, nested_failure_marker),
                content,
            )
            if matched == nested_success_marker:
                nested_test_passed.set()
            elif matched == nested_failure_marker:
                nested_test_failed.set()

    with ExitStack() as stack:
        shell_backends: list[TcpSerialBackend] = []
        if arguments.shell_port is not None:
            for offset in range(3):
                shell_backends.append(
                    stack.enter_context(
                        TcpSerialBackend.listen("127.0.0.1", arguments.shell_port + offset)
                    )
                )
        vm_exit_log = None
        if arguments.vm_exit_log is not None:
            vm_exit_log = stack.enter_context(
                arguments.vm_exit_log.open("w", encoding="utf-8", buffering=256 << 10)
            )
        machine = stack.enter_context(
            Machine(
                config,
                serial_output,
                vm_exit_log,
                tuple(backend.write for backend in shell_backends),
            )
        )
        machine.initialize()
        for index, (backend, uart) in enumerate(
            zip(shell_backends, machine.uarts[1:], strict=True), start=1
        ):
            backend.start(uart.receive)
            print(
                f"pyvmm: guest ttyS{index} listening on 127.0.0.1:{backend.port}",
                file=sys.stderr,
            )

        if arguments.gdbserver:
            # Park the vCPU at the guest entry point (real-mode cs:ip = 0x10200)
            # before any instruction runs, so gdb attaches at the very first
            # instruction instead of somewhere deep inside kernel bring-up.
            machine.start(paused=True)
            machine.wait_for_state(VmState.PAUSED)
            print(f"GDB server listening on {arguments.gdb_port}", flush=True)
            gdb = GdbServer(machine, port=arguments.gdb_port)
            relay_stopped = threading.Event()
            with _Terminal() as terminal:
                relay = threading.Thread(
                    target=_relay_terminal,
                    args=(machine, terminal, relay_stopped),
                    name="pyvmm-console",
                    daemon=True,
                )
                relay.start()
                try:
                    gdb.serve()
                finally:
                    relay_stopped.set()
                    relay.join(timeout=1)
            return 0

        machine.start()
        nested_deadline = time.monotonic() + arguments.nested_test_timeout
        with _Terminal() as terminal:
            while not machine.wait(0.05):
                if arguments.nested_test and nested_test_passed.is_set():
                    machine.shutdown()
                    break
                if arguments.nested_test and nested_test_failed.is_set():
                    machine.shutdown()
                    raise PyVmmError("nested virtualization self-test reported a failure")
                if arguments.nested_test and time.monotonic() >= nested_deadline:
                    machine.shutdown()
                    raise PyVmmError(
                        f"nested virtualization test timed out after "
                        f"{arguments.nested_test_timeout:g} seconds"
                    )
                incoming = terminal.read(0.05)
                if b"\x1d" in incoming:  # Ctrl-]
                    machine.shutdown()
                    break
                if incoming:
                    machine.uart.receive(incoming)
        machine.wait(5)
        if machine.last_error is not None:
            raise PyVmmError(f"VM stopped with an error: {machine.last_error}")
        if arguments.nested_test:
            if not nested_test_passed.is_set():
                raise PyVmmError("L1 stopped before the L2 boot marker was observed")
            print("pyvmm: nested virtualization test passed", file=sys.stderr)
        if arguments.debug and machine.last_exit is not None:
            regs = machine.vcpu.get_regs()
            sregs = machine.vcpu.get_sregs()
            print(
                f"pyvmm: final exit={machine.last_exit.kind.name} "
                f"cs:rip={int(sregs.cs.selector):04x}:{int(regs.rip):x} "
                f"rflags=0x{int(regs.rflags):x}",
                file=sys.stderr,
            )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    arguments = parser.parse_args(argv)
    try:
        if arguments.command == "doctor":
            return doctor()
        if arguments.command == "build-initramfs":
            build_busybox_initramfs(arguments.busybox, arguments.output)
            print(f"wrote {arguments.output}")
            return 0
        if arguments.command == "build-nested-initramfs":
            build_nested_initramfs(
                arguments.busybox,
                arguments.vmm,
                arguments.vmm_kind,
                arguments.l2_kernel,
                arguments.output,
                arguments.l2_memory,
                arguments.l2_shell,
            )
            print(f"wrote {arguments.output}")
            return 0
        if arguments.command == "shell":
            return connect_shell(arguments.host, arguments.port)
        return run_machine(arguments)
    except (PyVmmError, OSError) as exc:
        if arguments.debug:
            raise
        print(f"pyvmm: error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("pyvmm: interrupted", file=sys.stderr)
        return 130
