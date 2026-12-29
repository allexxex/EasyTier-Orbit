"""Validation and rollback tests. All service calls are mocked."""
from collections import Counter
from contextlib import ExitStack, nullcontext, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import hub
import migrate as m
from layout import Problem


class RelayMigrationTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.stack = stack
        root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        directory = root / "override"
        directory.mkdir()
        stack.enter_context(patch.multiple(m, DIRECTORY=directory, ENV=directory/"active.env",
                                          DROP=directory/"active.conf", BACKUPS=root/"backups"))
        stack.enter_context(patch.object(m.ctl, "ETC", root / "etc"))
        stack.enter_context(patch.object(m, "trusted"))
        stack.enter_context(patch.object(m, "guarded", side_effect=nullcontext))
        stack.enter_context(patch.object(m.signal, "signal"))
        stack.enter_context(patch.object(m.signal, "SIGHUP", 1, create=True))
        stack.enter_context(patch.object(m.ctl, "write",
            side_effect=lambda path, data: path.write_bytes(data if isinstance(data, bytes) else data.encode())))
        self.restart = stack.enter_context(patch.object(m, "restart"))
        self.raw = (f"[Service]\nExecStart={m.CORE} --private-mode true --secure-mode true "
                    "--network-name keep-this --network-secret protected \\\n"
                    " -l tcp://0.0.0.0:11010 -l udp://0.0.0.0:11010 "
                    "--mapped-listeners tcp://192.0.2.3:32010 udp://192.0.2.3:32010 "
                    "-p tcp://192.0.2.3:32011\n").encode()
        # Windows pathlib stringifies absolute Linux paths with backslashes.
        self.raw = self.raw.replace(str(m.CORE).encode(), b"/opt/easytier/easytier-core")
        stack.enter_context(patch.object(m, "CORE", "/opt/easytier/easytier-core"))
        self.args = m.parse(self.raw)
        self.output = stack.enter_context(redirect_stdout(StringIO()))
        self.names = ["room-" + letter*32 for letter in "ab"]
        self.new, self.drop, self.env = m.render(self.args, self.names, "e"*16)
        self.before = ({"ActiveState":"active"}, {"MainPID":"100"})
        self.peers = Counter(["other"])

    def test_legacy_and_ambiguous_modes_fail_before_backup(self):
        for flag in (b"", b"--secure-mode false"):
            with self.assertRaisesRegex(Problem, m.LEGACY):
                m.original(m.parse(self.raw.replace(b"--secure-mode true", flag)))
        for extra in ("--network-name other", "--private-mode true", "--relay-network-whitelist *",
                      "--config-file some.toml", "--secure-mode true", "--rpc-portal 0.0.0.0:8000"):
            with self.assertRaises(Problem):
                m.original(self.args + extra.split())
        for raw in (self.raw*2, self.raw+b"Environment=ET_TEST=0\n",
                    self.raw.replace(b"protected", b"$hidden"), self.raw+b"ExecStartPre=/bin/true\n"):
            with self.assertRaises(Problem):
                m.parse(raw)
        self.assertFalse(m.BACKUPS.exists())
        self.restart.assert_not_called()

    def test_secret_only_in_private_env_and_network_retained(self):
        m.original(self.args)
        self.assertNotIn(b"protected", self.drop)
        self.assertEqual(self.env, b"ET_NETWORK_SECRET=protected\n")
        self.assertNotIn("--network-secret", self.new)
        self.assertEqual(m.values(self.new, "--network-name"), ["keep-this"])
        self.assertEqual(m.values(self.new, "--secure-mode"), ["true"])
        self.assertEqual(m.values(self.new, "--private-mode"), ["false"])
        self.assertEqual(m.values(self.new, "--relay-network-whitelist"), self.names)
        self.assertEqual(m.values(self.new, "-p"), m.values(self.args, "-p"))
        self.assertEqual(m.values(self.new, "--mapped-listeners"), m.values(self.args, "--mapped-listeners"))

    def test_profile_must_match_both_mappings_and_other_peer(self):
        plan = hub.plan_for(hub.options(["--device-url","https://rooms.example.org",
            "--cert","/cert","--key","/key","--external-relay","192.0.2.3:32010",
            "--external-relay","192.0.2.3:32011"]))
        profiles = plan.remote_configs(m.ctl.random_mesh(plan))
        f = m.DIRECTORY.parent / "relay.json"
        f.write_text(json.dumps(profiles["relay1"]))
        f.chmod(0o600)
        # Use the same mode check on Windows where chmod only sets read-only.
        with patch.object(type(f),"stat", return_value=type("File",(),{"st_mode":0o100600,"st_size":1})()):
            self.assertTrue(m.profile(f, self.args))
            for i in (-1, -3, -4):
                changed = list(self.args)
                changed[i] += "1"
                with self.assertRaisesRegex(Problem, "relay_endpoint_mismatch"):
                    m.profile(f, changed)
            f.write_text(json.dumps(profiles["relay2"]))
            with self.assertRaisesRegex(Problem, "relay_endpoint_mismatch"):
                m.profile(f, self.args)

    def command(self, restore=False, apply=True, interactive=False, answer=""):
        options = ["--restore-relay"] if restore else ["--migrate-relay", "profile"]
        if apply:
            options.append("--apply")
        with patch.object(m, "configuration", return_value=(self.raw, self.args, m.DROP.exists())), \
                patch.object(m.ctl, "old", return_value=self.before), \
                patch.object(m, "profile", return_value=self.names), \
                patch.object(m, "running", return_value=self.peers):
            m.execute(hub.options(options), self.before, interactive, lambda _:answer)

    def test_dry_run_and_wrong_confirmation_create_nothing(self):
        self.command(apply=False)
        self.command(apply=False, interactive=True, answer="INSTALL")
        self.assertFalse(m.BACKUPS.exists())
        self.assertEqual(list(m.DIRECTORY.iterdir()), [])
        self.restart.assert_not_called()

    def test_apply_repeat_and_restore(self):
        self.command(apply=False, interactive=True, answer="MIGRATE")
        self.command()
        self.assertEqual(self.restart.call_count, 1)
        self.assertIn("relay_already_migrated", self.output.getvalue())
        self.command(restore=True, apply=False)
        self.assertTrue(m.DROP.exists())
        self.command(restore=True, apply=False, interactive=True, answer="RESTORE")
        self.assertEqual(self.restart.call_count, 2)
        self.assertEqual(self.restart.call_args.args[0], self.args)
        self.assertEqual(list(m.DIRECTORY.iterdir()), [])
        self.assertEqual(next(m.BACKUPS.glob("*/easytier.service")).read_bytes(), self.raw)
        self.assertNotIn("protected", self.output.getvalue())

    def test_tampered_override_env_and_backup_are_not_replaced(self):
        self.command()
        for path in (m.DROP, m.ENV, next(m.BACKUPS.glob("*/easytier.service"))):
            data = path.read_bytes()
            path.write_bytes(data + b"# user edit\n")
            with self.assertRaisesRegex(Problem, m.DRIFT):
                self.command(restore=True)
            self.assertTrue(path.read_bytes().endswith(b"# user edit\n"))
            path.write_bytes(data)
        self.assertEqual(self.restart.call_count, 1)

    def test_rollback_on_interrupt_and_restore_failure(self):
        self.restart.side_effect = [KeyboardInterrupt(), None]
        with self.assertRaisesRegex(Problem, "failed_rolled_back"):
            self.command()
        self.assertEqual(list(m.DIRECTORY.iterdir()), [])
        self.assertEqual(self.restart.call_args.args[0], self.args)
        self.restart.side_effect = None
        self.command()
        previous = (m.DROP.read_bytes(), m.ENV.read_bytes())
        self.restart.side_effect = [Problem("timeout"), None]
        with self.assertRaisesRegex(Problem, "failed_rolled_back"):
            self.command(restore=True)
        self.assertEqual((m.DROP.read_bytes(), m.ENV.read_bytes()), previous)

    def test_failed_recovery_does_not_claim_success(self):
        self.restart.side_effect = Problem("timeout")
        with self.assertRaisesRegex(Problem, "rollback_needs_attention"):
            self.command()
        self.assertNotIn("PASS relay_migrated", self.output.getvalue())
