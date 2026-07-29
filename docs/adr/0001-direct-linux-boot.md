# ADR-0001：采用直接 Linux 启动

- 状态：已接受
- 日期：2026-07-25

## 背景

项目目标是实现一个 Python/KVM VMM，用于启动 Linux、进入 BusyBox shell，
并支持内核源码调试。候选启动方式包括：

1. 模拟传统 PC，从 BIOS/UEFI 经 GRUB 启动；
2. 类似 kvmtool，直接加载 Linux bzImage；
3. 直接跳到解压后的内核入口。

完整固件路径需要较多芯片组、磁盘、PCI 和固件接口。直接跳到内核入口则绕过了 Linux setup，增加 loader 对内核内部实现的耦合。

## 决策

MVP 采用 kvmtool 风格的直接 bzImage 启动：

- VMM 解析 bzImage setup header；
- 将 setup、payload、命令行和 initramfs 放入 guest RAM；
- 从 Linux real-mode setup 入口执行；
- 不执行完整 BIOS、UEFI 或 GRUB 启动链；
- 只注入 Linux real-mode setup 必需的 BIOS 服务桩；
- 使用 initramfs 提供 BusyBox 用户空间。

## 原因

- 保留 Linux 自己的 setup、模式切换和解压路径；
- 设备模型显著小于完整 PC；
- Linux 6.18.40 支持所需 x86 boot protocol，并可由当前工具链直接构建；
- 启动链中的内核代码仍可调试；
- 第一版不需要磁盘或文件系统设备；
- 与后续 GDB 和 AI 调试目标无冲突。

## 后果

正面影响：

- 更快得到可交互 Linux；
- VMM 核心保持清晰；
- 可将测试集中在 KVM ABI、loader、UART 和调试器。

负面影响：

- 不能启动只包含 GRUB/系统分区的普通磁盘镜像；
- 不能调试 BIOS、UEFI 或 GRUB；
- minimal BIOS 服务桩不是通用 PC 固件；
- kernel、initramfs 和 command line 由 VMM 提供；
- 根文件系统默认不持久化。

## 重新评估条件

出现以下需求之一时创建新 ADR：

- 必须启动标准发行版磁盘镜像；
- 必须调试固件或 Bootloader；
- 必须支持 UEFI Secure Boot；
- 必须把启动设备选择交给 guest 固件。
