"""Exercise the manual upgrade boundary without touching a running service."""
from contextlib import ExitStack
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import orbitctl as ctl
from layout import Problem


class ManualUpgrade(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.current = root / "0.11.10-0123456789ab"
        self.current.mkdir()
        (self.current / "VERSION").write_bytes(b"0.11.10\n")
        self.source = root / "package"
        self.source.mkdir()
        self.plan = SimpleNamespace(hub=True)
        stack.enter_context(patch.object(ctl, "SRC", self.source))
        stack.enter_context(patch.object(ctl.os, "umask"))
        stack.enter_context(patch("builtins.print"))
        for name in ("host", "Lock", "old", "load", "verify_site", "read", "inputs",
                     "check_tls", "stage", "change", "release_path"):
            setattr(self, name, stack.enter_context(patch.object(ctl, name)))
        self.load.return_value = self.plan
        self.verify_site.return_value = self.current

    def run_cli(self, action, target):
        (self.source / "VERSION").write_text(target + "\n", encoding="ascii")
        with patch.object(sys, "argv", ["orbitctl.py", action, "--apply"]):
            ctl.main()

    def test_older_or_malformed_package_never_stages_or_stops_services(self):
        for value in ("0.11.9", "0.11.10-dev.3", "0.10.1", "0.11.010", "0.11.11-rc.1"):
            with self.subTest(value=value), self.assertRaises(Problem):
                self.run_cli("upgrade", value)
        self.inputs.assert_not_called()
        self.check_tls.assert_not_called()
        self.stage.assert_not_called()
        self.change.assert_not_called()

    def test_installed_version_must_agree_with_release_directory(self):
        (self.current / "VERSION").write_bytes(b"0.11.8\n")
        with self.assertRaisesRegex(Problem, "installed_version_mismatch"):
            self.run_cli("upgrade", "0.11.9")
        self.stage.assert_not_called()
        self.change.assert_not_called()

    def test_equal_or_newer_version_uses_existing_upgrade_path(self):
        for value in ("0.11.10", "0.11.11", "0.11.100"):
            with self.subTest(value=value):
                self.run_cli("upgrade", value)
                self.inputs.assert_called_with(self.source, self.plan, self.current)
                self.change.assert_called_with(self.plan, "upgrade", self.stage.return_value)
        self.assertEqual(self.change.call_count, 3)

    def test_historical_versions_use_numeric_and_prerelease_order(self):
        versions = ["0.5.9", "0.5.10", "0.6.0-dev", "0.6.0-dev.2", "0.6.0-dev.3",
                    "0.6.0", "0.10.0", "0.10.1", "0.11.0", "0.11.9", "0.11.10"]
        for prior, later in zip(versions, versions[1:]):
            self.assertLess(ctl.upgrade_order(prior), ctl.upgrade_order(later))

    def test_explicit_rollback_still_uses_existing_recovery_path(self):
        previous = self.current.parent / "0.11.9-abcdef012345"
        self.release_path.return_value = previous
        self.run_cli("rollback", "0.11.9")
        self.inputs.assert_called_once_with(previous, self.plan, previous)
        self.change.assert_called_once_with(self.plan, "rollback", previous)
        self.stage.assert_not_called()
