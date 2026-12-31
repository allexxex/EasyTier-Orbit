# EasyTier Orbit 0.11.9 · Linux 部署手册

## 0.11.8 房间网络保护

建议先升级主控，再升级 Windows 客户端。独立中继无需为此升级。沿用 schema 3 和部署格式 2。升级前请备份数据库与配置。

新版设备通过设备入口的 `GET /api/network-guard` 和 `PUT /api/network-guard` 检查并更新自身房间的网络许可。自建反向代理需放行这两个方法。已启用保护的设备只接收检查通过的实例，管理端「等待设备网络检查」表示该设备尚未放行。旧版设备不会被自动切换到该机制。已启用保护的设备若只回退客户端，旧客户端无法核准新增或重新启用的房间。

新建房间时，Windows 管理控制台可以提供当前池内需跳过的网段序号。网页创建仍由管理员规划地址。不要用更换默认池的方式尝试修改既有房间的地址。需要迁移时，请在新池创建房间，验证成员互通后再处理旧房间。

## 一键安装

无域名时可保留自签证书，按[IP 直连步骤](INSTALL.zh-CN.md#无域名直接用-ip)连接。双端口管理端 0.11.0 与此方式兼容，客户端需为 0.11.1 或更新版本。

新装请先看[双脚本安装与配置](INSTALL.zh-CN.md)。在 Debian 13 x86_64 管理机执行 `bash /root/install-orbit.sh`，仅需选择 Web 管理端口与设备接入端口。管理端启动后，在「全局设置」添加中继，在每台目标中继机执行 `bash /root/install-relay.sh`。同一台服务器可各安装一套。

- 双端口模式的设备入口与中继名单保存在管理数据库。证书、报到密码和管理员密码可在面板修改。独立中继使用自己的 `et-orbit-node.service` 和 `/etc/et-orbit-node`，不属于管理机的 `et-orbit.target`。
- 运维工具 `orbitctl.py` 的状态、备份和恢复命令仍可用于新管理端。双端口模式请通过面板换证，独立中继用 `install-relay.sh --status` 检查。备份管理端时还需在各中继机单独保护中继配置。
- 以下静态配置、集成中继、命令行换证和本机体验转公网均属于高级部署。兼容入口 `orbit-hub.run` 仍随完整构建产物提供，详见[旧版操作说明](LEGACY.zh-CN.md)。不要在同一台主机上重复安装两套管理端。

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
tar --no-same-owner --no-same-permissions -xzf et-orbit-0.11.9-linux-amd64.tar.gz
cd et-orbit-0.11.9-linux-amd64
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

## 0.11.6 管理员凭证升级

升级前备份管理服务数据库与配置。新版数据库 schema 3，旧程序不应直接操作升级后的数据库；若需回滚，必须恢复升级前的完整备份。部署时的管理员密码保留为服务器所有者应急凭证（不要分发给普通管理员）。旧有管理员设备不共享或继承这个密码：所有者登录后在设备管理中为其生成独立初始密码。新管理员授权自动生成一个随机初始密码，仅显示一次；首次登录必须修改。密码以 bcrypt 哈希保存，撤销权限或重置仅使对应设备管理会话失效。原有设备报到密码、房间及中继配置保持不变。管理端与客户端应同时更新至 0.11.6；原有独立中继不需更改协议。

## 面板更新

服务器所有者在 Web 管理页的「全局设置 → 面板更新」选择稳定版或公开测试候选版，可检查、立即更新、开启或关闭自动更新。普通管理员和 Windows 管理控制台只读。旧版的命令行自动更新开关已移除。管理操作不会接收自定义下载地址或命令。

- **首次升级**。v0.11.6 及更早主控请先在维护窗口备份配置和数据，下载本版 Linux 主控包并核对 SHA-256。在解压后的目录执行 `python3 -IB orbitctl.py upgrade --apply`。旧更新器可能因数据库独占锁或临时文件执行权限无法完成在线升级，请使用新包内的工具。今后的兼容更新可在面板完成。
- **检查时间**。默认关闭，稳定版通道跳过测试版本。启用后，每天按服务器本地时间 04:15 起随机延迟最多 30 分钟。同机中继正在维护时，主控定时任务最多等待 120 秒。已在旧版启用的定时器保留，首次升级后请核对设置。
- **范围**。面板更新包括 Orbit 主控、Web、网关和本机专用 EasyTier 组件。独立中继由下一节控制。两组都从本项目 GitHub Releases 校验签名及归档。原版 Linux 内核独立查询 EasyTier 官方 GitHub 稳定版，核对 GitHub 的归档 SHA-256 和文件布局，从最近 100 条发行记录中选择兼容的 2.7.x 正式版，最低为 2.7.2。2.7.2 另有内置散列。不会覆盖 /opt/easytier。新安装先用已固定的 2.6.4，首次更新会检查内核。
- **维护窗口**。更新前验证签名和网关，暂停本套服务后核对数据库格式、备份并重启。健康检查失败且数据库版本未变时尝试回退。自动升级仅支持同一数据库版本与部署格式。请在无人联机的时段执行。日志可用 `journalctl -u et-orbit-update.service -n 50` 查询。

网络内核和命令行工具可自动更新。独立的 EasyTier 数据库服务（easytier-web-embed）保持 2.6.4，以兼容现有房间配置下发协议及数据库。Orbit Web 管理面板随主控正常升级。

## 中继更新

使用所有者账号在「全局设置 → 中继更新」查看各节点最近联系时间、程序与内核版本，统一检查或更新、切换通道、取消等待中的任务。每日自动更新默认关闭。开启后每天在主控时间 04:15 后由节点联系主控触发。更新逐台放行，离线任务最长保留 24 小时。若 EasyTier 官方源暂时不可用，节点仍可验证并升级 Orbit 中继程序，保留原有内核。已经进入切换阶段的节点会先完成当前操作。内核切换可能短暂中断该节点，失败时尝试恢复上一版。服务端不会判断游戏是否正在进行。

每台旧中继需要接入一次。首次部署的新节点也要勾选「加入面板统一更新」。

1. 先升级主控。在「部署中继」中为该节点勾选「加入面板统一更新」，导出新的专属配置或生成一次性接入码。不要将新配置交给旧安装器。一个节点只绑定一台机器。妥善保护配置中的凭据。
2. **在已有中继的机器上**使用 root 运行下方命令，选择导入配置或领取接入码。确认原先的游戏和 RPC 端口，如已自定义可加 `--port` 和 `--rpc-port`。按提示输入设备 HTTPS 地址。使用 IP 和自签证书时，需核对主控提供的完整 SHA-256 指纹。输入 INSTALL 确认。

```bash
curl -fsSL --retry 3 https://raw.githubusercontent.com/allexxex/EasyTier-Orbit/main/scripts/install-relay.sh -o /root/install-relay.sh && bash /root/install-relay.sh --update
```

3. 在面板确认节点在线。中继每隔约 60–80 秒主动联系设备入口，不需要开放新的管理端口。自有反向代理须允许 `POST /api/relay/heartbeat`，并转发 Authorization。首次绑定须在签发凭据后 24 小时内完成，接入码本身有效期更短。离线安装或未绑定节点不会参与统一更新。若更换了固定指纹的服务器证书，需核验并重新绑定。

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
- 双端口安装在面板「全局设置 → TLS 证书」换证。旧版静态部署才使用 `python3 -IB /opt/et-orbit/current/orbitctl.py renew --cert /root/fullchain.pem --key /root/privkey.pem --apply`。此命令会重启本套 TLS 入口，现有下发连接需要重连。
- 首次启动检查失败会尝试停止本套新服务并保留专用目录。排查后，若配置、用户和单元都已创建，用 `python3 -IB /opt/et-orbit/current/orbitctl.py recover --apply` 恢复。首次引导尚未完成时会重新检查报到密码是否生效，恢复失败会尝试停掉本套服务。未完成的文件准备不应直接覆盖。完整停用用 `systemctl disable --now et-orbit.target`。不要删除原 EasyTier 目录。

