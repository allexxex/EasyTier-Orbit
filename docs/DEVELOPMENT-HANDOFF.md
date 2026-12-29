# EasyTier Orbit 开发交接（供 Codex 继续开发）

## 当前交接目标

- 项目：EasyTier Orbit，独立的虚拟局域网房间化管控客户端与 Linux 主控。GitHub: https://github.com/allexxex/EasyTier-Orbit ，开发分支 dev/0.11。
- 0.11.5 已发布签名更新候选版；0.11.6 增加面板直接操作。预发布版本不能当作经真实公网验证的稳定版。生产主控和中继未由开发者自动部署。
- 当前工作重点是权限边界和真实部署测试，不要用 UI 状态掩盖网络失败。原有 EasyTier、其他 VPN、系统路由和中继私人网络须保持不变。

## 架构和关键文件

- backend/cmd/et-rooms、backend/internal/rooms：Go 控制平面、SQLite 状态、房间、设备注册、管理员认证与更新 API。backend/internal/webui/dist 是 Vite 编译的 Web，嵌入 et-rooms；不要直接编辑生成的 dist。
- backend/cmd/orbit-edge：管理 HTTPS 与设备 HTTPS/WSS 入口隔离。设备端不可访问管理接口。
- web/src：Vue Web 面板。HubUpdatePanel.vue 为主控更新操作。desktop/src：独立 Vue 客户端；desktop/src-tauri：Rust/Tauri Windows 宿主，service/admin.rs 管理代理、service/identity.rs Windows 凭据、versions.rs/catalog.rs 内核版本与独立更新。
- deploy/orbitctl.py 管理 Linux 安装、备份、升级和回滚；deploy/hub_update.py 为受限、签名 GitHub 更新器和 root 本机控制接口。deploy/pack.py 构建 Linux tar、主控/中继脚本、Xshell kit。独立中继使用 standalone.py 和自己的 service。
- release/sign-hub.mjs 用维护者 Ed25519 签名 Linux 清单。公钥固定；绝不可把私钥、令牌、部署密码、真实设备配置或生产数据提交或上传。生产签名由有权维护者从本机安全存储提供；CI 只构建/验证，不应自动发布未签名或不完整的 release。

## 关键认证及网络约束

- 0.11.4 起设备管理员独立凭证，随机初始密码仅授权/重置响应返回，bcrypt 哈希保存，首次强制改密，普通设备管理员不拥有服务器所有者权限。旧管理员由所有者重新生成初始密码。Windows 记住正式密码使用按服务器/设备/证书隔离的 Credential Manager。
- 更新仅允许 owner session。Go 只接受 action=check/apply/enable/disable 与 channel=stable/preview，严格拒绝 extra fields。Unix socket root:et-orbit 0660，root worker 验证 SO_PEERCRED，并重新解析固定白名单。没有 shell、任意 URL、路径、版本、自定义文件或 root 令牌输入。主控更新使用全局安装锁，确认后后台执行，先签名/哈希/归档校验再备份并停止 Orbit 自身服务。原版 EasyTier 服务必须不受影响。
- 自动更新定时器默认关闭，在服务器本地 04:15 后检查。0.11.6 deployment_format=2，因为要首次手动安装 socket 单元。未来发布若改变 root 单元协议、DB schema 或安装布局，不得沿用不兼容签名格式；提供明确人工迁移路径。SQLite schema=3，自 0.11.4 起；跨 schema 回滚不能直接换二进制，需先保护备份。
- 内置 Windows EasyTier 开发构建固定提交 2a1d058095a2dc265343efb611beaace529c5f2d 与签名 Wintun，无 Npcap/Packet.dll/WinDivert；上游对应源码、GPL/LGPL、Wintun 许可随包。内核与 Orbit 主程序版本独立，自动内核更新 opt-in，兼容稳定版校验后仅断开时切换。用户接受将来的内核更新依赖 GitHub。
- 房间虚拟 IP 必须严格匹配管理端分配，不要落回 EasyTier 默认 DHCP。独立 TUN 名称；保留物理局域网、原版 EasyTier、其他 VPN。中继维护最后一台不可开启；无 RTT 观测不表示离线。预留网络名限额暂不改。

## 构建和测试

1. Web 在 web 目录执行 pnpm install --frozen-lockfile、pnpm run build、pnpm run test；生产构建写入 backend/internal/webui/dist。
2. 后端在 backend 目录 go test ./...，测试使用临时 SQLite 与模拟网络，不使用生产服务器。仓库根 python -IB -m unittest discover -s deploy/tests，python -IB deploy/pack.py 生成 deploy/dist/版本。Linux 安装目标 Debian 13 amd64。
3. Windows：在 desktop 目录 pnpm install --frozen-lockfile、node node_modules/vue-tsc/bin/vue-tsc.js --noEmit、node node_modules/vite/bin/vite.js build、cargo test --release --locked --offline --manifest-path src-tauri/Cargo.toml。release/materials/collect.py --desktop 生成依赖说明。执行 desktop/scripts/prepare-bundle.ps1 并将 ORBIT_CORE_BUNDLE_DIR 指向已校验的 bundle；desktop/scripts/build.ps1 -FrontendBuilt 生成便携包。desktop/installer/lite.py --nsis 已核验的 NSIS 3.11 ZIP 生成安装版。desktop/tests/package.ps1 -ArchiveOnly、desktop/tests/lite.ps1 -NsisZip … -SevenZip … 验证精确文件清单及校验值。
4. UI 离线回归：web/tests/setup.mjs、web/tests/ui.mjs、web/tests/admin-accounts.mjs；desktop/tests/multi.mjs 需要先构建 showcase。真实公网双端、Linux systemd socket 与安装升级的现场验证必须明确记录实测状态，不能仅凭模拟测试宣称通过。
5. 文件封存：历史发行目录不覆写。Windows 目录 desktop/release/版本/publish；Linux 目录 deploy/dist/版本。版本更新必须同步 desktop/package.json、tauri.conf.json、Cargo.toml、Cargo.lock 的 easytier-orbit 包、src/health.ts、deploy/VERSION、pack.py 版本检查、Go hubVersion、发行说明及第三方依赖材料。源代码 commit 后推 dev/0.11，不擅自合并 main；新 tag 使用 vX.Y.Z。

## 发布

- 先验证归档、安装包、所有校验值，签名清单 release/sign-hub.mjs archive preview hub-update.json（Ed25519 私钥通过 stdin，禁止写入源码、终端日志或 GitHub）。
- GitHub Release 为 pre-release，上传精简附件：Windows Lite、便携 ZIP、Linux tar、install-orbit.sh、install-relay.sh、Xshell kit、hub-update.json、SHA256SUMS、对应上游源码、第三方声明。附件解释写在 Release 正文内。上传后核对 GitHub 返回的每个资产 SHA-256 及大小，再公开。不能覆盖历史标签或文件。
- 0.11.5 的源 commit 4edcb9b，公开链接：https://github.com/allexxex/EasyTier-Orbit/releases/tag/v0.11.5 。新版本使用新的 commit/tag。升级前明确备份并保留现场恢复路径。
- 后续优先：在隔离 Debian 13 VM 做真实安装、root socket 激活、owner-only 验证、签名更新/重启/失败恢复；再做两台真实 Windows 设备公网联机、不同 LAN 和中继 RTT。若 GitHub 不可达，下载失败不应影响当前线上主控。

注意：本文件不包含真实服务器地址、设备 ID、密码、密钥或个人配置。不要从源码里寻找、生成或恢复用户真实密码。


## 0.11.6 实际验收记录

- Go 全量测试通过，包含普通管理员、未认证用户、设备入口和额外命令/URL 被拒绝的测试。
- Rust 63 项单元测试通过（9 项需专用环境的测试未运行）；部署 Python 70 项测试，2 项按现有条件跳过；签名及本地控制协议专项 8 项通过。
- 生产 Web 包离线 Chromium 验证所有者检查、选择通道、开启/关闭更新、立即更新二次确认；普通管理员仅显示只读状态。
- 未在生产 Debian systemd 和真实公网环境安装/升级；上线前应在隔离 Debian 13 机器验证 socket 激活及实际代理升级回退。此次仍是公开测试候选版。
- 本地维护者的专用交接补充位于项目根的 HANDOVER.md（按 .gitignore 不公开），记录安全签名操作的环境位置与命令；不含密钥内容。
