# 开发规划

## 原则

- 每个里程碑都必须独立可运行、可测试、可演示。
- 先验证 KVM 和启动链，再增加设备和调试能力。
- 不因未来功能提前加入 PCI、网络、异步框架或插件系统。
- 没有自动化验收条件的阶段不视为完成。

## M0：项目骨架与 KVM 探测

交付内容：

- Python 包、CLI 和基础异常体系；
- KVM ioctl 常量及核心结构；
- `/dev/kvm` 打开和 API version 检查；
- 所需 capability 检查；
- 单元测试和静态检查配置。

验收条件：

```bash
python -m pyvmm doctor
```

输出 KVM API 版本、主机架构和必要 capability；缺少 `/dev/kvm` 时给出明确诊断。

## M1：执行最小 guest

交付内容：

- guest RAM 和 memslot；
- VM/vCPU 生命周期；
- `kvm_run` mmap；
- 最小 CPUID 设置；
- exit dispatcher。

验收条件：一段 guest 机器码成功执行，并以 `KVM_EXIT_HLT` 退出；寄存器结果与预期一致。

## M2：进入 Linux setup

交付内容：

- bzImage header parser；
- setup、payload、命令行和 initramfs 布局器；
- 实模式寄存器及 segment 初始化；
- boot params 修改和 E820 信息准备；
- Linux real-mode setup 所需的最小 BIOS 服务桩。

验收条件：证明 vCPU 进入 bzImage setup，并能经最小 BIOS 调用到达解压器入口。
损坏或不兼容镜像必须在运行前被拒绝。

## M3：串口内核日志

交付内容：

- I/O bus；
- 最小 8250 UART；
- KVM irqchip 和 PIT；
- 串口输出与 VMM 日志分流。

验收条件：宿主终端稳定看到从 early printk 到 `start_kernel` 之后的内核日志。

## M4：BusyBox shell

交付内容：

- 可重复的 BusyBox 静态构建配置；
- initramfs builder；
- `/init`；
- UART 输入；
- 终端 raw mode 和退出恢复。

验收条件：以下命令均能执行并返回合理结果：

```text
uname -a
cat /proc/cpuinfo
cat /proc/meminfo
dmesg
mount
ps
```

退出 VMM 后宿主终端属性必须恢复。

## M5：基础内核调试

交付内容：

- pause/resume 状态机；
- 通用寄存器、特殊寄存器读取；
- guest physical memory 读取；
- KVM single-step；
- x86 hardware breakpoint；
- `vmlinux` 符号解析。

验收条件：在 `start_kernel` 设置断点，命中后显示 RIP、寄存器、符号名和源码位置，然后可以单步并继续执行。

## M6：GDB 与 AI 接口

交付内容：

- GDB Remote Serial Protocol 最小服务；
- 类型化 AI tool registry；
- 只读动作默认开放，状态修改动作经过 policy；
- 完整调试操作审计日志。

验收条件：GDB 能连接、读寄存器、读内存、设断点、继续和单步；AI 不具备任意 shell 或任意 ioctl 权限。

## M7：可选持久化存储

该阶段不属于 MVP。开始前必须创建 ADR，在以下方案中选择：

- 最小 PCI + VirtIO Block；
- 简单 ATA PIO；
- 只提供 host/guest 文件共享。

选择标准包括 Linux 6.18.40 驱动支持、实现规模、调试价值和攻击面。

## 版本策略

- Python：3.11 或更高版本；
- 首要 guest：Linux 6.18.40；
- 兼容性 guest：后续按需要选择其他可由当前工具链构建的内核；
- BusyBox：固定版本和配置，静态链接；
- KVM ABI：运行时检查 API version 和 capability，不按宿主内核版本猜测。

Linux 6.18.40 使用当前受支持工具链构建；内核配置和构建产物应可复现并纳入集成测试。
