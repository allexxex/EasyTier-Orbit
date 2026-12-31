"""Network-free tests of upstream Windows staging and compatibility constraints."""
import json
from io import BytesIO
from pathlib import Path
import shutil
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "release"))
import windows_bundle as b

COMMIT = "bcdef012" * 5
TUN = b"fixture driver"
CORE = bytearray(256)
CORE[:2] = b"MZ"
CORE[60] = 64
CORE[64:70] = b"PE\0\0\x64\x86"
CORE[88:90] = b"\x0b\x02"
CORE = bytes(CORE)


def windows(extra=None):
    entries = {b.CORE: CORE, b.TUN: TUN, **(extra or {})}
    stream = BytesIO()
    with ZipFile(stream, "w") as z:
        for name, data in entries.items():
            z.writestr("easytier-windows-x86_64/" + name, data)
    return stream.getvalue()


def source(version="2.7.3", license=None):
    stream = BytesIO()
    inputs = {
        "Cargo.toml": b"[workspace]",
        "Cargo.lock": b"lock",
        ".github/workflows/release.yml": b"workflow",
        "LICENSE": license or (ROOT / b.NOTICES / "EasyTier-LGPL-3.0.txt").read_bytes(),
        "easytier/Cargo.toml": (f'[package]\nname="easytier"\nversion="{version}"\n'
                                'license-file="../LICENSE"\n').encode(),
    }
    with tarfile.open(fileobj=stream, mode="w:gz") as tar:
        for name, data in inputs.items():
            info = tarfile.TarInfo(f"EasyTier-{COMMIT}/{name}")
            info.size = len(data)
            tar.addfile(info, BytesIO(data))
    return stream.getvalue()


class WindowsBundle(unittest.TestCase):
    def test_compatible_candidate_and_second_refresh(self):
        archive, src = windows(), source()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copytree(ROOT / b.NOTICES, root / b.NOTICES)
            for f in ["desktop/scripts/package.ps1", "desktop/src-tauri/src/versions.rs"]:
                (root / f).parent.mkdir(parents=True)
                pinned = (ROOT / f).read_text(encoding="utf8")
                (root / f).write_text(pinned.replace(b.TUN_SHA, b.digest(TUN)), encoding="utf8")
            with patch.object(b, "TUN_SHA", b.digest(TUN)):
                plan = b.make_plan("2.7.3", COMMIT, archive, src, b.digest(archive), root)
                lock = json.loads(plan[b.LOCK])
                self.assertEqual((lock["source_sha256"], lock["core_sha256"]), (b.digest(src), b.digest(CORE)))
                for name, data in plan.items():
                    (root / name).parent.mkdir(parents=True, exist_ok=True)
                    (root / name).write_bytes(data)
                with patch.object(b, "fetch", side_effect=[archive, src]), patch.object(b, "probe_runtime") as probe:
                    b.prepare(root, root)
                    probe.assert_called_once_with(root / "bundle/bundled-core", "2.7.3", COMMIT)
                self.assertEqual((root / "bundle/notices" / b.SLOT).read_bytes(), src)
                for line in plan[b.NOTICES + b.SUMS].decode().splitlines():
                    digest, name = line.split("  ")
                    self.assertEqual(digest, b.digest((root / "bundle" / name).read_bytes()))
                next_plan = b.make_plan("2.7.4", COMMIT, archive, source("2.7.4"), b.digest(archive), root)
                runtime = "desktop/src-tauri/src/versions.rs"
                self.assertIn(b'BUNDLED_VERSION: &str = "2.7.4"', next_plan[runtime])
                self.assertEqual(next_plan[runtime].count(b'("2.7.2-nightly.20261228", '), 1)
                prior = f'("2.7.3", "{b.digest(CORE)}", "{b.digest(TUN)}"),'.encode()
                self.assertEqual(next_plan[runtime].count(prior), 1)
                (root / runtime).write_bytes(next_plan[runtime])
                same_plan = b.make_plan("2.7.4", COMMIT, archive, source("2.7.4"), b.digest(archive), root)
                self.assertEqual(same_plan[runtime], next_plan[runtime])
                (root / runtime).write_bytes(next_plan[runtime].replace(b"const BUNDLE_HISTORY", b"const LOST_HISTORY"))
                with self.assertRaisesRegex(ValueError, "rollback pins"):
                    b.make_plan("2.7.5", COMMIT, archive, source("2.7.5"), b.digest(archive), root)
                self.assertIn(b.SLOT.encode(), next_plan["desktop/scripts/package.ps1"])

    def test_fail_closed_on_unreviewed_input(self):
        for bad in ["2.7.2", "2.7.03", "2.7.3-beta", "2.8.0", "3.0.0", "../2.7.4"]:
            with self.assertRaises(ValueError):
                b.coordinates(bad, COMMIT)
        for bad in [source("2.7.6"), source(license=b"changed")]:
            with self.assertRaises(ValueError):
                b.check_source("2.7.3", COMMIT, bad)
        with self.assertRaises(ValueError):
            b.check_source("2.7.3", "a"*40, source())
        with self.assertRaises(ValueError):
            b.binaries(windows(), "0"*64)
        with patch.object(b, "TUN_SHA", b.digest(TUN)):
            for extra in [{"Packet.dll": b"driver"}, {"../readme": b"escape"}, {b.TUN: b"changed"},
                          {b.CORE: b"non-PE"}, {b.CORE: CORE + b"Packet.DLL\0"},
                          {"EasyTier-Core.exe": CORE}]:
                archive = windows(extra)
                with self.assertRaises(ValueError):
                    b.binaries(archive, b.digest(archive))


if __name__ == "__main__":
    unittest.main()
