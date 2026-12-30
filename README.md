# EasyTier Orbit

用房间号组建虚拟局域网。玩家在 Windows 客户端加入房间，管理员在 Web 面板里管理设备、分配虚拟 IP、设置访问规则和中继。

**[下载 Windows 安装版](https://github.com/allexxex/EasyTier-Orbit/releases/download/v0.11.6/EasyTier-Orbit-0.11.6-Lite-Setup-x64.exe)** · [便携版 ZIP](https://github.com/allexxex/EasyTier-Orbit/releases/download/v0.11.6/EasyTier-Orbit-0.11.6-win-x64.zip) · [一键部署](#一键部署) · [版本说明](https://github.com/allexxex/EasyTier-Orbit/releases/tag/v0.11.6) · [反馈问题](https://github.com/allexxex/EasyTier-Orbit/issues)

当前公开测试版为 **v0.11.6**。Windows x64 客户端已内置 EasyTier 内核与 Wintun，安装包暂未签名。[下载校验清单](https://github.com/allexxex/EasyTier-Orbit/releases/download/v0.11.6/SHA256SUMS)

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

在对应服务器执行各自的命令。主控脚本会从固定版本的 Release 下载 Linux 归档，核对大小和 SHA-256 后再运行。只验证下载可执行 `bash /root/install-orbit.sh --verify-only`。若服务器无法访问 GitHub，可在另一台电脑下载[主控脚本](https://raw.githubusercontent.com/allexxex/EasyTier-Orbit/main/scripts/install-orbit.sh)、[主控归档](https://github.com/allexxex/EasyTier-Orbit/releases/download/v0.11.6/et-orbit-0.11.6-linux-amd64.tar.gz)或[中继脚本](https://raw.githubusercontent.com/allexxex/EasyTier-Orbit/main/scripts/install-relay.sh)，再用二进制模式上传到服务器。

```bash
bash /root/install-orbit.sh --archive /root/et-orbit-0.11.6-linux-amd64.tar.gz
```

离线安装还需准备原版 EasyTier 组件，详见[部署手册](https://github.com/allexxex/EasyTier-Orbit/blob/v0.11.6/deploy/INSTALL.zh-CN.md)。手册中提到的安装脚本请从上面的 Raw 链接获取。

</details>

## 已有主控升级

**从 v0.11.5 升至 v0.11.6 需要手动升级一次**，以安装面板更新所需的本机服务。初装向导遇到已安装的主控只会检查状态。独立中继无需随此次主控升级。

1. 在维护窗口备份数据库和配置。下载 [Linux 主控升级包](https://github.com/allexxex/EasyTier-Orbit/releases/download/v0.11.6/et-orbit-0.11.6-linux-amd64.tar.gz) 和 [SHA256SUMS](https://github.com/allexxex/EasyTier-Orbit/releases/download/v0.11.6/SHA256SUMS)。
2. 校验归档并解压，在解压目录执行 `python3 -IB orbitctl.py upgrade --apply`。保留备份路径，确认设备恢复连接。
3. 后续兼容版本可由服务器所有者在「全局设置」检查和应用签名更新。自动更新默认关闭。

## 文档与源码

[Windows 使用说明](https://github.com/allexxex/EasyTier-Orbit/blob/v0.11.6/desktop/README.md) · [Linux 部署](https://github.com/allexxex/EasyTier-Orbit/blob/v0.11.6/deploy/INSTALL.zh-CN.md) · [升级、备份与回退](https://github.com/allexxex/EasyTier-Orbit/blob/v0.11.6/deploy/README.md) · [v0.11.6 源码](https://github.com/allexxex/EasyTier-Orbit/tree/v0.11.6) · [开发分支](https://github.com/allexxex/EasyTier-Orbit/tree/dev/0.11) · [历史版本](https://github.com/allexxex/EasyTier-Orbit/releases)

Orbit 是独立项目，使用原版 [EasyTier](https://github.com/EasyTier/EasyTier) 内核。[上游对应源码](https://github.com/allexxex/EasyTier-Orbit/releases/download/v0.11.6/EasyTier-2a1d058-source.tar.gz)和[第三方许可](https://github.com/allexxex/EasyTier-Orbit/releases/download/v0.11.6/THIRD-PARTY-NOTICES.zip)随版本提供。反馈问题前，请隐去服务器地址、房间号、设备标识和凭据。
