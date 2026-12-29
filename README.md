# EasyTier Orbit

[![Build and pre-release](https://github.com/allexxex/EasyTier-Orbit/actions/workflows/build.yml/badge.svg)](https://github.com/allexxex/EasyTier-Orbit/actions/workflows/build.yml)
[![Windows x64](https://img.shields.io/badge/Windows-x64-2463eb)](https://github.com/allexxex/EasyTier-Orbit/releases)

EasyTier Orbit 是一个独立开发的虚拟局域网客户端和房间管理服务。客户端调用原版 [EasyTier](https://github.com/EasyTier/EasyTier) 内核。管理员可以按房间分配成员、虚拟地址和访问权限，玩家只需连接服务器、完成报到，再加入房间。

**[下载 Windows 预发布版](https://github.com/allexxex/EasyTier-Orbit/releases/tag/v0.9.0) · [0.9 客户端使用说明](https://github.com/allexxex/EasyTier-Orbit/blob/v0.9.0/desktop/README.md) · [服务端部署](deploy/README.md) · [反馈问题](https://github.com/allexxex/EasyTier-Orbit/issues)**

## 0.11.6 面板更新控制（公开测试候选版）

服务器所有者可从 Web 和客户端设置检查、立即更新或启停自动更新。首次手动升级以安装受限本机控制服务。详见 [0.11.6 版本说明](release/v0.11.6.md)。开发交接见 [开发交接文档](docs/DEVELOPMENT-HANDOFF.md)。

## 0.11.5 主控与 Web 自动更新（公开测试候选版）

主控与 Web 面板签名自动更新、独立管理员凭证及 Windows 内置内核。详见 [0.11.5 版本说明](release/v0.11.5.md)。

## 0.11.4 管理员独立密码候选版

客户端与主控同步升级，每个已授权设备使用独立管理员密码，初次登录强制改密，可安全记住密码。旧管理员由服务器所有者重新生成初始密码。详情见 [0.11.4 版本说明](release/v0.11.4.md)。

## 0.11.3 Windows 公开测试候选版

客户端内置 EasyTier Nightly（2.7.2，提交 `2a1d058`）及 Wintun，首次启动无需访问 GitHub。可单独开启兼容稳定内核自动更新；签名镜像需要发行方预配置。服务端/中继继续使用 0.11.2。候选版尚未公开发布。

## 0.11.2 开发版 · IP 直连与虚拟网卡修复

已有 0.11.0 双端口管理端可以继续使用。无需域名，在新版客户端填写 IP 和设备外部端口，首次连接核对管理机终端提供的 SHA-256 指纹即可。管理入口单独配置。详见[客户端操作](desktop/README.md#ip-直连)和[版本说明](release/v0.11.2.md)。

[安装管理端与独立中继](deploy/INSTALL.zh-CN.md) · [Windows 与 Xshell 快速开始](deploy/START.zh-CN.txt)

在 Debian 13 x86_64 上执行 `bash /root/install-orbit.sh`，只需选择两个本机监听端口。打开 Web 面板后再配置设备入口、证书、中继和密码。每个新节点单独运行 `bash /root/install-relay.sh`，通过面板生成的配置文件或 10 分钟单次码加入。已有原版私人网络可以保留原服务和端口。

## 客户端内核管理

本分支的内核管理和 IP 直连尚未发布，0.9.0 预发布版不包含这些功能。

本地构建后，打开「设置 → EasyTier 内核 → 版本管理」即可检查官方版本、导入可信的自定义内核或切回旧版。自动检查默认关闭，开启后提示更新；另行启用自动应用才会在断开全部服务器时切换到新稳定版。切换前请断开所有服务器。新内核校验或启动失败时，Orbit 会尝试恢复可用的旧版。详见[内核管理与回退条件](desktop/README.md#内核版本管理)和[0.10.0 发布说明草稿](release/v0.10.0.md)。

## 0.9.0 最新预发布版

首次使用请从 [v0.9.0 发布页](https://github.com/allexxex/EasyTier-Orbit/releases/tag/v0.9.0) 下载 `EasyTier-Orbit-0.9.0-Lite-Setup-x64.exe` 和 `SHA256SUMS`，核对文件后安装。轻量版按当前用户安装，可从开始菜单启动和系统应用列表卸载。也可以下载便携 ZIP。两版均未签名，使用系统 WebView2 和 Visual C++ x64 运行库，不提供后台服务或自动更新。安装前请从托盘退出旧客户端。

便携客户端可以按需下载并校验原版 EasyTier 2.7.2，也可以导入本地文件夹。新增邀请链接、成员连接路径、链路 RTT 趋势、只读自检和多服务器托盘菜单。仅管理服务器可以跳过内核导入。详见 [0.9 使用说明](https://github.com/allexxex/EasyTier-Orbit/blob/v0.9.0/desktop/README.md)。

配套后端和管理端新增中继观测、维护模式，以及由管理员明确开启的仅凭房间号加入。已有房间沿用原先的中继和加入策略。使用邀请落地页需同时更新设备接入端和 Orbit Edge。旧后端缺少连接信息时，桌面端会显示路径未知。

以下下载步骤适用于已发布的 [v0.8.0](https://github.com/allexxex/EasyTier-Orbit/releases/tag/v0.8.0)，该版本仍使用脚本或手动复制导入内核。

## 0.8.0 旧版使用说明

1. 在 Releases 页面下载同一版本的 `EasyTier-Orbit-0.8.0-win-x64.zip` 和 `SHA256SUMS`。先核对校验值，再完整解压。Windows 需要 WebView2 和 Visual C++ x64 运行库。
2. 仅管理服务器时，直接打开 `easytier-orbit.exe` 并添加管理地址。要加入虚拟局域网，请先按 [0.8 内核导入说明](https://github.com/allexxex/EasyTier-Orbit/blob/v0.8.0/desktop/README.md)导入原版 EasyTier 2.7.2 Windows x86_64 文件。
3. 向管理员取得 Orbit 设备接入地址。首次使用不预填服务器。服务器可以要求报到密码，报到成功后才显示用房间号加入的入口。
4. 在 0.8 中输入房间号和房间密码，或等待管理员分配。看到虚拟 IP 后即可测试连接。不同服务器的报到和管理身份分别保存。

```powershell
Get-FileHash .\EasyTier-Orbit-0.8.0-win-x64.zip -Algorithm SHA256
Get-Content .\SHA256SUMS
```

## 客户端与服务端

| 组件 | 用途 |
| --- | --- |
| [Windows 客户端](desktop/) | 同时管理多台服务器、切换房间、查看成员、网络诊断、访问原生管理入口 |
| [Web 管理端](web/) | 管理设备、房间、成员、访问规则和中继设置 |
| [Go 后端](backend/) | 提供独立的设备接入和管理 API，处理报到、房间成员关系和配置下发 |
| [Linux 全新安装与配置](deploy/INSTALL.zh-CN.md) | 服务端 0.11.6，管理与中继独立安装。支持原版内核自动获取与离线安装、单机或多中继、旧服务共存 |

设备接入地址、管理地址与中继地址各有用途。Orbit 需要配套后端，不能将原版配置链接或中继地址直接当作设备接入地址。新部署请先用独立测试环境，并选择与现有局域网不重叠的虚拟网段。

## 构建

GitHub Actions 在 Windows x64 上构建便携 ZIP 和[轻量安装包](desktop/installer/README.md)，生成 SHA-256 清单，在 Linux 上构建 Web 和 Go 后端、执行测试。普通提交和拉取请求只做检查，匹配桌面版本的版本标签通过检查后才生成预发布。见[工作流](.github/workflows/build.yml)。

本地构建使用 Node.js 24、pnpm 12.28.0、Rust stable MSVC x64、Windows 构建工具和 PowerShell 7。以下命令从仓库根目录运行。

```powershell
pnpm --dir desktop install --frozen-lockfile
cargo fetch --manifest-path desktop/src-tauri/Cargo.toml --locked
./desktop/scripts/build.ps1
./desktop/tests/package.ps1 -ArchiveOnly
pnpm --dir desktop run test
cargo test --locked --offline --release --manifest-path desktop/src-tauri/Cargo.toml
python -IB desktop/tests/ip-tls.py --release
```

IP 直连测试使用 PowerShell 7 临时生成测试证书，在回环上检查首次确认、换证拦截、过期拒绝和配置通道。可追加 `--gateway <构建后的 Orbit.exe 路径> --core <官方 easytier-core.exe 路径>` 测试原版内核握手。测试只允许固定校验值的 2.6.4 和 2.7.2，禁用 TUN、打洞和外部 STUN。

更新依赖后，用 `python -IB release/materials/collect.py --desktop` 在当前客户端版本目录生成第三方清单，追加 `--check` 可离线核对。

如已在本地解压官方内核，可额外执行 `./desktop/tests/core-window.ps1 -Runtime 'D:\Downloads\easytier-windows-x86_64'`。此测试将专用测试程序复制到临时目录，使用独立 WebView2 配置和预先指定的文件夹，验证生产前端、文件校验和导入。它不启动 EasyTier，不访问用户的服务器或凭据。

服务端需要 Go 1.26。先构建 Web，再编译带静态资源的 Go 程序。

```sh
pnpm --dir web install --frozen-lockfile
pnpm --dir web run build
cd backend
go test -mod=readonly ./...
go build -mod=readonly ./cmd/...
cd ..
python3 -IB -m unittest discover -s deploy/tests
python3 -IB deploy/pack.py
```

输出位于 `deploy/dist/0.11.6/`。Windows 解压 `Orbit-Hub-0.11.6-Xshell.zip`。上传所需的 `install-orbit.sh` 或 `install-relay.sh` 到服务器 `/root/`，再双击对应的 `Copy-Hub-Command.cmd` 或 `Copy-Relay-Command.cmd` 复制带校验的命令。旧版兼容向导保留在完整构建产物中。详见[安装指南](deploy/INSTALL.zh-CN.md)及[运维说明](deploy/README.md)。

## 测试范围与使用边界

v0.8.0 预发布提供未签名便携版。压缩包不含内核和驱动，也不包含 Windows 后台服务、自动安装或在线更新。请先在独立环境验证。隔离虚拟机中的安装版测试结果不能代替便携版的实际网络验收。跨公网长期稳定性及多中继故障切换仍需进一步测试。

这是独立项目，未获得 EasyTier 官方背书。当前仓库尚未选定项目许可证。第三方声明与依赖版本见 [0.11.2 材料](release/materials/0.11.2/)和[历史版本清单](release/materials/)。反馈时请隐去服务器地址、密码、令牌、房间号和设备标识。
