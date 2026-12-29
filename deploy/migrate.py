"""Guarded adaptation of an already secure, static two-relay EasyTier service."""
from collections import Counter
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import signal
import stat
import subprocess
import time

import orbitctl as ctl
from layout import ET, Problem, require

SERVICE = "easytier.service"
UNIT = ctl.UNITS / SERVICE
DIRECTORY = ctl.UNITS / (SERVICE + ".d")
DROP = DIRECTORY / "90-orbit-relay.conf"
ENV = DIRECTORY / "90-orbit-relay.env"
BACKUPS = Path("/var/backups/et-orbit-relay")
CORE = Path("/opt/easytier/easytier-core")
CLI = CORE.with_name("easytier-cli")
UNSUPPORTED = "unsupported_original_relay"
DRIFT = "managed_relay_files_changed"
LEGACY = "legacy_requires_separate_relay"


def trusted(path, directory=False, private=False):
    require(path.is_absolute() and path.resolve(strict=True) == path, "unexpected_relay_path")
    info = path.lstat()
    check = stat.S_ISDIR if directory else stat.S_ISREG
    require(check(info.st_mode) and info.st_uid == 0 and
            not info.st_mode & (0o077 if private else 0o022), "unsafe_relay_permissions")
    if not directory:
        require(info.st_nlink == 1, "unexpected_relay_link")


def content(path, private=True):
    trusted(path, private=private)
    require(0 < path.stat().st_size < 1024 * 1024, "invalid_relay_file")
    return path.read_bytes()


def parse(unit):
    text = unit.decode("utf-8").replace("\\\n", " ")
    commands = []
    section = None
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith(("#", ";")):
            continue
        if line.startswith("["):
            section = line
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if section == "[Service]" and key == "ExecStart":
            require(not any(c in value for c in "$%\\\x00"), UNSUPPORTED)
            commands.append(shlex.split(value))
        else:
            require(not key.startswith(("Exec", "Environment", "PassEnvironment",
                                        "UnsetEnvironment", "RootDirectory", "RootImage")), UNSUPPORTED)
    require(len(commands) == 1 and commands[0] and commands[0][0] == str(CORE), UNSUPPORTED)
    return commands[0]


def values(args, *keys):
    result = []
    for i, token in enumerate(args):
        if token in keys:
            for value in args[i + 1:]:
                if value.startswith("-"):
                    break
                result.append(value)
    return result


def single(args, key, default=None):
    if default is not None and key not in args:
        return default
    result = values(args, key)
    require(args.count(key) == 1 and len(result) == 1, UNSUPPORTED)
    return result[0]


def original(args):
    require(single(args, "--private-mode") == "true", "expected_private_relay")
    require(single(args, "--secure-mode", "false") == "true", LEGACY)
    # Accept literal arguments only. A change in a wrapper, config source or
    # secondary flag must never silently change the network being adapted.
    flags = {"--private-mode", "--secure-mode", "--hostname", "--instance-name", "--machine-id",
             "--network-name", "--network-secret", "-l", "--listeners", "--mapped-listeners",
             "-p", "--peers", "--rpc-portal", "--disable-p2p", "--disable-upnp", "--disable-ipv6",
             "--disable-udp-hole-punching", "--disable-tcp-hole-punching", "--bind-device",
             "--no-tun", "--stun-servers", "--stun-servers-v6", "--file-log-level", "--console-log-level"}
    require(all(x in flags if x.startswith("-") else re.fullmatch(r"[a-zA-Z0-9._:/+@,-]+", x)
                for x in args), UNSUPPORTED)
    require(single(args, "--network-name") and single(args, "--network-secret"), UNSUPPORTED)
    rpc = single(args, "--rpc-portal", "127.0.0.1:15888")
    require(re.fullmatch(r"127\.0\.0\.1:[0-9]{1,5}", rpc) and
            1 <= int(rpc.split(":")[1]) <= 65535, "local_relay_rpc_required")


def profile(path, args):
    require(path.is_file() and path.stat().st_mode & 0o777 == 0o600, "private_root_relay_profile_required")
    trusted(path, private=True)
    plan = ctl.load(path)
    require(not plan.hub and len(plan.relays) == 2, "expected_two_external_relays")
    if os.path.lexists(ctl.ETC / "site.json"):
        site = ctl.load(ctl.ETC / "site.json")
        require(site.hub and not site.local and site.relays == plan.relays and
                ctl.read(ctl.ETC / "mesh.json") == plan.conf["backbone"], "other_orbit_site")
    here = plan.local["endpoint"]
    other = next(r["endpoint"] for r in plan.relays if r != plan.local)
    require(sorted(values(args, "--mapped-listeners")) == ["tcp://" + here, "udp://" + here]
            and values(args, "-p", "--peers") == ["tcp://" + other], "relay_endpoint_mismatch")
    names = plan.conf["backbone"]["networks"]
    require(single(args, "--network-name") not in names, "network_name_conflict")
    return names


def render(args, names, generation):
    changed = list(args)
    changed[changed.index("--private-mode") + 1] = "false"
    pos = changed.index("--network-secret")
    secret = changed.pop(pos + 1)
    changed.pop(pos)
    changed.extend(["--relay-all-peer-rpc", "false", "--relay-network-whitelist", *names])
    override = (f"# Orbit relay {generation}\n[Service]\nEnvironmentFile={ENV}\n"
                "ExecStart=\nExecStart=" + " ".join(changed) + "\n")
    return changed, override.encode(), ("ET_NETWORK_SECRET=" + secret + "\n").encode()


def configuration():
    trusted(UNIT.parent, directory=True)
    unit = content(UNIT, private=False)
    args = parse(unit)
    original(args)
    managed = os.path.lexists(DROP)
    if os.path.lexists(DIRECTORY):
        trusted(DIRECTORY, directory=True)
        require(set(DIRECTORY.iterdir()) == ({DROP, ENV} if managed else set()), "other_relay_overrides")
    trusted(CORE.parent, directory=True)
    for path in (CORE, CLI):
        trusted(path)
        require(ctl.digest(path) == ET[path.name], "expected_original_linux_amd64_v2.6.4")
    info = ctl.system("show", SERVICE, "--all", "-p", "FragmentPath,DropInPaths,NeedDaemonReload")
    fields = dict(line.split("=", 1) for line in info.stdout.splitlines() if "=" in line)
    require(fields.get("FragmentPath") == str(UNIT) and fields.get("NeedDaemonReload") == "no" and
            fields.get("DropInPaths") == (str(DROP) if managed else ""), "changed_or_overridden_service")
    return unit, args, managed


def backup(unit, generation, drop, env):
    trusted(BACKUPS.parent.parent, directory=True)
    BACKUPS.parent.mkdir(mode=0o755, exist_ok=True)
    trusted(BACKUPS.parent, directory=True)
    BACKUPS.mkdir(mode=0o700, exist_ok=True)
    trusted(BACKUPS, directory=True, private=True)
    dst = BACKUPS / generation
    dst.mkdir(mode=0o700)
    ctl.write(dst / SERVICE, unit)
    ctl.write(dst / DROP.name, drop)
    ctl.write(dst / "env.sha256", sha256(env).hexdigest())


def current(unit):
    drop, env = content(DROP), content(ENV)
    tag = re.match(rb"# Orbit relay ([a-f0-9]{16})\n", drop)
    require(tag, DRIFT)
    trusted(BACKUPS, directory=True, private=True)
    src = BACKUPS / tag[1].decode()
    trusted(src, directory=True, private=True)
    require(content(src / SERVICE) == unit and content(src / DROP.name) == drop
            and content(src / "env.sha256") == sha256(env).hexdigest().encode(), DRIFT)
    return tag[1].decode(), drop, env


def running(state, args):
    require(state and state["ActiveState"] == "active" and int(state["MainPID"]) > 1,
            "original_relay_not_active")
    proc = Path("/proc") / state["MainPID"]
    require((proc / "exe").samefile(CORE) and
            (proc / "cmdline").read_bytes() == ("\0".join(args) + "\0").encode(), "unexpected_relay_process")
    variables = [x for x in (proc / "environ").read_bytes().split(b"\0") if x.startswith(b"ET_")]
    if "--network-secret" in args:
        require(not variables, "unexpected_relay_environment")
    else:
        require(variables == [content(ENV).strip()], "unexpected_relay_environment")
    # Check the local CLI socket belongs to this process, not another core.
    rpc = single(args, "--rpc-portal", "127.0.0.1:15888")
    address = "0100007F:%04X" % int(rpc.split(":")[1])
    rows = (proc / "net/tcp").read_text().splitlines()[1:]
    sockets = {"socket:[" + row[9] + "]" for row in map(str.split, rows)
               if row[1] == address and row[3] == "0A"}
    for fd in (proc / "fd").iterdir():
        try:
            if os.readlink(fd) in sockets:
                break
        except FileNotFoundError:
            continue
    else:
        raise Problem("cannot_identify_relay_rpc")
    instance = single(args, "--instance-name", "")
    cmd = [str(CLI), "-p", rpc]
    if instance:
        cmd.extend(["-n", instance])
    rows = json.loads(ctl.cmd(*cmd, "-o", "json", "peer", "list", timeout=5).stdout)
    require(isinstance(rows, list) and all(isinstance(r, dict) for r in rows) and
            sum(r.get("cost") == "Local" for r in rows) == 1, "relay_rpc_unhealthy")
    peers = Counter(r["hostname"] for r in rows if r.get("cost") == "p2p" and r.get("hostname"))
    require(peers, "relay_peers_offline")
    return peers


def restart(args, peers, web):
    ctl.system("daemon-reload")
    ctl.system("restart", SERVICE)
    end = time.monotonic() + 45
    while time.monotonic() < end:
        service, other = ctl.old()
        require(other == web, "original_web_state_changed")
        try:
            if running(service, args) >= peers:
                return
        except (Problem, ValueError, OSError, subprocess.TimeoutExpired):
            pass
        time.sleep(1)
    raise Problem("relay_recovery_timeout")


@contextmanager
def guarded():
    def interrupted(*_):
        raise KeyboardInterrupt
    previous = {s: signal.signal(s, interrupted) for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    try:
        yield
    finally:
        for s, handler in previous.items():
            signal.signal(s, handler)


def change(restore, drop, env, old_args, new_args, peers, web):
    # Never replace or erase a changed file. The override is installed last
    # and removed first so a partial write cannot activate an unconfigured unit.
    def set_files(enabled):
        for path, data in ([(ENV, env), (DROP, drop)] if enabled else [(DROP, drop), (ENV, env)]):
            if os.path.lexists(path):
                require(content(path) == data, DRIFT)
                if not enabled:
                    path.unlink()
            elif enabled:
                temp = DIRECTORY / (".orbit-" + secrets.token_hex(12))
                try:
                    ctl.write(temp, data)
                    os.link(temp, path)
                finally:
                    temp.unlink(missing_ok=True)

    with guarded():
        try:
            set_files(not restore)
            restart(new_args, peers, web)
        except BaseException:
            for s in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM):
                signal.signal(s, signal.SIG_IGN)
            try:
                set_files(restore)
                restart(old_args, peers, web)
            except BaseException:
                raise Problem("relay_rollback_needs_attention") from None
            raise Problem("relay_change_failed_rolled_back") from None


def status():
    service, _ = ctl.old()
    if not service:
        print("[Orbit] original_relay=absent")
        return
    managed = os.path.lexists(DROP)
    print("[Orbit] original_relay=" + ("active" if service["ActiveState"] == "active" else "inactive") +
          " managed=" + ("yes" if managed else "no"))
    try:
        unit = content(UNIT, private=False)
        args = parse(unit)
        if managed:
            current(unit)
            print("[Orbit] managed_files=verified")
        print("[Orbit] original_private=" + ("yes" if values(args, "--private-mode") == ["true"] else "no") +
              " original_secure=" + ("yes" if values(args, "--secure-mode") == ["true"] else "no"))
        if values(args, "--secure-mode") != ["true"]:
            print("[Orbit] legacy_requires_separate_relay  请保留原服务，另建独立中继。")
    except (Problem, OSError, ValueError):
        print("[Orbit] original_config=unverified")


def execute(a, before, interactive, ask):
    if a.relay_status:
        status()
        require(ctl.old() == before, "original_service_state_changed")
        print("[Orbit] PASS relay_status")
        return
    require(before[0], "original_relay_missing")
    restore = a.restore_relay
    unit, args, managed = configuration()
    if restore:
        require(managed, "no_managed_relay")
        _, drop, env = current(unit)
        live = shlex.split(drop.decode().split("ExecStart=")[-1])
        target = args
        peers = Counter()
        if before[0]["ActiveState"] == "active":
            try:
                peers = running(before[0], live)
            except (Problem, OSError, ValueError, subprocess.TimeoutExpired):
                print("[Orbit] 当前中继异常，将从已核对的原配置恢复。")
    else:
        names = profile(a.migrate_relay, args)
        tag = current(unit)[0] if managed else secrets.token_hex(8)
        target, drop, env = render(args, names, tag)
        if managed:
            require(current(unit) == (tag, drop, env), "relay_profile_changed")
            running(before[0], target)
            print("[Orbit] PASS relay_already_migrated")
            return
        live = args
        peers = running(before[0], live)
        print(f"保留原网络、端口和对端，关闭私人模式，仅允许 {len(names)} 个指定房间使用跨网中继。")
        print("只适用于私人设备已启用安全模式且有共同中继的部署。脚本只能核对进程与直连节点，请另测游戏流量。")
    print("仅重启本机 easytier.service。私人设备可能短暂断线，请先确认备用路径和维护窗口。")
    print("[Orbit] PASS relay_check")
    if interactive:
        word = "RESTORE" if restore else "MIGRATE"
        if ask("确认" + ("恢复私人模式" if restore else "迁移中继") + "请输入 " + word) != word:
            print("[Orbit] cancelled")
            return
    elif not a.apply:
        print("[Orbit] check_only")
        return
    require(ctl.old() == before and configuration() == (unit, args, managed), "original_service_state_changed")
    if restore:
        require(current(unit)[1:] == (drop, env), DRIFT)
    else:
        require(profile(a.migrate_relay, args) == names, "relay_profile_changed")
        peers = running(before[0], live)
        backup(unit, tag, drop, env)
        DIRECTORY.mkdir(mode=0o755, exist_ok=True)
        trusted(DIRECTORY, directory=True)
    change(restore, drop, env, live, target, peers, before[1])
    print("[Orbit] PASS " + ("relay_restored" if restore else "relay_migrated"))
