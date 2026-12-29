"""Exercise the one-file installer's dispatcher without system, network or disk writes."""
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import hub


class WizardTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.output = stack.enter_context(redirect_stdout(StringIO()))
        self.answer = stack.enter_context(patch("builtins.input", side_effect=[]))
        self.exists = stack.enter_context(patch("os.path.lexists", return_value=False))
        stack.enter_context(patch("os.umask"))
        stack.enter_context(patch("shutil.which", return_value="/usr/bin/unshare"))
        self.migration = Mock()
        stack.enter_context(patch.dict(sys.modules, {"migrate": self.migration}))
        for name in ("host", "Lock", "old", "cmd", "inputs", "check_site", "install",
                     "verify_site", "probe", "load", "check_tls"):
            setattr(self, name, stack.enter_context(patch.object(hub.ctl, name)))
        self.old.return_value = (None, None)
        self.cmd.return_value.returncode = 0
        self.source = stack.enter_context(patch.object(hub.upstream, "resolve"))

    def test_shared_ip_preserves_external_order_and_roles(self):
        for choice in ("2", "3"):
            with self.subTest(choice=choice):
                answers = [choice, "https://rooms.example.org:31443"]
                if choice == "3":
                    answers.append("192.0.2.10:32010")
                self.answer.side_effect = answers + ["192.0.2.10:32011, 192.0.2.10:32012", "", ""]
                a = hub.options([])
                hub.wizard(a, False)
                p = hub.plan_for(a)
                self.assertEqual(p.local is not None, choice == "3")
                external = [(r["id"], r["endpoint"]) for r in p.relays if r != p.local]
                self.assertEqual(external, [("relay1", "192.0.2.10:32011"),
                                            ("relay2", "192.0.2.10:32012")])
                self.assertFalse(a.apply)

    def test_new_relay_profile_is_distinct_from_migration(self):
        self.answer.side_effect = ["4", ""]
        a = hub.options([])
        hub.wizard(a, False)
        self.assertEqual(a.relay_profile, Path("/root/relay-relay1.json"))
        self.assertIsNone(a.migrate_relay)
        self.assertFalse(a.apply)

    def test_relay_actions_dispatch_without_installation(self):
        for existing, choice, attr, value in (
            (False, ["7"], "relay_status", True),
            (True, ["5", "/root/relay-relay2.json"], "migrate_relay", Path("/root/relay-relay2.json")),
            (False, ["6"], "restore_relay", True),
        ):
            with self.subTest(choice=choice):
                self.exists.return_value = existing
                self.answer.side_effect = choice
                self.migration.reset_mock()
                hub.run([])
                self.migration.execute.assert_called_once()
                a, before, interactive, ask = self.migration.execute.call_args.args
                self.assertEqual(getattr(a, attr), value)
                self.assertFalse(a.apply)
                self.assertEqual(before, self.old.return_value)
                self.assertTrue(interactive)
                self.assertIs(ask, hub.ask)
        self.install.assert_not_called()
        self.source.assert_not_called()

    def test_existing_defaults_to_status_and_rejects_overwrite(self):
        self.exists.return_value = True
        self.load.return_value = hub.plan_for(hub.options(["--local"]))
        self.answer.side_effect = [""]
        hub.run([])
        self.assertIn("PASS status", self.output.getvalue())
        self.probe.assert_called_once_with(self.load.return_value)
        for number in ("0", "1", "2", "3", "4"):
            with self.subTest(number=number), self.assertRaisesRegex(SystemExit, "STOP cancelled"):
                self.answer.side_effect = [number]
                hub.run([])
        self.install.assert_not_called()
        self.source.assert_not_called()

    def test_publish_menu_plans_only_single_relay_on_installed_host(self):
        self.answer.side_effect = ["8", "https://rooms.example.org:31443", "192.0.2.10:32010", "", ""]
        a = hub.options([])
        hub.wizard(a, True)
        self.assertTrue(a.publish)
        self.assertFalse(a.apply)
        p = hub.plan_for(a)
        self.assertEqual(p.relays, [p.local])
        self.answer.side_effect = ["8"]
        with self.assertRaisesRegex(SystemExit, "STOP cancelled"):
            hub.run([])

    def test_incompatible_actions_fail_before_dispatch(self):
        for args in (
            ["--relay-status", "--apply"], ["--restore-relay", "--status"],
            ["--restore-relay", "--upstream", "/root/images.zip"],
            ["--migrate-relay", "profile", "--relay-profile", "other"],
            ["--migrate-relay", "profile", "--local"],
            ["--relay-status", "--external-relay", "192.0.2.10:32011"],
            ["--status", "--upstream", "/root/images.zip"],
        ):
            with self.subTest(args=args), self.assertRaisesRegex(SystemExit, "STOP (relay_action_only|status_only)"):
                hub.run(args)
        for args in (["--restore-relay", "--relay-status"], ["--restore-relay", "--migrate-relay", "profile"]):
            with self.subTest(args=args), redirect_stderr(StringIO()), self.assertRaises(SystemExit) as exc:
                hub.run(args)
            self.assertEqual(exc.exception.code, 2)
        self.migration.execute.assert_not_called()
        self.answer.assert_not_called()
        self.install.assert_not_called()
        self.source.assert_not_called()

    def test_explicit_zip_still_prompts_and_requires_uppercase_confirmation(self):
        path = "/root/easytier-linux-x86_64-v2.6.4.zip"
        with patch.object(hub, "certificates", return_value=(None, None)):
            self.answer.side_effect = ["1", "install", "1", "INSTALL"]
            hub.run(["--upstream", path])
            self.install.assert_not_called()
            self.assertEqual(self.source.call_args.args[0], Path(path))
            hub.run(["--upstream", path])
        self.install.assert_called_once()
        self.assertIn("PASS ready", self.output.getvalue())

    def test_original_service_changed_at_confirmation_aborts_install(self):
        self.old.side_effect = [(None, None), ({"MainPID": "2"}, None), ({"MainPID": "2"}, None)]
        self.answer.side_effect = ["1", "INSTALL"]
        with patch.object(hub, "certificates", return_value=(None, None)), self.assertRaisesRegex(
                SystemExit, "STOP original_service_state_changed"):
            hub.run([])
        self.install.assert_not_called()


if __name__ == "__main__":
    unittest.main()
