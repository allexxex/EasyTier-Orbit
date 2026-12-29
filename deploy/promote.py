"""Publish a pristine local-only hub without replacing its identity or database.

The installer holds orbitctl.Lock, checks TLS and watches the original services.
Only the dedicated one-click hub layout is supported. No live API login is used.
"""
from contextlib import closing
import ipaddress
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
from urllib.parse import urlsplit

import orbitctl as ctl
from layout import Problem, require


LOCAL = {
    "role": "hub", "local_relay": "main", "relay_transport": "tcp",
    "room_capacity": 32, "subnet_pool": "10.72.0.0/16",
    "device_url": "https://127.0.0.1:18443", "device_listen": "127.0.0.1:18443",
    "relays": [{"id": "main", "listen": "127.0.0.1:21010", "endpoint": "127.0.0.1:21010"}],
}
RELAY_UNIT = "et-orbit-relay.service"


def _plans(old, new):
    require(old.hub and old.conf == LOCAL, "publish_requires_local_hub")
    require(new.hub and new.local and len(new.relays) == 1, "publish_requires_one_relay")
    endpoint = new.local["endpoint"]
    expected = LOCAL | {"device_url": new.conf["device_url"], "device_listen": "0.0.0.0:18443",
                        "relays": [{"id": "main", "listen": "0.0.0.0:21010", "endpoint": endpoint}]}
    require(new.conf == expected, "publish_topology_changed")
    require(not new.host.endswith((".example", ".test", ".invalid")) and
            not endpoint.startswith(("192.0.2.", "198.51.100.", "203.0.113.")),
            "replace_documentation_addresses")
    for host in (new.host, endpoint.split(":")[0]):
        if re.fullmatch("[0-9.]+", host):
            ip = ipaddress.IPv4Address(host)
            require(not (ip.is_loopback or ip.is_unspecified or ip.is_multicast), "publish_invalid_address")
        else:
            require(host != "localhost" and not host.endswith(".localhost"), "publish_invalid_address")
    require(endpoint != f"{new.host}:{urlsplit(new.conf['device_url']).port or 443}",
            "publish_public_port_collision")


def _empty_hub():
    # Go uses SQLite EXCLUSIVE locking. Never bypass that lock for a write.
    # A live immutable read is advisory only. Repeat after all writers stop.
    db = ctl.DATA / "rooms" / "rooms.db"
    require(db.is_file() and db.resolve() == db, "publish_missing_database")
    require(not any(os.path.lexists(str(db) + suffix) for suffix in ("-wal", "-shm")),
            "publish_database_busy")
    # SQLite EXCLUSIVE/PERSIST can leave the journal allocated after a
    # commit. Its header is invalidated by truncation or zeroing. Never
    # attempt recovery, remove sidecars, or inspect a hot journal here.
    journal = db.with_name(db.name + "-journal")
    if os.path.lexists(journal):
        require(journal.is_file() and journal.resolve() == journal, "publish_database_busy")
        with journal.open("rb") as stream:
            require(stream.read(8) in (b"", bytes(8)), "publish_database_busy")
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro&immutable=1", uri=True)) as con:
        con.execute("PRAGMA trusted_schema=OFF")
        con.execute("PRAGMA query_only=ON")
        require(con.execute("PRAGMA user_version").fetchone() in ((2,), (3,)), "publish_unknown_schema")
        for table in ("rooms", "devices", "memberships", "revocations"):
            require(not con.execute("SELECT 1 FROM " + table + " LIMIT 1").fetchone(),
                    "publish_existing_" + table)
        rows = con.execute("SELECT id, data FROM settings LIMIT 2").fetchall()
        require(len(rows) == 1 and rows[0][0] == "new_rooms", "publish_unknown_settings")
        settings = json.loads(rows[0][1], object_pairs_hook=ctl.unique)
        require(isinstance(settings, dict) and set(settings) <= {
            "Pool", "Peers", "Maintenance", "RelayTransport", "RegistrationHash"
        }, "publish_unknown_settings")
        require(settings.get("Peers") in (None, []) and settings.get("Maintenance") in (None, []),
                "publish_custom_relays")
        require(settings.get("Pool") == LOCAL["subnet_pool"], "publish_custom_subnet")
        require(re.fullmatch(r"\$2[aby]\$\d\d\$[./A-Za-z0-9]{53}", settings.get("RegistrationHash", "")),
                "publish_require_registration_password")


def _read(path):
    require(path.is_file() and path.resolve() == path and path.stat().st_size < 1024 * 1024,
            "publish_unexpected_file")
    return path.read_bytes()


def _env(name):
    lines = _read(ctl.ETC / (name + ".env")).decode("ascii").splitlines()
    return ctl.unique([line.split("=", 1) for line in lines])


def _changes(old, new, cert, key):
    release = ctl.verify_site(old)
    versions = ("0.10.0", "0.10.1", "0.11.0", "0.11.1", "0.11.2", "0.11.4", "0.11.5")
    require(ctl.VERSION in versions and _read(release / "VERSION").strip().decode("ascii") in versions,
            "publish_wrong_version")
    require(not os.path.lexists(ctl.OPT / "previous"), "publish_existing_upgrade")
    config = ctl.ETC
    require(ctl.read(config / "site.json") == old.conf, "publish_site_changed")
    mesh = ctl.read(config / "mesh.json")
    require(len(mesh["networks"]) == old.capacity, "publish_mesh_changed")
    rooms = _env("rooms")
    keys = {"admin": rooms["ROOMS_ADMIN_PASSWORD"], "web": rooms["ROOMS_WEB_TOKEN"],
            "hook": rooms["ROOMS_HOOK_KEY"]}
    original = old.environments(mesh, keys)
    updated = new.environments(mesh, keys)
    for envs in (original, updated):
        envs["rooms"]["ROOMS_REQUIRE_INITIALIZED"] = "true"
    changes = {
        config / "site.json": (json.dumps(new.conf, indent=2) + "\n").encode(),
        config / "cert.pem": cert.read_bytes(), config / "key.pem": key.read_bytes(),
    }
    for name, values in original.items():
        require(_env(name) == {k: str(v) for k, v in values.items()}, "publish_environment_changed")
        if updated[name] != values:
            changes[config / (name + ".env")] = ctl.environment(updated[name]).encode()
    units = release / "units"
    for name, contents in ctl.unit_files(old, mesh).items():
        require(_read(units / name) == contents.encode(), "publish_unit_changed")
    changes[units / RELAY_UNIT] = ctl.unit_files(new, mesh)[RELAY_UNIT].encode()
    return changes


def _replace(path, content):
    # Keep the original unit links pointing to the same release. Generated
    # units contain no passwords and are not part of the binary manifest.
    with tempfile.TemporaryDirectory(prefix=".publish-", dir=path.parent) as tmp:
        candidate = Path(tmp) / "candidate"
        ctl.write(candidate, content, 0o644 if path.name == RELAY_UNIT else 0o600)
        os.replace(candidate, path)


def move(old, new, cert: Path, key: Path, apply: bool):
    _plans(old, new)
    changes = _changes(old, new, cert, key)
    before = {path: _read(path) for path in changes}
    _empty_hub()
    if not apply:
        print("[Orbit] PASS publish_plan")
        return
    ctl.probe(old)
    written = []
    try:
        ctl.stop(old)
        _empty_hub()
        ctl.collision_check(new)
        backup = ctl.backup(old)
        # The normal backup includes all config and data, but the relay
        # command is generated in the release's units directory.
        ctl.write(backup / RELAY_UNIT, next(b for p, b in before.items() if p.name == RELAY_UNIT))
        for path, content in changes.items():
            require(_read(path) == before[path], "publish_concurrent_change")
            written.append(path)
            _replace(path, content)
        ctl.start(new)
    except BaseException:
        try:
            if written:
                ctl.stop(new)
                failed = False
                for path in reversed(written):
                    try:
                        if _read(path) != before[path]:
                            _replace(path, before[path])
                    except OSError:
                        failed = True
                require(not failed, "publish_restore_failed_check_private_backup")
            ctl.start(old)
        except BaseException:
            raise Problem("publish_restore_failed_check_private_backup") from None
        print("[Orbit] PASS local_hub_restored")
        raise
    print("[Orbit] PASS publish")
