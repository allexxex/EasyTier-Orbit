"""Two-port, relay-independent Orbit control plane. Invoked by install-orbit.sh."""
import argparse
from contextlib import closing
from hashlib import sha256
import os
from pathlib import Path
import re
import shutil
import socket
import ssl
import sys

import orbitctl as ctl
import upstream
from layout import PORTS, Plan, Problem, port, require


def options(argv):
    p = argparse.ArgumentParser(prog="install-orbit.sh", allow_abbrev=False,
        description="直接执行进入双端口安装。提供端口参数后只做预检，加 --apply 才安装。")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--status", action="store_true", help="检查已安装管理端")
    mode.add_argument("--apply", action="store_true", help="确认安装，使用指定或默认端口")
    mode.add_argument("--check", action="store_true", help="只预检")
    p.add_argument("--admin-port", type=int, help="管理面板 HTTPS 监听端口")
    p.add_argument("--device-port", type=int, help="报到与下发 HTTPS/WSS 监听端口")
    p.add_argument("--offline", action="store_true", help="只使用已有组件或原版 ZIP")
    p.add_argument("--auto-update", action="store_true", help="首次安装完成后启用签名稳定版自动更新")
    p.add_argument("--upstream", type=Path, help="原版 Linux x86_64 2.6.4 ZIP 或解压目录的绝对路径")
    a = p.parse_args(argv)
    require(not a.status or (a.admin_port is None and a.device_port is None and not a.upstream
                             and not a.offline and not a.auto_update), "status_only")
    require(not a.auto_update or a.apply,"auto_update_requires_apply")
    return a


def available(number):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind(("0.0.0.0", number))
            sock.listen(1)
            return True
        except OSError:
            return False


def suggest(preferred, fallback, taken):
    for number in (preferred, *range(fallback, fallback + 32)):
        if number not in taken and available(number):
            return number
    raise Problem("no_free_port")


def select_port(value, prompt, preferred, fallback, taken, interactive):
    if value is not None:
        return port(value)
    default = suggest(preferred, fallback, taken)
    if not interactive:
        return default
    raw = input(f"{prompt} [{default}] > ").strip()
    require(not raw or re.fullmatch("[1-9][0-9]{3,4}",raw), "invalid_port")
    return port(int(raw) if raw else default)


def plan(admin, device):
    require(port(admin) != port(device), "port_collision")
    taken = {admin, device}
    ports = {}
    for name, number in PORTS.items():
        choice = suggest(number, 18100, taken)
        taken.add(choice)
        ports[name] = choice
    return Plan({"role":"hub", "quick_setup":True, "admin_listen":f"0.0.0.0:{admin}",
                 "device_listen":f"0.0.0.0:{device}", "ports":ports, "subnet_pool":"10.72.0.0/16",
                 "room_capacity":32, "relay_transport":"tcp", "relays":[]})


def bootstrap(work):
    cert, key = work/"bootstrap.pem", work/"initial.key"
    ctl.cmd("openssl","req","-x509","-newkey","rsa:2048","-nodes","-days","365",
            "-subj","/CN=Orbit Setup","-addext","subjectAltName=IP:127.0.0.1,DNS:localhost",
            "-addext","basicConstraints=critical,CA:FALSE","-keyout",str(key),"-out",str(cert))
    key.chmod(0o600)
    return cert,key


def describe(p):
    print("Web 管理 HTTPS      TCP →",p.conf["admin_listen"].split(":")[-1])
    print("设备报到 HTTPS/WSS  TCP →",p.conf["device_listen"].split(":")[-1])
    print("只安装管理端。中继可在面板配置后用 install-relay.sh 单独安装。")


def ready(p):
    print("将两个端口分别映射，使用 https://主机地址:管理外部端口 打开面板。")
    override = ctl.DATA/"rooms"/"gateway.pem"
    initial = not os.path.lexists(override)
    path = ctl.ETC/"cert.pem" if initial else override
    require(ctl.plain(path) and path.stat().st_size <= 128*1024, "invalid_gateway_certificate")
    # gateway.pem contains both the certificate chain and a private key.
    end = "-----END CERTIFICATE-----"
    pem = path.read_text(encoding="ascii").split(end, 1)[0] + end
    fingerprint = sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest()
    print("初始自签证书 SHA-256" if initial else "当前证书 SHA-256", fingerprint)
    if initial:
        print("无域名可直接用 Orbit 0.11.1 或新版客户端连接 IP:设备外部端口。")
        print("设备接入地址留空。首次连接请与上方指纹逐字核对，一致后再信任。")
        print("浏览器请先核对证书，或用 SSH 本地转发至 127.0.0.1:"+str(p.ports["admin"])+" 的 HTTP 面板。")
    if (ctl.ETC/"first-login.json").is_file():
        print("仅在可信终端查看初始密码  cat /etc/et-orbit/first-login.json")
        print("admin 用于管理登录，registration 用于设备报到。修改后初始副本不会同步，请勿转发。")
    print("[Orbit] PASS ready")


def setup(a, before):
    site = ctl.ETC/"site.json"
    if os.path.lexists(site):
        p = ctl.load(site)
        require(p.quick, "existing_orbit_installation_use_original_tool")
        require(all(n is None or str(n) == p.conf[role+"_listen"].split(":")[-1]
                    for n,role in ((a.admin_port,"admin"),(a.device_port,"device"))),
                "installed_ports_differ")
        current=ctl.verify_site(p)
        ctl.probe(p)
        if a.auto_update:
            import hub_update
            hub_update.configure(p,current,True)
        print("[Orbit] PASS status" if a.status else "[Orbit] PASS already_installed_no_changes")
        describe(p)
        ready(p)
        return
    require(not a.status, "not_installed")
    interactive = not (a.apply or a.check or a.admin_port is not None or a.device_port is not None)
    print("EasyTier Orbit",ctl.VERSION,"· 管理端 · Debian 13 x64")
    old_web = before[1] and before[1]["ActiveState"] == "active"
    admin = select_port(a.admin_port,"Web 管理端口",18080 if old_web else 11211,18080,set(),interactive)
    device = select_port(a.device_port,"设备接入端口",18081 if old_web else 22020,18081,{admin},interactive)
    p = plan(admin,device)
    ctl.check_site(p)
    require(shutil.which("unshare",path=ctl.PATH) and
            ctl.cmd("unshare","--net","--","/bin/true",check=False).returncode==0,
            "network_namespace_unavailable")
    describe(p)
    if interactive:
        print("创建独立用户、目录、开机服务和初始证书，两端口监听所有 IPv4 接口。")
        print("不会修改原服务、NAT、防火墙、SSH 或路由。")
        if not a.offline and not a.upstream:
            print("本地缺少组件时从 Gitee 或 GitHub 下载并核验原版 2.6.4。")
        if input("输入 INSTALL 安装，直接回车取消 > ").strip()!="INSTALL":
            print("[Orbit] cancelled")
            return
    sources = upstream.acquire(a.upstream,ctl.SRC,p,offline=a.offline)
    items = ctl.inputs(ctl.SRC,p,sources)
    print("[Orbit] PASS check")
    if not interactive and not a.apply:
        print("[Orbit] check_only")
        return
    cert,key = bootstrap(ctl.SRC)
    require(ctl.old()==before,"original_service_state_changed")
    ctl.install(p,items,cert,key)
    if a.auto_update:
        import hub_update
        hub_update.configure(p,ctl.verify_site(p),True)
    ctl.verify_site(p)
    ctl.probe(p)
    ready(p)


def run(argv):
    try:
        a = options(argv)
        ctl.host()
        os.umask(0o077)
        with closing(ctl.Lock()):
            before = ctl.old()
            try:
                setup(a,before)
            finally:
                require(ctl.old()==before,"original_service_state_changed")
        print("[Orbit] PASS original_services_unchanged")
    except (EOFError,KeyboardInterrupt):
        sys.exit("[Orbit] STOP cancelled")
    except Problem as exc:
        sys.exit("[Orbit] STOP "+str(exc))
    except Exception as exc:
        sys.exit("[Orbit] STOP "+type(exc).__name__)
