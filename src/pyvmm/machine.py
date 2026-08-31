"""Machine composition, state transitions, and the vCPU run loop."""

from __future__ import annotations

import signal
import threading
from collections.abc import Callable
from enum import Enum, auto
from pathlib import Path
from typing import TextIO

from .backends.tap import TapBackend
from .config import VmConfig
from .devices.i8042 import I8042
from .devices.io_bus import IoBus
from .devices.mmio_bus import MmioBus
from .devices.rtc import RtcCmos
from .devices.uart16550 import Uart16550
from .devices.virtio_net import (
    VIRTIO_MMIO_BASE,
    VIRTIO_MMIO_SIZE,
    VIRTIO_NET_COMMAND_LINE,
    VIRTIO_NET_IRQ,
    VirtioNet,
)
from .errors import KvmCapabilityError, KvmError, PyVmmError, VmExitError
from .events import (
    DebugExit,
    ExitKind,
    FailEntryExit,
    InternalErrorExit,
    IoExit,
    MmioExit,
    VmExit,
)
from .kvm.abi import KvmRegs
from .kvm.constants import (
    KVM_CAP_EXT_CPUID,
    KVM_CAP_IMMEDIATE_EXIT,
    KVM_CAP_IRQCHIP,
    KVM_CAP_PIT2,
    KVM_CAP_SET_TSS_ADDR,
    KVM_CAP_USER_MEMORY,
    KVM_EXIT_IO_IN,
    KVM_EXIT_IO_OUT,
    KVM_EXIT_REASON_NAMES,
)
from .kvm.cpuid import configure_nested_virtualization
from .kvm.system import KvmSystem
from .kvm.vcpu import KvmVcpu
from .kvm.vm import KvmVm
from .linux.bios import BIOS_STUB_STACK_BYTES, PORT_TO_INTERRUPT
from .linux.bootparams import LinuxBootLayout, load_linux
from .linux.bzimage import BzImage
from .linux.e820 import standard_e820
from .memory import GuestMemory


class VmState(Enum):
    CREATED = auto()
    READY = auto()
    RUNNING = auto()
    PAUSED = auto()
    STOPPED = auto()
    FAILED = auto()


_ALLOWED_TRANSITIONS = {
    VmState.CREATED: {VmState.READY, VmState.FAILED, VmState.STOPPED},
    VmState.READY: {VmState.RUNNING, VmState.STOPPED, VmState.FAILED},
    VmState.RUNNING: {VmState.PAUSED, VmState.STOPPED, VmState.FAILED},
    VmState.PAUSED: {VmState.RUNNING, VmState.STOPPED, VmState.FAILED},
    VmState.STOPPED: set(),
    VmState.FAILED: {VmState.STOPPED},
}


class Machine:
    """A single-vCPU direct-boot Linux machine.

    `start` runs KVM in a dedicated non-daemon thread. The owning thread must call
    `close`, which joins it and releases vCPU, VM, memory, and system fds in reverse order.
    """

    def __init__(
        self,
        config: VmConfig,
        serial_output: "SerialOutput | None" = None,
        vm_exit_log: TextIO | None = None,
        extra_serial_outputs: tuple["SerialOutput", ...] = (),
    ) -> None:
        if len(extra_serial_outputs) > 3:
            raise PyVmmError("at most three additional serial ports are supported")
        self.config = config
        self._vm_exit_log = vm_exit_log
        self.state = VmState.CREATED
        self.last_error: BaseException | None = None
        self.last_exit: VmExit | None = None
        self.layout: LinuxBootLayout | None = None
        self._state_lock = threading.Lock()
        self._state_changed = threading.Condition(self._state_lock)
        self._stopped = threading.Event()
        self._resume = threading.Event()
        self._resume.set()
        self._stop_requested = False
        self._pause_requested = False
        self._thread: threading.Thread | None = None
        self._old_wakeup_handler: signal.Handlers | None = None
        self._system: KvmSystem | None = None
        self._vm: KvmVm | None = None
        self._vcpu: KvmVcpu | None = None
        self.memory: GuestMemory | None = None
        self.io_bus = IoBus()
        self.mmio_bus = MmioBus()
        self.network: VirtioNet | None = None
        self._uart_irq_lock = threading.Lock()
        self._uart_irq_sources: dict[int, set[int]] = {3: set(), 4: set()}
        uart_layout = ((0x3F8, 4), (0x2F8, 3), (0x3E8, 4), (0x2E8, 3))
        outputs = (serial_output, *extra_serial_outputs)
        self.uarts: list[Uart16550] = []
        for index, ((base_port, irq), output) in enumerate(
            zip(uart_layout, outputs, strict=False)
        ):
            uart = Uart16550(
                base_port=base_port,
                output=output,
                irq=lambda asserted, index=index, irq=irq: self._uart_irq(
                    index, irq, asserted
                ),
            )
            self.uarts.append(uart)
            self.io_bus.register(base_port, 8, uart)
        self.uart = self.uarts[0]
        self.io_bus.register(0x70, 2, RtcCmos())
        self.io_bus.register(0x60, 1, I8042(self.shutdown))
        self.io_bus.register(0x64, 1, I8042(self.shutdown))

    def _transition(self, target: VmState) -> None:
        with self._state_changed:
            if target not in _ALLOWED_TRANSITIONS[self.state]:
                raise PyVmmError(f"invalid VM state transition: {self.state.name} -> {target.name}")
            self.state = target
            self._state_changed.notify_all()

    @property
    def vcpu(self) -> KvmVcpu:
        if self._vcpu is None:
            raise PyVmmError("vCPU is not initialized")
        return self._vcpu

    def initialize(self, kvm_path: str = "/dev/kvm") -> LinuxBootLayout:
        if self.state is not VmState.CREATED:
            raise PyVmmError("machine can only be initialized once")
        self.config.validate()
        try:
            self._system = KvmSystem.open(kvm_path)
            self._system.require_extensions(
                {
                    KVM_CAP_USER_MEMORY: "user memory",
                    KVM_CAP_SET_TSS_ADDR: "set TSS address",
                    KVM_CAP_EXT_CPUID: "extended CPUID",
                    KVM_CAP_IRQCHIP: "in-kernel irqchip",
                    KVM_CAP_PIT2: "PIT2",
                    KVM_CAP_IMMEDIATE_EXIT: "immediate exit",
                }
            )
            self._vm = self._system.create_vm()
            self.memory = GuestMemory(self.config.memory_size)
            self._vm.register_memory(self.memory)
            self._vm.set_tss_address()
            self._vm.create_irqchip()
            self._vm.create_pit()
            self._vcpu = self._vm.create_vcpu()
            cpuid = self._system.supported_cpuid()
            nested_mode = configure_nested_virtualization(cpuid, self.config.nested)
            if self.config.nested and nested_mode is None:
                raise KvmCapabilityError(
                    "nested virtualization was requested, but KVM does not advertise VMX or SVM; "
                    "enable nested=1 for the host kvm_intel/kvm_amd module"
                )
            self._vcpu.set_cpuid(cpuid)
            command_line = self.config.command_line
            if self.config.tap_name is not None:
                command_line = f"{command_line} {VIRTIO_NET_COMMAND_LINE}"
                if len(command_line.encode()) + 1 > 4096:
                    raise PyVmmError(
                        "kernel command line with VirtIO network device exceeds 4096 bytes"
                    )
                backend = TapBackend.open(self.config.tap_name)
                self.network = VirtioNet(
                    self.memory,
                    backend,
                    self.config.mac_address,
                    self._network_irq,
                )
                self.mmio_bus.register(VIRTIO_MMIO_BASE, VIRTIO_MMIO_SIZE, self.network)
                self.network.start()
            image = BzImage.from_file(self.config.kernel)
            initrd = self._read_optional(self.config.initrd)
            self.layout = load_linux(self.memory, image, command_line, initrd)
            self._initialize_real_mode_registers()
            self._transition(VmState.READY)
            return self.layout
        except BaseException:
            self._mark_failed()
            self.close()
            raise

    @staticmethod
    def _read_optional(path: Path | None) -> bytes | None:
        if path is None:
            return None
        try:
            return path.read_bytes()
        except OSError as exc:
            raise PyVmmError(f"cannot read initramfs {path}: {exc}") from exc

    def _initialize_real_mode_registers(self) -> None:
        sregs = self.vcpu.get_sregs()
        for segment in (sregs.cs, sregs.ds, sregs.es, sregs.fs, sregs.gs, sregs.ss):
            segment.base = 0x10000
            segment.selector = 0x1000
        sregs.cr0 &= ~1
        self.vcpu.set_sregs(sregs)
        # Keep the setup stack at the top of its 64 KiB segment.  Linux clamps
        # its setup heap to 512 bytes below SP, so a mid-segment stack silently
        # discards much of the heap advertised by heap_end_ptr=0xfe00.
        self.vcpu.set_regs(KvmRegs(rip=0x200, rsp=0xFFFC, rbp=0, rflags=0x2))

    def start(self, paused: bool = False) -> None:
        if self.state is not VmState.READY:
            raise PyVmmError("machine must be READY before it can start")
        if threading.current_thread() is threading.main_thread() and hasattr(signal, "SIGUSR1"):
            self._old_wakeup_handler = signal.getsignal(signal.SIGUSR1)
            signal.signal(signal.SIGUSR1, lambda _signum, _frame: None)
        self._transition(VmState.RUNNING)
        if paused:
            # Hold the vCPU before it executes its first instruction so a
            # debugger attaches exactly at the guest entry point.  The run loop
            # blocks on `_resume.wait()`, so clearing it here parks the thread
            # in PAUSED without running any guest code.
            self._resume.clear()
            self._transition(VmState.PAUSED)
        self._thread = threading.Thread(target=self._run_loop, name="pyvmm-vcpu", daemon=False)
        self._thread.start()

    def _run_loop(self) -> None:
        try:
            while not self._stop_requested:
                self._resume.wait()
                if self._stop_requested:
                    break
                vm_exit = self.vcpu.run()
                self.last_exit = vm_exit
                if self._vm_exit_log is not None:
                    self._log_vm_exit(vm_exit)
                if vm_exit.kind is ExitKind.IO:
                    self._handle_io(vm_exit)
                elif vm_exit.kind is ExitKind.MMIO:
                    self._handle_mmio(vm_exit)
                elif vm_exit.kind is ExitKind.INTERRUPTED:
                    self.vcpu.clear_immediate_exit()
                    if self._pause_requested:
                        self._transition(VmState.PAUSED)
                        self._resume.clear()
                        self._pause_requested = False
                elif vm_exit.kind is ExitKind.HLT:
                    self._transition(VmState.STOPPED)
                    break
                elif vm_exit.kind is ExitKind.SHUTDOWN:
                    raise VmExitError("guest triple faulted (KVM_EXIT_SHUTDOWN)")
                elif vm_exit.kind is ExitKind.DEBUG:
                    # A debugger interrupt can race with a hardware breakpoint.
                    # Consume both stop requests so resume does not immediately
                    # produce a second, stale INTERRUPTED exit.
                    self.vcpu.clear_immediate_exit()
                    self._pause_requested = False
                    self._transition(VmState.PAUSED)
                    self._resume.clear()
                else:
                    raise VmExitError(
                        f"unrecoverable KVM exit {vm_exit.kind.name} ({vm_exit.reason})"
                    )
        except BaseException as exc:
            self.last_error = exc
            self._mark_failed()
        finally:
            self._stopped.set()

    def _log_vm_exit(self, vm_exit: VmExit) -> None:
        """Print one self-contained diagnostic line for every KVM exit."""
        details = [
            f"kind={vm_exit.kind.name}",
            f"reason={KVM_EXIT_REASON_NAMES.get(vm_exit.reason, 'UNKNOWN')}({vm_exit.reason})",
        ]

        if isinstance(vm_exit, IoExit):
            direction = {
                KVM_EXIT_IO_IN: "in",
                KVM_EXIT_IO_OUT: "out",
            }.get(vm_exit.direction, f"unknown({vm_exit.direction})")
            details.extend(
                (
                    f"direction={direction}",
                    f"port={vm_exit.port:#06x}",
                    f"size={vm_exit.size}",
                    f"count={vm_exit.count}",
                    f"data_offset={vm_exit.data_offset:#x}",
                )
            )
            if vm_exit.direction == KVM_EXIT_IO_OUT:
                size = vm_exit.size * vm_exit.count
                try:
                    details.append(
                        f"data={self.vcpu.read_run_data(vm_exit.data_offset, size).hex()}"
                    )
                except KvmError as exc:
                    details.append(f"data=<unavailable: {exc}>")
        elif isinstance(vm_exit, DebugExit):
            hit_slots = [slot for slot in range(4) if vm_exit.dr6 & (1 << slot)]
            if hit_slots:
                details.extend(
                    (
                        "cause=hardware-breakpoint",
                        f"breakpoint_slots={','.join(map(str, hit_slots))}",
                        f"breakpoint_address={vm_exit.pc:#018x}",
                    )
                )
            elif vm_exit.dr6 & (1 << 14):
                details.append("cause=single-step")
            elif vm_exit.exception == 3:
                details.append("cause=software-breakpoint")
            else:
                details.append("cause=debug-exception")
            details.extend(
                (
                    f"exception={vm_exit.exception}",
                    f"pc={vm_exit.pc:#018x}",
                    f"dr6={vm_exit.dr6:#018x}",
                    f"dr7={vm_exit.dr7:#018x}",
                )
            )
        elif isinstance(vm_exit, MmioExit):
            details.extend(
                (
                    f"direction={'write' if vm_exit.is_write else 'read'}",
                    f"physical_address={vm_exit.phys_addr:#018x}",
                    f"length={len(vm_exit.data)}",
                    f"data={vm_exit.data.hex()}",
                )
            )
        elif isinstance(vm_exit, FailEntryExit):
            details.extend(
                (
                    "cause=vcpu-entry-failure",
                    f"hardware_reason={vm_exit.hardware_reason:#018x}",
                    f"cpu={vm_exit.cpu}",
                )
            )
        elif isinstance(vm_exit, InternalErrorExit):
            details.extend(
                (
                    "cause=kvm-internal-error",
                    f"suberror={vm_exit.suberror}",
                    "data=" + ",".join(f"{value:#018x}" for value in vm_exit.data),
                )
            )
        elif vm_exit.kind is ExitKind.HLT:
            details.append("cause=guest-hlt")
        elif vm_exit.kind is ExitKind.SHUTDOWN:
            details.append("cause=guest-triple-fault")
        elif vm_exit.kind is ExitKind.INTERRUPTED:
            cause = "pause-request" if self._pause_requested else "signal-or-immediate-exit"
            details.append(f"cause={cause}")

        if not isinstance(vm_exit, IoExit):
            try:
                regs = self.vcpu.get_regs()
                sregs = self.vcpu.get_sregs()
                details.extend(
                    (
                        f"cs:rip={int(sregs.cs.selector):04x}:{int(regs.rip):016x}",
                        f"rsp={int(regs.rsp):#018x}",
                        f"rflags={int(regs.rflags):#018x}",
                    )
                )
            except KvmError as exc:
                details.append(f"registers=<unavailable: {exc}>")

        if self._vm_exit_log is not None:
            print(
                "pyvmm: vCPU exit " + " ".join(details),
                file=self._vm_exit_log,
                flush=not isinstance(vm_exit, IoExit),
            )

    def _handle_io(self, vm_exit: IoExit) -> None:
        if vm_exit.port in PORT_TO_INTERRUPT and vm_exit.direction == KVM_EXIT_IO_OUT:
            self._handle_bios_interrupt(PORT_TO_INTERRUPT[vm_exit.port])
            return
        total = vm_exit.size * vm_exit.count
        if vm_exit.direction == KVM_EXIT_IO_OUT:
            content = self.vcpu.read_run_data(vm_exit.data_offset, total)
            for index in range(vm_exit.count):
                start = index * vm_exit.size
                value = int.from_bytes(content[start : start + vm_exit.size], "little")
                self.io_bus.io_out(vm_exit.port, vm_exit.size, value)
        elif vm_exit.direction == KVM_EXIT_IO_IN:
            result = bytearray()
            for _ in range(vm_exit.count):
                value = self.io_bus.io_in(vm_exit.port, vm_exit.size)
                result.extend(value.to_bytes(vm_exit.size, "little"))
            self.vcpu.write_run_data(vm_exit.data_offset, bytes(result))
        else:
            raise VmExitError(f"unknown KVM I/O direction {vm_exit.direction}")

    def _uart_irq(self, source: int, irq: int, is_asserted: bool) -> None:
        with self._uart_irq_lock:
            sources = self._uart_irq_sources[irq]
            if is_asserted:
                sources.add(source)
            else:
                sources.discard(source)
            if self._vm is not None:
                self._vm.set_irq_line(irq, bool(sources))

    def _network_irq(self, is_asserted: bool) -> None:
        if self._vm is not None:
            self._vm.set_irq_line(VIRTIO_NET_IRQ, is_asserted)

    def _handle_mmio(self, vm_exit: MmioExit) -> None:
        if vm_exit.is_write:
            self.mmio_bus.write(vm_exit.phys_addr, vm_exit.data)
        else:
            response = self.mmio_bus.read(vm_exit.phys_addr, len(vm_exit.data))
            self.vcpu.complete_mmio_read(response)

    def _set_interrupt_carry(self, is_set: bool, stack_gpa: int) -> None:
        if self.memory is None:
            raise PyVmmError("guest memory is not initialized")
        flags = int.from_bytes(self.memory.read(stack_gpa + 4, 2), "little")
        flags = flags | 1 if is_set else flags & ~1
        self.memory.write(stack_gpa + 4, flags.to_bytes(2, "little"))

    def _handle_bios_interrupt(self, interrupt: int) -> None:
        """Serve the handful of legacy calls made by Linux setup."""
        if self.memory is None:
            raise PyVmmError("guest memory is not initialized")
        if interrupt < 0x10:
            raise VmExitError(f"guest raised real-mode CPU exception vector {interrupt:#x}")
        regs = self.vcpu.get_regs()
        sregs = self.vcpu.get_sregs()
        stack_gpa = int(sregs.ss.base) + (int(regs.rsp) & 0xFFFF)
        # The stub's temporary bridge port replaced EDX. Restore the saved
        # guest value for the BIOS service, then save any returned EDX value
        # back into the slot consumed by `pop edx`.
        regs.rdx = int.from_bytes(self.memory.read(stack_gpa, BIOS_STUB_STACK_BYTES), "little")
        carry = False
        if interrupt == 0x10:
            if (regs.rax >> 8) & 0xFF == 0x0F:
                regs.rax = (regs.rax & ~0xFFFF) | 0x5003
        elif interrupt == 0x12:
            regs.rax = (regs.rax & ~0xFFFF) | 640
        elif interrupt == 0x15 and regs.rax & 0xFFFFFFFF == 0xE820:
            entries = standard_e820(self.memory.size)
            index = int(regs.rbx & 0xFFFFFFFF)
            if regs.rdx & 0xFFFFFFFF != 0x534D4150 or index >= len(entries):
                carry = True
            else:
                destination_gpa = int(sregs.es.base) + (int(regs.rdi) & 0xFFFF)
                self.memory.write(destination_gpa, entries[index].pack())
                regs.rax = (regs.rax & ~0xFFFFFFFF) | 0x534D4150
                regs.rcx = (regs.rcx & ~0xFFFFFFFF) | 20
                next_index = index + 1
                continuation = next_index if next_index < len(entries) else 0
                regs.rbx = (regs.rbx & ~0xFFFFFFFF) | continuation
        elif interrupt == 0x15 and regs.rax & 0xFFFF == 0xE801:
            below_16m_kib = min(max(self.memory.size - 0x100000, 0) >> 10, 15 << 10)
            above_16m_blocks = max(self.memory.size - 0x1000000, 0) >> 16
            regs.rax = (regs.rax & ~0xFFFF) | below_16m_kib
            regs.rcx = (regs.rcx & ~0xFFFF) | below_16m_kib
            regs.rbx = (regs.rbx & ~0xFFFF) | above_16m_blocks
            regs.rdx = (regs.rdx & ~0xFFFF) | above_16m_blocks
        elif interrupt == 0x15 and (regs.rax >> 8) & 0xFF == 0x88:
            extended_kib = min(max(self.memory.size - 0x100000, 0) >> 10, 0xFFFF)
            regs.rax = (regs.rax & ~0xFFFF) | extended_kib
        else:
            carry = True
        self.memory.write(
            stack_gpa,
            int(regs.rdx & 0xFFFFFFFF).to_bytes(BIOS_STUB_STACK_BYTES, "little"),
        )
        self._set_interrupt_carry(carry, stack_gpa + BIOS_STUB_STACK_BYTES)
        self.vcpu.set_regs(regs)

    def _wake_vcpu(self) -> None:
        if self._vcpu is None or self._thread is None:
            return
        self._vcpu.request_immediate_exit()
        if (
            self._old_wakeup_handler is not None
            and self._thread.ident is not None
            and hasattr(signal, "SIGUSR1")
        ):
            signal.pthread_kill(self._thread.ident, signal.SIGUSR1)

    def pause(self) -> None:
        if self.state is not VmState.RUNNING:
            raise PyVmmError("only a running machine can be paused")
        self._pause_requested = True
        self._wake_vcpu()

    def resume(self) -> None:
        if self.state is not VmState.PAUSED:
            raise PyVmmError("only a paused machine can be resumed")
        self._transition(VmState.RUNNING)
        self._resume.set()

    def shutdown(self) -> None:
        if self.state in {VmState.STOPPED, VmState.FAILED}:
            return
        self._stop_requested = True
        self._resume.set()
        self._wake_vcpu()

    def wait(self, timeout: float | None = None) -> bool:
        return self._stopped.wait(timeout)

    def wait_for_state(self, target: VmState, timeout: float | None = None) -> bool:
        """Wait for a state transition without polling the vCPU."""
        with self._state_changed:
            return self._state_changed.wait_for(lambda: self.state is target, timeout)

    def wait_until_inactive(self, timeout: float | None = None) -> bool:
        """Wait until execution pauses, stops, or fails."""
        inactive = {VmState.PAUSED, VmState.STOPPED, VmState.FAILED}
        with self._state_changed:
            return self._state_changed.wait_for(lambda: self.state in inactive, timeout)

    def _mark_failed(self) -> None:
        with self._state_changed:
            if self.state is not VmState.STOPPED:
                self.state = VmState.FAILED
                self._state_changed.notify_all()

    def close(self) -> None:
        self.shutdown()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=5)
            if self._thread.is_alive():
                raise KvmError("vCPU thread did not stop within five seconds")
            self._thread = None
        if self.network is not None:
            self.network.close()
            self.network = None
        if self._vcpu is not None:
            self._vcpu.close()
            self._vcpu = None
        if self._vm is not None:
            self._vm.close()
            self._vm = None
        if self.memory is not None:
            self.memory.close()
            self.memory = None
        if self._system is not None:
            self._system.close()
            self._system = None
        can_restore_signal = (
            self._old_wakeup_handler is not None
            and threading.current_thread() is threading.main_thread()
        )
        if can_restore_signal:
            signal.signal(signal.SIGUSR1, self._old_wakeup_handler)
            self._old_wakeup_handler = None
        if self.state is not VmState.STOPPED:
            if self.state is VmState.FAILED:
                self._transition(VmState.STOPPED)
            elif VmState.STOPPED in _ALLOWED_TRANSITIONS[self.state]:
                self._transition(VmState.STOPPED)
        self._stopped.set()

    def __enter__(self) -> Machine:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()


SerialOutput = Callable[[bytes], None]
