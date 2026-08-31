import unittest
from unittest.mock import Mock, patch

from pyvmm.debug.gdbserver import GdbServer, encode_packet
from pyvmm.machine import VmState


class _FakeMachine:
    def __init__(self) -> None:
        self.state = VmState.PAUSED

    def resume(self) -> None:
        self.state = VmState.RUNNING

    def pause(self) -> None:
        self.state = VmState.PAUSED

    def wait_for_state(self, target: VmState, timeout: float | None = None) -> bool:
        return self.state is target


class _InterruptConnection:
    def recv(self, size: int) -> bytes:
        assert size == 1
        return b"\x03"


class GdbServerTests(unittest.TestCase):
    def test_packet_checksum(self) -> None:
        self.assertEqual(encode_packet(b"OK"), b"$OK#9a")

    def test_ctrl_c_interrupts_running_guest(self) -> None:
        machine = _FakeMachine()
        server = GdbServer(machine)  # type: ignore[arg-type]
        response, should_close = server._dispatch(b"c")
        self.assertIsNone(response)
        self.assertFalse(should_close)
        self.assertIs(machine.state, VmState.RUNNING)

        connection = _InterruptConnection()
        with patch("pyvmm.debug.gdbserver.select.select", return_value=((connection,), (), ())):
            response = server._wait_for_stop(connection)  # type: ignore[arg-type]
        self.assertEqual(response, b"S02")
        self.assertIs(machine.state, VmState.PAUSED)

    def test_gdb_software_and_hardware_breakpoints_use_distinct_backends(self) -> None:
        server = GdbServer(_FakeMachine())  # type: ignore[arg-type]
        server.debugger = Mock()
        server.debugger.add_breakpoint.return_value.slot = 2

        self.assertEqual(server._dispatch(b"Z0,1234,1"), (b"OK", False))
        server.debugger.add_software_breakpoint.assert_called_once_with(0x1234)
        server.debugger.add_breakpoint.assert_not_called()

        self.assertEqual(server._dispatch(b"Z1,5678,1"), (b"OK", False))
        server.debugger.add_breakpoint.assert_called_once_with(0x5678)

        self.assertEqual(server._dispatch(b"z0,1234,1"), (b"OK", False))
        server.debugger.remove_software_breakpoint.assert_called_once_with(0x1234)
        self.assertEqual(server._dispatch(b"z1,5678,1"), (b"OK", False))
        server.debugger.remove_breakpoint.assert_called_once_with(2)

    def test_gdb_memory_reads_hide_inserted_software_breakpoints(self) -> None:
        server = GdbServer(_FakeMachine())  # type: ignore[arg-type]
        server.debugger = Mock()
        server.debugger.read_virtual_memory_without_breakpoints.return_value = b"\x90"

        response, should_close = server._dispatch(b"m1234,1")

        self.assertEqual(response, b"90")
        self.assertFalse(should_close)
        server.debugger.read_virtual_memory_without_breakpoints.assert_called_once_with(0x1234, 1)
