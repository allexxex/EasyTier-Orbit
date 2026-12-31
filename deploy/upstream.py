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


# Shared with the standalone updater. Only published GitHub release assets are
# accepted. The control plane supplies no URL, executable, version or checksum.
CORE_API = "https://api.github.com/repos/EasyTier/EasyTier/releases?per_page=100"
CORE_CATALOG_LIMIT = 16 * 1024**2
CORE_BASE = "https://github.com/EasyTier/EasyTier/releases/download/"
CORE_PIN = "5778924eea15fc83f5019cbc26f578bb7d20e9e597c9306244d3561304b1329f"
CORE_LIMIT = 64 * 1024 * 1024
RELAY_PRODUCT = "easytier-orbit-relay-linux-amd64"


def core_number(value):
    import re
    require(isinstance(value, str) and (value == "2.6.4" or
            re.fullmatch(r"2\.7\.(?:[2-9]|[1-9][0-9]{1,2})", value)), "unsupported_core_version")
    return tuple(map(int, value.split(".")))


def core_candidate(installed):
    import hub_update as signed
    import re
    current = core_number(installed)
    # GitHub's latest release may belong to a newer protocol line. Select by
    # numeric version across the same bounded catalog as the release tracker.
    rows = signed.exact_json(signed.download(CORE_API, CORE_CATALOG_LIMIT), CORE_CATALOG_LIMIT)
    require(isinstance(rows, list) and len(rows) <= 100, "core_invalid_catalog")
    candidates = {}
    newer_line = False
    for row in rows:
        require(isinstance(row, dict) and type(row.get("draft")) is bool
                and type(row.get("prerelease")) is bool and isinstance(row.get("tag_name"), str),
                "core_invalid_catalog")
        tag = row["tag_name"]
        if row["draft"] or row["prerelease"] or not re.fullmatch(r"v(?:0|[1-9][0-9]{0,2})(?:\.(?:0|[1-9][0-9]{0,2})){2}", tag):
            continue
        number = tuple(map(int, tag[1:].split(".")))
        if number >= (2, 8, 0):
            newer_line = True
        elif number >= (2, 7, 2) and number > current:
            require(number not in candidates, "core_duplicate_version")
            candidates[number] = row
    if not candidates:
        # Preserve the pinned migration path if 2.7 has left the catalog.
        if current < (2, 7, 2) and newer_line:
            return {"version":"2.7.2", "archive":"easytier-linux-x86_64-v2.7.2.zip",
                    "bytes":32181435, "sha256":CORE_PIN}
        return None
    row = candidates[max(candidates)]
    tag = row["tag_name"]
    name = f"easytier-linux-x86_64-{tag}.zip"
    require(isinstance(row.get("assets"),list), "core_invalid_catalog")
    matches = [a for a in row["assets"] if isinstance(a,dict) and a.get("name") == name]
    require(len(matches) == 1, "core_missing_archive")
    asset = matches[0]
    require(asset.get("state") == "uploaded" and asset.get("browser_download_url") == CORE_BASE + tag + "/" + name
            and type(asset.get("size")) is int and 0 < asset["size"] <= CORE_LIMIT
            and isinstance(asset.get("digest"), str) and re.fullmatch("sha256:[a-f0-9]{64}",asset["digest"]),
            "core_invalid_asset")
    digest = asset["digest"][7:]
    if tag == "v2.7.2":
        require(digest == CORE_PIN and asset["size"] == 32181435, "core_baseline_changed")
    return {"version":tag[1:],"archive":name,"bytes":asset["size"],"sha256":digest}


def core_download(manifest, names):
    import hub_update as signed
    v = manifest["version"]
    require(core_number(v) >= (2, 7, 2) and manifest["archive"] == f"easytier-linux-x86_64-v{v}.zip"
            and 0 < manifest["bytes"] <= CORE_LIMIT and names and set(names) <= ET.keys(),
            "core_invalid_asset")
    data = signed.download(CORE_BASE + "v" + v + "/" + manifest["archive"], manifest["bytes"], manifest["bytes"])
    require(len(data) == manifest["bytes"] and sha256(data).hexdigest() == manifest["sha256"]
            and (v != "2.7.2" or manifest["sha256"] == CORE_PIN), "core_digest_mismatch")
    result = {}
    try:
        with ZipFile(BytesIO(data)) as archive:
            require(len(archive.infolist()) <= 64, "core_invalid_archive")
            for name in names:
                found = [e for e in archive.infolist() if e.filename == PREFIX + name]
                require(len(found) == 1 and stat.S_ISREG(found[0].external_attr >> 16)
                        and 20 <= found[0].file_size <= 32 * 1024**2, "core_invalid_archive")
                image = archive.read(found[0])
                require(image.startswith(b"\x7fELF\x02\x01") and image[18:20] == b"\x3e\x00",
                        "core_invalid_architecture")
                result[name] = image
    except (BadZipFile, RuntimeError, OSError, ValueError) as exc:
        raise Problem("core_invalid_archive") from exc
    return result


def relay_candidate(installed, channel):
    import hub_update as signed
    import re
    catalog = signed.download(signed.API, 2 * 1024**2)
    selected = signed.choose_release(catalog, installed, channel, relay=True)
    if not selected:
        return None
    v, published = selected
    raw = signed.download(signed.BASE + "v" + v + "/relay-update.json",8192)
    envelope = signed.exact_json(raw,8192)
    require(isinstance(envelope,dict) and set(envelope) == {"payload","signature"}
            and isinstance(envelope["payload"],str) and isinstance(envelope["signature"],str),
            "relay_invalid_manifest")
    payload = envelope["payload"].encode("utf8")
    signed.verify_signature(payload,envelope["signature"],signed.PUBLIC_KEY)
    m = signed.exact_json(payload,4096)
    require(isinstance(m,dict) and set(m) == {"product","version","channel","archive","bytes","sha256"}
            and m["product"] == RELAY_PRODUCT and m["version"] == v and m["channel"] == published
            and m["archive"] == f"et-orbit-node-{v}-linux-amd64.tar.gz"
            and type(m["bytes"]) is int and 0 < m["bytes"] <= 8 * 1024**2
            and isinstance(m["sha256"],str) and re.fullmatch("[a-f0-9]{64}",m["sha256"]),
            "relay_invalid_manifest")
    return m


def relay_download(manifest):
    import hub_update as signed
    v = manifest["version"]
    signed.version(v)
    require(manifest["archive"] == f"et-orbit-node-{v}-linux-amd64.tar.gz"
            and 0 < manifest["bytes"] <= 8 * 1024**2, "relay_invalid_manifest")
    data = signed.download(signed.BASE + "v" + v + "/" + manifest["archive"],manifest["bytes"],manifest["bytes"])
    require(len(data) == manifest["bytes"] and sha256(data).hexdigest() == manifest["sha256"],
            "relay_digest_mismatch")
    return data
