import os,sys,subprocess,base64,tempfile,hashlib,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent))
import publish as release
from stage import VERSION, SOURCE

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
        for n in [f"EasyTier-Orbit-{VERSION}-Lite-Setup-x64.exe",f"EasyTier-Orbit-{VERSION}-win-x64.zip",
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

    def test_wrong_tag_and_unexpected_file_never_open_draft(self):
        with patch.dict(os.environ,GITHUB_REF="refs/heads/main"),self.assertRaises(RuntimeError):
            release.main(self.tag,self.root)
        (self.public/"install-relay.sh").write_bytes(b"not a public attachment")
        with self.assertRaisesRegex(RuntimeError,"unexpected public"):
            release.main(self.tag,self.root)
        self.assertIsNone(self.record)


if __name__=="__main__":unittest.main()
