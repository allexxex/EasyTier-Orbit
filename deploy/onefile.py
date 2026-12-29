"""Build a single offline Bash entry point from the verified tarball."""
import base64
import hashlib
from pathlib import Path
import tempfile


SHELL = r'''#!/bin/bash
set -euo pipefail
umask 077
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
unset CDPATH PYTHONHOME PYTHONPATH
if [[ ! -x /usr/bin/python3 ]]; then echo '[Orbit] STOP missing_python3' >&2; exit 1; fi
exec /usr/bin/python3 -IB - "$0" "$@" 3<&0 <<'ORBIT_BOOTSTRAP'
'''

BOOT = r'''import base64,hashlib,io,os,sys,tarfile,tempfile
from pathlib import Path

def unpack(raw, root):
    marker = b'\n# ORBIT_ARCHIVE_V1\n'
    data = base64.b64decode(raw.split(marker,1)[1].strip(),validate=True)
    if hashlib.sha256(data).hexdigest() != @DIGEST@:
        raise ValueError()
    expected = @FILES@
    with tarfile.open(fileobj=io.BytesIO(data),mode="r:gz") as archive:
        if archive.getnames() != [@PREFIX@ + "/" + n for n in expected]:
            raise ValueError()
        for item,name in zip(archive,expected):
            if not item.isfile() or not 0 < item.size <= 64*1024**2:
                raise ValueError()
            dst = root/name
            with dst.open("xb") as out:
                out.write(archive.extractfile(item).read())
            dst.chmod(0o700 if name in ("et-rooms","orbit-edge") else 0o600)

def launch():
    if sys.version_info < (3,11) or sys.platform != "linux":
        sys.exit("[Orbit] STOP requires_debian13_python311")
    if os.geteuid() or not Path("/opt").is_dir():
        sys.exit("[Orbit] STOP root_and_opt_required")
    source = Path(sys.argv[1])
    if not source.is_file() or source.is_symlink() or source.stat().st_size>64*1024**2:
        sys.exit("[Orbit] STOP invalid_installer")
    with tempfile.TemporaryDirectory(prefix=".orbit-setup-",dir="/opt") as work:
        root = Path(work)
        try:
            unpack(source.read_bytes(),root)
        except Exception:
            sys.exit("[Orbit] STOP package_corrupt")
        sys.path.insert(0,work)
        sys.stdin = os.fdopen(3, "r", encoding="utf-8")
        import @ENTRY@ as installer
        installer.run(sys.argv[2:])

if __name__ == "__main__":
    try:
        launch()
    except (Exception,KeyboardInterrupt) as error:
        sys.exit("[Orbit] STOP "+type(error).__name__)
'''


def make_installer(archive, prefix, files, entry="hub"):
    if entry not in {"hub","quick","standalone"} or entry+".py" not in files:
        raise ValueError("unknown_installer")
    code = (BOOT.replace("@ENTRY@",entry).replace("@DIGEST@", repr(hashlib.sha256(archive).hexdigest()))
            .replace("@FILES@", repr(files)).replace("@PREFIX@", repr(prefix)))
    module = {"__name__":"installer_build_check"}
    exec(compile(code, "orbit-bootstrap", "exec"),module)
    result = ((SHELL+code+"ORBIT_BOOTSTRAP\nexit 1\n# ORBIT_ARCHIVE_V1\n").encode("ascii")
              +base64.b64encode(archive)+b"\n")
    with tempfile.TemporaryDirectory(prefix="orbit-unpack-check-") as tmp:
        module["unpack"](result,Path(tmp))
    return result
