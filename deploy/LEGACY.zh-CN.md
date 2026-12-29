# 旧版一体化向导与既有部署维护

本页仅供使用 orbit-hub.run 的旧部署参考。新版两个 .sh 使用[分开安装指南](INSTALL.zh-CN.md)，不需要以下旧版步骤。

适用于 Debian 13 x86_64、systemd 和 Orbit 0.10.0 桌面客户端。**只需要一套 Orbit 管理端。** 向导会启动所需的 EasyTier Web 内部组件，管理员平时使用 Orbit 后台。全新机器无需先安装原版控制台、创建原版管理员账号或配置私人网络。

## 先选一种部署方式

**现有中继只开了私人模式，想保留私人网络时，推荐二号机选 3、一号机选 4。** 先给两台新游戏中继各分配一个独立的公网端口，给二号机另配设备接入端口。原私人网络的端口、密码、进程和旧控制台保持原样。两个新中继可以同时为所有房间转发，以后新增房间不再占用公网端口。

| 目标 | 管理机 | 第二台机器 |
| --- | --- | --- |
| 先体验管理后台，无域名、无新公网端口 | 选 1，仅服务器本机监听 | 无需操作 |
| 一台机器供朋友联机 | 选 3，额外中继地址留空 | 无需操作 |
| 两台机器提供双中继 | 选 3，填入另一台的中继地址 | 选 4，导入管理机生成的配置 |
| 管理机只做管控 | 选 2，填写所有外置中继地址 | 每台新中继选 4 |
| 已确认两台私人中继原先都启用了 Secure Mode，计划复用现有端口 | 选 2，两个现有中继都列为外置 | 在每台中继上分别预检选项 5，见[旧中继迁移](#旧中继迁移) |

选 1 也会安装持久服务，适合先查看后台。若之后要转为公网单机，请先不要建房、报到、修改中继或网段，也不要关闭报到密码。再次运行向导，选择 8，准备好下文的设备地址、证书及一个同机游戏中继地址。要部署双中继，建议第一次就选 3。

## 第一步　准备服务器和文件

每台机器单独用 Xshell 登录 root 账户，确认机器名、架构和系统版本。确认会话对应正确的主机后再继续。

```bash
hostname
uname -m
cat /etc/debian_version
ps -p 1 -o comm=
python3 --version
```

预期架构为 `x86_64`，Debian 版本为 `13.x`，PID 1 为 `systemd`，Python 至少为 3.11。管理机还要支持私有网络命名空间。若缺少工具且允许安装软件，管理员可按需使用 Debian 软件源补齐。以下命令会更新软件包索引并安装依赖，向导不会自动执行。

```bash
apt-get update
apt-get install --no-install-recommends python3 openssl ca-certificates iproute2 util-linux passwd libc-bin coreutils
```

使用旧版 0.10.1 工具包时，请在 Windows 完整解压到本地磁盘。保留同一批的 `orbit-hub.run`、`SHA256SUMS` 与 `Copy-Hub-Command.cmd`。另从 [EasyTier 2.6.4 官方发布页](https://github.com/EasyTier/EasyTier/releases/tag/v2.6.4) 取 [Linux x86_64 ZIP](https://github.com/EasyTier/EasyTier/releases/download/v2.6.4/easytier-linux-x86_64-v2.6.4.zip)。在 PowerShell 中执行下面的命令，核对[官方文件列表](https://github.com/EasyTier/EasyTier/releases/expanded_assets/v2.6.4)中的 SHA-256。

```powershell
Get-FileHash .\easytier-linux-x86_64-v2.6.4.zip -Algorithm SHA256
```

预期为 `61b659eaedba658fa66fe47d17e1426cdd77e5d02fa15fed447bb4357c09dfd6`。不要解压或重新压缩 ZIP。用 Xftp 以二进制模式将以下两个文件上传到**每台全新服务器**。

```text
/root/orbit-hub.run
/root/easytier-linux-x86_64-v2.6.4.zip
```

如果已经有 `/opt/easytier`，向导优先检查其中原版 2.6.4 的 `easytier-core`、`easytier-cli` 及管理机需要的 `easytier-web-embed`。该角色所需组件都在且校验通过时只需上传 `.run`。原目录缺少组件或版本不同时，不要覆盖在用的文件。上传官方 ZIP，在第三步复制的命令末尾追加 ` --upstream /root/easytier-linux-x86_64-v2.6.4.zip`，仍会进入向导。安装包和原版组件都可从电脑上传，服务器无需访问 GitHub。

## 第二步　配置公网入口

只体验后台时直接跳到第三步。下面以两台 NAT 服务器共用一个公网 IPv4 为例，**请替换所有示例域名、IP 和外部端口**。一台机器只需前两行。纯管理机只需要第一行，游戏端口分配到对应中继机。

| 服务商面板里的外部地址 | 目标机器与内部端口 | 协议 | 在向导里填写 |
| --- | --- | --- | --- |
| `192.0.2.10:31443` | 二号机，18443 | TCP | `https://rooms.example.org:31443` |
| `192.0.2.10:32010` | 二号机，21010 | TCP 和 UDP | `192.0.2.10:32010` |
| `192.0.2.10:32011` | 一号机，21010 | TCP 和 UDP | `192.0.2.10:32011` |

1. 在 NAT 服务商面板建立映射，记录实际分配的外部端口。每个中继要让 TCP 和 UDP 共用同一外部端口。共用公网 IP 时，各台中继的外部端口必须不同。独立公网 IP 且无端口转换时，可使用与内部相同的端口。
2. 让域名的 A 记录指向管理机公网 IPv4。设备 HTTPS 和 WSS 共用同一个端口，地址不带路径。确认服务商和主机防火墙允许所需入口。双中继还要求两台服务器都能连到对方的外部端口，共用 IP 时要确认服务商支持这种互访。
3. 不要映射管理端口 17980、内部 API、Webhook、EasyTier Web 或 RPC。安装器不会替你修改 NAT、防火墙、DNS、SSH 或主机路由。

### 准备管理机证书

将受信任的完整 PEM 证书链和未加密 PEM 私钥放在管理机。证书的 SAN 要匹配设备地址的主机名。若直接使用公网 IP，证书需包含对应的 IP SAN。域名示例的默认文件权限可按下面设置。

```bash
chown root:root /root/fullchain.pem /root/privkey.pem
chmod 600 /root/privkey.pem
openssl x509 -in /root/fullchain.pem -noout -dates -ext subjectAltName
```

没有证书但能管理域名 DNS 时，可以用 [DNS-01](https://letsencrypt.org/zh-cn/docs/challenge-types/) 申请。若管理机已安装 [Certbot](https://eff-certbot.readthedocs.io/en/stable/using.html#manual)，下面是可选的交互式申请命令。它会访问证书颁发机构并生成证书及私钥。把域名换成自己的，按提示在 DNS 面板添加 TXT 记录，等待记录生效后再继续。

```bash
certbot certonly --manual --preferred-challenges dns -d rooms.example.org
```

申请完成后在向导中直接填写 Certbot 输出的 `fullchain.pem` 和 `privkey.pem` 的绝对路径。手动 DNS 验证需要自行安排续期，并在更新后执行文末的换证命令。**任何时候都只在服务器上输入私钥文件路径，切勿把私钥贴进聊天、命令行或截图。**

## 第三步　运行一键向导

只有旧版 0.10.1 的 `Copy-Hub-Command.cmd` 才会启动 `orbit-hub.run`。请在电脑双击旧版助手。它会检查本地安装文件并复制一条带 SHA-256 校验的命令。将命令粘贴到目标机器的 Xshell root 会话并回车。校验成功后才会进入向导。也可在 PowerShell 中运行 `.\Copy-Hub-Command.cmd --print`，只显示命令。

### 全新安装管理端

选 3 后，按下表填写。输入 `INSTALL` 才实际安装，在确认处直接回车取消。选 2 时只填外置中继列表，无需填写同机游戏中继。

| 向导输入项 | 单台机器 | 两台机器 |
| --- | --- | --- |
| 设备接入地址 | `https://rooms.example.org:31443` | 相同 |
| 本机游戏中继 | `192.0.2.10:32010` | 相同 |
| 额外外置中继 | 直接回车 | `192.0.2.10:32011` |
| 证书链与私钥 | 分别填写实际的绝对路径 | 相同 |

向导安装独立的 `et-orbit` 系统用户、目录与 systemd 服务，自动启动并设为开机启动。首次安装成功应看到 `PASS ready` 和 `PASS original_services_unchanged`。再次打开向导，默认选择 7 查看状态。使用相同的命令行参数重复安装时会检查已有服务。安装成功仅说明本机通过检查，外部访问还需在客户端验证。

### 添加第二台全新中继

1. 在管理机上找到第一个外置中继的 `/etc/et-orbit/relay-relay1.json`。有多个外置中继时，文件按输入顺序编号。配置含中继互联密钥与房间名单，只交给对应机器的管理员。
2. 通过受信任的 SFTP 连接将它转到一号机的 `/root/relay-relay1.json`，确认该机已上传第一步的两个文件。不要给一号机复制管理端私钥、管理员密码或数据库。

```bash
chown root:root /root/relay-relay1.json
chmod 600 /root/relay-relay1.json
```

3. 在一号机运行同一条向导命令，选 4，确认配置路径后输入 `INSTALL`。该机只运行独立中继。在每台运行新游戏中继的机器上执行以下检查。两台机器都显示 `local=online` 和 `backbone=1/1`，表示彼此已经直连。只有一个中继时 `backbone=0/0` 正常。仅管理端的机器没有本机中继，不运行此命令。

```bash
python3 -IB /opt/et-orbit/current/orbitctl.py relay-status
```

## 第四步　登录和联机

1. 在管理机的 Xshell 会话中打开「查看 → 隧道窗格 → 转发规则」，添加本地转发。源主机和目标主机均为 `127.0.0.1`，本地端口和目标端口均为 `17980`，仅允许本机连接。若电脑本地端口冲突，只换本地端口。保留会话，可参考 [Xshell 8 手册第 9.4 节](https://cdn.netsarang.net/docs/Xshell8_manual.pdf#page=42)。
2. 在本人可信且未录屏的管理机终端运行 `cat /etc/et-orbit/first-login.json`。其中 `admin` 是后台登录密码，`registration` 是设备首次报到密码。只给朋友所需的报到密码。修改报到密码后，此文件里的初始副本不会同步更新。
3. 电脑浏览器打开 `http://127.0.0.1:17980`，或在 Orbit「添加服务器」中把这个地址填到「管理地址」。仅管理时「设备接入地址」可留空。输入后台密码登录。
4. 在「全局设置 → 新房间默认设置」检查网段池和中继地址。向导默认用 `10.72.0.0/16`，每个房间分一段 `/24`。避免与家用局域网、已有 VPN、其他服务器的房间网段重叠。设置变化只影响新房间。向导预留 32 个网络名，删除房间不会回收名称。
5. 点击「创建房间」，创建游戏房间。希望朋友自行加入时启用「允许通过房间号加入」，建议选「房间号和密码」。不开启时由管理员分配成员。
6. 朋友打开 Windows 版 Orbit，点「导入 EasyTier 内核」，选「从 GitHub 下载并导入」或导入解压后的 Windows x86_64 2.7.2 文件夹。添加设备接入地址 `https://rooms.example.org:31443`，输入报到密码。报到成功后输入房间号和房间密码。朋友无需管理入口、中继地址或原版 UDP 配置链接。
7. 用两台不同外网的测试设备确认各自获得虚拟 IP，再测试实际游戏端口。能登录后台、能分配 IP 和能收发游戏流量是三项独立检查。检查房间访问规则和防火墙时只开放游戏所需端口。

## 旧中继迁移

**先检查原私人中继的安全模式。** 在每台现有中继机上上传并校验 `orbit-hub.run`，执行下方只读命令。它只报告状态，不显示完整启动命令或密钥。

```bash
bash /root/orbit-hub.run --relay-status
```

在 EasyTier 2.6.4 隔离测试中，从未开启 Secure Mode 的私人中继直接切换到安全模式后，原有私人客户端无法正常连接。保持旧模式又无法为 Orbit 安全房间提供服务。**仅有 `--private-mode true`、原本没有显式启用 `--secure-mode true` 时，请保留原配置并走选项 3 和 4。** 迁移遇到 `legacy_requires_separate_relay` 会拒绝写入。不要为绕过检查先手动启用 Secure Mode。

**选 5 只适合已验证过的双中继拓扑。** 两台中继及原私人设备都已启用 Secure Mode，原设备能连接到至少一个共同的中继，并且你可以接受短时中断。隔离测试中，两台私人设备各自只能连接不同中继时，在迁移前就无法互相收发测试流量，迁移也未解决这个问题。需要这种路径时请使用独立部署。迁移和恢复均重启对应的原版中继，请安排维护时间。

先在管理机选 2，按固定顺序填写两台旧中继现用的外部 `IPv4:端口`，中间使用英文逗号。游戏入口沿用现有 NAT 映射，设备 HTTPS 仍要独立映射。把管理机生成的 `relay-relay1.json` 和 `relay-relay2.json` 分别送到对应主机上，权限和属主按第三步设置。管理机本身也是旧中继时，可直接使用该机 `/etc/et-orbit/` 下对应的文件。

1. 先在两台机上分别预检，路径按机器替换。预检不加 `--apply`。

```bash
bash /root/orbit-hub.run --migrate-relay /root/relay-relay1.json
```

2. 确认当前有可用备用路径和独立 SSH 会话。一次只迁移一台。运行向导，选 5，输入本机对应的配置绝对路径，核对计划后按提示输入 `MIGRATE`。不要手动关闭私人模式或使用通配白名单。
3. 运行 `bash /root/orbit-hub.run --relay-status`，再从旧网络的客户端确认原有连接和访问权限。第一台恢复后再操作第二台。出现异常时先停下，在刚迁移的机器上选 6，按提示输入 `RESTORE` 并复查旧网络。回退也会重启该机中继。

向导仅处理原版 2.6.4 由 `/etc/systemd/system/easytier.service` 直接以静态参数启动的双中继。每台原中继都要已有 TCP、UDP 映射和一个对端 TCP 地址，RPC 只监听 IPv4 回环。已有自定义覆盖文件、启动脚本包装、映射地址不匹配或原有对端异常时，先排查原因。迁移沿用原网络名、密钥、监听及互联地址，用精确的房间名单限制跨网中继。备份位于 `/var/backups/et-orbit-relay`。受管文件为 `/etc/systemd/system/easytier.service.d/` 下的 `90-orbit-relay.conf` 和 `90-orbit-relay.env`，原始单元保持不变。不要公开备份、进程完整命令或服务日志。依赖旧配置下发的设备仍需保留旧后台。

重启后脚本会等待原直连节点重新出现，最长约 45 秒。重启或检查失败会尝试撤销本次变更，重新加载并启动之前的配置。看到 `relay_change_failed_rolled_back` 说明已回退并通过进程及直连检查。若出现 `relay_rollback_needs_attention`，保留备份，停止操作下一台，在维护会话核对服务与受管文件。主机断电、强制终止和第三方同时修改配置可能需要人工恢复。状态检查无法保证实际游戏流量可达。

## 命令行预检

以下是全新双中继部署的管理机示例。按实际情况改地址和路径。省略 `--external-relay` 就是单机部署，省略 `--relay-endpoint` 则是纯管理端。检查通过后，需要实际安装时才在同一条命令末尾加 `--apply`。

```bash
bash /root/orbit-hub.run \
  --upstream /root/easytier-linux-x86_64-v2.6.4.zip \
  --device-url https://rooms.example.org:31443 \
  --relay-endpoint 192.0.2.10:32010 \
  --external-relay 192.0.2.10:32011 \
  --cert /root/fullchain.pem --key /root/privkey.pem
```

## 日常检查和排错

选 7 查看安装状态。原服务使用 `bash /root/orbit-hub.run --relay-status`，其中 `original_private`、`original_secure` 是原始文件的配置，`managed=yes` 表示存在迁移覆盖文件。新建的独立游戏中继使用第三步的 `orbitctl.py relay-status`。也可以在装有 Orbit 的机器上执行以下命令。

```bash
bash /root/orbit-hub.run --status
systemctl is-enabled et-orbit.target
systemctl is-active et-orbit.target
```

| 现象 | 检查方法 |
| --- | --- |
| 组件校验失败 | 检查 ZIP 文件名、架构、版本和摘要。已有原版目录时用 `--upstream` 指定正确的 ZIP |
| 端口占用 | 用 `ss -lntu` 核对本机端口，确认目标主机，不要停用无关的服务 |
| 证书不匹配 | 检查域名或 IP SAN、有效期、完整链和私钥权限。私钥必须与证书配套 |
| 管理后台打不开 | 检查管理机状态、Xshell 会话、本地转发和浏览器端口，管理地址使用回环 HTTP |
| 后台能登录，朋友无法报到 | 从外网检查设备域名、外部端口、TLS、TCP 映射和报到密码。不要把管理地址发给朋友 |
| 双中继看不到对端 | 核对分配的配置文件与实际外部映射，确认两机间能经公网地址互访 |
| 已加入房间，游戏无法连接 | 检查虚拟网卡权限、重叠网段、游戏监听地址、房间规则和防火墙 |

Orbit 安装时会复制证书。原证书续期后，在管理机使用新文件的真实路径执行换证，届时设备入口会短暂重连。

```bash
python3 -IB /opt/et-orbit/current/orbitctl.py renew \
  --cert /root/fullchain.pem --key /root/privkey.pem --apply
```

如需停用本机 Orbit，运行 `systemctl disable --now et-orbit.target`。这会断开本套服务的用户，保留配置和数据。**旧中继迁移的回退必须单独操作。** 备份、升级及故障恢复见[运维说明](README.md#运维)。
