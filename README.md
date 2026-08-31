# pyvmm

`pyvmm` 是一个用于学习、运行和调试 Linux 内核的轻量级 Python VMM。
它直接使用 Linux `/dev/kvm`，不依赖 QEMU，也不模拟完整 PC。

> 项目处于早期开发阶段，仅面向学习、内核调试和受控实验，不应用于运行不可信
> Guest 或生产工作负载。

项目的第一个可交付目标是启动一个 x86_64 Linux 内核和 BusyBox
initramfs，并通过宿主终端进入串口 shell：

```text
Python VMM -> KVM -> Linux bzImage setup -> start_kernel -> /init -> BusyBox shell
```

## MVP 范围

- x86_64 主机和 guest
- 单 vCPU
- 128 MiB 至 3 GiB guest RAM
- 直接加载 Linux `bzImage`
- 加载 BusyBox `initramfs`
- 8250 串口输入输出
- KVM in-kernel irqchip 和 PIT
- 暂停、继续、寄存器及内存读取
- 单步、软件断点和硬件断点
- 内核 ELF 符号解析
- 可选的单队列 VirtIO-MMIO 网卡和 Linux TAP 后端
- 可选的 KVM VMX/SVM 嵌套虚拟化（L1 可运行 L2 Guest）

MVP 不执行完整 BIOS/UEFI/GRUB 启动链，但会提供 Linux real-mode setup
所需的极小 BIOS 服务桩。MVP 不包含 PCI、图形界面、SMP 和持久化磁盘；网络使用
VirtIO-MMIO，因此不依赖 PCI。

## 快速开始

要求 Linux x86_64、Python 3.11+，并且当前用户可读写 `/dev/kvm`：

```bash
test -r /dev/kvm && test -w /dev/kvm
```

开发环境先安装本项目：

```bash
python -m pip install -e .
```

```bash
python -m pyvmm run \
  --kernel ./artifacts/bzImage-6.18.40 \
  --initrd ./artifacts/initramfs-6.18.40.cpio \
  --vmlinux ./artifacts/vmlinux-6.18.40 \
  --memory 256M \
  --vm-exit-log ./vm-exits.log
```

`--vm-exit-log` 是可选参数。指定后，详细 KVM exit 日志写入该文件；未指定时
不生成 exit 日志，guest 串口 shell 仍独占终端输出。

成功启动后应进入：

```text
/ # uname -a
/ # dmesg
/ # cat /proc/cpuinfo
```

## 多个 Guest shell（无需 Guest 网络）

使用项目生成的新 initramfs 时，`--shell-port` 会把三个附加串口映射到仅监听
宿主回环地址的连续 TCP 端口：

```bash
PYTHONPATH=src python3 -m pyvmm run \
  --kernel artifacts/bzImage-6.18.40 \
  --initrd artifacts/initramfs-6.18.40.cpio \
  --shell-port 2323
```

主终端仍连接 `ttyS0`。另外三个宿主终端分别执行：

```bash
PYTHONPATH=src python3 -m pyvmm shell --port 2323  # ttyS1
PYTHONPATH=src python3 -m pyvmm shell --port 2324  # ttyS2
PYTHONPATH=src python3 -m pyvmm shell --port 2325  # ttyS3
```

连接命令会把宿主终端切换到 raw 模式，避免本地回显重复以及 BusyBox 光标位置查询
被当作普通输入。按 `Ctrl-]` 断开连接并恢复终端设置。

该功能不使用 TAP、Guest IP 或 telnetd。每个端口同一时间只接受一个客户端，断开后
可以重新连接。自定义 initramfs 需要自行在 `ttyS1`、`ttyS2`、`ttyS3` 上启动 shell
或 getty；`pyvmm build-initramfs` 生成的镜像已经包含该配置。

## 可选网络

网络后端连接一个由宿主机预先创建的 TAP。下面的最小示例使用静态地址；创建 TAP
和配置转发需要宿主机管理员权限：

```bash
sudo ip tuntap add dev tap0 mode tap user "$USER"
sudo ip addr add 192.168.100.1/24 dev tap0
sudo ip link set tap0 up
```

启动虚拟机时增加 `--tap`；MAC 地址可用 `--mac` 覆盖：

```bash
PYTHONPATH=src python3 -m pyvmm run \
  --kernel artifacts/bzImage-6.18.40 \
  --initrd artifacts/initramfs-6.18.40.cpio \
  --tap tap0 \
  --mac 52:54:00:12:34:56
```

进入 Guest 后配置链路并先验证宿主机 TAP 地址：

```sh
ip link set eth0 up
ip addr add 192.168.100.2/24 dev eth0
ping -c 3 192.168.100.1
```

若要访问互联网，还需在宿主机为 TAP 网段开启 IPv4 转发和 NAT，并在 Guest 添加
默认路由与 DNS。例如，将 `UPLINK` 替换为宿主机实际的外网接口：

```bash
UPLINK=eth0
sudo sysctl -w net.ipv4.ip_forward=1
sudo iptables -A FORWARD -i tap0 -o "$UPLINK" -j ACCEPT
sudo iptables -A FORWARD -i "$UPLINK" -o tap0 \
  -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
sudo iptables -t nat -A POSTROUTING -s 192.168.100.0/24 -o "$UPLINK" -j MASQUERADE
```

```sh
ip route add default via 192.168.100.1
printf 'nameserver 223.5.5.5\n' > /etc/resolv.conf
ping -c 3 1.1.1.1
ping -c 3 www.baidu.com
```

当前实现有意保持最小：单 RX/TX 队列、无 checksum/GSO offload、无内置 DHCP/DNS
或用户态 NAT。退出 VMM 不会删除 TAP，也不会撤销宿主机的转发规则。

## 可选嵌套虚拟化

先确认宿主 KVM 模块已开启 nested；`doctor` 会把可用接口报告为 `vmx` 或 `svm`：

```bash
PYTHONPATH=src python3 -m pyvmm doctor
```

随后使用项目中启用了内置 KVM 驱动的 Linux 内核，并增加 `--nested`：

```bash
PYTHONPATH=src python3 -m pyvmm run \
  --kernel artifacts/bzImage-6.18.40 \
  --initrd artifacts/initramfs-6.18.40.cpio \
  --nested
```

进入 L1 Guest 后，`test -c /dev/kvm` 应成功，`/proc/cpuinfo` 应包含 `vmx`（Intel）
或 `svm`（AMD）。要真正启动 L2，还需在 L1 的 initramfs 中放入一个 VMM（例如静态
编译的 kvmtool）；pyvmm 只负责提供 L0 KVM 能力和 L1 的 `/dev/kvm`。

项目可以生成一个自动启动 L2 的验收镜像。`--busybox` 和 `--vmm` 必须都是静态链接
的 x86-64 ELF；构建器会拒绝带 `PT_INTERP` 的动态可执行文件：

kvmtool 官方 Makefile 提供 `lkvm-static` 目标，可在安装静态 libc 和所需静态开发库后
构建：

```bash
make -j4 lkvm-static
file lkvm-static
```

```bash
PYTHONPATH=src python3 -m pyvmm build-nested-initramfs \
  --busybox /path/to/static-busybox \
  --vmm /path/to/lkvm-static \
  --vmm-kind kvmtool \
  --l2-kernel artifacts/bzImage-6.18.40 \
  --l2-memory 128 \
  --output artifacts/nested-kvmtool.cpio

PYTHONPATH=src python3 -m pyvmm run \
  --kernel artifacts/bzImage-6.18.40 \
  --initrd artifacts/nested-kvmtool.cpio \
  --memory 1G \
  --nested-test
```

要停留在 L2 的交互式 BusyBox shell，构建时增加 `--l2-shell`，运行时使用普通
`--nested`（不要使用会在看到验收标记后自动退出的 `--nested-test`）：

```bash
PYTHONPATH=src python3 -m pyvmm build-nested-initramfs \
  --busybox /path/to/static-busybox \
  --vmm /path/to/lkvm-static \
  --vmm-kind kvmtool \
  --l2-kernel artifacts/bzImage-6.18.40 \
  --l2-memory 128 \
  --l2-shell \
  --output artifacts/nested-kvmtool-shell.cpio

PYTHONPATH=src python3 -m pyvmm run \
  --kernel artifacts/bzImage-6.18.40 \
  --initrd artifacts/nested-kvmtool-shell.cpio \
  --memory 1G \
  --nested
```

出现 `PYVMM_NESTED_TEST: L2_SHELL_READY` 和 `/ #` 后即位于 L2。执行
`reboot -f` 可退出 L2；`Ctrl-]` 会退出整个 pyvmm。

cloud-hypervisor 使用相同流程，把 `--vmm-kind` 改为 `cloud-hypervisor`。验收镜像先在
L1 检查 `/dev/kvm` 和 VMX/SVM，再启动单 vCPU、无磁盘 L2。串口出现以下标记表示
L2 已经真正运行到用户态，而不只是 L1 看到了虚拟化 CPUID：

```text
PYVMM_NESTED_TEST: L1_STARTED
PYVMM_NESTED_TEST: STARTING_L2
PYVMM_NESTED_TEST: L2_BOOTED
```

`--nested-test` 隐含启用 `--nested`，默认等待 L2 标记 120 秒；可以使用
`--nested-test-timeout SECONDS` 调整。观察到 `L2_BOOTED` 后，pyvmm 自动停止 L1 并
以成功状态退出；超时、L1 提前退出或 VM 错误都会返回失败。
若用普通 `--nested` 手动运行，L2 正常关机后还会输出
`PYVMM_NESTED_TEST: L2_EXITED_CLEANLY`。

需要先进入稳定的 L1 控制终端再手动运行 kvmtool 时，在 `--append` 中使用
`rdinit=/manual-init`。该入口会挂载 proc/sys/devtmpfs，并通过 `setsid/cttyhack`
建立控制终端；不要直接使用 `rdinit=/bin/sh`。

附带的 L1 内核还内置了 TUN 和 vhost-net。它们不是上述无网络冒烟测试的必要条件，
但允许后续为 L2 VMM 配置 TAP 或 vhost 加速。

## 文档

- [总体架构](docs/architecture.md)
- [开发规划](docs/development-plan.md)
- [代码规范](docs/coding-standards.md)
- [测试策略](docs/testing.md)
- [迁移到另一台 Ubuntu 26.04](docs/migration-ubuntu-26.04.md)
- [L1 多终端与 L2 网络](docs/nested-network.md)
- [GitHub 发布清单](docs/publishing.md)
- [贡献指南](CONTRIBUTING.md)
- [安全策略](SECURITY.md)
- [ADR-0001：采用直接 Linux 启动](docs/adr/0001-direct-linux-boot.md)
- [ADR-0002：VirtIO-MMIO 与 TAP 网络](docs/adr/0002-virtio-mmio-network.md)
- [ADR-0003：KVM 嵌套虚拟化](docs/adr/0003-kvm-nested-virtualization.md)

## 当前状态

仓库已包含 Python 包骨架、KVM UAPI 与资源生命周期、guest 内存、bzImage
loader、boot params/E820、端口总线、UART/RTC/i8042、运行状态机、基础调试器、
ELF 符号解析、受限 AI 调试接口和 CLI。无需 KVM 的测试可运行：

```bash
PYTHONPATH=src python -m unittest discover -s tests -v
```

默认 guest 基线为 Linux 6.18.40。使用真实 guest 前先运行
`python -m pyvmm doctor`；启动测试需要 `/dev/kvm`、目标 bzImage 和 initramfs。

已有静态 BusyBox 时可以生成确定性的 initramfs：

```bash
python -m pyvmm build-initramfs \
  --busybox ./artifacts/busybox \
  --output ./artifacts/initramfs.cpio.gz
```

## 仓库与二进制产物

Git 仓库只保存源码、测试、文档和经过验证的内核配置。Linux 源码树、构建目录、
`bzImage`、`vmlinux` 和 initramfs 都是本地生成文件，不应直接提交。需要分发预编译
镜像时，请把它们连同 SHA-256 校验值放入版本化的 GitHub Release。详见
[`artifacts/README.md`](artifacts/README.md)。

发布前检查步骤见 [GitHub 发布清单](docs/publishing.md)。

## 许可证

Copyright (C) 2026 DreamingB0y。

本项目采用 [GNU General Public License v3.0](LICENSE) 许可证，仅限 GPLv3
（SPDX：`GPL-3.0-only`）。
