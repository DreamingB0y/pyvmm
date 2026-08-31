"""Narrow typed facade; deliberately exposes no arbitrary command execution."""

from dataclasses import asdict
from typing import Any

from ..debug.engine import Debugger
from ..machine import Machine
from .policy import Action, Policy


class DebugTools:
    def __init__(self, machine: Machine, policy: Policy | None = None) -> None:
        self.machine = machine
        self.debugger = Debugger(machine)
        self.policy = policy or Policy()
        self.audit_log: list[dict[str, Any]] = []

    def _audit(self, action: Action, arguments: dict[str, Any]) -> None:
        self.audit_log.append({"action": action.value, "arguments": arguments})

    def read_registers(self) -> dict[str, int]:
        self.policy.require(Action.READ_REGISTERS)
        return asdict(self.debugger.read_registers())

    def read_memory(self, gpa: int, size: int) -> bytes:
        self.policy.require(Action.READ_MEMORY)
        return self.debugger.read_physical_memory(gpa, size)

    def pause(self) -> None:
        self.policy.require(Action.PAUSE)
        self._audit(Action.PAUSE, {})
        self.machine.pause()

    def resume(self) -> None:
        self.policy.require(Action.RESUME)
        self._audit(Action.RESUME, {})
        self.debugger.continue_execution()

    def single_step(self) -> None:
        self.policy.require(Action.SINGLE_STEP)
        self._audit(Action.SINGLE_STEP, {})
        self.debugger.single_step()

    def add_breakpoint(self, address_gva: int) -> int:
        self.policy.require(Action.ADD_BREAKPOINT)
        self._audit(Action.ADD_BREAKPOINT, {"address_gva": address_gva})
        return self.debugger.add_breakpoint(address_gva).slot

    def remove_breakpoint(self, slot: int) -> None:
        self.policy.require(Action.REMOVE_BREAKPOINT)
        self._audit(Action.REMOVE_BREAKPOINT, {"slot": slot})
        self.debugger.remove_breakpoint(slot)
