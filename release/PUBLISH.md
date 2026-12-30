# GitHub 发布与审批

使用 [dev/0.11 的构建工作流](https://github.com/allexxex/EasyTier-Orbit/blob/dev/0.11/.github/workflows/build.yml) 发布。普通推送和 PR 只做测试、构建。版本标签使用独立任务复核附件，等待人工批准后签名并发布。整个流程无需在聊天、命令行或仓库文件中填写发布私钥。

## 发布一个版本

1. 核对客户端、主控、安装器、第三方清单和版本号。准备 release/v版本.md、release/title 和 release/channel。通道默认 preview，stable 只用于已确认的稳定版本。构建材料按 release/materials/collect.py 的说明生成。
2. 推送开发分支，通过检查后从同一提交推送 v0.11.x 标签。确保 Actions 中的工作流来自该开发提交。已经发布的标签和文件保持不变。
3. 在 [Actions](https://github.com/allexxex/EasyTier-Orbit/actions) 选中标签运行。核对提交、通道、测试结果、附件散列及签名步骤。确认无误后点击 **Review deployments**，选择 **orbit-release**，点击 **Approve and deploy**。不认识的提交或签名代码改动请拒绝。
4. 签名任务读取受限环境中的 ORBIT_RELEASE_KEY，仅通过标准输入交给 Node.js 签名程序。三个清单均为 Ed25519 签名，分别绑定产品、版本、通道、归档名、长度及 SHA-256。Windows 自动更新使用与 Lite 内容一致的便携 ZIP。安装器自身没有 Authenticode 证书。
5. 发布任务没有签名密钥。它先创建草稿，核对 GitHub 返回的全部文件哈希，再公开 Release，最后更新 main 的下载入口和两个 Raw 脚本。若仅发布任务中断，可以重新运行失败任务。发现同名附件内容不符时会停止，不覆盖旧文件。

## 附件和密钥

公开附件共 10 个。包含 Windows 安装版、便携版、Linux 主控和中继归档、三份更新清单、对应内核源码、第三方许可和 SHA256SUMS。独立脚本、Xshell 包及命令助手留在构建产物，不放入 Release。

orbit-release 环境只允许 v0.11.* 标签，要求仓库所有者批准并禁止管理员跳过审批。允许同一账号提交和审批，方便单人维护。多人协作时应使用独立审核人。审批前须核对标签对应的工作流及签名程序，获批的工作流能够使用密钥。私钥备份应离线保管。不要将密钥改为普通仓库变量或写入日志。

Linux 和 Windows 的原版 EasyTier 内核使用官方来源、兼容版本范围及 SHA-256 校验。Orbit 的发布签名不对上游未来发行版作背书。
