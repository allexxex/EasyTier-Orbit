# GitHub 发布与审批

使用 [dev/0.11 的构建工作流](https://github.com/allexxex/EasyTier-Orbit/blob/dev/0.11/.github/workflows/build.yml) 发布。普通推送和 PR 只做测试、构建。版本标签使用独立任务复核附件，等待人工批准后签名并发布。整个流程无需在聊天、命令行或仓库文件中填写发布私钥。

## 跟踪 EasyTier 官方稳定版

[Track EasyTier releases](https://github.com/allexxex/EasyTier-Orbit/actions/workflows/easytier.yml) 在 `main` 每小时第 11、31、51 分钟计划执行，读取 `dev/0.11` 和 EasyTier 官方仓库最近 100 条发行记录。起点为 2.7.2。只处理新的正式版本，跳过 Nightly、预发布、草稿和已处理版本。一次只准备一个候选版，等待审批期间不会重复创建。GitHub 可能延迟或丢弃定时任务。每次都按版本号补查，网络暂时不可用时自动重试。检查和构建共用并发限制，重复扫描不会覆盖标签。长时间没有仓库活动时，请在 Actions 确认工作流仍启用。

1. 在独立、无外网的 Linux 容器里运行官方内核和 CLI，测试凭据签发、加入与撤销。2.8 及更高系列只做基础检查，需先人工适配。Windows 包须通过文件和驱动检查，内核必须能脱离 Packet.dll 运行。内核源码按官方标签实际指向的提交获取，校验版本、许可证和散列。依赖清单变化时须先单独更新第三方材料。
2. 对兼容的 2.7.x 版本，机器人从开发分支创建新提交及下一个可用的 `v0.11.x` 标签，显式启动 [Build and pre-release](https://github.com/allexxex/EasyTier-Orbit/actions/workflows/build.yml)。构建和测试在隔离的任务中进行，发布通道固定为公开测试版。标签在审批前可见，开发分支、下载入口和 Release 此时保持原样。
3. 审核标签对应的完整改动、构建结果、内核版本、附件校验值及签名代码。点击 **Review deployments → orbit-release → Approve and deploy** 后再次核对上游提交和附件元数据，随后签名、发布并更新首页。发布成功后仅在开发分支未变化时快进到已发布提交。若开发分支有新提交，请先手动合入已发布版本，避免下次自动发版停在已有标签上。

### 暂停、验证与恢复

- 在 Actions 的跟踪工作流点击 **Run workflow** 并保留 `check_only` 勾选，会用当前 Linux 基线做集成测试并模拟生成候选提交，不推标签、不发布。取消勾选会实际检查新版本并可创建候选标签。在仓库 Actions Variables 中设置 `ORBIT_TRACKING_PAUSED=true` 可暂停跟踪，不影响正在等待的审批。
- 检查失败或跨系列的相同输入保留 7 天检查记录，避免每次扫描重复尝试。修复后可手动检查。若标签创建成功而调度中断，向已有标签重新调度 `build.yml`。构建失败可重试失败任务。拒绝或失败且从未生成 Release 的自动标签保留原编号，后续新内核使用新编号。不会自动重发被拒绝的同一内核。
- Windows 压缩包内部沿用旧客户端要求的源码文件路径。对应的公开源码附件使用真实提交短号，文件内容完全相同。Linux 原版内核及 Windows 的独立内核更新仍按各自设置从官方源检查。Orbit 发布审批只控制 Orbit 发布。

## 手动准备一个版本

1. 核对客户端、主控、安装器、第三方清单和版本号。准备 release/v版本.md、release/title 和 release/channel。通道默认 preview，stable 只用于已确认的稳定版本。构建材料按 release/materials/collect.py 的说明生成。
2. 推送开发分支，通过检查后从同一提交推送 v0.11.x 标签。确保 Actions 中的工作流来自该开发提交。已经发布的标签和文件保持不变。
3. 在 [Actions](https://github.com/allexxex/EasyTier-Orbit/actions) 选中标签运行。核对提交、通道、测试结果、附件散列及签名步骤。确认无误后点击 **Review deployments**，选择 **orbit-release**，点击 **Approve and deploy**。不认识的提交或签名代码改动请拒绝。
4. 签名任务读取受限环境中的 ORBIT_RELEASE_KEY，仅通过标准输入交给 Node.js 签名程序。三个清单均为 Ed25519 签名，分别绑定产品、版本、通道、归档名、长度及 SHA-256。Windows 自动更新使用便携 ZIP，不下载运行库或安装程序。安装器自身没有 Authenticode 证书。
5. 发布任务没有签名密钥。它先创建草稿，核对 GitHub 返回的全部文件哈希，再公开 Release，最后更新 main 的下载入口和两个 Raw 脚本。若仅发布任务中断，可以重新运行失败任务。发现同名附件内容不符时会停止，不覆盖旧文件。

## 附件和密钥

从 v0.11.10 起只发布一种 Windows x64 安装器，文件名以 `-Setup-x64.exe` 结尾。它仅在系统缺少 WebView2 时运行内置的 [Evergreen 独立安装程序](https://learn.microsoft.com/zh-cn/microsoft-edge/webview2/concepts/distribution)。构建时按 `desktop/installer/runtimes.json` 核对微软下载地址、大小、SHA-256、版本、微软签名和时间戳，再逐项校验成品。更新固定版本时从[微软官方下载页](https://developer.microsoft.com/microsoft-edge/webview2/#download)重新核对这些值。VC++ x64 由用户从[微软](https://learn.microsoft.com/zh-cn/cpp/windows/latest-supported-vc-redist)安装。缺失时提示并允许重试。请勿将 VC++ 安装程序或 DLL 放入发布目录。

公开附件共 10 个。包含 Windows 安装版、便携版、Linux 主控和中继归档、三份更新清单、对应内核源码、第三方许可和 SHA256SUMS。独立脚本、Xshell 包及命令助手留在构建产物，不放入 Release。

orbit-release 环境只允许 v0.11.* 标签，要求仓库所有者批准并禁止管理员跳过审批。允许同一账号提交和审批，方便单人维护。多人协作时应使用独立审核人。审批前须核对标签对应的工作流及签名程序，获批的工作流能够使用密钥。私钥备份应离线保管。不要将密钥改为普通仓库变量或写入日志。

Linux 和 Windows 的原版 EasyTier 内核使用官方来源、兼容版本范围及 SHA-256 校验。Orbit 的发布签名不对上游未来发行版作背书。
