"""Build a per-user installer with the pinned WebView2 offline redistributable."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
DESKTOP = HERE.parent
NSIS_PIN = "c7d27f780ddb6cffb4730138cd1591e841f4b7edb155856901cdf5f214394fa1"
WEBVIEW = "MicrosoftEdgeWebView2RuntimeInstallerX64.exe"
FILES = ("easytier-orbit.exe", "Import-Core.ps1", "README.md",
         "notices/THIRD-PARTY-NOTICES.zip", "notices/vue.txt", "notices/lucide-vue.txt",
         "notices/fontsource-variable-inter.txt", "notices/tauri-api-MIT.txt",
         "notices/tauri-api-APACHE.txt",
         "bundled-core/easytier-core.exe",
         "bundled-core/wintun.dll",
         "notices/EasyTier-2a1d058-source.tar.gz",
         "notices/EasyTier-Bundled-README.txt",
         "notices/EasyTier-Bundled-SHA256SUMS",
         "notices/EasyTier-GPL-3.0.txt",
         "notices/EasyTier-LGPL-3.0.txt",
         "notices/EasyTier-Wintun-LICENSE.txt")
LICENSES = {"notices/nsis.txt": "COPYING", "notices/nsis-modern-ui-2.txt": "Docs/Modern UI 2/License.txt"}


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def build(nsis, output, runtimes):
    version = json.loads((DESKTOP / "package.json").read_text(encoding="utf-8"))["version"]
    if (not re.fullmatch(r"(?:0|[1-9][0-9]{0,4})(?:\.(?:0|[1-9][0-9]{0,4})){2}", version)
            or max(map(int, version.split("."))) > 65535):
        raise ValueError("invalid application version")
    if output and not re.fullmatch(re.escape(version) + r"(?:-[A-Za-z0-9_-]+)?", output):
        raise ValueError("invalid release directory")
    if digest(nsis) != NSIS_PIN:
        raise ValueError("NSIS 3.11 archive digest mismatch")
    root = DESKTOP / "release" / (output or version)
    portable = root / f"EasyTier-Orbit-{version}-win-x64.zip"
    name = f"EasyTier-Orbit-{version}-Setup-x64.exe"
    pins = json.loads((HERE / "runtimes.json").read_text(encoding="utf8"))
    if set(pins) != {WEBVIEW} or {p.name for p in runtimes.iterdir()} != {WEBVIEW}:
        raise ValueError("expected only the WebView2 x64 offline installer")
    runtime = runtimes / WEBVIEW
    if not runtime.is_file() or runtime.is_symlink() or runtime.stat().st_size != pins[WEBVIEW]["bytes"]:
        raise ValueError("invalid WebView2 installer")
    line = f"{digest(portable)}  {portable.name}"
    if (root / "SHA256SUMS").read_text(encoding="ascii").strip() != line:
        raise ValueError("portable checksum mismatch")
    publish = root / "publish"
    if publish.exists():
        raise FileExistsError("publish directory already exists")
    with tempfile.TemporaryDirectory(prefix="orbit-lite-") as temp:
        work = Path(temp)
        with zipfile.ZipFile(nsis) as z:
            z.extractall(work)
        tools = work / "nsis-3.11"
        # Validate the private copy that makensis will actually embed.
        shutil.copyfile(runtime, work / WEBVIEW)
        if digest(work / WEBVIEW) != pins[WEBVIEW]["sha256"]:
            raise ValueError("WebView2 offline installer digest mismatch")
        payload = work / "payload"
        (payload / "notices").mkdir(parents=True)
        (payload / "bundled-core").mkdir()
        with zipfile.ZipFile(portable) as z:
            if sorted(z.namelist()) != sorted("EasyTier-Orbit/" + n for n in FILES):
                raise ValueError("unexpected portable archive")
            for n in FILES:
                (payload / n).write_bytes(z.read("EasyTier-Orbit/" + n))
        for dest, src in LICENSES.items():
            shutil.copyfile(tools / src, payload / dest)
        sizes = 0
        install = []
        for n in (*FILES, *LICENSES.keys()):
            path = Path(n)
            sizes += (payload / n).stat().st_size
            sub = "" if path.parent == Path(".") else "\\" + str(path.parent)
            install.extend([f'SetOutPath "$INSTDIR.${{VERSION}}.installing{sub}"', "IfErrors failed",
                            f'File "payload\\{path}"', "IfErrors failed"])
        (work / "files.nsh").write_text("\n".join(install) + "\n", encoding="ascii")
        # Back up the executable first and publish it last. Independent bit
        # masks also support repairing originally missing files on rollback.
        owned = [str(Path(n)) for n in (*FILES, *LICENSES.keys(), "Uninstall.exe")]
        if len(owned) > 30:
            raise ValueError("too many entries for NSIS transaction masks")
        for op in ("SaveOld", "Publish", "Restore", "Clean"):
            entries = list(enumerate(owned))
            if op in ("Publish", "Restore"):
                entries.reverse()
            commands = [f'!insertmacro {op} "{name}" {1 << i}' for i, name in entries]
            (work / (op + ".nsh")).write_text("\n".join(commands) + "\n", encoding="ascii")
        (work / "version.nsh").write_text(
            f'!define VERSION "{version}"\n!define KIB {(sizes + 1023) // 1024}\n', encoding="ascii")
        shutil.copyfile(DESKTOP / "src-tauri/icons/icon.ico", work / "orbit.ico")
        shutil.copyfile(HERE / "lite.nsi", work / "lite.nsi")
        env = os.environ.copy()
        for key in ("NSISDIR", "NSISCONFDIR"):
            env.pop(key, None)
        subprocess.run([str(tools / "makensis.exe"), "/NOCONFIG", "/V2", "/WX", "/INPUTCHARSET",
                        "UTF8", "lite.nsi"], check=True, cwd=work, env=env,
                       stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        with tempfile.TemporaryDirectory(dir=root, prefix="lite-") as out:
            staging = Path(out) / "publish"
            staging.mkdir()
            shutil.copyfile(work / "OrbitBuilt.exe", staging / name)
            shutil.copyfile(portable, staging / portable.name)
            if digest(staging / portable.name) != line.split()[0]:
                raise ValueError("portable package changed")
            manifest = line + "\n" + digest(staging / name) + "  " + name + "\n"
            (staging / "SHA256SUMS").write_bytes(manifest.encode("ascii"))
            staging.rename(publish)
        print(manifest, end="")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--nsis", type=Path, required=True, help="pinned NSIS 3.11 ZIP")
    parser.add_argument("--runtimes", type=Path, required=True, help="verified fetch-runtimes.ps1 output directory")
    parser.add_argument("--output", help="existing portable release directory name")
    args = parser.parse_args()
    build(args.nsis, args.output, args.runtimes)
