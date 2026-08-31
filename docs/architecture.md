# pyvmm 总体架构

## 1. 目标

pyvmm 是一个最小但边界清晰的 Linux/KVM VMM。它需要做到：

1. 通过 `/dev/kvm` 创建并运行 x86_64 guest。
2. 加载 Linux bzImage 和 initramfs。
3. 通过串口提供可交互的 BusyBox shell。
4. 为内核源码调试提供暂停、单步、断点、寄存器、内存和符号能力。
5. 为后续 AI 调试提供稳定、类型化、可审计的操作接口。

“最小”的含义是只实现 Linux 启动所需的机器环境，不追求通用 PC 兼容性。

## 2. 非目标

MVP 明确不实现：

- 完整 BIOS、UEFI 或 GRUB 启动；
- 完整 i440FX/Q35 芯片组；
- PCI、USB、图形设备和声卡；
- 持久化块设备；
- 多 vCPU、NUMA、热插拔和迁移；
- 任意操作系统兼容；
- 在 AI 层执行任意 shell、Python 或 GDB 命令。

如果未来需要其中某项能力，必须先新增 ADR，说明使用场景、兼容成本和测试方案。

## 3. 系统分层

```text
CLI / Debug API / AI tools
              |
         DebugSession
       /       |       \
 Machine    Debugger   EventBus
    |           |
 KVM VM     Symbols/DWARF
    |
 Exit dispatcher
    |
 I/O bus -- UART / RTC / i8042
 MMIO bus -- VirtIO net -- TAP backend
```

各层只向上一层暴露稳定接口：

- `kvm`：Linux KVM UAPI 的薄封装，不包含 Linux 启动知识。
- `machine`：持有 VM、vCPU、内存和设备，驱动运行循环。
- `linux`：解析 bzImage，构造 boot params，放置 initramfs 和命令行。
- `devices`：处理端口 I/O、MMIO 和 VirtIO 队列；设备之间不直接引用。
- `backends`：封装 TAP 等宿主 I/O 端点，不包含 Guest 设备协议。
- `debug`：通过 KVM guest debug 和 ELF/DWARF 提供调试能力。
- `ai`：把有限调试动作暴露给模型，不接触 fd、mmap 或裸 ioctl。

## 4. 建议目录

```text
src/pyvmm/
├── __main__.py
├── cli.py
├── config.py
├── errors.py
├── events.py
├── machine.py
├── memory.py
├── kvm/
│   ├── abi.py
│   ├── constants.py
│   ├── system.py
│   ├── vm.py
│   ├── vcpu.py
│   └── exits.py
├── linux/
│   ├── bzimage.py
│   ├── bootparams.py
│   ├── e820.py
│   └── symbols.py
├── devices/
│   ├── base.py
│   ├── io_bus.py
│   ├── mmio_bus.py
│   ├── uart16550.py
│   ├── rtc.py
│   ├── i8042.py
│   └── virtio_net.py
├── backends/
│   └── tap.py
├── debug/
│   ├── engine.py
│   ├── breakpoint.py
│   ├── models.py
│   └── gdbserver.py
└── ai/
    ├── policy.py
    └── tools.py

firmware/
└── x86/
    ├── bios.S
    └── linker.ld
```

## 5. KVM 对象生命周期

资源必须按以下顺序创建：

```text
open /dev/kvm
  -> KVM_GET_API_VERSION
  -> KVM_CHECK_EXTENSION
  -> KVM_CREATE_VM
  -> allocate guest RAM
  -> KVM_SET_USER_MEMORY_REGION
  -> KVM_SET_TSS_ADDR
  -> KVM_CREATE_IRQCHIP
  -> KVM_CREATE_PIT2
  -> KVM_CREATE_VCPU
  -> KVM_GET_VCPU_MMAP_SIZE
  -> mmap struct kvm_run
  -> KVM_SET_CPUID2
  -> load kernel/initramfs
  -> initialize registers
  -> KVM_RUN loop
```

关闭顺序与创建顺序相反。资源类实现显式 `close()` 和 context manager；
不能依赖 `__del__` 释放 fd 或 mmap。

## 6. Guest 物理内存

MVP 使用单一连续 memslot。建议默认 256 MiB：

```text
0x0000_0000  low memory / interrupt structures
0x0001_0000  bzImage real-mode setup（setup 自行构造 boot_params）
0x0002_0000  kernel command line
0x0009_fc00  low-memory reserved boundary
0x0010_0000  compressed kernel payload
...          kernel runtime memory
RAM 高地址   initramfs，按页向下对齐
```

所有 guest 地址计算使用独立类型或命名约定：

- `gpa`：guest physical address；
- `gva`：guest virtual address；
- `hva`：host virtual address。

不得把 guest 地址直接当成 Python mmap 偏移。所有访问必须经过
`GuestMemory.read(gpa, size)` 或 `GuestMemory.write(gpa, data)`，并执行边界检查。

## 7. Linux 启动

loader 读取 bzImage setup header，至少验证：

- boot flag 为 `0xaa55`；
- header magic 为 `HdrS`；
- boot protocol 版本满足实现要求；
- setup、payload、initramfs 和命令行均未越界或重叠；
- initramfs 结束地址不超过 header 声明的限制。

启动布局沿用 kvmtool 的简化实模式入口：

```text
CS = 0x1000
IP = 0x0200
SS = 0x1000
SP = 0xfffc
RFLAGS.IF = 0
```

Linux real-mode setup 仍可能执行传统 BIOS interrupt。项目因此提供一组不会经历
reset、POST 或设备枚举的极小 BIOS 服务桩，只满足内核 setup 的探测需要，例如
`INT 10h` 基本文本服务和 `INT 15h/E820` 内存查询。服务桩通过保留 I/O 端口与
Python VMM 交换数据。它不是通用固件，不能加载 MBR 或启动其他操作系统。
loader 不直接把 E820 表写入 setup 镜像；现代内核的对应偏移可能已经包含 setup
代码。setup 通过 BIOS 桥查询内存后，在自己的 `boot_params` 中填写 E820 表。

建议默认命令行：

```text
console=ttyS0,115200 earlycon=uart8250,io,0x3f8,115200n8 \
nosmp noapic acpi=off pci=off rdinit=/init panic=-1
```

命令行是配置项，loader 不应在解析代码中硬编码它。

## 8. vCPU 运行循环

`KVM_RUN` 是阻塞操作，应在专用 vCPU 线程执行。运行循环只负责：

1. 进入 `KVM_RUN`；
2. 将退出原因转换成内部事件；
3. 将 I/O 退出交给总线；
4. 对不可恢复退出停止 VM；
5. 响应 pause、shutdown 和 debug 请求。

MVP 必须显式处理：

- `KVM_EXIT_IO`
- `KVM_EXIT_MMIO`
- `KVM_EXIT_DEBUG`
- `KVM_EXIT_HLT`
- `KVM_EXIT_SHUTDOWN`
- `KVM_EXIT_FAIL_ENTRY`
- `KVM_EXIT_INTERNAL_ERROR`

未知退出原因必须形成包含数值、寄存器摘要和 VM 状态的错误，不能静默重试。

主线程通过 `kvm_run.immediate_exit` 配合信号或线程唤醒机制中断
`KVM_RUN`。不得用轮询和固定 `sleep` 控制 VM。

## 9. 设备模型

端口设备实现统一协议：

```python
class PortDevice(Protocol):
    def io_in(self, port: int, size: int) -> int: ...
    def io_out(self, port: int, size: int, value: int) -> None: ...
```

`IoBus` 负责地址范围注册、重叠检测和访问分发。未注册端口读取默认返回
全 1，写入默认忽略并产生可限流的 debug 日志。

第一阶段设备：

- 8250 UART：至少支持 THR、RBR、IER、IIR、LCR、LSR 和 divisor latch；
- RTC/CMOS：只提供内核探测所需的稳定值；
- i8042：支持 reset 命令，其他访问返回安全默认值。
- minimal BIOS bridge：只处理 Linux setup 所需的固件请求。

PIC/IOAPIC/LAPIC 和 PIT 使用 KVM in-kernel 实现，不在 Python 重写。

## 10. BusyBox initramfs

initramfs 必须可重复构建，不在仓库提交来源不明的预编译二进制。
最小 `/init` 应：

1. 挂载 `/proc`；
2. 挂载 `/sys`；
3. 挂载 `/dev`；
4. 设置主机名；
5. 将控制终端连接到 `ttyS0`；
6. 启动交互式 `/bin/sh`。

MVP 根文件系统是内存文件系统，关机后修改不持久化。

## 11. 调试架构

调试器只能在 vCPU 已暂停或产生 debug exit 时同步读取一致状态。

第一阶段支持：

- `pause()` / `resume()`；
- `read_registers()`；
- `read_physical_memory()`；
- `single_step()`；
- x86 `INT3` 软件执行断点；
- x86 硬件执行断点；
- 从 `vmlinux` 查找符号地址。

GDB Remote Serial Protocol 是后续适配层，不应成为内部 Debug API。
AI 工具同样调用内部 Debug API，并通过 `policy.py` 限制写内存、写寄存器和继续执行等动作。

## 12. 错误与可观测性

内部异常按层次划分：

```text
PyVmmError
├── ConfigurationError
├── KvmError
│   ├── KvmCapabilityError
│   └── KvmIoctlError
├── ImageFormatError
├── GuestMemoryError
├── DeviceError
└── VmExitError
```

日志至少包含 VM 生命周期、KVM exit、设备异常、内核 panic 和调试停止原因。
正常串口内容写 stdout；VMM 日志写 stderr，二者不能混流。
