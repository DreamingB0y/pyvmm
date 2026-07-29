"""Helpers for selecting virtualization features in a KVM CPUID table."""

from __future__ import annotations

import struct

from ..errors import KvmError

_CPUID_HEADER_SIZE = 8
_CPUID_ENTRY = struct.Struct("<10I")
_CPUID_1 = 0x00000001
_CPUID_8000_0001 = 0x80000001
_CPUID_ECX_VMX = 1 << 5
_CPUID_ECX_SVM = 1 << 2


def _validate(cpuid: bytearray) -> int:
    if len(cpuid) < _CPUID_HEADER_SIZE:
        raise KvmError("KVM CPUID table is shorter than its header")
    count = int.from_bytes(cpuid[:4], "little")
    expected = _CPUID_HEADER_SIZE + count * _CPUID_ENTRY.size
    if len(cpuid) != expected:
        raise KvmError(
            f"KVM CPUID table has {len(cpuid)} bytes; expected {expected} for {count} entries"
        )
    return count


def nested_virtualization_mode(cpuid: bytearray) -> str | None:
    """Return the nested virtualization interface advertised by KVM."""
    count = _validate(cpuid)
    modes: list[str] = []
    for entry_index in range(count):
        offset = _CPUID_HEADER_SIZE + entry_index * _CPUID_ENTRY.size
        function, _index, _flags, _eax, _ebx, ecx, _edx, *_padding = (
            _CPUID_ENTRY.unpack_from(cpuid, offset)
        )
        if function == _CPUID_1 and ecx & _CPUID_ECX_VMX:
            modes.append("vmx")
        elif function == _CPUID_8000_0001 and ecx & _CPUID_ECX_SVM:
            modes.append("svm")
    return modes[0] if modes else None


def configure_nested_virtualization(cpuid: bytearray, enabled: bool) -> str | None:
    """Enable the host-supported VMX/SVM interface or hide it from the guest.

    KVM_GET_SUPPORTED_CPUID reports VMX/SVM only when the corresponding host
    KVM module can virtualize it.  Keeping that bit for an opted-in guest is
    therefore the KVM UAPI mechanism for enabling nested virtualization.
    """
    mode = nested_virtualization_mode(cpuid)
    if enabled:
        return mode

    count = _validate(cpuid)
    for entry_index in range(count):
        offset = _CPUID_HEADER_SIZE + entry_index * _CPUID_ENTRY.size
        fields = list(_CPUID_ENTRY.unpack_from(cpuid, offset))
        if fields[0] == _CPUID_1:
            fields[5] &= ~_CPUID_ECX_VMX
        elif fields[0] == _CPUID_8000_0001:
            fields[5] &= ~_CPUID_ECX_SVM
        _CPUID_ENTRY.pack_into(cpuid, offset, *fields)
    return None
