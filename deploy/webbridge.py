#!/usr/bin/python3
"""Bridge only Orbit's three fixed channels across a private network namespace."""

import asyncio
from contextlib import ExitStack, suppress
import os
from pathlib import Path
import signal
import socket
import stat
import subprocess
import sys


LOOP = "127.0.0.1"
RUN = Path("/run/et-orbit")
DATA = Path("/var/lib/et-orbit/web")
WEB = Path("/opt/et-orbit/current/easytier-web-embed")
API_PORT, WS_PORT, HOOK_PORT = 11212, 22021, 17981
PATH = "/usr/sbin:/usr/bin:/sbin:/bin"
IP = "/usr/sbin/ip" if Path("/usr/sbin/ip").is_file() else "/usr/bin/ip"


class Stop(Exception):
    """Only fixed diagnostic labels are suitable for the journal."""


def private_network():
    # EasyTier 2.6.4 probes an IPv4 source address before binding WS. Give
    # its private loopback a local route. No host interface is reachable.
    if (os.geteuid() != 0 or
            os.readlink("/proc/self/ns/net") == os.readlink("/proc/1/ns/net") or
            [name for _, name in socket.if_nameindex()] != ["lo"]):
        raise Stop("private_namespace_required")

    def ip(*args):
        return subprocess.run(
            [IP, *args], check=True, timeout=4, env={"PATH": PATH, "LC_ALL": "C"},
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True,
        ).stdout.strip()

    if ip("-4", "route", "show", "default") or ip("-6", "route", "show", "default"):
        raise Stop("unexpected_default_route")
    ip("link", "set", "dev", "lo", "up")
    ip("-4", "route", "add", "local", "8.8.8.8/32", "dev", "lo", "src", LOOP, "table", "local")
    route = ip("-4", "route", "get", "8.8.8.8")
    if not route.startswith("local 8.8.8.8 dev lo ") or "src " + LOOP not in route:
        raise Stop("private_probe_route")


def service_identity(uid, gid, private):
    if uid <= 0 or gid <= 0:
        raise Stop("invalid_service_account")
    if private:
        private_network()
        os.setgroups([])
        os.setresgid(gid, gid, gid)
        os.setresuid(uid, uid, uid)
    if (os.getresuid() != (uid,) * 3 or os.getresgid() != (gid,) * 3 or
            set(os.getgroups()) - {gid}):
        raise Stop("unexpected_service_identity")
    status = Path("/proc/self/status").read_text(encoding="utf-8")
    if any(int(line.split()[1], 16) for line in status.splitlines()
           if line.startswith(("CapInh:", "CapPrm:", "CapEff:", "CapAmb:"))):
        raise Stop("unexpected_capabilities")


def check_directory(path):
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or
            stat.S_IMODE(info.st_mode) != 0o700 or path.resolve(strict=True) != path):
        raise Stop("unsafe_directory")


def socket_info(path):
    info = path.lstat()
    if (not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.geteuid() or
            stat.S_IMODE(info.st_mode) != 0o600):
        raise Stop("unsafe_socket")
    return info


def remove_own_socket(path, previous):
    with suppress(FileNotFoundError):
        if os.path.samestat(previous, socket_info(path)):
            path.unlink()


def bind_unix(stack, path):
    # asyncio's path-based API can replace a live socket. Bind explicitly
    # and recover only a refused socket of the service account after a crash.
    try:
        info = socket_info(path)
    except FileNotFoundError:
        pass
    else:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
            probe.settimeout(1)
            try:
                probe.connect(str(path))
            except ConnectionRefusedError:
                remove_own_socket(path, info)
            else:
                raise Stop("socket_in_use")
    sock = stack.enter_context(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM))
    sock.bind(str(path))
    path.chmod(0o600)
    stack.callback(remove_own_socket, path, socket_info(path))
    return sock


def host_ports(env):
    ports = []
    for label, default in (("ROOMS_WEB_PORT", API_PORT), ("ROOMS_HOOK_PORT", HOOK_PORT)):
        value = env.get(label, str(default))
        if not value.isascii() or not value.isdecimal() or len(value) > 5 or not 1024 <= int(value) <= 65535:
            raise Stop("invalid_host_port")
        ports.append(int(value))
    if ports[0] == ports[1]:
        raise Stop("duplicate_host_port")
    return tuple(ports)


def upstream(env):
    hook, token = env.get("ROOMS_HOOK_KEY", ""), env.get("ROOMS_WEB_TOKEN", "")
    if hook == token or min(len(hook), len(token)) < 32:
        raise Stop("invalid_internal_keys")
    # 2.6.4 accepts these two values only as command-line options. Do not
    # send its arguments, output, or the parent's environment to the journal.
    return subprocess.Popen([
        str(WEB), "--api-server-addr", LOOP, "--api-server-port", str(API_PORT),
        "--config-server-protocol", "ws", "--config-server-port", str(WS_PORT),
        "--no-web", "--disable-registration", "--db", str(DATA / "et.db"),
        "--console-log-level", "off", "--file-log-level", "off",
        "--webhook-url", f"http://{LOOP}:{HOOK_PORT}",
        "--webhook-secret", hook, "--internal-auth-token", token,
    ], cwd=DATA, env={"PATH": PATH, "HOME": str(DATA), "NO_PROXY": "*", "LANG": "C.UTF-8"},
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def stop_upstream(child):
    if child.poll() is not None:
        return
    child.terminate()
    try:
        child.wait(timeout=6)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait()


async def pump(reader, writer):
    while chunk := await reader.read(65536):
        writer.write(chunk)
        await writer.drain()
    if writer.can_write_eof():
        writer.write_eof()


async def connect(target):
    if isinstance(target, Path):
        socket_info(target)
        return await asyncio.open_unix_connection(str(target))
    return await asyncio.open_connection(LOOP, target)


class Bridge:
    def __init__(self, target):
        self.target = target
        self.sessions = set()

    def accept(self, reader, writer):
        if len(self.sessions) >= 256:
            writer.close()
            return
        task = asyncio.create_task(self.forward(reader, writer))
        self.sessions.add(task)
        task.add_done_callback(self.sessions.discard)

    async def forward(self, reader, writer):
        try:
            async with asyncio.timeout(4):
                remote, peer = await connect(self.target)
            try:
                async with asyncio.TaskGroup() as group:
                    outgoing = group.create_task(pump(reader, peer))
                    incoming = group.create_task(pump(remote, writer))
                    # Allow a half-closed request to receive its reply, but
                    # never retain the other half of a dead session forever.
                    await asyncio.wait((outgoing, incoming), return_when=asyncio.FIRST_COMPLETED)
                    async with asyncio.timeout(30):
                        await asyncio.gather(outgoing, incoming)
            finally:
                peer.close()
        except* (OSError, EOFError, Stop):
            pass
        finally:
            writer.close()

    def cancel(self):
        for task in self.sessions:
            task.cancel()


async def listen(stack, source, target):
    bridge = Bridge(target)
    if isinstance(source, Path):
        server = await asyncio.start_unix_server(bridge.accept, sock=bind_unix(stack, source))
    else:
        server = await asyncio.start_server(bridge.accept, LOOP, source)
    stack.callback(bridge.cancel)
    stack.callback(server.close)


async def ready(child, stop):
    async with asyncio.timeout(30):
        while not stop.is_set():
            if child.poll() is not None:
                raise Stop("web_start_failed")
            try:
                for port in (API_PORT, WS_PORT):
                    _, writer = await connect(port)
                    writer.close()
                    await writer.wait_closed()
                return True
            except OSError:
                await asyncio.sleep(0.15)
    return False


async def serve(private):
    loop = asyncio.get_running_loop()
    loop.set_exception_handler(lambda *_: print("orbit-bridge: transport_error", file=sys.stderr))
    stop = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    with ExitStack() as stack:
        if private:
            await listen(stack, HOOK_PORT, RUN / "hook.sock")
            child = upstream(os.environ)
            stack.callback(stop_upstream, child)
            if not await ready(child, stop):
                return
            await listen(stack, RUN / "web.sock", API_PORT)
            await listen(stack, RUN / "ws.sock", WS_PORT)
            while not stop.is_set():
                if child.poll() is not None:
                    raise Stop("web_exited")
                with suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=0.5)
        else:
            web, hook = host_ports(os.environ)
            await listen(stack, RUN / "hook.sock", hook)
            await listen(stack, web, RUN / "web.sock")
            await stop.wait()


def main(args):
    if sys.platform != "linux" or sys.version_info < (3, 11) or args not in (["host"], ["private"]):
        raise Stop("requires_linux_python311_and_host_or_private")
    import pwd
    os.umask(0o077)
    private = args == ["private"]
    account = pwd.getpwnam("et-orbit")
    service_identity(account.pw_uid, account.pw_gid, private)
    check_directory(RUN)
    if private:
        check_directory(DATA)
    asyncio.run(serve(private))


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Stop as exc:
        sys.exit(f"orbit-bridge: {exc}")
    except Exception:
        sys.exit("orbit-bridge: unavailable")
