"""Pin a compatible EasyTier Windows release and its source without executing it.

The Linux planner returns changes for a candidate commit. The unprivileged
Windows build repeats the checks from the commit, then probes the pinned core.
No signing credentials are needed by either operation.
"""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import gzip
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tomllib
import urllib.request
import zipfile

LOCK = "release/windows-bundle.json"
NOTICES = "desktop/bundled-notices/"
README = "EasyTier-Bundled-README.txt"
SUMS = "EasyTier-Bundled-SHA256SUMS"
# v0.11.8's updater and uninstaller accept exactly these paths. The public
# Release asset, unlike this compatibility slot, uses the actual commit ID.
SLOT = "EasyTier-2a1d058-source.tar.gz"
CORE = "easytier-core.exe"
TUN = "wintun.dll"
TUN_SHA = "e5da8447dc2c320edc0fc52fa01885c103de8c118481f683643cacc3220dafce"
LGPL_SHA = "e3a994d82e644b03a792a930f574002658412f62407f5fee083f2555c5f23118"
MIB = 1024**2


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(data):
    return sha256(data).hexdigest()


def coordinates(version, commit):
    check(re.fullmatch(r"2\.7\.(?:[3-9]|[1-9][0-9]{1,2})", version), "unsupported Windows core series")
    check(re.fullmatch("[0-9a-f]{40}", commit), "invalid upstream commit")


def check_source(version, commit, source):
    check(0 < len(source) <= 32*MIB, "invalid upstream source size")
    with gzip.GzipFile(fileobj=BytesIO(source)) as gz:
        raw = gz.read(128*MIB + 1)
    check(len(raw) <= 128*MIB, "upstream source too large")
    prefix = "EasyTier-" + commit + "/"
    files = {}
    with tarfile.open(fileobj=BytesIO(raw), mode="r:") as tar:
        for member in tar:
            if member.name == prefix[:-1] and member.isdir():
                continue
            name = member.name.removeprefix(prefix)
            check(member.name == prefix + name and name not in files and len(files) < 25000
                  and not name.startswith("/") and ".." not in name.split("/") and "\\" not in name,
                  "unexpected source tree or duplicate entry")
            files[name] = member
        for name in ("Cargo.toml", "Cargo.lock", "easytier/Cargo.toml", "LICENSE",
                     ".github/workflows/release.yml"):
            check(name in files and files[name].isfile() and 0 < files[name].size < 4*MIB,
                  "missing upstream build input " + name)
        check(digest(tar.extractfile(files["LICENSE"]).read()) == LGPL_SHA, "upstream license changed")
        pkg = tomllib.loads(tar.extractfile(files["easytier/Cargo.toml"]).read().decode())["package"]
        check(pkg["name"] == "easytier" and pkg["version"] == version, "source version mismatch")
        link = files.get("easytier/LICENSE")
        check(pkg.get("license-file") == "../LICENSE" or
              (pkg.get("license-file") == "LICENSE" and link and link.issym() and link.linkname == "../LICENSE"),
              "review changed package license")


def binaries(archive, expected_sha):
    check(0 < len(archive) <= 96*MIB and digest(archive) == expected_sha, "Windows archive digest mismatch")
    prefix = "easytier-windows-x86_64/"
    with zipfile.ZipFile(BytesIO(archive)) as bundle:
        seen = set()
        for item in bundle.infolist():
            if item.filename == prefix and item.is_dir():
                continue
            name = item.filename.removeprefix(prefix)
            check(item.filename == prefix + name and re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9_.-]*", name)
                  and name.lower() not in seen and len(seen) < 64 and not item.flag_bits & 1
                  and (item.external_attr >> 16) & 0o170000 in (0, 0o100000)
                  and 0 < item.file_size <= 64*MIB, "unexpected Windows ZIP layout")
            seen.add(name.lower())
        check({CORE, TUN} <= seen and "packet.dll" not in seen, "expected a Packet.dll-free Windows release")
        core = bundle.read(prefix + CORE)
        tun = bundle.read(prefix + TUN)
    check(digest(tun) == TUN_SHA, "Wintun changed, review driver and license")
    check(len(core) >= 64 and core[:2] == b"MZ", "missing Windows core")
    pe = struct.unpack_from("<I", core, 60)[0]
    check(pe + 26 <= len(core) and core[pe:pe+6] == b"PE\0\0\x64\x86"
          and core[pe+24:pe+26] == b"\x0b\x02"
          and not struct.unpack_from("<H", core, pe+22)[0] & 0x2000, "expected x64 executable")
    # A load-time import is NUL-terminated. Also smoke-test the actual isolated
    # executable on Windows since parsing its header cannot prove it starts.
    image = core.lower()
    check(not any(name in image for name in (b"packet.dll\0", b"wpcap.dll\0", b"windivert.dll\0")),
          "review Windows driver dependency")
    return core, tun


def replace_once(content, pattern, replacement):
    updated, count = re.subn(pattern, lambda _: replacement, content, flags=re.MULTILINE)
    check(count == 1, "missing or ambiguous Windows pin " + pattern)
    return updated


def make_plan(version, commit, archive, source, expected_archive_sha, root):
    """Return only deterministic UTF-8 files for a compatible release tag."""
    coordinates(version, commit)
    root = Path(root)
    core, _ = binaries(archive, expected_archive_sha)
    check_source(version, commit, source)
    lock = dict(version=version, commit=commit, source_sha256=digest(source),
                archive_sha256=expected_archive_sha, core_sha256=digest(core))
    readme = (
        f"EasyTier {version}, unmodified upstream Windows x86-64 core\n"
        f"Release https://github.com/EasyTier/EasyTier/releases/tag/v{version}\n"
        f"Release asset SHA-256 {expected_archive_sha}\n"
        f"Source https://github.com/EasyTier/EasyTier/tree/{commit}\n"
        f"Matching source is published as EasyTier-{commit[:7]}-source.tar.gz.\n"
        f"Inside Orbit the same bytes use the legacy filename {SLOT} for updater compatibility.\n"
        "EasyTier runs as a replaceable separate executable. See the accompanying LGPL and GPL texts.\n"
        "The unchanged Wintun 0.14.1 DLL is covered by EasyTier-Wintun-LICENSE.txt.\n"
        "Orbit does not ship Packet.dll, WinDivert or an Npcap installer.\n"
    ).encode()
    pins = {"bundled-core/" + CORE: digest(core), "bundled-core/" + TUN: TUN_SHA,
            "notices/" + SLOT: digest(source), "notices/" + README: digest(readme)}
    for name in ("EasyTier-GPL-3.0.txt", "EasyTier-LGPL-3.0.txt", "EasyTier-Wintun-LICENSE.txt"):
        pins["notices/" + name] = digest((root / NOTICES / name).read_bytes())
    sums = "".join(f"{value}  {name}\n" for name, value in pins.items()).encode()
    pins["notices/" + SUMS] = digest(sums)
    rust_path = "desktop/src-tauri/src/versions.rs"
    package_path = "desktop/scripts/package.ps1"
    rust = (root / rust_path).read_text(encoding="utf8")
    # A pre-v0.11.9 updater left only the original application files on disk.
    # Carry forward pins from the trusted base revision, never from that backup.
    previous = []
    for key, pattern in (("BUNDLED_VERSION", r"2\.7\.[0-9]+(?:-nightly\.[0-9]{8})?"),
                         ("BUNDLED_CORE", r"[0-9a-f]{64}"), ("BUNDLED_TUN", r"[0-9a-f]{64}")):
        matches = re.findall(rf'^pub\(crate\) const {key}: &str = "({pattern})";$', rust, re.M)
        check(len(matches) == 1, "missing or ambiguous Windows pin " + key)
        previous.append(matches[0])
    marker = "const BUNDLE_HISTORY: &[(&str, &str, &str)] = &[\n"
    check(rust.count(marker) == 1, "missing or ambiguous Windows rollback pins")
    row = '    ("{}", "{}", "{}"),\n'.format(*previous)
    if previous != [version, digest(core), TUN_SHA] and row not in rust:
        rust = rust.replace(marker, marker + row)
    rust = replace_once(rust, r"^// Upstream full Windows (?:development|stable) build, exact commit [0-9a-f]{40}\.$",
                        f"// Upstream full Windows stable build, exact commit {commit}.")
    for key, value in (("BUNDLED_CORE", digest(core)), ("BUNDLED_VERSION", version)):
        rust = replace_once(rust, rf'^pub\(crate\) const {key}: &str = "[^"\n]+";$',
                            f'pub(crate) const {key}: &str = "{value}";')
    check(f'const BUNDLED_TUN: &str = "{TUN_SHA}";' in rust, "runtime Wintun pin differs")
    package = (root / package_path).read_text(encoding="utf8")
    for name, value in pins.items():
        line = f"        '{name}' = '{value}'"
        if name.endswith(("LICENSE.txt", "-3.0.txt", TUN)):
            check(line in package, "review changed driver or notice " + name)
        else:
            package = replace_once(package, rf"^        '{re.escape(name)}' = '[0-9a-f]{{64}}'$", line)
    return {LOCK: (json.dumps(lock, indent=2, sort_keys=True) + "\n").encode(),
            NOTICES + README: readme, NOTICES + SUMS: sums,
            rust_path: rust.encode(), package_path: package.encode()}


def fetch(url, limit):
    with urllib.request.urlopen(url, timeout=90) as response:
        check(response.geturl().startswith("https://"), "unexpected release asset redirect")
        data = response.read(limit + 1)
    check(0 < len(data) <= limit, "invalid download size")
    return data


def probe_runtime(runtime, version, commit):
    check(os.name == "nt", "Windows runtime probe required")
    system = Path(os.environ["SystemRoot"])

    def probe(flag):
        return subprocess.check_output([str(runtime / CORE), flag], stdin=subprocess.DEVNULL,
                                       cwd=runtime, timeout=15, text=True, encoding="utf8",
                                       stderr=subprocess.DEVNULL,
                                       env={"SystemRoot": str(system), "PATH": str(system / "System32")}).strip()
    reported = probe("--version")
    match = re.fullmatch(r"easytier-core " + re.escape(version) + r"-([0-9a-f]{7,40})-[0-9]{8}", reported)
    check(match and commit.startswith(match[1]), "unexpected upstream binary version or commit")
    help_text = probe("--help")
    check(all(flag in help_text for flag in ("--rpc-portal", "--file-log-level", "--console-log-level")),
          "Windows runtime command line changed")


def prepare(root, base):
    lock = json.loads((root / LOCK).read_text(encoding="utf8"))
    version, commit = lock["version"], lock["commit"]
    coordinates(version, commit)
    archive = fetch(f"https://github.com/EasyTier/EasyTier/releases/download/v{version}/"
                    f"easytier-windows-x86_64-v{version}.zip", 96*MIB)
    source = fetch("https://codeload.github.com/EasyTier/EasyTier/tar.gz/" + commit, 32*MIB)
    check(digest(source) == lock["source_sha256"], "source digest changed")
    core, tun = binaries(archive, lock["archive_sha256"])
    check(digest(core) == lock["core_sha256"], "core digest changed")
    check_source(version, commit, source)
    folder = base / "bundle"
    folder.mkdir()
    runtime = folder / "bundled-core"
    runtime.mkdir()
    (runtime / CORE).write_bytes(core)
    (runtime / TUN).write_bytes(tun)
    shutil.copytree(root / NOTICES, folder / "notices")
    (folder / "notices" / SLOT).write_bytes(source)
    probe_runtime(runtime, version, commit)


if __name__ == "__main__":
    prepare(Path(__file__).resolve().parents[1], Path(sys.argv[1]).resolve(strict=True))
