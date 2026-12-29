"""Offline byte fixtures. None of the staged objects are executed."""
from contextlib import ExitStack
from hashlib import sha256
import os
from pathlib import Path
import stat
import sys
import tempfile
from unittest import TestCase, skipUnless
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from layout import ET, Plan, Problem
import upstream


class Sources(TestCase):
    def setUp(self):
        stack = self.stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.work = root / "stage"
        self.work.mkdir(mode=0o700)
        self.source, self.zip = root / "existing", root / upstream.ZIP_NAME
        self.hub = Plan({"role":"hub", "device_url":"https://127.0.0.1:18443",
                         "device_listen":"127.0.0.1:18443","subnet_pool":"10.72.0.0/16",
                         "relays":[{"id":"east","endpoint":"127.0.0.1:21010","listen":"127.0.0.1:21010"}]})
        self.relay = Plan(self.hub.remote_configs({"name":"orbit-"+"a"*32,"secret":"b"*64,
                                                 "networks":["room-"+"c"*32]})["east"])
        self.images = {name: ("fixture-" + name).encode() for name in ET}
        stack.enter_context(patch.object(upstream, "DEFAULT_DIR", self.source))
        stack.enter_context(patch.object(upstream, "DEFAULT_ZIP", self.zip))

    def archive(self, *, tamper=False, symlink=False, omit=False):
        with ZipFile(self.zip, "w") as archive:
            archive.writestr("../outside", b"ignored")
            for name,data in self.images.items():
                if name == "easytier-core" and omit:
                    continue
                member = ZipInfo(upstream.PREFIX + name)
                kind = stat.S_IFLNK if name == "easytier-core" and symlink else stat.S_IFREG
                member.external_attr = (kind | 0o755) << 16
                archive.writestr(member,data + (b"bad" if tamper else b""))
        self.stack.enter_context(patch.object(upstream, "ZIP_SIZE", self.zip.stat().st_size))
        self.stack.enter_context(patch.object(upstream, "ZIP_SHA256", sha256(self.zip.read_bytes()).hexdigest()))
        self.stack.enter_context(patch.object(upstream, "ET", {k:sha256(v).hexdigest() for k,v in self.images.items()}))

    def test_fresh_zip_stages_only_required_verified_members(self):
        self.archive()
        original = self.zip.read_bytes()
        for plan in (self.hub, self.relay):
            result = upstream.resolve(None, self.work, plan)
            self.assertEqual(result.parent, self.work)
            self.assertEqual({p.name for p in result.iterdir()}, set(plan.runtime_files()))
            for name in plan.runtime_files():
                self.assertEqual((result / name).read_bytes(), self.images[name])
        self.assertEqual(original, self.zip.read_bytes())
        self.assertFalse((self.work / "outside").exists())
        self.assertFalse(self.source.exists())

    def test_existing_directory_wins_even_if_incomplete(self):
        self.archive()
        self.source.mkdir()
        for name in self.relay.runtime_files():
            (self.source / name).write_bytes(self.images[name])
        with self.assertRaises(Problem):
            upstream.resolve(None, self.work, self.hub)
        self.assertFalse(list(self.work.iterdir()))
        self.assertEqual(len(list(upstream.resolve(None,self.work,self.relay).iterdir())), 2)
        self.assertEqual(len(list(upstream.resolve(self.zip,self.work,self.hub).iterdir())), 3)
        self.assertEqual(len(list(self.source.iterdir())), 2)

    def test_corrupt_zip_and_wrong_inputs_leave_no_staged_files(self):
        self.archive()
        payload = self.zip.read_bytes()
        for candidate in (payload[:-1], payload[:-1] + bytes([payload[-1] ^ 1])):
            self.zip.write_bytes(candidate)
            with self.assertRaisesRegex(Problem, "official_linux"):
                upstream.resolve(self.zip,self.work,self.hub)
        for candidate in ("./local.zip", self.source):
            with self.assertRaises(Problem):
                upstream.resolve(candidate,self.work,self.hub)
        self.assertFalse(list(self.work.iterdir()))

    def test_member_hash_type_and_presence(self):
        for kind in ("tamper", "symlink", "omit"):
            with self.subTest(kind=kind):
                self.archive(**{kind:True})
                with self.assertRaises(Problem):
                    upstream.resolve(self.zip,self.work,self.hub)
                self.assertFalse(list(self.work.iterdir()))

    @skipUnless(os.name == "posix", "symlinks require Windows privileges")
    def test_no_symlink_fallback_to_zip(self):
        self.archive()
        self.source.symlink_to(self.zip)
        with self.assertRaisesRegex(Problem, "symlink"):
            upstream.resolve(None,self.work,self.hub)
        self.source.unlink()
        self.source.symlink_to(self.zip.parent / "missing")
        with self.assertRaises(Problem):
            upstream.resolve(None,self.work,self.hub)

    @skipUnless(os.getenv("ORBIT_TEST_LINUX_ZIP"), "requires the upstream 2.6.4 distribution")
    def test_official_release(self):
        for plan in (self.hub,self.relay):
            staged = upstream.resolve(Path(os.environ["ORBIT_TEST_LINUX_ZIP"]),self.work,plan)
            self.assertEqual({p.name:sha256(p.read_bytes()).hexdigest() for p in staged.iterdir()},
                             {n:ET[n] for n in plan.runtime_files()})
