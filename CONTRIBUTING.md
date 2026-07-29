# 贡献指南

## 开始之前

先阅读：

1. [总体架构](docs/architecture.md)
2. [开发规划](docs/development-plan.md)
3. [代码规范](docs/coding-standards.md)
4. [测试策略](docs/testing.md)

实现应服务于当前里程碑。非 MVP 功能先通过 issue 或 ADR 明确动机和边界。

## 开发流程

1. 选择一个边界清楚的变更。
2. 先添加能够描述预期行为的测试。
3. 实现最小改动。
4. 运行格式化、lint、类型检查和测试。
5. 更新受影响的架构、规划或 ADR 文档。

建议提交保持单一目的。不要在实现设备或 loader 功能时顺带进行无关的大规模重构。

## 变更要求

提交说明应包含：

- 修改了什么；
- 为什么需要修改；
- 如何验证；
- 是否需要 `/dev/kvm`；
- 是否改变 guest 可见行为、内存布局或 ABI。

下列变更必须添加测试：

- ioctl 或 ctypes 结构；
- guest 内存布局；
- bzImage 解析；
- vCPU 初始寄存器；
- KVM exit 处理；
- 设备寄存器；
- VM 状态迁移；
- 调试停止及恢复。

## 架构决策记录

以下变更需要在 `docs/adr/` 新增 ADR：

- 引入 BIOS、UEFI 或 Bootloader；
- 引入 PCI、块设备、网络或 SMP；
- 改变直接 bzImage 启动方式；
- 改变 KVM ABI 绑定技术；
- 开放新的 AI 写操作；
- 引入影响多个层次的重要依赖。

ADR 文件名使用四位序号和简短主题，例如：

```text
docs/adr/0002-add-virtio-block.md
```

## KVM 测试环境

运行 KVM 集成测试前确认：

```bash
test -r /dev/kvm && test -w /dev/kvm
```

测试不得要求 root；如普通用户无法访问 `/dev/kvm`，应修复宿主权限配置，而不是在测试代码中调用 `sudo`。

## 完成定义

一个变更只有在以下条件均满足时才算完成：

- 行为符合当前架构和里程碑；
- 测试覆盖成功路径和关键失败路径；
- 资源在成功和异常路径都能释放；
- 错误信息足以定位问题；
- 文档与实现保持一致；
- 未扩大 guest 对宿主的访问权限。
