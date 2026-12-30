"""Check the official Linux core/CLI pair in a disposable, offline container.

Only run this on an unprivileged CI job without signing or repository write
access. No archive member is ever executed on the runner itself.
"""
import argparse
import hashlib
import io
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
from unittest.mock import patch
import urllib.request
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "deploy"))
import hub_update
import upstream
from layout import Problem, require

NAMES = ("easytier-core", "easytier-cli")
SEMVER = r"(?:0|[1-9][0-9]{0,2})"


def manifest(version, digest, size):
    require(re.fullmatch(rf"{SEMVER}\.{SEMVER}\.{SEMVER}", version)
            and re.fullmatch("[0-9a-f]{64}", digest)
            and type(size) is int and 0 < size <= upstream.CORE_LIMIT, "invalid_linux_metadata")
    return {"version": version, "sha256": digest, "bytes": size,
            "archive": f"easytier-linux-x86_64-v{version}.zip"}


def inspect_only(data):
    # An unsupported minor may be inspected, but never replace or relax the
    # production updater's version policy to make it appear eligible.
    images = {}
    with ZipFile(io.BytesIO(data)) as bundle:
        require(len(bundle.infolist()) <= 64, "unexpected_linux_layout")
        for name in NAMES:
            rows = [m for m in bundle.infolist() if m.filename == upstream.PREFIX + name]
            require(len(rows) == 1 and stat.S_ISREG(rows[0].external_attr >> 16)
                    and 20 <= rows[0].file_size <= 32 * 1024**2, "unexpected_linux_member")
            image = bundle.read(rows[0])
            require(image.startswith(b"\x7fELF\x02\x01") and image[18:20] == b"\x3e\x00",
                    "unexpected_linux_architecture")
            images[name] = image
    return images


def get_pair(info, archive=None, *, test_only=False):
    version = info["version"]
    try:
        compatible = upstream.core_number(version) >= (2, 7, 2)
    except Problem:
        compatible = False
    require(compatible or test_only, "unsupported_core_version")
    if compatible:
        if archive is None:
            return upstream.core_download(info, NAMES)
        data = upstream._read(archive, info["bytes"])
        # Reuse the exact hub and relay checks for local CI artifacts. Replace
        # only the transport and leave digest, baseline and ZIP handling intact.
        with patch.object(hub_update, "download", return_value=data):
            return upstream.core_download(info, NAMES)
    if archive is not None:
        data = upstream._read(archive, info["bytes"])
    else:
        url = upstream.CORE_BASE + "v" + version + "/" + info["archive"]
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), hub_update.Redirect(True))
        with opener.open(url, timeout=45) as response:
            require(response.status == 200, "unexpected_linux_response")
            data = response.read(info["bytes"] + 1)
    require(len(data) == info["bytes"] and hashlib.sha256(data).hexdigest() == info["sha256"],
            "core_digest_mismatch")
    return inspect_only(data)


def issuer_test():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "issuer.test"
        subprocess.run(["go", "test", "-mod=readonly", "-c", "-o", str(path), "./internal/issuer"],
                       cwd=ROOT / "backend", env=dict(os.environ, GOOS="linux", GOARCH="amd64",
                                                        CGO_ENABLED="0"), timeout=180, check=True)
        return path.read_bytes()


def filesystem(pair, test):
    files = {name: pair[name] for name in NAMES}
    if test is not None:
        files["issuer.test"] = test
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w", format=tarfile.USTAR_FORMAT) as out:
        for name, image in files.items():
            item = tarfile.TarInfo("probe/" + name)
            item.size, item.mode = len(image), 0o555
            out.addfile(item, io.BytesIO(image))
    return data.getvalue()


def run_offline(image, *args):
    name = "orbit-core-" + secrets.token_hex(10)
    command = ["docker", "run", "--rm", "--name", name, "--pull=never", "--network=none",
               "--cap-drop=ALL", "--security-opt=no-new-privileges", "--user=65534:65534",
               "--read-only", "--pids-limit=256", "--memory=1024m", "--log-driver=none",
               "--tmpfs=/tmp:rw,nosuid,nodev,noexec,mode=1777,size=96m", "--workdir=/tmp",
               "--env=ETROOMS_TEST_BIN=/probe", image, *args]
    # Treat tool output as untrusted, including possible Actions commands.
    # Never print it, allow it to fill a log file, or expose runner credentials.
    try:
        with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as process:
            timer = threading.Timer(70, process.kill)
            timer.start()
            try:
                output = process.stdout.read(65537)
                require(len(output) <= 65536 and process.wait(timeout=5) == 0, "linux_probe_failed")
                return output.decode("utf8")
            finally:
                timer.cancel()
                if process.poll() is None:
                    process.kill()
    finally:
        subprocess.run(["docker", "rm", "-f", name], timeout=20,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def probe(image, version, *, test_only=False):
    versions = []
    for name in NAMES:
        line = run_offline(image, "/probe/" + name, "--version").strip()
        match = re.fullmatch(re.escape(name) + " (" + re.escape(version)
                             + r"(?:-[A-Za-z0-9._-]+-[0-9]{8}~?)?)", line)
        require(match, "linux_runtime_version_mismatch")
        versions.append(match.group(1))
    require(versions[0] == versions[1], "linux_runtime_pair_mismatch")
    if test_only:
        help_text = run_offline(image, "/probe/easytier-core", "--help")
        require(all(flag in help_text for flag in ("--no-tun", "--rpc-portal", "--secure-mode",
                                                    "--relay-network-whitelist")), "linux_relay_flags_changed")
        return
    # This is Orbit's own end-to-end issuer test. It starts a relay, issues,
    # uses and revokes a guest credential, and checks persistence and isolation.
    result = run_offline(image, "/probe/issuer.test", "-test.v", "-test.run=^TestLoopback$",
                         "-test.timeout=55s")
    require(re.search(r"(?m)^--- PASS: TestLoopback \(", result) and result.rstrip().endswith("\nPASS"),
            "linux_issuer_test_missing")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version")
    parser.add_argument("sha256")
    parser.add_argument("size", type=int)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--test-only", action="store_true")
    args = parser.parse_args()
    info = manifest(args.version, args.sha256, args.size)
    pair = get_pair(info, args.archive, test_only=args.test_only)
    test = None if args.test_only else issuer_test()
    # Import from scratch. No checkout, host filesystem, Docker socket, or
    # mutable base image is exposed to the upstream executables.
    image = subprocess.check_output(["docker", "import", "-"], input=filesystem(pair, test),
                                    timeout=60).decode("ascii").strip()
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", image), "invalid_probe_image")
    try:
        probe(image, args.version, test_only=args.test_only)
    finally:
        subprocess.run(["docker", "image", "rm", image], check=True, timeout=30, stdout=subprocess.DEVNULL)
    if args.test_only:
        print("INSPECTION ONLY: Linux core and CLI", args.version, "require manual compatibility review")
    else:
        print("PASS Linux core, CLI and isolated issuer loopback", args.version)


if __name__ == "__main__":
    main()
