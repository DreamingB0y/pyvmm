"""KVM constants and Linux ioctl encoding helpers."""

import ctypes

KVMIO = 0xAE
KVM_API_VERSION = 12

IOC_NRBITS = 8
IOC_TYPEBITS = 8
IOC_SIZEBITS = 14
IOC_NRSHIFT = 0
IOC_TYPESHIFT = IOC_NRSHIFT + IOC_NRBITS
IOC_SIZESHIFT = IOC_TYPESHIFT + IOC_TYPEBITS
IOC_DIRSHIFT = IOC_SIZESHIFT + IOC_SIZEBITS
IOC_NONE = 0
IOC_WRITE = 1
IOC_READ = 2


def _ioc(direction: int, kind: int, number: int, size: int) -> int:
    return (
        direction << IOC_DIRSHIFT
        | kind << IOC_TYPESHIFT
        | number << IOC_NRSHIFT
        | size << IOC_SIZESHIFT
    )


def _io(number: int) -> int:
    return _ioc(IOC_NONE, KVMIO, number, 0)


def _ior(number: int, structure: type[ctypes.Structure]) -> int:
    return _ioc(IOC_READ, KVMIO, number, ctypes.sizeof(structure))


def _iow(number: int, structure: type[ctypes.Structure]) -> int:
    return _ioc(IOC_WRITE, KVMIO, number, ctypes.sizeof(structure))


def _iowr(number: int, structure: type[ctypes.Structure]) -> int:
    return _ioc(IOC_READ | IOC_WRITE, KVMIO, number, ctypes.sizeof(structure))


# Capabilities used by the MVP. Values are stable UAPI identifiers.
KVM_CAP_IRQCHIP = 0
KVM_CAP_USER_MEMORY = 3
KVM_CAP_SET_TSS_ADDR = 4
KVM_CAP_EXT_CPUID = 7
KVM_CAP_NR_VCPUS = 9
KVM_CAP_SET_GUEST_DEBUG = 23
KVM_CAP_PIT2 = 33
KVM_CAP_GUEST_DEBUG_HW_BPS = 119
KVM_CAP_IMMEDIATE_EXIT = 136
KVM_CAP_NESTED_STATE = 157

KVM_EXIT_UNKNOWN = 0
KVM_EXIT_EXCEPTION = 1
KVM_EXIT_IO = 2
KVM_EXIT_HYPERCALL = 3
KVM_EXIT_DEBUG = 4
KVM_EXIT_HLT = 5
KVM_EXIT_MMIO = 6
KVM_EXIT_IRQ_WINDOW_OPEN = 7
KVM_EXIT_SHUTDOWN = 8
KVM_EXIT_FAIL_ENTRY = 9
KVM_EXIT_INTR = 10
KVM_EXIT_INTERNAL_ERROR = 17

KVM_EXIT_REASON_NAMES = {
    KVM_EXIT_UNKNOWN: "KVM_EXIT_UNKNOWN",
    KVM_EXIT_EXCEPTION: "KVM_EXIT_EXCEPTION",
    KVM_EXIT_IO: "KVM_EXIT_IO",
    KVM_EXIT_HYPERCALL: "KVM_EXIT_HYPERCALL",
    KVM_EXIT_DEBUG: "KVM_EXIT_DEBUG",
    KVM_EXIT_HLT: "KVM_EXIT_HLT",
    KVM_EXIT_MMIO: "KVM_EXIT_MMIO",
    KVM_EXIT_IRQ_WINDOW_OPEN: "KVM_EXIT_IRQ_WINDOW_OPEN",
    KVM_EXIT_SHUTDOWN: "KVM_EXIT_SHUTDOWN",
    KVM_EXIT_FAIL_ENTRY: "KVM_EXIT_FAIL_ENTRY",
    KVM_EXIT_INTR: "KVM_EXIT_INTR",
    KVM_EXIT_INTERNAL_ERROR: "KVM_EXIT_INTERNAL_ERROR",
}

KVM_EXIT_IO_IN = 0
KVM_EXIT_IO_OUT = 1

KVM_GUESTDBG_ENABLE = 0x00000001
KVM_GUESTDBG_SINGLESTEP = 0x00000002
KVM_GUESTDBG_USE_SW_BP = 0x00010000
KVM_GUESTDBG_USE_HW_BP = 0x00020000
