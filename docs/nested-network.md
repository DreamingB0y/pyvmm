# L1 多终端与 L2 网络

本文记录在 Linux 6.18.40、kvmtool 和单 vCPU L1 上完成过的人工验收流程。
网络采用两层 TAP 和 L1 NAT。kvmtool 的用户态网络模式在该配置下可能阻塞 L1，
因此不作为推荐路径。

## 前提

- 宿主机 `/dev/kvm` 可由当前用户访问，并已开启硬件嵌套虚拟化；
- 宿主 TAP `pyvmm-test0` 已启用，地址为 `192.168.254.1/24`；
- 已生成 `artifacts/bzImage-6.18.40` 和
  `artifacts/nested-kvmtool-network.cpio`。

## 启动 L1

```bash
PYTHONPATH=src python3 -m pyvmm run \
  --kernel artifacts/bzImage-6.18.40 \
  --initrd artifacts/nested-kvmtool-network.cpio \
  --memory 1G \
  --tap pyvmm-test0 \
  --nested \
  --append 'console=ttyS0,115200 earlycon=uart8250,io,0x3f8,115200n8 nosmp noapic acpi=off rdinit=/manual-init panic=-1'
```

在 L1 中配置网络、伪终端、额外管理 shell 和 NAT：

```sh
ip link set lo up
ip link set eth0 up
ip addr add 192.168.254.2/24 dev eth0
ip route add default via 192.168.254.1

/bin/busybox mkdir -p /dev/pts /run
mount -t devpts devpts /dev/pts
/bin/busybox telnetd -F -b 192.168.254.2:2323 -l /bin/sh &

echo 1 > /proc/sys/net/ipv4/ip_forward
/usr/sbin/iptables-legacy -t nat -A POSTROUTING \
  -s 192.168.33.0/24 -o eth0 -j MASQUERADE
```

`telnetd` 没有身份认证，只应绑定到隔离的 TAP 地址。不要监听公网接口。

## 进入第二和第三个 L1 shell

分别在两个宿主终端执行：

```bash
/usr/bin/busybox telnet 192.168.254.2 2323
```

额外 shell 用于在 L2 占用串口期间管理 L1。应从原始 pyvmm 串口启动 L2，
不要从 telnet PTY 启动 kvmtool。

## 启动并配置 L2

在原始 L1 串口执行：

```sh
/opt/nested/vmm run \
  --cpus 1 \
  --mem 128 \
  --console serial \
  --network mode=tap,host_ip=192.168.33.1,guest_ip=192.168.33.15,script=none \
  --kernel /opt/nested/l2-bzImage \
  --initrd /opt/nested/l2-initramfs.cpio \
  --params 'console=ttyS0 rdinit=/init panic=-1'
```

进入 L2 后：

```sh
ip link set lo up
ip link set eth0 up
ip addr add 192.168.33.15/24 dev eth0
ip route add default via 192.168.33.1
printf 'nameserver 1.1.1.1\n' > /etc/resolv.conf

ping -c 2 192.168.33.1
ping -c 2 1.1.1.1
nslookup example.com
```

## 退出

- L2 中执行 `reboot -f`，返回原始 L1 串口；
- 额外 L1 shell 中执行 `exit`；
- 原始 pyvmm 终端按 `Ctrl-]` 退出 L1。
