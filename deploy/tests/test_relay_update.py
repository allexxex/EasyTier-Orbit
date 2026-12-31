"""No real network, package installation, privilege or system service access."""
from contextlib import ExitStack, redirect_stdout
from hashlib import sha256
from io import BytesIO, StringIO
import json
from pathlib import Path
import sys
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import relay_update as agent
import standalone as node
from layout import Problem


def profile():
    return {"role": "relay", "local_relay": "east",
            "backbone": {"name": "orbit-" + "1" * 32, "secret": "2" * 64, "networks": ["room-" + "3" * 32]},
            "relays": [{"id": "east", "listen": "0.0.0.0:21010", "endpoint": "10.5.0.2:31010"}],
            "update": {"origin": "https://edge.example.org:32002", "token": "a" * 64}}


def policy(action="none", generation=0):
    return {"enabled": True, "channel": "stable", "action": action, "generation": generation}


def archive(*, extra=None, symlink=False, omitted=None):
    raw = BytesIO()
    with tarfile.open(fileobj=raw, mode="w:gz") as tar:
        for name in sorted(agent.FILES - {omitted}) + ([extra] if extra else []):
            entry = tarfile.TarInfo("et-orbit-node-0.11.9/" + name)
            data = b"0.11.9\n" if name == "VERSION" else b"# empty\n"
            if symlink and name == "upstream.py":
                entry.type, entry.linkname = tarfile.SYMTYPE, "standalone.py"
                tar.addfile(entry)
            else:
                entry.size = len(data)
                tar.addfile(entry, BytesIO(data))
    data = raw.getvalue()
    return data, {"version": "0.11.9", "bytes": len(data), "sha256": sha256(data).hexdigest()}


class RelayUpdateTests(unittest.TestCase):
    def setUp(self):
        self.ctx = ExitStack()
        self.addCleanup(self.ctx.close)
        self.output = self.ctx.enter_context(redirect_stdout(StringIO()))
        self.plan = node.parse(json.dumps(profile()).encode())
        self.binding = node.enrollment(self.plan, node.options(["--profile", "sample"]), False)
        self.temp = Path(self.ctx.enter_context(tempfile.TemporaryDirectory())).resolve()

    def mock(self, obj, key, **options):
        return self.ctx.enter_context(patch.object(obj, key, **options))

    def test_profile_credential_does_not_reach_kernel_or_console(self):
        self.assertNotIn("update", self.plan.conf)
        self.assertNotIn("a"*64, node.environment(self.plan) + self.output.getvalue() + str(self.plan.conf))
        agent.validate_binding(self.binding, self.plan)
        with self.assertRaises(Problem):
            agent.validate_binding(self.binding | {"endpoint": "10.1.1.1:9000"}, self.plan)
        for change in (None, [], {"token": "3"*64}, {"origin": "http://host", "token": "a"*64},
                       {"origin": "", "token": "x"*64}, profile()["update"] | {"exec": "invalid"}):
            with self.subTest(change=type(change)), self.assertRaises(Problem):
                node.parse(json.dumps(profile() | {"update": change}).encode())
        old = profile()
        del old["update"]
        self.assertIsNone(node.parse(json.dumps(old).encode()).update)
        self.assertIsNone(node.enrollment(self.plan, node.options(["--offline", "--profile", "x"]), False))
        a = node.options(["--claim", "https://10.0.0.3", "--fingerprint", "b"*64])
        enrollment = node.enrollment(self.plan, a, False)
        self.assertEqual(enrollment["origin"], a.claim)
        self.assertEqual(enrollment["fingerprint"], "b"*64)

    def test_same_profile_needs_explicit_apply_before_binding_existing_relay(self):
        active = self.temp / "current"
        active.touch()
        self.ctx.enter_context(patch.object(node, "ACTIVE", active))
        plan = node.configured(self.plan, node.options([]))
        self.mock(node, "installed", return_value=(self.temp, plan))
        self.mock(node, "private_file", return_value=json.dumps(profile()).encode())
        self.mock(node, "health")
        self.mock(node.ctl, "old", return_value=(None, None))
        change = self.mock(node, "change")
        enroll = self.mock(agent, "enroll")
        args = ["--profile", "/root/example", "--update"]
        node.execute(node.options(args), False, (None, None))
        enroll.assert_not_called()
        node.execute(node.options(args + ["--apply"]), False, (None, None))
        enroll.assert_called_once_with(self.binding)
        change.assert_not_called()

    def test_device_heartbeat_is_authenticated_has_no_redirect_and_limited_content(self):
        https = self.mock(node, "HTTPSConnection")
        tls = self.mock(node.ssl, "create_default_context")
        conn = https.return_value
        response = conn.getresponse.return_value
        response.status = 200
        response.headers.get_content_type.return_value = "application/json"
        response.read.return_value = json.dumps(policy()).encode()
        self.mock(agent, "current_program", return_value="0.11.8")
        self.mock(agent, "core_metadata", return_value={"version": "2.6.4"})
        state = {"generation": 7, "result": "available", "available": "0.11.9", "secret": "sensitive"}
        self.assertEqual(agent.heartbeat(self.binding, state), policy())
        tls.assert_called_once()
        self.assertEqual(conn.request.call_args.args, ("POST", "/api/relay/heartbeat"))
        fields = conn.request.call_args.kwargs
        self.assertEqual(fields["headers"]["Authorization"], "Bearer " + self.binding["token"])
        self.assertEqual(json.loads(fields["body"]), {"version": "0.11.8", "core_version": "2.6.4",
                                                      "generation": 7, "result": "available", "available": "0.11.9"})
        for status in (301, 307, 403, 429, 503):
            response.status = status
            with self.assertRaises(Problem):
                agent.heartbeat(self.binding, state)
        self.assertEqual(https.call_count, 6)
        self.assertNotIn(self.binding["token"], self.output.getvalue())

    def test_policy_never_carries_command_version_or_url(self):
        self.assertEqual(agent.decode_policy(json.dumps(policy("apply", 7)).encode()), policy("apply", 7))
        for change in ({"url": "https://host"}, {"action": "run"}, {"channel": "custom"}, {"generation": True},
                       {"enabled": 1}, {"generation": 2**53}, {"generation": -1}, {"version": "0.11.9"}):
            with self.subTest(change=change), self.assertRaises(Problem):
                agent.decode_policy(json.dumps(policy() | change).encode())
        for raw in (b"{", b" " * 5000, b'{"action":"apply","action":"none"}'):
            with self.assertRaises(Problem):
                agent.decode_policy(raw)

    def test_unpacked_release_rejects_wrong_digests_paths_links_duplicates_and_missing_files(self):
        data, manifest = archive()
        self.assertEqual(set(agent.unpack(data, manifest)), agent.FILES)
        for args in ({"extra": "../escape"}, {"extra": "VERSION"}, {"symlink": True}, {"omitted": "layout.py"}):
            with self.subTest(args=args), self.assertRaises(Problem):
                agent.unpack(*archive(**args))
        for bad in (data[:-1], data+b"extra", b"*" + data[1:]):
            with self.assertRaises(Problem):
                agent.unpack(bad, manifest)

    def tick_fixture(self):
        self.ctx.enter_context(patch.object(agent, "CURRENT", agent.ctl.SRC))
        self.ctx.enter_context(patch.object(agent, "PENDING", self.temp / "pending"))
        self.mock(agent, "current_program", return_value=agent.ctl.VERSION)
        self.mock(agent, "check_units")
        self.mock(node, "installed", return_value=(self.temp, self.plan))
        self.records = {agent.STATUS: {"generation": 0, "result": "idle"}, agent.CREDENTIAL: self.binding}
        self.mock(agent, "read", side_effect=lambda path: self.records[path].copy())
        self.mock(agent, "save", side_effect=lambda path, v: self.records.update({path: v.copy()}))
        self.reports = []
        self.command = policy()
        def post(binding, state):
            self.reports.append(state.copy())
            return self.command
        self.mock(agent, "heartbeat", side_effect=post)

    def test_panel_only_authorization_and_deduplication_including_failure(self):
        self.tick_fixture()
        perform = self.mock(agent, "perform", side_effect=Problem("download_failed"))
        agent.tick()
        perform.assert_not_called()  # enabled but no leased command
        self.command = policy("apply", 8)
        agent.tick()
        self.assertEqual([r["result"] for r in self.reports[-3:]], ["idle", "updating", "failed"])
        self.assertEqual(self.records[agent.STATUS], {"generation": 8, "result": "failed"})
        agent.tick()
        self.command = policy("apply", 7)
        agent.tick()
        perform.assert_called_once()
        self.command = policy("none", 8)
        self.records[agent.STATUS]["result"] = "updating"
        agent.tick()
        self.assertEqual(self.records[agent.STATUS]["result"], "failed")
        perform.assert_called_once()

    def test_check_does_not_install_and_propagates_both_versions(self):
        self.tick_fixture()
        self.command = policy("check", 1) | {"channel": "preview"}
        release = self.mock(agent.upstream, "relay_candidate", create=True, return_value={"version": "0.11.9"})
        self.mock(agent.upstream, "core_candidate", create=True, return_value={"version": "2.7.3"})
        downloads = self.mock(agent.upstream, "relay_download", create=True)
        self.mock(agent, "core_metadata", return_value={"version": "2.6.4"})
        change = self.mock(agent, "activate")
        agent.tick()
        release.assert_called_once_with(agent.ctl.VERSION, "preview")
        self.assertEqual(self.reports[-1], {"generation": 1, "result": "available", "available": "0.11.9",
                                           "core_available": "2.7.3"})
        change.assert_not_called()
        downloads.assert_not_called()

    def test_download_cannot_apply_after_lease_is_revoked(self):
        self.tick_fixture()
        self.command = policy("apply", 12)
        self.mock(agent.upstream, "relay_candidate", return_value=None)
        self.mock(agent.upstream, "core_candidate", return_value={"version": "2.7.3"})
        self.mock(agent, "core_metadata", return_value={"version": "2.6.4"})
        def download(manifest, names):
            self.command = policy("none", 0)
            return {name: b"new image" for name in names}
        fetch = self.mock(agent.upstream, "core_download", side_effect=download)
        self.mock(node, "health")
        activate = self.mock(agent, "activate")
        agent.tick()
        fetch.assert_called_once()
        activate.assert_not_called()
        self.assertEqual(self.reports[-1]["result"], "failed")
        self.assertEqual(self.reports[-1]["generation"], 12)

    def test_combined_apply_acknowledges_only_after_both_artifacts_verified(self):
        self.tick_fixture()
        self.command = policy("apply", 15) | {"enabled": False, "channel": "preview"}
        data, manifest = archive()
        self.mock(agent.upstream, "relay_candidate", return_value=manifest)
        self.mock(agent.upstream, "relay_download", return_value=data)
        self.mock(agent.upstream, "core_candidate", return_value={"version": "2.7.3"})
        self.mock(agent, "core_metadata", return_value={"version": "2.6.4"})
        images = {name: b"new image" for name in node.BINARIES}
        self.mock(agent.upstream, "core_download", return_value=images)
        self.mock(node, "health")
        self.mock(agent, "stage", return_value=self.temp)
        activate = self.mock(agent, "activate", return_value="updated")
        agent.tick()
        activate.assert_called_once_with(self.plan, self.temp, {"version": "2.7.3"}, images)
        self.assertEqual([r["result"] for r in self.reports], ["idle", "updating", "updating", "updated"])
        self.assertEqual(self.records[agent.STATUS], {"generation": 15, "result": "updated"})

    def test_official_failure_keeps_signed_agent_update_and_uninstalled_core_visible(self):
        self.tick_fixture()
        data, manifest = archive()
        self.mock(agent.upstream, "relay_candidate", return_value=manifest)
        download = self.mock(agent.upstream, "relay_download", return_value=data)
        self.mock(agent, "core_metadata", return_value={"version": "2.7.2"})
        candidate = self.mock(agent.upstream, "core_candidate", side_effect=Problem("update_network_unavailable"))
        images = self.mock(agent.upstream, "core_download", side_effect=Problem("core_digest_mismatch"))
        self.mock(agent, "stage", return_value=self.temp)
        health = self.mock(node, "health")
        activate = self.mock(agent, "activate", return_value="updated")
        self.command = policy("check", 1)
        agent.tick()
        self.assertEqual(self.reports[-1], {"generation": 1, "result": "available", "available": "0.11.9"})
        download.assert_not_called()
        self.command = policy("apply", 2)
        agent.tick()
        images.assert_not_called()
        activate.assert_called_once_with(self.plan, self.temp, None, None)
        self.assertEqual(self.reports[-1], {"generation": 2, "result": "updated"})
        candidate.side_effect = None
        candidate.return_value = {"version": "2.7.3"}
        self.command = policy("apply", 3)
        agent.tick()
        images.assert_called_once()
        self.assertEqual(health.call_count, 2)
        self.assertEqual(activate.call_count, 2)
        activate.assert_called_with(self.plan, self.temp, None, None)
        self.assertEqual(self.reports[-1], {"generation": 3, "result": "updated", "core_available": "2.7.3"})

    def test_core_only_failures_and_local_drift_still_fail_closed(self):
        self.tick_fixture()
        relay = self.mock(agent.upstream, "relay_candidate", return_value=None)
        local = self.mock(agent, "core_metadata", return_value={"version": "2.6.4"})
        candidate = self.mock(agent.upstream, "core_candidate",
                              side_effect=[Problem("update_network_unavailable"), {"version": "2.7.3"}])
        self.mock(agent.upstream, "core_download", side_effect=Problem("core_digest_mismatch"))
        activate = self.mock(agent, "activate")
        for generation in (1, 2):
            self.command = policy("apply", generation)
            agent.tick()
            self.assertEqual(self.reports[-1]["result"], "failed")
        relay.return_value = {"version": "0.11.9"}
        local.side_effect = Problem("relay_core_changed")
        self.command = policy("apply", 3)
        agent.tick()
        self.assertEqual(self.reports[-1]["result"], "failed")
        self.assertEqual(candidate.call_count, 2)
        activate.assert_not_called()

    def test_program_only_update_does_not_restart_or_touch_system_network(self):
        swap = self.mock(agent.ctl, "swap")
        system = self.mock(agent.ctl, "system")
        target = self.temp / "v0.11.9"
        self.assertEqual(agent.activate(self.plan, target, None, None), "updated")
        swap.assert_called_once_with(agent.CURRENT, target)
        system.assert_not_called()
        self.assertIn("ProtectSystem=strict", agent.UNITS[agent.SERVICE])
        self.assertNotIn("Listen", str(agent.UNITS))
        self.assertNotIn("token", str(agent.UNITS))

    def test_failed_core_health_check_restores_both_images_and_restarts_only_relay(self):
        for key in ("CORE", "PENDING", "AGENT", "CURRENT"):
            self.ctx.enter_context(patch.object(agent, key, self.temp / key))
        agent.AGENT.mkdir()
        self.ctx.enter_context(patch.object(node, "OPT", self.temp))
        images = {n: b"old " + n.encode() for n in node.BINARIES}
        old = {"version": "2.6.4", "images": {n: sha256(data).hexdigest() for n, data in images.items()}}
        for name, data in images.items():
            (self.temp/name).write_bytes(data)
        self.ctx.enter_context(patch.object(agent, "ET", old["images"]))
        self.mock(agent.ctl, "write", side_effect=lambda p, d, m: p.write_bytes(d if isinstance(d, bytes) else d.encode()))
        self.mock(agent, "read", side_effect=lambda p: json.loads(p.read_bytes()))
        self.mock(agent, "current_program", return_value="0.11.8")
        self.mock(agent, "core_metadata", return_value=old)
        self.mock(agent, "trusted_dir")
        self.mock(agent.ctl, "swap")
        self.mock(node, "installed", return_value=(self.temp, self.plan))
        self.mock(node, "wait_ready", side_effect=[Problem("timeout"), None])
        system = self.mock(agent.ctl, "system")
        new = {n: b"new " + n.encode() for n in node.BINARIES}
        self.assertEqual(agent.activate(self.plan, None, {"version": "2.7.2"}, new), "rolled_back")
        self.assertEqual({n: (self.temp/n).read_bytes() for n in node.BINARIES}, images)
        self.assertFalse(agent.PENDING.exists())
        self.assertFalse(agent.CORE.exists())
        self.assertTrue(all(c.args[1] == node.SERVICE for c in system.call_args_list))
        self.assertEqual(sum(c.args[0] == "restart" for c in system.call_args_list), 2)


if __name__ == "__main__":
    unittest.main()
