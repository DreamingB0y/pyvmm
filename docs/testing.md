# 测试策略

## 1. 测试层次

测试分为四层：

1. 纯单元测试：不需要 `/dev/kvm`。
2. ABI 测试：检查 ctypes 布局和 ioctl 编码。
3. KVM 集成测试：需要可访问的 `/dev/kvm`。
4. Guest 启动测试：需要 kernel、initramfs 和 KVM。

默认测试命令不得因为宿主没有 KVM 而失败；相关测试应带明确 marker 并跳过。

## 2. 单元测试

必须覆盖：

- bzImage header 的合法、截断、错误 magic 和越界输入；
- 对齐、范围、重叠和地址转换；
- initramfs 放置算法；
- I/O bus 注册冲突和访问宽度；
- UART 寄存器、DLAB、LSR 和收发队列；
- VM 状态机的所有合法及非法迁移；
- exit reason 到内部事件的映射；
- ELF 符号查找。

二进制 parser 应使用构造的最小 fixture，不依赖大型真实内核文件。

## 3. ABI 测试

ABI 测试将 Python 声明与当前宿主的 `<linux/kvm.h>` 对照。至少验证：

- `struct kvm_userspace_memory_region`；
- `struct kvm_regs`；
- `struct kvm_sregs`；
- `struct kvm_run` 中使用到的公共字段；
- `struct kvm_guest_debug`；
- 核心 ioctl number。

如需小型 C helper，它只能输出 `sizeof`、`offsetof` 和常量，不承担运行时 VMM 功能。

## 4. KVM 集成测试

使用 marker：

```python
@pytest.mark.requires_kvm
```

基础场景：

- API version 必须为 12；
- 创建并关闭 VM/vCPU 不泄漏 fd；
- guest 执行 `HLT`；
- guest 执行端口 `OUT` 并得到正确 exit payload；
- pause 能及时中断 `KVM_RUN`；
- single-step 产生 debug exit；
- 多次运行测试后终端和信号处理器恢复。

## 5. Guest 启动测试

启动测试通过串口输出中的机器可识别标记判断阶段，不依赖不稳定的时间延迟：

```text
PYVMM_TEST: EARLY_BOOT
PYVMM_TEST: INIT_STARTED
PYVMM_TEST: SHELL_READY
PYVMM_TEST: COMMAND_OK
```

测试 harness 必须设置总超时并在失败时保存：

- 完整串口日志；
- 最后一次 KVM exit；
- vCPU 寄存器；
- kernel command line；
- kernel、initramfs 文件摘要。

不得用无限等待或固定长时间 `sleep` 代替事件匹配。

## 6. 调试功能测试

- 在已知 guest 汇编地址命中硬件断点；
- 软件断点命中后 RIP 指向原指令，继续时原指令只执行一次且断点被重新插入；
- 单步后 RIP 只前进预期指令长度；
- 暂停状态读取寄存器结果稳定；
- `start_kernel` 符号解析结果与 `nm` 对照；
- 无符号或 stripped vmlinux 返回明确错误；
- debug stop 与串口线程并发时不死锁。

## 7. CI 分组

建议 CI 分成：

```text
quick:       format + lint + typecheck + unit
abi:         UAPI layout validation
kvm:         minimal guest integration
boot:        Linux + BusyBox end-to-end
```

`quick` 应在每次提交运行；`boot` 可使用具备 nested virtualization 或裸机 KVM runner 的独立环境。

## 嵌套虚拟化验收

嵌套虚拟化不能只用 CPUID 或 `/dev/kvm` 存在性作为通过条件。使用
`build-nested-initramfs` 打包静态 kvmtool 或 cloud-hypervisor、L2 bzImage 和由
构建器生成的 L2 initramfs。L1 自动执行 VMM，测试端必须依次观察到：

```text
PYVMM_NESTED_TEST: L1_STARTED
PYVMM_NESTED_TEST: STARTING_L2
PYVMM_NESTED_TEST: L2_BOOTED
```

其中 `L2_BOOTED` 由 L2 的 PID 1 输出，因此它同时证明了 L1 成功打开 `/dev/kvm`、
创建 VM/vCPU、执行 `KVM_RUN`、进入 L2 内核并运行 L2 用户态。任何
`PYVMM_NESTED_TEST: FAIL_*` 标记均视为失败并保留 L1 rescue shell。

需要人工检查 L2 时，给 `build-nested-initramfs` 增加 `--l2-shell`。L2 的 PID 1 会
建立 `ttyS0` 控制终端并输出 `PYVMM_NESTED_TEST: L2_SHELL_READY`，随后进入 BusyBox
shell。该模式应配合普通 `run --nested` 使用，而不是会在 `L2_BOOTED` 出现后停止
虚拟机的 `run --nested-test`。

## 8. 性能与可靠性基线

MVP 不追求吞吐性能，但应记录：

- 创建 VM 到第一条串口日志的时间；
- 创建 VM 到 BusyBox shell 的时间；
- 空闲 guest 的宿主 CPU 使用率；
- 连续启动 100 次的成功率；
- shutdown 后 fd、线程和终端资源是否全部恢复。

性能回归不应以牺牲正确性和可调试性为代价。
