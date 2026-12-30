import hashlib
import io
from pathlib import Path
import stat
import sys
from tarfile import open as tar_open
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import upstream_linux as linux


def bundle(machine=b"\x3e\x00", mode=stat.S_IFREG):
    data = io.BytesIO()
    with ZipFile(data, "w") as archive:
        for name in (*linux.NAMES, "easytier-web-embed"):
            item = ZipInfo(linux.upstream.PREFIX + name)
            item.create_system = 3
            item.external_attr = (mode | 0o755) << 16
            archive.writestr(item, b"\x7fELF\x02\x01" + bytes(12) + machine + name.encode())
    return data.getvalue()


def metadata(data, version="2.7.3"):
    return linux.manifest(version, hashlib.sha256(data).hexdigest(), len(data))


class LinuxProbe(unittest.TestCase):
    def test_official_url_checked_by_production_downloader(self):
        data = bundle()
        with patch.object(linux.hub_update, "download", return_value=data) as fetch:
            pair = linux.get_pair(metadata(data))
        fetch.assert_called_once_with(linux.upstream.CORE_BASE + "v2.7.3/easytier-linux-x86_64-v2.7.3.zip",
                                      len(data), len(data))
        self.assertEqual(set(pair), set(linux.NAMES))
        with tar_open(fileobj=io.BytesIO(linux.filesystem(pair, b"test"))) as tar:
            self.assertEqual(tar.getnames(), ["probe/easytier-core", "probe/easytier-cli", "probe/issuer.test"])
            self.assertTrue(all(item.isfile() and item.mode == 0o555 for item in tar))

    def test_bad_hash_architecture_and_baseline_are_rejected(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "local.zip"
            data = bundle()
            path.write_bytes(data)
            self.assertEqual(set(linux.get_pair(metadata(data), path)), set(linux.NAMES))
            for info in (metadata(data, "2.7.2"), {**metadata(data), "sha256": "0"*64}):
                with self.assertRaises(linux.Problem):
                    linux.get_pair(info, path)
            for raw in [bundle(b"\xb7\x00"), bundle(mode=stat.S_IFLNK)]:
                path.write_bytes(raw)
                for version in ("2.7.3", "2.8.0"):
                    with self.assertRaises(linux.Problem):
                        linux.get_pair(metadata(raw, version), path, test_only=True)

    def test_unsupported_release_blocked_even_when_package_matches(self):
        data = bundle()
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "local.zip"
            path.write_bytes(data)
            for version in ("2.6.4", "2.8.0", "3.0.0"):
                info = metadata(data, version)
                with self.assertRaisesRegex(linux.Problem, "unsupported_core_version"):
                    linux.get_pair(info, path)
                self.assertEqual(set(linux.get_pair(info, path, test_only=True)), set(linux.NAMES))
        for version in ("v2.7.3", "2.7.3-rc.1", "2.7.03", "2.7.3/other"):
            with self.assertRaises(linux.Problem):
                metadata(data, version)

    def test_issuer_must_actually_run_and_pass(self):
        versions = [name + " 2.7.3-01234567-20270101\n" for name in linux.NAMES]
        with patch.object(linux, "run_offline", side_effect=versions + ["--- PASS: TestLoopback (1s)\nPASS\n"]):
            linux.probe("sha256:id", "2.7.3")
        for output in (versions + ["--- SKIP: TestLoopback (1s)\nPASS\n"],
                       [versions[0], "easytier-cli 2.7.3"], ["easytier-core 2.7.4"]):
            with patch.object(linux, "run_offline", side_effect=output), self.assertRaises(linux.Problem):
                linux.probe("sha256:id", "2.7.3")

    def test_cross_minor_only_checks_help_and_versions(self):
        response = [n + " 2.8.0" for n in linux.NAMES]
        response.append("--no-tun --rpc-portal --secure-mode --relay-network-whitelist")
        with patch.object(linux, "run_offline", side_effect=response) as probe:
            linux.probe("sha256:id", "2.8.0", test_only=True)
        self.assertEqual(probe.call_count, 3)
        self.assertTrue(all("issuer.test" not in str(call) for call in probe.call_args_list))


if __name__ == "__main__":
    unittest.main()
