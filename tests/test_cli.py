import threading
import types
import unittest

from pyvmm.cli import _feed_serial_markers, _relay_terminal


class _FakeConsoleMachine:
    def __init__(self) -> None:
        self.wait_calls = 0
        self.received: list[bytes] = []
        self.uart = types.SimpleNamespace(receive=self.received.append)

    def wait(self, timeout: float | None = None) -> bool:
        self.wait_calls += 1
        return self.wait_calls > 1


class _FakeTerminal:
    def read(self, timeout: float) -> bytes:
        return b"uname -a\n"


class CliTests(unittest.TestCase):
    def test_serial_marker_can_span_uart_writes(self) -> None:
        tail = bytearray()
        marker = b"L2_BOOTED"

        self.assertIsNone(_feed_serial_markers(tail, (marker,), b"noise L2_"))
        self.assertEqual(_feed_serial_markers(tail, (marker,), b"BOOTED\n"), marker)

    def test_gdb_mode_relays_terminal_input_to_guest_uart(self) -> None:
        machine = _FakeConsoleMachine()

        _relay_terminal(  # type: ignore[arg-type]
            machine,
            _FakeTerminal(),  # type: ignore[arg-type]
            threading.Event(),
        )

        self.assertEqual(machine.received, [b"uname -a\n"])


if __name__ == "__main__":
    unittest.main()
