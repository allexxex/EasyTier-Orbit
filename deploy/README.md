# EasyTier Orbit 0.10.1 · Linux 部署手册

适用 Debian 13 amd64 和 systemd，配套 Orbit 0.10.0 客户端。安装文件包含管理网页、后端和设备网关。首次部署请先读[全新安装与配置](INSTALL.zh-CN.md)，其中包含双机接线、证书、客户端报到和回退步骤。

## 一键安装

1. 在 Windows 解压可信来源的 Xshell 工具包。用 Xftp 二进制模式上传 `orbit-hub.run` 到服务器 `/root/orbit-hub.run`。全新主机另上传官方 `easytier-linux-x86_64-v2.6.4.zip` 到 `/root/`。已有 `/opt/easytier` 时向导默认只读校验并复制该目录里的组件，版本不符可通过 `--upstream` 指定官方 ZIP。
2. 双击 `Copy-Hub-Command.cmd`，将带校验的命令粘贴到已核对主机名的 Xshell root 会话。只在需要额外核对中继和原版 Web 均运行时追加 ` --server2`。工具不会读取 SSH 密码。
3. 按提示选择工作方式。预检会临时解包到 `/opt`、校验组件并试绑定端口。看到计划后输入 `INSTALL` 才写入服务，直接回车取消。安装成功应有 `PASS ready` 和 `PASS original_services_unchanged`。再次运行默认查看状态，配置相同不会重装或重置密码。

| 选择 | 适用情况 | 公网映射 |
| --- | --- | --- |
| 1 本机体验 | 只想先打开后台。设备入口和独立游戏中继均只监听服务器回环，首次确认后生成仅供本机测试的证书 | 无 |
| 2 只安装管理端 | 已有独立的共享中继计划。填入一个或多个对外 IPv4 和端口，不启动同机游戏中继 | 设备 TCP → 18443 |
| 3 管理端和中继 | 一台机器直接提供多房间服务。另启一个原版 EasyTier 进程，原私人中继保持运行 | 设备 TCP → 18443，游戏 TCP 和 UDP → 21010 |
| 4 新建独立中继 | 用管理机生成的专属配置在另一台主机安装 | 游戏 TCP 和 UDP → 21010 |
| 5 迁移原中继 | 仅限已明确启用安全模式且符合预检的双中继。输入 MIGRATE 会备份并重启原中继 | 沿用原游戏入口 |
| 6 恢复原中继 | 输入 RESTORE 会撤销本工具的迁移并重启原中继 | 沿用原入口 |
| 7 状态 | 查看服务、原中继和迁移标记，已安装时默认选中 | 无 |
| 8 本机转公网 | 仅已安装且空白的本机实例支持 | 同单机选项 3 |

公网模式需提前准备未占用的 NAT 映射、设备 HTTPS 地址、对应完整证书链和私钥。可以用域名，也可以用证书中包含对应 IP SAN 的地址。证书必须能通过系统信任链和主机名检查，设备也要信任该证书。脚本只询问服务器文件路径，请勿粘贴私钥内容。使用独立的新端口，尤其要检查同一个共享公网 IP 上的外部端口。脚本不配置服务商 NAT、DNS、SSH 或防火墙。

**原私人中继开启 private mode 时不能直接给独立房间转发。** 选 2 不会自动改动外置中继。主控会生成带精确白名单的 `/etc/et-orbit/relay-relay1.json` 等受保护配置。需要在目标机器单独配套使用，或由管理员自行完成相应配置。只有一台服务器时，选 3 最方便。

**打开后台**　在 Xshell 当前会话里添加本地转发，源地址 `127.0.0.1`，本地端口 `17980`，目标主机 `127.0.0.1`，目标端口 `17980`，仅接受本机连接。保持 SSH 会话打开，用浏览器打开 `http://127.0.0.1:17980`，或在 Orbit「添加服务器 → 管理地址」中填写这个地址。仅管理时设备接入地址可留空。如果本地端口被占用，只改本地端口并相应调整浏览器地址。不要把管理端映射到公网。

仅在本人可信的终端查看 `/etc/et-orbit/first-login.json`。`admin` 是新后台密码，`registration` 是首次设备报到密码。两者独立于原版控制台。请勿外发文件或含密码的截图。联机时朋友只填写设备 HTTPS 地址，报到成功后输入房间号。

**从本机体验转公网**　模式 1 会安装持久的开机服务。若准备切换到模式 3，请先不要建房、报到或调整中继和网段，保持报到密码开启。再次执行向导，选择「本机转公网」。脚本会检查状态，停止本套 Orbit 后再次核对，备份并保留身份和密码，启动失败时尝试恢复本机配置。只支持指定的空白本机实例转单机公网。准备直接使用外置中继时，首次就选 2。

### 通用命令

把 `sha256sum /root/orbit-hub.run` 的结果与可信清单核对，再运行向导。命令行指定动作默认只预检，另加 `--apply` 才实际执行写操作。只有迁移和恢复会重启原中继，详见[适用限制](INSTALL.zh-CN.md#旧中继迁移)。

```bash
bash /root/orbit-hub.run
bash /root/orbit-hub.run --status
bash /root/orbit-hub.run --local
bash /root/orbit-hub.run --device-url https://rooms.example.org:31443 \
  --relay-endpoint 192.0.2.10:32010 --cert /root/fullchain.pem --key /root/privkey.pem
bash /root/orbit-hub.run --device-url https://rooms.example.org:31443 \
  --external-relay 192.0.2.11:32011 --cert /root/fullchain.pem --key /root/privkey.pem
bash /root/orbit-hub.run --relay-profile /root/relay-relay1.json
bash /root/orbit-hub.run --relay-status
bash /root/orbit-hub.run --migrate-relay /root/relay-relay1.json
bash /root/orbit-hub.run --restore-relay
```

示例 IP 仅用于说明，请替换。`--external-relay` 可重复，外置机器的独立中继默认监听 21010 TCP 和 UDP。设备 HTTPS 和中继必须使用各自的地址。`--publish` 用于把本机实例转为公网，配合 `--device-url`、`--relay-endpoint`、`--cert`、`--key` 使用。

### 只查看或停用

运行 `bash /root/orbit-hub.run --status` 可复核服务。如果提示 `wrong_host_or_original_service_not_active`，先确认 Xshell 会话、原中继与原控制台进程。端口冲突或证书验证失败时请先排查原因，勿停用原来的服务。若要停用新管理端，`systemctl disable --now et-orbit.target` 会断开本套 Orbit 的用户，保留它的数据。手动恢复、备份和更换证书请参照文末。

## 先看影响

- `plan` 仅读取本地配置。`check` 检查部署前提、校验文件、短暂试绑定配置的端口，检查证书与私钥，不创建账号、不写服务、不启动后台应用。只在目标机以 root 执行来自可信来源且外层校验已经核对的包。
- 在向导确认或命令行带 `--apply` 后，首次安装创建系统用户和组 `et-orbit`、新目录、独立的 systemd 服务及开机启动目标，执行 daemon-reload。首次安装不会安装系统软件、变更防火墙或 NAT、设置宿主机路由、写入原有 EasyTier 目录或重启原服务。若没有对应端口映射，在目标机监听并不代表外网可访问。通配地址会在所有 IPv4 接口监听。
- 新服务消耗额外 CPU、内存和带宽，每个活跃房间启动一个独立签发进程。升级、备份和回滚会短暂停止本套 Orbit 服务，包括同机的新中继，已有私人网络继续由原有服务负责。操作前后比较原有两个服务的主进程、调用编号和状态。
- 需要两台设备时，用一台运行 `hub` 和本机中继，另一台运行 `relay`。也可只用一台，或省略 hub 的 `local_relay` 并使用独立中继。每台机器安装一个 Orbit 实例。仅在可信、单租户主机上使用。EasyTier Web 2.6.4 接受的两个内部令牌会出现在其进程参数中，有读取权限的本机用户可能看到。不要分享服务完整状态、命令行、数据目录或密钥文件。
- 生产模式会让连接成功的设备按下发配置启用虚拟网卡。服务器使用无 TUN 的独立中继和签发进程。先在测试设备验证路由和权限，避免新房间网段与其他服务器、私人网络或本机局域网重叠。

## 手动部署所需文件

1. 在本机或可信路径核对发布包的 SHA-256。将归档和校验文件上传到目标机 root 专用目录。使用 `sha256sum --ignore-missing -c SHA256SUMS`，检查是否显示对应文件名和 OK，再解压。归档与校验文件应从可信来源取得。包内 MANIFEST 提供文件完整性检查，不能代替来源认证。
2. 目标机需具备 Python 3.11+、OpenSSL、iproute2、useradd、getent、coreutils、systemd、可用的私有网络命名空间。提供原版 EasyTier v2.6.4 Linux x86_64 的 easytier-core、easytier-cli、easytier-web-embed，独立中继只需前两项。安装器校验每个文件的原版摘要后复制到 Orbit 专用目录。默认只读来源为 `/opt/easytier`，可以用 `--upstream` 另行指定。上游原始包为 [EasyTier 2.6.4](https://github.com/EasyTier/EasyTier/releases/tag/v2.6.4)。
3. hub 需准备设备端可验证、包含对应主机名 SAN 的 TLS 完整证书链及配套的未加密 PEM 私钥。私钥由 root 所有并设为 0600。此包不申请证书。公网 NAT 的外部端口可以不同于内部监听端口，证书验证使用主机名。

```bash
umask 077
sha256sum --ignore-missing -c SHA256SUMS
tar --no-same-owner --no-same-permissions -xzf et-orbit-0.10.1-linux-amd64.tar.gz
cd et-orbit-0.10.1-linux-amd64
python3 -IB orbitctl.py --version
cp hub.example.json site.json
python3 -IB orbitctl.py plan --config site.json
```

## 替换 site.json 的示例值

| 字段 | 填写方式 |
| --- | --- |
| device_url | 设备填写的 HTTPS 源地址，含实际外部端口。不带路径、口令或查询参数。WSS 下发复用此地址与端口。 |
| device_listen | hub 在服务器上的 IPv4 与内部 TCP 端口，例如 `0.0.0.0:18443`。需要独立的 TCP 映射。 |
| admin_listen | 默认省略。可用 SSH 隧道访问回环管理接口。如确实需要第二个 HTTPS 端口，可填独立 IPv4 与端口，复用相同证书。 |
| local_relay | 本机中继在 relays 中的 id。纯管控节点省略。 |
| relays | 1–8 台。每台有唯一 id、内网 listen 和对外 endpoint。每台映射相同端口的 TCP 与 UDP。不同主机可使用同一内部端口。共享公网 IP 时使用不同外部端口。 |
| relay_transport | 主控可选。随包示例设为 `tcp`，新房间默认只下发每台中继的 TCP 入口。省略或填 `dual` 时使用所有已配置的入口。 |
| subnet_pool | 默认分给新房间的私有 IPv4 网段，逐个分配 /24，保留旧私人 /24。初次写入后可在控制台修改，不改变已有房间。 |
| room_capacity | 1–256 个一次性预留网络名，默认 32。删除房间后不会重新使用旧名称，预留用尽会拒绝新建。此版本没有在线扩容工具。 |
| ports | 可选字典，可覆盖 admin、device、hook、web 四个本机监听端口。默认分别为 17980、17982、17981、11212。每台中继另可指定 rpc_port，默认 21111。 |

示例保留地址只能用于 plan。请勿复用现有服务端口或私人网络密码。设备和中继入口必须可达。签发器对本机中继优先改用回环端口，发给设备的仍是外部地址。不同中继间互连仍需要各自能到达对方的外部映射。

### 中继连接与游戏流量

Orbit 自 0.6.0 起支持 `relay_transport`。0.5.0 安装包请使用随包提供的旧示例。首次安装主控时读取此默认值，之后可在管理端的新房间设置里选择「仅用 TCP 连接中继」。保存开关不会删除 UDP 地址，关闭后新建房间重新使用完整列表。开启前请确认列表中每一个主机和端口都有对应的 TCP 地址。已有房间保留创建时的地址，升级不会重写现场配置。独立中继的监听、映射、互连方式以及房间端口授权均不随此字段变化。

多中继且各 TCP 入口均可达时，可选 `tcp`，减少中继进程退出后等待 UDP 链路失效的时间。游戏继续使用原生 UDP。此选项只控制连接中继的协议。实验性游戏适配器 `orbit-udp` 未随本包分发或启用。切换时可能出现短暂停顿与 UDP 丢包。只有一台中继时没有备用路径。如果中继仅支持 UDP，或实际线路丢包较多，请评估保留双协议。TCP 承载遇到丢包可能增加排队延迟。线路静默中断时不保证立即切换。

## 安装与登录

以下命令在配置和证书准备好后由服务器管理员执行，先 check 再 install。

```bash
python3 -IB orbitctl.py check --config site.json --cert /root/fullchain.pem --key /root/privkey.pem
python3 -IB orbitctl.py install --config site.json --cert /root/fullchain.pem --key /root/privkey.pem --apply
python3 -IB /opt/et-orbit/current/orbitctl.py status
```

成功后首次凭据位于 `/etc/et-orbit/first-login.json`，默认开启随机报到密码。只在安全的本机终端查看 admin 和 registration 字段。妥善保管后可自行删除这份初始副本。以后在控制台修改或关闭报到密码时，文件中的初始值不会同步更新。后台按持久化设置执行。

**独立中继** 在 hub 上从 `/etc/et-orbit/relay-<id>.json` 获取对应机器的配置，经私密渠道交给该机器的 root，权限 0600。这份文件包含中继互联密钥和精确白名单，不包含管理密码和 Web 令牌。将同一发行包传到该机器并按前文验证解压，在解压目录执行下列操作。

```bash
python3 -IB orbitctl.py check --config /root/relay-west.json
python3 -IB orbitctl.py install --config /root/relay-west.json --apply
```

**客户端** 在 Orbit 中添加服务器，设备地址填 device_url。默认管理方式为在已登录的 Xshell 中将本机回环端口转发到 hub 的 `127.0.0.1:17980`，管理地址填对应的 `http://127.0.0.1:本机端口`。旧版 UDP 配置地址与新接口不兼容。不要向公网转发内部 Web、Webhook、RPC 或明文管理端口。

## 运维

- 状态与本地探测用 `python3 -IB /opt/et-orbit/current/orbitctl.py status`。检查每个单元、内部 API、配置转发套接字、中继本机 RPC 与本地 TLS 接口。不能证明 NAT 映射或远端信任链可用。
- 带本机中继的节点可执行只读命令 `python3 -IB /opt/et-orbit/current/orbitctl.py relay-status`。无需 `--apply`。它只查询本机回环 RPC，不重启服务、不写配置。原来的 `status` 保持原判定。
- 输出中的 `local=online` 表示本机中继在 RPC 列表里，`backbone=1/1` 表示配置的另一台中继有直连。若为 `0/1`，则骨干未连齐，命令返回非零。单中继显示 `0/0`。查询失败的项目显示 `unknown` 或 `?`，不能据此认定节点离线。
- `rooms=2 connections=3x2` 表示本机能看到两个房间，每房三条节点记录，可能包含签发器。它不代表三名玩家，也不验证每个房间实际可达。恢复后应在两端分别检查骨干、房间记录并验证游戏收发。不要因为一台中继的成员数短时变少就重启整个房间。
- 维护前执行 `python3 -IB /opt/et-orbit/current/orbitctl.py backup --apply`。停写后同步保存配置、主库、签发目录和 Web 数据库到 `/opt/et-orbit/backups` 的 root 私有子目录，之后启动并复检。备份含私钥，请另行加密保管并监控磁盘空间。
- 在已安装的 Orbit 0.5.x、0.6.0-dev、0.6.0-dev.2、0.6.0-dev.3 或 0.6.0 上，先备份再从新版本的解压目录执行 `python3 -IB orbitctl.py upgrade --apply`。仅适用于兼容的 Orbit 部署和同一版上游内核，不接受原官方 Web 数据库。升级沿用原有环境文件，缺省的中继策略仍为双协议。管理员可在控制台选择后续新房间的策略。先核对包与原版核心，保存停写备份，再切换 current 链接并健康检查。失败时尝试恢复原版本。保留 previous 和历史版本文件。
- 手动回滚用 `python3 -IB /opt/et-orbit/current/orbitctl.py rollback --apply`。即使当前版本的网关或其他服务已停止，也可以执行。先检查单元归属和上一版文件，再停写、备份并切换程序。继续使用当前数据，不会用旧备份覆盖新成员或撤销记录。不支持跨不兼容数据库结构自动降级。若回到 0.5.x，旧控制台不支持设置新的中继模式，后续升级仍用新版解压目录的命令。旧安装器可能无法识别 0.10.0 的发布路径。
- 更换证书可用 `python3 -IB /opt/et-orbit/current/orbitctl.py renew --cert /root/fullchain.pem --key /root/privkey.pem --apply`。会重启本套 TLS 入口，现有下发连接需要重连。
- 首次启动检查失败会尝试停止本套新服务并保留专用目录。排查后，若配置、用户和单元都已创建，用 `python3 -IB /opt/et-orbit/current/orbitctl.py recover --apply` 恢复。首次引导尚未完成时会重新检查报到密码是否生效，恢复失败会尝试停掉本套服务。未完成的文件准备不应直接覆盖。完整停用用 `systemctl disable --now et-orbit.target`。不要删除原 EasyTier 目录。

