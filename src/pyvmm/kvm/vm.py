"""KVM VM lifecycle and memory registration."""

from __future__ import annotations

import ctypes
import fcntl
import os

from ..errors import KvmError, KvmIoctlError
from ..memory import GuestMemory
from .abi import (
    KVM_CREATE_IRQCHIP,
    KVM_CREATE_PIT2,
    KVM_CREATE_VCPU,
    KVM_IRQ_LINE,
    KVM_SET_TSS_ADDR,
    KVM_SET_USER_MEMORY_REGION,
    KvmPitConfig,
    KvmIrqLevel,
    KvmUserspaceMemoryRegion,
)


_LIBC = ctypes.CDLL(None, use_errno=True)
_LIBC.ioctl.argtypes = (ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong)
_LIBC.ioctl.restype = ctypes.c_int


class KvmVm:
    def __init__(self, vm_fd: int, system: "KvmSystem") -> None:
        self._fd: int | None = vm_fd
        self._system = system
        self._memory: GuestMemory | None = None

    @property
    def fd(self) -> int:
        if self._fd is None:
            raise KvmError("KVM VM handle is closed")
        return self._fd

    def _ioctl(self, request: int, argument: object = 0, operation: str = "ioctl") -> int:
        try:
            return fcntl.ioctl(self.fd, request, argument)  # type: ignore[arg-type]
        except OSError as exc:
            raise KvmIoctlError(operation, "KVM VM", exc) from exc

    def set_tss_address(self, tss_gpa: int = 0xFFFBD000) -> None:
        # KVM needs three reserved pages below 4 GiB.  Use libc so the unsigned
        # ioctl argument is not constrained by Python fcntl's signed C int.
        if not 0 <= tss_gpa <= 0xFFFFC000:
            raise ValueError("TSS address must leave three pages below 4 GiB")
        if _LIBC.ioctl(self.fd, KVM_SET_TSS_ADDR, tss_gpa) < 0:
            error_number = ctypes.get_errno()
            exc = OSError(error_number, os.strerror(error_number))
            raise KvmIoctlError("KVM_SET_TSS_ADDR", "KVM VM", exc) from exc

    def create_irqchip(self) -> None:
        self._ioctl(KVM_CREATE_IRQCHIP, operation="KVM_CREATE_IRQCHIP")

    def create_pit(self) -> None:
        self._ioctl(KVM_CREATE_PIT2, KvmPitConfig(), "KVM_CREATE_PIT2")

    def set_irq_line(self, irq: int, is_asserted: bool) -> None:
        if not 0 <= irq < 256:
            raise ValueError("IRQ must be between 0 and 255")
        self._ioctl(KVM_IRQ_LINE, KvmIrqLevel(irq=irq, level=is_asserted), "KVM_IRQ_LINE")

    def register_memory(self, memory: GuestMemory, slot: int = 0, guest_phys_addr: int = 0) -> None:
        if self._memory is not None:
            raise KvmError("this VM already owns a guest memory region")
        region = KvmUserspaceMemoryRegion(
            slot=slot,
            flags=0,
            guest_phys_addr=guest_phys_addr,
            memory_size=memory.size,
            userspace_addr=memory.host_address,
        )
        self._ioctl(KVM_SET_USER_MEMORY_REGION, region, "KVM_SET_USER_MEMORY_REGION")
        self._memory = memory

    def create_vcpu(self, vcpu_id: int = 0) -> "KvmVcpu":
        from .vcpu import KvmVcpu

        vcpu_fd = self._ioctl(KVM_CREATE_VCPU, vcpu_id, "KVM_CREATE_VCPU")
        try:
            return KvmVcpu(vcpu_fd, self._system.vcpu_mmap_size())
        except BaseException:
            os.close(vcpu_fd)
            raise

    def close(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None

    def __enter__(self) -> KvmVm:
        _ = self.fd
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()


from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .system import KvmSystem
    from .vcpu import KvmVcpu
