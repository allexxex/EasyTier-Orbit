# 准备 GitHub Release

以下流程适用于 v0.11.x 的签名候选包。构建请使用 [dev/0.11](https://github.com/allexxex/EasyTier-Orbit/tree/dev/0.11) 或对应的发布源码。

仓库的 `scripts/` 提供主控和中继安装入口。GitHub Release 只放下载包、更新清单和许可材料。完整的离线安装脚本、Xshell 工具包及其校验清单继续由 `deploy/pack.py` 和 Actions 生成，单独保留。

## 整理候选目录

使用 Node.js 24。在可信的本地候选目录准备同一版本的全部附件、签名完成的 `hub-update.json` 和覆盖候选文件的 `SHA256SUMS`。清单每行依次写小写 SHA-256、两个空格和文件名，不包含清单本身。生成仓库脚本时还要把这一版的独立中继离线安装器 `install-relay.sh` 放入候选目录并列入清单。

先建空的复核目录，例如 `../review`。在仓库根目录执行以下命令，两个输出子目录必须尚不存在。

```sh
node release/prepare-public.mjs ../candidate ../review/public --scripts
```

工具离线核验候选清单中的所有文件、更新清单的 Ed25519 签名、通道、部署格式 2、数据库版本 3、Linux 归档大小及哈希、包内版本和内置内核对应源码。它不读取私钥，不上传文件。签名覆盖 Linux 主控包，Windows 包和中继脚本仍需核对可信构建记录。

- `../review/public/` 只含 Windows Lite 安装版、便携 ZIP、Linux 主控归档、`hub-update.json`、内核对应源码、`THIRD-PARTY-NOTICES.zip` 和重算的 `SHA256SUMS`，共 7 个附件。
- `../review/scripts/` 包含更新了版本、文件大小、SHA-256 的主控引导脚本和经过校验的独立中继安装器。不带 `--scripts` 时只生成公开附件。
- 任一步失败都应停止发布。排除错误后换一个全新的输出目录。工具不会覆盖旧文件或修改 `deploy/dist/`。

## 发布前后复核

1. 先确认 Windows 验包、前后端测试、升级签名测试和 Linux 安装包校验通过。仅将 `public/` 下的 7 个文件上传到对应版本草稿。不要上传整个候选目录、`scripts/`、Xshell 包或离线校验清单。
2. 使用工具输出的 `v0.11.x` 标签并保持签名通道一致。`preview` 对应预发布，`stable` 对应正式版。勿改名或替换已签名的 Linux 归档。逐个核对 GitHub 返回的文件大小和 SHA-256，确认无多余附件，再公开版本。
3. 确认公开归档可下载后，再将复核过的两个脚本同步到 README 引用的仓库分支的 `scripts/`，保持 LF 换行。用 Debian 13 验证主控脚本的 `--verify-only` 和中继安装器的 `--help`，确认 Raw 链接、版本号和文件内容一致。
4. 旧版下载地址和校验清单可能仍被使用。清理历史附件前，确认旧链接的影响并做好备份。清理后同步更新发布说明和 `SHA256SUMS`，从公开下载地址重新核对。
