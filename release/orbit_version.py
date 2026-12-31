"""Prepare a preview in a disposable checkout. Never create refs or publish."""
import argparse
import hashlib
import io
from pathlib import Path
import re
import zipfile


ORBIT = re.compile(r"0\.11\.(?:0|[1-9][0-9]{0,2})")
UPSTREAM = re.compile(r"2\.7\.(?:[2-9]|[1-9][0-9]{1,2})")
NOTICES = "THIRD-PARTY-NOTICES.zip"
MATERIALS = (NOTICES, "SHA256SUMS", "dependencies.csv")
REPO = "https://github.com/allexxex/EasyTier-Orbit"

# Require exact, unique anchors. Do not change old migration instructions,
# release notes, unrelated Cargo packages, fixtures or previous checksums.
ANCHORS = {
    "backend/internal/rooms/hub_update.go": ('const hubVersion = "{v}"',),
    "deploy/pack.py": ('if base != "{v}":',),
    "desktop/package.json": ('"version": "{v}"',),
    "desktop/src-tauri/tauri.conf.json": ('"version": "{v}"',),
    "desktop/src-tauri/Cargo.toml": ('name = "easytier-orbit"\nversion = "{v}"',),
    "desktop/src-tauri/Cargo.lock": ('name = "easytier-orbit"\nversion = "{v}"',),
    "desktop/src/health.ts": ("export const version = '{v}'",),
    "desktop/README.md": ("# EasyTier Orbit {v}\n",),
    "deploy/INSTALL.zh-CN.md": ("# EasyTier Orbit {v} ", "Orbit-Hub-{v}-Xshell.zip"),
    "deploy/START.zh-CN.txt": ("EasyTier Orbit {v} ",),
    "deploy/README.md": ("# EasyTier Orbit {v} ", "et-orbit-{v}-linux-amd64.tar.gz",
                         "cd et-orbit-{v}-linux-amd64\n"),
    "README.md": ("deploy/dist/{v}/", "Orbit-Hub-{v}-Xshell.zip"),
}


def release_notes(version: str, upstream: str) -> str:
    base = f"{REPO}/releases/download/v{version}"
    return f"""**[Windows 安装版]({base}/EasyTier-Orbit-{version}-Setup-x64.exe)** · [便携版]({base}/EasyTier-Orbit-{version}-win-x64.zip) · [主控升级包]({base}/et-orbit-{version}-linux-amd64.tar.gz) · [校验清单]({base}/SHA256SUMS)

### Windows 安装前检查

- **安装版**含 WebView2 Evergreen x64 离线安装程序。系统已有 WebView2 时会跳过安装，缺少时自动补装。
- **便携 ZIP** 不含 WebView2。请完整解压后运行，缺少时先安装 [WebView2 Evergreen x64](https://developer.microsoft.com/microsoft-edge/webview2/#download)。
- **两种版本均不含 VC++ x64**，已有运行库时无需重复安装。如果安装器提示缺少运行库，或启动时找不到 `VCRUNTIME140.dll`、`VCRUNTIME140_1.dll`，请安装微软的 [Visual C++ v14 x64](https://aka.ms/vc14/vc_redist.x64.exe)，再点「重试」或重新启动客户端。离线电脑请提前下载。

[微软说明](https://learn.microsoft.com/zh-cn/microsoft-edge/webview2/concepts/distribution)指出，Windows 11 自带 WebView2，大多数 Windows 10 设备也已安装。精简、长期离线或受组织策略限制的系统可能缺少它。Windows 版本不能保证已装 [VC++ 运行库](https://learn.microsoft.com/zh-cn/cpp/windows/latest-supported-vc-redist)。Debian 主控和中继均不需要这两项。

### EasyTier 内核更新

本次公开测试版跟进 [EasyTier v{upstream}](https://github.com/EasyTier/EasyTier/releases/tag/v{upstream})。Windows 安装版和便携版内置此次更新的内核。Linux 主控和已绑定的中继通过 Web 面板检查并更新兼容内核。为兼容现有房间和数据库，easytier-web-embed 保持 2.6.4。

### 如何升级

- 已使用 Orbit v0.11.8 或更高版本时，请在客户端选择「含公开测试版」，在 Web 面板选择「公开测试候选版」。客户端在断开全部连接后安装，服务器切换内核可能短暂中断连接。
- 更早版本请先备份，再按[主控和中继迁移指南]({REPO}/blob/v{version}/deploy/README.md#面板更新)操作。旧客户端需手动升级一次。
- 主控、中继和 Windows 更新清单均使用 Ed25519 签名。Windows 安装器尚无 Authenticode 代码签名。
"""


def prepare(root: Path, version: str, upstream: str, *, reserved=()) -> list[str]:
    """Advance only Orbit metadata. The caller separately validates dependencies and core pins."""
    root = root.resolve(strict=True)

    def path(name):
        p = root / name
        if p.is_symlink() or p.resolve() != p:
            raise ValueError("linked release path: " + name)
        return p

    def read(name):
        return path(name).read_text(encoding="utf8")

    current = read("deploy/VERSION").strip()
    if not (ORBIT.fullmatch(current) and ORBIT.fullmatch(version)
            and [*reserved, version] == [f"0.11.{i}" for i in range(
                int(current.split(".")[-1]) + 1, int(version.split(".")[-1]) + 1)]):
        raise ValueError("expected the next Orbit 0.11 patch")
    if not UPSTREAM.fullmatch(upstream):
        raise ValueError("unsupported upstream release")
    notes = f"release/v{version}.md"
    dest = f"release/materials/{version}"
    if path(notes).exists() or path(dest).exists():
        raise ValueError("candidate materials already exist")

    texts = {"deploy/VERSION": version + "\n", "release/channel": "preview\n",
             "release/title": f"跟进 EasyTier v{upstream} 内核更新\n",
             notes: release_notes(version, upstream)}
    for name, anchors in ANCHORS.items():
        content = read(name)
        for anchor in anchors:
            needle = anchor.format(v=current)
            if content.count(needle) != 1:
                raise ValueError("inconsistent Orbit version in " + name)
            content = content.replace(needle, anchor.format(v=version))
        texts[name] = content

    # The legacy promotion utility accepts an explicit list of supported versions.
    promotion = read("deploy/promote.py")
    anchor = f', "{current}")\n    require(ctl.VERSION in versions'
    if promotion.count(anchor) != 1 or f'"{version}"' in promotion:
        raise ValueError("unexpected promotion allowlist")
    texts["deploy/promote.py"] = promotion.replace(anchor, f', "{current}", "{version}")\n    require(ctl.VERSION in versions')
    texts["README.md"] = re.sub(
        rf"(?m)^本分支的 \[v{re.escape(current)} 说明\].*$",
        f"本分支的 [v{version} 说明](release/v{version}.md) 介绍 EasyTier v{upstream} 内核更新。首页下载链接将在发布审批通过后切换。",
        texts["README.md"])
    ignore = read(".gitignore")
    allow = f"!{dest}/{NOTICES}"
    if allow not in ignore.splitlines():
        texts[".gitignore"] = ignore.rstrip("\n") + "\n" + allow + "\n"

    # The Orbit inventory deliberately excludes the separately distributed
    # upstream source and driver. A core-only update keeps this archive byte exact.
    data = {f: path(f"release/materials/{current}/{f}").read_bytes() for f in MATERIALS}
    digest = hashlib.sha256(data[NOTICES]).hexdigest()
    if data["SHA256SUMS"] != f"{digest}  {NOTICES}\n".encode():
        raise ValueError("third-party notices checksum mismatch")
    with zipfile.ZipFile(io.BytesIO(data[NOTICES])) as archive:
        if archive.read("dependencies.csv") != data["dependencies.csv"]:
            raise ValueError("third-party inventory differs from archive")
    output = {k: v.encode("utf8") for k, v in texts.items()}
    output.update({f"{dest}/{name}": value for name, value in data.items()})
    files = [(path(k), value) for k, value in output.items()]
    path(dest).mkdir()
    for target, value in files:
        target.write_bytes(value)
    return sorted(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version", help="next Orbit version without the v prefix")
    parser.add_argument("upstream", help="compatible EasyTier version without the v prefix")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    print("\n".join(prepare(args.root, args.version, args.upstream)))
