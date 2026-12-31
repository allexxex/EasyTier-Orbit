#!/usr/bin/python3 -IB
"""Offline Debian deployments for EasyTier Orbit. No SSH, package manager or host routing changes."""
import argparse
from collections import Counter
from contextlib import closing
from hashlib import sha256
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import platform
import re
import secrets
import shutil
import socket
import ssl
import stat
import subprocess
import sys
import time

SRC = Path(__file__).resolve().parent
sys.path.insert(0, str(SRC))
from layout import APP, DATA, ETC, FILES, ET, RUN, TARGET, USER, Plan, Problem, require

OPT = Path(APP).parent
LINK = Path(APP)
ETC = Path(ETC)
DATA = Path(DATA)
UNITS = Path("/etc/systemd/system")
PATH = "/usr/sbin:/usr/bin:/sbin:/bin"
BASE = {"PATH": PATH, "LANG":"C.UTF-8", "NO_PROXY":"*"}
ROLES = ["host", "web", "rooms", "relay", "edge"]
NAMES = [f"et-orbit-{key}.service" for key in ROLES] + [TARGET]
VERSION = (SRC / "VERSION").read_text().strip()
SUPPORTED_VERSION = r"(?:0\.5\.[0-9]+|0\.(?:6\.0|10\.[01]|11\.(?:0|[1-9][0-9]{0,2}))(?:-dev(?:\.[23])?)?)"
UPSTREAM = ["easytier.service", "easytier-web.service"]


def unique(pairs):
    require(len(dict(pairs)) == len(pairs), "duplicate_json_field")
    return dict(pairs)


def read(path):
    require(path.is_file() and path.stat().st_size < 1024*1024, "config_missing_or_too_large")
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)


def load(path):
    plan = Plan(read(path))
    if not plan.hub and os.name == "posix":
        require(not path.stat().st_mode & 0o077, "relay_config_must_be_private")
    return plan


def plain(path):
    return stat.S_ISREG(path.lstat().st_mode)


def upgrade_order(value):
    """Order the supported historical builds: dev < dev.2 < dev.3 < final."""
    require(re.fullmatch(SUPPORTED_VERSION, value), "version")
    base, _, suffix = value.partition("-")
    parts = base.split(".")
    require(all(part == "0" or not part.startswith("0") for part in parts), "version")
    return (*map(int, parts), ("dev", "dev.2", "dev.3", "").index(suffix))


def check_manual_upgrade(current, source):
    # release_path has already validated the active directory's random suffix.
    # Refuse ambiguous state before staging files or stopping any services.
    require(plain(current / "VERSION") and plain(source / "VERSION"), "unexpected_symlink")
    installed = (current / "VERSION").read_text().strip()
    require(installed == current.name.rsplit("-", 1)[0], "installed_version_mismatch")
    requested = (source / "VERSION").read_text().strip()
    require(upgrade_order(requested) >= upgrade_order(installed), "upgrade_downgrade_refused")


def digest(path):
    require(plain(path), "unexpected_symlink")
    with path.open("rb") as stream:
        return sha256(stream.read()).hexdigest()


CORE_RECEIPT = "core-release.json"


def core_receipt(root):
    """New digests are authoritative only in a root-owned, installed release.

    --upstream directories and user-supplied media must still match the
    original distribution. Never import a receipt from the downloaded tar.
    """
    path = root / CORE_RECEIPT
    if not os.path.lexists(path):
        return {"version": "2.6.4", "hashes": ET}
    require(root.parent == OPT / "releases" and root.resolve() == root and
            re.fullmatch(SUPPORTED_VERSION + r"-[0-9a-f]{12}",root.name),
            "untrusted_core_receipt")
    for obj in (root.parent,root,path):
        info = obj.lstat()
        require(info.st_uid == 0 and not info.st_mode & 0o022, "untrusted_core_receipt")
    require(plain(path) and path.stat().st_size <= 1024, "untrusted_core_receipt")
    receipt = read(path)
    import upstream
    require(isinstance(receipt,dict) and set(receipt) == {"version","hashes"}
            and upstream.core_number(receipt["version"]) >= (2,7,2)
            and isinstance(receipt["hashes"],dict) and set(receipt["hashes"]) == set(ET)
            and receipt["hashes"]["easytier-web-embed"] == ET["easytier-web-embed"]
            and all(isinstance(h,str) and re.fullmatch("[a-f0-9]{64}",h)
                    for h in receipt["hashes"].values()),"untrusted_core_receipt")
    return receipt


def inputs(source, plan, upstream):
    require(plain(source/"VERSION"), "unexpected_symlink")
    require(re.fullmatch(SUPPORTED_VERSION, (source/"VERSION").read_text().strip()), "version")
    require(plain(source/"MANIFEST"), "unexpected_symlink")
    manifest = (source/"MANIFEST").read_text().splitlines()
    items = {}
    for line in manifest:
        h, sep, name = line.partition("  ")
        require(sep and name in FILES | {"hub.example.json","README.md","hub.py","promote.py","upstream.py","migrate.py","quick.py","hub_update.py"} and name not in items,
                "manifest_unexpected_entry")
        require(digest(source/name) == h, "package_digest")
        items[name] = source/name
    require(FILES <= items.keys(), "manifest_missing_entry")
    v=(source/"VERSION").read_text().strip().split("-")[0]
    if re.fullmatch(r"0\.11\.[0-9]{1,3}",v) and int(v.split(".")[-1])>=5:
        require("hub_update.py" in items,"manifest_missing_updater")
    receipt = core_receipt(upstream)
    if receipt["version"] != "2.6.4":
        items[CORE_RECEIPT] = upstream / CORE_RECEIPT
    for name in plan.runtime_files():
        path = upstream/name
        require(digest(path) == receipt["hashes"][name], "unexpected_runtime_component")
        items[name] = path
    return items


def cmd(*argv, check=True, timeout=90, env=BASE):
    p = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                       env=env, timeout=timeout, cwd="/", text=True)
    require(not check or p.returncode == 0, "command_failed_" + Path(argv[0]).name)
    return p


def system(*argv, **kwargs):
    return cmd("systemctl", *argv, **kwargs)


def old():
    state=[]
    for unit in UPSTREAM:
        result=system("show",unit,"--all","-p","LoadState,MainPID,InvocationID,ActiveState",check=False)
        fields=dict(line.split("=",1) for line in result.stdout.splitlines() if "=" in line)
        if fields.get("LoadState")=="not-found" and result.returncode in (0,4):
            state.append(None)
            continue
        require(result.returncode==0 and fields.get("LoadState") and fields.get("ActiveState") and
                fields.get("MainPID","").isdecimal() and "InvocationID" in fields,
                "cannot_verify_original_services")
        state.append(fields)
    return tuple(state)


def host():
    require(platform.system() == "Linux" and platform.machine()=="x86_64" and
            sys.version_info >= (3,11) and Path("/run/systemd/system").is_dir()
            and Path("/etc/debian_version").read_text().startswith("13."), "requires_debian13_amd64_systemd")
    require(os.geteuid() == 0, "root_required")
    for name in ["systemctl","ip","openssl","useradd","cp","getent","flock"]:
        require(shutil.which(name, path=PATH), "missing_"+name)


def collision_check(plan):
    handles = []
    try:
        for name, addr, number, kind in plan.sockets:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM if kind=="udp" else socket.SOCK_STREAM)
            handles.append(sock)
            try:
                sock.bind((addr,number))
                if kind=="tcp":
                    sock.listen(1)
            except OSError:
                raise Problem("port_unavailable_"+name+"_"+kind) from None
    finally:
        for sock in handles:
            sock.close()


def check_tls(plan, cert, key, edge):
    if not plan.hub:
        return
    require(cert and key and cert.is_file() and key.is_file(), "provide_cert_and_key")
    cert,key=cert.resolve(strict=True),key.resolve(strict=True)
    require(key.stat().st_uid==0 and not key.stat().st_mode & 0o077, "key_needs_root_0600")
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert,key,password=lambda: b"")
    child = BASE | {"ORBIT_DEVICE_LISTEN":plan.conf["device_listen"],
                    "ORBIT_DEVICE_TARGET":"127.0.0.1:17982", "ORBIT_WS_SOCKET":RUN+"/ws.sock",
                    "ORBIT_TLS_CERT":str(cert), "ORBIT_TLS_KEY":str(key)}
    # Check a verified edge executable from a trusted release only.
    cmd(str(edge), "-check", env=child)
    ip = re.fullmatch(r"[0-9.]+",plan.host)
    p = cmd("openssl","x509","-in",str(cert),"-noout","-checkip" if ip else "-checkhost",plan.host)
    require("does match certificate" in p.stdout, "device_certificate_name_mismatch")
    sans = cmd("openssl","x509","-noout","-in",str(cert),"-ext","subjectAltName").stdout
    require(("IP Address:" if ip else "DNS:") in sans, "certificate_requires_SAN")


def write(path, content, mode=0o600):
    with path.open("xb") as stream:
        stream.write(content if isinstance(content, bytes) else content.encode())
        os.fchmod(stream.fileno(), mode)
        stream.flush()
        os.fsync(stream.fileno())


def save(path, value):
    write(path,json.dumps(value,indent=2)+"\n")


def swap(link, target):
    temp = link.with_name(".swap-"+secrets.token_hex(8))
    temp.symlink_to(target)
    os.replace(temp, link)


def unit_files(plan, mesh):
    commands = {}
    if plan.hub:
        commands.update(host=f"/usr/bin/python3 -IBu {APP}/webbridge.py host",
                        web=f"/usr/bin/python3 -IBu {APP}/webbridge.py private",
                        rooms=APP+"/et-rooms")
    if plan.local:
        commands["relay"] = APP+"/easytier-core "+" ".join(plan.relay_args(mesh))
    if plan.hub:
        commands["edge"] = APP+"/orbit-edge"
    files = {}
    for role, command in commands.items():
        name = f"et-orbit-{role}.service"
        deps = {"host":[],"web":["host"],"rooms":["host","web"],"relay":[],
                "edge":["host","web","rooms"]}[role]
        unit = ["[Unit]", "Description=EasyTier Orbit "+role, "PartOf="+TARGET,
                "After=network.target"+"".join(" et-orbit-"+dep+".service" for dep in deps),
                "StartLimitIntervalSec=120", "StartLimitBurst=6",
                "", "[Service]", "Type=exec","UMask=0077", "LimitCORE=0", "Restart=on-failure",
                "RestartSec=4", "TimeoutStopSec=24", "KillMode=mixed", "PrivateTmp=yes",
                "PrivateDevices=yes", "ProtectHome=yes", "ProtectSystem=strict", "NoNewPrivileges=yes",
                "RestrictSUIDSGID=yes","RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK",
                "EnvironmentFile="+str(ETC / (role+".env"))]
        if role != "web":
            unit += ["User="+USER,"Group="+USER,"CapabilityBoundingSet="]
        if role == "host":
            unit += ["RuntimeDirectory="+USER,"RuntimeDirectoryMode=0700","RuntimeDirectoryPreserve=restart"]
        if role == "web":
            unit += ["PrivateNetwork=yes",
                     "CapabilityBoundingSet=CAP_SETUID CAP_SETGID CAP_NET_ADMIN CAP_SYS_PTRACE CAP_DAC_OVERRIDE",
                     "ReadWritePaths="+RUN+" "+str(DATA/"web")]
        if role in ("rooms","relay"):
            path = str(DATA/role)
            unit += ["WorkingDirectory="+path, "Environment=HOME="+path, "ReadWritePaths="+path]
        if role=="rooms" and plan.quick:
            unit += ["LoadCredential=mesh.json:"+str(ETC/"mesh.json"),
                     "LoadCredential=bootstrap.crt:"+str(ETC/"cert.pem")]
        if role == "edge":
            unit += ["LoadCredential=cert.pem:"+str(ETC/"cert.pem"), "LoadCredential=key.pem:"+str(ETC/"key.pem"),
                     "Environment=ORBIT_TLS_CERT=%d/cert.pem ORBIT_TLS_KEY=%d/key.pem"]
        # Never pass secrets on a systemd command line. The private wrapper
        # invokes upstream Web after dropping its privileges.
        unit += ["ExecStart="+command, "StandardOutput=null" if role=="relay" else "StandardOutput=journal"]
        if role=="relay":
            unit.append("StandardError=null")
        files[name] = "\n".join(unit)+"\n"
    files[TARGET] = ("[Unit]\nDescription=EasyTier Orbit services\nWants="+" ".join(files)+
                     "\nAfter=network.target\n\n[Install]\nWantedBy=multi-user.target\n")
    return files


def environment(values):
    for key, value in values.items():
        require(re.fullmatch("[A-Z_]+",key) and re.fullmatch(r"[-A-Za-z0-9:/,._]*",str(value)),
                "unsafe_environment_value")
    return "".join(f"{key}={value}\n" for key,value in values.items())


def random_mesh(plan):
    return {"name":"orbit-"+secrets.token_hex(16),"secret":secrets.token_hex(32),
            "networks":["room-"+secrets.token_hex(16) for _ in range(plan.capacity)]}


def prepare_config(plan, cert, key):
    ETC.mkdir(mode=0o700)
    save(ETC/"site.json", plan.conf)
    mesh = random_mesh(plan) if plan.hub else plan.conf["backbone"]
    save(ETC/"mesh.json",mesh)
    creds={}
    if plan.hub:
        creds = {k:secrets.token_hex(24) for k in ("web","hook","admin","registration")}
        write(ETC/"cert.pem",cert.read_bytes())
        write(ETC/"key.pem",key.read_bytes())
        for name,profile in plan.remote_configs(mesh).items():
            save(ETC/f"relay-{name}.json",profile)
        # Registration is configured before binding device HTTPS. Delete this
        # bootstrap value from the unit after a successful first health check.
        save(ETC/"first-login.json", {key:creds[key] for key in ("admin","registration")})
    for role, values in plan.environments(mesh,creds).items():
        if role == "rooms":
            values["ROOMS_INITIAL_REGISTRATION_PASSWORD"]=creds["registration"]
        write(ETC/(role+".env"), environment(values))
    return mesh


def finalize_bootstrap():
    path=ETC/"rooms.env"
    lines=path.read_text().splitlines(keepends=True)
    if any(line.startswith("ROOMS_INITIAL_REGISTRATION_PASSWORD=") for line in lines):
        tmp=ETC/(".bootstrap-"+secrets.token_hex(8))
        remove = ("ROOMS_INITIAL_REGISTRATION_PASSWORD=",)
        if any(line.strip()=="ROOMS_QUICK=true" for line in lines):
            remove += ("ROOMS_ADMIN_PASSWORD=",)
        write(tmp,"".join(line for line in lines if not line.startswith(remove))+
              "ROOMS_REQUIRE_INITIALIZED=true\n")
        os.replace(tmp,path)


def unit_names(plan):
    return [f"et-orbit-{r}.service" for r in ROLES
            if (r=="relay" and plan.local) or (r!="relay" and plan.hub)] + [TARGET]


def units_unused():
    for name in NAMES:
        path=UNITS/name
        require(not os.path.lexists(path) and system("show",name,"-p","LoadState","--value",check=False).stdout.strip()=="not-found",
                "orbit_unit_already_exists")


def stage(items, plan, mesh, source=None):
    source = SRC if source is None else source
    target_version=(source/"VERSION").read_text().strip()
    require(re.fullmatch(SUPPORTED_VERSION,target_version),"version")
    release = OPT/"releases"/(target_version+"-"+secrets.token_hex(6))
    release.mkdir()
    release.chmod(0o755)
    for name,item in items.items():
        write(release/name,item.read_bytes(),0o755 if name in ET or name in ("orbitctl.py","et-rooms","orbit-edge") else 0o644)
        require(digest(release/name)==digest(item),"release_copy_error")
    (release/"units").mkdir()
    (release/"units").chmod(0o755)
    for name,content in unit_files(plan,mesh).items():
        write(release/"units"/name,content,0o644)
    write(release/"MANIFEST",(source/"MANIFEST").read_bytes(),0o644)
    return release


def status_call(port, path, headers=None, tls=None, addr="127.0.0.1"):
    with closing(HTTPConnection(addr,port,timeout=4)) as conn:
        conn.connect()
        if tls:
            ctx,name=tls
            conn.sock=ctx.wrap_socket(conn.sock,server_hostname=name)
        conn.request("GET",path,headers=headers or {})
        res=conn.getresponse()
        require(res.status==200,"unexpected_health_status")
        return json.loads(res.read(1048576))


def probe(plan):
    for name in unit_names(plan):
        require(system("is-active","--quiet",name,check=False).returncode==0, "inactive_"+name)
    if plan.local:
        p=plan.local.get("rpc_port",21111)
        rows = json.loads(cmd(APP+"/easytier-cli","-p","127.0.0.1:"+str(p),"-n","orbit-"+plan.local["id"],
                              "-o","json","peer","list",timeout=8).stdout)
        require(any(row.get("hostname")=="orbit-"+plan.local["id"] and row.get("cost")=="Local"
                    for row in rows), "relay_rpc")
    if not plan.hub:
        return
    for role in ("admin","device"):
        health = status_call(plan.ports[role],"/healthz")
        require(health.get("service")==role and health.get("status")=="ok","wrong_api")
    token=dict(l.split("=",1) for l in (ETC/"web.env").read_text().splitlines())["ROOMS_WEB_TOKEN"]
    require(isinstance(status_call(plan.ports["web"],"/api/internal/sessions",{"X-Internal-Auth":token}),list),
            "web_internal_api")
    require(stat.S_ISSOCK(Path(RUN+"/ws.sock").lstat().st_mode),"websocket_not_ready")
    # A quick installation may later serve a public certificate for a
    # hostname unknown to the installer. Pin the exact local leaf in that case.
    cert = ETC/"cert.pem"
    if plan.quick and os.path.lexists(DATA/"rooms"/"gateway.pem"):
        cert = DATA/"rooms"/"gateway.pem"
        require(plain(cert) and cert.stat().st_size <= 128*1024, "invalid_gateway_certificate")
    if plan.quick:
        ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        leaf=cert.read_text(encoding="ascii").split("-----END CERTIFICATE-----",1)[0]
        ctx.load_verify_locations(cadata=leaf+"-----END CERTIFICATE-----\n")
        ctx.check_hostname=False
    else:
        ctx=ssl.create_default_context(cafile=str(cert))
    ctx.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    for role in ("device","admin"):
        bind=plan.conf.get(role+"_listen")
        if not bind:
            continue
        addr,number=bind.split(":")
        response=status_call(int(number),"/healthz",tls=(ctx,plan.host),
                             addr="127.0.0.1" if addr=="0.0.0.0" else addr)
        require(response.get("service")==role,"wrong_tls_api")


def relay_status(plan):
    """Read only local RPC snapshots. Never relay CLI data or site identifiers."""
    require(plan.local is not None, "local_relay_required")
    name = "orbit-" + plan.local["id"]
    expected = {"orbit-" + item["id"] for item in plan.relays} - {name}
    rpc = "127.0.0.1:" + str(plan.local.get("rpc_port", 21111))

    def query(action):
        result = cmd(APP+"/easytier-cli", "-p", rpc, "-n", name, "-o", "json", "peer",
                     action, timeout=8)
        return json.loads(result.stdout, object_pairs_hook=unique)

    local, links, rooms, distribution = "unknown", "?", "?", "unknown"
    error = None
    try:
        peers = query("list")
        require(isinstance(peers, list) and all(
            isinstance(p, dict) and isinstance(p.get("hostname"), str)
            and isinstance(p.get("cost"), str) for p in peers), "invalid_snapshot")
        local = "online" if any(p["hostname"] == name and p["cost"] == "Local"
                                for p in peers) else "offline"
        links = len(expected & {p["hostname"] for p in peers if p["cost"] == "p2p"})
        if local == "offline":
            error = "relay_local_offline"
        else:
            networks = query("list-foreign")
            require(isinstance(networks, dict) and all(
                isinstance(network, dict) and isinstance(network.get("peers"), list)
                for network in networks.values()), "invalid_snapshot")
            # Counts are local per-room peer records, not user identities.
            buckets = Counter(len(network["peers"]) for network in networks.values())
            rooms = len(networks)
            distribution = ",".join(f"{count}x{buckets[count]}" for count in sorted(buckets)) or "none"
            if links != len(expected):
                error = "relay_backbone_incomplete"
    except (OSError, ValueError, Problem, subprocess.SubprocessError, RecursionError):
        error = "relay_snapshot_unavailable"
    print(f"[Orbit] relay-status local={local} backbone={links}/{len(expected)} "
          f"rooms={rooms} connections={distribution}")
    if error:
        raise Problem(error)


def failure_state(error):
    # Capture a failed unit before fallback restarts it. Never print full
    # 'systemctl status' output, process arguments or journal messages.
    name=str(error).removeprefix("inactive_")
    if name not in NAMES or not name.endswith(".service"):
        return error
    keys=("ActiveState","SubState","Result","ExecMainStatus","NRestarts")
    try:
        output=system("show",name,"-p",",".join(keys),timeout=4).stdout
        fields=dict(line.split("=",1) for line in output.splitlines() if "=" in line)
        values=[fields[k] for k in keys]
        if all(re.fullmatch("[a-zA-Z0-9-]{1,32}",value) for value in values):
            return Problem(str(error)+"_"+"_".join(values))
    except (OSError,ValueError,KeyError,Problem,subprocess.SubprocessError):
        pass
    return error


def wait_ready(plan, first=False):
    end=time.monotonic()+65
    while True:
        try:
            probe(plan)
            if first and plan.hub:
                require(status_call(plan.ports["device"],"/healthz")["registration_password_required"] is True,
                        "registration_not_protected")
            return
        except (OSError,ValueError,KeyError,Problem,subprocess.SubprocessError) as e:
            if time.monotonic() >= end:
                if isinstance(e,Problem):
                    raise failure_state(e) from None
                raise Problem("service_readiness_"+type(e).__name__) from None
            time.sleep(1)


def verify_site(plan):
    for name in unit_names(plan):
        link=UNITS/name
        require(link.is_symlink() and link.readlink()==LINK/"units"/name,"unexpected_unit_owner")
    return release_path(LINK)


def release_path(link):
    p=link.readlink()
    require(p.parent==OPT/"releases" and re.fullmatch(SUPPORTED_VERSION + r"-[0-9a-f]{12}",p.name)
            and p.is_dir() and p.resolve()==p,"bad_release_link")
    return p


def check_site(plan):
    for path in [OPT, ETC, DATA, Path(RUN)]:
        require(not os.path.lexists(path), "existing_orbit_path")
    units_unused()
    require(not (plan.hub and plan.host.endswith((".example", ".test", ".invalid"))) and
            not any(r["endpoint"].startswith(("192.0.2.", "198.51.100.", "203.0.113.")) for r in plan.relays),
            "replace_documentation_addresses")
    require(all(cmd("getent", db, USER, check=False).returncode==2 for db in ("passwd","group")),
            "user_or_group_collision")
    collision_check(plan)


def preflight(plan, cert, key):
    check_site(plan)
    check_tls(plan,cert,key,SRC/"orbit-edge")


def install(plan, items, cert, key):
    preflight(plan,cert,key)
    import pwd
    mesh=prepare_config(plan,cert,key)
    OPT.mkdir()
    OPT.chmod(0o755)
    (OPT/"releases").mkdir()
    (OPT/"releases").chmod(0o755)
    release=stage(items,plan,mesh)
    cmd("useradd","--system","--no-create-home","--user-group","--home-dir",str(DATA),
        "--shell","/usr/sbin/nologin",USER)
    user=pwd.getpwnam(USER)
    DATA.mkdir()
    DATA.chmod(0o711)
    for role in ["rooms","web","relay"]:
        child=DATA/role
        child.mkdir(mode=0o700)
        os.chown(child,user.pw_uid,user.pw_gid)
    swap(LINK,release)
    for name in unit_names(plan):
        (UNITS/name).symlink_to(LINK/"units"/name)
    activate(plan,first=True)
    if plan.hub and plan.quick:
        import hub_update
        hub_update.ensure_panel(plan,release)
    print("[Orbit] PASS install")
    if plan.hub:
        print("[Orbit] first login file /etc/et-orbit/first-login.json (root only)")
        for name in plan.remote_configs(mesh):
            print("[Orbit] private relay profile /etc/et-orbit/relay-"+name+".json")


def stop(plan):
    system("stop",TARGET,*unit_names(plan)[:-1],timeout=150)
    for unit in unit_names(plan):
        state=system("show",unit,"-p","ActiveState","--value").stdout.strip()
        require(state in ("inactive","failed"),"orbit_not_stopped")


def backup(plan):
    # Consistent copy of both DBs, issuer state and config while all writers are stopped.
    parent=OPT/"backups"
    parent.mkdir(exist_ok=True,mode=0o700)
    dest=parent/(time.strftime("%Y%m%d-%H%M%S")+"-"+secrets.token_hex(4))
    dest.mkdir(mode=0o700)
    for path in (ETC,DATA):
        cmd("cp","-a","--",str(path),str(dest/("config" if path==ETC else "state")),timeout=300)
    write(dest/"release",str(release_path(LINK))+"\n")
    print("[Orbit] backup",dest)
    return dest


def start(plan,first=False):
    system("daemon-reload")
    system("reset-failed",*unit_names(plan),check=False)
    system("start",TARGET,*unit_names(plan)[:-1])
    wait_ready(plan,first=first)


def activate(plan,first):
    try:
        start(plan,first=first)
        if plan.hub and first:
            finalize_bootstrap()
        system("enable",TARGET)
    except BaseException:
        stop(plan)
        print("[Orbit] STOP new_services_stopped_use_recover")
        raise


def recover(plan):
    first=False
    if plan.hub:
        lines=(ETC/"rooms.env").read_text().splitlines()
        first=any(line.startswith("ROOMS_INITIAL_REGISTRATION_PASSWORD=") for line in lines)
        require(first or "ROOMS_REQUIRE_INITIALIZED=true" in lines,"missing_bootstrap_guard")
    activate(plan,first)
    print("[Orbit] PASS recover")


def database_schema(plan):
    if not plan.hub:
        return 0
    import sqlite3
    path=DATA/"rooms"/"rooms.db"
    if not path.exists():
        return 0
    require(plain(path),"unexpected_database_link")
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=5)) as con:
        row=con.execute("PRAGMA user_version").fetchone()
        require(row is not None and type(row[0]) is int and row[0]>=0,"invalid_database_schema")
        return row[0]


def change(plan, command, selected=None, *, expected_schema=None):
    current=verify_site(plan)
    if selected:
        require(selected!=current,"same_release")
    # The active release may have stopped working after a successful upgrade.
    # Still verify ownership, stop all writers and back up before switching.
    if command!="rollback":
        probe(plan)
    stop(plan)
    # et-rooms owns an EXCLUSIVE SQLite lock for its entire lifetime. Read
    # the actual schema only after all writers have stopped, before swapping.
    try:
        prior_schema=database_schema(plan)
        if expected_schema is not None:
            require(prior_schema==expected_schema,"update_manual_schema_upgrade_required")
        if command=="rollback" and selected and prior_schema>=3:
            v=(selected/"VERSION").read_text().strip()
            require(re.fullmatch(r"0\.11\.[0-9]{1,3}",v) and int(v.split(".")[-1])>=4,"rollback_requires_preupgrade_database_backup")
    except BaseException:
        start(plan)
        raise
    try:
        backup(plan)
        if selected:
            swap(LINK,selected)
        start(plan)
        if selected:
            if plan.hub and plan.quick:
                import hub_update
                hub_update.ensure_panel(plan,selected)
            swap(OPT/"previous",current)
    except BaseException:
        stop(plan)
        # A schema-changing manual migration cannot be rolled back by
        # switching executables. Never claim success or discard live data.
        if database_schema(plan)!=prior_schema:
            print("[Orbit] STOP database_schema_changed_restore_preupgrade_backup_before_downgrade")
            raise Problem("upgrade_schema_changed_recovery_required")
        swap(LINK,current)
        start(plan)
        if plan.hub and plan.quick:
            import hub_update
            hub_update.ensure_panel(plan,current)
        print("[Orbit] PASS original_release_restored")
        raise
    print("[Orbit] PASS",command)


def rotate(plan, cert, key):
    require(plan.hub, "hub_required")
    require(not plan.quick, "renew_in_orbit_web_panel")
    check_tls(plan,cert,key,LINK/"orbit-edge")
    old_pair=[(ETC/name).read_bytes() for name in ("cert.pem","key.pem")]
    def apply(pair):
        for name,data in zip(("cert.pem","key.pem"),pair):
            temp=ETC/(".cert-"+secrets.token_hex(8))
            write(temp,data)
            os.replace(temp,ETC/name)
        system("restart","et-orbit-edge.service")
        wait_ready(plan)
    try:
        apply([cert.read_bytes(),key.read_bytes()])
    except BaseException:
        apply(old_pair)
        raise
    print("[Orbit] PASS renew")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version="EasyTier Orbit "+VERSION)
    parser.add_argument("action",choices=["plan","check","install","status","relay-status","backup","upgrade","rollback","recover","renew","update-status","update-tick","update-panel"])
    parser.add_argument("--config",type=Path,help="hub or protected relay JSON profile")
    parser.add_argument("--upstream",type=Path,default=Path("/opt/easytier"),help="original EasyTier 2.6.4 binary directory")
    parser.add_argument("--cert",type=Path,help="TLS fullchain PEM")
    parser.add_argument("--key",type=Path,help="TLS private key PEM, mode 0600")
    parser.add_argument("--apply",action="store_true",help="explicitly perform state changes")
    args=parser.parse_args()
    action=args.action
    initial=action in ("plan","check","install")
    require(initial==bool(args.config),"config_only_for_plan_check_install")
    require(action in ("plan","check","status","relay-status","update-status") or args.apply,"explicit_apply_required")
    if action=="update-tick":
        require(bool(os.getenv("INVOCATION_ID")) and SRC==LINK.resolve(), "update_timer_only")
    if action=="plan":
        plan=load(args.config)
        print("Role",plan.conf["role"])
        for name,addr,port,proto in plan.sockets:
            print("Listen",name,addr+":"+str(port),proto)
        if plan.hub:
            print("Device",plan.conf.get("device_url",plan.conf["device_listen"]),"WSS same public port")
            print("Admin",plan.conf.get("admin_listen","SSH to 127.0.0.1:"+str(plan.ports["admin"])))
        print("Units"," ".join(unit_names(plan)))
        print("[Orbit] PASS plan")
        return
    if action=="update-panel":
        import hub_update
        hub_update.panel_worker()
        return
    host()
    os.umask(0o077)
    # Serialize installs and changes without creating any preflight file.
    # A co-located relay holds the same lock during each heartbeat. Only
    # the daily timer waits, keeping panel, CLI and relay calls fail-fast.
    with closing(Lock(wait=120 if action=="update-tick" else 0)):
        if action=="update-tick" and SRC!=LINK.resolve():
            # A concurrent upgrade switched releases while we waited.
            return
        before=old()
        try:
            if initial:
                plan=load(args.config)
                items=inputs(SRC,plan,args.upstream)
                if action=="check":
                    preflight(plan,args.cert,args.key)
                    print("[Orbit] PASS check")
                else:
                    install(plan,items,args.cert,args.key)
                return
            plan=load(ETC/"site.json")
            current=verify_site(plan)
            if action.startswith("update-"):
                import hub_update
                hub_update.execute(plan,current,action)
            elif action=="status":
                probe(plan)
                print("[Orbit] PASS status",plan.conf["role"],current.name)
            elif action=="relay-status":
                relay_status(plan)
            elif action=="renew":
                rotate(plan,args.cert,args.key)
            elif action=="recover":
                recover(plan)
            elif action=="upgrade":
                check_manual_upgrade(current, SRC)
                mesh=read(ETC/"mesh.json")
                items=inputs(SRC,plan,current)
                if plan.hub:
                    check_tls(plan,ETC/"cert.pem",ETC/"key.pem",SRC/"orbit-edge")
                change(plan,action,stage(items,plan,mesh))
            elif action=="backup":
                change(plan,action)
            elif action=="rollback":
                previous=release_path(OPT/"previous")
                require(previous!=current,"missing_previous_release")
                inputs(previous,plan,previous)
                change(plan,action,previous)
        finally:
            require(old()==before,"original_service_state_changed")
            print("[Orbit] PASS original_services_unchanged")


class Lock:
    def __init__(self, *, wait=0):
        import fcntl
        self.fd=os.open("/opt",os.O_RDONLY|os.O_DIRECTORY)
        try:
            deadline=time.monotonic()+wait
            while True:
                try:
                    fcntl.flock(self.fd,fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return
                except BlockingIOError:
                    remaining=deadline-time.monotonic()
                    if remaining<=0:
                        raise Problem("another_installation_running") from None
                    time.sleep(min(1,remaining))
        except BaseException:
            self.close()
            raise

    def close(self):
        os.close(self.fd)


if __name__=="__main__":
    try:
        main()
    except Problem as error:
        sys.exit("[Orbit] STOP "+str(error))
    except (Exception,KeyboardInterrupt) as error:
        # Avoid disclosing any credential, URL token, command line or API content.
        sys.exit("[Orbit] STOP "+type(error).__name__)

