"""Exercise the Windows installer in an isolated, disposable Windows profile.

Only the NSIS source copy under the test directory is compiled. Both app
versions are tiny inert PE fixtures. The mock WebView2 installer can only
write a version string under a disposable HKCU key. No real runtime is used.
"""
import argparse
from contextlib import contextmanager, redirect_stdout
import ctypes
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from uuid import uuid4
import winreg
import zipfile

DESKTOP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DESKTOP / "installer"))
import lite

OLD, NEW = "0.11.9", "0.11.10"
VIEW = winreg.KEY_WOW64_64KEY
HKCU = winreg.HKEY_CURRENT_USER
APP = "easytier-orbit.exe"
WEBVIEW = "MicrosoftEdgeWebView2RuntimeInstallerX64.exe"
WEB_VERSION = "159.0.4402.78"
HIDDEN = dict(creationflags=subprocess.CREATE_NO_WINDOW, stdin=subprocess.DEVNULL, timeout=60)


def redirect(root, keys):
    """Replace all writable shell folders, registry roots and mutexes before compiling."""
    lite.DESKTOP = root / "desktop"
    lite.HERE = lite.DESKTOP / "installer"
    lite.HERE.mkdir(parents=True)
    icon = Path("src-tauri/icons/icon.ico")
    (lite.DESKTOP / icon.parent).mkdir(parents=True)
    shutil.copyfile(DESKTOP / icon, lite.DESKTOP / icon)
    origin = DESKTOP / "installer"
    source = (origin / "lite.nsi").read_text(encoding="utf8")
    for key, subkey in keys.items():
        source, count = re.subn(rf'^!define {key} "[^"]+"', lambda _: f'!define {key} "{subkey}"',
                                source, flags=re.M)
        assert count == 1, f"missing installer redirection: {key}"
    detect_vc = '''Function DetectVC
  SetRegView 64
  ReadRegDWORD $VCReady HKCU "${EDGEKEY}" "VCReady"
FunctionEnd'''
    source, count = re.subn(r"^Function DetectVC\s*\n.*?^FunctionEnd\b", lambda _: detect_vc,
                            source, flags=re.M | re.S)
    assert count == 1 and "Microsoft\\EdgeUpdate" not in source
    # Silent tests must never start a browser, even if a prompt regresses.
    source = re.sub(r"^[ \t]*ExecShell\b[^\n]*", "  Abort", source, flags=re.M | re.I)
    for token in ("$LOCALAPPDATA", "$SMPROGRAMS", "EasyTierOrbitLiteInstaller",
                  "io.etorbit.desktop-sim"):
        assert token in source, f"missing installer redirection: {token}"
    replacements = {
        "$LOCALAPPDATA": str(root / "Local"),
        "$SMPROGRAMS": str(root / "Menu"),
        "EasyTierOrbitLiteInstaller": root.name + "-installer",
        "io.etorbit.desktop-sim": root.name + "-client",
    }
    for path in [origin / "lite.nsi", *origin.glob("*.nsh")]:
        text = source if path.name == "lite.nsi" else path.read_text(encoding="utf8")
        for token, fake in replacements.items():
            text = text.replace(token, fake)
        assert all(s not in text for s in (*replacements, r"Software\Microsoft\Windows\CurrentVersion",
                                            r"Software\EasyTierOrbit", "$APPDATA", "$PROGRAMFILES"))
        (lite.HERE / path.name).write_text(text, encoding="utf8")


def compile_fixture(root, script):
    (root / "fixture.nsi").write_text(script, encoding="ascii")
    env = {k: v for k, v in os.environ.items() if k not in ("NSISDIR", "NSISCONFDIR")}
    subprocess.run([root / "nsis-3.11/makensis.exe", "/NOCONFIG", "/WX", "/V2", "fixture.nsi"],
                   cwd=root, env=env, check=True, **HIDDEN)


def build_runtime(root, edge):
    runtimes = root / "runtimes"
    runtimes.mkdir()
    runtime = runtimes / WEBVIEW
    compile_fixture(root, f"""Unicode true
RequestExecutionLevel user
SilentInstall silent
OutFile "runtimes\\{WEBVIEW}"
VIProductVersion "1.0.0.0"
VIAddVersionKey "ProductName" "Orbit offline runtime test fixture"
VIAddVersionKey "FileDescription" "Mock runtime"
VIAddVersionKey "FileVersion" "1.0.0.0"
VIAddVersionKey "LegalCopyright" "Orbit test"
Section
  SetRegView 64
  ReadRegDWORD $0 HKCU "{edge}" "FailRuntime"
  StrCmp $0 "0" install
  StrCmp $0 "2" done
  SetErrorLevel 17
  Quit
  install:
  WriteRegStr HKCU "{edge}" "pv" "{WEB_VERSION}"
  done:
SectionEnd
""")
    lock = {WEBVIEW: dict(sha256=lite.digest(runtime), bytes=runtime.stat().st_size,
                          url="https://example.invalid/" + WEBVIEW,
                          fileVersion="1.0.0.0", runtimeVersion=WEB_VERSION)}
    (lite.HERE / "runtimes.json").write_text(json.dumps(lock), encoding="ascii")
    return runtimes


def build(root, nsis, version, runtimes):
    # Use the pinned NSIS compiler itself to produce a non-launching app
    # fixture with an actual four-part PE file version, not a text stub.
    script = f"""Unicode true
RequestExecutionLevel user
SilentInstall silent
OutFile "{APP}"
VIProductVersion "{version}.0"
VIAddVersionKey "ProductName" "EasyTier Orbit"
VIAddVersionKey "FileDescription" "EasyTier Orbit"
VIAddVersionKey "FileVersion" "{version}"
VIAddVersionKey "ProductVersion" "{version}"
VIAddVersionKey "LegalCopyright" "Orbit test"
Section
SectionEnd
"""
    compile_fixture(root, script)
    (lite.DESKTOP / "package.json").write_text(json.dumps(dict(version=version)), encoding="ascii")
    release = lite.DESKTOP / "release" / version
    release.mkdir(parents=True)
    portable = release / f"EasyTier-Orbit-{version}-win-x64.zip"
    files = {name: (root / APP).read_bytes() if name == APP else f"{name} {version}".encode()
             for name in lite.FILES}
    with zipfile.ZipFile(portable, "w") as archive:
        for name, data in files.items():
            archive.writestr("EasyTier-Orbit/" + name, data)
    (release / "SHA256SUMS").write_text(f"{lite.digest(portable)}  {portable.name}\n", encoding="ascii")
    with redirect_stdout(io.StringIO()):
        lite.build(nsis, None, runtimes)
    setup, = (release / "publish").glob("*.exe")
    return setup, files


@contextmanager
def locked(path):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.restype = ctypes.c_void_p
    handle = create(str(path), 0x80000000, 1, None, 3, 0, None)  # share reads, block renames
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))


def edit(key, field, value=None):
    with winreg.CreateKeyEx(HKCU, key, 0, VIEW | winreg.KEY_SET_VALUE) as handle:
        if value is None:
            winreg.DeleteValue(handle, field)
        elif isinstance(value, int):
            winreg.SetValueEx(handle, field, 0, winreg.REG_DWORD, value)
        else:
            winreg.SetValueEx(handle, field, 0, winreg.REG_SZ, str(value))


def values(key):
    try:
        with winreg.OpenKey(HKCU, key, 0, VIEW | winreg.KEY_READ) as handle:
            return dict(winreg.EnumValue(handle, i)[:2] for i in range(winreg.QueryInfoKey(handle)[1]))
    except FileNotFoundError:
        return {}


def exercise(root, keys, nsis):
    local, menu = root / "Local", root / "Menu"
    local.mkdir()
    menu.mkdir()
    app = local / "Programs/EasyTier Orbit"
    shortcut = menu / "EasyTier Orbit.lnk"
    key, run, history = (keys[name] for name in ("KEY", "RUNKEY", "HISTORY"))
    edge = keys["EDGEKEY"]
    edit(edge, "VCReady", 1)
    edit(edge, "FailRuntime", 0)
    runtimes = build_runtime(root, edge)
    old, old_files = build(root, nsis, OLD, runtimes)
    new, new_files = build(root, nsis, NEW, runtimes)

    def invoke(setup, expected=0, last=""):
        assert setup.resolve().is_relative_to(root)
        command = subprocess.list2cmdline([str(setup), "/S"]) + last
        result = subprocess.run(command, executable=setup, cwd=root, **HIDDEN)
        assert result.returncode == expected, (setup.name, "expected", expected, "got", result.returncode)

    def installed(version, files):
        record = values(key)
        assert record["InstallLocation"] == str(app)
        assert record["DisplayName"] == "EasyTier Orbit"
        assert record["DisplayVersion"] == record["InstallVersion"] == version
        assert values(history)["HighestVersion"] == version
        assert shortcut.is_file() and (app / "Uninstall.exe").is_file()
        for name, data in files.items():
            assert (app / name).read_bytes() == data, name

    def snapshot():
        return ({p: lite.digest(p) for folder in (local, menu) for p in folder.rglob("*") if p.is_file()},
                [values(k) for k in keys.values()])

    def refused(setup, code):
        before = snapshot()
        invoke(setup, code)
        assert snapshot() == before, f"failed setup {code} changed user or program state"

    app.mkdir(parents=True)
    note = app / "user.txt"
    note.write_bytes(b"unrelated installation")
    refused(old, 63)
    note.unlink()
    invoke(old, last=f" /D={root / 'not-the-target'}")
    assert not (root / "not-the-target").exists()
    installed(OLD, old_files)
    assert values(edge)["pv"] == WEB_VERSION and not list(app.rglob(WEBVIEW))
    print("PASS missing WebView2 installed from the embedded mock, no runtime setup left in app")
    print("PASS foreign directory refused and per-user destination enforced")

    personal = {app / "core/custom.dll": b"private", note: b"note",
                local / "Orbit/Kernels/selected.json": b"settings"}
    for path, data in personal.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    startup = f'"{app / APP}" --orbit-autostart'
    edit(run, "EasyTierOrbit", startup)

    def preserved():
        for path, data in personal.items():
            assert path.read_bytes() == data, path
        assert values(run)["EasyTierOrbit"] == startup

    # Fail if an existing runtime is ever replaced or installed again.
    existing = "165.1.2.3"
    edit(edge, "pv", existing)
    for path in (app / APP, app / "Uninstall.exe", app / "README.md", shortcut):
        path.unlink()
    (app / "bundled-core/wintun.dll").write_bytes(b"damaged")
    invoke(old)
    installed(OLD, old_files)
    preserved()
    assert values(edge)["pv"] == existing
    assert not list(app.parent.glob(".orbit-previous-*"))
    old_uninstaller = (app / "Uninstall.exe").read_bytes()
    print("PASS same-version repair restores missing files and keeps user data and startup")

    edit(edge, "VCReady", 0)
    refused(new, 71)
    edit(edge, "VCReady", 1)
    edit(edge, "pv")
    edit(edge, "FailRuntime", 1)
    refused(new, 72)
    edit(edge, "FailRuntime", 2)  # installer returns success without registering a runtime
    refused(new, 72)
    installed(OLD, old_files)
    preserved()
    edit(edge, "FailRuntime", 0)
    edit(edge, "pv", existing)
    print("PASS installed WebView2 skipped, VC++ missing or WebView2 failure leaves Orbit intact")
    print("PASS WebView2 success without a registered runtime is rejected")

    edit(key, "InstallLocation", root / "other")
    refused(new, 63)
    edit(key, "InstallLocation", app)
    for value in ("not-a-version", None):
        edit(key, "DisplayVersion", value)
        refused(new, 69)
    edit(key, "DisplayVersion", NEW)
    refused(old, 68)
    edit(key, "DisplayVersion", OLD)
    edit(key, "InstallVersion", NEW)
    refused(old, 68)
    edit(key, "InstallVersion", OLD)
    edit(history, "HighestVersion", "0.11.010")
    refused(new, 69)
    edit(history, "HighestVersion", OLD)
    (app / APP).write_bytes(new_files[APP])
    refused(old, 68)
    (app / APP).write_bytes(old_files[APP])
    print("PASS malformed or foreign records and newer installer, app or PE versions refused")

    stage = app.parent / f"{app.name}.{NEW}.installing"
    stage.mkdir()
    pending = stage / "unfinished-backup"
    pending.write_bytes(b"recover me")
    refused(new, 63)
    pending.unlink()
    stage.rmdir()
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    instance = kernel.CreateMutexW(None, False, root.name + "-client")
    if not instance:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        refused(new, 67)
    finally:
        kernel.CloseHandle(ctypes.c_void_p(instance))
    with locked(app / APP):
        refused(new, 67)
    with locked(app / "notices/nsis-modern-ui-2.txt"):
        refused(new, 64)
    print("PASS locked client and locked payload leave the original installation intact")

    # Pre-0.11.8 setups did not write InstallVersion. Other setups may have
    # updated the app in place, leaving the original uninstaller version.
    edit(key, "DisplayName", "EasyTier Orbit (Lite)")
    edit(key, "InstallVersion")
    edit(history, "HighestVersion")
    invoke(new)
    installed(NEW, new_files)
    preserved()
    backup, = app.parent.glob(".orbit-previous-*")
    assert re.fullmatch(r"\.orbit-previous-0\.11\.9-[a-f0-9]{24}", backup.name), backup.name
    assert {p.relative_to(backup).as_posix(): p.read_bytes()
            for p in backup.rglob("*") if p.is_file()} == {
                n: data for n, data in old_files.items() if n.startswith("bundled-core/")}
    print("PASS previous core and Wintun match the expected rollback layout")
    edit(edge, "pv")
    refused(old, 68)
    assert "pv" not in values(edge), "downgrade attempted to install WebView2"
    edit(edge, "pv", existing)
    print("PASS legacy Lite registration renamed, numeric 0.11.9 to 0.11.10 upgrade and downgrade guard")

    # Run a copy synchronously. NSIS requires the final _?= parameter unquoted.
    uninstaller = root / "uninstall-test.exe"
    shutil.copyfile(app / "Uninstall.exe", uninstaller)
    before_uninstall = snapshot()
    with locked(app / "notices/nsis-modern-ui-2.txt"):
        invoke(uninstaller, 64, last=f" _?={app}")
    assert snapshot() == before_uninstall, "partial uninstall changed files or registration"
    installed(NEW, new_files)
    preserved()
    print("PASS locked final license rolls back uninstall without losing files or registration")
    invoke(uninstaller, last=f" _?={app}")
    assert not values(key) and not shortcut.exists() and not (app / APP).exists()
    assert not values(run) and values(history)["HighestVersion"] == NEW
    assert all(p.read_bytes() == data for p, data in personal.items())
    assert (app / ".orbit-preserved").is_dir()
    assert not list((app / ".orbit-preserved").iterdir())
    refused(old, 68)
    invoke(new)
    installed(NEW, new_files)
    assert all(p.read_bytes() == data for p, data in personal.items())
    print("PASS uninstall preserves data and the version floor, same-version reinstall succeeds")

    # Simulate the app updater: it only replaces the application payload
    # and advances DisplayVersion, leaving the old uninstaller in place.
    edit(key, "InstallVersion", OLD)
    edit(history, "HighestVersion", OLD)
    (app / "Uninstall.exe").write_bytes(old_uninstaller)
    uninstaller.write_bytes(old_uninstaller)
    invoke(uninstaller, last=f" _?={app}")
    assert not values(key) and values(history)["HighestVersion"] == NEW
    refused(old, 68)
    assert all(p.read_bytes() == data for p, data in personal.items())
    print("PASS the original uninstaller keeps the newer in-app version floor")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--nsis", type=Path, required=True)
    nsis = parser.parse_args().nsis.resolve(strict=True)
    if not __debug__ or lite.digest(nsis) != lite.NSIS_PIN:
        raise SystemExit("Run without -O and use the pinned NSIS archive")
    with tempfile.TemporaryDirectory(prefix="orbit-reinstall-") as tmp:
        root = Path(tmp).resolve()
        if any(s in str(root) for s in ('$', '"', "'", '!', chr(96))):
            raise SystemExit("Unsafe test root for NSIS string substitution")
        base = "Software\\OrbitSetupTest-" + uuid4().hex
        keys = {name: base + "\\" + name for name in ("KEY", "RUNKEY", "HISTORY", "EDGEKEY")}
        redirect(root, keys)
        with zipfile.ZipFile(nsis) as archive:
            archive.extractall(root)
        try:
            exercise(root, keys, nsis)
        finally:
            for subkey in [*keys.values(), base]:
                try:
                    winreg.DeleteKeyEx(HKCU, subkey, VIEW)
                except FileNotFoundError:
                    pass


if __name__ == "__main__":
    main()
