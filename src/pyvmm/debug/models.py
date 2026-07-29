"""Immutable debugger return models."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class RegisterSnapshot:
    rax: int
    rbx: int
    rcx: int
    rdx: int
    rsi: int
    rdi: int
    rsp: int
    rbp: int
    rip: int
    rflags: int
