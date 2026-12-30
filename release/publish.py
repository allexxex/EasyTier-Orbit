"""Tag-only, restartable draft publication. This process has no signing key."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from stage import SOURCE, LOCK

REPO = "allexxex/EasyTier-Orbit"
API = "repos/" + REPO


def check(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def api(path, method="GET", data=None):
    command = ["gh","api",API+path,"--method",method]
    payload = None
    if data is not None:
        command.extend(["--input","-"])
        payload = json.dumps(data).encode()
    return json.loads(subprocess.check_output(command,input=payload,timeout=120))


def refresh(tag, output, channel):
    # Write only the public entry points. Compare-and-swap the main ref, never
    # force push or replace unrelated source files.
    previous = api("/git/ref/heads/main")["object"]["sha"]
    tree = api("/git/commits/"+previous)["tree"]["sha"]
    url = "/contents/scripts/install-orbit.sh?ref="+previous
    old = base64.b64decode(api(url)["content"]).decode("utf8")
    match = re.search(r'^VERSION = "(0\.11\.\d+)"$',old,re.M)
    check(match, "current installer version missing")
    if int(match.group(1).split(".")[-1]) > int(tag.split(".")[-1]):
        print("Keeping newer homepage")
        return
    files = {f"scripts/{name}":(output/"scripts"/name).read_text(encoding="utf8")
             for name in ("install-orbit.sh","install-relay.sh")}
    check(f'VERSION = "{tag[1:]}"' in files["scripts/install-orbit.sh"],"wrong installer")
    readme = Path("README.md").read_text(encoding="utf8").split("\n## 开发进度")[0].rstrip()+"\n"
    # Only versioned download and source references move. Migration guidance
    # contains intentional references to specific previous versions.
    for line in readme.splitlines():
        if line.startswith("bash /root/install-orbit.sh --archive") or "/releases/download/" in line or "/blob/v" in line or "/tree/v" in line or "/releases/tag/v" in line or line.startswith("当前公开"):
            updated = re.sub(r'(?<!\d)0\.11\.\d+',tag[1:],line)
            if channel == "stable":
                updated = updated.replace("当前公开测试版","当前正式版")
            readme = readme.replace(line, updated)
    check(f"/releases/download/{tag}/" in readme and "## 一键部署" in readme, "invalid README")
    readme = re.sub(r'EasyTier-[a-f0-9]{7}-source\.tar\.gz', SOURCE, readme)
    files["README.md"]=readme
    if LOCK.exists():
        files["release/windows-bundle.json"] = LOCK.read_text(encoding="utf8")
    files["docs/INSTALL.zh-CN.md"]=Path("docs/INSTALL.zh-CN.md").read_text(encoding="utf8").replace("0.11.6",tag[1:]).replace("0.11.8",tag[1:])
    files[f"release/{tag}.md"]=Path(f"release/{tag}.md").read_text(encoding="utf8")
    for name in ("PUBLISH.md","prepare-public.mjs"):
        files["release/"+name] = Path("release",name).read_text(encoding="utf8")
    entries=[dict(path=name,mode="100644",type="blob",content=content) for name,content in files.items()]
    updated=api("/git/trees","POST",dict(base_tree=tree,tree=entries))["sha"]
    if updated == tree:
        return
    commit=api("/git/commits","POST",dict(message="Refresh Orbit downloads and installers for "+tag,
                                          tree=updated,parents=[previous]))
    api("/git/refs/heads/main","PATCH",dict(sha=commit["sha"],force=False))
    print("Updated public installation scripts and README",commit["sha"])


def advance_candidate(tag, sha):
    # Keep the dev branch unchanged until publication. Never overwrite a
    # contributor's concurrent work or merge a rejected/failed candidate.
    path = Path("release/upstream.json")
    if not path.is_file():
        return
    plan = json.loads(path.read_text(encoding="utf8"))
    if tag != "v" + plan["orbit"]:
        return
    current = api("/git/ref/heads/dev/0.11")["object"]["sha"]
    if current == sha:
        return
    if current != plan["base"] or [p["sha"] for p in api("/git/commits/"+sha)["parents"]] != [current]:
        print("::warning::The development branch has moved. Reconcile the published tag before another automatic release.")
        return
    api("/git/refs/heads/dev/0.11","PATCH",dict(sha=sha,force=False))


def main(tag, output):
    check(os.environ.get("GITHUB_REPOSITORY")==REPO and os.environ.get("GITHUB_REF")=="refs/tags/"+tag
          and re.fullmatch(r"v0\.11\.(?:0|[1-9][0-9]{0,2})",tag), "invalid release context")
    sha=os.environ["GITHUB_SHA"]
    check(api("/commits/"+tag)["sha"]==sha,"tag changed after approval")
    channel=Path("release/channel").read_text().strip()
    check(channel in ("preview","stable"),"invalid release channel")
    version=tag[1:]
    names={f"EasyTier-Orbit-{version}-Lite-Setup-x64.exe",f"EasyTier-Orbit-{version}-win-x64.zip",
           f"et-orbit-{version}-linux-amd64.tar.gz",f"et-orbit-node-{version}-linux-amd64.tar.gz",
           "THIRD-PARTY-NOTICES.zip",SOURCE,"hub-update.json",
           "relay-update.json","windows-update.json","SHA256SUMS"}
    files={p.name:p for p in (output/"public").iterdir()}
    check(set(files)==names,"unexpected public contents")
    def audit(release):
        check(release["tag_name"]==tag and release["prerelease"]==(channel=="preview"), "wrong release")
        present=set()
        for asset in release["assets"]:
            name=asset["name"]
            check(name in files and name not in present and asset["state"]=="uploaded"
                  and asset["size"]==files[name].stat().st_size and
                  asset["digest"]=="sha256:"+hashlib.sha256(files[name].read_bytes()).hexdigest(),
                  "existing attachment differs, refusing to overwrite")
            present.add(name)
        return names-present
    prior=[r for r in api("/releases?per_page=100") if r["tag_name"]==tag]
    check(len(prior)<=1,"ambiguous release")
    if prior:
        record=prior[0]
    else:
        record=api("/releases","POST",dict(tag_name=tag,target_commitish=sha,draft=True,
                    prerelease=channel=="preview",name=tag+" · "+Path("release/title").read_text(encoding="utf8").strip(),
                    body=Path(f"release/{tag}.md").read_text(encoding="utf8")))
    route="/releases/"+str(record["id"])
    missing=audit(record)
    if missing:
        check(record["draft"],"will not modify published assets")
        subprocess.run(["gh","release","upload",tag,"--repo",REPO,*[str(files[n]) for n in sorted(missing)]],
                       check=True,timeout=400)
    check(not audit(api(route)), "incomplete draft")
    check(api("/commits/"+tag)["sha"]==sha,"tag changed during upload")
    if record["draft"]:
        api(route,"PATCH",dict(draft=False,make_latest="false" if channel=="preview" else "true"))
    public=api("/releases/tags/"+tag)
    check(not public["draft"] and not audit(public),"public release verification failed")
    print("Published",public["html_url"])
    refresh(tag,output,channel)
    advance_candidate(tag, sha)


if __name__=="__main__":
    main(sys.argv[1],Path(sys.argv[2]))
