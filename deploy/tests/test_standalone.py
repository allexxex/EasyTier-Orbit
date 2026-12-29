"""Independent relay installer. Only synthetic profiles and mocked service calls."""
from contextlib import ExitStack, nullcontext, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import ssl
import stat
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import standalone as node
from layout import Problem


def raw(port=21010, endpoint="10.1.0.3:30441"):
    return json.dumps({
        "role": "relay", "local_relay": "west",
        "backbone": {"name": "orbit-" + "1" * 32, "secret": "2" * 64,
                     "networks": ["room-" + "3" * 32]},
        "relays": [
            {"id": "west", "listen": f"0.0.0.0:{port}", "endpoint": endpoint},
            {"id": "east", "listen": "0.0.0.0:21010", "endpoint": "10.1.0.3:30442"},
        ],
    }).encode()


class NodeTests(unittest.TestCase):
    def setUp(self):
        stack = self.stack = ExitStack()
        self.addCleanup(stack.close)
        self.log = stack.enter_context(redirect_stdout(StringIO()))
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        for key, value in {
            "OPT":self.root / "bin", "ETC":self.root / "config", "ACTIVE":self.root / "config/current",
            "RUNTIME":self.root / "runtime", "UNIT":self.root / "node.service",
        }.items():
            stack.enter_context(patch.object(node, key, value))
        self.collision = self.mock(node.ctl, "collision_check")
        self.cmd = self.mock(node.ctl, "cmd")
        self.system = self.mock(node.ctl, "system")
        self.mock(node.ctl, "old", return_value=(None, None))
        self.acquire = self.mock(node.upstream, "acquire", create=True)
        self.getpass = self.mock(node.getpass, "getpass")
        self.http = self.mock(node, "HTTPSConnection")
        self.mock(node.ssl, "create_default_context", return_value=Mock())
        self.mock(node, "interruptible", side_effect=nullcontext)
        self.args = node.options(["--profile", "/root/relay.json"])
        self.plan = node.configured(node.parse(raw()), self.args)

    def mock(self, obj, name, **kw):
        return self.stack.enter_context(patch.object(obj, name, **kw))

    def execute(self, args, interactive=False):
        node.execute(args, interactive, (None, None))

    def test_no_hub_privileges_or_shell_and_private_environment(self):
        unit, env = node.unit(), node.environment(self.plan)
        self.assertIn("DynamicUser=yes", unit)
        self.assertIn("User=et-orbit-node", unit)
        self.assertNotIn("et-orbit.target", unit)
        self.assertNotIn("2"*64, unit)
        self.assertNotIn("/bin/sh", unit)
        self.assertIn("ET_NETWORK_SECRET=" + "2"*64, env)
        for arg in ("--no-tun", "--secure-mode true", "--private-mode false",
                    "--relay-network-whitelist room-" + "3"*32, "--relay-all-peer-rpc false",
                    "--peers tcp://10.1.0.3:30442", "--rpc-portal 127.0.0.1:21112"):
            self.assertIn(arg, env)

    def test_wizard_default_flow_and_custom_ports(self):
        a = node.options([])
        with patch("builtins.input", side_effect=["", "", ""]):
            node.wizard(a)
        self.assertEqual(a.profile, node.DEFAULT_PROFILE)
        custom = node.configured(node.parse(raw()), node.options(["--port", "32001", "--rpc-port", "32002"]))
        self.assertEqual(custom.local["listen"], "0.0.0.0:32001")
        self.assertEqual(custom.local["endpoint"], self.plan.local["endpoint"])
        self.assertEqual(custom.local["rpc_port"], 32002)
        node.check_ports(self.plan, self.plan)
        self.collision.assert_not_called()
        node.check_ports(custom, self.plan)
        self.assertEqual(len(self.collision.call_args.args[0].sockets), 3)

    def test_argument_validation(self):
        for args in (["--apply"], ["--port", "22"], ["--rpc-port", "66000"],
                     ["--claim", "https://host", "--offline"], ["--code-file", "x"],
                     ["--update", "--rollback"], ["--status", "--apply"],
                     ["--profile", "x", "--claim", "https://host"]):
            with self.subTest(args=args), self.assertRaises(Problem):
                node.options(args)
        fallback = node.configured(node.parse(raw(port=21112)), self.args)
        self.assertEqual(fallback.local["rpc_port"], 21111)
        with self.assertRaises(Problem):
            node.configured(node.parse(raw()), node.options(["--port", "21112", "--rpc-port", "21112"]))
        self.assertNotIn("4"*64, self.log.getvalue())

    def test_malformed_or_documentation_profiles_rejected(self):
        for payload in (raw(endpoint="192.0.2.1:35000"), raw(endpoint="10.1.0.3:30442"),
                        raw().replace(b"west", b"west;id"), raw().replace(b"3"*32, b"*"),
                        b'{"role":"relay",' + raw()[1:], b"x" * (1024*1024 + 1)):
            with self.assertRaises(Problem):
                node.parse(payload)
        f = self.root / "unsafe.json"
        f.write_bytes(raw())
        f.chmod(0o644)
        with self.assertRaises(Problem):
            node.private_file(f)
        info = SimpleNamespace(st_mode=stat.S_IFREG | 0o600, st_uid=0, st_nlink=1, st_size=len(raw()))
        with patch.object(node.os, "fstat", return_value=info):
            self.assertEqual(node.private_file(f), raw())
            info.st_nlink = 2
            with self.assertRaises(Problem):
                node.private_file(f)

    def test_claim_uses_validated_https_only_and_not_url_credentials(self):
        key = "4" * 64
        for origin in ("http://host", "https://user@host", "https://host:0", "https://host?key",
                       "https://host/a", "https://host#frag", "https://127.0.0.1:99999"):
            with self.assertRaises(Problem):
                node.claim(origin, key)
        self.http.assert_not_called()
        reply = self.http.return_value.getresponse.return_value
        reply.status = 200
        reply.headers.get_content_type.return_value = "application/json"
        reply.read.return_value = raw()
        plan = node.claim("https://room.example.org:39000", key)
        self.assertEqual(plan.local["id"], "west")
        self.assertEqual(self.http.call_args.args, ("room.example.org", 39000))
        self.assertEqual(self.http.call_args.kwargs["context"].minimum_version, ssl.TLSVersion.TLSv1_2)
        request = self.http.return_value.request.call_args
        self.assertEqual(request.args, ("POST", "/api/relay/claim"))
        self.assertEqual(json.loads(request.kwargs["body"]), {"code":key})
        self.http.return_value.close.assert_called_once()
        for status in (302, 403, 429, 503):
            reply.status = status
            with self.assertRaises(Problem):
                node.claim("https://room.example.org", key)
        self.assertNotIn(key, self.log.getvalue())

    def test_ip_claim_requires_full_out_of_band_pin(self):
        origin = "https://192.0.2.8:34567"
        pin = "ab" * 32
        args = node.options(["--claim", origin, "--fingerprint", ":".join(["AB"] * 32)])
        self.assertEqual(args.fingerprint, pin)
        for argv in (["--fingerprint", pin], ["--claim", origin, "--fingerprint", pin[:63]],
                     ["--claim", "https://host", "--fingerprint", pin]):
            with self.assertRaises(Problem):
                node.options(argv)
        self.mock(node, "check_fresh")
        self.mock(node, "verified_files")
        with patch("builtins.input", side_effect=["2", origin, pin, "", ""]):
            self.execute(node.options([]), interactive=True)
        self.http.assert_not_called()
        self.getpass.assert_not_called()

    def test_ip_claim_pins_the_actual_socket_before_sending_code(self):
        origin = "https://192.0.2.8:34567"
        leaf = b"test leaf"
        expected = node.sha256(leaf).hexdigest()
        code = "7" * 64
        for a, b in ((b"wrong", leaf), (leaf, b"swapped"), (leaf, leaf)):
            probe, conn = Mock(), Mock()
            self.http.side_effect = [probe, conn]
            probe.sock.getpeercert.return_value = a
            conn.sock.getpeercert.return_value = b
            with patch.object(ssl, "SSLContext") as factory:
                if a != leaf or b != leaf:
                    with self.assertRaisesRegex(Problem, "certificate_fingerprint_mismatch"):
                        node.claim(origin, code, expected)
                    conn.request.assert_not_called()
                else:
                    reply = conn.getresponse.return_value
                    reply.status = 200
                    reply.headers.get_content_type.return_value = "application/json"
                    reply.read.return_value = raw()
                    node.claim(origin, code, expected)
                    factory.return_value.load_verify_locations.assert_called_once_with(cadata=leaf)
                    self.assertFalse(conn.auto_open)
                    conn.request.assert_called_once()
            probe.request.assert_not_called()
        self.assertNotIn(code, self.log.getvalue())

    def test_preview_and_cancel_do_not_consume_code(self):
        self.mock(node, "check_fresh")
        self.mock(node, "verified_files")
        args = node.options(["--claim", "https://room.example.org"])
        self.execute(args)
        with patch("builtins.input", side_effect=["2", "https://room.example.org", "", ""]):
            self.execute(node.options([]), interactive=True)
        self.getpass.assert_not_called()
        self.http.assert_not_called()
        self.system.assert_not_called()
        self.assertIn("check_only", self.log.getvalue())
        self.assertIn("cancelled", self.log.getvalue())

    def test_failed_claim_install_preserves_recovery_copy_without_printing_it(self):
        self.mock(node, "check_fresh")
        self.mock(node, "verified_files")
        self.mock(node, "claim", return_value=self.plan)
        self.getpass.return_value = "4" * 64
        self.mock(node, "install", side_effect=Problem("occupied"))
        copy = self.mock(node.ctl, "save")
        with self.assertRaisesRegex(Problem, "occupied"):
            self.execute(node.options(["--claim", "https://room.example.org", "--apply"]))
        path, conf = copy.call_args.args
        self.assertEqual(path.parent, Path("/root"))
        self.assertEqual(conf["backbone"]["secret"], "2"*64)
        self.assertIn(path.name, self.log.getvalue())
        for value in ("2"*64, "4"*64, "3"*32):
            self.assertNotIn(value, self.log.getvalue())

    def test_idempotent_rerun_and_existing_node_not_replaced_by_claim(self):
        node.ETC.mkdir()
        node.ACTIVE.touch()
        self.mock(node, "installed", return_value=(self.root / "gen", self.plan))
        self.mock(node, "private_file", return_value=raw())
        health = self.mock(node, "health")
        self.execute(self.args)
        health.assert_called_once()
        self.assertIn("already_installed_no_changes", self.log.getvalue())
        with self.assertRaisesRegex(Problem, "use_update"):
            self.execute(node.options(["--claim", "https://room.example.org", "--apply"]))
        self.http.assert_not_called()
        self.acquire.assert_not_called()
        self.system.assert_not_called()

    def test_first_start_failure_disables_only_new_unit(self):
        self.mock(node, "check_fresh")
        self.mock(node, "verified_files")
        self.mock(node.ctl, "write", side_effect=lambda p, d, m: p.write_bytes(d if isinstance(d, bytes) else d.encode()))
        self.mock(node, "generation", return_value=self.root / "fake")
        self.mock(node, "discard")
        self.mock(node, "installed", return_value=(self.root / "fake", self.plan))
        self.mock(node, "wait_ready", side_effect=Problem("timeout"))
        self.mock(node, "ACTIVE")
        for name in node.BINARIES:
            (self.root / name).write_bytes(b"fixture")
        with self.assertRaisesRegex(Problem, "timeout"):
            node.install(self.plan, self.root)
        self.assertFalse(node.UNIT.exists())
        self.assertFalse(node.OPT.exists())
        self.assertFalse(node.ETC.exists())
        self.system.assert_any_call("disable", "--now", "et-orbit-node.service")
        self.assertFalse(any("easytier.service" in c.args for c in self.system.call_args_list))

    def test_failed_update_restores_previous_and_checks_health(self):
        previous = self.root / "old"
        target = self.root / "new"
        self.mock(node, "installed", return_value=(previous, self.plan))
        self.mock(node, "generation", return_value=target)
        active = self.mock(node, "ACTIVE")
        active.readlink.return_value = target
        swap = self.mock(node.ctl, "swap")
        discard = self.mock(node, "discard")
        wait = self.mock(node, "wait_ready", side_effect=[Problem("timeout"), None])
        changed = node.configured(node.parse(raw(port=21011)), self.args)
        with self.assertRaisesRegex(Problem, "failed_rolled_back"):
            node.change(changed, previous, self.plan, None)
        self.assertEqual([c.args[1] for c in swap.call_args_list], [target, previous])
        self.assertEqual(wait.call_args.args, (self.plan,))
        discard.assert_called_once_with(target)
        self.assertEqual(self.system.call_count, 2)
        self.system.assert_called_with("restart", "et-orbit-node.service")


if __name__ == "__main__":
    unittest.main()
