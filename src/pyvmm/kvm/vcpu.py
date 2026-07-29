"""KVM vCPU control and run mapping."""

from __future__ import annotations

import errno
import ctypes
import fcntl
import mmap
import os

from ..errors import KvmError, KvmIoctlError
from ..events import ExitKind, VmExit
from .abi import (
    KVM_GET_REGS,
    KVM_GET_SREGS,
    KVM_RUN,
    KVM_SET_CPUID2,
    KVM_SET_GUEST_DEBUG,
    KVM_SET_REGS,
    KVM_SET_SREGS,
    KvmGuestDebug,
    KvmRegs,
    KvmRunHeader,
    KvmRunMmio,
    KvmSregs,
)
from .exits import decode_exit


_LIBC = ctypes.CDLL(None, use_errno=True)
_LIBC.ioctl.argtypes = (ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong)
_LIBC.ioctl.restype = ctypes.c_int


class KvmVcpu:
    def __init__(self, vcpu_fd: int, run_size: int) -> None:
        self._fd: int | None = vcpu_fd
        self._run = mmap.mmap(
            vcpu_fd,
            run_size,
            flags=mmap.MAP_SHARED,
            prot=mmap.PROT_READ | mmap.PROT_WRITE,
        )

    @property
    def fd(self) -> int:
        if self._fd is None:
            raise KvmError("KVM vCPU handle is closed")
        return self._fd

    def _ioctl(self, request: int, argument: object = 0, operation: str = "ioctl") -> int:
        try:
            return fcntl.ioctl(self.fd, request, argument)  # type: ignore[arg-type]
        except OSError as exc:
            raise KvmIoctlError(operation, "KVM vCPU", exc) from exc

    def get_regs(self) -> KvmRegs:
        regs = KvmRegs()
        self._ioctl(KVM_GET_REGS, regs, "KVM_GET_REGS")
        return regs

    def set_regs(self, regs: KvmRegs) -> None:
        self._ioctl(KVM_SET_REGS, regs, "KVM_SET_REGS")

    def get_sregs(self) -> KvmSregs:
        sregs = KvmSregs()
        self._ioctl(KVM_GET_SREGS, sregs, "KVM_GET_SREGS")
        return sregs

    def set_sregs(self, sregs: KvmSregs) -> None:
        self._ioctl(KVM_SET_SREGS, sregs, "KVM_SET_SREGS")

    def set_cpuid(self, cpuid: bytearray) -> None:
        self._ioctl(KVM_SET_CPUID2, cpuid, "KVM_SET_CPUID2")

    def set_guest_debug(self, debug: KvmGuestDebug) -> None:
        self._ioctl(KVM_SET_GUEST_DEBUG, debug, "KVM_SET_GUEST_DEBUG")

    def run(self) -> VmExit:
        # Python 3.14 retries fcntl.ioctl automatically after EINTR.  KVM_RUN
        # deliberately uses EINTR together with immediate_exit to kick a vCPU,
        # so call libc directly for this one ioctl.
        if _LIBC.ioctl(self.fd, KVM_RUN, 0) < 0:
            error_number = ctypes.get_errno()
            if error_number == errno.EINTR:
                return VmExit(ExitKind.INTERRUPTED, 10)
            exc = OSError(error_number, os.strerror(error_number))
            raise KvmIoctlError("KVM_RUN", "KVM vCPU", exc) from exc
        return decode_exit(self._run)

    def request_immediate_exit(self) -> None:
        header = KvmRunHeader.from_buffer(self._run)
        header.immediate_exit = 1
        del header

    def clear_immediate_exit(self) -> None:
        header = KvmRunHeader.from_buffer(self._run)
        header.immediate_exit = 0
        del header

    def read_run_data(self, offset: int, size: int) -> bytes:
        if offset < 0 or size < 0 or offset > len(self._run) or size > len(self._run) - offset:
            raise KvmError("KVM run data lies outside the shared mapping")
        return self._run[offset : offset + size]

    def write_run_data(self, offset: int, content: bytes) -> None:
        if offset < 0 or offset > len(self._run) or len(content) > len(self._run) - offset:
            raise KvmError("KVM run data lies outside the shared mapping")
        self._run[offset : offset + len(content)] = content

    def complete_mmio_read(self, content: bytes) -> None:
        if not 0 < len(content) <= 8:
            raise KvmError("KVM MMIO responses must contain between one and eight bytes")
        payload = KvmRunMmio.from_buffer(self._run, ctypes.sizeof(KvmRunHeader))
        if payload.is_write or payload.length != len(content):
            del payload
            raise KvmError("MMIO response does not match the current KVM exit")
        payload.data[: len(content)] = content
        del payload

    def close(self) -> None:
        if self._fd is not None:
            self._run.close()
            os.close(self._fd)
            self._fd = None

    def __enter__(self) -> KvmVcpu:
        _ = self.fd
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()
