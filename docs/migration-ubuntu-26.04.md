# 迁移到另一台 Ubuntu 26.04

本文适用于以下场景：

- 当前 Ubuntu 与目标 Ubuntu 不能通过 SSH、局域网或共享目录互通；
- 目标 Ubuntu 可以访问互联网；
- 目标主机为 x86_64，并提供 `/dev/kvm`；
- Linux 6.18.40 在目标主机重新下载和编译；
- 不再使用 Linux 2.6.39。

迁移策略是只携带 pyvmm 源码、测试、文档以及经过验证的 Linux 6.18.40
配置。`build/`、解压后的内核源码、`vmlinux`、`bzImage` 和 initramfs 都在
目标机重建。这样可以避免迁移数 GiB 的可再生产物。

## 1. 当前机器：制作最小迁移包

进入项目目录：

```bash
cd /path/to/pyvmm
```

确认内核配置存在：

```bash
test -f artifacts/linux-6.18.40.config
```

制作迁移包：

```bash
tar -cJf /tmp/pyvmm-ubuntu26-migration.tar.xz \
  README.md \
  CONTRIBUTING.md \
  SECURITY.md \
  .gitignore \
  .gitattributes \
  .github \
  pyproject.toml \
  src \
  tests \
  docs \
  artifacts/README.md \
  artifacts/linux-6.18.40.config
```

生成校验文件：

```bash
sha256sum /tmp/pyvmm-ubuntu26-migration.tar.xz \
  > /tmp/pyvmm-ubuntu26-migration.tar.xz.sha256
```

将下面两个文件复制到 U 盘、移动硬盘或其他可带到目标机器的介质：

```text
/tmp/pyvmm-ubuntu26-migration.tar.xz
/tmp/pyvmm-ubuntu26-migration.tar.xz.sha256
```

迁移包不包含以下内容：

- `build/`；
- `linux-6.18.40/`；
- `linux-6.18.40.tar.xz`；
- `artifacts/bzImage-6.18.40`；
- `artifacts/vmlinux-6.18.40`；
- `artifacts/initramfs-6.18.40.cpio`；
- 所有 Linux 2.6.39 文件。

## 2. 目标机器：导入项目

假设移动介质挂载在 `/media/$USER/TRANSFER`。先把迁移文件复制到用户目录，
再执行校验：

```bash
mkdir -p ~/transfer
cp /media/$USER/TRANSFER/pyvmm-ubuntu26-migration.tar.xz* ~/transfer/
cd ~/transfer
sha256sum -c pyvmm-ubuntu26-migration.tar.xz.sha256
```

校验结果必须显示 `OK`。然后解压项目：

```bash
mkdir -p ~/pyvmm
tar -xJf ~/transfer/pyvmm-ubuntu26-migration.tar.xz -C ~/pyvmm
cd ~/pyvmm
```

如果移动介质挂载路径不同，应将上面的路径替换为实际路径。

## 3. 安装编译及运行依赖

```bash
sudo apt update
sudo apt install -y \
  build-essential \
  bc \
  bison \
  flex \
  libelf-dev \
  libssl-dev \
  xz-utils \
  cpio \
  busybox-static \
  python3 \
  python3-venv \
  curl \
  ca-certificates
```

可选工具：

```bash
sudo apt install -y libncurses-dev dwarves
```

`libncurses-dev` 只在使用 `menuconfig` 时需要。`dwarves` 提供 `pahole`，只有
启用 BTF 调试信息时才需要。pyvmm 没有第三方 Python 运行依赖，要求 Python
3.11 或更高版本。

## 4. 下载并校验 Linux 6.18.40

从 kernel.org 下载指定版本：

```bash
cd ~/pyvmm
curl -fL --retry 3 \
  -o linux-6.18.40.tar.xz \
  https://cdn.kernel.org/pub/linux/kernel/v6.x/linux-6.18.40.tar.xz
```

当前已验证压缩包的 SHA-256 为：

```text
3712fc1ec839e4daac981176c8518912e8f452650aaedfe4381da4419613a431
```

执行校验：

```bash
printf '%s  %s\n' \
  3712fc1ec839e4daac981176c8518912e8f452650aaedfe4381da4419613a431 \
  linux-6.18.40.tar.xz | sha256sum -c -
```

只有结果显示 `linux-6.18.40.tar.xz: OK` 时才继续。若 kernel.org 上的文件与
该摘要不一致，不要直接使用，应先确认下载地址、版本和文件完整性。

## 5. 编译 Linux 6.18.40

解压源码并准备独立构建目录：

```bash
cd ~/pyvmm
tar -xf linux-6.18.40.tar.xz
mkdir -p build/linux-6.18.40 artifacts
cp artifacts/linux-6.18.40.config build/linux-6.18.40/.config
```

让配置适配目标机上的编译器和内核构建工具。对于相同内核版本，正常情况下不会
改变 pyvmm 所需的关键配置：

```bash
make -C linux-6.18.40 \
  O="$PWD/build/linux-6.18.40" \
  olddefconfig
```

编译内核镜像和带符号的 ELF：

```bash
make -C linux-6.18.40 \
  O="$PWD/build/linux-6.18.40" \
  -j"$(nproc)" \
  bzImage vmlinux
```

整理产物：

```bash
install -m 0644 \
  build/linux-6.18.40/arch/x86/boot/bzImage \
  artifacts/bzImage-6.18.40

install -m 0755 \
  build/linux-6.18.40/vmlinux \
  artifacts/vmlinux-6.18.40

cp build/linux-6.18.40/.config artifacts/linux-6.18.40.config
```

需要保留的关键内核配置包括：

```text
CONFIG_BLK_DEV_INITRD=y
CONFIG_RD_GZIP=y
CONFIG_KVM_GUEST=y
CONFIG_DEVTMPFS=y
CONFIG_SERIAL_8250_CONSOLE=y
# CONFIG_SMP is not set
# CONFIG_ACPI is not set
CONFIG_PCI=y
CONFIG_PCI_MSI=y
CONFIG_VIRTIO_NET=y
CONFIG_VIRTIO_PCI=y
CONFIG_VIRTIO_MMIO=y
CONFIG_VIRTIO_MMIO_CMDLINE_DEVICES=y
```

可以这样快速检查：

```bash
grep -E 'CONFIG_(BLK_DEV_INITRD|RD_GZIP|KVM_GUEST|DEVTMPFS|SERIAL_8250_CONSOLE|SMP|ACPI|PCI|PCI_MSI|VIRTIO_NET|VIRTIO_PCI|VIRTIO_MMIO)' \
  artifacts/linux-6.18.40.config
```

## 6. 生成 BusyBox initramfs

确认 BusyBox 是适合放入 guest 的静态程序：

```bash
file /usr/bin/busybox
```

输出中应包含 `statically linked`。然后生成 initramfs：

```bash
cd ~/pyvmm
PYTHONPATH=src python3 -m pyvmm build-initramfs \
  --busybox /usr/bin/busybox \
  --output artifacts/initramfs-6.18.40.cpio
```

## 7. 检查 KVM

目标机器需要支持硬件虚拟化。先检查设备：

```bash
ls -l /dev/kvm
```

如果设备存在，但当前用户没有访问权限，将用户加入 `kvm` 组：

```bash
sudo usermod -aG kvm "$USER"
```

执行后注销并重新登录，再运行：

```bash
cd ~/pyvmm
PYTHONPATH=src python3 -m pyvmm doctor
```

如果 `/dev/kvm` 不存在：

1. 在 BIOS/UEFI 中启用 Intel VT-x 或 AMD-V；
2. 如果目标 Ubuntu 自身是虚拟机，为它启用 nested virtualization；
3. 检查 `kvm_intel` 或 `kvm_amd` 模块是否成功加载。

## 8. 验证迁移结果

运行不依赖 KVM 的测试：

```bash
cd ~/pyvmm
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

当前基线应通过 43 个测试。

启动 Linux 6.18.40：

```bash
PYTHONPATH=src python3 -m pyvmm run \
  --kernel artifacts/bzImage-6.18.40 \
  --initrd artifacts/initramfs-6.18.40.cpio \
  --vmlinux artifacts/vmlinux-6.18.40 \
  --memory 256M
```

成功启动应看到：

```text
PYVMM_TEST: INIT_STARTED
PYVMM_TEST: SHELL_READY

BusyBox ...
~ #
```

按 `Ctrl-]` 退出客户机。

内核可能报告调试配置导致的 W+X mapping 警告；只要后续出现上述 initramfs
标记和 BusyBox shell，该警告不代表迁移或启动失败。

## 9. 最小迁移清单

必须通过移动介质携带：

- `src/`；
- `tests/`；
- `docs/`；
- `pyproject.toml`；
- `README.md`；
- `CONTRIBUTING.md`；
- `SECURITY.md`；
- `.gitignore`、`.gitattributes` 和 `.github/`；
- `artifacts/linux-6.18.40.config`。

由目标机联网获取或重新生成：

- Linux 6.18.40 源码；
- Ubuntu 编译依赖；
- BusyBox 静态二进制；
- `bzImage-6.18.40`；
- `vmlinux-6.18.40`；
- `initramfs-6.18.40.cpio`。

不迁移：

- `build/`；
- 解压后的内核源码目录；
- 所有 Linux 2.6.39 源码、配置和产物；
- `/dev/kvm`，因为它必须由目标主机提供。
