"""Independent EasyTier relay. Never import site credentials or change hub units."""
import argparse
from contextlib import closing, contextmanager, ExitStack
import getpass
from hashlib import sha256
from http.client import HTTPSConnection
import json
import os
from pathlib import Path
import re
import secrets
import signal
import ssl
import stat
import subprocess
import sys
import time
from types import SimpleNamespace
from urllib.parse import urlsplit
import warnings

import orbitctl as ctl
import upstream
from layout import ET, Plan, Problem, device_host, endpoint, port, require


NAME = "et-orbit-node"
SERVICE = NAME + ".service"
UNIT = ctl.UNITS / SERVICE
OPT = Path("/opt") / NAME
ETC = Path("/etc") / NAME
ACTIVE = ETC / "current"
RUNTIME = Path("/run") / NAME
DEFAULT_PROFILE = Path("/root/relay-relay1.json")
DEFAULT_RPC = 21112
BINARIES = ("easytier-core", "easytier-cli")
DRIFT = "relay_installation_changed"


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # Do not echo an accidentally pasted access code.
        raise Problem("invalid_arguments_see_help")


def options(argv):
    p = Parser(prog="install-relay.sh", allow_abbrev=False,
               description="独立中继。无参数进入向导。指定配置时默认只预检，加 --apply 才写入。")
    source = p.add_mutually_exclusive_group()
    source.add_argument("--profile", type=Path, help="管理面板下载的本机中继 JSON（root，0600）")
    source.add_argument("--claim", help="设备接入 HTTPS 地址，接入码在确认后单独输入")
    source.add_argument("--status", action="store_true", help="只读检查中继")
    source.add_argument("--rollback", action="store_true", help="恢复上一次保存的中继配置")
    p.add_argument("--update", action="store_true", help="更新已安装中继配置，会重启本节点")
    p.add_argument("--code-file", type=Path, help="仅限 --claim，接入码文件（root，0600）")
    p.add_argument("--origin", help="导入面板中继配置时使用的设备接入 HTTPS 地址")
    p.add_argument("--fingerprint", help="通过 IPv4 领取时，指定管理机终端给出的完整 SHA-256 证书指纹")
    p.add_argument("--port", type=int, help="覆盖内部 TCP 和 UDP 端口，默认采用面板值")
    p.add_argument("--rpc-port", type=int, help="本地回环 RPC 端口，默认 21112")
    p.add_argument("--upstream", type=Path, help="原版 EasyTier 组件目录或官方 ZIP")
    p.add_argument("--offline", action="store_true", help="只使用本地组件和配置")
    p.add_argument("--apply", action="store_true", help="确认执行")
    a = p.parse_args(argv)
    require(a.code_file is None or a.claim, "code_file_requires_claim")
    require(a.claim is None or a.claim and not a.offline, "claim_requires_https")
    if a.origin is not None:
        require(a.profile and not a.offline, "origin_requires_online_profile")
        device_host(a.origin)
    if a.fingerprint is not None:
        require(a.claim or a.origin, "fingerprint_requires_claim_or_origin")
        a.fingerprint = claim_fingerprint(a.claim or a.origin, a.fingerprint)
    if a.port is not None:
        port(a.port)
    if a.rpc_port is not None:
        port(a.rpc_port)
    if a.status or a.rollback:
        require(not (a.update or a.upstream or a.port or a.rpc_port or a.offline or a.status and a.apply),
                "conflicting_relay_action")
    require(not a.apply or a.profile or a.claim or a.rollback, "relay_source_required")
    return a


def ask(message, default=""):
    value = input(message + (f" [{default}]" if default else "") + " > ").strip()
    require(len(value) < 1024 and not any(ord(c) < 32 for c in value), "invalid_input")
    return value or default


def wizard(a):
    print(f"\nEasyTier Orbit {ctl.VERSION}  |  独立游戏中继")
    if not a.update and os.path.lexists(ACTIVE):
        print("中继已安装。更新请使用 --update，回退请使用 --rollback。")
        a.status = True
        return
    method = "1" if a.offline else ask("1  导入配置文件    2  使用接入码    0  取消", "1")
    if method == "1":
        a.profile = Path(ask("管理员下载的本机中继配置文件", str(DEFAULT_PROFILE)))
    elif method == "2":
        a.claim = ask("设备接入 HTTPS 地址，含外部端口")
        if re.fullmatch(r"[0-9.]+", device_host(a.claim)):
            value = ask("自签证书请粘贴管理机终端的完整 SHA-256 指纹，使用公共可信证书才直接回车")
            if value:
                a.fingerprint = claim_fingerprint(a.claim, value)
    else:
        raise Problem("cancelled")
    if a.port is None:
        value = ask("内部游戏端口，直接回车沿用面板设置（默认 21010）")
        if value:
            require(re.fullmatch("[1-9][0-9]{0,4}", value), "invalid_port")
            a.port = port(int(value))


def private_file(path, maximum=1024 * 1024):
    require(path.is_absolute() and path.is_file() and path.resolve(strict=True) == path,
            "private_file_required")
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_nlink == 1
                and stat.S_IMODE(info.st_mode) == 0o600 and 0 < info.st_size <= maximum,
                "private_file_requires_root_0600")
        raw = stream.read(maximum + 1)
        require(len(raw) == info.st_size, "private_file_changed")
        return raw


def parse(raw):
    require(0 < len(raw) <= 1024 * 1024, "invalid_relay_profile")
    spec = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=ctl.unique)
    require(isinstance(spec, dict), "invalid_relay_profile")
    # Keep node-specific control credentials out of all EasyTier configuration,
    # service environments and previous profile generations.
    update = None
    if "update" in spec:
        update = spec.pop("update")
        require(type(update) is dict and set(update) == {"origin", "token"}
                and isinstance(update["token"], str) and re.fullmatch("[0-9a-f]{64}", update["token"])
                and isinstance(update["origin"], str), "invalid_relay_update_profile")
        if update["origin"]:
            device_host(update["origin"])
    plan = Plan(spec)
    plan.update = update
    require(not plan.hub, "expected_relay_profile")
    require(not any(r["endpoint"].startswith(("192.0.2.", "198.51.100.", "203.0.113."))
                    for r in plan.relays), "replace_documentation_addresses")
    return plan


def configured(plan, a):
    host, number = endpoint(plan.local["listen"])
    plan.local["listen"] = f"{host}:{a.port or number}"
    # The panel can request any unreserved listener. Leave that port for
    # game traffic even when it happens to be the node's default RPC port.
    default_rpc = 21111 if (a.port or number) == DEFAULT_RPC else DEFAULT_RPC
    plan.local["rpc_port"] = a.rpc_port or plan.local.get("rpc_port", default_rpc)
    result = Plan(plan.conf)  # Recheck collisions and recalculate the bound sockets.
    result.update = plan.update
    return result


def read_code(path):
    if path:
        code = private_file(path, 128).decode("ascii").strip()
    else:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            code = getpass.getpass("一次性中继接入码（隐藏输入） > ").strip()
    require(re.fullmatch("[a-f0-9]{64}", code), "invalid_relay_code")
    return code


def claim_fingerprint(origin, value):
    require(re.fullmatch(r"[0-9.]+", device_host(origin)), "fingerprint_requires_ipv4")
    digest = value.replace(":", "").replace(" ", "").lower()
    require(re.fullmatch(r"[0-9a-f]{64}", digest), "expected_full_sha256")
    return digest


def check_leaf(conn, fingerprint):
    # Never allow HTTPConnection.send to reconnect after we check the leaf.
    conn.auto_open = False
    conn.connect()
    leaf = conn.sock.getpeercert(binary_form=True)
    require(leaf and secrets.compare_digest(sha256(leaf).hexdigest(), fingerprint),
            "certificate_fingerprint_mismatch")
    return leaf


def device_post(origin, path, body, fingerprint=None, token=None):
    require((path == "/api/relay/claim" and token is None) or
            (path == "/api/relay/heartbeat" and isinstance(token, str) and re.fullmatch("[a-f0-9]{64}", token)),
            "invalid_device_request")
    host = device_host(origin)
    number = urlsplit(origin).port or 443
    if fingerprint is None:
        tls = ssl.create_default_context()
    else:
        fingerprint = claim_fingerprint(origin, fingerprint)
        # Only the discovery handshake skips CA validation. Never send HTTP
        # data on this socket. Trust comes from the operator's independent pin.
        probe = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        probe.minimum_version = ssl.TLSVersion.TLSv1_2
        probe.check_hostname = False
        probe.verify_mode = ssl.CERT_NONE
        with closing(HTTPSConnection(host, number, timeout=15, context=probe)) as discovery:
            leaf = check_leaf(discovery, fingerprint)
        # Validate time and server purpose via OpenSSL, even for a self-signed
        # leaf issued before the NAT address was known. No global trust change.
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        tls.check_hostname = False
        tls.load_verify_locations(cadata=leaf)
        tls.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    tls.minimum_version = ssl.TLSVersion.TLSv1_2
    with closing(HTTPSConnection(host, number, timeout=15, context=tls)) as conn:
        if fingerprint is not None:
            check_leaf(conn, fingerprint)
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if token is not None:
            headers["Authorization"] = "Bearer " + token
        conn.request("POST", path, body=json.dumps(body).encode(), headers=headers)
        response = conn.getresponse()
        if token is not None:
            require(response.status == 200 and response.headers.get_content_type() == "application/json",
                    "relay_heartbeat_rejected")
            return response.read(4097)
        require(response.status != 429, "claim_rate_limited")
        require(response.status != 403, "relay_code_expired_or_used")
        require(response.status == 200 and response.headers.get_content_type() == "application/json",
                "claim_rejected")
        return response.read(1024 * 1024 + 1)


def claim(origin, code, fingerprint=None):
    return parse(device_post(origin, "/api/relay/claim", {"code": code}, fingerprint))


def unit():
    return f"""[Unit]
Description=EasyTier Orbit standalone relay
After=network.target
StartLimitIntervalSec=120
StartLimitBurst=6

[Service]
Type=exec
DynamicUser=yes
User={NAME}
RuntimeDirectory={NAME}
RuntimeDirectoryMode=0700
WorkingDirectory={RUNTIME}
Environment=HOME={RUNTIME}
EnvironmentFile={ACTIVE}/relay.env
ExecStart={OPT}/easytier-core $ORBIT_NODE_ARGS
UMask=0077
NoNewPrivileges=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectSystem=strict
ProtectHome=yes
CapabilityBoundingSet=
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK
RestrictSUIDSGID=yes
LimitCORE=0
Restart=on-failure
RestartSec=4
StandardOutput=null
StandardError=null

[Install]
WantedBy=multi-user.target
"""


def environment(plan):
    mesh = plan.conf["backbone"]
    args = plan.relay_args(mesh)
    # systemd splits $ORBIT_NODE_ARGS on spaces. Only validated literal flags
    # and data from layout.Plan are permitted; no shell or interpolation.
    require(all(re.fullmatch(r"[a-zA-Z0-9._:/-]+", arg) for arg in args), "unsafe_relay_argument")
    return ctl.environment({"ET_NETWORK_SECRET": mesh["secret"]}) + "ORBIT_NODE_ARGS=" + " ".join(args) + "\n"


def verified_files(where):
    if where == OPT and os.path.lexists(ETC / "managed-core.json"):
        import relay_update
        relay_update.core_metadata(verify=True)
        return
    for name in BINARIES:
        require(ctl.digest(where / name) == ET[name], "expected_original_linux_amd64_v2.6.4")


def read_generation(path):
    require(path.parent == ETC and re.fullmatch("gen-[a-f0-9]{16}", path.name)
            and path.resolve(strict=True) == path and path.is_dir()
            and path.stat().st_uid == 0 and stat.S_IMODE(path.stat().st_mode) == 0o700, DRIFT)
    plan = parse(private_file(path / "profile.json"))
    require(private_file(path / "relay.env") == environment(plan).encode(), DRIFT)
    return plan


def installed(*, verify_core=True):
    for directory in (ETC, OPT):
        require(directory.resolve(strict=True) == directory and directory.is_dir() and
                directory.stat().st_uid == 0 and not directory.stat().st_mode & 0o022, DRIFT)
    require(not ETC.stat().st_mode & 0o077 and ACTIVE.is_symlink() and ctl.plain(UNIT)
            and UNIT.read_bytes() == unit().encode(), DRIFT)
    result = ctl.system("show", SERVICE, "--all", "-p", "FragmentPath,DropInPaths,NeedDaemonReload")
    state = dict(s.split("=", 1) for s in result.stdout.splitlines() if "=" in s)
    require(state.get("FragmentPath") == str(UNIT) and state.get("DropInPaths") == ""
            and state.get("NeedDaemonReload") == "no", DRIFT)
    if verify_core:
        verified_files(OPT)
    target = ACTIVE.readlink()
    return target, read_generation(target)


def generation(plan, previous):
    path = ETC / ("gen-" + secrets.token_hex(8))
    path.mkdir(mode=0o700)
    try:
        ctl.save(path / "profile.json", plan.conf)
        ctl.write(path / "relay.env", environment(plan))
        if previous:
            ctl.write(path / "previous", previous.name)
        require(read_generation(path).conf == plan.conf, DRIFT)
    except BaseException:
        discard(path)
        raise
    return path


def discard(path):
    for name in ("previous", "relay.env", "profile.json"):
        (path / name).unlink(missing_ok=True)
    path.rmdir()


def check_fresh():
    for path in (ETC, OPT, RUNTIME, UNIT, UNIT.with_name(SERVICE + ".d")):
        require(not os.path.lexists(path), "standalone_relay_path_in_use")
    require(ctl.system("show", SERVICE, "-p", "LoadState", "--value").stdout.strip() == "not-found",
            "standalone_relay_unit_in_use")
    require(all(ctl.cmd("getent", db, NAME, check=False).returncode == 2 for db in ("passwd", "group")),
            "standalone_relay_account_in_use")


def check_ports(plan, old=None):
    # The running node already owns its listeners. Check only new bindings.
    previous = set(old.sockets) if old else set()
    free = [sock for sock in plan.sockets if sock not in previous]
    if free:
        ctl.collision_check(SimpleNamespace(sockets=free))


def health(plan):
    require(ctl.system("is-active", "--quiet", SERVICE, check=False).returncode == 0, "inactive_relay")
    rpc = "127.0.0.1:" + str(plan.local["rpc_port"])
    name = "orbit-" + plan.local["id"]
    result = ctl.cmd(str(OPT / "easytier-cli"), "-p", rpc, "-n", name, "-o", "json",
                     "peer", "list", timeout=6)
    rows = json.loads(result.stdout)
    require(isinstance(rows, list) and all(isinstance(row, dict) for row in rows)
            and any(row.get("hostname") == name and row.get("cost") == "Local" for row in rows),
            "relay_rpc_unavailable")
    wanted = {"orbit-" + r["id"] for r in plan.relays} - {name}
    links = len(wanted & {r.get("hostname") for r in rows if r.get("cost") == "p2p"})
    print(f"[Orbit] relay-status local=online backbone={links}/{len(wanted)}")


def wait_ready(plan):
    end = time.monotonic() + 45
    while True:
        try:
            health(plan)
            return
        except (Problem, ValueError, OSError, subprocess.SubprocessError):
            if time.monotonic() >= end:
                raise Problem("relay_start_timeout") from None
            time.sleep(1)


@contextmanager
def interruptible():
    def interrupt(*_):
        raise KeyboardInterrupt
    handlers = {s: signal.signal(s, interrupt) for s in (signal.SIGTERM, signal.SIGHUP)}
    try:
        yield
    finally:
        for sig, handler in handlers.items():
            signal.signal(sig, handler)


def install(plan, images):
    check_fresh()
    check_ports(plan)
    verified_files(images)
    with interruptible(), ExitStack() as undo:
        for path, mode in ((ETC, 0o700), (OPT, 0o755)):
            path.mkdir(mode=mode)
            undo.callback(path.rmdir)
            path.chmod(mode)
        for name in BINARIES:
            undo.callback((OPT / name).unlink, missing_ok=True)
            ctl.write(OPT / name, (images / name).read_bytes(), 0o755)
        verified_files(OPT)
        target = generation(plan, None)
        undo.callback(discard, target)
        ACTIVE.symlink_to(target)
        undo.callback(ACTIVE.unlink)
        # Publish a fully written unit without ever overwriting an existing one.
        tmp = UNIT.with_name("." + SERVICE + "-" + secrets.token_hex(8))
        try:
            ctl.write(tmp, unit(), 0o644)
            os.link(tmp, UNIT)
            undo.callback(ctl.system, "daemon-reload")
            undo.callback(UNIT.unlink, missing_ok=True)
        finally:
            tmp.unlink(missing_ok=True)
        ctl.system("daemon-reload")
        require(installed()[0] == target, DRIFT)
        undo.callback(ctl.system, "disable", "--now", SERVICE)
        ctl.system("enable", "--now", SERVICE)
        wait_ready(plan)
        undo.pop_all()


def change(plan, previous, old, rollback):
    require(installed()[0] == previous, DRIFT)
    check_ports(plan, old)
    with interruptible():
        target = rollback or generation(plan, previous)
        try:
            ctl.swap(ACTIVE, target)
            ctl.system("restart", SERVICE)
            wait_ready(plan)
        except BaseException:
            try:
                require(ACTIVE.readlink() in (target, previous), DRIFT)
                ctl.swap(ACTIVE, previous)
                ctl.system("restart", SERVICE)
                wait_ready(old)
                if not rollback:
                    discard(target)
            except BaseException:
                raise Problem("relay_rollback_needs_attention") from None
            raise Problem("relay_change_failed_rolled_back") from None


class RelayImages:
    """Allow checking the upstream files before consuming a one-time code."""
    hub = False

    @staticmethod
    def runtime_files():
        return list(BINARIES)


def summary(plan):
    print("中继", plan.local["endpoint"], "→", plan.local["listen"], "TCP + UDP")


def enrollment(plan, a, interactive):
    if not plan.update:
        require(not a.origin, "owner_update_profile_required")
        return None
    if a.offline:
        print("离线安装跳过面板更新绑定。需要时请用所有者导出的新配置执行 --update。")
        return None
    # The claim host has already authenticated successfully. Never redirect
    # that enrollment to an origin returned in the response.
    origin = a.claim or a.origin or plan.update["origin"]
    if interactive and not a.claim:
        origin = ask("面板统一更新使用的设备 HTTPS 地址，留空且无默认值则跳过", origin)
        if origin and re.fullmatch(r"[0-9.]+", device_host(origin)):
            value = ask("自签证书需输入管理机完整 SHA-256 指纹，使用公共可信证书才直接回车")
            if value:
                a.fingerprint = claim_fingerprint(origin, value)
    if not origin:
        print("未提供设备 HTTPS 地址，跳过绑定。请用 --update --profile 和 --origin 接入面板更新。")
        return None
    device_host(origin)
    print("此中继将主动连接设备入口，接受所有者在面板下发的签名版本检查和更新。")
    return {"origin": origin, "token": plan.update["token"], "fingerprint": a.fingerprint,
            "endpoint": plan.local["endpoint"]}


def execute(a, interactive, before):
    if interactive:
        wizard(a)
    if a.status:
        _, plan = installed()
        summary(plan)
        health(plan)
        print("[Orbit] PASS status")
        return
    if a.update or a.rollback:
        require(not a.upstream, "updates_use_existing_binaries")
    old = previous = rollback = None
    if os.path.lexists(ACTIVE):
        previous, old = installed()
        require(not a.claim or a.update, "existing_relay_use_update")
    else:
        require(not (a.update or a.rollback), "standalone_relay_not_installed")
        check_fresh()
    if a.rollback:
        require((previous / "previous").is_file(), "no_previous_relay_configuration")
        rollback = ETC / private_file(previous / "previous", 64).decode()
        plan = read_generation(rollback)
    elif a.profile:
        plan = configured(parse(private_file(a.profile)), a)
    else:
        device_host(a.claim)
        plan = None
        print("将从设备 HTTPS 入口领取配置。仅在确认后使用单次码，预检不会连接管理机。")
    binding = None
    if plan:
        summary(plan)
        if not a.rollback:
            binding = enrollment(plan, a, interactive)
        if old and old.conf == plan.conf and not (binding and a.update):
            health(old)
            print("[Orbit] PASS already_installed_no_changes")
            print("[Orbit] PASS ready")
            return
        require(not old or a.update or a.rollback, "existing_relay_use_update")
        check_ports(plan, old)
    if not old:
        images = upstream.acquire(a.upstream, ctl.SRC, plan or RelayImages(), offline=a.offline)
        verified_files(images)
    print("[Orbit] PASS check")
    if interactive:
        print("仅重启独立游戏中继，可能短暂断线。" if old else
              "将新增 et-orbit-node 开机服务。原版 EasyTier、管理端及系统网络设置保持不变。")
        if ask("输入 INSTALL 确认，直接回车取消") != "INSTALL":
            print("[Orbit] cancelled")
            return
    elif not a.apply:
        print("[Orbit] check_only")
        return
    require(ctl.old() == before, "original_service_state_changed")
    recovery = None
    if a.claim:
        plan = claim(a.claim, read_code(a.code_file), a.fingerprint)
        recovery = Path("/root") / ("et-orbit-recovery-" + secrets.token_hex(8) + ".json")
        ctl.save(recovery, plan.conf | ({"update": plan.update} if plan.update else {}))
        print("若后续失败，请使用 --profile", recovery, "重试。成功后自动移除该临时配置。")
        plan = configured(plan, a)
        binding = enrollment(plan, a, False)
        summary(plan)
    require(ctl.old() == before, "original_service_state_changed")
    if old and plan.conf != old.conf:
        change(plan, previous, old, rollback)
        print("[Orbit] PASS " + ("relay_restored" if rollback else "relay_updated"))
    elif old:
        health(old)
        print("[Orbit] PASS already_installed_no_changes")
    else:
        install(plan, images)
        print("[Orbit] PASS install")
    if binding:
        import relay_update
        relay_update.enroll(binding)
        print("[Orbit] PASS relay_update_agent_installed")
        print("更新代理已安装。请在面板确认该节点上线，统一更新默认关闭。")
    if recovery:
        recovery.unlink()
    print("本机检查通过。请另外核验公网映射和对端互联。")
    print("[Orbit] PASS ready")


def run(argv):
    try:
        a = options(argv)
        ctl.host()
        os.umask(0o077)
        with closing(ctl.Lock()):
            before = ctl.old()
            try:
                execute(a, not (a.status or a.rollback or a.profile or a.claim), before)
            finally:
                require(ctl.old() == before, "original_service_state_changed")
            print("[Orbit] PASS original_services_unchanged")
    except (KeyboardInterrupt, EOFError):
        sys.exit("[Orbit] STOP cancelled")
    except Problem as error:
        sys.exit("[Orbit] STOP " + str(error))
    except Exception as error:
        sys.exit("[Orbit] STOP " + type(error).__name__)
