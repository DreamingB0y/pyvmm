# GitHub 发布清单

## 首次公开前

1. 确认仓库根目录的 GPLv3 `LICENSE` 和版权信息正确；
2. 确认 `pyproject.toml` 中的 GitHub URL 和许可证元数据正确；
3. 检查 README、贡献指南和安全报告方式；
4. 确认没有提交生成文件、内存转储、日志、凭据或私钥；
5. 运行完整的本地单元测试，以及适用的 KVM/Guest 人工验收。

推荐检查命令：

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
git status --short --ignored
git add .
git diff --cached --stat
git diff --cached --name-only
```

提交前应确认暂存区不包含以下内容：

- `build/`、`linux-*/` 或 Linux 源码压缩包；
- `bzImage`、`vmlinux`、initramfs 或 VM 日志；
- `l1_ssh_key`、`*.pem`、`*.key` 或其他凭据；
- 包含用户名和本机路径的临时启动命令。

## 创建仓库并推送

在 GitHub 网页创建一个空仓库，不要让网页额外生成 README、`.gitignore` 或许可证。
然后在本地执行，其中 `OWNER` 替换为 GitHub 用户名或组织名：

```bash
git init
git add .
git commit -m "Initial public release"
git branch -M main
git remote add origin git@github.com:OWNER/pyvmm.git
git push -u origin main
```

如果当前目录已经是 Git 仓库，跳过 `git init`。如果已有 `origin`，先用
`git remote -v` 检查，不要重复添加。

## 发布预编译镜像

大型 Guest 镜像不进入 Git 历史。需要分发时，为版本创建 GitHub Release，并上传：

- `bzImage-6.18.40`；
- 必要的 initramfs；
- `linux-6.18.40.config`；
- 一份 `SHA256SUMS`。

生成校验文件示例：

```bash
cd artifacts
sha256sum bzImage-6.18.40 *.cpio > SHA256SUMS
```

只上传用户确实需要的 initramfs，不要上传测试私钥。发布基于 Linux 的二进制时，
还应清楚标注上游内核版本、源码获取地址和构建配置。
