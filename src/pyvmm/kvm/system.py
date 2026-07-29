"""Owner of the system KVM file descriptor."""

from __future__ import annotations

import errno
import fcntl
import os
import platform

from ..errors import KvmCapabilityError, KvmError, KvmIoctlError
from .abi import (
    KVM_CHECK_EXTENSION,
    KVM_CREATE_VM,
    KVM_GET_API_VERSION,
    KVM_GET_SUPPORTED_CPUID,
    KVM_GET_VCPU_MMAP_SIZE,
)
from .constants import KVM_API_VERSION


class KvmSystem:
    """A checked `/dev/kvm` handle; use as a context manager."""

    def __init__(self, system_fd: int, path: str) -> None:
        self._fd: int | None = system_fd
        self.path = path

    @classmethod
    def open(cls, path: str = "/dev/kvm") -> KvmSystem:
        if platform.machine() not in {"x86_64", "AMD64"}:
            raise KvmError(f"pyvmm requires an x86_64 host, found {platform.machine()}")
        try:
            system_fd = os.open(path, os.O_RDWR | os.O_CLOEXEC)
        except OSError as exc:
            raise KvmError(f"cannot open {path}: [errno {exc.errno}] {exc.strerror}") from exc
        system = cls(system_fd, path)
        try:
            version = system.api_version()
            if version != KVM_API_VERSION:
                raise KvmError(f"unsupported KVM API version {version}; expected {KVM_API_VERSION}")
        except BaseException:
            system.close()
            raise
        return system

    @property
    def fd(self) -> int:
        if self._fd is None:
            raise KvmError("KVM system handle is closed")
        return self._fd

    def _ioctl_int(self, request: int, argument: int = 0, operation: str = "ioctl") -> int:
        try:
            return fcntl.ioctl(self.fd, request, argument)
        except OSError as exc:
            raise KvmIoctlError(operation, "KVM system", exc) from exc

    def api_version(self) -> int:
        return self._ioctl_int(KVM_GET_API_VERSION, operation="KVM_GET_API_VERSION")

    def check_extension(self, capability: int) -> int:
        return self._ioctl_int(KVM_CHECK_EXTENSION, capability, "KVM_CHECK_EXTENSION")

    def require_extensions(self, capabilities: dict[int, str]) -> None:
        missing = [
            name for number, name in capabilities.items() if self.check_extension(number) <= 0
        ]
        if missing:
            raise KvmCapabilityError("missing required KVM capabilities: " + ", ".join(missing))

    def vcpu_mmap_size(self) -> int:
        size = self._ioctl_int(KVM_GET_VCPU_MMAP_SIZE, operation="KVM_GET_VCPU_MMAP_SIZE")
        if size <= 0:
            raise KvmError(f"KVM returned invalid vCPU mmap size {size}")
        return size

    def supported_cpuid(self, initial_entries: int = 256) -> bytearray:
        if not 1 <= initial_entries <= 4096:
            raise ValueError("initial_entries must be between 1 and 4096")
        entry_count = initial_entries
        while True:
            # struct kvm_cpuid2 followed by entry_count kvm_cpuid_entry2 values.
            cpuid = bytearray(8 + entry_count * 40)
            cpuid[:4] = entry_count.to_bytes(4, "little")
            try:
                fcntl.ioctl(self.fd, KVM_GET_SUPPORTED_CPUID, cpuid, True)
            except OSError as exc:
                required = int.from_bytes(cpuid[:4], "little")
                if exc.errno == errno.E2BIG and entry_count < required <= 4096:
                    entry_count = required
                    continue
                raise KvmIoctlError("KVM_GET_SUPPORTED_CPUID", "KVM system", exc) from exc
            count = int.from_bytes(cpuid[:4], "little")
            if count > entry_count:
                raise KvmError(
                    f"KVM returned {count} CPUID entries into a {entry_count}-entry buffer"
                )
            return cpuid[: 8 + count * 40]

    def create_vm(self) -> "KvmVm":
        from .vm import KvmVm

        vm_fd = self._ioctl_int(KVM_CREATE_VM, operation="KVM_CREATE_VM")
        return KvmVm(vm_fd, self)

    def close(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None

    def __enter__(self) -> KvmSystem:
        _ = self.fd
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()


# Avoid a runtime import cycle while preserving the public return annotation.
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .vm import KvmVm
