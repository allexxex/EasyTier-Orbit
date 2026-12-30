"""Offline Windows kit and Linux release integrity checks."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import sys
import tempfile
import unittest
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pack


class KitTests(unittest.TestCase):
    def test_exact_handoff_and_checksum_coverage(self):
        scripts={"install-orbit.sh": b"run", "install-relay.sh": b"node", "Copy-Hub-Command.cmd": b"helper",
                 "Copy-Relay-Command.cmd": b"relayhelper"}
        data = pack.xshell_kit(pack.ROOT, scripts)
        self.assertEqual(data, pack.xshell_kit(pack.ROOT, scripts))
        with ZipFile(BytesIO(data)) as kit:
            self.assertIsNone(kit.testzip())
            names = {*scripts, "INSTALL.zh-CN.md", "LEGACY.zh-CN.md",
                     "START.zh-CN.txt", "README.md", "SHA256SUMS"}
            self.assertCountEqual(kit.namelist(), names)
            for name,data in scripts.items():
                self.assertEqual(kit.read(name), data)
            self.assertEqual(kit.read("Copy-Hub-Command.cmd"), b"helper")
            self.assertIn(b"\r\n", kit.read("START.zh-CN.txt"))
            self.assertCountEqual(kit.read("SHA256SUMS").decode().splitlines(),
                [sha256(kit.read(n)).hexdigest() + "  " + n for n in names - {"SHA256SUMS"}])

    def test_sealed_build_refuses_to_replace_docs_or_kit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = (pack.FILES - pack.BINARIES) | {
                "Copy-Hub-Command.cmd", "Copy-Relay-Command.cmd", "quick.py", "standalone.py", "relay_update.py",
                "START.zh-CN.txt", "INSTALL.zh-CN.md", "README.md", "LEGACY.zh-CN.md",
                "hub.py", "hub.example.json", "promote.py", "upstream.py", "migrate.py", "hub_update.py"}
            for name in files:
                (root / name).write_bytes((pack.ROOT / name).read_bytes())
            for name in pack.BINARIES:
                (root / name).write_bytes(b"\x7fELF\x02\x01" + bytes(12) + b"\x3e\x00")
            build = pack.package(root, binaries=root).parent
            kit = next(build.glob("Orbit-Hub-*-Xshell.zip"))
            original = kit.read_bytes()
            pack.package(root, binaries=root)
            (root / "INSTALL.zh-CN.md").write_text("update")
            with self.assertRaisesRegex(ValueError, "sealed_release_conflict"):
                pack.package(root, binaries=root)
            self.assertEqual(kit.read_bytes(), original)
