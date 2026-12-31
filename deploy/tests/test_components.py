"""Offline component-update contracts. No host credentials, systemd, or network."""
from contextlib import ExitStack
from hashlib import sha256
from http.client import IncompleteRead
from io import BytesIO
import json
import os
from pathlib import Path
import stat
import sys
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile, ZipInfo

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
import hub_update as hub
import orbitctl as ctl
import test_hub_update as signing
import upstream
from layout import Problem


def encoded(value):
    return json.dumps(value, separators=(",", ":")).encode()


def release(version, *names, preview=False):
    tag = "v" + version
    return dict(tag_name=tag, draft=False, prerelease=preview, assets=[
        dict(name=name, state="uploaded", browser_download_url=hub.BASE + tag + "/" + name)
        for name in names])


def core_zip(machine=b"\x3e\x00", mode=stat.S_IFREG):
    stream = BytesIO()
    with ZipFile(stream, "w") as z:
        for name in ctl.ET:
            entry = ZipInfo(upstream.PREFIX + name)
            entry.create_system = 3
            entry.external_attr = (mode | 0o755) << 16
            z.writestr(entry, b"\x7fELF\x02\x01" + bytes(12) + machine + name.encode())
    return stream.getvalue()


def core_manifest(data):
    return dict(version="2.7.3", archive="easytier-linux-x86_64-v2.7.3.zip",
                bytes=len(data), sha256=sha256(data).hexdigest())


class ComponentDownloads(unittest.TestCase):
    def test_only_supported_stable_linux_x64_and_pinned_baseline(self):
        m = core_manifest(core_zip())
        asset = dict(name=m["archive"], size=m["bytes"], state="uploaded", digest="sha256:"+m["sha256"],
                     browser_download_url=upstream.CORE_BASE+"v2.7.3/"+m["archive"])
        row = dict(tag_name="v2.7.3", draft=False, prerelease=False, assets=[asset])
        with patch.object(hub, "download", return_value=encoded([row])) as download:
            self.assertEqual(upstream.core_candidate("2.7.2"), m)
            download.assert_called_once_with("https://api.github.com/repos/EasyTier/EasyTier/releases?per_page=100",
                                             upstream.CORE_CATALOG_LIMIT)
            self.assertIsNone(upstream.core_candidate("2.7.3"))
            self.assertIsNone(upstream.core_candidate("2.7.10"))
            for bad in (row | {"prerelease": 0}, row | {"draft": None}, row | {"assets": [asset, asset]},
                        row | {"assets": [asset | {"digest": None}]},
                        row | {"assets": [asset | {"browser_download_url": "https://example.invalid/file"}]}):
                download.return_value = encoded([bad])
                with self.assertRaises(Problem):
                    upstream.core_candidate("2.7.2")
            download.return_value = encoded([row | {"tag_name": "v2.8.0"}])
            self.assertIsNone(upstream.core_candidate("2.7.2"))
            baseline = upstream.core_candidate("2.6.4")
            self.assertEqual((baseline["version"], baseline["sha256"]), ("2.7.2", upstream.CORE_PIN))
            download.return_value = encoded([row]).replace(b"2.7.3", b"2.7.2")
            with self.assertRaisesRegex(Problem, "core_baseline_changed"):
                upstream.core_candidate("2.6.4")

    def test_new_protocol_does_not_hide_latest_compatible_stable_patch(self):
        name = "easytier-linux-x86_64-v2.7.10.zip"
        selected = release("2.7.10", name)
        selected["assets"][0].update(size=1024, digest="sha256:"+"a"*64,
                                     browser_download_url=upstream.CORE_BASE+"v2.7.10/"+name)
        rows = [release("2.8.0"), release("2.7.12", preview=True), release("2.7.13") | {"draft": True},
                release("2.7.14-rc1"), release("2.7.1"), selected, release("2.7.9")]
        with patch.object(hub, "download", return_value=encoded(rows)) as download:
            for installed in ("2.6.4", "2.7.2", "2.7.9"):
                self.assertEqual(upstream.core_candidate(installed)["version"], "2.7.10")
            self.assertIsNone(upstream.core_candidate("2.7.10"))
            for bad in (rows + [selected], [release("2.8.0")] * 101, selected, [None]):
                download.return_value = encoded(bad)
                with self.assertRaises(Problem):
                    upstream.core_candidate("2.7.9")

    def test_interrupted_catalog_response_is_a_recoverable_network_failure(self):
        with patch.object(hub.urllib.request, "build_opener") as opener, patch.object(hub.ssl, "create_default_context"):
            opener.return_value.open.side_effect = IncompleteRead(b"partial")
            with self.assertRaisesRegex(Problem, "update_network_unavailable"):
                upstream.core_candidate("2.7.2")

    def test_core_digest_member_type_and_architecture(self):
        data = core_zip()
        manifest = core_manifest(data)
        with patch.object(hub, "download", return_value=data) as download:
            images = upstream.core_download(manifest, ["easytier-core", "easytier-cli"])
            self.assertEqual(set(images), {"easytier-core", "easytier-cli"})
            download.assert_called_once_with(upstream.CORE_BASE+"v2.7.3/"+manifest["archive"], len(data), len(data))
            for invalid in (data[:-1], b"X" + data[1:]):
                download.return_value = invalid
                with self.assertRaisesRegex(Problem, "core_digest_mismatch"):
                    upstream.core_download(manifest, list(ctl.ET))
            for invalid in (core_zip(machine=b"\xb7\x00"), core_zip(mode=stat.S_IFLNK), b"not an archive"):
                download.return_value = invalid
                with self.assertRaises(Problem):
                    upstream.core_download(core_manifest(invalid), list(ctl.ET))

    def test_urls_bound_to_exact_version_and_repository_before_request(self):
        with patch.object(hub.urllib.request, "build_opener") as opener:
            for url in (hub.BASE+"v0.11.9/et-orbit-node-0.11.10-linux-amd64.tar.gz",
                        hub.BASE+"v0.11.9/relay-update.json?other",
                        upstream.CORE_BASE+"v2.7.3/easytier-linux-x86_64-v2.7.4.zip",
                        "https://example.invalid/v0.11.9/relay-update.json"):
                with self.assertRaisesRegex(Problem, "update_untrusted_url"):
                    hub.download(url, 8192)
            opener.assert_not_called()

    def test_signed_relay_manifest_is_bound_to_channel_product_and_contents(self):
        # Reuse the offline ephemeral signing provider, including its Windows
        # OpenSSL substitute. No project key is read.
        fixture = signing.SignedUpdates()
        fixture.setUpClass()
        self.addCleanup(fixture.tearDownClass)
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        data = b"relay bytes"
        m = dict(version="0.11.10", product=upstream.RELAY_PRODUCT, channel="preview",
                 archive="et-orbit-node-0.11.10-linux-amd64.tar.gz", bytes=len(data),
                 sha256=sha256(data).hexdigest())
        catalog = encoded([release("0.11.11", hub.MANIFEST_NAME, hub.archive_name("0.11.11")),
                           release(m["version"], "relay-update.json", m["archive"], preview=True)])
        base = hub.BASE + "v0.11.10/"
        responses = {hub.API: catalog, base+"relay-update.json": fixture.signed(m), base+m["archive"]: data}
        with patch.object(hub, "PUBLIC_KEY", fixture.key), \
             patch.object(hub, "download", side_effect=lambda url, *_: responses[url]):
            self.assertIsNone(upstream.relay_candidate("0.11.8", "stable"))
            self.assertIsNone(upstream.relay_candidate("0.11.10", "preview"))
            selected = upstream.relay_candidate("0.11.8", "preview")
            self.assertEqual(selected, m)
            self.assertEqual(upstream.relay_download(selected), data)
            responses[base+m["archive"]] = b"X"+data[1:]
            with self.assertRaisesRegex(Problem, "relay_digest_mismatch"):
                upstream.relay_download(selected)
            responses[base+"relay-update.json"] = fixture.signed(m).replace(b"preview", b"stable")
            with self.assertRaisesRegex(Problem, "update_signature_invalid"):
                upstream.relay_candidate("0.11.8", "preview")
            for invalid in ({"product":hub.PRODUCT}, {"version":"0.11.9"}, {"channel":"stable"},
                            {"archive":"../relay"}, {"bytes":True}, {"url":"https://example.invalid"}):
                responses[base+"relay-update.json"] = fixture.signed(m | invalid)
                with self.assertRaisesRegex(Problem, "relay_invalid_manifest"):
                    upstream.relay_candidate("0.11.8", "preview")


class ScheduledLockTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.fcntl = Mock(LOCK_EX=2, LOCK_NB=4)
        self.system = Mock(O_RDONLY=0, O_DIRECTORY=1)
        self.system.open.return_value = 11
        self.clock = Mock()
        stack.enter_context(patch.dict(sys.modules, {"fcntl": self.fcntl}))
        stack.enter_context(patch.multiple(ctl, os=self.system, time=self.clock))

    def test_timer_can_acquire_after_heartbeat_and_releases_descriptor(self):
        self.clock.monotonic.side_effect = [20, 20.1, 21.1]
        self.fcntl.flock.side_effect = [BlockingIOError(), BlockingIOError(), None]
        lock = ctl.Lock(wait=120)
        self.assertEqual(self.clock.sleep.call_count, 2)
        self.system.close.assert_not_called()
        lock.close()
        self.system.close.assert_called_once_with(11)

    def test_timeout_is_bounded_and_other_callers_never_wait(self):
        self.fcntl.flock.side_effect = BlockingIOError()
        self.clock.monotonic.side_effect = [0, 0, 10, 129.75, 130]
        with self.assertRaisesRegex(Problem, "another_installation_running"):
            ctl.Lock()
        self.clock.sleep.assert_not_called()
        with self.assertRaisesRegex(Problem, "another_installation_running"):
            ctl.Lock(wait=120)
        self.clock.sleep.assert_called_once_with(0.25)
        self.assertEqual(self.system.close.call_count, 2)

    def test_scheduled_worker_never_uses_stale_code_after_wait(self):
        link = Mock()
        link.resolve.side_effect = [ctl.SRC, ctl.SRC / "other-release"]
        self.system.getenv.return_value = "scheduled"
        with patch.object(sys, "argv", ["orbitctl.py", "update-tick", "--apply"]), \
             patch.object(ctl, "LINK", link), patch.object(ctl, "Lock") as lock, \
             patch.object(ctl, "host"), patch.object(ctl, "old") as old, patch.object(hub, "execute") as execute:
            ctl.main()
        lock.assert_called_once_with(wait=120)
        lock.return_value.close.assert_called_once()
        old.assert_not_called()
        execute.assert_not_called()


class HubTransactions(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.current = root/"current"
        self.current.mkdir()
        (root/"releases").mkdir()
        (self.current/"VERSION").write_bytes(b"0.11.8\n")
        (self.current/"MANIFEST").write_bytes(b"fixture")
        (self.current/"orbit-edge").write_bytes(b"old edge")
        (self.current/"easytier-web-embed").write_bytes(b"pinned database server")
        stack.enter_context(patch.dict(ctl.ET, {"easytier-web-embed":ctl.digest(self.current/"easytier-web-embed")}))
        (root/"mesh.json").write_bytes(b"{}")
        self.plan = SimpleNamespace(hub=True, quick=True)
        self.policy = {"enabled":True, "channel":"stable"}
        stack.enter_context(patch.multiple(ctl, OPT=root, ETC=root, DATA=root))
        if os.name == "nt":
            # Windows lacks fchmod. Debian CI also checks the POSIX mode.
            def write(path, content, mode):
                path.write_bytes(content if isinstance(content,bytes) else content.encode())
                path.chmod(mode)
            stack.enter_context(patch.object(ctl, "write", side_effect=write))
        stack.enter_context(patch.object(hub, "policy", return_value=self.policy))
        stack.enter_context(patch.object(ctl, "unit_files", return_value={}))
        stack.enter_context(patch.object(ctl, "database_schema", return_value=hub.SCHEMA))
        stack.enter_context(patch.object(ctl, "verify_site", return_value=self.current))
        stack.enter_context(patch.object(ctl, "inputs", side_effect=lambda source, *_: {
            "orbit-edge":source/"orbit-edge","easytier-web-embed":self.current/"easytier-web-embed"}))
        self.download = stack.enter_context(patch.object(hub, "download", return_value=b"[]"))
        self.candidate = stack.enter_context(patch.object(upstream, "core_candidate", return_value=None))
        self.change = stack.enter_context(patch.object(ctl, "change"))
        self.tls = stack.enter_context(patch.object(ctl, "check_tls", side_effect=self.check_staged_edge))
        self.root = root

    def check_staged_edge(self, plan, cert, key, edge):
        self.change.assert_not_called()
        self.assertEqual(edge.parent.parent, self.root/"releases")
        self.assertTrue(edge.is_file())
        if os.name != "nt":
            self.assertEqual(edge.stat().st_mode & 0o777, 0o755)

    def test_disabled_tick_and_ineligible_deployments_do_not_contact_github(self):
        self.policy["enabled"] = False
        hub.execute(self.plan, self.current, "update-tick")
        for hub_role, quick in [(False, True), (True, False)]:
            with self.assertRaises(Problem):
                hub.execute(SimpleNamespace(hub=hub_role, quick=quick), self.current, "update-now")
        self.download.assert_not_called()
        self.change.assert_not_called()

    def test_core_only_check_then_apply_stages_all_binaries_with_receipt(self):
        data = core_zip()
        self.candidate.return_value = core_manifest(data)
        hub.execute(self.plan, self.current, "update-check")
        self.change.assert_not_called()
        self.tls.assert_not_called()
        state = ctl.read(self.root/hub.STATUS_NAME)
        self.assertEqual((state["result"], state["core_available"]), ("available", "2.7.3"))
        self.download.side_effect = lambda url, *_: b"[]" if url == hub.API else data
        hub.execute(self.plan, self.current, "update-now")
        staged = self.tls.call_args.args[-1].parent
        self.change.assert_called_once_with(self.plan, "upgrade", staged, expected_schema=hub.SCHEMA)
        receipt = ctl.read(staged/ctl.CORE_RECEIPT)
        self.assertEqual(receipt["version"], "2.7.3")
        self.assertEqual((staged/"easytier-web-embed").read_bytes(), b"pinned database server")
        self.assertEqual(receipt["hashes"], {name:ctl.digest(staged/name) for name in ctl.ET})
        self.assertFalse((self.current/ctl.CORE_RECEIPT).exists())
        state = ctl.read(self.root/hub.STATUS_NAME)
        self.assertEqual((state["version"], state["core_version"], state["core_result"]),
                         ("0.11.8", "2.7.3", "updated"))

    def test_failed_core_only_verification_never_stops_running_hub(self):
        self.candidate.return_value = core_manifest(core_zip())
        self.download.side_effect = [b"[]", b"corrupt"]
        with self.assertRaisesRegex(Problem, "core_digest_mismatch"):
            hub.execute(self.plan, self.current, "update-now")
        self.tls.assert_not_called()
        self.change.assert_not_called()
        self.assertEqual(ctl.read(self.root/hub.STATUS_NAME)["core_result"], "failed")

    def test_hub_uses_staged_executable_even_when_core_source_fails(self):
        version = "0.11.9"
        archive = hub.archive_name(version)
        blob = BytesIO()
        with tarfile.open(fileobj=blob, mode="w:gz") as tar:
            for name in sorted(hub.ALLOWED | {"MANIFEST"}):
                item = tarfile.TarInfo(archive[:-7]+"/"+name)
                data = (version+"\n").encode() if name == "VERSION" else b"new edge"
                item.size = len(data)
                item.mode = 0o600
                tar.addfile(item, BytesIO(data))
        raw = blob.getvalue()
        m = dict(archive=archive, version=version, bytes=len(raw), sha256=sha256(raw).hexdigest())
        self.download.side_effect = [encoded([release(version,hub.MANIFEST_NAME,archive)]), b"metadata", raw]
        self.candidate.side_effect = Problem("update_network_unavailable")
        with patch.object(hub,"verify_manifest",return_value=m):
            hub.execute(self.plan,self.current,"update-now")
        staged = self.tls.call_args.args[-1].parent
        self.assertEqual((staged/"orbit-edge").read_bytes(), b"new edge")
        self.change.assert_called_once_with(self.plan, "upgrade", staged, expected_schema=hub.SCHEMA)
        state = ctl.read(self.root/hub.STATUS_NAME)
        self.assertEqual((state["version"],state["core_result"]), (version,"failed"))
