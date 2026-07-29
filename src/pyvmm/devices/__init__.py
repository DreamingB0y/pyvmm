"""Port-mapped devices needed by the minimal machine."""

from .io_bus import IoBus
from .uart16550 import Uart16550

__all__ = ["IoBus", "Uart16550"]
