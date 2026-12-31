"""Scan official stable releases. No release or signing credential is used here."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "release"))
import orbit_version
import windows_bundle as windows

REPO = "allexxex/EasyTier-Orbit"
OFFICIAL = "EasyTier/EasyTier"
BASELINE = "2.7.2"
NUMBER = r"(?:0|[1-9][0-9]{0,2})"
STABLE = re.compile(rf"v{NUMBER}\.{NUMBER}\.{NUMBER}")
SHA = re.compile("[0-9a-f]{40}")
MIB = 1024**2
LOCK = "release/upstream.json"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True, timeout=90).strip()


def api(repo, path):
    """Retry only read-only lookups. A failed push or dispatch is never replayed here."""
    command = ["gh", "api", "repos/" + repo + "/" + path]
    for delay in (2, 8, None):
        try:
            return json.loads(subprocess.check_output(command, timeout=45, stderr=subprocess.PIPE))
        except subprocess.CalledProcessError as error:
            status = re.search(rb"HTTP (\d{3})", error.stderr or b"")
            if delay is None or (status and int(status[1]) not in (408, 429, 500, 502, 503, 504)):
                raise
        except subprocess.TimeoutExpired:
            if delay is None:
                raise
        time.sleep(delay)


def number(version):
    require(STABLE.fullmatch("v" + version), "invalid core version")
    return tuple(map(int, version.split(".")))


def releases(rows, previous):
    """Process every new stable patch in order, even after a missed cron tick."""
    seen = {}
    for row in rows:
        tag = row.get("tag_name")
        if (row.get("draft") is not False or row.get("prerelease") is not False
                or not isinstance(tag, str) or not STABLE.fullmatch(tag)):
            continue
        key = number(tag[1:])
        if key > number(previous):
            require(key not in seen, "ambiguous upstream tag")
            seen[key] = row
    return [seen[key] for key in sorted(seen)]


def asset(row, platform):
    tag = row["tag_name"]
    name = f"easytier-{platform}-x86_64-{tag}.zip"
    base = f"https://github.com/{OFFICIAL}/releases/download/{tag}/"
    matches = [a for a in row["assets"] if a.get("name") == name]
    require(len(matches) == 1, "missing or duplicate upstream " + platform + " asset")
    item = matches[0]
    require(item.get("state") == "uploaded" and item.get("browser_download_url") == base + name
            and type(item.get("size")) is int and 0 < item["size"] <= (64 if platform == "linux" else 96)*MIB
            and re.fullmatch("sha256:[0-9a-f]{64}", item.get("digest") or ""), "unverified upstream " + platform)
    return dict(size=item["size"], sha256=item["digest"][7:])


def metadata(row, base, orbit, commit):
    tag = row["tag_name"]
    require(STABLE.fullmatch(tag) and row["draft"] is False and row["prerelease"] is False
            and type(row["id"]) is int and row["id"] > 0 and orbit_version.ORBIT.fullmatch(orbit)
            and SHA.fullmatch(commit) and SHA.fullmatch(base), "unexpected provenance")
    return dict(base=base, orbit=orbit, version=tag[1:], commit=commit, release_id=row["id"],
                linux=asset(row, "linux"), windows=asset(row, "windows"))


def source_commit(tag):
    require(STABLE.fullmatch(tag), "invalid tag")
    # Resolve a tag explicitly. A same-named branch must not change source selection.
    ref = api(OFFICIAL, "git/ref/tags/" + tag)
    require(ref["ref"] == "refs/tags/" + tag, "wrong upstream ref")
    obj = ref["object"]
    if obj["type"] == "tag" and SHA.fullmatch(obj["sha"]):
        obj = api(OFFICIAL, "git/tags/" + obj["sha"])["object"]
    require(obj["type"] == "commit" and SHA.fullmatch(obj["sha"]), "unsupported tag target")
    return obj["sha"]


def output(**fields):
    if "GITHUB_OUTPUT" in os.environ:
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf8") as f:
            for key, value in fields.items():
                require("\n" not in value and "\r" not in value, "invalid job output")
                print(key + "=" + value, file=f)


def summary(message):
    print(message)
    if "GITHUB_STEP_SUMMARY" in os.environ:
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf8") as f:
            print(message + "\n", file=f)


def marker(plan):
    identity = json.dumps(plan, sort_keys=True).encode()
    return "checked-easytier-" + plan["version"] + "-" + sha256(identity).hexdigest()[:20]


def guard_base(current, base):
    tag = "v" + current
    release = api(REPO, "releases/tags/" + tag)
    require(release["tag_name"] == tag and release["draft"] is False, "Orbit base has not been published")
    subprocess.run(["git", "merge-base", "--is-ancestor", "refs/tags/" + tag, base],
                   cwd=ROOT, check=True, timeout=30)
    # Only an unchanged dependency inventory can be carried into a core refresh.
    deps = ["backend/go.mod", "backend/go.sum", "desktop/package.json", "desktop/pnpm-lock.yaml",
            "desktop/src-tauri/Cargo.toml", "desktop/src-tauri/Cargo.lock", "web/package.json",
            "web/pnpm-lock.yaml", "release/materials"]
    require(not git("diff", "--name-only", "refs/tags/" + tag, base, "--", *deps),
            "dependency inputs changed since the last release, review notices first")


def reserved_versions(current, previous):
    """Preserve failed/rejected tags, but let a *later* core get a fresh number.

    Never step past an unrecognized tag, an active approval, or a tag that
    may already have published. These need reconciliation first.
    """
    reserved = []
    for patch in range(int(current.split(".")[-1])+1, 1000):
        version = "0.11." + str(patch)
        tag = "v" + version
        if not git("tag", "--list", tag):
            return version, reserved, previous
        sha = git("rev-parse", "refs/tags/" + tag + "^{commit}")
        runs = api(REPO, "actions/workflows/build.yml/runs?head_sha=" + sha)["workflow_runs"]
        if (not runs or any(run["head_branch"] != tag or run["status"] != "completed"
                            or run["conclusion"] not in ("failure", "cancelled", "timed_out")
                            for run in runs)):
            break
        if not git("ls-tree", sha, "--", LOCK):
            break
        old = json.loads(git("show", sha + ":" + LOCK))
        if old["orbit"] != version or not orbit_version.UPSTREAM.fullmatch(old["version"]):
            break
        if any(r["tag_name"] == tag for r in api(REPO, "releases?per_page=100")):
            break
        summary(f"Keeping unsuccessful {tag} reserved. Only a newer upstream version may proceed.")
        reserved.append(version)
        if number(old["version"]) > number(previous):
            previous = old["version"]
    summary("A release tag already exists. Check pending builds or approvals before another release.")
    return None, reserved, previous


def scan(audit=False, manual=False):
    base = git("rev-parse", "HEAD")
    current = (ROOT / "deploy/VERSION").read_text().strip()
    require(orbit_version.ORBIT.fullmatch(current), "unsupported Orbit series")
    next_version = "0.11." + str(int(current.split(".")[-1]) + 1)
    require(orbit_version.ORBIT.fullmatch(next_version), "Orbit patch numbers exhausted")
    previous = BASELINE
    if (ROOT / windows.LOCK).exists():
        previous = json.loads((ROOT / windows.LOCK).read_text())["version"]
        require(number(previous) >= number(BASELINE), "invalid baseline")
    summary(f"Orbit v{current} · EasyTier v{previous} · dev commit {base}")
    reserved = []
    if audit:
        rows = [api(OFFICIAL, "releases/tags/v" + previous)]
    else:
        next_version, reserved, previous = reserved_versions(current, previous)
        if not next_version:
            return
        rows = releases(api(OFFICIAL, "releases?per_page=100"), previous)
    for row in rows:
        tag = row["tag_name"]
        try:
            plan = metadata(row, base, next_version, source_commit(tag))
        except ValueError as exc:
            if audit:
                raise
            summary(f"::warning::Skipping {tag}: {exc}")
            continue
        mode = "audit" if audit else ("candidate" if number(plan["version"])[:2] == (2, 7) else "inspect")
        key = marker(plan)
        if not manual and any(a.get("expired") is False for a in
                              api(REPO, "actions/artifacts?name=" + key + "&per_page=10")["artifacts"]):
            summary(f"Already inspected {tag} with these inputs. Use Run workflow to retry manually.")
            continue
        if mode == "candidate":
            guard_base(current, base)
        summary(f"[EasyTier {tag}](https://github.com/{OFFICIAL}/releases/tag/{tag}) · {mode} · {plan['commit']}")
        output(mode=mode, base=base, marker=key, plan=json.dumps(plan, separators=(",", ":")),
               reserved=json.dumps(reserved))
        return
    summary("No new eligible stable release. No candidate, tag or publication was created.")


def check_linux(plan, mode):
    linux = plan["linux"]
    args = [sys.executable, "-IB", str(ROOT / "release/upstream_linux.py"),
            plan["version"], linux["sha256"], str(linux["size"])]
    if mode == "inspect":
        args.append("--test-only")
    subprocess.run(args, check=True, timeout=480)
    if mode == "inspect":
        summary("::warning::New EasyTier series requires manual compatibility review. No tag will be created.")


def generate(root, plan, archive, source, reserved=()):
    v, version, commit = plan["version"], plan["orbit"], plan["commit"]
    require(len(archive) == plan["windows"]["size"], "Windows asset size changed")
    changes = windows.make_plan(v, commit, archive, source, plan["windows"]["sha256"], root)
    changes[LOCK] = (json.dumps(plan, sort_keys=True, indent=2) + "\n").encode()
    previous = (root / "deploy/VERSION").read_text().strip()
    names = set(orbit_version.prepare(root, version, v, reserved=reserved))
    for name, data in changes.items():
        dest = root / name
        require(dest.resolve() == dest and dest.is_relative_to(root), "unsafe candidate path")
        dest.write_bytes(data)
        names.add(name)
    desktop = root / "desktop/README.md"
    text = desktop.read_text(encoding="utf8")
    text, n = re.subn(r"内置官方 EasyTier [^。\n]+?（提交 .+?）及签名 Wintun",
                      f"内置官方 EasyTier {v} 稳定版（提交 `{commit[:7]}`）及签名 Wintun", text)
    require(n == 1, "desktop core documentation changed")
    desktop.write_text(text.replace("EasyTier 开发内核", "EasyTier 稳定版内核"), encoding="utf8", newline="\n")
    notes = root / f"release/v{version}.md"
    with notes.open("a", encoding="utf8", newline="\n") as f:
        print(f"\n[对应内核源码](https://github.com/{OFFICIAL}/tree/{commit}) · "
              f"[核对本次改动](https://github.com/{REPO}/compare/v{previous}...v{version})", file=f)
    return sorted(names)


def prepare(plan):
    v = plan["version"]
    require(orbit_version.UPSTREAM.fullmatch(v) and number(v) > number(BASELINE)
            and plan["base"] == git("rev-parse", "HEAD") and not git("status", "--porcelain"),
            "unexpected candidate base")
    url = f"https://github.com/{OFFICIAL}/releases/download/v{v}/easytier-windows-x86_64-v{v}.zip"
    archive = windows.fetch(url, plan["windows"]["size"])
    source = windows.fetch("https://codeload.github.com/" + OFFICIAL + "/tar.gz/" + plan["commit"], 32*MIB)
    names = generate(ROOT, plan, archive, source, json.loads(os.environ.get("RESERVED", "[]")))
    git("add", "--", *names)
    paths = set(git("diff", "--cached", "--name-only").splitlines())
    require(paths <= set(names) and LOCK in paths and windows.LOCK in paths and not git("diff", "--name-only"),
            "unplanned staged changes")
    git("-c", "user.name=github-actions[bot]", "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
        "commit", "-m", f"Prepare Orbit v{plan['orbit']} with EasyTier v{v}")
    summary(f"Prepared Orbit v{plan['orbit']} · EasyTier v{v} · {git('rev-parse', 'HEAD')}")
    output(tag="v" + plan["orbit"])


def check_tag():
    lock = ROOT / LOCK
    if not lock.is_file():
        return
    plan = json.loads(lock.read_text())
    if plan["orbit"] != (ROOT / "deploy/VERSION").read_text().strip():
        return  # Later, manually-maintained release.
    sha = git("rev-parse", "HEAD")
    require(git("show", "-s", "--format=%P", sha) == plan["base"], "candidate parent changed")
    v = plan["version"]
    tag = "v" + v
    require((ROOT / "release/channel").read_text().strip() == "preview", "automated releases must be previews")
    current = metadata(api(OFFICIAL, "releases/tags/" + tag), plan["base"], plan["orbit"], source_commit(tag))
    require(current == plan, "official tag, asset or digest changed")
    pins = json.loads((ROOT / windows.LOCK).read_text())
    require((v, plan["commit"], plan["windows"]["sha256"]) ==
            (pins["version"], pins["commit"], pins["archive_sha256"]), "Windows lock differs")
    summary(f"EasyTier [v{v}](https://github.com/{OFFICIAL}/tree/{plan['commit']}) · "
            f"[review changes](https://github.com/{REPO}/compare/{plan['base']}...{sha})")
    for platform in ("linux", "windows"):
        summary(f"{platform} SHA-256: {plan[platform]['sha256']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["scan", "linux", "prepare", "verify"])
    args = parser.parse_args()
    if args.command == "scan":
        manual = os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
        scan(audit=manual and os.environ.get("CHECK_ONLY", "true") == "true", manual=manual)
    elif args.command == "verify":
        check_tag()
    else:
        plan = json.loads(os.environ["PLAN"])
        if args.command == "linux":
            check_linux(plan, os.environ["MODE"])
        else:
            prepare(plan)


if __name__ == "__main__":
    main()
