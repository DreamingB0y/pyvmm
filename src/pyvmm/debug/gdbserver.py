"""Minimal GDB Remote Serial Protocol adapter for the internal debugger API."""

from __future__ import annotations

import select
import socket

from ..errors import PyVmmError
from ..machine import Machine, VmState
from .engine import Debugger


def encode_packet(payload: bytes) -> bytes:
    return b"$" + payload + b"#" + f"{sum(payload) & 0xFF:02x}".encode()


# Register layout advertised to gdb.  Order and sizes MUST match the target
# description below, otherwise gdb rejects the `g` packet ("Truncated register").
# amd64 core: 17 x 64-bit general registers/rip, then eflags + 6 segment
# selectors as 32-bit values.
_REGISTERS: tuple[tuple[str, int], ...] = (
    ("rax", 64), ("rbx", 64), ("rcx", 64), ("rdx", 64),
    ("rsi", 64), ("rdi", 64), ("rbp", 64), ("rsp", 64),
    ("r8", 64), ("r9", 64), ("r10", 64), ("r11", 64),
    ("r12", 64), ("r13", 64), ("r14", 64), ("r15", 64),
    ("rip", 64),
    ("eflags", 32),
    ("cs", 32), ("ss", 32), ("ds", 32), ("es", 32), ("fs", 32), ("gs", 32),
)

_SEGMENT_REGISTERS = {"cs", "ss", "ds", "es", "fs", "gs"}


def _target_description() -> bytes:
    # Advertise only the architecture and let gdb apply its built-in amd64
    # register layout.  gdb's default amd64 layout begins with exactly the 24
    # registers below (rax..r15, rip, eflags, cs, ss, ds, es, fs, gs), so the
    # `g`/`p` packets line up without shipping a full <feature> definition
    # (which gdb validates strictly and would otherwise reject).
    lines = [
        '<?xml version="1.0"?>',
        '<!DOCTYPE target SYSTEM "gdb-target.dtd">',
        '<target version="1.0">',
        "  <architecture>i386:x86-64</architecture>",
        "</target>",
    ]
    return "\n".join(lines).encode()


class GdbServer:
    """Single-client RSP server supporting registers, memory, breakpoints, and execution."""

    def __init__(self, machine: Machine, host: str = "127.0.0.1", port: int = 1234) -> None:
        self.machine = machine
        self.debugger = Debugger(machine)
        self.host = host
        self.port = port
        self._hardware_breakpoint_slots: dict[int, int] = {}
        self._software_breakpoints: set[int] = set()
        self._target_xml = _target_description()

    @staticmethod
    def _receive_packet(connection: socket.socket) -> bytes | None:
        while True:
            marker = connection.recv(1)
            if not marker:
                return None
            if marker == b"$":
                break
            # gdb may send a lone Ctrl-C (0x03) to interrupt; ignore other bytes.
        payload = bytearray()
        while True:
            octet = connection.recv(1)
            if not octet:
                return None
            if octet == b"#":
                break
            payload.extend(octet)
        checksum = connection.recv(2)
        try:
            is_valid = int(checksum, 16) == sum(payload) & 0xFF
        except ValueError:
            is_valid = False
        connection.sendall(b"+" if is_valid else b"-")
        return bytes(payload) if is_valid else b""

    def _register_values(self) -> dict[str, int]:
        regs = self.machine.vcpu.get_regs()
        sregs = self.machine.vcpu.get_sregs()
        values = {
            "rax": regs.rax, "rbx": regs.rbx, "rcx": regs.rcx, "rdx": regs.rdx,
            "rsi": regs.rsi, "rdi": regs.rdi, "rbp": regs.rbp, "rsp": regs.rsp,
            "r8": regs.r8, "r9": regs.r9, "r10": regs.r10, "r11": regs.r11,
            "r12": regs.r12, "r13": regs.r13, "r14": regs.r14, "r15": regs.r15,
            "rip": regs.rip, "eflags": regs.rflags,
            "cs": sregs.cs.selector, "ss": sregs.ss.selector,
            "ds": sregs.ds.selector, "es": sregs.es.selector,
            "fs": sregs.fs.selector, "gs": sregs.gs.selector,
        }
        return {name: int(values[name]) for name, _ in _REGISTERS}

    def _register_packet(self) -> bytes:
        values = self._register_values()
        chunks = []
        for name, bitsize in _REGISTERS:
            chunks.append(int(values[name]).to_bytes(bitsize // 8, "little").hex().encode())
        return b"".join(chunks)

    def _write_general_registers(self, payload: bytes) -> None:
        """Handle the `G` packet by writing back the general-purpose registers."""
        text = payload.decode()
        regs = self.machine.vcpu.get_regs()
        offset = 0
        for name, bitsize in _REGISTERS:
            width = bitsize // 4  # hex chars
            field = text[offset : offset + width]
            offset += width
            if len(field) < width:
                break
            value = int.from_bytes(bytes.fromhex(field), "little")
            if name in _SEGMENT_REGISTERS:
                continue  # segment selectors are managed via sregs, skip
            attribute = "rflags" if name == "eflags" else name
            setattr(regs, attribute, value)
        self.machine.vcpu.set_regs(regs)

    def _write_single_register(self, payload: bytes) -> bytes:
        """Handle `P n=value`, writing one general-purpose register."""
        index_text, _, value_text = payload.partition(b"=")
        index = int(index_text, 16)
        if index >= len(_REGISTERS):
            return b"E01"
        name, bitsize = _REGISTERS[index]
        value = int.from_bytes(bytes.fromhex(value_text.decode()), "little")
        if name in _SEGMENT_REGISTERS:
            return b"OK"  # cannot set selectors through KVM_SET_REGS
        regs = self.machine.vcpu.get_regs()
        setattr(regs, "rflags" if name == "eflags" else name, value)
        self.machine.vcpu.set_regs(regs)
        return b"OK"

    def _wait_for_stop(self, connection: socket.socket) -> bytes | None:
        """Wait for a guest stop while still accepting GDB's asynchronous Ctrl-C."""
        while self.machine.state is VmState.RUNNING:
            readable, _, _ = select.select((connection,), (), (), 0.05)
            if not readable:
                continue
            octet = connection.recv(1)
            if not octet:
                return None
            if octet == b"\x03":
                try:
                    self.machine.pause()
                except PyVmmError:
                    # A breakpoint may have stopped the vCPU between select()
                    # and pause(). In that case the requested outcome is
                    # already satisfied.
                    if self.machine.state is not VmState.PAUSED:
                        raise
                if not self.machine.wait_for_state(VmState.PAUSED, timeout=5):
                    raise PyVmmError("vCPU did not pause after GDB interrupt")
                if self.debugger.prepare_stop():
                    return b"S05"
                return b"S02"
            # Ignore acknowledgements and other out-of-band bytes while the
            # target is running. RSP commands are only valid after a stop.
        if self.machine.state is VmState.PAUSED:
            self.debugger.prepare_stop()
            return b"S05"
        return b"W00"

    def _step(self) -> bytes:
        self.debugger.single_step()
        return b"S05" if self.machine.state is VmState.PAUSED else b"W00"

    @staticmethod
    def _is_step(action: bytes) -> bool:
        # Matches "vCont;s", "vCont;s:1", "vCont;S05:1", etc.
        return action.startswith(b"vCont;s") or action.startswith(b"vCont;S")

    @staticmethod
    def _is_continue(action: bytes) -> bool:
        return action.startswith(b"vCont;c") or action.startswith(b"vCont;C")

    def _dispatch(self, packet: bytes) -> tuple[bytes | None, bool]:
        if packet == b"?":
            return b"S05", False
        if packet.startswith(b"qSupported"):
            return b"PacketSize=4000;qXfer:features:read+;hwbreak+", False
        if packet.startswith(b"qXfer:features:read:target.xml:"):
            spec = packet.split(b":", 4)[4]
            offset_text, length_text = spec.split(b",", 1)
            offset = int(offset_text, 16)
            length = int(length_text, 16)
            chunk = self._target_xml[offset : offset + length]
            prefix = b"l" if offset + length >= len(self._target_xml) else b"m"
            return prefix + chunk, False
        if packet == b"vMustReplyEmpty":
            return b"", False
        if packet == b"vCont?":
            return b"vCont;c;C;s;S", False
        if packet == b"qAttached":
            return b"1", False
        if packet == b"qC":
            return b"QC1", False
        if packet in {b"qfThreadInfo"}:
            return b"m1", False
        if packet in {b"qsThreadInfo"}:
            return b"l", False
        if packet == b"qTStatus":
            return b"", False
        if packet.startswith(b"qSymbol"):
            return b"OK", False
        if packet.startswith(b"H"):
            return b"OK", False
        if packet == b"g":
            return self._register_packet(), False
        if packet.startswith(b"G"):
            self._write_general_registers(packet[1:])
            return b"OK", False
        if packet.startswith(b"P"):
            return self._write_single_register(packet[1:]), False
        if packet.startswith(b"p"):
            index = int(packet[1:], 16)
            if index >= len(_REGISTERS):
                return b"E01", False
            name, bitsize = _REGISTERS[index]
            value = self._register_values()[name]
            return int(value).to_bytes(bitsize // 8, "little").hex().encode(), False
        if packet.startswith(b"m"):
            address_text, size_text = packet[1:].split(b",", 1)
            content = self.debugger.read_virtual_memory_without_breakpoints(
                int(address_text, 16), int(size_text, 16)
            )
            return content.hex().encode(), False
        if packet.startswith(b"Z0,"):
            address = int(packet.split(b",", 2)[1], 16)
            if address not in self._software_breakpoints:
                self.debugger.add_software_breakpoint(address)
                self._software_breakpoints.add(address)
            return b"OK", False
        if packet.startswith(b"z0,"):
            address = int(packet.split(b",", 2)[1], 16)
            if address in self._software_breakpoints:
                self.debugger.remove_software_breakpoint(address)
                self._software_breakpoints.remove(address)
            return b"OK", False
        if packet.startswith(b"Z1,"):
            address = int(packet.split(b",", 2)[1], 16)
            if address not in self._hardware_breakpoint_slots:
                breakpoint = self.debugger.add_breakpoint(address)
                self._hardware_breakpoint_slots[address] = breakpoint.slot
            return b"OK", False
        if packet.startswith(b"z1,"):
            address = int(packet.split(b",", 2)[1], 16)
            slot = self._hardware_breakpoint_slots.pop(address, None)
            if slot is not None:
                self.debugger.remove_breakpoint(slot)
            return b"OK", False
        if packet == b"c" or self._is_continue(packet):
            self.debugger.continue_execution()
            return None, False
        if packet == b"s" or self._is_step(packet):
            return self._step(), False
        if packet in {b"D", b"k"}:
            return b"OK", True
        return b"", False

    def serve(self) -> None:
        if self.machine.state is not VmState.PAUSED:
            raise PyVmmError("GDB server requires a paused machine")
        # create_server sets SO_REUSEADDR on POSIX so a crashed session does
        # not leave the port unusable for the socket's TIME_WAIT window.
        with socket.create_server((self.host, self.port), family=socket.AF_INET) as listener:
            with listener.accept()[0] as connection:
                connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                while True:
                    packet = self._receive_packet(connection)
                    if packet is None:
                        return
                    try:
                        response, should_close = self._dispatch(packet)
                        if response is None:
                            response = self._wait_for_stop(connection)
                            if response is None:
                                return
                    except (PyVmmError, ValueError, KeyError):
                        response, should_close = b"E01", False
                    connection.sendall(encode_packet(response))
                    if should_close:
                        return
