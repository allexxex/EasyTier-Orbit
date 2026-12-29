"""Non-invasive checks for the two-port wizard and pinned download path."""
from contextlib import ExitStack, redirect_stdout
from hashlib import sha256
from io import BytesIO, StringIO
import tempfile
from pathlib import Path
import sys
from unittest import TestCase
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import orbitctl as ctl
import quick
import upstream
from layout import Plan, Problem


class Quick(TestCase):
    def setUp(self):
        stack = self.stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(redirect_stdout(StringIO()))
        self.bind = stack.enter_context(patch.object(quick, "available", return_value=True))
        self.p = quick.plan(11211, 22020)

    def test_reports_current_leaf_only_for_ip_setup(self):
        with tempfile.TemporaryDirectory() as name, redirect_stdout(StringIO()) as output:
            root = Path(name)
            (root / "rooms").mkdir()
            self.stack.enter_context(patch.object(ctl, "ETC", root))
            self.stack.enter_context(patch.object(ctl, "DATA", root))
            (root / "cert.pem").write_text(quick.ssl.DER_cert_to_PEM_cert(b"bootstrap"))
            quick.ready(self.p)
            self.assertIn(sha256(b"bootstrap").hexdigest(), output.getvalue())
            self.assertIn("IP:", output.getvalue())
            output.seek(0)
            output.truncate()
            (root / "rooms/gateway.pem").write_text(
                quick.ssl.DER_cert_to_PEM_cert(b"leaf") +
                quick.ssl.DER_cert_to_PEM_cert(b"issuer") + "PRIVATE TEST DATA")
            quick.ready(self.p)
            self.assertIn(sha256(b"leaf").hexdigest(), output.getvalue())
            self.assertNotIn("PRIVATE TEST DATA", output.getvalue())
            self.assertNotIn(sha256(b"bootstrap").hexdigest(), output.getvalue())

    def test_no_placeholder_origin_or_implicit_relay(self):
        p = self.p
        mesh = ctl.random_mesh(p)
        cfg = p.environments(mesh, {"web":"test","hook":"test","admin":"test"})
        self.assertFalse(p.local)
        self.assertNotIn("relay", cfg)
        self.assertNotIn("ROOMS_CONFIG_SERVER", cfg["rooms"])
        self.assertNotIn("ROOMS_PEERS", cfg["rooms"])
        self.assertEqual(cfg["rooms"]["ROOMS_QUICK"], "true")
        self.assertEqual(cfg["edge"]["ORBIT_ADMIN_LISTEN"], "0.0.0.0:11211")
        self.assertEqual(cfg["edge"]["ORBIT_DEVICE_LISTEN"], "0.0.0.0:22020")
        self.assertEqual(cfg["edge"]["ORBIT_TLS_OVERRIDE"], "/var/lib/et-orbit/rooms/gateway.pem")
        units = ctl.unit_files(p, mesh)
        self.assertNotIn("et-orbit-relay.service", units)
        self.assertIn("LoadCredential=mesh.json:", units["et-orbit-rooms.service"])
        self.assertIn("LoadCredential=bootstrap.crt:", units["et-orbit-rooms.service"])
        self.assertFalse(any(mesh["secret"] in s for s in units.values()))

    def test_conflicts_and_old_plan_guards(self):
        for args in ((0,20000), (2000,2000), (1023,1234), (1024,65536)):
            with self.assertRaises(Problem):
                quick.plan(*args)
        p = quick.plan(17980, 11212)
        self.assertEqual(len({x[2] for x in p.sockets}),6)
        for changes in ({"quick_setup":False}, {"quick_setup":1}, {"device_url":"https://localhost"},
                        {"relays":[{}]}, {"local_relay":"main"}):
            with self.assertRaises(Problem):
                Plan(self.p.conf | changes)
        with self.assertRaises(Problem):
            quick.options(["--status","--device-port","21020"])

    def test_confirmation_and_port_suggestion(self):
        self.bind.side_effect = lambda n:n not in (11211,22020)
        ask = self.stack.enter_context(patch("builtins.input",side_effect=["","",""]))
        self.stack.enter_context(patch("os.path.lexists",return_value=False))
        self.stack.enter_context(patch("shutil.which",return_value="/usr/bin/unshare"))
        check = self.stack.enter_context(patch.object(ctl,"check_site"))
        self.stack.enter_context(patch.object(ctl,"cmd")).return_value.returncode=0
        install = self.stack.enter_context(patch.object(ctl,"install"))
        acquire = self.stack.enter_context(patch.object(upstream,"acquire"))
        quick.setup(quick.options([]),(None,None))
        self.assertEqual(ask.call_count,3)
        self.assertEqual(check.call_args.args[0].conf["admin_listen"],"0.0.0.0:18080")
        self.assertEqual(check.call_args.args[0].conf["device_listen"],"0.0.0.0:18081")
        install.assert_not_called()
        acquire.assert_not_called()

    def test_explicit_check_without_credentials(self):
        self.stack.enter_context(patch("os.path.lexists",return_value=False))
        self.stack.enter_context(patch("shutil.which",return_value="/usr/bin/unshare"))
        self.stack.enter_context(patch.object(ctl,"check_site"))
        self.stack.enter_context(patch.object(ctl,"cmd")).return_value.returncode=0
        self.stack.enter_context(patch.object(ctl,"inputs"))
        acq=self.stack.enter_context(patch.object(upstream,"acquire"))
        init=self.stack.enter_context(patch.object(quick,"bootstrap"))
        quick.setup(quick.options(["--admin-port","29110","--device-port","29111","--offline"]),(None,None))
        self.assertEqual(acq.call_args.kwargs, {"offline":True})
        init.assert_not_called()

    def test_bootstrap_erasure_does_not_strip_legacy_credentials(self):
        for quick_setup in (True,False):
            with tempfile.TemporaryDirectory() as folder, patch.object(ctl,"ETC",Path(folder)), \
                    patch.object(ctl, "write", side_effect=lambda p,data:p.write_text(data)):
                f = ctl.ETC / "rooms.env"
                f.write_text(("ROOMS_QUICK=true\n" if quick_setup else "") +
                             "ROOMS_ADMIN_PASSWORD=temporary\nROOMS_INITIAL_REGISTRATION_PASSWORD=temporary\n")
                ctl.finalize_bootstrap()
                result=f.read_text()
                self.assertEqual("ROOMS_ADMIN_PASSWORD=" in result, not quick_setup)
                self.assertNotIn("REGISTRATION_PASSWORD=",result)
                self.assertIn("ROOMS_REQUIRE_INITIALIZED=true",result)
                ctl.finalize_bootstrap()
                self.assertEqual(f.read_text(),result)


class Downloads(TestCase):
    def test_offline_never_opens_remote_or_falls_back_on_explicit_bad_file(self):
        with patch('os.path.lexists',return_value=False),patch.object(upstream,"download") as dl:
            with self.assertRaisesRegex(Problem,"missing_upstream"):
                upstream.acquire(None,None,None,offline=True)
            with patch.object(upstream,"resolve",side_effect=Problem("bad")):
                with self.assertRaisesRegex(Problem,"bad"):
                    upstream.acquire(Path("bad.zip"),None,None)
            dl.assert_not_called()

    def test_bad_or_incomplete_bytes_cannot_be_used(self):
        data = b"expected fixture"
        with patch.object(upstream,"ZIP_SIZE",len(data)),patch.object(upstream,"ZIP_SHA256",sha256(data).hexdigest()), \
                patch.object(upstream,"build_opener") as client,patch.object(upstream.ssl,"create_default_context"):
            for raw in (data[:-1], data+b"!", b"X"*len(data), data):
                response = BytesIO(raw)
                response.status = 200
                client.return_value.open.return_value = response
                if raw==data:
                    self.assertEqual(upstream.download("https://example.invalid/fixture"),data)
                else:
                    with self.assertRaises(Problem):
                        upstream.download("https://example.invalid/fixture")

    def test_mirror_then_github_without_credentials(self):
        with patch('os.path.lexists',return_value=False), \
                patch.object(upstream,"download",side_effect=[OSError(),Problem("bad")]) as dl:
            with self.assertRaisesRegex(Problem,"upstream_download_failed"):
                upstream.acquire(None,None,None)
            self.assertEqual([call.args[0] for call in dl.call_args_list],
                             [url+upstream.ZIP_NAME for url in upstream.SOURCES])
        with self.assertRaises(Problem):
            upstream.TLSOnly().redirect_request(None,None,302,None,None,"http://example.invalid/")
