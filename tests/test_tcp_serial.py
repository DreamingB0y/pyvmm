import socket
import threading
import unittest

from pyvmm.backends.tcp_serial import TcpSerialBackend


class TcpSerialBackendTests(unittest.TestCase):
    def test_bidirectional_serial_connection(self) -> None:
        received: list[bytes] = []
        input_ready = threading.Event()

        def receive(content: bytes) -> None:
            received.append(content)
            if content == b"uname -a\r":
                input_ready.set()

        with TcpSerialBackend.listen("127.0.0.1", 0) as backend:
            backend.start(receive)
            with socket.create_connection((backend.host, backend.port), timeout=1) as client:
                client.settimeout(1)
                banner = client.recv(1024)
                self.assertIn(b"connected to guest serial port", banner)
                client.sendall(b"uname -a\r")
                self.assertTrue(input_ready.wait(1))

                backend.write(b"Linux pyvmm\r\n")
                self.assertEqual(client.recv(1024), b"Linux pyvmm\r\n")

        self.assertIn(b"\r", received)
        self.assertIn(b"uname -a\r", received)


if __name__ == "__main__":
    unittest.main()
