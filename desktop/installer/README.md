# EasyTier Orbit Windows 安装包

Windows x64 安装程序复用同版本便携 ZIP。使用当前用户权限，安装到 `%LOCALAPPDATA%\Programs\EasyTier Orbit`，创建开始菜单快捷方式和系统卸载入口。安装结束不会启动客户端、安装后台服务或连接服务器。

自 v0.11.10 起，Windows 仅提供一种 `Setup-x64.exe`，内置 EasyTier、Wintun 和微软签名的 WebView2 Evergreen x64 离线安装程序。便携 ZIP 和应用内更新不含运行库。

[微软说明](https://learn.microsoft.com/zh-cn/microsoft-edge/webview2/concepts/distribution)指出，Windows 11 自带 WebView2，大多数 Windows 10 设备也已安装。精简、长期离线或受组织策略限制的系统可能缺少它。Windows 版本不能保证已装 [VC++ 运行库](https://learn.microsoft.com/zh-cn/cpp/windows/latest-supported-vc-redist)。Debian 主控和中继均不需要这两项。

安装器先检查 x64 的 `VCRUNTIME140.dll` 和 `VCRUNTIME140_1.dll`。缺少时可选择打开微软页面，安装 [Visual C++ v14 x64](https://aka.ms/vc14/vc_redist.x64.exe) 后点「重试」。安装包不含 VC++，不会自动下载安装它。静默安装不打开浏览器。若系统缺少 WebView2，安装器会从临时目录执行内置程序，再检查安装结果。卸载 Orbit 时保留共享运行库。

### 修复、升级与保留数据

先断开所有服务器，从系统托盘退出客户端。在原 Windows 用户下直接运行安装器。无需提前卸载。

| 安装包版本 | 处理方式 |
| --- | --- |
| 相同 | 修复缺失或损坏的程序文件、卸载程序和缺失的开始菜单快捷方式 |
| 更高 | 升级客户端，备份上一版随包内核供故障恢复使用 |
| 更低 | 停止安装，提示可用的最低版本，保留现有文件和注册信息 |

安装器按三段数字比较版本，取应用程序文件版本、显示版本、卸载器版本和该用户历史最高版本中的最大值。应用内更新可能只提高显示版本和程序文件版本。旧版安装器未写入卸载器版本时，仍可通过显示版本识别。应用损坏或丢失时，可按有效的安装记录修复。

修复和升级只替换安装包清单中的文件，保留服务器列表、设备身份、用户设置、开机启动选项、`core` 目录、用户内核库及其他个人文件。安装和卸载会先暂存原程序文件，若文件被占用则尝试恢复原文件。若无法完整恢复，请保留提示中的 `.installing` 目录及其中的 `previous` 备份。切勿删除用户目录或清空凭据管理器。

卸载会移除程序、快捷方式及本程序的开机启动项，保留用户数据和 `HKCU\Software\EasyTierOrbit\Installer` 的 `HighestVersion`。原目录还会保留空的 `.orbit-preserved` 标记目录，使旧版安装器也能识别为非空目录。重装时请使用支持修复的安装包。若仍在使用旧版卸载器，请直接覆盖安装一次以启用跨卸载保护。旧版卸载器不会补写历史版本。版本保护限当前用户的 Windows 安装版，不能约束手动解压的便携版或独立的 EasyTier 内核选择。

静默安装使用 `/S`。成功返回 0。常见退出码如下。

| 退出码 | 处理 |
| --- | --- |
| 61 | 已有安装、卸载或更新在进行，请等其完成 |
| 62 / 63 | 安装路径、快捷方式或注册信息异常，或存在未处理的临时目录，请先备份并检查 |
| 64 | 写入失败，已撤销本次更改，请检查磁盘空间和文件占用 |
| 67 | 请从托盘退出客户端，并确认文件可写 |
| 68 | 已阻止降级，请改用同版或更高版本 |
| 69 | 无法识别版本记录，请先核实安装信息 |
| 70 | 未能完整恢复，请保留临时备份目录 |
| 71 | 缺少 VC++ v14 x64，请安装后重试 |
| 72 | WebView2 安装未完成，请检查空间及安装策略，或从微软安装 WebView2 Evergreen x64 |

### 构建与校验

在仓库根目录执行 `./desktop/scripts/build.ps1` 和 `./desktop/tests/package.ps1 -ArchiveOnly` 后，以 Python 3.11+、PowerShell 7、7-Zip 和 [NSIS 3.11 原版 ZIP](https://github.com/tauri-apps/binary-releases/releases/download/nsis-3.11/nsis-3.11.zip) 进行打包。构建脚本在解压前校验固定的 NSIS SHA-256。两份 NSIS 声明与十七个便携文件逐个校验，发布目录为 `desktop/release/<版本号>/publish/`。

```powershell
$runtimes = ./desktop/installer/fetch-runtimes.ps1 -Destination (Join-Path $env:TEMP 'orbit-webview2')
python -IB desktop/installer/lite.py --nsis .\nsis-3.11.zip --runtimes "$runtimes"
./desktop/tests/lite.ps1 -NsisZip .\nsis-3.11.zip
python -IB desktop/tests/lite-reinstall.py --nsis .\nsis-3.11.zip
```

重装测试会把安装位置、开始菜单、互斥量和所有注册表写入重定向到临时测试环境，使用两个带版本信息的模拟客户端和模拟 WebView2 安装器，不会安装系统运行库。此流程独立于旧版 `build.py` 和 `-Installer` 本地测试目标。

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
