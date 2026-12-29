"""Offline validation only. A temporary NSIS fixture never becomes a published installer."""
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parent))
import build


class SetupTests(unittest.TestCase):
    def test_legacy_inventory_is_pinned(self):
        old=build.legacy_manifest()
        self.assertEqual(len(old),933)
        self.assertEqual(old["easytier-orbit.exe"],
                         "636f01db778dc1e39a8908646b74da48856c8834e5d4148d47045a25745f2f83")
        with patch.object(build,"LEGACY",build.HERE/"guard.cpp"),self.assertRaises(ValueError):
            build.legacy_manifest()

    def test_lite_skips_runtime_and_preserves_pins(self):
        with patch.object(build,"runtime_files",side_effect=AssertionError("no private runtime")):
            lite=build.inputs(lite=True)
        self.assertTrue(set(build.PIN)<=set(lite))
        self.assertIn("notices/THIRD-PARTY-NOTICES.zip",lite)
        self.assertEqual(lite["notices/THIRD-PARTY-NOTICES.zip"][0].parent.name, build.VERSION)
        self.assertFalse(any(name.startswith("Runtime/") for name in lite))
        self.assertNotEqual(build.LITE_NAME,build.NAME)
        with tempfile.TemporaryDirectory(dir=build.TOOLS) as temp:
            work=Path(temp)
            build.render(work,lite,True)
            self.assertIn("!define LITE\n",(work/"sizes.nsh").read_text())
            self.assertIn("bool lite=true;",(work/"payload.inc").read_text())
            self.assertNotIn("msedgewebview2.exe",(work/"files.nsh").read_text())

    def test_upgrade_contract(self):
        setup=(build.HERE/"setup.nsi").read_text("utf8")
        action=setup.split("Section\n",1)[1].split("SectionEnd",1)[0]
        self.assertIn('/ORBITUPDATE',action)
        self.assertIn('0.7.3',action)
        self.assertNotIn('--remove-service',action)
        self.assertLess(action.index('Guard reserve_update'),action.index('Guard upgrade'))
        self.assertIn('VIProductVersion "' + build.VERSION + '.0"',setup)
        guard=(build.HERE/"upgrade.inc").read_text("utf8")
        tx=guard.split('static int upgrade(',1)[1]
        for prefix,suffix in [('valid_old(dest,sd)','service.stop()'),
                              ('service.stop()','rename_dir(dest,backup)'),
                              ('rename_dir(dest,backup)','rename_dir(staging,dest)'),
                              ('key.set_version()','retire(backup,sd)')]:
            self.assertLess(tx.index(prefix),tx.index(suffix))
        self.assertIn('rename_dir(backup,dest)',tx)
        self.assertNotIn('DeleteService(',guard)
        self.assertNotIn('CreateProcess',guard)
        self.assertNotIn('ShellExecute',guard)

    def test_installed_build_required(self):
        with self.assertRaises(ValueError):
            build.require_installed(b"EasyTier Orbit portable")
        build.require_installed(build.APP.read_bytes())

    def test_unsafe_names(self):
        f=build.HERE/"guard.cpp"
        item=(f,build.digest(f))
        with tempfile.TemporaryDirectory(dir=build.TOOLS) as temp:
            for name in ("../stolen","C:/stolen","/abs","name\nend","core/*","x/$PLUGINSDIR",
                         r"mixed\separators","Runtime//invalid","core/FILE.exe"):
                with self.subTest(name=name),self.assertRaises(ValueError):
                    build.render(Path(temp),{name:item,"core/file.exe":item})

    def test_release_tree_and_corruption(self):
        build.toolcheck()
        with tempfile.TemporaryDirectory(dir=build.TOOLS) as temp:
            folder=Path(temp)
            payload=folder/"fixture.bin"
            payload.write_bytes(b"small input")
            files={name:(payload,build.digest(payload)) for name in build.inputs()}
            self.assertGreater(len(files),920)
            setup=build.compile_installer(folder,files)
            build.inspect(setup,files)
            files["core/Packet.dll"]=(payload,"0"*64)
            with self.assertRaisesRegex(ValueError,"archive digest"):
                build.inspect(setup,files)

    def test_clean_path_policy(self):
        setup=(build.HERE/"setup.nsi").read_text(encoding="utf8")
        self.assertNotIn("RMDir /r",setup)
        self.assertNotIn("RunAsInvoker",setup)
        section=setup.split('Section "Uninstall"',1)[1]
        self.assertLess(section.index("Guard verify"),section.index("--remove-service"))
        self.assertLess(section.index("--remove-service"),section.index("Guard remove"))
        self.assertIn("Local\\EasyTierOrbit07Desktop",section)


if __name__=="__main__":
    unittest.main()
