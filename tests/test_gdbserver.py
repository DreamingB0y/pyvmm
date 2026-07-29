import unittest
from unittest.mock import patch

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
