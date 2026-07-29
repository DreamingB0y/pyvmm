# ADR-0002：使用 VirtIO-MMIO 与 TAP 提供最小网络

- 状态：已接受
- 日期：2026-07-28

## 背景

pyvmm 的最小 x86 机器关闭 ACPI 和 PCI。为 Guest 增加网络时，如果选择 VirtIO-PCI，
必须先实现 PCI 配置空间、BAR、IRQ 路由和设备枚举，这会显著扩大首个网络版本的范围。
现有 KVM 运行循环已经能识别 MMIO exit，Linux 也提供由内核命令行实例化
VirtIO-MMIO 平台设备的机制。

## 决策

首个网络版本采用：

- 一个现代 VirtIO 1.0 MMIO net 设备；
- 固定 GPA `0xd0000000`、大小 `0x200`、传统 PIC IRQ 5；
- 一个 RX 队列和一个 TX 队列，使用 split virtqueue；
- 只协商 `VIRTIO_F_VERSION_1` 和 `VIRTIO_NET_F_MAC`；
- Linux TAP 作为二层帧后端，TAP 的地址、转发和 NAT 由宿主机管理员配置；
- VMM 自动在 Guest 命令行附加
  `virtio_mmio.device=512@0xd0000000:5`。

配套 Guest 内核内建 `CONFIG_VIRTIO_NET`、`CONFIG_VIRTIO_MMIO` 和
`CONFIG_VIRTIO_MMIO_CMDLINE_DEVICES`。

## 结果

该方案无需 PCI，能够以较少代码打通真实以太网收发，并保留 Linux 原生网络栈。
代价是当前网络设备地址和 IRQ 固定，TAP 设置需要宿主机权限，而且暂不支持多队列、
offload、内置 DHCP 或无特权用户态网络。未来如引入通用 PCI 总线，可增加
VirtIO-PCI 传输而复用 virtqueue 与 net 数据面。
