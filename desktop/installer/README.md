# EasyTier Orbit 0.11.5 轻量安装包（公开测试候选）

Windows x64 安装程序复用同版本便携 ZIP。使用当前用户权限，安装到 `%LOCALAPPDATA%\Programs\EasyTier Orbit`，创建开始菜单快捷方式和系统卸载入口。安装结束不会启动客户端、安装后台服务或连接服务器。

需要系统提供 WebView2 和 Visual C++ x64 运行库。交互式安装检测到运行库缺失时会询问是否打开微软的下载链接。静默安装 `/S` 不会打开链接，运行库需另行准备。候选安装包自带固定上游开发内核及 Wintun；可在设置中切换已核验的版本，旧 core 目录保留。

请先断开所有服务器并从托盘退出客户端再卸载。卸载保留用户设置、设备身份、导入的 `core`、用户目录中的内核版本库和其他个人文件。已安装时再次安装会返回 63，请先卸载。重新安装支持仅留有 `core` 的原目录。若留有其他文件，请先将原目录改名备份。重装到同一路径后，首次启动前请确认此前选用的内核仍然可信。

### 构建与校验

在仓库根目录执行 `./desktop/scripts/build.ps1` 和 `./desktop/tests/package.ps1 -ArchiveOnly` 后，以 Python 3.11+、PowerShell 7、7-Zip 和 [NSIS 3.11 原版 ZIP](https://github.com/tauri-apps/binary-releases/releases/download/nsis-3.11/nsis-3.11.zip) 进行打包。构建脚本在解压前校验固定的 NSIS SHA-256。两份 NSIS 声明与十七个便携文件逐个校验，发布目录为 `desktop/release/0.11.5/publish/`。

```powershell
python -IB desktop/installer/lite.py --nsis .\nsis-3.11.zip
./desktop/tests/lite.ps1 -NsisZip .\nsis-3.11.zip
```

此流程独立于旧版 `build.py` 和 `-Installer` 本地测试目标。

## EasyTier Orbit 0.8.0 本地 Windows 安装包（历史记录）

两种 x64 安装包均使用原版 EasyTier 2.7.2、Packet.dll、Wintun 与应用私有的 VC 运行库。安装过程无需联网，均需管理员权限。请先在独立 Windows 虚拟机中验收。这一批本地构建未签名，尚未完成上游材料与再分发条件复核，请勿直接上传。

构建前运行 `python -IB release/materials/collect.py --v080`，生成这一版的独立第三方材料。安装器从 `release/materials/0.8.0` 读取清单及其校验值。旧版材料继续保留。

| 安装包 | WebView2 |
| --- | --- |
| `EasyTier-Orbit-0.8.0-Setup-x64.exe` | 自带应用私有运行库，适合没有可用运行库的 Windows |
| `EasyTier-Orbit-0.8.0-Lite-Setup-x64.exe` | 复用已安装的机器级 x64 WebView2。检查 32 位 HKLM EdgeUpdate 的 pv 以及版本目录中的 64 位程序。版本低于 110、只有用户级安装、路径异常或缺失均会停止，提示改用完整版 |

轻量版不下载或安装全局运行库。预检只确认注册与可执行文件，实际渲染仍需在有对应运行库的电脑上测试。两种包均安装到 64 位 Program Files 下的 EasyTier Orbit，这一版不支持同版本互换。

## 从 0.7.3 升级

1. 先结束游戏，在客户端的设置或托盘退出桌面界面。可以保留服务模式，升级会短暂停止正在运行的服务。新安装默认不开启服务。
2. 运行新安装包。可使用 `/S` 静默安装。从应用内确认更新时使用 `/ORBITUPDATE`，安装器最多等待桌面退出 15 秒。该参数不免除管理员权限或升级校验。
3. 升级后检查系统应用列表显示 0.8.0、客户端可打开、原服务器及设备身份仍在。原本已停止的服务不会被自动启动。原本正在运行的服务应自动恢复，游戏会话可能需重新连接。

仅接受此工作区已验收的 0.7.3 安装版。其安装包 SHA-256 为 `932aafe66c381c59824f7b8b2197294f04ea9c4219223d9265bdb9ca92ffdfcd`。历史负载清单 `upgrade-0.7.3.sha256` 来自和该归档逐文件比对过的 933 个文件。安装器校验固定的安装位置、目录权限、注册项、旧程序和库，并核对现有服务的启动路径、类型和账户。不会执行旧卸载器。服务的受保护配置、用户设置与 Windows 凭据保持原位。私有工作目录只用于临时数据。

先在受保护的同级目录中展开并校验新文件，再暂停原服务，保留原目录，切换新目录。等待原本启用且运行的服务确认已应用完整配置后才提交版本信息。此确认不代表房间已连通。切换、服务确认或注册失败时尝试恢复旧目录和原运行状态。**断电、服务卡死、外部程序锁定文件和磁盘故障不能保证自动恢复**。升级过程可能已由新服务写入系统自愈策略，文件回滚不会回退该策略。若保留了 `.0.7.3.previous`，请先核查是否含有用户数据或仍需要恢复的旧版文件，勿直接清空。检测到以前的备份或暂存目录时安装器会停止。

卸载前先退出界面。使用系统的卸载入口或 `Uninstall.exe /S`，自动化测试需等待卸载子进程结束。卸载会校验文件、移除本程序服务并断开连接，保留个人配置和设备身份，不递归清空未知文件。

## 构建与复核

本地依赖为 NSIS 3.11、7-Zip、MSVC 14.44、Windows SDK 10.0.26100.0、Python 3.11+ 和已有前端、Rust 构建缓存。在工作区根目录执行。第一条命令生成安装版主程序及完整版。若已有同次编译的安装版主程序，可跳过第一步，直接运行打包器。

```powershell
./desktop/scripts/build.ps1 -Installer -Python (Get-Command python.exe).Source
python -IB desktop/installer/build.py --lite
python -IB desktop/installer/build.py --check
python -IB desktop/installer/build.py --lite --check
python -IB desktop/installer/test_build.py
```

构建输出到 `desktop/release/0.8.0/local-only/`，保留独立的 `.sha256`，拒绝覆盖同名文件。校验时重新检查输入和归档，主程序重新编译前请保留原输入。可单独运行 `build.py --compiler-check` 和 `build.py --compiler-check --lite` 检查编译与归档流程，样品随即删除。以上检查均不启动客户端或安装器。单测中的源码结构检查不能替代虚拟机升级、故障注入及回滚实测。

## 故障定位

| 退出码 | 检查项目 |
| --- | --- |
| 10–13 | 固定路径、残留记录、暂存目录和目录权限 |
| 14–17 | 参数、目录结构、重解析点、卸载文件 |
| 18–20 | 哈希、负载一致性或目录发布 |
| 21–22 | 文件被占用或无法删除 |
| 60–66 | 架构、并发、辅助程序、错版或降级、快捷方式、解包与注册 |
| 67–69 | 桌面占用、卸载记录或服务移除 |
| 70 | 未检测到可用的机器级 WebView2，请改用完整版 |
| 71–74 | 已有备份、旧注册项异常、旧版文件不匹配、服务归属或状态异常 |
| 75–78 | 停服、目录切换、服务重新启动与确认、写入注册信息 |
| 79 | 自动回滚未完成。请保留旧目录和备份，核对服务路径、版本及占用情况 |
