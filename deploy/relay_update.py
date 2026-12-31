"""Pull signed Orbit relay releases and verified Linux kernels on a panel command.

This one-shot service has no listener. Its only control input is a small
authenticated heartbeat response. In particular there is no remote command,
download URL, file path, schedule or caller-selected version in that response.
"""
from contextlib import closing, ExitStack
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import tarfile
import time

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import hub_update
import orbitctl as ctl
import standalone as node
import upstream
from layout import ET, Problem, device_host, require


FILES = {"VERSION", "orbitctl.py", "layout.py", "standalone.py", "upstream.py",
         "relay_update.py", "hub_update.py"}
AGENT = node.OPT / "agent"
CURRENT = AGENT / "current"
CREDENTIAL = node.ETC / "update-device.json"
STATUS = node.ETC / "update-status.json"
CORE = node.ETC / "managed-core.json"
PENDING = node.ETC / "update-pending.json"
SERVICE = "et-orbit-node-update.service"
TIMER = "et-orbit-node-update.timer"
UNITS = {
    SERVICE: """[Unit]
Description=Orbit relay authenticated panel heartbeat and signed updates
After=network-online.target et-orbit-node.service
Wants=network-online.target

[Service]
Type=oneshot
User=root
UMask=0077
PrivateTmp=yes
ProtectHome=yes
NoNewPrivileges=yes
ProtectSystem=strict
ReadWritePaths=/opt/et-orbit-node /etc/et-orbit-node
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK
TimeoutStartSec=600
TimeoutStopSec=120
ExecStart=/usr/bin/python3 -IB /opt/et-orbit-node/agent/current/relay_update.py
""",
    TIMER: """[Unit]
Description=Check for Orbit relay panel commands

[Timer]
OnActiveSec=10s
OnUnitInactiveSec=60s
RandomizedDelaySec=20s
AccuracySec=1s
Unit=et-orbit-node-update.service

[Install]
WantedBy=timers.target
""",
}
DRIFT = "relay_updater_changed"
MAX_GENERATION = 2**53 - 1
RESULTS = {"idle", "checking", "updating", "available", "up_to_date", "updated", "failed", "rolled_back"}


def replace(path, data, mode=0o600):
    """Never partially overwrite either a running image or a state file."""
    temp = path.with_name(".stage-" + secrets.token_hex(12))
    try:
        ctl.write(temp, data, mode)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def save(path, data):
    replace(path, json.dumps(data, separators=(",", ":")) + "\n")


def read(path):
    return hub_update.exact_json(node.private_file(path, 4096), 4096)


def trusted_dir(path):
    require(path.resolve(strict=True) == path and path.is_dir() and path.stat().st_uid == 0
            and stat.S_IMODE(path.stat().st_mode) == 0o700, DRIFT)


def validate_binding(value, plan):
    require(isinstance(value, dict) and set(value) == {"origin", "token", "fingerprint", "endpoint"}
            and value["endpoint"] == plan.local["endpoint"] and isinstance(value["token"], str)
            and re.fullmatch("[a-f0-9]{64}", value["token"]), "invalid_relay_binding")
    device_host(value["origin"])
    if value["fingerprint"] is not None:
        require(node.claim_fingerprint(value["origin"], value["fingerprint"]) == value["fingerprint"],
                "invalid_relay_binding")


def validate_core(value):
    require(type(value) is dict and set(value) == {"version", "images"}
            and upstream.core_number(value["version"]) >= (2, 7, 2)
            and type(value["images"]) is dict and set(value["images"]) == set(node.BINARIES)
            and all(isinstance(d, str) and re.fullmatch("[a-f0-9]{64}", d) for d in value["images"].values()),
            "invalid_relay_core_record")
    return value


def core_metadata(verify=False):
    if not os.path.lexists(CORE):
        record = {"version": "2.6.4", "images": {name: ET[name] for name in node.BINARIES}}
    else:
        record = validate_core(read(CORE))
    if verify:
        for name, expected in record["images"].items():
            path = node.OPT / name
            info = path.lstat()
            require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022
                    and ctl.digest(path) == expected, "relay_core_changed")
    return record


def check_units(install=False):
    missing = []
    for name, text in UNITS.items():
        path = ctl.UNITS / name
        require(not os.path.lexists(ctl.UNITS / (name + ".d")), DRIFT)
        if os.path.lexists(path):
            info = path.lstat()
            require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022
                    and info.st_size < 4096 and path.read_bytes() == text.encode(), DRIFT)
        else:
            require(install and ctl.system("show", name, "-p", "LoadState", "--value",
                                          check=False).stdout.strip() == "not-found", DRIFT)
            missing.append((path, text))
    return missing


def unpack(data, manifest):
    """Only flat, bounded regular files from the authenticated tarball."""
    version = manifest["version"]
    hub_update.version(version)
    require(0 < len(data) == manifest["bytes"] <= 8 * 1024**2
            and sha256(data).hexdigest() == manifest["sha256"], "relay_archive_digest")
    prefix = "et-orbit-node-" + version + "/"
    result = {}
    with tarfile.open(fileobj=BytesIO(data), mode="r:gz") as archive:
        for item in archive:
            name = item.name.removeprefix(prefix)
            require(item.name == prefix + name and item.isfile() and not item.issparse()
                    and name in FILES and name not in result and 0 < item.size <= 1024**2,
                    "invalid_relay_entry")
            result[name] = archive.extractfile(item).read()
    require(set(result) == FILES and result["VERSION"] == (version + "\n").encode(),
            "invalid_relay_package")
    return result


def stage(files):
    require(set(files) == FILES, "invalid_relay_package")
    version = files["VERSION"].decode("ascii").strip()
    hub_update.version(version)
    target = AGENT / ("v" + version)
    for name in FILES - {"VERSION"}:
        compile(files[name], name, "exec")
    if not os.path.lexists(target):
        temp = AGENT / ("stage-" + secrets.token_hex(8))
        temp.mkdir(mode=0o700)
        try:
            for name, data in files.items():
                ctl.write(temp / name, data)
            os.rename(temp, target)
        finally:
            if temp.exists():
                for name in FILES:
                    (temp / name).unlink(missing_ok=True)
                temp.rmdir()
    trusted_dir(target)
    require({p.name for p in target.iterdir()} == FILES
            and all(node.private_file(target / n) == b for n, b in files.items()), DRIFT)
    # Run the new agent in its real isolated interpreter before switching.
    # Its read-only probe checks the installation, unit, RPC and version.
    ctl.cmd("/usr/bin/python3", "-IB", str(target / "relay_update.py"), "--probe", timeout=40)
    return target


def current_program():
    trusted_dir(AGENT)
    require(CURRENT.is_symlink(), DRIFT)
    where = CURRENT.readlink()
    require(where.parent == AGENT and where.name.startswith("v"), DRIFT)
    trusted_dir(where)
    version = node.private_file(where / "VERSION", 64).decode("ascii").strip()
    hub_update.version(version)
    require(where.name == "v" + version, DRIFT)
    return version


def enroll(binding):
    """Called only by a confirmed standalone install or profile migration."""
    _, plan = node.installed()
    validate_binding(binding, plan)
    missing = check_units(install=True)
    require(not os.path.lexists(PENDING), "relay_update_recovery_required")
    if not os.path.lexists(AGENT):
        AGENT.mkdir(mode=0o700)
    trusted_dir(AGENT)
    old = current_program() if os.path.lexists(CURRENT) else None
    if not old or hub_update.version(old) < hub_update.version(ctl.VERSION):
        program = stage({n: (ctl.SRC / n).read_bytes() for n in FILES})
    else:
        program = CURRENT.readlink()
    with ExitStack() as undo:
        undo.callback(ctl.system, "daemon-reload", check=False)
        for path, text in missing:
            ctl.write(path, text, 0o644)
            undo.callback(path.unlink, missing_ok=True)
        ctl.system("daemon-reload")
        for name in UNITS:
            props = ctl.system("show", name, "--all", "-p", "FragmentPath,DropInPaths").stdout
            state = dict(s.split("=", 1) for s in props.splitlines() if "=" in s)
            require(state.get("FragmentPath") == str(ctl.UNITS / name) and state.get("DropInPaths") == "", DRIFT)
        if old:
            undo.callback(ctl.swap, CURRENT, CURRENT.readlink())
        else:
            undo.callback(CURRENT.unlink, missing_ok=True)
        ctl.swap(CURRENT, program)
        for path in (CREDENTIAL, STATUS):
            if os.path.lexists(path):
                undo.callback(replace, path, node.private_file(path, 4096))
            else:
                undo.callback(path.unlink, missing_ok=True)
        save(CREDENTIAL, binding)
        save(STATUS, {"generation": 0, "result": "idle"})
        if any(path.name == TIMER for path, _ in missing):
            undo.callback(ctl.system, "disable", "--now", TIMER, check=False)
        ctl.system("enable", "--now", TIMER)
        undo.pop_all()


def decode_policy(raw):
    data = hub_update.exact_json(raw, 4096)
    require(type(data) is dict and set(data) == {"enabled", "channel", "generation", "action"}
            and type(data["enabled"]) is bool and data["channel"] in ("stable", "preview")
            and type(data["generation"]) is int and 0 <= data["generation"] <= MAX_GENERATION
            and data["action"] in ("none", "check", "apply"), "invalid_relay_policy")
    return data


def heartbeat(binding, state):
    # Never forward unknown or private fields from local state.
    report = {"version": current_program(), "core_version": core_metadata()["version"],
              "generation": state["generation"], "result": state["result"]}
    for k in ("available", "core_available"):
        if state.get(k):
            report[k] = state[k]
    return decode_policy(node.device_post(binding["origin"], "/api/relay/heartbeat", report,
                                         binding["fingerprint"], binding["token"]))


def discard_backup(path):
    for name in node.BINARIES:
        (path / name).unlink(missing_ok=True)
    path.rmdir()


def recover():
    """Finish an interrupted rollback, including a kill between two renames."""
    tx = read(PENDING)
    require(re.fullmatch(r"backup-[a-f0-9]{16}", tx["backup"]), DRIFT)
    directory = AGENT / tx["backup"]
    trusted_dir(directory)
    _, plan = node.installed(verify_core=False)
    old = tx["core"]
    if old["version"] == "2.6.4":
        require(old["images"] == {n: ET[n] for n in node.BINARIES}, DRIFT)
    else:
        validate_core(old)
    for name in node.BINARIES:
        require(ctl.digest(directory / name) == old["images"][name], DRIFT)
    for name in node.BINARIES:
        replace(node.OPT / name, (directory / name).read_bytes(), 0o755)
    if old["version"] == "2.6.4":
        CORE.unlink(missing_ok=True)
    else:
        save(CORE, old)
    hub_update.version(tx["program"])
    previous = AGENT / ("v" + tx["program"])
    trusted_dir(previous)
    ctl.swap(CURRENT, previous)
    core_metadata(verify=True)
    ctl.system("reset-failed", node.SERVICE, check=False)
    ctl.system("restart", node.SERVICE)
    node.wait_ready(plan)
    PENDING.unlink()
    discard_backup(directory)


def activate(plan, program, core, images):
    if not core:
        # The relay process IS the EasyTier binary. Upgrading only the
        # management program needs no restart of players' relay connections.
        ctl.swap(CURRENT, program)
        return "updated"
    require(set(images) == set(node.BINARIES), "relay_core_incomplete")
    new = validate_core({"version": core["version"],
                         "images": {n: sha256(data).hexdigest() for n, data in images.items()}})
    previous = core_metadata(verify=True)
    require(upstream.core_number(new["version"]) > upstream.core_number(previous["version"]),
            "relay_core_not_newer")
    directory = AGENT / ("backup-" + secrets.token_hex(8))
    directory.mkdir(mode=0o700)
    try:
        for name in node.BINARIES:
            os.link(node.OPT / name, directory / name)
        save(PENDING, {"backup": directory.name, "core": previous, "program": current_program()})
    except BaseException:
        discard_backup(directory)
        raise
    try:
        for name in node.BINARIES:
            replace(node.OPT / name, images[name], 0o755)
        save(CORE, new)
        core_metadata(verify=True)
        ctl.system("restart", node.SERVICE)
        node.wait_ready(plan)
        if program:
            ctl.swap(CURRENT, program)
        PENDING.unlink()
    except BaseException:
        recover()
        return "rolled_back"
    discard_backup(directory)
    return "updated"


def perform(policy, state, plan, binding):
    relay = upstream.relay_candidate(ctl.VERSION, policy["channel"])
    installed = core_metadata()["version"]
    try:
        core = upstream.core_candidate(installed)
    except (OSError, ValueError, Problem):
        # A signed agent fix can run on the verified, installed core. Never
        # hide an unavailable catalog as "up to date" on a core-only check.
        if not relay:
            raise
        print("[Orbit] relay-update core_catalog_failed")
        core = None
    if not (relay or core):
        return "up_to_date"
    if relay:
        state["available"] = relay["version"]
    if core:
        state["core_available"] = core["version"]
    if policy["action"] == "check":
        return "available"
    program = stage(unpack(upstream.relay_download(relay), relay)) if relay else None
    images = None
    if core:
        try:
            images = upstream.core_download(core, list(node.BINARIES))
        except (OSError, ValueError, Problem):
            if not program:
                raise
            print("[Orbit] relay-update core_download_failed")
            core = None
    require(node.installed()[1].conf == plan.conf, DRIFT)
    node.health(plan)
    # Reconfirm the lease after potentially slow downloads. A rotated token,
    # removed endpoint, expired lease or unreachable panel leaves services up.
    require(heartbeat(binding, state)["generation"] == policy["generation"], "relay_command_expired")
    result = activate(plan, program, core, images)
    if result == "updated":
        state.pop("available", None)
        if core:
            state.pop("core_available", None)
    return result


def tick():
    check_units()
    require(current_program() == ctl.VERSION and CURRENT.resolve() == ctl.SRC, DRIFT)
    state = read(STATUS)
    require(type(state) is dict and type(state.get("generation")) is int
            and 0 <= state["generation"] <= MAX_GENERATION and state.get("result") in RESULTS, DRIFT)
    if os.path.lexists(PENDING):
        recover()
        state["result"] = "rolled_back"
        save(STATUS, state)
    elif state["result"] in ("checking", "updating"):
        # A previously interrupted generation cannot be replayed.
        state["result"] = "failed"
        save(STATUS, state)
    # A routine heartbeat never executes a local image. Full image verification
    # is deferred to the command path, before any RPC call or replacement.
    _, plan = node.installed(verify_core=False)
    binding = read(CREDENTIAL)
    validate_binding(binding, plan)
    policy = heartbeat(binding, state)
    number = policy["generation"]
    # Both scheduled and manual rollouts are serialized by the panel. Its
    # global enabled flag is informational and never authorizes a local apply.
    if policy["action"] == "none":
        if number != state["generation"]:
            save(STATUS, {"generation": number, "result": "idle"})
        return
    if number <= state["generation"]:
        return
    state = {"generation": number, "result": "checking" if policy["action"] == "check" else "updating"}
    save(STATUS, state)
    started = time.monotonic()
    try:
        require(heartbeat(binding, state)["generation"] == number, "relay_command_expired")
        state["result"] = perform(policy, state, plan, binding)
    except Exception:
        state["result"] = "failed"
    save(STATUS, state)
    heartbeat(binding, state)
    print("[Orbit] relay-update", state["result"], int(time.monotonic() - started), "s")


def main(argv):
    ctl.host()
    os.umask(0o077)
    if argv == ["--probe"]:
        _, plan = node.installed()
        node.health(plan)
        return
    require(not argv, "panel_control_required")
    with closing(ctl.Lock()), node.interruptible():
        tick()


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (Exception, KeyboardInterrupt):
        sys.exit("[Orbit] STOP relay_update_failed")
