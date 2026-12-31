"""Exercise the actual version anchors in isolated candidate trees."""
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import tomllib
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
from orbit_version import ANCHORS, MATERIALS, NOTICES, prepare


class OrbitVersion(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.current = (ROOT / "deploy/VERSION").read_text().strip()
        patch = int(self.current.split(".")[-1])
        self.target = f"0.11.{patch + 1}"
        self.later = f"0.11.{patch + 2}"
        self.old = self.root / "release/materials" / self.current
        names = [*ANCHORS, "deploy/VERSION", "deploy/promote.py", ".gitignore",
                 "release/title", "release/channel", f"release/v{self.current}.md",
                 *(f"release/materials/{self.current}/{f}" for f in MATERIALS)]
        for name in names:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, path)

    def snapshot(self):
        return {p.relative_to(self.root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in self.root.rglob("*") if p.is_file()}

    def test_two_consecutive_candidates_preserve_history_and_inventory(self):
        old = self.snapshot()
        for target, core in ((self.target, "2.7.3"), (self.later, "2.7.10")):
            outputs = prepare(self.root, target, core)
            self.assertEqual(outputs, sorted(set(outputs)))
            self.assertTrue(set(self.snapshot()) - set(old) <= set(outputs))
            self.assertEqual((self.root / "deploy/VERSION").read_text(), target + "\n")
            self.assertEqual((self.root / "release/channel").read_text(), "preview\n")
            for f in ("desktop/package.json", "desktop/src-tauri/tauri.conf.json"):
                self.assertEqual(json.loads((self.root / f).read_text("utf8"))["version"], target)
            cargo = self.root / "desktop/src-tauri"
            self.assertEqual(tomllib.loads((cargo / "Cargo.toml").read_text())["package"]["version"], target)
            locked = tomllib.loads((cargo / "Cargo.lock").read_text())["package"]
            self.assertEqual([p["version"] for p in locked if p["name"] == "easytier-orbit"], [target])
            self.assertIn(f'const hubVersion = "{target}"',
                          (self.root / "backend/internal/rooms/hub_update.go").read_text("utf8"))
            self.assertIn(f'if base != "{target}":', (self.root / "deploy/pack.py").read_text("utf8"))
            self.assertIn(f'"{self.current}"', (self.root / "deploy/promote.py").read_text("utf8"))
            self.assertIn(f'"{target}"', (self.root / "deploy/promote.py").read_text("utf8"))
            self.assertIn("v0.11.6 及更早版本", (self.root / "README.md").read_text("utf8"))
            notes = (self.root / f"release/v{target}.md").read_text("utf8")
            self.assertIn("EasyTier/EasyTier/releases/tag/v" + core, notes)
            self.assertIn(f"/download/v{target}/EasyTier-Orbit-{target}-Setup-x64.exe", notes)
            self.assertNotIn("-Lite-Setup-", notes)
            self.assertIn("WebView2", notes)
            self.assertIn("https://aka.ms/vc14/vc_redist.x64.exe", notes)
            self.assertIn(f"/download/v{target}/et-orbit-{target}-linux-amd64.tar.gz", notes)
            for name in MATERIALS:
                self.assertEqual((self.root / "release/materials" / target / name).read_bytes(),
                                 (self.old / name).read_bytes())
            now = self.snapshot()
            for path in old:
                if path.startswith(("release/v", "release/materials/")):
                    self.assertEqual(now[path], old[path])
            old = now

    def test_invalid_versions_and_collision_do_not_write(self):
        before = self.snapshot()
        for version in (self.current, self.later, "0.11.0009", "0.12.0", "../0.11.9"):
            with self.assertRaises(ValueError):
                prepare(self.root, version, "2.7.3")
        for core in ("2.7.3-rc1", "v2.7.3", "2.7.3\n", "2.8.0", "2.6.4", "2.7.03"):
            with self.assertRaises(ValueError):
                prepare(self.root, self.target, core)
        self.assertEqual(self.snapshot(), before)
        (self.root / f"release/v{self.target}.md").write_bytes(b"existing notes")
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, "already exist"):
            prepare(self.root, self.target, "2.7.3")
        self.assertEqual(self.snapshot(), before)

    def test_inconsistent_metadata_or_inventory_does_not_write(self):
        for path in (self.root / "desktop/src/health.ts", self.old / NOTICES, self.old / "dependencies.csv"):
            data = path.read_bytes()
            path.write_bytes(b"stale")
            before = self.snapshot()
            with self.assertRaises(ValueError):
                prepare(self.root, self.target, "2.7.3")
            self.assertEqual(self.snapshot(), before)
            path.write_bytes(data)


if __name__ == "__main__":
    unittest.main()
