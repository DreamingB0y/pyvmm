import struct
import unittest
from collections.abc import Callable

from pyvmm.devices.mmio_bus import MmioBus
from pyvmm.devices.virtio_net import QUEUE_SIZE, VIRTIO_NET_HEADER_SIZE, VirtioNet
from pyvmm.errors import DeviceError
from pyvmm.memory import GuestMemory


class _FakeBackend:
    def __init__(self) -> None:
        self.receiver: Callable[[bytes], None] | None = None
        self.sent: list[bytes] = []
        self.closed = False

    def start(self, receive: Callable[[bytes], None]) -> None:
        self.receiver = receive

    def send(self, frame: bytes) -> None:
        self.sent.append(frame)

    def close(self) -> None:
        self.closed = True


def _write32(device: VirtioNet, offset: int, value: int) -> None:
    device.mmio_write(offset, value.to_bytes(4, "little"))


def _configure_queue(
    device: VirtioNet,
    index: int,
    desc: int,
    avail: int,
    used: int,
) -> None:
    _write32(device, 0x030, index)
    _write32(device, 0x038, 8)
    _write32(device, 0x080, desc)
    _write32(device, 0x090, avail)
    _write32(device, 0x0A0, used)
    _write32(device, 0x044, 1)


class VirtioNetTests(unittest.TestCase):
    def setUp(self) -> None:
        self.memory = GuestMemory(1 << 20)
        self.backend = _FakeBackend()
        self.irq_levels: list[bool] = []
        self.device = VirtioNet(
            self.memory,
            self.backend,
            b"\x52\x54\x00\x12\x34\x56",
            self.irq_levels.append,
        )

    def tearDown(self) -> None:
        self.device.close()
        self.memory.close()

    def test_mmio_identity_features_and_bus_dispatch(self) -> None:
        bus = MmioBus()
        bus.register(0xD0000000, 0x200, self.device)
        self.assertEqual(bus.read(0xD0000000, 4), b"virt")
        self.assertEqual(int.from_bytes(bus.read(0xD0000034, 4), "little"), QUEUE_SIZE)
        self.assertEqual(bus.read(0xD0000100, 6), b"\x52\x54\x00\x12\x34\x56")
        with self.assertRaises(DeviceError):
            bus.read(0xD0000200, 4)

    def test_transmit_descriptor_chain_to_backend(self) -> None:
        desc, avail, used = 0x1000, 0x2000, 0x3000
        header, payload = 0x4000, 0x5000
        frame = b"ethernet-frame"
        _configure_queue(self.device, 1, desc, avail, used)
        self.memory.write(header, bytes(VIRTIO_NET_HEADER_SIZE))
        self.memory.write(payload, frame)
        self.memory.write(desc, struct.pack("<QIHH", header, VIRTIO_NET_HEADER_SIZE, 1, 1))
        self.memory.write(desc + 16, struct.pack("<QIHH", payload, len(frame), 0, 0))
        self.memory.write(avail + 2, (1).to_bytes(2, "little"))
        self.memory.write(avail + 4, (0).to_bytes(2, "little"))

        _write32(self.device, 0x050, 1)

        self.assertEqual(self.backend.sent, [frame])
        self.assertEqual(int.from_bytes(self.memory.read(used + 2, 2), "little"), 1)
        self.assertEqual(struct.unpack("<II", self.memory.read(used + 4, 8)), (0, 0))
        self.assertEqual(self.irq_levels, [True])

    def test_receive_frame_fills_writable_chain(self) -> None:
        desc, avail, used = 0x6000, 0x7000, 0x8000
        buffer = 0x9000
        frame = b"incoming-frame"
        _configure_queue(self.device, 0, desc, avail, used)
        self.memory.write(desc, struct.pack("<QIHH", buffer, 2048, 2, 0))
        self.memory.write(avail + 2, (1).to_bytes(2, "little"))
        self.memory.write(avail + 4, (0).to_bytes(2, "little"))

        self.device.receive(frame)

        expected_length = VIRTIO_NET_HEADER_SIZE + len(frame)
        self.assertEqual(
            self.memory.read(buffer, expected_length),
            bytes(VIRTIO_NET_HEADER_SIZE) + frame,
        )
        self.assertEqual(
            struct.unpack("<II", self.memory.read(used + 4, 8)),
            (0, expected_length),
        )
        _write32(self.device, 0x064, 1)
        self.assertEqual(self.irq_levels, [True, False])


if __name__ == "__main__":
    unittest.main()
