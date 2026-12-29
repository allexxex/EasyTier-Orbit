"""Read the original EasyTier 2.6.4 images into the installer's private scratch area."""
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import stat
import tempfile
import ssl
import time
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener
from urllib.error import URLError
from http.client import HTTPException
from zipfile import BadZipFile, ZipFile

from layout import ET, Problem, require

ZIP_NAME = "easytier-linux-x86_64-v2.6.4.zip"
ZIP_SHA256 = "61b659eaedba658fa66fe47d17e1426cdd77e5d02fa15fed447bb4357c09dfd6"
ZIP_SIZE = 25_506_523
PREFIX = "easytier-linux-x86_64/"
MAX_IMAGE = 16 * 1024 * 1024
DEFAULT_DIR = Path("/opt/easytier")
DEFAULT_ZIP = Path("/root") / ZIP_NAME
SOURCES = (
    "https://gitee.com/easytier/EasyTier/releases/download/v2.6.4/",
    "https://github.com/EasyTier/EasyTier/releases/download/v2.6.4/",
)


class TLSOnly(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if target.scheme != "https" or not target.hostname or target.username is not None:
            raise Problem("unsafe_upstream_redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url):
    client = build_opener(ProxyHandler({}), HTTPSHandler(context=ssl.create_default_context()), TLSOnly())
    end = time.monotonic() + 100
    data = bytearray()
    with client.open(Request(url, headers={"User-Agent":"EasyTier-Orbit-Installer"}), timeout=16) as response:
        require(response.status == 200, "upstream_http_error")
        while len(data) <= ZIP_SIZE:
            require(time.monotonic() < end, "upstream_timeout")
            block = response.read(min(256*1024, ZIP_SIZE + 1 - len(data)))
            if not block:
                break
            data.extend(block)
    require(len(data) == ZIP_SIZE and sha256(data).hexdigest() == ZIP_SHA256, "unexpected_download")
    return data


def acquire(source, work, plan, offline=False):
    """Never update the operator's existing EasyTier directory or trust unpinned downloads."""
    if source is not None or os.path.lexists(DEFAULT_ZIP):
        return resolve(DEFAULT_ZIP if source is None else source, work, plan)
    if os.path.lexists(DEFAULT_DIR):
        try:
            return resolve(DEFAULT_DIR, work, plan)
        except Problem:
            if offline:
                raise
            print("[Orbit] 原版目录缺少匹配的组件，将另取校验过的 ZIP。不会覆盖原文件。")
    require(not offline, "missing_upstream_directory_or_zip")
    for base in SOURCES:
        print("[Orbit] 下载 EasyTier 2.6.4", urlsplit(base).hostname, flush=True)
        try:
            data = download(base + ZIP_NAME)
        except (OSError, ValueError, URLError, HTTPException, Problem):
            continue
        tmp = work / ZIP_NAME
        with tmp.open("xb") as out:
            out.write(data)
        return resolve(tmp, work, plan)
    print("下载或校验失败。可上传官方原始 ZIP 到", DEFAULT_ZIP, "后重试。")
    raise Problem("upstream_download_failed")


def _read(path, limit):
    # No FIFO blocking, symlink traversal or second read after verification.
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    flags |= getattr(os, "O_NONBLOCK", 0)
    require(not path.is_symlink(), "unexpected_upstream_symlink")
    with os.fdopen(os.open(path, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= limit, "invalid_upstream_file")
        data = stream.read(limit + 1)
        require(len(data) == info.st_size, "upstream_file_changed")
        return data


def _from_zip(source, names):
    raw = _read(source, ZIP_SIZE)
    require(len(raw) == ZIP_SIZE and sha256(raw).hexdigest() == ZIP_SHA256,
            "expected_official_linux_amd64_v2.6.4_zip")
    images = {}
    with ZipFile(BytesIO(raw)) as archive:
        for name in names:
            entries = [e for e in archive.infolist() if e.filename == PREFIX + name]
            require(len(entries) == 1, "unexpected_upstream_entries")
            member = entries[0]
            require(stat.S_ISREG(member.external_attr >> 16) and 0 < member.file_size <= MAX_IMAGE,
                    "invalid_upstream_member")
            images[name] = archive.read(member)
    return images


def resolve(source, work, plan):
    """Accept an existing component directory or official ZIP. Never write to either."""
    if source is None:
        source = DEFAULT_DIR if os.path.lexists(DEFAULT_DIR) else DEFAULT_ZIP
    source = Path(source)
    work = Path(work)
    names = plan.runtime_files()
    require(names and set(names) <= ET.keys(), "unexpected_upstream_files")
    require(source.is_absolute(), "absolute_upstream_path_required")
    try:
        require(source.exists(), "missing_upstream_directory_or_zip")
        require(source.resolve(strict=True) == source, "unexpected_upstream_symlink")
        require(work.is_dir() and work.resolve(strict=True) == work, "invalid_upstream_workdir")
        if source.is_dir():
            images = {name: _read(source / name, MAX_IMAGE) for name in names}
        else:
            images = _from_zip(source, names)
        for name, data in images.items():
            require(sha256(data).hexdigest() == ET[name], "expected_original_linux_amd64_v2.6.4")
        # Member names are fixed by the deployment role. No path from the ZIP
        # is ever used as a destination. orbitctl.inputs verifies the copies too.
        output = Path(tempfile.mkdtemp(prefix=".upstream-", dir=work))
        for name, data in images.items():
            with (output / name).open("xb") as stream:
                stream.write(data)
        return output
    except (OSError, BadZipFile, RuntimeError, ValueError) as error:
        raise Problem("cannot_read_or_stage_upstream") from error
