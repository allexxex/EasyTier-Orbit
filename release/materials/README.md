# EasyTier Orbit 0.6.0 第三方材料

本目录对应 Linux amd64 服务端、内嵌 Web 管理端和 Windows x64 客户端。阅读 dependencies.csv 时，可按 consumer 筛选使用组件，按 notice_directory 查找随包文本。表格为 UTF-8，作用域包名前的单引号用于电子表格安全显示。

## 清单范围

- Go 使用 Linux amd64、关闭 CGO 的 et-rooms 与 orbit-edge 生产依赖图。Go 许可名称通过模块根目录文本识别，额外授权和第三方说明以原文为准。stdlib/go 包含工具链自身的授权说明和内置依赖的许可文件。
- 两个前端沿已安装、与 pnpm 锁文件版本一致的生产依赖递归收集，包含必需的同伴依赖。两个前端的相同版本合并列出。开发工具不在此图中。构建时可能消去未使用的代码。
- Windows 使用 Cargo.lock 锁定版本，在 x86_64-pc-windows-msvc 目标下读取 Cargo 依赖树。normal 为正常依赖边且排除过程宏的可达集合。build or proc macro 表示其余构建依赖和过程宏。该清单保守覆盖构建过程，不用于断定每个包均已链接进成品。source_sha256 是 Cargo.lock 中的下载包校验值。stdlib/rust 含标准库版权清单和许可文本。
- WebView2LoaderStatic.lib 来自 webview2-com-sys 的 x64 目录，已按 SHA-256 与 Microsoft.Web.WebView2 1.0.3650.58 交叉核对。微软原始 LICENSE 和 NOTICE 文件位于 nuget/Microsoft.Web.WebView2-1.0.3650.58。实际 WebView2 Runtime 由 Windows 环境提供。
- sources 保存声明 MPL-2.0 的 Rust 依赖的完整原始 .crate 源码包。可用支持 tar.gz 的归档工具展开，逐个文件的 SHA-256 收录在归档根目录的 SHA256SUMS 中。
- EasyTier 原版内核及配套工具、Packet.dll 和 wintun.dll 由用户另行提供。此处不含任何这些文件或其授权材料，也不包括操作系统、编译器及 SDK 全部组件。

## 文本证据与复核范围

- package 表示依赖包附带的原文，toolchain 表示随工具链提供的文件。
- upstream commit 表示从该版本 .crate 内的 .cargo_vcs_info.json 指向的源码提交取得原文。package + upstream commit 表示同时保留包内和上游文件。归档根目录 upstream.csv 逐项记录源文件链接、提交、归档路径及 SHA-256。微软 SDK 与 Rust 绑定库分别记录。
- metadata + reference 表示该版本的包及对应源码树中均未找到完整独立许可文本。归档保留可核实的版权或许可声明，reference_texts 仅指向通用条款。以下四项需在公开分发前复核。本清单用于工程盘点，不作法律合规结论。

| 依赖及核对的源码树 | 依据 |
| --- | --- |
| [convert_case 0.4.0](https://github.com/rutrum/convert-case/tree/300d9eef9e8c970e15f324afbc3df8b6a4ebbf71) | 包内提交记录及 Cargo.toml 的 MIT 声明，未补写作者版权行。 |
| [fxhash 0.2.1](https://github.com/cbreeden/fxhash/tree/537570af68de22d2f4bbdd5bee5d6e07268e6f42) | 无包内提交记录，按原始 Cargo.toml 和 lib.rs 内容与该提交核对，保留源码头部。 |
| [mac 0.1.1](https://github.com/reem/rust-mac/tree/66afc663b68a65633ea165c742b5a9c6734581c2) | 无包内提交记录，按 Cargo.toml 和 src/lib.rs 内容与该提交核对，保留 README 的许可段落。 |
| [siphasher 0.3.11](https://github.com/jedisct1/rust-siphash/tree/55ff379462517d8ec790bd9ce5382d2a1c364ee0) | 包内提交记录及 COPYING 内的版权、许可选择和条款链接。 |

## 本地复现

源码中的 release/materials/collect.py 仅使用 Python 3.11 以上标准库。本地需备好锁文件对应的 pnpm 依赖树、Go 模块缓存、Cargo 缓存、Rust 标准库文档和 完整的 release/materials/vendor 目录（内含微软原文及指定源码提交的上游文件与校验清单）。脚本以离线模式查询依赖，不安装依赖、启动应用或下载软件。若依赖锁定版本、工具链文档或缓存改变，需要重新检查输出。使用同一 Python 和 zlib 版本可比较压缩包的字节一致性。

```text
python -IB release/materials/collect.py
python -IB release/materials/collect.py --check
```
