"""Assemble tested artifacts. This process never receives the signing key."""
from pathlib import Path
from hashlib import file_digest, sha256
from zipfile import ZipFile
import base64
import json
import re
import shutil
import sys
import tarfile

ROOT = Path(__file__).resolve().parents[1]
VERSION = (ROOT/"deploy/VERSION").read_text().strip()
# The 0.11.8 updater accepts one fixed in-ZIP path. The public source
# attachment follows the actual upstream commit, not this compatibility name.
SLOT = "EasyTier-2a1d058-source.tar.gz"
SOURCE = SLOT
SOURCE_HASH = "10908a8a5095a19ef47f252a1aed036a252c7632422c4c7a49dbb96882ffaea6"
NOTICES = "THIRD-PARTY-NOTICES.zip"
LOCK = ROOT / "release/windows-bundle.json"
if LOCK.exists():
    pins = json.loads(LOCK.read_text(encoding="utf8"))
    if not re.fullmatch("[a-f0-9]{40}", pins["commit"]) or not re.fullmatch("[a-f0-9]{64}", pins["source_sha256"]):
        raise ValueError("invalid source pins")
    SOURCE = "EasyTier-" + pins["commit"][:7] + "-source.tar.gz"
    SOURCE_HASH = pins["source_sha256"]


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def windows_names(version):
    prefix = f"EasyTier-Orbit-{version}-"
    installer = "Setup-x64.exe" if int(version.split(".")[-1]) >= 10 else "Lite-Setup-x64.exe"
    return {prefix + installer, prefix + "win-x64.zip"}


def file_limit(name, version):
    # Only the current installer carries the offline WebView2 redistributable.
    webview = name == f"EasyTier-Orbit-{version}-Setup-x64.exe" and int(version.split(".")[-1]) >= 10
    return (512 if webview else 128) * 1024**2


def digest_file(path):
    with path.open("rb") as f:
        return file_digest(f, "sha256").hexdigest()


def verified(directory, *, windows_version=None):
    paths = list(directory.rglob("SHA256SUMS"))
    check(len(paths) == 1 and not paths[0].is_symlink(), "expected one checksum list per build")
    files = {}
    for line in paths[0].read_text(encoding="utf-8-sig").splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  ([a-zA-Z0-9][a-zA-Z0-9_.-]*)", line)
        check(match is not None, "invalid checksum format")
        digest, name = match.groups()
        path = paths[0].parent / name
        limit = file_limit(name, windows_version) if windows_version else 128*1024**2
        check(name not in files and path.is_file() and not path.is_symlink()
              and 0 < path.stat().st_size <= limit, "invalid artifact " + name)
        check(digest_file(path) == digest, "checksum mismatch " + name)
        files[name] = path
    if windows_version:
        check(set(files) == windows_names(windows_version), "unexpected Windows publish set")
        check(all(not p.is_symlink() and (p.is_dir() or p == paths[0] or p in files.values())
                  for p in directory.rglob("*")), "unlisted Windows artifact")
    return files


def prepare(tag, linux, windows, dest):
    check(re.fullmatch(r"0\.11\.(?:0|[1-9][0-9]{0,2})", VERSION) and tag == "v"+VERSION,
          "ref does not match build")
    check(json.loads((ROOT/"desktop/package.json").read_text())["version"] == VERSION, "desktop version")
    check((ROOT/"release"/(tag+".md")).is_file(), "release notes missing")
    server, client = verified(linux), verified(windows, windows_version=VERSION)
    portable = f"EasyTier-Orbit-{VERSION}-win-x64.zip"
    hub = f"et-orbit-{VERSION}-linux-amd64.tar.gz"
    relay = f"et-orbit-node-{VERSION}-linux-amd64.tar.gz"
    assets = {name:server[name] for name in [hub,relay,"install-relay.sh"]} | client
    for name, prefix in [(hub,hub[:-7]),(relay,"et-orbit-node-"+VERSION)]:
        with tarfile.open(assets[name],"r:gz") as archive:
            names = archive.getnames()
            check(len(set(names)) == len(names) and all(m.isfile() and m.name.startswith(prefix+"/")
                  and re.fullmatch("[A-Za-z0-9][A-Za-z0-9_.-]*",m.name[len(prefix)+1:]) for m in archive),
                  "unexpected tar member")
            check(archive.extractfile(prefix+"/VERSION").read() == (VERSION+"\n").encode(), "invalid version")
            check(prefix+("/relay_update.py" if name==relay else "/hub_update.py") in names, "missing updater")
    payload = assets["install-relay.sh"].read_bytes().split(b"\n# ORBIT_ARCHIVE_V1\n")
    check(len(payload) == 2 and base64.b64decode(payload[1].strip(),validate=True) == assets[relay].read_bytes(),
          "relay installer differs from update package")
    with ZipFile(assets[portable]) as bundle:
        check(len(bundle.namelist()) == 17 and len(set(bundle.namelist())) == 17, "unexpected ZIP layout")
        source = bundle.read("EasyTier-Orbit/notices/"+SLOT)
        if LOCK.exists():
            check(sha256(bundle.read("EasyTier-Orbit/bundled-core/easytier-core.exe")).hexdigest()
                  == pins["core_sha256"], "unexpected bundled Windows core")
        notices = bundle.read("EasyTier-Orbit/notices/"+NOTICES)
    check(sha256(source).hexdigest() == SOURCE_HASH, "unexpected upstream source")
    check(notices == (ROOT/"release/materials"/VERSION/NOTICES).read_bytes(), "notices mismatch")
    dest.mkdir()
    (dest/SOURCE).write_bytes(source)
    (dest/NOTICES).write_bytes(notices)
    for name,path in assets.items():
        shutil.copyfile(path, dest/name)
    checksums(dest)


def checksums(folder):
    rows = []
    for path in sorted(folder.iterdir()):
        if path.name=="SHA256SUMS":
            continue
        check(path.is_file() and not path.is_symlink() and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*",path.name),
              "unexpected file in staging area")
        check(0 < path.stat().st_size <= file_limit(path.name, VERSION), "invalid staging size " + path.name)
        rows.append(digest_file(path)+"  "+path.name+"\n")
    (folder/"SHA256SUMS").write_text("".join(rows),encoding="ascii",newline="\n")


if __name__ == "__main__":
    if len(sys.argv)==3 and sys.argv[1]=="checksums":
        checksums(Path(sys.argv[2]))
    elif len(sys.argv)==5:
        prepare(sys.argv[1],*map(Path,sys.argv[2:]))
    else:
        raise SystemExit("Usage: stage.py vX.Y.Z linux-artifact windows-artifact new-directory")
