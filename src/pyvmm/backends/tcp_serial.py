"""Loopback TCP transport for one emulated serial port."""

from __future__ import annotations

import select
import socket
import threading
from collections import deque
from collections.abc import Callable

from ..errors import DeviceError

_MAX_PENDING_OUTPUT = 1 << 20


class TcpSerialBackend:
    """Expose one UART through a reconnectable, single-client TCP listener."""

    def __init__(self, listener: socket.socket, host: str, port: int) -> None:
        self._listener: socket.socket | None = listener
        self.host = host
        self.port = port
        self._client: socket.socket | None = None
        self._receive: Callable[[bytes], None] | None = None
        self._output: deque[bytes] = deque()
        self._output_size = 0
        self._lock = threading.Lock()
        self._stopped = threading.Event()
        self._thread: threading.Thread | None = None
        self.last_error: DeviceError | None = None

    @classmethod
    def listen(cls, host: str, port: int) -> TcpSerialBackend:
        try:
            listener = socket.create_server((host, port), family=socket.AF_INET)
            listener.setblocking(False)
        except OSError as exc:
            raise DeviceError(f"cannot listen for guest shell on {host}:{port}: {exc}") from exc
        actual_port = int(listener.getsockname()[1])
        return cls(listener, host, actual_port)

    def start(self, receive: Callable[[bytes], None]) -> None:
        if self._thread is not None:
            raise DeviceError(f"TCP serial backend on port {self.port} is already running")
        self._receive = receive
        self._thread = threading.Thread(
            target=self._run,
            name=f"pyvmm-shell-{self.port}",
            daemon=False,
        )
        self._thread.start()

    def write(self, content: bytes) -> None:
        """Queue guest UART output without blocking the vCPU thread."""
        if not content:
            return
        with self._lock:
            if self._client is None:
                return
            available = _MAX_PENDING_OUTPUT - self._output_size
            if available <= 0:
                return
            chunk = bytes(content[:available])
            self._output.append(chunk)
            self._output_size += len(chunk)

    def _take_output(self) -> bytes:
        with self._lock:
            if not self._output:
                return b""
            content = self._output.popleft()
            self._output_size -= len(content)
            return content

    def _prepend_output(self, content: bytes) -> None:
        if not content:
            return
        with self._lock:
            self._output.appendleft(content)
            self._output_size += len(content)

    def _replace_client(self, client: socket.socket | None) -> None:
        with self._lock:
            old_client = self._client
            self._client = client
            self._output.clear()
            self._output_size = 0
        if old_client is not None:
            old_client.close()

    def _accept(self) -> None:
        listener = self._listener
        if listener is None:
            return
        client, _address = listener.accept()
        client.setblocking(False)
        with self._lock:
            has_client = self._client is not None
        if has_client:
            try:
                client.sendall(b"pyvmm: this guest shell is already connected\r\n")
            except (BlockingIOError, OSError):
                pass
            finally:
                client.close()
            return
        self._replace_client(client)
        try:
            client.sendall(
                f"pyvmm: connected to guest serial port on TCP {self.port}\r\n".encode()
            )
        except (BlockingIOError, OSError):
            self._replace_client(None)
            return
        if self._receive is not None:
            self._receive(b"\r")

    def _service_client(self, client: socket.socket, writable: bool) -> None:
        try:
            content = client.recv(4096)
            if not content:
                self._replace_client(None)
                return
            if self._receive is not None:
                self._receive(content)
        except BlockingIOError:
            pass
        except OSError:
            self._replace_client(None)
            return
        if writable:
            outgoing = self._take_output()
            if outgoing:
                try:
                    sent = client.send(outgoing)
                    self._prepend_output(outgoing[sent:])
                except BlockingIOError:
                    self._prepend_output(outgoing)
                except OSError:
                    self._replace_client(None)

    def _run(self) -> None:
        while not self._stopped.is_set():
            listener = self._listener
            if listener is None:
                return
            with self._lock:
                client = self._client
                wants_write = bool(self._output)
            readers = [listener, *(() if client is None else (client,))]
            writers: list[socket.socket] = []
            if client is not None and wants_write:
                writers.append(client)
            try:
                readable, writable, _ = select.select(readers, writers, [], 0.05)
                if listener in readable:
                    self._accept()
                if client is not None and (client in readable or client in writable):
                    self._service_client(client, client in writable)
            except (OSError, ValueError) as exc:
                if not self._stopped.is_set():
                    self.last_error = DeviceError(
                        f"guest shell listener on port {self.port} failed: {exc}"
                    )
                    self._stopped.set()

    def close(self) -> None:
        self._stopped.set()
        listener = self._listener
        self._listener = None
        if listener is not None:
            listener.close()
        self._replace_client(None)
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=1)
            self._thread = None

    def __enter__(self) -> TcpSerialBackend:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()
