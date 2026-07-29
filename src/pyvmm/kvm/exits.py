"""Translate the public part of struct kvm_run into stable events."""

from __future__ import annotations

import ctypes
import mmap

from ..events import (
    DebugExit,
    ExitKind,
    FailEntryExit,
    InternalErrorExit,
    IoExit,
    MmioExit,
    VmExit,
)
from .abi import (
    KvmRunDebug,
    KvmRunFailEntry,
    KvmRunHeader,
    KvmRunInternalError,
    KvmRunIo,
    KvmRunMmio,
)
from .constants import (
    KVM_EXIT_DEBUG,
    KVM_EXIT_FAIL_ENTRY,
    KVM_EXIT_HLT,
    KVM_EXIT_INTERNAL_ERROR,
    KVM_EXIT_INTR,
    KVM_EXIT_IO,
    KVM_EXIT_MMIO,
    KVM_EXIT_SHUTDOWN,
)

_EXIT_KINDS = {
    KVM_EXIT_MMIO: ExitKind.MMIO,
    KVM_EXIT_DEBUG: ExitKind.DEBUG,
    KVM_EXIT_HLT: ExitKind.HLT,
    KVM_EXIT_SHUTDOWN: ExitKind.SHUTDOWN,
    KVM_EXIT_FAIL_ENTRY: ExitKind.FAIL_ENTRY,
    KVM_EXIT_INTERNAL_ERROR: ExitKind.INTERNAL_ERROR,
    KVM_EXIT_INTR: ExitKind.INTERRUPTED,
}


def decode_exit(run_mapping: mmap.mmap) -> VmExit:
    header = KvmRunHeader.from_buffer_copy(run_mapping, 0)
    reason = int(header.exit_reason)
    if reason == KVM_EXIT_IO:
        io = KvmRunIo.from_buffer_copy(run_mapping, ctypes.sizeof(KvmRunHeader))
        return IoExit(
            ExitKind.IO,
            reason,
            int(io.direction),
            int(io.size),
            int(io.port),
            int(io.count),
            int(io.data_offset),
        )
    if reason == KVM_EXIT_DEBUG:
        debug = KvmRunDebug.from_buffer_copy(run_mapping, ctypes.sizeof(KvmRunHeader))
        return DebugExit(
            ExitKind.DEBUG,
            reason,
            int(debug.exception),
            int(debug.pc),
            int(debug.dr6),
            int(debug.dr7),
        )
    if reason == KVM_EXIT_MMIO:
        mmio = KvmRunMmio.from_buffer_copy(run_mapping, ctypes.sizeof(KvmRunHeader))
        length = min(int(mmio.length), len(mmio.data))
        return MmioExit(
            ExitKind.MMIO,
            reason,
            int(mmio.phys_addr),
            bytes(mmio.data[:length]),
            bool(mmio.is_write),
        )
    if reason == KVM_EXIT_FAIL_ENTRY:
        failure = KvmRunFailEntry.from_buffer_copy(run_mapping, ctypes.sizeof(KvmRunHeader))
        return FailEntryExit(
            ExitKind.FAIL_ENTRY,
            reason,
            int(failure.hardware_entry_failure_reason),
            int(failure.cpu),
        )
    if reason == KVM_EXIT_INTERNAL_ERROR:
        internal = KvmRunInternalError.from_buffer_copy(run_mapping, ctypes.sizeof(KvmRunHeader))
        count = min(int(internal.ndata), len(internal.data))
        return InternalErrorExit(
            ExitKind.INTERNAL_ERROR,
            reason,
            int(internal.suberror),
            tuple(int(value) for value in internal.data[:count]),
        )
    return VmExit(_EXIT_KINDS.get(reason, ExitKind.UNKNOWN), reason)
