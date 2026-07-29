import struct
import unittest
from unittest.mock import patch

from pyvmm.backends.tap import IFF_NO_PI, IFF_TAP, TUNSETIFF, TapBackend
from pyvmm.errors import DeviceError


class TapBackendTests(unittest.TestCase):
    def test_open_attaches_named_tap_without_packet_info(self) -> None:
        response = struct.pack("16sH22x", b"tap0", IFF_TAP | IFF_NO_PI)
        with (
            patch("pyvmm.backends.tap.os.open", return_value=23) as open_fd,
            patch("pyvmm.backends.tap.fcntl.ioctl", return_value=response) as ioctl,
            patch("pyvmm.backends.tap.os.close") as close_fd,
        ):
            backend = TapBackend.open("tap0")
            backend.close()

        self.assertEqual(backend.name, "tap0")
        self.assertEqual(open_fd.call_args.args[0], "/dev/net/tun")
        self.assertEqual(ioctl.call_args.args[:2], (23, TUNSETIFF))
        requested_flags = struct.unpack_from("H", ioctl.call_args.args[2], 16)[0]
        self.assertEqual(requested_flags, IFF_TAP | IFF_NO_PI)
        close_fd.assert_called_once_with(23)

    def test_open_closes_fd_when_attach_fails(self) -> None:
        with (
            patch("pyvmm.backends.tap.os.open", return_value=23),
            patch("pyvmm.backends.tap.fcntl.ioctl", side_effect=OSError("denied")),
            patch("pyvmm.backends.tap.os.close") as close_fd,
            self.assertRaises(DeviceError),
        ):
            TapBackend.open("tap0")
        close_fd.assert_called_once_with(23)


if __name__ == "__main__":
    unittest.main()
