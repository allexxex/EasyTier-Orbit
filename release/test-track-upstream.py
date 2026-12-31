"""Simulate scans, Git candidate creation, review checks and branch advancement."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "release"))
import track_upstream as t
import publish

spec = importlib.util.spec_from_file_location("windows_fixture", ROOT/"release/test-windows-bundle.py")
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
BASE = "c" * 40


def upstream(version="2.7.3", **kwargs):
    tag = "v" + version
    assets = []
    for platform in ("linux", "windows"):
        name = f"easytier-{platform}-x86_64-{tag}.zip"
        assets.append(dict(name=name, state="uploaded", size=500, digest="sha256:" + "b"*64,
                           browser_download_url=f"https://github.com/EasyTier/EasyTier/releases/download/{tag}/{name}"))
    return dict(dict(tag_name=tag, prerelease=False, draft=False, id=23, assets=assets), **kwargs)


def fake_ref(tag):
    return {"ref": "refs/tags/"+tag, "object": {"type": "commit", "sha": fixture.COMMIT}}


class Tracker(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        (self.root/"deploy").mkdir()
        (self.root/"deploy/VERSION").write_bytes(b"0.11.8\n")
        (self.root/"release").mkdir()
        for p in (patch.object(t, "ROOT", self.root), patch.object(t, "summary"),
                  patch.object(t, "output"), patch.dict(os.environ, RESERVED="[]")):
            p.start()
            self.addCleanup(p.stop)

    def test_retries_transient_reads_but_never_access_denied(self):
        def error(code):
            return subprocess.CalledProcessError(1, "gh api", stderr=f"gh: HTTP {code}".encode())
        with patch.object(t.time, "sleep") as pause, patch.object(subprocess, "check_output",
                    side_effect=[error(503), subprocess.TimeoutExpired("gh", 45), b"[]", error(403)]) as run:
            self.assertEqual(t.api(t.OFFICIAL, "releases"), [])
            self.assertEqual([c.args[0] for c in pause.call_args_list], [2, 8])
            with self.assertRaises(subprocess.CalledProcessError):
                t.api(t.REPO, "actions/artifacts")
            self.assertEqual(run.call_count, 4)

    def test_filters_orders_and_rejects_ambiguity(self):
        rows = [upstream("2.7.10"), upstream("2.7.3-rc.2"), upstream("2.8.0"),
                upstream("2.7.4", draft=True), upstream("2.7.5", prerelease=True),
                upstream("2.7.3"), upstream("2.7.2"), upstream(tag_name="nightly"),
                upstream(tag_name="v2.7.03"), upstream(tag_name="v2.7.3\n")]
        self.assertEqual([r["tag_name"] for r in t.releases(rows, "2.7.2")],
                         ["v2.7.3", "v2.7.10", "v2.8.0"])
        with self.assertRaises(ValueError):
            t.releases(rows + [upstream()], "2.7.2")

    def test_rejects_untrusted_asset_and_annotated_tag_mismatch(self):
        for change in ({"digest": None}, {"digest": "sha256:bad"}, {"state": "new"},
                       {"size": 0}, {"size": True}, {"size": 97*t.MIB},
                       {"browser_download_url": "https://example.org/core.zip"}):
            row = upstream()
            row["assets"][1].update(change)
            with self.assertRaises(ValueError):
                t.metadata(row, BASE, "0.11.9", fixture.COMMIT)
        row = upstream()
        row["assets"].append(row["assets"][0])
        with self.assertRaises(ValueError):
            t.metadata(row, BASE, "0.11.9", fixture.COMMIT)
        tag = fake_ref("v2.7.3")
        tag["object"]["type"] = "tag"
        with patch.object(t, "api", side_effect=[tag, fake_ref("v2.7.3")]):
            self.assertEqual(t.source_commit("v2.7.3"), fixture.COMMIT)
        with patch.object(t, "api", return_value=tag), self.assertRaises(ValueError):
            t.source_commit("v2.7.4")

    def test_scan_noop_audit_retry_and_unsupported_minor(self):
        rows = [upstream("2.7.2"), upstream("2.8.0", prerelease=True)]
        artifacts = []
        def api(repo, path):
            if path.startswith("actions/artifacts?"):
                return {"artifacts": artifacts}
            if path.startswith("git/ref/"):
                return fake_ref(path.split("/")[-1])
            if path == "releases/tags/v2.7.2":
                return upstream("2.7.2")
            self.assertEqual(path, "releases?per_page=100")
            return rows
        def git(*args):
            return BASE if args[0] == "rev-parse" else ""
        with patch.object(t, "api", api), patch.object(t, "git", git), patch.object(t, "guard_base") as guard:
            t.scan()
            t.output.assert_not_called()
            t.scan(audit=True, manual=True)
            self.assertEqual(t.output.call_args.kwargs["mode"], "audit")
            rows.append(upstream("2.8.0"))
            t.scan()
            self.assertEqual(t.output.call_args.kwargs["mode"], "inspect")
            guard.assert_not_called()
            rows.append(upstream())
            t.scan()
            guard.assert_called_once_with("0.11.8", BASE)
            self.assertEqual(t.output.call_args.kwargs["mode"], "candidate")
            self.assertEqual(json.loads(t.output.call_args.kwargs["plan"])["orbit"], "0.11.9")
            artifacts.append({"expired": False})
            t.output.reset_mock()
            t.scan()
            t.output.assert_not_called()
            t.scan(manual=True)
            self.assertEqual(t.output.call_args.kwargs["mode"], "candidate")

    def test_reserved_tag_never_replaced(self):
        def git(*args):
            if args[0] == "tag":
                return "v0.11.9" if args[-1] == "v0.11.9" else ""
            if args[0] == "show":
                return json.dumps({"orbit":"0.11.9", "version":"2.7.3"})
            return BASE
        run = dict(head_branch="v0.11.9", status="waiting", conclusion=None)
        releases = []
        def api(repo, path):
            return releases if path.startswith("releases?") else {"workflow_runs":[run]}
        with patch.object(t, "api", api), patch.object(t, "git", git):
            self.assertIsNone(t.reserved_versions("0.11.8","2.7.2")[0])
            run.update(status="completed", conclusion="failure")
            self.assertEqual(t.reserved_versions("0.11.8","2.7.2"), ("0.11.10",["0.11.9"],"2.7.3"))
            releases.append({"tag_name":"v0.11.9"})
            self.assertIsNone(t.reserved_versions("0.11.8","2.7.2")[0])

    def test_dry_run_generates_git_commit_and_rechecks_inputs(self):
        root = self.root
        version = (ROOT/"deploy/VERSION").read_text().strip()
        target = "0.11." + str(int(version.split(".")[-1])+1)
        names = [*t.orbit_version.ANCHORS, ".gitignore", "deploy/VERSION", "deploy/promote.py",
                 "desktop/scripts/package.ps1", "desktop/src-tauri/src/versions.rs",
                 *("release/materials/" + version + "/" + name for name in t.orbit_version.MATERIALS)]
        for name in names:
            (root/name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT/name, root/name)
        shutil.copytree(ROOT/t.windows.NOTICES, root/t.windows.NOTICES)
        driver = t.windows.digest(fixture.TUN)
        for name in ("desktop/scripts/package.ps1", "desktop/src-tauri/src/versions.rs"):
            path = root/name
            path.write_bytes(path.read_bytes().replace(t.windows.TUN_SHA.encode(), driver.encode()))
        t.git("init", "-q")
        t.git("config", "core.autocrlf", "false")
        t.git("add", ".")
        t.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.org", "commit", "-m", "fixture")
        base = t.git("rev-parse", "HEAD")
        row = upstream()
        archive = fixture.windows()
        row["assets"][1].update(size=len(archive), digest="sha256:" + t.windows.digest(archive))
        plan = t.metadata(row, base, target, fixture.COMMIT)
        with patch.object(t.windows, "TUN_SHA", driver), patch.object(t.windows, "fetch",
                           side_effect=[archive, fixture.source()]):
            t.prepare(plan)
        self.assertEqual(t.git("rev-parse", "HEAD^"), base)
        self.assertEqual(t.git("tag", "--list"), "")
        self.assertEqual(t.git("status", "--porcelain"), "")
        self.assertEqual(t.output.call_args.kwargs["tag"], "v" + target)
        self.assertEqual((root/"deploy/VERSION").read_text().strip(), target)
        self.assertEqual((root/"release/channel").read_text().strip(), "preview")
        self.assertIn(fixture.COMMIT[:7], (root/"desktop/README.md").read_text(encoding="utf8"))
        with patch.object(t, "api", return_value=row), patch.object(t, "source_commit", return_value=fixture.COMMIT):
            t.check_tag()
            row["assets"][0]["size"] += 1
            with self.assertRaisesRegex(ValueError, "digest changed"):
                t.check_tag()

    def test_nonforced_advance_only_after_publishing_matching_candidate(self):
        tag, sha = "v0.11.9", "a"*40
        current = "b"*40
        writes = []
        def api(path, method="GET", data=None):
            if method == "PATCH":
                writes.append((path, data))
                return {}
            if path.startswith("/git/commits/"):
                return {"parents":[{"sha":BASE}]}
            return {"object":{"sha":current}}
        with patch.object(publish, "api", api), patch.object(publish, "Path", return_value=self.root/t.LOCK), \
                patch("builtins.print") as message:
            (self.root/t.LOCK).write_text(json.dumps(dict(base=BASE, orbit=tag[1:])))
            publish.advance_candidate(tag, sha)
            self.assertFalse(writes)
            self.assertIn("branch has moved", message.call_args.args[0])
            current = BASE
            publish.advance_candidate(tag, sha)
            self.assertEqual(writes, [("/git/refs/heads/dev/0.11",dict(sha=sha,force=False))])


if __name__ == "__main__":
    unittest.main()
