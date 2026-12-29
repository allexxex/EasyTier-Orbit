"""Build the Orbit third-party inventory from local caches only. Python 3.11+."""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tarfile
import tomllib
import zipfile


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TOOLS = ROOT / ".tools"
DESKTOP = ROOT / "desktop" / "src-tauri"
ARCHIVE = "THIRD-PARTY-NOTICES.zip"
TARGET = "x86_64-pc-windows-msvc"
EXT = ".exe" if os.name == "nt" else ""
NOTICE = re.compile(r"^(?:licen[cs]e|copying|copyright|notice|third[-_ ]?party|authors|patents|unlicense|ofl|credits)(?:$|[._ -])", re.I)
EXCLUDED = {".go", ".rs", ".js", ".ts", ".png", ".svg", ".zip", ".gz", ".xml", ".json", ".py"}
COLUMNS = ("ecosystem", "name", "version", "consumer", "scope", "relationship",
           "declared_or_identified_license", "license_evidence", "notice_directory",
           "reference_texts", "source", "source_sha256", "declared_authors")


def require(condition, msg):
    if not condition:
        raise ValueError(msg)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def csv_bytes(rows):
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\n")
    for row in rows:
        # Avoid interpreting scoped npm names or author fields as formulas.
        writer.writerow(["'" + x if x.startswith(("=", "+", "-", "@")) else x for x in row])
    return out.getvalue().encode("utf-8-sig")


def is_notice(name):
    return bool(NOTICE.match(name)) and Path(name).suffix.lower() not in EXCLUDED


def command(args, env, cwd):
    return subprocess.check_output(args, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                   encoding="utf-8", timeout=180)


def tool(name, preferred):
    return str(preferred) if preferred.is_file() else shutil.which(name) or name


def local_env():
    env = os.environ.copy()
    for key, sub in (("CARGO_HOME", "cargo"), ("RUSTUP_HOME", "rustup")):
        if (TOOLS / sub).is_dir():
            env[key] = str(TOOLS / sub)
    env.update(GOOS="linux", GOARCH="amd64", CGO_ENABLED="0", GOPROXY="off",
               GOTOOLCHAIN="local", GOSUMDB="off", CARGO_NET_OFFLINE="true",
               RUSTUP_NO_UPDATE_CHECK="1", GIT_TERMINAL_PROMPT="0")
    rust_dir = Path(env.get("RUSTUP_HOME", Path.home()/".rustup")) / "toolchains" / ("stable-" + TARGET)
    if (rust_dir / "bin").is_dir():
        env["PATH"] = str(rust_dir / "bin") + os.pathsep + env["PATH"]
    return env, rust_dir / "bin"


class Materials:
    def __init__(self):
        self.files = {}
        self.rows = []

    def put(self, key, data):
        require(PurePosixPath(key).as_posix() == key and ".." not in key.split("/")
                and re.fullmatch(r"[A-Za-z0-9@_][A-Za-z0-9_.+ @/-]*", key), "invalid archive path")
        if isinstance(data, str):
            data = data.encode()
        require(data and (key not in self.files or self.files[key] == data), "duplicate or empty " + key)
        require(str(ROOT).encode() not in data and str(ROOT).replace("\\", "/").encode() not in data
                and not re.search(rb"(?i)[a-z]:[\\/]users[\\/]|-----BEGIN [^\n]*PRIVATE KEY-----", data),
                "local path or secret marker in " + key)
        self.files[key] = data

    def add(self, ecosystem, name, version, consumer, scope, relationship, license_id,
            evidence, directory, references="", source="", source_hash="", authors=""):
        self.rows.append((ecosystem, name, version, consumer, scope, relationship, license_id,
                          evidence, directory, references, source, source_hash, authors))

    def copy_root(self, folder, prefix):
        names = []
        for f in sorted(folder.iterdir()):
            if f.is_file() and is_notice(f.name):
                require(not f.is_symlink(), "unexpected symlink")
                self.put(prefix + "/" + f.name, f.read_bytes())
                names.append(f.name)
        require(names, "no notices for " + prefix)


def frontend(m):
    packages = {}
    for project in ("web","desktop"):
        base = ROOT / project
        modules = (base / "node_modules").resolve()
        lock = (base / "pnpm-lock.yaml").read_text("utf-8").split("\nsnapshots:")[0]
        package = json.loads((base / "package.json").read_text("utf-8"))
        direct = set(package["dependencies"])
        pending = [(modules, name) for name in direct]
        visited = set()
        while pending:
            owner, name = pending.pop()
            folder = (owner / name).resolve(strict=True)
            require(folder.is_relative_to(modules), "package outside dependency tree")
            if folder in visited:
                continue
            visited.add(folder)
            item = json.loads((folder / "package.json").read_text("utf-8"))
            version = item["version"]
            require(item["name"] == name and
                    re.search(r"(?m)^  '?" + re.escape(name+"@"+version) + r"'?:\s*$", lock),
                    "pnpm lock mismatch " + name)
            prefix = f"npm/{name}-{version}"
            m.copy_root(folder, prefix)
            user = "web" if project == "web" else "desktop-ui"
            key = (name, version, item["license"], prefix)
            packages.setdefault(key, {})[user] = "direct" if name in direct else "transitive"
            parent = next(x for x in folder.parents if x.name == "node_modules")
            deps = set(item.get("dependencies", {}))
            for group in ("optionalDependencies","peerDependencies"):
                for dep in item.get(group, {}):
                    if group == "peerDependencies" and item.get("peerDependenciesMeta", {}).get(dep,{}).get("optional"):
                        continue
                    if (parent / dep).is_dir():
                        deps.add(dep)
            pending.extend((parent, dep) for dep in deps)
    for (name, version, license_id, prefix), users in packages.items():
        m.add("npm",name,version," + ".join(sorted(users)),"production graph",
              " + ".join(sorted(set(users.values()))),license_id,"package",prefix,
              source=f"https://www.npmjs.com/package/{name}/v/{version}")


def backend(m,env):
    go = tool("go", TOOLS / "go" / "bin" / ("go" + EXT))
    cwd = ROOT / "backend"
    direct = {a["Path"] for a in json.loads(command([go,"mod","edit","-json"],env,cwd))["Require"]
              if not a.get("Indirect")}
    goroot = Path(command([go,"env","GOROOT"],env,cwd).strip())
    version = command([go,"env","GOVERSION"],env,cwd).strip()
    modules = {}
    for binary in ("et-rooms","orbit-edge"):
        data = command([go,"list","-mod=readonly","-deps","-f",
                        "{{if .Module}}{{.Module.Path}}|{{.Module.Version}}|{{.Module.Dir}}{{end}}",
                        "./cmd/" + binary],env,cwd)
        for line in set(data.splitlines()):
            if line and not line.startswith("etrooms|"):
                modules.setdefault(tuple(line.split("|")),set()).add(binary)
    for (name,ver,folder), users in modules.items():
        require(ver.startswith("v") and folder, "unexpected non-versioned Go dependency")
        prefix = "go/" + name + "-" + ver
        m.copy_root(Path(folder),prefix)
        data = m.files[prefix+"/LICENSE"].lower()
        if b"permission is hereby granted" in data:
            lic = "MIT"
        else:
            require(b"redistribution and use" in data and b"endorse" in data,"review Go license for " + name)
            lic = "BSD-3-Clause"
        m.add("go",name,ver," + ".join(sorted(users)),"linux/amd64",
              "direct" if name in direct else "transitive",lic,"package",prefix,
              source=f"https://pkg.go.dev/{name}@{ver}")
    for key in ("LICENSE", "PATENTS"):
        m.put("stdlib/go/"+key, (goroot / key).read_bytes())
    for f in (goroot/"src"/"vendor").rglob("*"):
        if f.is_file() and is_notice(f.name):
            m.put("stdlib/go/" + f.relative_to(goroot / "src").as_posix(),f.read_bytes())
    m.add("stdlib","Go",version,"et-rooms + orbit-edge","linux/amd64","runtime",
          "BSD-3-Clause + bundled notices","toolchain","stdlib/go",source="https://go.dev/dl/")


def cargo_tree(cargo,env,edges):
    lines = command([cargo,"tree","--frozen","--target",TARGET,"--edges",edges,
                     "--format","{p}|{l}","--prefix","depth"],env,DESKTOP).splitlines()
    require(lines and lines[0].startswith("0easytier-orbit v"), "wrong desktop package")
    result = {}
    for line in lines[1:]:
        mt = re.fullmatch(r"([0-9]+)([A-Za-z_-][a-zA-Z0-9_-]*) v([0-9A-Za-z.+-]+)(?: \(proc-macro\))?\|(.*?)(?: \(\*\))?", line)
        require(bool(mt), "unrecognized cargo tree row")
        key = mt[2],mt[3]
        prior = result.get(key,(mt[4],False))
        require(prior[0] == mt[4] and mt[4], "ambiguous license for " + mt[2])
        result[key] = mt[4],prior[1] or mt[1] == "1"
    return result


WEBVIEW = "0659b741bde6348d4c4a6ec4ceb9af50e3d0048ed9cd3c8659bccbb61fde55ee"


def webview_notices(m):
    prefix = "nuget/Microsoft.Web.WebView2-1.0.3650.58"
    for key, digest in (
        ("LICENSE","0af8f1b807512aae39c2ac1aa4d0cae65cabecb6fd554b8439a5162a0d6eca55"),
        ("NOTICE","106423785c5b7eba0a8e61d1837f2132e9c828e20ad530f565d981c1df60dd90"),
    ):
        data = (HERE/"vendor"/("webview2-"+key+".txt")).read_bytes()
        require(sha(data)==digest, "WebView2 notice mismatch")
        m.put(prefix+"/"+key+".txt",data)
    m.put(prefix+"/WebView2LoaderStatic.sha256", WEBVIEW+"  x64/WebView2LoaderStatic.lib\n")
    m.add("nuget","Microsoft.Web.WebView2","1.0.3650.58","desktop","WebView2LoaderStatic.lib (x64)","transitive",
          "Microsoft WebView2 SDK terms","package",prefix,
          source="https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.3650.58")


def rust(m,env,bin_dir):
    cargo = tool("cargo",bin_dir/("cargo"+EXT))
    rustc = tool("rustc",bin_dir/("rustc"+EXT))
    crates = cargo_tree(cargo,env,"normal,build")
    normal = cargo_tree(cargo,env,"normal,no-proc-macro")
    require(set(normal) <= set(crates),"inconsistent Cargo resolution")
    pkg = tomllib.loads((DESKTOP/"Cargo.lock").read_text("utf-8"))["package"]
    locked = {(v["name"],v["version"]):v["checksum"] for v in pkg if "checksum" in v}
    cache = Path(env.get("CARGO_HOME",Path.home()/".cargo"))/"registry"/"cache"
    upstream = json.loads((HERE/"vendor/upstream.json").read_text("utf-8"))
    provenance = [("crate","commit","archive_path","source","sha256")]
    fallback = {"convert_case-0.4.0", "fxhash-0.2.1", "mac-0.1.1", "siphasher-0.3.11"}
    for (name,ver), (license_id,direct) in sorted(crates.items()):
        tag = name + "-" + ver
        prefix = "cargo/" + tag
        checksum = locked[name,ver]
        matches = [p for p in cache.glob("index.crates.io-*/"+tag+".crate")
                   if sha(p.read_bytes()) == checksum]
        require(matches, "missing or incorrect crate " + tag)
        path = matches[0]
        texts = {}
        meta, vcs = {}, {}
        with tarfile.open(path,"r:gz") as archive:
            for entry in archive:
                require(entry.name.startswith(tag+"/") and ".." not in entry.name.split("/"),"crate layout")
                if not entry.isfile():
                    continue
                short = entry.name[len(tag)+1:]
                if is_notice(PurePosixPath(short).name):
                    texts[short] = archive.extractfile(entry).read()
                if name == "webview2-com-sys" and short=="x64/WebView2LoaderStatic.lib":
                    require(sha(archive.extractfile(entry).read())==WEBVIEW, "WebView2 SDK version mismatch")
                    webview_notices(m)
                if short == "Cargo.toml":
                    meta = tomllib.loads(archive.extractfile(entry).read().decode())["package"]
                    require(meta["name"]==name and meta["version"]==ver and meta["license"]==license_id,
                            "Cargo metadata mismatch for "+tag)
                if short == ".cargo_vcs_info.json":
                    vcs = json.loads(archive.extractfile(entry).read())
                if tag == "fxhash-0.2.1" and short == "lib.rs":
                    header = archive.extractfile(entry).read().splitlines(keepends=True)[:9]
                    require(b"Copyright" in header[0] and all(ln.startswith(b"//") for ln in header), "fxhash header")
                    m.put(prefix+"/header.txt",b"".join(header))
                if tag == "mac-0.1.1" and short == "README.md":
                    doc = archive.extractfile(entry).read()
                    m.put(prefix+"/README-license.txt",doc[doc.index(b"## License"):])
        require(meta, "missing Cargo.toml " + tag)
        for filename, data in texts.items():
            m.put(prefix+"/"+filename,data)
        authors = ", ".join(re.sub(r"\s*<[^>]+>", "", a) for a in meta.get("authors",[]))
        evidence = "package"
        references = []
        if tag in upstream:
            evidence = "package + upstream commit" if texts else "upstream commit"
            commit = vcs.get("git",{}).get("sha1","")
            repo = meta["repository"].rstrip("/").removesuffix(".git").removeprefix("https://github.com/")
            require(re.fullmatch("[0-9a-f]{40}",commit) and upstream[tag], "missing upstream data for "+tag)
            for filename, record in sorted(upstream.pop(tag).items()):
                require(is_notice(filename) and re.fullmatch(r"[A-Za-z0-9_.-]+",filename), "bad upstream path")
                url = f"https://raw.githubusercontent.com/{repo}/{commit}/{filename}"
                require(record["url"] == url, "upstream commit mismatch for "+tag)
                data = (HERE/"vendor/upstream"/commit/filename).read_bytes()
                require(sha(data) == record["sha256"], "upstream text mismatch for "+tag)
                archived = prefix+"/upstream/"+filename
                m.put(archived,data)
                provenance.append((tag,commit,archived,url,sha(data)))
        elif not any(len(v)>700 for v in texts.values()) or (name == "brotli" and "BSD" in license_id):
            require(tag in fallback, "review missing license for "+tag)
            fallback.remove(tag)
            evidence = "metadata + reference"
            if "Apache" in license_id:
                references.append("stdlib/rust/licenses/Apache-2.0.txt")
            if "MIT" in license_id:
                references.append("references/MIT-terms.txt")
            require(references, "no reference for "+tag)
            detail = [tag, "Declared license: "+license_id, "Source: "+meta.get("repository",""),
                      "Declared authors: "+(authors or "not present in Cargo.toml"),
                      "No full standalone license text in this crate. See dependencies.csv for references."]
            m.put(prefix+"/metadata.txt","\n".join(detail)+"\n")
        if license_id == "MPL-2.0":
            m.put("sources/"+tag+".crate",path.read_bytes())
        m.add("cargo",name,ver,"desktop", "normal" if (name,ver) in normal else "build or proc macro",
              "direct" if direct else "transitive",license_id,evidence,prefix," | ".join(references),
              f"https://crates.io/crates/{name}/{ver}",checksum,authors)
    require(not upstream and not fallback, "stale license manifest")
    m.put("upstream.csv",csv_bytes(provenance))
    version = command([rustc,"--version"],env,DESKTOP).strip().split()[1]
    docs = Path(command([rustc,"--print","sysroot"],env,DESKTOP).strip())/"share/doc/rust"
    m.put("stdlib/rust/COPYRIGHT-library.html",(docs/"COPYRIGHT-library.html").read_bytes())
    for p in (docs/"licenses").glob("*.txt"):
        m.put("stdlib/rust/licenses/"+p.name,p.read_bytes())
    mit = (docs/"licenses/MIT.txt").read_text("utf-8")
    m.put("references/MIT-terms.txt", "Reference only. See the package's own attribution.\n\n" +
          mit[mit.index("Permission is hereby granted"):])
    m.add("stdlib","Rust",version,"desktop",TARGET,"runtime","MIT OR Apache-2.0 + bundled notices",
          "toolchain","stdlib/rust",source="https://www.rust-lang.org/")
    for row in m.rows:
        for link in filter(None,row[9].split(" | ")):
            require(link in m.files,"missing referenced text " + link)


def bundle(m):
    require(len({x[:3] for x in m.rows})==len(m.rows), "duplicate package")
    m.put("dependencies.csv",csv_bytes([COLUMNS,*sorted(m.rows)]))
    m.put("README.md",(HERE / "README.md").read_bytes())
    m.put("SHA256SUMS","".join(f"{sha(v)}  {k}\n" for k,v in sorted(m.files.items())))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf,"w") as archive:
        for name,data in sorted(m.files.items()):
            z = zipfile.ZipInfo(name,(1980,1,1,0,0,0))
            z.external_attr = 0o100644 << 16
            z.create_system = 3
            archive.writestr(z,data,compress_type=zipfile.ZIP_DEFLATED,compresslevel=9)
    with zipfile.ZipFile(buf) as archive:
        require(archive.testzip() is None and len(archive.namelist()) == len(m.files),"corrupted ZIP")
        require(all(archive.read(k)==v for k,v in m.files.items()),"content mismatch")
    return buf.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check",action="store_true",help="compare archived data without writing")
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--v080",action="store_true",help="separate 0.8.0 inventory, leaving older installers reproducible")
    target.add_argument("--desktop", action="store_true", help="inventory for the current desktop package version")
    args = parser.parse_args()
    m = Materials()
    env, bin_dir = local_env()
    frontend(m)
    backend(m,env)
    rust(m,env,bin_dir)
    data = bundle(m)
    outputs = {ARCHIVE:data, "dependencies.csv":m.files["dependencies.csv"],
               "SHA256SUMS":f"{sha(data)}  {ARCHIVE}\n".encode("ascii")}
    dest = HERE/"0.8.0" if args.v080 else HERE
    if args.desktop:
        version = json.loads((DESKTOP.parent / "package.json").read_text(encoding="utf-8"))["version"]
        require(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version), "invalid desktop version")
        dest = HERE/version
    require(dest.resolve() == dest, "linked output directory")
    if not args.check:
        dest.mkdir(exist_ok=True)
    for name,content in outputs.items():
        target = dest/name
        require(target.resolve() == target, "linked output file")
        if args.check:
            require(target.read_bytes()==content,"regenerate "+name)
        else:
            target.write_bytes(content)
    print("PASS",sha(data),ARCHIVE,"packages",len(m.rows),"files",len(m.files))


if __name__=="__main__":
    main()
