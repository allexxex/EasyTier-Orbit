import os,sys,subprocess,base64,tempfile,hashlib,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent))
import publish as release
from stage import VERSION, SOURCE, checksums, file_limit, verified, windows_names


class WindowsBuild(unittest.TestCase):
    def test_legacy_and_webview_installer_builds(self):
        with tempfile.TemporaryDirectory() as tmp:
            for version in ("0.11.9", "0.11.10", "0.11.100"):
                root = Path(tmp)/version
                root.mkdir()
                prefix = f"EasyTier-Orbit-{version}-"
                names = {prefix+"win-x64.zip"}
                if version == "0.11.9":
                    names.add(prefix+"Lite-Setup-x64.exe")
                else:
                    names.add(prefix+"Setup-x64.exe")
                for name in names:
                    (root/name).write_bytes(name.encode())
                checksums(root)
                self.assertEqual(set(verified(root,windows_version=version)), names)

    def test_mandatory_setup_and_exact_set(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            version = "0.11.10"
            setup = root/"EasyTier-Orbit-0.11.10-Setup-x64.exe"
            portable = root/"EasyTier-Orbit-0.11.10-win-x64.zip"
            for name in windows_names(version):
                (root/name).write_bytes(name.encode())
            for missing in (setup, portable):
                missing.unlink()
                checksums(root)
                with self.assertRaisesRegex(ValueError,"unexpected Windows"):
                    verified(root,windows_version=version)
                missing.write_bytes(missing.name.encode())
            for suffix in ("Full-Setup-x64.exe", "Lite-Setup-x64.exe"):
                extra = root/("EasyTier-Orbit-0.11.10-"+suffix)
                checksums(root)
                extra.write_bytes(b"wrong")
                with self.assertRaisesRegex(ValueError,"unlisted Windows"):
                    verified(root,windows_version=version)
                checksums(root)
                with self.assertRaisesRegex(ValueError,"unexpected Windows"):
                    verified(root,windows_version=version)
                extra.unlink()

    def test_only_current_webview_installer_gets_higher_limit(self):
        version = "0.11.10"
        name = "EasyTier-Orbit-0.11.10-Setup-x64.exe"
        self.assertEqual(file_limit(name,version),512*1024**2)
        self.assertEqual(file_limit(name,"0.11.11"),128*1024**2)
        self.assertEqual(file_limit(name.replace("Setup","Full-Setup"),version),128*1024**2)
        self.assertEqual(file_limit(name.replace("Setup","Lite-Setup"),version),128*1024**2)
        self.assertEqual(file_limit(name.replace("Setup-x64.exe","win-x64.zip"),version),128*1024**2)
        self.assertEqual(file_limit(name.replace("0.11.10","0.11.9"),"0.11.9"),128*1024**2)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/name).write_bytes(b"123")
            checksums(root)
            with patch("stage.file_limit",return_value=2), self.assertRaisesRegex(ValueError,"invalid artifact"):
                verified(root,windows_version=version)


class Publication(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.tag="v"+VERSION
        self.sha="a"*40
        self.record=None
        self.files={}
        self.public=self.root/'public'
        self.public.mkdir()
        (self.root/'scripts').mkdir()
        (self.root/'scripts/install-orbit.sh').write_bytes(f'VERSION = "{VERSION}"\n'.encode())
        (self.root/'scripts/install-relay.sh').write_bytes(b'fixture')
        self.refs=[]
        advance = patch.object(release, "advance_candidate")
        advance.start()
        self.addCleanup(advance.stop)
        for n in [*windows_names(VERSION),
                  f"et-orbit-{VERSION}-linux-amd64.tar.gz",f"et-orbit-node-{VERSION}-linux-amd64.tar.gz",
                  "THIRD-PARTY-NOTICES.zip",SOURCE,"hub-update.json",
                  "relay-update.json","windows-update.json","SHA256SUMS"]:
            (self.public/n).write_bytes(n.encode())
        for obj in [patch.dict(os.environ,GITHUB_REPOSITORY=release.REPO,GITHUB_REF='refs/tags/'+self.tag,GITHUB_SHA=self.sha),
                    patch.object(release,'api',self.api),patch.object(subprocess,'run',self.upload)]:
            obj.start()
            self.addCleanup(obj.stop)

    def upload(self,args,**kw):
        self.assertEqual(args[:4],['gh','release','upload',self.tag])
        for file in args[6:]:
            p=Path(file)
            self.record['assets'].append(dict(name=p.name,size=p.stat().st_size,state="uploaded",
                digest="sha256:"+hashlib.sha256(p.read_bytes()).hexdigest()))

    def api(self,path,method="GET",data=None):
        if path=='/commits/'+self.tag:return dict(sha=self.sha)
        if path.startswith('/releases?'):return [self.record] if self.record else []
        if path=='/releases' and method=='POST':
            self.record={**data,'assets':[],'id':33,'html_url':'fixture'}
            return self.record
        if path=='/releases/33':
            if method=='PATCH':
                self.assertEqual(len(self.record["assets"]),10)
                self.record.update(data)
            return self.record
        if path=='/releases/tags/'+self.tag:return self.record
        if path=='/git/ref/heads/main':return dict(object=dict(sha="prior"))
        if path=='/git/commits/prior':return dict(tree=dict(sha="old"))
        if path.startswith('/contents/scripts/'):return dict(content=base64.b64encode(b'VERSION = "0.11.6"\n'))
        if path=='/git/trees':
            self.assertIs(self.record["draft"],False)
            self.files={item["path"]:item["content"] for item in data["tree"]}
            return dict(sha="new")
        if path=='/git/commits':
            self.assertEqual(data['parents'],['prior'])
            return dict(sha="refresh")
        if path=='/git/refs/heads/main':
            self.refs.append(data)
            return {}
        self.fail(path)

    def test_only_verified_assets_then_nonforced_homepage_refresh(self):
        release.main(self.tag,self.root)
        self.assertEqual(self.refs,[dict(sha="refresh",force=False)])
        self.assertIn("scripts/install-relay.sh",self.files)
        self.assertIn("README.en.md", self.files)
        self.assertIn(f"et-orbit-{VERSION}-linux-amd64",self.files["docs/INSTALL.zh-CN.md"])
        self.assertIn("0.11.0 双端口",self.files["docs/INSTALL.zh-CN.md"])
        readme=self.files["README.md"]
        self.assertIn("/releases/download/"+self.tag+"/",readme)
        self.assertIn("v0.11.6 及更早版本",readme)
        self.assertNotIn("et-orbit-0.11.6-linux-amd64",readme)
        self.assertNotIn("## 开发进度",readme)
        self.assertEqual(len([s for s in readme.splitlines() if s.startswith("curl ")]),2)
        self.record['assets'][0]['digest']='wrong'
        with self.assertRaisesRegex(RuntimeError,'existing attachment differs'):
            release.main(self.tag,self.root)
        self.assertEqual(len(self.refs),1)

    def test_download_links_track_the_next_version_in_both_languages(self):
        legacy = "/releases/download/v0.11.9/EasyTier-Orbit-0.11.9-Lite-Setup-x64.exe"
        self.assertEqual(release.update_references(legacy, "v0.11.10", "preview"),
                         "/releases/download/v0.11.10/EasyTier-Orbit-0.11.10-Setup-x64.exe\n")
        for text in ("下载", "Download"):
            old = "https://github.com/allexxex/EasyTier-Orbit/releases/download/v0.11.10/"
            lines = [f"[{text}]({old}{n})" for n in sorted(windows_names("0.11.10"))]
            updated = release.update_references("\n".join(lines+["Keep v0.11.8"]), "v0.11.11", "preview")
            for name in windows_names("0.11.11"):
                self.assertIn(f"/download/v0.11.11/{name}",updated)
            self.assertIn("Keep v0.11.8",updated)

    def test_missing_installers_or_oversize_never_open_draft(self):
        for name in windows_names(VERSION):
            current=self.public/name
            data=current.read_bytes()
            current.unlink()
            with self.assertRaisesRegex(RuntimeError,"unexpected public"):
                release.main(self.tag,self.root)
            current.write_bytes(data)
        with patch.object(release,"file_limit",return_value=1), self.assertRaisesRegex(RuntimeError,"invalid public"):
            release.main(self.tag,self.root)
        self.assertIsNone(self.record)

    def test_wrong_tag_and_unexpected_file_never_open_draft(self):
        with patch.dict(os.environ,GITHUB_REF="refs/heads/main"),self.assertRaises(RuntimeError):
            release.main(self.tag,self.root)
        (self.public/"install-relay.sh").write_bytes(b"not a public attachment")
        with self.assertRaisesRegex(RuntimeError,"unexpected public"):
            release.main(self.tag,self.root)
        self.assertIsNone(self.record)


if __name__=="__main__":unittest.main()
