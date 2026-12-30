"""Signed update tests: offline fixtures, no host services or network."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import hub_update as u
import orbitctl as ctl
from layout import Problem

class SignedUpdates(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.openssl=shutil.which("openssl")
        cls.temp=tempfile.TemporaryDirectory()
        cls.root=Path(cls.temp.name)
        cls.private=cls.root/"private.pem"
        if cls.openssl:
            subprocess.run(["openssl","genpkey","-algorithm","ED25519","-out",str(cls.private)],check=True,capture_output=True)
            public=subprocess.check_output(["openssl","pkey","-in",str(cls.private),"-pubout","-outform","DER"])
            cls.key=public[-32:].hex()
        else:
            try:
                from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
                from cryptography.hazmat.primitives import serialization
            except ImportError:
                raise unittest.SkipTest("OpenSSL or Python Ed25519 verifier unavailable")
            cls.test_key=Ed25519PrivateKey.generate()
            cls.key=cls.test_key.public_key().public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw).hex()

    def setUp(self):
        if not self.openssl:
            # Windows without openssl.exe: verify the exact DER key, payload
            # and signature passed to the production command using real Ed25519.
            from cryptography.hazmat.primitives.serialization import load_der_public_key
            def verify(args,**kwargs):
                self.assertEqual(args[:5],["openssl","pkeyutl","-verify","-pubin","-keyform"])
                def file(flag):return Path(args[args.index(flag)+1]).read_bytes()
                try:
                    load_der_public_key(file("-inkey")).verify(file("-sigfile"),file("-in"))
                    return subprocess.CompletedProcess(args,0)
                except Exception:
                    return subprocess.CompletedProcess(args,1)
            mock=patch.object(u.subprocess,"run",side_effect=verify)
            mock.start();self.addCleanup(mock.stop)

    @classmethod
    def tearDownClass(cls): cls.temp.cleanup()

    def signed(self,payload):
        raw=json.dumps(payload,separators=(",",":")).encode()
        source=self.root/"payload"
        source.write_bytes(raw)
        sig=subprocess.check_output(["openssl","pkeyutl","-sign","-inkey",str(self.private),"-rawin","-in",str(source)]) if self.openssl else self.test_key.sign(raw)
        return json.dumps({"payload":raw.decode(),"signature":sig.hex()}).encode()

    def manifest(self,data=b"fake archive"):
        return {"product":u.PRODUCT,"version":"0.11.6","channel":"preview",
                "archive":u.archive_name("0.11.6"),"bytes":len(data),"sha256":sha256(data).hexdigest(),
                "db_schema":3,"deployment_format":2}

    def test_signature_and_compatibility(self):
        m=self.manifest()
        good=self.signed(m)
        self.assertEqual(u.verify_manifest(good,"0.11.6","preview",self.key),m)
        with self.assertRaises(Problem):u.verify_manifest(good,"0.11.7","preview",self.key)
        with self.assertRaises(Problem):u.verify_manifest(good,"0.11.6","stable",self.key)
        with self.assertRaises(Problem):u.verify_manifest(good,"0.11.6","preview","a"*64)
        obj=json.loads(good); obj["payload"]=obj["payload"].replace("fake","other").replace("0.11.6","0.11.7")
        with self.assertRaises(Problem):u.verify_manifest(json.dumps(obj).encode(),"0.11.7","preview",self.key)
        for bad in (m|{"db_schema":4},m|{"archive":"../pwn"},m|{"bytes":False},m|{"deployment_format":1},m|{"sha256":"0"*63}):
            with self.assertRaises(Problem):u.verify_manifest(self.signed(bad),"0.11.6","preview",self.key)

    def test_catalog_and_channel(self):
        def release(v,preview=False):
            names=[u.MANIFEST_NAME,u.archive_name(v)]
            return {"tag_name":"v"+v,"draft":False,"prerelease":preview,
                    "assets":[{"name":n,"state":"uploaded","browser_download_url":u.BASE+"v"+v+"/"+n} for n in names]}
        rows=[release("0.11.4"),release("0.11.6"),release("0.11.10",True)]
        source=json.dumps(rows).encode()
        self.assertEqual(u.choose_release(source,"0.11.5","stable"),("0.11.6","stable"))
        self.assertEqual(u.choose_release(source,"0.11.5","preview"),("0.11.10","preview"))
        self.assertIsNone(u.choose_release(source,"0.11.10","preview"))
        rows[-1]["assets"][0]["browser_download_url"]="https://example.com/evil"
        with self.assertRaises(Problem):u.choose_release(json.dumps(rows).encode(),"0.11.5","preview")
        with self.assertRaises(Problem):u.download("https://example.com/evil",100)

    def tar(self,extra=None):
        mem=BytesIO()
        prefix="et-orbit-0.11.6-linux-amd64/"
        with tarfile.open(fileobj=mem,mode="w:gz") as archive:
            for name in sorted(u.ALLOWED|{"MANIFEST"}):
                value=b"0.11.6\n" if name=="VERSION" else b"fixture"
                entry=tarfile.TarInfo(prefix+name);entry.size=len(value)
                archive.addfile(entry,BytesIO(value))
            if extra is not None:
                entry=tarfile.TarInfo(extra);entry.size=1
                archive.addfile(entry,BytesIO(b"x"))
        return mem.getvalue()

    def test_archive_rejects_tampering_and_traversal(self):
        data=self.tar()
        with tempfile.TemporaryDirectory() as tmp:
            u.extract(data,self.manifest(data),Path(tmp))
            self.assertEqual((Path(tmp)/"VERSION").read_text(),"0.11.6\n")
        for extra in ("../escape","et-orbit-0.11.6-linux-amd64/../escape","et-orbit-0.11.6-linux-amd64/VERSION"):
            bad=self.tar(extra)
            with tempfile.TemporaryDirectory() as tmp,self.assertRaises(Problem):
                u.extract(bad,self.manifest(bad),Path(tmp))
        with tempfile.TemporaryDirectory() as tmp,self.assertRaises(Problem):
            u.extract(data+b"x",self.manifest(data),Path(tmp))

    def test_same_schema_failed_upgrade_keeps_old_release(self):
        # Simulate the transaction boundary without touching systemd/files.
        current=Path("old")
        selected=Path("new")
        from types import SimpleNamespace
        plan=SimpleNamespace(hub=False,quick=False)
        with patch.object(ctl,"verify_site",return_value=current),patch.object(ctl,"database_schema",return_value=3), \
             patch.object(ctl,"probe"),patch.object(ctl,"stop"),patch.object(ctl,"backup"),patch.object(ctl,"swap") as swap, \
             patch.object(ctl,"start",side_effect=[Problem("unhealthy"),None]):
            with self.assertRaisesRegex(Problem,"unhealthy"):
                ctl.change(plan,"upgrade",selected)
            self.assertEqual(swap.call_args_list[0].args,(ctl.LINK,selected))
            self.assertEqual(swap.call_args_list[1].args,(ctl.LINK,current))

    def test_panel_protocol_exact_enums_and_rejects_extra_fields(self):
        for op,expected in (("check","update-check"),("apply","update-now"),("enable","update-enable"),("disable","update-disable")):
            self.assertEqual(u.panel_command(json.dumps({"action":op,"channel":"preview"}).encode()),(expected,"preview"))
        for data in (b'{"action":"shell","channel":"stable"}',
                     b'{"action":"apply","channel":"stable","command":"other"}',
                     b'{"action":"apply","channel":"https://elsewhere"}',
                     b'{"action":"apply","channel":"stable","url":"x"}',
                     b'{"action":"apply","action":"check","channel":"stable"}',
                     b'{"action":"apply","channel":"stable"}{}',
                     b'x'*513):
            with self.assertRaises(Problem):u.panel_command(data)

    def test_panel_socket_read_requires_one_bounded_request(self):
        import socket
        a,b=socket.socketpair()
        with a,b:
            a.sendall(b'{"action":"check","channel":"stable"}')
            a.shutdown(socket.SHUT_WR)
            self.assertEqual(u.receive_panel(b),("update-check","stable"))
        a,b=socket.socketpair()
        with a,b:
            a.sendall(b"x"*513);a.shutdown(socket.SHUT_WR)
            with self.assertRaises(Problem):u.receive_panel(b)

    def test_no_generic_root_command_and_fixed_socket(self):
        self.assertIn("ListenStream=/run/et-orbit-update-panel.sock",u.PANEL_SOCKET_TEXT)
        self.assertIn("SocketUser=root",u.PANEL_SOCKET_TEXT)
        self.assertIn("SocketGroup=et-orbit",u.PANEL_SOCKET_TEXT)
        self.assertIn("SocketMode=0660",u.PANEL_SOCKET_TEXT)
        self.assertIn("MaxConnections=1",u.PANEL_SOCKET_TEXT)
        self.assertIn("ExecStart=/usr/bin/python3 -IB /opt/et-orbit/current/orbitctl.py update-panel --apply",u.PANEL_SERVICE_TEXT)
        self.assertNotIn("PartOf=et-orbit.target",u.PANEL_SERVICE_TEXT)
        self.assertNotIn("sh -c",u.PANEL_SERVICE_TEXT)

    def test_template_preflight_uses_concrete_instance_without_starting(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as tmp,patch.object(ctl,"UNITS",Path(tmp)), \
                patch.object(ctl,"system",return_value=SimpleNamespace(stdout="not-found")) as system,patch.object(ctl,"write") as write:
            u.panel_units(install=True)
            calls=[c.args for c in system.call_args_list]
            self.assertEqual(calls,[("show",u.PANEL_SOCKET,"-p","LoadState","--value"),("show","et-orbit-update-panel@orbit-preflight.service","-p","LoadState","--value")])
            self.assertEqual(write.call_count,2)

    def test_unsigned_or_network_failure_never_stages_or_stops(self):
        with tempfile.TemporaryDirectory() as temp:
            current=Path(temp); (current/"VERSION").write_text("0.11.5\n")
            class Plan: hub=True; quick=True
            policy={"enabled":True,"channel":"preview"}
            with patch.object(u,"policy",return_value=policy),patch.object(u,"download",side_effect=Problem("update_network_unavailable")), \
                 patch.object(u,"publish_status"),patch.object(ctl,"verify_site",return_value=current), \
                 patch.object(ctl,"stage") as stage,patch.object(ctl,"change") as change:
                with self.assertRaises(Problem):u.execute(Plan(),current,"update-tick")
                stage.assert_not_called();change.assert_not_called()

    def test_exclusive_database_checked_only_after_stop_and_restarted_on_mismatch(self):
        from types import SimpleNamespace
        plan=SimpleNamespace(hub=True,quick=True)
        events=[]
        with patch.object(ctl,"verify_site",return_value=Path("old")),patch.object(ctl,"probe"), \
             patch.object(ctl,"database_schema",side_effect=lambda _:events.append("schema") or 4), \
             patch.object(ctl,"stop",side_effect=lambda _:events.append("stop")), \
             patch.object(ctl,"start",side_effect=lambda _:events.append("start")), \
             patch.object(ctl,"backup") as backup,patch.object(ctl,"swap") as swap:
            with self.assertRaisesRegex(Problem,"manual_schema"):
                ctl.change(plan,"upgrade",Path("new"),expected_schema=3)
        self.assertEqual(events,["stop","schema","start"])
        backup.assert_not_called()
        swap.assert_not_called()
