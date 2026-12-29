"""Root-owned, opt-in signed GitHub update channel for the Orbit hub.
No management HTTP request may install software, change timers or select a URL.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import ssl
import stat
import subprocess
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

import orbitctl as ctl
from layout import FILES, Problem, require

REPO = "allexxex/EasyTier-Orbit"
API = "https://api.github.com/repos/" + REPO + "/releases?per_page=20"
BASE = "https://github.com/" + REPO + "/releases/download/"
PUBLIC_KEY = "d7a8920e5090bb19bd521d91fc4fdda6aa3c2cef8b0f54edb452abfe83cdad3b"
PRODUCT = "easytier-orbit-hub-linux-amd64"
MANIFEST_NAME = "hub-update.json"
MAX_ARCHIVE = 64 * 1024 * 1024
MAX_EXPANDED = 128 * 1024 * 1024
SCHEMA = 3
DEPLOYMENT_FORMAT = 2
SERVICE = "et-orbit-update.service"
TIMER = "et-orbit-update.timer"
POLICY_NAME = "hub-update-policy.json"
STATUS_NAME = "hub-update-status.json"
ALLOWED = FILES | {"hub.example.json","README.md","hub.py","promote.py","upstream.py","migrate.py","quick.py","hub_update.py"}
SERVICE_TEXT = """[Unit]
Description=EasyTier Orbit signed hub update
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
User=root
UMask=0077
PrivateTmp=yes
ProtectHome=yes
NoNewPrivileges=yes
TimeoutStartSec=900
ExecStart=/usr/bin/python3 -IB /opt/et-orbit/current/orbitctl.py update-tick --apply
"""
TIMER_TEXT = """[Unit]
Description=Check for signed Orbit hub updates daily

[Timer]
OnCalendar=*-*-* 04:15:00
RandomizedDelaySec=30m
Persistent=false
Unit=et-orbit-update.service

[Install]
WantedBy=timers.target
"""



# The socket is root-owned, local only, and completely separate from the
# hub target. It exposes no shell, file path, command, URL or version input.
PANEL_SOCKET = "et-orbit-update-panel.socket"
PANEL_SERVICE = "et-orbit-update-panel@.service"
PANEL_SOCKET_TEXT = """[Unit]
Description=Orbit local signed-update request socket

[Socket]
ListenStream=/run/et-orbit-update-panel.sock
SocketUser=root
SocketGroup=et-orbit
SocketMode=0660
Accept=yes
MaxConnections=1
Backlog=4
RemoveOnStop=yes

[Install]
WantedBy=sockets.target
"""
PANEL_SERVICE_TEXT = """[Unit]
Description=Orbit signed update request worker

[Service]
Type=exec
User=root
UMask=0077
PrivateTmp=yes
ProtectHome=yes
NoNewPrivileges=yes
RuntimeMaxSec=900
StandardInput=socket
StandardOutput=socket
StandardError=journal
ExecStart=/usr/bin/python3 -IB /opt/et-orbit/current/orbitctl.py update-panel --apply
"""


def panel_units(install=False):
    for name,text in ((PANEL_SOCKET,PANEL_SOCKET_TEXT),(PANEL_SERVICE,PANEL_SERVICE_TEXT)):
        path=ctl.UNITS/name
        if os.path.lexists(path):
            info=path.lstat()
            require(stat.S_ISREG(info.st_mode) and info.st_uid==0 and not info.st_mode & 0o022
                    and info.st_size<4096 and path.read_text()==text,"unexpected_panel_update_unit")
        elif install:
            # A template is not a loadable unit instance. Query a harmless,
            # never-started concrete instance to detect preexisting templates.
            probe_name=name.replace("@.service","@orbit-preflight.service")
            require(ctl.system("show",probe_name,"-p","LoadState","--value",check=False).stdout.strip()=="not-found",
                    "unexpected_panel_update_unit")
            ctl.write(path,text,0o644)


def ensure_panel(plan,current):
    if not plan.hub or not plan.quick: return
    if version(current_version(current))<version("0.11.6"):
        if os.path.lexists(ctl.UNITS/PANEL_SOCKET):
            panel_units()
            ctl.system("disable","--now",PANEL_SOCKET)
        return
    panel_units(install=True)
    ctl.system("daemon-reload")
    ctl.system("enable","--now",PANEL_SOCKET)


def panel_command(data):
    request=exact_json(data,512)
    require(isinstance(request,dict) and set(request)=={"action","channel"} and
            request["action"] in ("check","apply","enable","disable") and
            request["channel"] in ("stable","preview"),"panel_update_invalid_request")
    return {"check":"update-check","apply":"update-now","enable":"update-enable","disable":"update-disable"}[request["action"]],request["channel"]


def receive_panel(connection):
    connection.settimeout(5)
    raw=bytearray()
    while True:
        part=connection.recv(min(513-len(raw),512))
        if not part: break
        raw.extend(part)
        require(len(raw)<=512,"panel_update_invalid_request")
    return panel_command(bytes(raw))


def verify_peer(connection):
    import socket,struct,pwd
    credentials=connection.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,struct.calcsize("3i"))
    _,uid,_=struct.unpack("3i",credentials)
    require(uid==pwd.getpwnam("et-orbit").pw_uid,"panel_update_peer_rejected")


def panel_worker():
    import socket,sys
    from contextlib import closing
    os.umask(0o077)
    with closing(socket.fromfd(0,socket.AF_UNIX,socket.SOCK_STREAM)) as connection:
        def answer(ok,error=None):
            reply={"accepted":ok}
            if error: reply["error"]=error
            connection.sendall(json.dumps(reply,separators=(",",":")).encode()+bytes([10]))
        try:
            verify_peer(connection)
            action,channel=receive_panel(connection)
        except (Problem,OSError,ValueError,TypeError):
            try: answer(False,"invalid_request")
            except OSError: pass
            return
        try:
            lock=ctl.Lock()
        except (Problem,OSError):
            try: answer(False,"busy")
            except OSError: pass
            return
        with closing(lock):
            try:
                ctl.host()
                before=ctl.old()
                plan=ctl.load(ctl.ETC/"site.json")
                current=ctl.verify_site(plan)
                require(plan.hub and plan.quick and version(current_version(current))>=version("0.11.6"),"panel_update_not_ready")
                publish_status(current_version(current),policy(),
                    "checking" if action=="update-check" else "updating" if action=="update-now" else "configuring")
            except (Problem,OSError,ValueError,TypeError):
                try: answer(False,"not_ready")
                except OSError: pass
                return
            answer(True)
            try: connection.shutdown(socket.SHUT_WR)
            except OSError: pass
            sys.stdout.flush()
            os.dup2(2,1)
            try:
                execute(plan,current,action,preview=channel=="preview",channel_override=channel)
            except Exception:
                try: publish_status(current_version(ctl.verify_site(plan)),policy(),"failed")
                except Exception: pass
                raise
            finally:
                require(ctl.old()==before,"original_service_state_changed")


def version(value):
    require(isinstance(value, str) and re.fullmatch(r"0\.11\.(?:0|[1-9][0-9]{0,2})", value), "update_invalid_version")
    return tuple(map(int,value.split(".")))


def archive_name(value):
    version(value)
    return f"et-orbit-{value}-linux-amd64.tar.gz"


def exact_json(data, limit):
    require(isinstance(data,bytes) and len(data)<=limit, "update_invalid_metadata")
    try:
        return json.loads(data, object_pairs_hook=ctl.unique)
    except (ValueError,UnicodeError) as e:
        raise Problem("update_invalid_metadata") from None


def current_version(current):
    raw=(current/"VERSION").read_text(encoding="ascii").strip()
    version(raw)
    return raw


class Redirect(urllib.request.HTTPRedirectHandler):
    """Never follow API redirects, and allow one HTTPS GitHub asset CDN hop."""
    def __init__(self, asset):
        self.asset=asset
        self.redirects=0

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        u=urllib.parse.urlsplit(newurl)
        require(self.asset and self.redirects==0 and req.full_url.startswith(BASE)
                and u.scheme=="https" and u.netloc in ("release-assets.githubusercontent.com","objects.githubusercontent.com")
                and not u.fragment and u.path.startswith(("/github-production-release-asset/","/github-production-release-asset-2e65be/")),
                "update_unsafe_redirect")
        self.redirects+=1
        return super().redirect_request(req,fp,code,msg,headers,newurl)


def download(url, limit, exact=None):
    asset=url.startswith(BASE)
    require(url==API or asset and re.fullmatch(re.escape(BASE)+r"v0\.11\.[0-9]{1,3}/(?:hub-update\.json|et-orbit-0\.11\.[0-9]{1,3}-linux-amd64\.tar\.gz)",url),
            "update_untrusted_url")
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=ssl.create_default_context()),Redirect(asset))
    req=urllib.request.Request(url,headers={"User-Agent":"EasyTier-Orbit-Hub-Updater",
        "Accept":"application/json" if url==API else "application/octet-stream","Accept-Encoding":"identity"})
    try:
        with opener.open(req,timeout=15) as response:
            require(response.status==200 and response.headers.get("Content-Encoding","identity")=="identity",
                    "update_invalid_response")
            length=response.headers.get("Content-Length")
            if length is not None:
                require(length.isdecimal() and int(length)<=limit and (exact is None or int(length)==exact),
                        "update_size_mismatch")
            data=bytearray()
            end=time.monotonic()+150
            while True:
                require(time.monotonic()<end,"update_network_timeout")
                block=response.read(min(65536,limit+1-len(data)))
                if not block: break
                data.extend(block)
                require(len(data)<=limit,"update_size_mismatch")
            require(exact is None or len(data)==exact,"update_size_mismatch")
            return bytes(data)
    except (OSError,urllib.error.URLError,TimeoutError):
        raise Problem("update_network_unavailable") from None


def choose_release(data, installed, channel):
    rows=exact_json(data,2*1024*1024)
    require(isinstance(rows,list) and len(rows)<=20 and channel in ("stable","preview"),"update_invalid_catalog")
    current=version(installed)
    candidates=[]
    for row in rows:
        if not isinstance(row,dict) or row.get("draft") is not False or type(row.get("prerelease")) is not bool: continue
        tag=row.get("tag_name")
        if not isinstance(tag,str) or not tag.startswith("v"): continue
        raw=tag[1:]
        try: candidate=version(raw)
        except Problem: continue
        if candidate<=current or row["prerelease"] and channel!="preview": continue
        assets=row.get("assets")
        require(isinstance(assets,list),"update_invalid_catalog")
        expected={MANIFEST_NAME,archive_name(raw)}
        found=[a for a in assets if isinstance(a,dict) and a.get("name") in expected]
        # Skip historical releases without the new signed-update protocol.
        if not any(a.get("name")==MANIFEST_NAME for a in found): continue
        require(len(found)==2 and {a.get("name") for a in found}==expected and
                all(a.get("state")=="uploaded" and a.get("browser_download_url")==BASE+tag+"/"+a["name"] for a in found),
                "update_invalid_catalog")
        candidates.append((candidate,raw,"preview" if row["prerelease"] else "stable"))
    require(len({c[1] for c in candidates})==len(candidates),"update_duplicate_version")
    return max(candidates)[1:] if candidates else None


def verify_signature(payload, signature, public_key):
    require(re.fullmatch("[0-9a-f]{64}",public_key) and re.fullmatch("[0-9a-f]{128}",signature),"update_signature_invalid")
    # OpenSSL is already required by the Debian installer. No private key or
    # user-supplied URL/command is ever accepted on the server.
    with tempfile.TemporaryDirectory(prefix="orbit-verify-") as work:
        root=Path(work)
        (root/"key.der").write_bytes(bytes.fromhex("302a300506032b6570032100"+public_key))
        (root/"payload").write_bytes(payload)
        (root/"sig").write_bytes(bytes.fromhex(signature))
        result=subprocess.run(["openssl","pkeyutl","-verify","-pubin","-keyform","DER",
            "-inkey",str(root/"key.der"),"-rawin","-in",str(root/"payload"),"-sigfile",str(root/"sig")],
            stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=15)
        require(result.returncode==0,"update_signature_invalid")


def verify_manifest(data, wanted, channel, public_key=PUBLIC_KEY):
    envelope=exact_json(data,8192)
    require(isinstance(envelope,dict) and set(envelope)=={"payload","signature"}
            and isinstance(envelope["payload"],str) and isinstance(envelope["signature"],str),
            "update_invalid_metadata")
    payload=envelope["payload"].encode("utf-8")
    verify_signature(payload,envelope["signature"],public_key)
    m=exact_json(payload,4096)
    require(isinstance(m,dict) and set(m)=={"product","version","channel","archive","bytes","sha256","db_schema","deployment_format"}
            and m["product"]==PRODUCT and m["version"]==wanted and m["channel"]==channel
            and m["archive"]==archive_name(wanted) and type(m["bytes"]) is int and 0<m["bytes"]<=MAX_ARCHIVE
            and isinstance(m["sha256"],str) and re.fullmatch("[0-9a-f]{64}",m["sha256"])
            and type(m["db_schema"]) is int and m["db_schema"]==SCHEMA
            and type(m["deployment_format"]) is int and m["deployment_format"]==DEPLOYMENT_FORMAT,
            "update_incompatible_manifest")
    return m


def extract(data, manifest, target):
    require(len(data)==manifest["bytes"] and hashlib.sha256(data).hexdigest()==manifest["sha256"],"update_digest_mismatch")
    prefix=manifest["archive"].removesuffix(".tar.gz")+"/"
    seen=set()
    total=0
    from io import BytesIO
    try:
        with tarfile.open(fileobj=BytesIO(data),mode="r:gz") as archive:
            for entry in archive:
                name=entry.name.removeprefix(prefix)
                require(entry.name==prefix+name and name in ALLOWED | {"MANIFEST"} and name not in seen
                        and entry.type in (tarfile.REGTYPE,tarfile.AREGTYPE)
                        and 0<=entry.size<=MAX_ARCHIVE,"update_unsafe_archive")
                total+=entry.size
                require(total<=MAX_EXPANDED,"update_archive_too_large")
                source=archive.extractfile(entry)
                require(source is not None,"update_unsafe_archive")
                with (target/name).open("xb") as out:
                    out.write(source.read(entry.size+1))
                require((target/name).stat().st_size==entry.size,"update_archive_truncated")
                seen.add(name)
    except (OSError,tarfile.TarError,EOFError):
        raise Problem("update_unsafe_archive") from None
    require(seen==ALLOWED | {"MANIFEST"} and (target/"VERSION").read_text(encoding="ascii").strip()==manifest["version"],
            "update_archive_incomplete")


def policy():
    path=ctl.ETC/POLICY_NAME
    if not os.path.lexists(path): return {"enabled":False,"channel":"stable"}
    s=path.lstat()
    require(stat.S_ISREG(s.st_mode) and s.st_uid==0 and not s.st_mode & 0o077 and s.st_size<=1024,"update_policy_invalid")
    data=exact_json(path.read_bytes(),1024)
    require(isinstance(data,dict) and set(data)=={"enabled","channel"} and type(data["enabled"]) is bool
            and data["channel"] in ("stable","preview"),"update_policy_invalid")
    return data


def atomic(path, value, mode):
    tmp=path.with_name(".orbit-update-"+secrets.token_hex(8))
    ctl.write(tmp,json.dumps(value,separators=(",",":"))+"\n",mode)
    try: os.replace(tmp,path)
    finally:
        if tmp.exists(): tmp.unlink()


def publish_status(current, config, outcome, candidate=None):
    version(current)
    if candidate is not None: version(candidate)
    atomic(ctl.DATA/STATUS_NAME,{"version":current,"enabled":config["enabled"],"channel":config["channel"],
        "result":outcome,"available":candidate,"checked_at":int(time.time())},0o644)


def units(install=False):
    for name, text in ((SERVICE,SERVICE_TEXT),(TIMER,TIMER_TEXT)):
        path=ctl.UNITS/name
        if os.path.lexists(path):
            info=path.lstat()
            require(stat.S_ISREG(info.st_mode) and info.st_uid==0 and not info.st_mode & 0o022
                    and info.st_size<4096 and path.read_text()==text,"unexpected_update_unit")
        elif install:
            require(ctl.system("show",name,"-p","LoadState","--value",check=False).stdout.strip()=="not-found",
                    "unexpected_update_unit")
            ctl.write(path,text,0o644)


def configure(plan, current, enable, preview=False):
    require(plan.hub and plan.quick,"update_requires_quick_hub")
    require(version(current_version(current))>=version("0.11.5"),"update_requires_initial_upgrade")
    config={"enabled":enable,"channel":"preview" if preview else "stable"}
    units(install=enable)
    # Policy is the authority; disable it before trying to stop a timer.
    atomic(ctl.ETC/POLICY_NAME,config,0o600)
    if enable:
        try:
            ctl.system("daemon-reload")
            ctl.system("enable","--now",TIMER)
        except BaseException:
            atomic(ctl.ETC/POLICY_NAME,config|{"enabled":False},0o600)
            raise
    elif os.path.lexists(ctl.UNITS/TIMER):
        ctl.system("disable","--now",TIMER)
    publish_status(current_version(current),config,"enabled" if enable else "disabled")
    print("[Orbit] PASS auto_update_"+("enabled" if enable else "disabled"))


def execute(plan, current, mode, preview=False, channel_override=None):
    require(plan.hub and plan.quick,"update_requires_quick_hub")
    installed=current_version(current)
    require(version(installed)>=version("0.11.5"),"update_requires_initial_upgrade")
    config=policy()
    if mode=="update-status":
        print("[Orbit] update",installed,config["channel"],"enabled" if config["enabled"] else "disabled")
        return
    if mode in ("update-enable","update-disable"):
        return configure(plan,current,mode=="update-enable",preview)
    if mode=="update-tick" and not config["enabled"]: return
    if channel_override is not None:
        require(channel_override in ("stable","preview"),"update_invalid_channel")
        config=config|{"channel":channel_override}
    elif preview: config=config|{"channel":"preview"}
    candidate=None
    try:
        publish_status(installed,policy(),"checking" if mode=="update-check" else "updating")
        chosen=choose_release(download(API,2*1024*1024),installed,config["channel"])
        if chosen is None:
            publish_status(installed,policy(),"up_to_date")
            print("[Orbit] PASS update_current")
            return
        candidate,release_channel=chosen
        prefix=BASE+"v"+candidate+"/"
        manifest=verify_manifest(download(prefix+MANIFEST_NAME,8192),candidate,release_channel)
        publish_status(installed,policy(),"available" if mode=="update-check" else "updating",candidate)
        if mode=="update-check":
            print("[Orbit] PASS update_available",candidate)
            return
        require(ctl.database_schema(plan)==SCHEMA,"update_manual_schema_upgrade_required")
        data=download(prefix+manifest["archive"],manifest["bytes"],manifest["bytes"])
        # Only a verified archive may reach staging and the existing root-owned
        # switch. No live services are stopped before all validation completes.
        with tempfile.TemporaryDirectory(prefix="orbit-hub-update-") as work:
            source=Path(work)
            extract(data,manifest,source)
            items=ctl.inputs(source,plan,current)
            mesh=ctl.read(ctl.ETC/"mesh.json")
            ctl.check_tls(plan,ctl.ETC/"cert.pem",ctl.ETC/"key.pem",source/"orbit-edge")
            selected=ctl.stage(items,plan,mesh,source=source)
            ctl.change(plan,"upgrade",selected)
        publish_status(candidate,policy(),"updated")
        print("[Orbit] PASS update_installed",candidate)
    except Exception:
        actual=current_version(ctl.verify_site(plan))
        publish_status(actual,policy(),"failed",candidate)
        raise


