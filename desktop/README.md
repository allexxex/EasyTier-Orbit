# EasyTier Orbit 0.8.0

Windows x64 便携预发布版。程序未签名，建议先在独立测试环境中使用。需要已安装 Microsoft Edge WebView2 和 Visual C++ x64 运行库。请完整解压后运行。

本版不附带 EasyTier 内核、网络驱动或安装器，不提供后台服务和在线更新。曾使用 Orbit 的电脑可能自动恢复此前的连接。若要避免重连，请先在旧版断开全部服务器，再从托盘退出旧版。

## 仅管理服务器

直接运行 `easytier-orbit.exe`。添加服务器时可只填写管理地址，登录后在客户端内管理房间、成员、中继和设备。请核对当前服务器再提交变更。

## 加入虚拟局域网

1. 从 [EasyTier 官方 2.7.2 发布页](https://github.com/EasyTier/EasyTier/releases/tag/v2.7.2) 取得 Windows x86_64 包并解压。找到直接包含 `easytier-core.exe`、`Packet.dll` 和 `wintun.dll` 的文件夹。
2. 在解压后的 Orbit 目录打开 PowerShell。将下方示例路径换成上一步找到的本地绝对路径。

```powershell
.\Import-Core.ps1 -Source 'D:\Downloads\easytier-windows-x86_64'
```

3. 看到 `PASS` 后运行 `easytier-orbit.exe`。若虚拟网卡缺少权限，请先核对文件来源和 SHA-256，再以管理员身份运行。也可以手工把三个文件复制到与主程序同级的 `core` 文件夹，客户端启动内核前会校验文件。
4. 填写管理员提供的 **设备接入地址**，例如 `https://rooms.example.org`，不要附加路径。若服务器要求报到密码，请按提示输入。报到成功后再用房间号和可选的房间密码加入，也可以等待管理员分配。
5. 房间显示虚拟 IP 后即可测试互通。对端系统防火墙、房间访问规则和游戏监听端口也会影响结果。

设备接入地址与管理地址分别配置。此客户端需要 Orbit 配套后端，不能直接填写普通 EasyTier 中继或原生配置链接。连接远程服务器应使用 HTTPS。数字回环 HTTP 仅供本地测试。

## 退出与反馈

关闭窗口会隐藏到托盘。要停止连接，请使用设置中的断开功能或从托盘退出。设备身份按接入地址存入 Windows 凭据管理器，移除列表项不等于吊销服务器端授权。

在设置中打开网络诊断，可查看不同服务器的状态和导出诊断摘要。提交 [Issue](https://github.com/allexxex/EasyTier-Orbit/issues) 前请自行复核内容，不要公开密码、房间号、令牌、设备标识、私人地址或完整配置。

这是独立项目，与 EasyTier 官方发行版分开维护。第三方材料见压缩包内的 `notices` 文件夹。

## Orbit 许可证

以下许可适用于 Orbit 自有代码。EasyTier 内核、Wintun 和其他第三方组件分别按其原有许可提供。

```text
MIT License

Copyright (c) 2026 allexxex

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
