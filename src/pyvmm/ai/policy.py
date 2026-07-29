"""Allowlist policy for AI-facing actions."""

from dataclasses import dataclass, field
from enum import Enum

from ..errors import PyVmmError


class Action(Enum):
    READ_REGISTERS = "read_registers"
    READ_MEMORY = "read_memory"
    PAUSE = "pause"
    RESUME = "resume"
    SINGLE_STEP = "single_step"
    ADD_BREAKPOINT = "add_breakpoint"
    REMOVE_BREAKPOINT = "remove_breakpoint"


@dataclass(slots=True)
class Policy:
    allowed: set[Action] = field(
        default_factory=lambda: {Action.READ_REGISTERS, Action.READ_MEMORY, Action.PAUSE}
    )

    def require(self, action: Action) -> None:
        if action not in self.allowed:
            raise PyVmmError(f"AI action is not allowed by policy: {action.value}")
