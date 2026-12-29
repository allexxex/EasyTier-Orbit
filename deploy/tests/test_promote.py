"""Offline publication tests. No daemon, network, user or real credential."""
from contextlib import closing, ExitStack
import io
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import orbitctl as ctl
from layout import Plan, Problem
import promote


def write(path, data, mode=0o600):
    with path.open("xb") as out:
        out.write(data if isinstance(data, bytes) else data.encode())
    path.chmod(mode)


class PublishTests(unittest.TestCase):
    def setUp(self):
        ctx = ExitStack()
        self.addCleanup(ctx.close)
        self.root = Path(ctx.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.logs = ctx.enter_context(patch("sys.stdout", new_callable=io.StringIO))
        self.release = self.root / "release"
        self.units = self.release / "units"
        self.units.mkdir(parents=True)
        self.backup = self.root / "backup"
        self.backup.mkdir()
        for name in ["ETC", "OPT", "DATA"]:
            path = self.root / name
            path.mkdir()
            ctx.enter_context(patch.object(ctl, name, path))
        ctx.enter_context(patch.object(ctl, "write", write))
        for name in ["verify_site", "probe", "stop", "start", "collision_check", "backup"]:
            setattr(self, "mock_" + name, ctx.enter_context(patch.object(ctl, name)))
        self.mock_verify_site.return_value = self.release
        self.mock_backup.return_value = self.backup
        self.old = Plan(promote.LOCAL)
        self.new = Plan(promote.LOCAL | {
            "device_url": "https://hub.example.org:31443", "device_listen": "0.0.0.0:18443",
            "relays": [{"id": "main", "listen": "0.0.0.0:21010", "endpoint": "192.168.5.4:31010"}]})
        self.mesh = {"networks": [f"room-{i:032x}" for i in range(32)],
                     "name": "orbit-" + "0"*32, "secret": "c"*64}
        self.creds = dict(web="a"*48, hook="b"*48, admin="c"*48)
        self.cert, self.key = self.root / "cert", self.root / "key"
        write(self.cert, "new-cert")
        write(self.key, "new-key")
        for name in ("cert.pem", "key.pem", "first-login.json"):
            write(ctl.ETC / name, "original-" + name)
        ctl.save(ctl.ETC / "site.json", self.old.conf)
        ctl.save(ctl.ETC / "mesh.json", self.mesh)
        write(self.release / "VERSION", "0.10.0\n")
        for name, data in ctl.unit_files(self.old, self.mesh).items():
            write(self.units / name, data)
        envs = self.old.environments(self.mesh, self.creds)
        envs["rooms"]["ROOMS_REQUIRE_INITIALIZED"] = "true"
        for name, values in envs.items():
            write(ctl.ETC / (name + ".env"), ctl.environment(values))
        self.db = ctl.DATA / "rooms" / "rooms.db"
        self.db.parent.mkdir()
        with closing(sqlite3.connect(self.db)) as con:
            con.execute("PRAGMA user_version=2")
            for name in ("rooms", "devices", "memberships", "revocations", "settings"):
                con.execute("CREATE TABLE " + name + "(id TEXT PRIMARY KEY, data TEXT NOT NULL)")
            con.commit()
        self.settings = {"Peers": None, "Pool": self.old.conf["subnet_pool"],
                         "RegistrationHash": "$2a$10$" + "a" * 53}
        self.sql("INSERT INTO settings VALUES('new_rooms',?)", json.dumps(self.settings))

    def sql(self, query, *values):
        with closing(sqlite3.connect(self.db)) as con:
            con.execute(query, values)
            con.commit()

    def snapshot(self):
        return {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}

    def move(self, apply=True):
        promote.move(self.old, self.new, self.cert, self.key, apply)

    def test_plan_has_no_side_effects_even_under_exclusive_sqlite_lock(self):
        with closing(sqlite3.connect(self.db)) as con:
            con.execute("BEGIN EXCLUSIVE")
            before = self.snapshot()
            self.move(False)
            self.assertEqual(self.snapshot(), before)
        self.mock_stop.assert_not_called()
        self.mock_backup.assert_not_called()
        self.mock_start.assert_not_called()
        self.mock_probe.assert_not_called()
        self.mock_collision_check.assert_not_called()

    def test_success_keeps_identity_data_and_units(self):
        before = self.snapshot()
        self.move()
        self.mock_stop.assert_called_once_with(self.old)
        self.mock_backup.assert_called_once_with(self.old)
        self.mock_start.assert_called_once_with(self.new)
        self.mock_collision_check.assert_called_once_with(self.new)
        relay = self.units / promote.RELAY_UNIT
        self.assertEqual((self.backup / promote.RELAY_UNIT).read_bytes(), before[relay])
        self.assertEqual(ctl.read(ctl.ETC / "site.json"), self.new.conf)
        self.assertEqual(relay.read_text(), ctl.unit_files(self.new, self.mesh)[promote.RELAY_UNIT])
        self.assertEqual(promote._env("edge")["ORBIT_DEVICE_LISTEN"], "0.0.0.0:18443")
        self.assertEqual(promote._env("edge")["ORBIT_ADMIN_LISTEN"], "")
        rooms = promote._env("rooms")
        self.assertEqual(rooms["ROOMS_CONFIG_SERVER"], "wss://hub.example.org:31443")
        self.assertEqual(rooms["ROOMS_PEERS"], ",".join(self.new.peers()))
        self.assertEqual(rooms["ROOMS_ADMIN_PASSWORD"], self.creds["admin"])
        self.assertEqual(rooms["ROOMS_REQUIRE_INITIALIZED"], "true")
        self.assertNotIn(self.creds["admin"], self.logs.getvalue())
        for path, content in before.items():
            if path.name not in ["site.json", "edge.env", "rooms.env", "cert.pem", "key.pem", promote.RELAY_UNIT]:
                self.assertEqual(path.read_bytes(), content)
        with self.assertRaisesRegex(Problem, "publish_site_changed"):
            self.move()

    def test_persistent_cold_journal_allowed_hot_journal_refused(self):
        journal = self.db.with_name("rooms.db-journal")
        for data in [b"", bytes(28) + b"old page"]:
            journal.write_bytes(data)
            self.move(False)
            self.assertEqual(journal.read_bytes(), data)
        journal.write_bytes(bytes.fromhex("d9d505f920a163d7"))
        with self.assertRaisesRegex(Problem, "database_busy"):
            self.move()
        self.mock_stop.assert_not_called()

    def test_unknown_version_and_modified_units_are_refused(self):
        version = self.release / "VERSION"
        version.write_text("0.6.0")
        with self.assertRaisesRegex(Problem, "wrong_version"):
            self.move()
        version.write_text("0.10.0")
        (self.units / promote.RELAY_UNIT).write_text("changed")
        with self.assertRaisesRegex(Problem, "unit_changed"):
            self.move()
        self.mock_stop.assert_not_called()

    def test_changed_topology_and_loopback_origin_are_not_accepted(self):
        for override in [{"admin_listen": "0.0.0.0:18444"}, {"device_url": "https://127.0.0.1"},
                         {"room_capacity": 10}, {"device_url": "https://192.168.5.4:31010"},
                         {"device_url": "https://docs.example"},
                         {"relays": [self.new.local | {"endpoint": "192.0.2.10:31010"}]},
                         {"device_listen": "127.0.0.1:18443"}]:
            with self.subTest(override=override), self.assertRaises(Problem):
                promote.move(self.old, Plan(self.new.conf | override), self.cert, self.key, True)
        self.mock_stop.assert_not_called()

    def test_active_data_and_custom_settings_are_refused(self):
        for name in ["rooms", "devices", "memberships", "revocations"]:
            self.sql("INSERT INTO " + name + " VALUES('row','{}')")
            with self.assertRaisesRegex(Problem, "existing_" + name):
                self.move()
            self.sql("DELETE FROM " + name)
        for override in [{"Peers": self.old.peers()}, {"Maintenance": ["127.0.0.1:21010"]},
                         {"RegistrationHash": ""}, {"Pool": "10.99.0.0/16"}]:
            self.sql("UPDATE settings SET data=?", json.dumps(self.settings | override))
            with self.assertRaises(Problem):
                self.move()
        self.mock_stop.assert_not_called()

    def test_device_created_during_shutdown_never_stranded(self):
        self.mock_stop.side_effect = lambda plan: self.sql("INSERT INTO devices VALUES('device','{}')")
        with self.assertRaisesRegex(Problem, "existing_devices"):
            self.move()
        self.mock_start.assert_called_once_with(self.old)
        self.mock_backup.assert_not_called()
        self.assertEqual(ctl.read(ctl.ETC / "site.json"), self.old.conf)

    def test_failed_health_check_restores_local_hub(self):
        before = self.snapshot()
        self.mock_start.side_effect = [Problem("readiness"), None]
        with self.assertRaisesRegex(Problem, "readiness"):
            self.move()
        self.assertEqual(self.mock_start.call_args_list[-1].args[0], self.old)
        for path, content in before.items():
            self.assertEqual(path.read_bytes(), content)

    def test_interrupted_publish_restores_partial_writes(self):
        before = self.snapshot()
        original = promote._replace
        once = [True]

        def fail_once(path, content):
            if once and path.name == "rooms.env":
                once.pop()
                raise OSError()
            original(path, content)

        with patch.object(promote, "_replace", side_effect=fail_once), self.assertRaises(OSError):
            self.move()
        self.mock_start.assert_called_once_with(self.old)
        for path, content in before.items():
            self.assertEqual(path.read_bytes(), content)


if __name__ == "__main__":
    unittest.main()
