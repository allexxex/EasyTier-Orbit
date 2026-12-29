"""Pure wizard, deployment-boundary and self-extractor checks."""
from contextlib import ExitStack, redirect_stdout
from io import BytesIO, StringIO
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import hub
import onefile
import orbitctl as ctl
from layout import Problem
from promote import LOCAL


def plan(*args):
    return hub.plan_for(hub.options(list(args)))


PUBLIC = ["--device-url", "https://orbit.internal:31443", "--cert", "/root/chain.pem",
          "--key", "/root/key.pem"]


class HubTests(unittest.TestCase):
    def test_no_public_listener_in_local_mode(self):
        p = plan("--local")
        self.assertEqual(p.conf, LOCAL)
        self.assertTrue(all(ip == "127.0.0.1" for _, ip, _, _ in p.sockets))
        self.assertEqual(hub.certificates(p, hub.options(["--local"])), (None, None))

    def test_remote_only_hub_generates_separate_relay_profiles(self):
        args = PUBLIC + ["--external-relay", "10.1.1.1:32010", "--external-relay", "10.1.1.1:32011"]
        p = plan(*args)
        self.assertIsNone(p.local)
        self.assertNotIn("et-orbit-relay.service", ctl.unit_names(p))
        self.assertEqual([n for n,ip,_,_ in p.sockets if ip=="0.0.0.0"], ["device_listen"])
        mesh = ctl.random_mesh(p)
        profiles = p.remote_configs(mesh)
        self.assertEqual(len(profiles), 2)
        for profile in profiles.values():
            relay = hub.Plan(profile)
            self.assertFalse(relay.hub)
            self.assertEqual(relay.conf["backbone"], mesh)
            self.assertEqual(set(profile), {"role","relays","backbone","local_relay"})

    def test_same_host_game_relay_and_protected_admin(self):
        p = plan(*PUBLIC,"--relay-endpoint","10.1.1.1:32010")
        self.assertEqual(p.local["listen"], "0.0.0.0:21010")
        self.assertEqual(p.conf["device_listen"], "0.0.0.0:18443")
        self.assertNotIn("admin_listen", p.conf)
        self.assertNotIn(11010, [port for _,_,port,_ in p.sockets])
        self.assertNotIn(11211, [port for _,_,port,_ in p.sockets])
        mesh = ctl.random_mesh(p)
        cmd = p.relay_args(mesh)
        self.assertNotIn(mesh["secret"], cmd)
        self.assertEqual(cmd[cmd.index("--relay-network-whitelist")+1:],mesh["networks"])
        self.assertEqual(len(mesh["networks"]),32)

    def test_malformed_or_conflicting_deployments_are_blocked(self):
        for args in [
            ["--local","--publish"], ["--local","--cert","x"], ["--local","--external-relay","x"],
            ["--server2","--relay-profile","x"], PUBLIC, PUBLIC+["--relay-endpoint","127.0.0.1:21010"],
            PUBLIC+["--relay-endpoint","0.0.0.0:21010"],
            PUBLIC+["--external-relay","10.1.1.1:1"]*2,
            PUBLIC+["--relay-endpoint","10.1.1.1:21010;bad"],
            ["--device-url","https://10.1.1.1:31443",*PUBLIC[2:],"--relay-endpoint","10.1.1.1:31443"],
            ["--device-url","http://orbit.internal",*PUBLIC[2:],"--relay-endpoint","10.1.1.1:31010"],
            ["--device-url","https://orbit.internal/path",*PUBLIC[2:],"--relay-endpoint","10.1.1.1:31010"],
        ]:
            with self.subTest(args=args), self.assertRaises(Problem):
                plan(*args)

    def test_target_check_requires_both_original_executables(self):
        active = {"ActiveState":"active", "MainPID":"723"}
        for pair in [(None,active),(active,None),(active,active | {"ActiveState":"failed"})]:
            with patch.object(Path,"samefile",return_value=True),self.assertRaises(Problem):
                hub.guard_server2(pair)
        with patch.object(Path,"samefile",side_effect=[True,False]),self.assertRaises(Problem):
            hub.guard_server2((active,active))

    def test_interactive_wizard_only_plans_before_confirmation(self):
        for choice,expected in [
            (["1"],["--local"]),
            (["2","https://orbit.internal:31443","10.1.1.1:32010","",""],
             [*PUBLIC[:2],"--cert","/root/fullchain.pem","--key","/root/privkey.pem",
              "--external-relay","10.1.1.1:32010"]),
            (["3","https://orbit.internal:31443","10.1.1.1:32010","","/root/chain.pem","/root/key.pem"],
             [*PUBLIC,"--relay-endpoint","10.1.1.1:32010"])
        ]:
            a=hub.options([])
            with patch("builtins.input",side_effect=choice),redirect_stdout(StringIO()):
                hub.wizard(a,False)
            self.assertEqual(hub.plan_for(a).conf,plan(*expected).conf)
            self.assertFalse(a.apply)

    def test_cancel_and_read_only_checks_never_generate_secrets(self):
        with ExitStack() as context:
            for f in ("host","Lock","old","inputs","check_site"):
                context.enter_context(patch.object(ctl,f))
            context.enter_context(patch("os.umask"))
            context.enter_context(patch.object(hub.upstream,"resolve"))
            context.enter_context(patch("os.path.lexists",return_value=False))
            context.enter_context(patch("shutil.which",return_value="/usr/bin/unshare"))
            run=context.enter_context(patch.object(ctl,"cmd"))
            run.return_value.returncode=0
            install=context.enter_context(patch.object(ctl,"install"))
            context.enter_context(patch("builtins.input",side_effect=["1",""]))
            context.enter_context(redirect_stdout(StringIO()))
            hub.execute(hub.options([]),True)
            hub.execute(hub.options(["--local"]),False)
            install.assert_not_called()
            self.assertTrue(all(c.args[0]=="unshare" for c in run.call_args_list))


class BundleTests(unittest.TestCase):
    def test_actual_unpack_order_and_corruption(self):
        raw=BytesIO()
        files=["hub.py","VERSION","MANIFEST"]
        with tarfile.open(fileobj=raw,mode="w:gz") as archive:
            for name in files:
                item=tarfile.TarInfo("orbit/"+name)
                item.size=len(name)
                archive.addfile(item,BytesIO(name.encode()))
        runner=onefile.make_installer(raw.getvalue(),"orbit",files)
        with self.assertRaises(ValueError):
            onefile.make_installer(raw.getvalue(),"orbit",sorted(files))
        src=runner[len(onefile.SHELL):].split(b"\nORBIT_BOOTSTRAP\n",1)[0]
        ns={"__name__":"test"}
        exec(src,ns)
        with tempfile.TemporaryDirectory() as d:
            target=Path(d)
            tampered=bytearray(runner)
            tampered[-10]=ord("A") if tampered[-10]!=ord("A") else ord("B")
            with self.assertRaises(ValueError):
                ns["unpack"](bytes(tampered),target)
            self.assertFalse(list(target.iterdir()))
            ns["unpack"](runner,target)
            self.assertEqual(sorted(p.name for p in target.iterdir()),sorted(files))
            for name in files:
                self.assertEqual((target/name).read_text(),name)


if __name__=="__main__":
    unittest.main()
