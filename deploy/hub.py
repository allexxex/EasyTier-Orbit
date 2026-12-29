"""Orbit Hub first-run wizard. All service operations use orbitctl's lock and guards."""
import argparse
from contextlib import closing
import os
from pathlib import Path
import shutil
import sys
from urllib.parse import urlsplit

import orbitctl as ctl
import upstream
from layout import Plan, Problem, endpoint, device_host, require

LOOP = "127.0.0.1"
LOCAL_URL = "https://127.0.0.1:18443"
LOCAL_RELAY = "127.0.0.1:21010"
SITE = ctl.ETC/"site.json"
UPSTREAM = Path("/opt/easytier")


def options(argv):
    parser = argparse.ArgumentParser(prog="orbit-hub.run", allow_abbrev=False,
        description="直接运行进入中文向导。指定安装参数时默认只检查，加 --apply 才安装。")
    parser.add_argument("--local", action="store_true", help="仅服务器本机使用，不开放公网入口")
    parser.add_argument("--device-url", help="设备使用的外部 HTTPS 地址，含实际映射端口")
    parser.add_argument("--relay-endpoint", help="另启本机游戏中继，对外 IPv4:端口")
    parser.add_argument("--external-relay", action="append", default=[],
                        help="只连接外置中继的 IPv4:端口，可重复")
    parser.add_argument("--cert", type=Path, help="完整证书链 PEM 绝对路径")
    parser.add_argument("--key", type=Path, help="root 私钥 PEM 绝对路径，权限 0600")
    parser.add_argument("--server2", action="store_true", help="先核实原中继和控制台均在此机运行")
    parser.add_argument("--publish", action="store_true", help="将未使用的本机实例转为公网单机部署")
    parser.add_argument("--status", action="store_true", help="仅检查已安装服务")
    parser.add_argument("--relay-profile", type=Path, help="使用主控生成的受保护配置在独立机器部署中继")
    parser.add_argument("--upstream", type=Path, help="已有原版组件目录或 Linux x86_64 2.6.4 官方 ZIP")
    actions=parser.add_mutually_exclusive_group()
    actions.add_argument("--migrate-relay", type=Path, help="用主控生成的对应中继配置检查或迁移旧中继")
    actions.add_argument("--restore-relay", action="store_true", help="检查或恢复迁移前的私人中继")
    actions.add_argument("--relay-status", action="store_true", help="仅查询原版中继和迁移状态")
    parser.add_argument("--apply", action="store_true", help="实际安装")
    return parser.parse_args(argv)


def guard_server2(state):
    for unit, binary in zip(state, ("easytier-core","easytier-web-embed")):
        reason="wrong_host_or_original_service_not_active"
        require(unit and unit.get("ActiveState")=="active" and unit.get("MainPID","0").isdecimal()
                and int(unit["MainPID"])>1, reason)
        try:
            require((Path("/proc")/unit["MainPID"]/"exe").samefile(UPSTREAM/binary),reason)
        except OSError:
            raise Problem(reason) from None


def ask(prompt, default=None):
    value=input(prompt+(" ["+default+"]" if default else "")+" > ").strip()
    require(len(value)<=1024 and not any(ord(c)<32 for c in value),"invalid_input")
    return value or default or ""


def wizard(a, existing):
    print("\nEasyTier Orbit  "+ctl.VERSION+"  |  Debian 13 x64")
    if not existing:
        print("1  仅本机体验    Xshell 隧道管理，含回环中继。无需域名和公网端口。")
        print("2  只安装管理端  使用已规划的外置共享中继，原私人模式中继不可直接使用。")
        print("3  管理端和中继  在本机另启原版游戏中继，可另配外置节点。")
        print("4  新建独立中继  使用管理端签发的本机专属配置。")
    else:
        print("已安装 Orbit。仅空白本机模式支持选 8 转为公网单机。")
    print("5  迁移已启用安全模式的私人中继    6  恢复私人中继    7  查看状态")
    print("原中继未启用 Secure Mode 时请选独立部署。选 5 或 6 并确认后会重启原中继。")
    choice=ask("选择操作，输入 0 退出","7" if existing else None)
    require(choice in (("5","6","7","8") if existing else ("1","2","3","4","5","6","7")),"cancelled")
    if choice=="7":
        a.status=existing
        a.relay_status=not existing
        return
    if choice=="6":
        a.restore_relay=True
        return
    if choice in ("4","5"):
        profile=Path(ask("本机对应的中继配置文件，root 所有、权限 0600","/root/relay-relay1.json"))
        if choice=="4":
            a.relay_profile=profile
        else:
            a.migrate_relay=profile
        return
    if choice=="1":
        a.local=True
        return
    if choice=="8":
        a.publish=True
        choice="3"
    print("使用新的 NAT 映射，设备 TCP → 18443，管理端保持仅本机。")
    a.device_url=ask("设备接入地址（https://域名:外部端口）")
    if choice=="3":
        a.relay_endpoint=ask("本机游戏中继外部 IPv4:端口（TCP 和 UDP → 21010）")
        if not a.publish:
            extras=ask("其他独立游戏中继的外部 IPv4:端口，英文逗号分隔，单机直接回车")
            if extras:
                a.external_relay=[x.strip() for x in extras.split(",")]
    else:
        a.external_relay=[x.strip() for x in ask("外置中继 IPv4:端口，多台用英文逗号分隔").split(",")]
    a.cert=Path(ask("完整证书链文件","/root/fullchain.pem"))
    a.key=Path(ask("私钥文件，仅填写服务器上的文件路径","/root/privkey.pem"))


def plan_for(a):
    extra=bool(a.device_url or a.cert or a.key or a.relay_endpoint or a.external_relay)
    if a.relay_profile:
        require(not (extra or a.local or a.publish or a.server2),"conflicting_relay_profile")
        path=a.relay_profile
        require(path.is_absolute() and path.is_file() and path.resolve(strict=True)==path
                and ctl.plain(path) and path.stat().st_uid==0 and path.stat().st_mode & 0o777 == 0o600,
                "private_root_relay_profile_required")
        p=ctl.load(path)
        require(not p.hub,"expected_relay_profile")
        return p
    if a.local:
        require(not extra and not a.publish,"local_conflicts_with_public_options")
        address,local=LOCAL_URL,LOCAL_RELAY
    else:
        require(a.device_url and a.cert and a.key and (a.relay_endpoint or a.external_relay),
                "need_device_url_relay_cert_and_key")
        address,local=a.device_url,a.relay_endpoint
    host=device_host(address)
    loop=host==LOOP
    if loop:
        require(address==LOCAL_URL and local==LOCAL_RELAY and not a.external_relay and not a.publish,
                "local_endpoints_must_match")
    else:
        require(not (host=="localhost" or host.endswith(".localhost") or host.startswith("127.")),
                "invalid_public_device_host")
    bind=LOOP if loop else "0.0.0.0"
    conf={"role":"hub","device_url":address,"device_listen":bind+":18443",
          "subnet_pool":"10.72.0.0/16","room_capacity":32,"relay_transport":"tcp","relays":[]}
    if local:
        conf["local_relay"]="main"
        conf["relays"].append({"id":"main","endpoint":local,"listen":bind+":21010"})
    for n,item in enumerate(a.external_relay,1):
        conf["relays"].append({"id":"relay"+str(n),"endpoint":item,"listen":"0.0.0.0:21010"})
    for r in conf["relays"]:
        ip,number=endpoint(r["endpoint"],True)
        require(ip.is_loopback==loop,"relay_scope_mismatch")
        require((str(ip),number)!=(host,urlsplit(address).port or 443),"device_relay_mapping_collision")
    return Plan(conf)


def certificates(p,a):
    if not p.hub:
        return None,None
    if a.local:
        if not a.apply:
            return None,None
        cert,key=ctl.SRC/"local.crt",ctl.SRC/"local.key"
        ctl.cmd("openssl","req","-x509","-newkey","rsa:2048","-nodes","-days","365",
                "-subj","/CN=127.0.0.1","-addext","subjectAltName=IP:127.0.0.1",
                "-keyout",str(key),"-out",str(cert))
        key.chmod(0o600)
        return cert,key
    cert,key=a.cert,a.key
    require(all(f.is_absolute() and f.is_file() and f.stat().st_size<1024*1024
                for f in (cert,key)), "certificate_files_required")
    require(key.stat().st_uid==0 and key.stat().st_mode & 0o777 == 0o600,"key_needs_root_0600")
    # Validate and deploy the same private snapshot even if the supplied
    # paths rotate while the operator reviews the installation plan.
    chain,private=ctl.SRC/"input-chain.pem",ctl.SRC/"input-key.pem"
    ctl.write(chain,cert.read_bytes())
    ctl.write(private,key.read_bytes())
    cert,key=chain,private
    if p.host!=LOOP:
        flag="-verify_ip" if p.host.replace(".","").isdecimal() else "-verify_hostname"
        result=ctl.cmd("openssl","verify","-purpose","sslserver",flag,p.host,
                       "-untrusted",str(cert),str(cert),check=False)
        require(result.returncode==0,"certificate_chain_or_name_invalid")
    return cert,key


def summary(p):
    if p.hub:
        print("管理入口回环地址 127.0.0.1:"+str(p.ports["admin"])+"，可通过 Xshell 本地转发访问。")
        if p.quick:
            print("Web HTTPS",p.conf["admin_listen"],"设备 HTTPS / WSS",p.conf["device_listen"])
        elif p.host==LOOP:
            print("本机模式不接收外部设备。若准备转公网，请先不要创建房间或报到。")
        else:
            print("设备 HTTPS / WSS",p.conf["device_url"],"→",p.conf["device_listen"])
    if p.local:
        print("独立原版 EasyTier 游戏中继",p.local["endpoint"],"→",p.local["listen"],"TCP + UDP")
    if p.hub:
        for r in p.relays:
            if r!=p.local:
                print("外置中继",r["endpoint"],"须单独配置房间白名单和互联参数。")


def ready(p):
    if p.quick:
        print("请使用 install-orbit.sh --status 查看管理端信息。")
    elif p.hub:
        print("通过 Xshell 转发本机 127.0.0.1:17980 到服务器 127.0.0.1:"+str(p.ports["admin"]))
        print("然后在浏览器或 Orbit 管理地址中打开 http://127.0.0.1:17980")
        print("首次密码保存在 /etc/et-orbit/first-login.json，仅限本人在服务器终端查看。")
        if not p.local or len(p.relays)>1:
            print("外置节点配置保存在 /etc/et-orbit/relay-<id>.json。外置中继连通性仍需单独验证。")
    print("[Orbit] PASS ready")


def execute(a,interactive):
    ctl.host()
    os.umask(0o077)
    with closing(ctl.Lock()):
        before=ctl.old()
        if a.server2:
            guard_server2(before)
        exists=os.path.lexists(SITE)
        if interactive:
            wizard(a,exists)
        if a.migrate_relay or a.restore_relay or a.relay_status:
            require(not (a.local or a.status or a.publish or a.relay_profile or a.device_url or a.cert
                         or a.key or a.relay_endpoint or a.external_relay or a.upstream
                         or (a.relay_status and a.apply)), "relay_action_only")
            import migrate
            migrate.execute(a,before,interactive,ask)
            return
        try:
            if a.status:
                require(not (a.local or a.apply or a.upstream or a.publish or a.relay_profile or a.device_url or a.cert
                             or a.key or a.relay_endpoint or a.external_relay),"status_only")
                require(exists,"not_installed")
                p=ctl.load(SITE)
                ctl.verify_site(p)
                ctl.probe(p)
                summary(p)
                print("[Orbit] PASS status")
                ready(p)
                if interactive and before[0] and before[0].get("ActiveState")=="active":
                    import migrate
                    migrate.status()
                return
            p=plan_for(a)
            summary(p)
            if exists:
                installed=ctl.load(SITE)
                ctl.verify_site(installed)
                if installed.conf==p.conf:
                    ctl.probe(installed)
                    print("[Orbit] PASS already_installed_no_changes")
                    ready(installed)
                    return
                require(a.publish,"existing_configuration_differs")
            else:
                require(not a.publish,"not_installed")
            images=upstream.resolve(a.upstream,ctl.SRC,p)
            items=ctl.inputs(ctl.SRC,p,images)
            if p.hub:
                require(shutil.which("unshare",path=ctl.PATH) and
                        ctl.cmd("unshare","--net","--","/bin/true",check=False).returncode==0,
                        "network_namespace_unavailable")
            if not a.publish:
                ctl.check_site(p)
            cert,key=certificates(p,a)
            if cert:
                ctl.check_tls(p,cert,key,ctl.SRC/"orbit-edge")
            if a.publish:
                import promote
                promote.move(installed,p,cert,key,False)
            print("[Orbit] PASS check")
            if interactive:
                if a.publish:
                    print("将备份并重启本套 Orbit，开始监听上面列出的设备和游戏端口。")
                else:
                    print("将新建 et-orbit 系统用户、独立目录和 systemd 开机服务。")
                print("不会修改原 EasyTier、SSH、防火墙、NAT 或系统路由。")
                if ask("确认请输入 INSTALL，直接回车取消")!="INSTALL":
                    print("[Orbit] cancelled")
                    return
                a.apply=True
                if a.local:
                    cert,key=certificates(p,a)
            if not a.apply:
                print("[Orbit] check_only")
                return
            require(before==ctl.old(),"original_service_state_changed")
            if a.publish:
                promote.move(installed,p,cert,key,True)
            else:
                ctl.install(p,items,cert,key)
            ctl.verify_site(p)
            ctl.probe(p)
            ready(p)
        finally:
            require(ctl.old()==before,"original_service_state_changed")
            print("[Orbit] PASS original_services_unchanged")


def run(argv):
    try:
        a=options(argv)
        execute(a,not any((a.status,a.apply,a.publish,a.local,a.relay_profile,a.device_url,a.cert,
                           a.key,a.relay_endpoint,a.external_relay,a.migrate_relay,a.restore_relay,a.relay_status)))
    except (EOFError,KeyboardInterrupt):
        sys.exit("[Orbit] STOP cancelled")
    except Problem as error:
        if str(error)=="legacy_requires_separate_relay":
            print("原中继未启用 Secure Mode，已停止迁移。请保留原配置，为 Orbit 另分端口并选 3 或 4。")
        sys.exit("[Orbit] STOP "+str(error))
    except Exception as error:
        sys.exit("[Orbit] STOP "+type(error).__name__)
