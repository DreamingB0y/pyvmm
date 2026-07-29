# 代码规范

## 1. 基线

- Python 3.11+。
- 源文件使用 UTF-8、LF 和四空格缩进。
- 公共代码必须有类型标注。
- 格式化和 lint 统一使用 Ruff；类型检查使用 mypy 或 pyright，具体工具在项目骨架阶段固定。
- 测试使用 pytest。
- 生产代码不得使用 `assert` 验证 guest 输入、镜像格式或运行时状态。

## 2. 模块边界

- `kvm` 不导入 `linux`、`devices`、`debug` 或 `ai`。
- `devices` 不直接调用 ioctl，只返回设备状态或 IRQ 请求。
- `linux` 不持有 VM fd 或 vCPU fd。
- `debug` 通过 `Machine`/`Vcpu` 的公开方法访问状态。
- `ai` 不导入 `ctypes`、`fcntl`、`mmap` 或 subprocess。
- CLI 只负责参数解析、依赖装配和用户输出，不包含启动算法。

循环依赖视为设计错误，不使用延迟 import 掩盖。

## 3. 命名

- 类名：`PascalCase`；
- 函数、变量和模块：`snake_case`；
- 常量：`UPPER_SNAKE_CASE`；
- KVM UAPI 名称保留内核原名，例如 `KVM_RUN`；
- 地址变量必须包含地址空间，例如 `kernel_gpa`、`rip_gva`；
- fd 变量标明所有者，例如 `vm_fd`、`vcpu_fd`；
- 布尔值以 `is_`、`has_`、`can_` 或 `should_` 开头。

避免 `data`、`info`、`obj`、`handler` 等无上下文名称。

## 4. KVM ABI 代码

ABI 层规则最严格：

- `ctypes.Structure` 字段顺序、类型、alignment 必须与宿主 UAPI 一致；
- 每个关键结构都测试 `ctypes.sizeof` 和字段 offset；
- ioctl number 由清晰的 `_IO`、`_IOR`、`_IOW`、`_IOWR` helper 计算；
- 不在业务模块复制 ioctl 数值；
- 所有 ioctl 错误保留 `errno`、操作名和 fd 类型；
- variable-length struct 必须集中封装，不能让调用者手工计算 buffer；
- mmap 的长度必须来自 `KVM_GET_VCPU_MMAP_SIZE`。

示例接口：

```python
class KvmSystem:
    @classmethod
    def open(cls, path: str = "/dev/kvm") -> "KvmSystem": ...

    def check_extension(self, capability: int) -> int: ...
    def create_vm(self) -> "KvmVm": ...
    def close(self) -> None: ...
```

对象创建后即保持有效状态；部分初始化失败时必须释放此前已创建的资源。

## 5. 整数和二进制数据

- 使用 `int.from_bytes(..., "little")` 和 `int.to_bytes(..., "little")` 明确字节序；
- 二进制格式优先用小而明确的 parser，不使用魔法切片散布在代码中；
- 地址加法、对齐、区间包含和重叠检查放在公共 helper；
- 所有来自镜像的长度、地址和计数在使用前检查溢出与边界；
- 日志中的地址使用固定十六进制格式，例如 `0x0000000000100000`。

## 6. 状态与并发

VM 状态使用显式枚举：

```text
CREATED -> READY -> RUNNING <-> PAUSED -> STOPPED
                              \-> FAILED
```

- 只有 vCPU 线程调用 `KVM_RUN`；
- 状态迁移集中在 `Machine`，设备不得修改 VM 状态；
- 跨线程命令使用队列或明确同步原语；
- 锁内不执行 ioctl、文件 I/O 或用户回调；
- 每次 debug stop 都生成不可变的 `StopEvent`；
- 不使用 daemon thread 掩盖资源清理问题。

## 7. 异常和日志

- 只捕获能够处理或补充上下文的异常；
- 禁止裸 `except:` 和无记录的 `except Exception`；
- 用户错误不打印 traceback，`--debug` 模式除外；
- 不把正常 KVM exit 当成异常；
- 不在库代码调用 `sys.exit()`；
- 串口字节流写 stdout，诊断日志写 stderr；
- 高频 I/O 日志必须可关闭或限流。

## 8. 公共 API 与文档

公共类和非显然算法使用 docstring，说明：

- 前置条件；
- 所有权和生命周期；
- guest/host 地址空间；
- 是否要求 vCPU 暂停；
- 可能抛出的异常。

注释解释“为什么”，不逐句翻译代码。引用 KVM ABI 或 Linux boot protocol 时附对应文档章节或 UAPI 名称。

## 9. 安全边界

- kernel、initramfs 和 vmlinux 路径必须是普通文件；
- 不根据 guest 输出执行宿主命令；
- guest 提供的端口、长度和地址一律不可信；
- AI 调试操作使用 allowlist；
- AI 默认只能读取状态；
- 写内存、写寄存器、删除断点和继续执行均记录审计事件；
- 不向 guest 自动共享宿主目录。

## 10. 提交质量

每个变更至少满足：

```text
format -> lint -> typecheck -> unit tests
```

改变 ABI、内存布局、启动寄存器或设备寄存器语义时，必须同时添加或更新测试。改变架构边界或 MVP 范围时，必须新增 ADR。
