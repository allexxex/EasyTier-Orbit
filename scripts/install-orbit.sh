#!/bin/sh
# EasyTier Orbit hub bootstrap. Keep stdin for the interactive installer.
set -eu
umask 077
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
unset CDPATH PYTHONHOME PYTHONPATH
if [ ! -x /usr/bin/python3 ]; then echo '[Orbit] STOP missing_python3' >&2; exit 1; fi
exec /usr/bin/python3 -IB - "$@" 3<&0 <<'ORBIT_BOOTSTRAP'
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

# Pinned to an existing public build. Do not follow a moving "latest" tag.
VERSION = "0.11.10"
SIZE = 8683555
SHA256 = "65ee71b7b18d12eba522c81686703852190d06c6f47362db9d677f8b92f76e34"
PREFIX = f"et-orbit-{VERSION}-linux-amd64"
URL = f"https://github.com/allexxex/EasyTier-Orbit/releases/download/v{VERSION}/{PREFIX}.tar.gz"
FILES = {"README.md", "VERSION", "et-rooms", "hub.example.json", "hub.py",
         "hub_update.py", "layout.py", "migrate.py", "orbit-edge", "orbitctl.py",
         "promote.py", "quick.py", "upstream.py", "webbridge.py", "MANIFEST"}


def require(condition, reason):
    if not condition:
        sys.exit("[Orbit] STOP " + reason)


def unpack(data, root):
    require(len(data) == SIZE and sha256(data).hexdigest() == SHA256, "archive_checksum")
    with tarfile.open(fileobj=BytesIO(data), mode="r:gz") as archive:
        seen = set()
        for item in archive:
            name = item.name.removeprefix(PREFIX + "/")
            require(item.name == PREFIX + "/" + name and name in FILES and name not in seen
                    and item.isfile() and 0 < item.size <= 64 * 1024**2, "archive_entry")
            seen.add(name)
            path = root / name
            with path.open("xb") as output:
                output.write(archive.extractfile(item).read())
            path.chmod(0o700 if name in ("et-rooms", "orbit-edge") else 0o600)
        require(seen == FILES and (root / "VERSION").read_text().strip() == VERSION, "archive_version")


def launch(argv):
    require(sys.version_info >= (3, 11) and sys.platform == "linux", "requires_linux_python311")
    verify = argv == ["--verify-only"]
    if not verify:
        require(os.geteuid() == 0 and Path("/opt").is_dir(), "root_and_opt_required")
    with tempfile.TemporaryDirectory(prefix=".orbit-setup-", dir=None if verify else "/opt") as work:
        root = Path(work)
        if argv[:1] == ["--archive"]:
            require(len(argv) >= 2, "archive_path_required")
            source, argv = Path(argv[1]), argv[2:]
        else:
            source = root / "download.tar.gz"
            print(f"[Orbit] GitHub · v{VERSION} · {PREFIX}.tar.gz", flush=True)
            subprocess.run(["/usr/bin/curl", "-q", "-fSsL", "--proto", "=https",
                            "--proto-redir", "=https", "--max-redirs", "3", "--retry", "2",
                            "--connect-timeout", "15", "--max-time", "180", "--max-filesize",
                            str(SIZE), "-o", str(source), URL], stdin=subprocess.DEVNULL, check=True)
        require(not source.is_symlink() and source.is_file(), "invalid_archive")
        with source.open("rb") as f:
            unpack(f.read(SIZE + 1), root)
        print(f"[Orbit] PASS SHA-256 · v{VERSION}", flush=True)
        if verify:
            return
        sys.path.insert(0, work)
        sys.stdin = os.fdopen(3, "r", encoding="utf-8")
        import quick
        quick.run(argv)


if __name__ == "__main__":
    try:
        launch(sys.argv[1:])
    except subprocess.CalledProcessError:
        sys.exit("[Orbit] STOP github_download_failed")
    except (Exception, KeyboardInterrupt) as error:
        sys.exit("[Orbit] STOP " + type(error).__name__)
ORBIT_BOOTSTRAP
