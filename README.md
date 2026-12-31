# EasyTier Orbit

[English](README.en.md) · [界面预览](#界面预览) · [加入房间](#加入房间) · [一键部署](#一键部署) · [MIT 许可证](LICENSE)

EasyTier Orbit 是一个基于 [EasyTier](https://github.com/EasyTier/EasyTier) 的自建游戏联机平台。玩家在 Windows 上输入房间号，就能和朋友通过虚拟局域网联机。房主可以在自己的 Debian 服务器上部署管理面板和中继。

**[下载 Windows 安装版](https://github.com/allexxex/EasyTier-Orbit/releases/download/v0.11.9/EasyTier-Orbit-0.11.9-Lite-Setup-x64.exe)** · [便携版 ZIP](https://github.com/allexxex/EasyTier-Orbit/releases/download/v0.11.9/EasyTier-Orbit-0.11.9-win-x64.zip) · [版本说明](https://github.com/allexxex/EasyTier-Orbit/releases/tag/v0.11.9) · [反馈问题](https://github.com/allexxex/EasyTier-Orbit/issues)

当前公开测试版为 **v0.11.9**。Windows x64 客户端内置 EasyTier 内核与 Wintun。自动更新清单已签名，安装器暂无代码签名。[下载校验清单](https://github.com/allexxex/EasyTier-Orbit/releases/download/v0.11.9/SHA256SUMS)

## Windows 安装前检查

- **从 v0.11.10 起，安装版**含 WebView2 Evergreen x64 离线安装程序。系统已有 WebView2 时会跳过安装，缺少时自动补装。
- **便携 ZIP** 不含 WebView2。请完整解压后运行，缺少时先安装 [WebView2 Evergreen x64](https://developer.microsoft.com/microsoft-edge/webview2/#download)。
- **两种版本均不含 VC++ x64**，已有运行库时无需重复安装。如果安装器提示缺少运行库，或启动时找不到 `VCRUNTIME140.dll`、`VCRUNTIME140_1.dll`，请安装微软的 [Visual C++ v14 x64](https://aka.ms/vc14/vc_redist.x64.exe)，再点「重试」或重新启动客户端。离线电脑请提前下载。
- v0.11.9 的 Lite 安装版与便携 ZIP 均未内置这两项运行库。

[微软说明](https://learn.microsoft.com/zh-cn/microsoft-edge/webview2/concepts/distribution)指出，Windows 11 自带 WebView2，大多数 Windows 10 设备也已安装。精简、长期离线或受组织策略限制的系统可能缺少它。Windows 版本不能保证已装 [VC++ 运行库](https://learn.microsoft.com/zh-cn/cpp/windows/latest-supported-vc-redist)。Debian 主控和中继均不需要这两项。

## 界面预览

| Windows 客户端 | Web 管理面板 |
| :--- | :--- |
| [![客户端同时连接两个游戏房间，分别显示虚拟 IP、在线人数和链路延迟](docs/images/orbit-windows.png)](docs/images/orbit-windows.png) | [![管理面板中的房间大厅、各房间网段和待分配设备](docs/images/orbit-web.png)](docs/images/orbit-web.png) |
| 同时连接多个房间，查看链路延迟和网段冲突提示。 | 为房间分配独立网段，管理设备权限和多台中继。 |

点击截图可放大，图中为本地演示数据。

## 加入房间

1. 安装客户端或完整解压便携版。启动时允许管理员权限，以便创建虚拟网卡。
2. 添加服务器，填写管理员提供的**设备接入地址**。支持域名或 `IP:外部端口`。首次使用自签证书时，向管理员核对完整的 SHA-256 指纹。
3. 按提示报到，再输入房间号和可选的房间密码。房间显示已连接后，使用对方的虚拟 IP 联机。

## 一键部署

适用于 **Debian 13 x86_64**，需要 systemd、Python 3.11+、curl 和系统 CA 证书。使用 root 登录。命令从 GitHub Raw 下载脚本，下载成功后启动交互向导。输入 `INSTALL` 确认安装，在确认步骤直接回车可取消。

### 1. 安装主控

每套网络只需部署一次主控，Web 管理面板已包含在内。

```bash
curl -fsSL --retry 3 https://raw.githubusercontent.com/allexxex/EasyTier-Orbit/main/scripts/install-orbit.sh -o /root/install-orbit.sh && bash /root/install-orbit.sh
```

按提示选择管理端口和设备接入端口。看到 `PASS ready` 后，在可信终端查看初始密码。

```bash
cat /etc/et-orbit/first-login.json
```

用浏览器打开 `https://服务器地址:管理外部端口`，核对证书指纹。使用 `admin` 登录后修改初始密码。`registration` 用于设备报到。请勿公开此文件。

### 2. 安装独立中继

先在管理面板添加中继，填写玩家能访问的地址，下载该节点的配置文件或生成一次性接入码。然后在**每台中继服务器**上执行以下命令。中继也可以和主控部署在同一台服务器。

```bash
curl -fsSL --retry 3 https://raw.githubusercontent.com/allexxex/EasyTier-Orbit/main/scripts/install-relay.sh -o /root/install-relay.sh && bash /root/install-relay.sh
```

按向导选择导入配置文件或使用接入码。确认中继可用后，在面板创建房间，把设备接入地址和房间号发给玩家。

### 3. 配置端口

| 用途 | 默认内部端口 | 协议 | 使用者 |
| --- | --- | --- | --- |
| Web 管理面板 | 11211 | TCP | 管理员 |
| 设备报到与配置下发 | 22020 | TCP | Windows 客户端 |
| 游戏中继 | 21010 | TCP 和 UDP | 每个中继节点 |

以安装向导实际显示的端口为准。已有原版 EasyTier Web 时，向导可能建议 18080 和 18081。使用端口映射时，客户端填写外部端口，中继的 TCP 和 UDP 使用相同的外部端口。仅自己管理时，可用 SSH 隧道访问面板。

<details>
<summary>查看状态与排查下载问题</summary>

```bash
bash /root/install-orbit.sh --status
bash /root/install-relay.sh --status
```

在对应服务器执行各自的命令。主控脚本会从固定版本的 Release 下载 Linux 归档，核对大小和 SHA-256 后再运行。只验证下载可执行 `bash /root/install-orbit.sh --verify-only`。若服务器无法访问 GitHub，可在另一台电脑下载[主控脚本](https://raw.githubusercontent.com/allexxex/EasyTier-Orbit/main/scripts/install-orbit.sh)、[主控归档](https://github.com/allexxex/EasyTier-Orbit/releases/download/v0.11.9/et-orbit-0.11.9-linux-amd64.tar.gz)或[中继脚本](https://raw.githubusercontent.com/allexxex/EasyTier-Orbit/main/scripts/install-relay.sh)，再用二进制模式上传到服务器。

```bash
bash /root/install-orbit.sh --archive /root/et-orbit-0.11.9-linux-amd64.tar.gz
```

离线安装还需准备原版 EasyTier 组件，详见[部署手册](docs/INSTALL.zh-CN.md)。

</details>

## 已有设备升级

已使用 v0.11.8 及以上版本的用户，可在 Web「全局设置」中分别更新面板和已绑定中继，Windows 客户端在「设置 → 软件更新」中升级。

**从更早版本首次迁移** 时请先备份，再依次升级主控、中继和 Windows 客户端。升级可能短暂中断连接。

1. **主控**。v0.11.6 及更早版本需手动迁移一次。

   在维护窗口下载 [Linux 主控包](https://github.com/allexxex/EasyTier-Orbit/releases/download/v0.11.9/et-orbit-0.11.9-linux-amd64.tar.gz) 和 [校验清单](https://github.com/allexxex/EasyTier-Orbit/releases/download/v0.11.9/SHA256SUMS)。校验并解压后，在解压目录执行 `python3 -IB orbitctl.py upgrade --apply`。
2. **独立中继**。所有者在 Web「部署中继」勾选「加入面板统一更新」，为每台旧节点重新生成配置或接入码。按[中继迁移步骤](https://github.com/allexxex/EasyTier-Orbit/blob/v0.11.9/deploy/README.md#中继更新)完成一次绑定。
3. **Windows 客户端**。从旧版手动升级一次。之后在「设置 → 软件更新」选择自动检查、下载和断开连接后安装。EasyTier 内核开关在「设置 → EasyTier 内核」。

服务器所有者打开 Web「全局设置」，可分别用「面板更新」控制主控、Web 和本机内核，用「中继更新」统一控制已绑定中继及其内核。自动更新默认关闭。稳定版通道不会接收预发布版，想体验测试版本请选公开测试通道。Windows 管理台只显示服务器更新状态。

## 文档与源码

[Windows 使用说明](https://github.com/allexxex/EasyTier-Orbit/blob/v0.11.9/desktop/README.md) · [Linux 部署](docs/INSTALL.zh-CN.md) · [升级、备份与回退](https://github.com/allexxex/EasyTier-Orbit/blob/v0.11.9/deploy/README.md#运维) · [v0.11.9 源码](https://github.com/allexxex/EasyTier-Orbit/tree/v0.11.9) · [开发分支](https://github.com/allexxex/EasyTier-Orbit/tree/dev/0.11) · [历史版本](https://github.com/allexxex/EasyTier-Orbit/releases)

反馈问题前，请隐去服务器地址、房间号、设备标识和凭据。

## 许可证

EasyTier Orbit 由社区独立维护。Orbit 自有代码采用 [MIT 许可证](LICENSE)。

EasyTier 内核、Wintun 和其他第三方组件保留各自的许可证。[上游对应源码](https://github.com/allexxex/EasyTier-Orbit/releases/download/v0.11.9/EasyTier-2a1d058-source.tar.gz)和[第三方许可](https://github.com/allexxex/EasyTier-Orbit/releases/download/v0.11.9/THIRD-PARTY-NOTICES.zip)随版本提供。

## 开发进度

本分支的 [v0.11.10 说明](release/v0.11.10.md) 介绍 WebView2 离线安装、保留数据重装和降级保护。首页下载链接将在发布审批通过后切换。

## 构建

GitHub Actions 在 Windows x64 上构建便携 ZIP 和[含 WebView2 的安装包](desktop/installer/README.md)，生成 SHA-256 清单，在 Linux 上构建 Web 和 Go 后端、执行测试。工作流每 20 分钟计划检查一次 EasyTier 官方稳定版，实际运行时间由 GitHub 调度。通过兼容性检查的版本会生成 Orbit 候选包，等待所有者审批后签名并发布。详见[发布说明](release/PUBLISH.md)和[构建工作流](.github/workflows/build.yml)。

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

以下为开发构建的离线备选方式。输出位于 `deploy/dist/0.11.10/`。Windows 解压 `Orbit-Hub-0.11.10-Xshell.zip`。上传所需的 `install-orbit.sh` 或 `install-relay.sh` 到服务器 `/root/`，再双击对应的 `Copy-Hub-Command.cmd` 或 `Copy-Relay-Command.cmd` 复制带校验的命令。旧版兼容向导保留在完整构建产物中。详见[安装指南](deploy/INSTALL.zh-CN.md)及[运维说明](deploy/README.md)。
