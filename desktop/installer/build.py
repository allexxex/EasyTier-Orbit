"""Build and verify an offline x64 test installer. Never runs setup or a guest."""
import argparse
import ctypes
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import struct
import subprocess
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
DESKTOP = HERE.parent
ROOT = DESKTOP.parent
TOOLS = ROOT / ".tools"
NSIS = TOOLS/"rooms-packaging/nsis-3.11.zip"
SEVEN = TOOLS/"orbit-vm/7z/7z.exe"
APP = DESKTOP/"src-tauri/target/orbit-release/release/easytier-orbit.exe"
VERSION = "0.8.0"
NAME = f"EasyTier-Orbit-{VERSION}-Setup-x64.exe"
LITE_NAME = f"EasyTier-Orbit-{VERSION}-Lite-Setup-x64.exe"
LEGACY = HERE/"upgrade-0.7.3.sha256"
LEGACY_DIGEST = "463d2aeedbd9e1450b946c240e1f9ec6f47851183b7a00975d51945bdc02fe3b"
OUT = DESKTOP/"release"/VERSION/"local-only"
CORE = DESKTOP/"src-tauri/core"
PF = Path("C:/Program Files (x86)")
WEB = PF/"Microsoft/EdgeWebView/Application/159.0.4402.78"
VC = PF/"Microsoft Visual Studio/2022/BuildTools/VC"
TOOLS_VC = VC/"Tools/MSVC/14.44.35207"
SDK = PF/"Windows Kits/10"
SDK_VERSION = "10.0.26100.0"
REDIST = VC/"Redist/MSVC/14.44.35112/x64/Microsoft.VC143.CRT"
WEB_HASH = "b44903a17bee4aa2937583a2e285b72b308de1075cb7f67b684ac13b4f0cf72e"
PIN = {
    "core/easytier-core.exe":"e0b4c1fdb1041e179235451ad6433d691e4b2978e87e8c762db48cb7baa747a9",
    "core/Packet.dll":"c7c03a87eac7243ccbe331554624b18803010b740e311fc8cfddb573096eacac",
    "core/wintun.dll":"e5da8447dc2c320edc0fc52fa01885c103de8c118481f683643cacc3220dafce",
    "vcruntime140.dll":"d5e4d9a3e835fa679450145d6a7d94e36573a509317111904d9b3712c30d9066",
    "vcruntime140_1.dll":"1f2d41c4aa5db0bc33ebf7b66d72943a817d7ce6cbe880502a9403823633093f",
}
PIN_TOOLS = {
    NSIS:"c7d27f780ddb6cffb4730138cd1591e841f4b7edb155856901cdf5f214394fa1",
    SEVEN:"dc0493429fe28136fcb177a0e77c9875cbb3b0bff5f2f8eeba4df302e98cef76",
    SEVEN.with_suffix(".dll"):"500db9eb17f3c21b729ba41dd02ecfe1823da05028c7e4ba129084cc74cc364e",
}


def require(test, msg):
    if not test:
        raise ValueError(msg)


def digest(path):
    require(path.is_file() and path.resolve() == path and not path.is_symlink(), "missing or linked: "+path.name)
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def version(path, machine):
    with path.open("rb") as f:
        f.seek(60)
        f.seek(struct.unpack("<I",f.read(4))[0])
        require(f.read(6) == b"PE\0\0"+struct.pack("<H",machine), "architecture")
    api = ctypes.WinDLL("version.dll")
    size = api.GetFileVersionInfoSizeW(str(path),None)
    require(0 < size < 1024*1024, "no version")
    data = ctypes.create_string_buffer(size)
    require(api.GetFileVersionInfoW(str(path),0,size,data), "invalid version")
    info = ctypes.c_void_p()
    length = ctypes.c_uint()
    require(api.VerQueryValueW(data,"\\",ctypes.byref(info),ctypes.byref(length)) and length.value>=24,"missing version")
    fields=struct.unpack("<6I",ctypes.string_at(info,24))
    require(fields[0] == 0xFEEF04BD, "version signature")
    return ".".join(str(i) for i in (fields[4]>>16,fields[4]&65535,fields[5]>>16))


def toolcheck():
    for path, expected in PIN_TOOLS.items():
        require(digest(path)==expected,"tool changed: "+path.name)


def require_installed(binary):
    for token in ("requireAdministrator","EasyTierOrbit07Desktop","WEBVIEW2_BROWSER_EXECUTABLE_FOLDER",
                  "--remove-service"):
        require(token.encode() in binary or token.encode("utf-16-le") in binary,
                "missing installed build marker: "+token)


def runtime_files():
    require(WEB.resolve()==WEB,"runtime link")
    runtime={}
    for directory,children,names in os.walk(WEB, followlinks=False):
        for child in children:
            p=Path(directory,child)
            require(p.resolve()==p and not p.is_symlink(),"linked directory")
        for name in names:
            path=Path(directory,name)
            runtime[path.relative_to(WEB).as_posix()]=(path,digest(path))
    manifest = "".join(f"{runtime[k][1]}  {k}\n" for k in sorted(runtime)).encode()
    require(len(runtime)==921 and hashlib.sha256(manifest).hexdigest()==WEB_HASH,"WebView2 runtime changed")
    return {"Runtime/"+name:record for name,record in runtime.items()}


def inputs(lite=False):
    require(version(APP,0x8664)==VERSION,"expected v"+VERSION+" release binary")
    require_installed(APP.read_bytes())
    src = (DESKTOP/"src-tauri/src/engine.rs").read_text(encoding="utf8")
    files = {"easytier-orbit.exe":(APP,digest(APP))}
    for name,expected in PIN.items():
        core = name.startswith("core/")
        path=(CORE if core else REDIST)/Path(name).name
        require(digest(path)==expected and (not core or expected in src),"wrong pinned file: "+name)
        files[name]=(path,expected)
    if not lite:
        files.update(runtime_files())
    notices = ROOT/"release/materials"/VERSION/"THIRD-PARTY-NOTICES.zip"
    expected = digest(notices)
    require(expected+"  "+notices.name in (notices.parent/"SHA256SUMS").read_text().splitlines(),"notices")
    files["notices/"+notices.name]=(notices,expected)
    # Resolve pnpm package links inside node_modules, then pin their contents.
    # A clean build must not need a local unpacked copy of a previous release.
    modules = DESKTOP/"node_modules"
    require(modules.resolve()==modules,"linked dependency root")
    for name, source, expected in (
        ("vue.txt","vue/LICENSE","1bb85cc9b13b81ef41c81c51866172fc345e0503c86726a6755b796590b70175"),
        ("lucide-vue.txt","@lucide/vue/LICENSE","b495047bd93a9b06913511076f504daba17d5bbeb3e0650f3bb53a4220329c57"),
        ("fontsource-variable-inter.txt","@fontsource-variable/inter/LICENSE","3b0a5fca3d17942cde889069889dedbbbd075e9b599968c82a95f4d944e9b345"),
        ("tauri-api-MIT.txt","@tauri-apps/api/LICENSE_MIT","9dd42ea92cff2ede5cd477cbfcce051b2d0115c0ac7f368ee88cb545055dff1d"),
        ("tauri-api-APACHE.txt","@tauri-apps/api/LICENSE_APACHE-2.0","0d542e0c8804e39aa7f37eb00da5a762149dc682d7829451287e11b938e94594"),
    ):
        path=(modules/source).resolve(strict=True)
        require(path.is_relative_to(modules) and digest(path)==expected,"notice mismatch: "+name)
        files["notices/"+name]=(path,expected)
    return files


def legacy_manifest():
    # This inventory was extracted and checked against the accepted 0.7.3
    # installer. Never infer upgrade trust from a machine's installed files.
    raw = LEGACY.read_bytes().replace(b"\r\n", b"\n")
    require(hashlib.sha256(raw).hexdigest()==LEGACY_DIGEST,"legacy inventory changed")
    records = {}
    for line in raw.decode("ascii").splitlines():
        checksum,name = line.split("  ",1)
        require(name not in records and re.fullmatch(r"[0-9a-f]{64}",checksum),"legacy record")
        records[name] = checksum
    require(len(records)==933,"legacy inventory incomplete")
    return records


def render(work,files,lite=False):
    paths=set()
    directories=set()
    cxx=[]
    nsis=[]
    total=0
    previous=None
    for name,(source,dg) in sorted(files.items()):
        rel=PurePosixPath(name)
        require(re.fullmatch(r"[A-Za-z0-9_ /+.-]+",name) and not rel.is_absolute() and
                rel.as_posix()==name and ".." not in rel.parts and name.casefold() not in paths and
                not any(x in str(source) for x in '"$\r\n'),"unsafe or duplicate filename: "+name)
        require(re.fullmatch("[0-9a-f]{64}",dg),"hash")
        paths.add(name.casefold())
        directories.update(str(Path(p)) for p in rel.parents if p.name)
        total+=source.stat().st_size
        if previous!=rel.parent:
            previous=rel.parent
            suffix = "\\"+str(Path(previous)) if previous.name else ""
            nsis.append('SetOutPath "$INSTDIR.'+VERSION+'.installing'+suffix+'"')
        nsis.append('File "/oname='+rel.name+'" "'+str(source)+'"')
        cxx.append('    {LR"('+str(Path(rel))+')", "'+dg+'"},')
    header=["static const wchar_t* directories[] = {"]+[
        '    LR"('+d+')",' for d in sorted(directories)
    ]+["};","static const Record records[] = {"]+cxx+["};"]
    legacy=legacy_manifest()
    legacy_dirs={str(Path(parent)) for name in legacy for parent in PurePosixPath(name).parents if parent.name}
    header+=["static const wchar_t* old_dirs[] = {"]+[
        '    LR"('+d+')",' for d in sorted(legacy_dirs)
    ]+["};","static const Record old_files[] = {"]+[
        '    {LR"('+str(Path(name))+')", "'+checksum+'"},' for name,checksum in legacy.items()
    ]+["};",f'static constexpr auto current_version=L"{VERSION}";',
       f'static constexpr DWORD installed_kib={(total+1023)//1024};',
       'static constexpr bool lite='+str(lite).lower()+';']
    (work/"payload.inc").write_text("\n".join(header)+"\n",encoding="ascii")
    (work/"files.nsh").write_text("\n".join(nsis)+"\n",encoding="utf-8-sig")
    (work/"sizes.nsh").write_text(("!define LITE\n" if lite else "")+
                                  "!define TOTAL_KIB "+str((total+1023)//1024)+"\n",encoding="ascii")
    return total


def run(args, work, **kwargs):
    result=subprocess.run([str(arg) for arg in args],cwd=work,check=False,timeout=420,
                          stdin=subprocess.DEVNULL,capture_output=True,creationflags=subprocess.CREATE_NO_WINDOW,**kwargs)
    if result.returncode:
        raise RuntimeError((result.stdout+result.stderr).decode("utf8","replace")[-1600:])
    return result.stdout


def compile_installer(work, files, lite=False):
    render(work,files,lite)
    env=os.environ.copy()
    for key in ("CL","_CL_","LINK","_LINK_","NSISDIR","NSISCONFDIR"):
        env.pop(key,None)
    env["INCLUDE"]=os.pathsep.join(map(str,[TOOLS_VC/"include"]+
         [SDK/"Include"/SDK_VERSION/k for k in ("um","ucrt","shared")]))
    env["LIB"]=os.pathsep.join(map(str,[TOOLS_VC/"lib/x64"]+
         [SDK/"Lib"/SDK_VERSION/k/"x64" for k in ("um","ucrt")]))
    cl=TOOLS_VC/"bin/Hostx64/x64/cl.exe"
    shutil.copyfile(HERE/"guard.cpp",work/"guard.cpp")
    shutil.copyfile(HERE/"upgrade.inc",work/"upgrade.inc")
    run([cl,"/nologo","/MT","/EHsc","/O2","/W4","/WX","/std:c++17","/utf-8","/Fe:OrbitGuard.exe",
         "guard.cpp","/link","/SUBSYSTEM:WINDOWS","/ENTRY:wmainCRTStartup","/Brepro","/DYNAMICBASE","/NXCOMPAT","advapi32.lib","bcrypt.lib",
         "shell32.lib","ole32.lib","uuid.lib"],work,env=env)
    with zipfile.ZipFile(NSIS) as z:
        z.extractall(work)
    shutil.copyfile(DESKTOP/"src-tauri/icons/icon.ico",work/"orbit.ico")
    shutil.copyfile(HERE/"setup.nsi",work/"setup.nsi")
    report=run([work/"nsis-3.11/makensis.exe","/NOCONFIG","/V2","/INPUTCHARSET","UTF8","setup.nsi"],work,env=env)
    if report.strip():
        print(report.decode("utf8","replace")[-680:],flush=True)
    return work/"OrbitOffline.exe"


def inspect(path, files):
    require(version(path,0x14c)==VERSION,"NSIS launcher version")
    report=run([SEVEN,"l","-slt","-sccUTF-8",path],path.parent).decode("utf8")
    require("Type = Nsis" in report,"setup format")
    paths=re.findall(r"^Path = (.+)$",report.replace("\r",""),re.M)
    prefix="$INSTDIR."+VERSION+".installing\\"
    require(paths.count(prefix+"Uninstall.exe")==1 and
            paths.count(r"$PLUGINSDIR\OrbitGuard.exe")==1,"missing setup component")
    expected = [prefix+str(Path(name)) for name in sorted(files)]
    actual = [k for k in paths[1:] if not k.startswith("$PLUGINSDIR\\") and k!=prefix+"Uninstall.exe"]
    require(actual==expected,"unexpected installer entries or order")
    # Stream the installed payload out of the NSIS archive. Never install or
    # run an executable to check package contents, or unpack the runtime to disk.
    with subprocess.Popen([str(SEVEN),"x","-so","-bsp0","-bse2",str(path),prefix+"*",
                           "-x!"+prefix+"Uninstall.exe"],stdout=subprocess.PIPE,stdin=subprocess.DEVNULL,
                          cwd=path.parent,creationflags=subprocess.CREATE_NO_WINDOW) as seven:
        for name in sorted(files):
            source,expected_hash=files[name]
            remaining=source.stat().st_size
            state=hashlib.sha256()
            while remaining:
                block=seven.stdout.read(min(1048576,remaining))
                require(block,"missing archive data: "+name)
                state.update(block)
                remaining-=len(block)
            require(state.hexdigest()==expected_hash,"archive digest: "+name)
        require(not seven.stdout.read(1) and seven.wait(timeout=15)==0,"extra or unreadable archive data")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lite",action="store_true",help="use the existing machine WebView2 runtime")
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--compiler-check",action="store_true",help="compile and discard a non-release test fixture")
    mode.add_argument("--check",action="store_true",help="verify the local setup without running it")
    args=parser.parse_args()
    toolcheck()
    name=LITE_NAME if args.lite else NAME
    target=OUT/name
    sha=OUT/(name+".sha256")
    if args.check:
        files=inputs(args.lite)
        require(sha.read_text(encoding="ascii")==digest(target)+"  "+name+"\n","digest mismatch")
        inspect(target,files)
        print("PASS installer",digest(target))
        return
    with tempfile.TemporaryDirectory(prefix="orbit-build-",dir=TOOLS) as tmp:
        work=Path(tmp)
        if args.compiler_check:
            probe=HERE/"guard.cpp"
            files={"core/fixture.txt":(probe,digest(probe))}
        else:
            require(OUT.resolve()==OUT and not target.exists() and not sha.exists(),"output occupied")
            files=inputs(args.lite)
        print("PASS pinned inputs",len(files),flush=True)
        exe=compile_installer(work,files,args.lite)
        inspect(exe,files)
        if args.compiler_check:
            print("PASS compiler smoke; no setup executed")
            return
        content=digest(exe)
        OUT.mkdir(parents=True,exist_ok=True)
        exe.rename(target)
        with sha.open("x",encoding="ascii",newline="\n") as f:
            f.write(content+"  "+target.name+"\n")
        print("PASS setup",content,target.stat().st_size,flush=True)


if __name__=="__main__":
    main()
