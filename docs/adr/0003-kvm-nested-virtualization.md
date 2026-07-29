# ADR-0003：通过 KVM CPUID 透传实现嵌套虚拟化

## 状态

已接受。

## 背景

pyvmm 的 Guest 需要作为 L1 hypervisor，通过 `/dev/kvm` 创建并运行 L2 Guest。
在 Python 用户态模拟 VMX/SVM 指令会重复 Linux KVM 已有的大量实现，并且难以正确处理
VMCS/VMCB、EPT/NPT、中断虚拟化和异常注入。

## 决策

新增显式 `--nested` 开关。启用后，pyvmm 从 `KVM_GET_SUPPORTED_CPUID` 获取宿主 KVM
可安全暴露的 CPUID，要求其中包含 VMX 或 SVM，再通过 `KVM_SET_CPUID2` 交给 L1 vCPU。
未启用时清除 VMX/SVM 主特征位，防止 Guest 意外依赖嵌套虚拟化。

附带的 Linux 内核把 `CONFIG_KVM`、`CONFIG_KVM_INTEL` 和 `CONFIG_KVM_AMD` 编译进
内核，使 L1 的 devtmpfs 自动创建 `/dev/kvm`。L2 的机器模型仍由 L1 中运行的 VMM
提供，不由 pyvmm 的 L0 设备模型提供。

## 后果

- L0 必须是开启 nested 参数的 Linux KVM；Intel 使用 `kvm_intel nested=1`，AMD 使用
  `kvm_amd nested=1`。
- `--nested` 在宿主不支持时启动失败并给出明确诊断，而不是只伪造 CPUID 标志。
- 该功能不承诺 L2 的迁移、嵌套性能或所有 VMX/SVM 可选扩展。
- 自定义 L1 内核也必须内置或加载对应 KVM 驱动。
- 项目提供确定性的 nested initramfs 验收路径；只有 L2 PID 1 输出成功标记才算通过。
- 为容纳 L1 VMM 和 L2 内存，L1 RAM 上限提高到 3 GiB，KVM 实模式 TSS 保留区移动到
  `0xfffbd000`，避免与连续 RAM memslot 冲突。
