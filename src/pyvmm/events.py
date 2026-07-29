"""Immutable events passed between the runtime and debugger."""

from __future__ import annotations

import threading
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum, auto
from typing import TypeVar


class ExitKind(Enum):
    IO = auto()
    MMIO = auto()
    DEBUG = auto()
    HLT = auto()
    SHUTDOWN = auto()
    FAIL_ENTRY = auto()
    INTERNAL_ERROR = auto()
    INTERRUPTED = auto()
    UNKNOWN = auto()


@dataclass(frozen=True, slots=True)
class VmExit:
    kind: ExitKind
    reason: int


@dataclass(frozen=True, slots=True)
class IoExit(VmExit):
    direction: int
    size: int
    port: int
    count: int
    data_offset: int


@dataclass(frozen=True, slots=True)
class DebugExit(VmExit):
    exception: int
    pc: int
    dr6: int
    dr7: int


@dataclass(frozen=True, slots=True)
class MmioExit(VmExit):
    phys_addr: int
    data: bytes
    is_write: bool


@dataclass(frozen=True, slots=True)
class FailEntryExit(VmExit):
    hardware_reason: int
    cpu: int


@dataclass(frozen=True, slots=True)
class InternalErrorExit(VmExit):
    suberror: int
    data: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class StopEvent:
    reason: str
    rip_gva: int


EventT = TypeVar("EventT")


class EventBus:
    """Small synchronous event bus with thread-safe subscription snapshots."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: dict[type[object], list[Callable[[object], None]]] = defaultdict(list)

    def subscribe(self, event_type: type[EventT], callback: Callable[[EventT], None]) -> None:
        with self._lock:
            callbacks = self._subscribers[event_type]
            if callback not in callbacks:
                callbacks.append(callback)  # type: ignore[arg-type]

    def unsubscribe(self, event_type: type[EventT], callback: Callable[[EventT], None]) -> None:
        with self._lock:
            callbacks = self._subscribers[event_type]
            if callback in callbacks:
                callbacks.remove(callback)  # type: ignore[arg-type]

    def publish(self, event: object) -> None:
        with self._lock:
            callbacks = tuple(self._subscribers[type(event)])
        for callback in callbacks:
            callback(event)
