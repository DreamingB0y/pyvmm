"""Minimal modern VirtIO-MMIO network device with split virtqueues."""

from __future__ import annotations

import struct
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from ..errors import DeviceError, GuestMemoryError
from ..memory import GuestMemory

VIRTIO_MMIO_BASE = 0xD0000000
VIRTIO_MMIO_SIZE = 0x200
VIRTIO_NET_IRQ = 5
VIRTIO_NET_COMMAND_LINE = (
    f"virtio_mmio.device={VIRTIO_MMIO_SIZE}@{VIRTIO_MMIO_BASE:#x}:{VIRTIO_NET_IRQ}"
)

VIRTIO_F_VERSION_1 = 32
VIRTIO_NET_F_MAC = 5
DEVICE_FEATURES = (1 << VIRTIO_F_VERSION_1) | (1 << VIRTIO_NET_F_MAC)
VIRTIO_STATUS_FEATURES_OK = 8

VIRTQ_DESC_F_NEXT = 1
VIRTQ_DESC_F_WRITE = 2
VIRTQ_DESC_F_INDIRECT = 4
QUEUE_SIZE = 256
# Linux uses virtio_net_hdr_mrg_rxbuf (including num_buffers) for every
# modern VIRTIO_F_VERSION_1 device, even when MRG_RXBUF is not negotiated.
VIRTIO_NET_HEADER_SIZE = 12
MAX_ETHERNET_FRAME_SIZE = 65535


class FrameBackend(Protocol):
    def start(self, receive: Callable[[bytes], None]) -> None: ...

    def send(self, frame: bytes) -> None: ...

    def close(self) -> None: ...


@dataclass(slots=True)
class VirtQueue:
    size: int = 0
    ready: bool = False
    desc: int = 0
    avail: int = 0
    used: int = 0
    last_avail: int = 0

    def reset(self) -> None:
        self.size = 0
        self.ready = False
        self.desc = 0
        self.avail = 0
        self.used = 0
        self.last_avail = 0


@dataclass(frozen=True, slots=True)
class Descriptor:
    address: int
    length: int
    flags: int
    next_index: int


class VirtioNet:
    """VirtIO 1.0 net device supporting one RX queue and one TX queue."""

    def __init__(
        self,
        memory: GuestMemory,
        backend: FrameBackend,
        mac: bytes,
        irq: Callable[[bool], None],
    ) -> None:
        if len(mac) != 6:
            raise DeviceError("VirtIO network MAC address must contain six bytes")
        self._memory = memory
        self._backend = backend
        self.mac = bytes(mac)
        self._irq = irq
        self._lock = threading.RLock()
        self._queues = [VirtQueue(), VirtQueue()]
        self._queue_select = 0
        self._device_features_select = 0
        self._driver_features_select = 0
        self._driver_features = 0
        self._interrupt_status = 0
        self._status = 0
        self._pending_rx: deque[bytes] = deque(maxlen=256)

    def start(self) -> None:
        self._backend.start(self.receive)

    @property
    def _queue(self) -> VirtQueue:
        if self._queue_select >= len(self._queues):
            raise DeviceError(f"invalid VirtIO queue index {self._queue_select}")
        return self._queues[self._queue_select]

    @staticmethod
    def _u32(content: bytes) -> int:
        if len(content) != 4:
            raise DeviceError("VirtIO-MMIO control registers require 32-bit accesses")
        return int.from_bytes(content, "little")

    def mmio_read(self, offset: int, size: int) -> bytes:
        with self._lock:
            if 0x100 <= offset and offset + size <= 0x106:
                start = offset - 0x100
                return self.mac[start : start + size]
            if size != 4 or offset & 3:
                raise DeviceError("VirtIO-MMIO registers require aligned 32-bit reads")
            values = {
                0x000: 0x74726976,
                0x004: 2,
                0x008: 1,  # 标识是virtio net
                0x00C: 0x5059564D,
                0x010: (DEVICE_FEATURES >> (32 * self._device_features_select)) & 0xFFFFFFFF,
                0x034: QUEUE_SIZE if self._queue_select < len(self._queues) else 0,
                0x038: self._queue.size if self._queue_select < len(self._queues) else 0,
                0x044: int(self._queue.ready) if self._queue_select < len(self._queues) else 0,
                0x060: self._interrupt_status,
                0x070: self._status,
                0x080: self._queue.desc & 0xFFFFFFFF if self._queue_select < 2 else 0,
                0x084: self._queue.desc >> 32 if self._queue_select < 2 else 0,
                0x090: self._queue.avail & 0xFFFFFFFF if self._queue_select < 2 else 0,
                0x094: self._queue.avail >> 32 if self._queue_select < 2 else 0,
                0x0A0: self._queue.used & 0xFFFFFFFF if self._queue_select < 2 else 0,
                0x0A4: self._queue.used >> 32 if self._queue_select < 2 else 0,
                0x0FC: 0,
            }
            return values.get(offset, 0).to_bytes(4, "little")

    def mmio_write(self, offset: int, content: bytes) -> None:
        value = self._u32(content)
        tx_frames: list[bytes] = []
        completed = False
        irq_level: bool | None = None
        with self._lock:
            if offset == 0x014:
                self._device_features_select = value
            elif offset == 0x020:
                if self._driver_features_select < 2:
                    shift = 32 * self._driver_features_select
                    mask = 0xFFFFFFFF << shift
                    self._driver_features = (self._driver_features & ~mask) | (value << shift)
            elif offset == 0x024:
                self._driver_features_select = value
            elif offset == 0x030:
                self._queue_select = value
            elif offset == 0x038:
                if self._queue.ready:
                    raise DeviceError("cannot resize a ready VirtIO queue")
                if not 0 < value <= QUEUE_SIZE or value & (value - 1):
                    raise DeviceError(f"invalid VirtIO queue size {value}")
                self._queue.size = value
            elif offset == 0x044:
                if value not in (0, 1):
                    raise DeviceError("VirtIO queue ready value must be zero or one")
                self._queue.ready = bool(value)
                if not value:
                    self._queue.last_avail = 0
            elif offset == 0x050:
                tx_frames, completed = self._notify(value)
            elif offset == 0x064:
                self._interrupt_status &= ~value
                irq_level = bool(self._interrupt_status)
            elif offset == 0x070:
                irq_level = self._set_status(value)
            elif offset in (0x080, 0x084, 0x090, 0x094, 0x0A0, 0x0A4):
                self._write_queue_address(offset, value)
        for frame in tx_frames:
            self._backend.send(frame)
        if completed:
            self._raise_vring_interrupt()
        elif irq_level is not None:
            self._irq(irq_level)

    def _write_queue_address(self, offset: int, value: int) -> None:
        if self._queue.ready:
            raise DeviceError("cannot change addresses of a ready VirtIO queue")
        attribute = {
            0x080: "desc",
            0x084: "desc",
            0x090: "avail",
            0x094: "avail",
            0x0A0: "used",
            0x0A4: "used",
        }[offset]
        current = getattr(self._queue, attribute)
        if offset & 4:
            current = (current & 0xFFFFFFFF) | (value << 32)
        else:
            current = (current & ~0xFFFFFFFF) | value
        setattr(self._queue, attribute, current)

    def _set_status(self, value: int) -> bool | None:
        if value == 0:
            self._status = 0
            self._driver_features = 0
            self._interrupt_status = 0
            for queue in self._queues:
                queue.reset()
            return False
        if value & VIRTIO_STATUS_FEATURES_OK:
            required = 1 << VIRTIO_F_VERSION_1
            if self._driver_features & ~DEVICE_FEATURES or not self._driver_features & required:
                value &= ~VIRTIO_STATUS_FEATURES_OK
        self._status = value & 0xFF
        return None

    def _notify(self, queue_index: int) -> tuple[list[bytes], bool]:
        if queue_index == 0:
            return [], self._drain_rx()
        if queue_index == 1:
            return self._drain_tx()
        raise DeviceError(f"invalid VirtIO queue notification {queue_index}")

    def _descriptor(self, queue: VirtQueue, index: int) -> Descriptor:
        if index >= queue.size:
            raise DeviceError(f"VirtIO descriptor index {index} exceeds queue size")
        try:
            raw = self._memory.read(queue.desc + 16 * index, 16)
        except GuestMemoryError as exc:
            raise DeviceError(f"invalid VirtIO descriptor table: {exc}") from exc
        address, length, flags, next_index = struct.unpack("<QIHH", raw)
        if flags & VIRTQ_DESC_F_INDIRECT:
            raise DeviceError("indirect VirtIO descriptors were not negotiated")
        return Descriptor(address, length, flags, next_index)

    def _chain(self, queue: VirtQueue, head: int) -> list[Descriptor]:
        result: list[Descriptor] = []
        index = head
        seen: set[int] = set()
        while True:
            if index in seen or len(result) >= queue.size:
                raise DeviceError("VirtIO descriptor chain contains a cycle")
            seen.add(index)
            descriptor = self._descriptor(queue, index)
            result.append(descriptor)
            if not descriptor.flags & VIRTQ_DESC_F_NEXT:
                return result
            index = descriptor.next_index

    def _available_heads(self, queue: VirtQueue) -> list[int]:
        if not queue.ready or not queue.size:
            return []
        available = int.from_bytes(self._memory.read(queue.avail + 2, 2), "little")
        pending = (available - queue.last_avail) & 0xFFFF
        if pending > queue.size:
            raise DeviceError("guest advanced a VirtIO available ring beyond its queue size")
        heads = []
        for sequence in range(pending):
            slot = (queue.last_avail + sequence) % queue.size
            heads.append(int.from_bytes(self._memory.read(queue.avail + 4 + 2 * slot, 2), "little"))
        return heads

    def _add_used(self, queue: VirtQueue, head: int, length: int) -> None:
        used_index = int.from_bytes(self._memory.read(queue.used + 2, 2), "little")
        slot = used_index % queue.size
        self._memory.write(queue.used + 4 + 8 * slot, struct.pack("<II", head, length))
        self._memory.write(queue.used + 2, ((used_index + 1) & 0xFFFF).to_bytes(2, "little"))
        queue.last_avail = (queue.last_avail + 1) & 0xFFFF

    def _raise_vring_interrupt(self) -> None:
        with self._lock:
            self._interrupt_status |= 1
        self._irq(True)

    def _drain_tx(self) -> tuple[list[bytes], bool]:
        queue = self._queues[1]
        completed = False
        frames: list[bytes] = []
        for head in self._available_heads(queue):
            chain = self._chain(queue, head)
            if any(item.flags & VIRTQ_DESC_F_WRITE for item in chain):
                raise DeviceError("VirtIO TX chain contains a device-writable descriptor")
            payload_size = sum(item.length for item in chain)
            if payload_size < VIRTIO_NET_HEADER_SIZE:
                raise DeviceError("VirtIO TX packet is missing its network header")
            if payload_size > VIRTIO_NET_HEADER_SIZE + MAX_ETHERNET_FRAME_SIZE:
                raise DeviceError("VirtIO TX packet exceeds the TAP frame size limit")
            payload = b"".join(self._memory.read(item.address, item.length) for item in chain)
            frames.append(payload[VIRTIO_NET_HEADER_SIZE:])
            self._add_used(queue, head, 0)
            completed = True
        return frames, completed

    def receive(self, frame: bytes) -> None:
        if not frame or len(frame) > MAX_ETHERNET_FRAME_SIZE:
            return
        with self._lock:
            self._pending_rx.append(bytes(frame))
            completed = self._drain_rx()
        if completed:
            self._raise_vring_interrupt()

    def _drain_rx(self) -> bool:
        queue = self._queues[0]
        completed = False
        while self._pending_rx:
            heads = self._available_heads(queue)
            if not heads:
                break
            head = heads[0]
            chain = self._chain(queue, head)
            if any(not item.flags & VIRTQ_DESC_F_WRITE for item in chain):
                raise DeviceError("VirtIO RX chain contains a device-readable descriptor")
            payload = bytes(VIRTIO_NET_HEADER_SIZE) + self._pending_rx.popleft()
            capacity = sum(item.length for item in chain)
            if capacity < len(payload):
                self._add_used(queue, head, 0)
                completed = True
                continue
            position = 0
            for item in chain:
                chunk = payload[position : position + item.length]
                if chunk:
                    self._memory.write(item.address, chunk)
                position += len(chunk)
                if position == len(payload):
                    break
            self._add_used(queue, head, len(payload))
            completed = True
        return completed

    def close(self) -> None:
        self._backend.close()
