"""Package a deterministic allowlist, never an entire source or data tree."""
import argparse
import gzip
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from zipfile import ZIP_STORED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from layout import FILES
from onefile import make_installer

BINARIES = {"orbit-edge", "et-rooms"}


RELAY_FILES = ["standalone.py", "upstream.py", "orbitctl.py", "layout.py", "VERSION",
               "relay_update.py", "hub_update.py"]


def relay_archive(root, version):
    """Only the relay installer and its standard-library dependencies."""
    prefix = f"et-orbit-node-{version}"
    names = RELAY_FILES
    buf = BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode="w|", format=tarfile.USTAR_FORMAT) as archive:
            for name in names:
                data = ((root/name).read_text(encoding="utf-8-sig") if name!="VERSION" else version+"\n").encode()
                if name.endswith(".py"):
                    compile(data,name,"exec")
                member = tarfile.TarInfo(prefix+"/"+name)
                member.size = len(data)
                archive.addfile(member, BytesIO(data))
    return buf.getvalue()


def make_relay(root, version):
    return make_installer(relay_archive(root, version), f"et-orbit-node-{version}", RELAY_FILES, "standalone")


def xshell_kit(root, scripts):
    """A self-contained Windows handoff. No source tree, credentials or upstream ZIP."""
    items = dict(scripts)
    quick = (root / "START.zh-CN.txt").read_text(encoding="utf-8-sig")
    items["START.zh-CN.txt"] = quick.replace("\n", "\r\n").encode("utf-8-sig")
    for name in ("INSTALL.zh-CN.md", "README.md", "LEGACY.zh-CN.md"):
        items[name] = (root / name).read_text(encoding="utf-8-sig").encode()
    items["SHA256SUMS"] = "".join(
        f"{sha256(data).hexdigest()}  {name}\n" for name, data in items.items()).encode()
    stream = BytesIO()
    with ZipFile(stream, "w", compression=ZIP_STORED) as archive:
        for name, data in items.items():
            info = ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data)
    return stream.getvalue()


def check_console(bundle):
    # Go embeds the whole dist tree, including hidden files. Reject local files
    # and stale/demo UI before compiling anything into release binaries.
    files = list(bundle.rglob("*"))
    for path in files:
        name = path.relative_to(bundle).as_posix()
        if path.is_symlink() or not ((path.is_dir() and name == "assets") or
                (path.is_file() and (name == "index.html" or
                  re.fullmatch(r"assets/[A-Za-z0-9_-]+\.(?:js|css|woff2|webp)", name)))):
            raise ValueError("unexpected_console_file")
    scripts = b"".join(p.read_bytes() for p in files if p.suffix == ".js")
    if (not (bundle / "index.html").is_file() or b"/api/admin/" not in scripts
            or b"relay_transport" not in scripts or b"room-preview-" in scripts):
        raise ValueError("build_production_console_first")


def build(root, go, **targets):
    backend = root.parent / "backend"
    check_console(backend / "internal/webui/dist")
    env = dict(os.environ, GOPROXY="off", GOTOOLCHAIN="local", GOOS="linux", GOARCH="amd64",
               CGO_ENABLED="0", GOWORK="off", GOMAXPROCS="2", GOFLAGS="")
    # Never overwrite the binaries of an already sealed build, even if packaging fails.
    with tempfile.TemporaryDirectory(prefix="orbit-build-") as staging:
        for name in sorted(BINARIES):
            subprocess.run([go, "build", "-mod=readonly", "-trimpath", "-buildvcs=false",
                            "-ldflags", "-s -w", "-o", str(Path(staging)/name), "./cmd/"+name],
                           cwd=backend, env=env, check=True)
        return package(root, binaries=Path(staging), **targets)


def package(root, dev06=False, *, diagnostics=False, relay_recovery=False, binaries=None):
    if sum(bool(target) for target in (dev06, diagnostics, relay_recovery)) > 1:
        raise ValueError("ambiguous_build_target")
    base = (root / "VERSION").read_text().strip()
    if base != "0.11.10":
        raise ValueError("unexpected_base_version")
    suffix = "-dev.3" if relay_recovery else "-dev.2" if diagnostics else "-dev" if dev06 else ""
    version = base + suffix
    dist = root / "dist" / version
    dist.mkdir(parents=True, exist_ok=True)
    binaries = binaries or dist / "binaries"
    prefix = f"et-orbit-{version}-linux-amd64"
    artifact = dist / (prefix + ".tar.gz")
    sums = dist / "SHA256SUMS"
    items = {}
    for name in sorted(FILES | {"hub.example.json", "README.md","hub.py","promote.py","upstream.py","migrate.py","quick.py","hub_update.py"}):
        if name in BINARIES:
            data = (binaries / name).read_bytes()
            if not data.startswith(b"\x7fELF\x02\x01") or data[18:20] != b"\x3e\x00":
                raise ValueError("expected_linux_amd64")
        else:
            text = (root / name).read_text(encoding="utf-8-sig")
            if version != base and name == "VERSION":
                text = version + "\n"
            if version != base and name == "README.md":
                text = text.replace("Orbit " + base, "Orbit " + version).replace(
                    f"et-orbit-{base}-linux-amd64", prefix)
            data = text.encode()
            if name.endswith(".py"):
                compile(data, name, "exec")
        items[name] = data
    items["MANIFEST"] = "".join(f"{sha256(b).hexdigest()}  {n}\n" for n, b in items.items()).encode()

    # Validate the candidate before exposing it. A regular build must never
    # replace a previously verified release with new content under the same name.
    with tempfile.TemporaryDirectory(dir=dist, prefix=".pack-") as work:
        temp = Path(work) / artifact.name
        with temp.open("wb") as dest, gzip.GzipFile(
                filename="", mode="wb", fileobj=dest, mtime=0, compresslevel=6) as gz:
            with tarfile.open(fileobj=gz, mode="w|", format=tarfile.USTAR_FORMAT) as archive:
                for name, data in items.items():
                    member = tarfile.TarInfo(prefix + "/" + name)
                    member.size = len(data)
                    member.mode = 0o755 if name in BINARIES | {"orbitctl.py"} else 0o644
                    archive.addfile(member, BytesIO(data))
        with tarfile.open(temp) as archive:
            if archive.getnames() != [prefix + "/" + n for n in items]:
                raise ValueError("unexpected_package_entries")
            for entry in archive:
                if not entry.isfile() or archive.extractfile(entry).read() != items[entry.name.split("/")[1]]:
                    raise ValueError("invalid_package_entry")
        archive_bytes = temp.read_bytes()
        scripts = {
            "install-orbit.sh": make_installer(archive_bytes, prefix, list(items), "quick"),
            "install-relay.sh": make_relay(root, version),
            "Copy-Hub-Command.cmd": (root/"Copy-Hub-Command.cmd").read_bytes(),
            "Copy-Relay-Command.cmd": (root/"Copy-Relay-Command.cmd").read_bytes(),
        }
        outputs = {
            artifact.name: archive_bytes,
            f"et-orbit-node-{version}-linux-amd64.tar.gz": relay_archive(root, version),
            "orbit-hub.run": make_installer(archive_bytes, prefix, list(items)),
            **scripts,
            f"Orbit-Hub-{version}-Xshell.zip": xshell_kit(root, scripts),
        }
        outputs[sums.name] = "".join(f"{sha256(data).hexdigest()}  {name}\n"
                                      for name,data in outputs.items()).encode()
        if any((dist/name).exists() and (dist/name).read_bytes()!=data for name,data in outputs.items()):
            raise ValueError("sealed_release_conflict: choose a new version for a different archive")
        # Both paths live on the same volume. Hard links fail if a concurrent
        # build has already created the destination.
        for name, content in outputs.items():
            path=dist/name
            if not path.exists():
                candidate = Path(work)/name
                if candidate!=temp:
                    candidate.write_bytes(content)
                path.hardlink_to(candidate)
    return artifact


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--go", default="go", help="offline Go compiler executable")
    targets = parser.add_mutually_exclusive_group()
    targets.add_argument("--dev", "--dev06", dest="dev06", action="store_true", help="build a separate development archive")
    targets.add_argument("--diagnostics", action="store_true", help="build a dev.2 archive with relay diagnostics")
    targets.add_argument("--relay-recovery", action="store_true", help="build a dev.3 archive for relay recovery")
    try:
        options = parser.parse_args()
        result = build(ROOT, options.go, dev06=options.dev06, diagnostics=options.diagnostics,
                       relay_recovery=options.relay_recovery)
    except ValueError as error:
        parser.exit(1, f"FAIL {error}\n")
    print("PASS", result.relative_to(ROOT), result.stat().st_size)
