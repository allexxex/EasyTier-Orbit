# Orbit code only. Third-party components retain their own licenses.
# MIT License
#
# Copyright (c) 2026 allexxex
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.

"""Offline, deterministic deployment plan. This module has no system side effects."""
import ipaddress
import re
from urllib.parse import urlsplit

APP = "/opt/et-orbit/current"
ETC = "/etc/et-orbit"
DATA = "/var/lib/et-orbit"
RUN = "/run/et-orbit"
USER = "et-orbit"
TARGET = "et-orbit.target"
PORTS = {"admin": 17980, "hook": 17981, "device": 17982, "web": 11212}
ET = {
    "easytier-core": "35b854e0c5853c02733870488c977200f6aa06d09c08d5dc7f9f9e150e7be8d5",
    "easytier-cli": "8da66644ec50dcf618fccf76780991f52dfbe2939797abc0efe0ef4d4c4d3383",
    "easytier-web-embed": "ae9c4e95031e1b20ea481befac4e211eb18adf8ddf24103c5b4e6d91a98a09f3",
}
FILES = {"et-rooms", "orbit-edge", "orbitctl.py", "layout.py", "webbridge.py", "VERSION"}
NAME = re.compile(r"[a-z][a-z0-9-]{0,22}")
DNS = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


class Problem(Exception):
    """Only fixed diagnostic strings, never printed user inputs or subprocess output."""


def require(test, reason):
    if not test:
        raise Problem(reason)


def fields(obj, allowed, mandatory=()):
    require(type(obj) is dict and set(obj) <= set(allowed) and set(mandatory) <= set(obj),
            "unknown_or_missing_fields")


def port(p, minimum=1024):
    require(type(p) is int and minimum <= p <= 65535, "invalid_port")
    return p


def ipv4(value):
    try:
        require(type(value) is str, "invalid_ipv4")
        v = ipaddress.IPv4Address(value)
        require(not (v.is_multicast or v.is_reserved or v.is_link_local), "invalid_ipv4")
        return v
    except ValueError:
        raise Problem("invalid_ipv4") from None


def endpoint(raw, public=False):
    require(type(raw) is str and re.fullmatch(r"[0-9.]+:[1-9][0-9]{0,4}", raw), "expected_ipv4_port")
    host, number = raw.split(":")
    ip = ipv4(host)
    require(not public or not ip.is_unspecified, "unspecified_mapped_address")
    return ip, port(int(number), 1 if public else 1024)


def device_host(uri):
    require(type(uri) is str and re.fullmatch(r"https://[a-z0-9.-]+(?::[1-9][0-9]{0,4})?", uri),
            "expected_https_device_origin")
    try:
        addr = urlsplit(uri)
        host = addr.hostname
        port(addr.port or 443, 1)
    except ValueError:
        raise Problem("invalid_device_host") from None
    if re.fullmatch(r"[0-9.]+", host):
        require(not ipv4(host).is_unspecified, "invalid_device_host")
    else:
        require(len(host) <= 253 and all(DNS.fullmatch(p) for p in host.split(".")), "invalid_device_host")
    return host


def subnet(pool):
    try:
        require(isinstance(pool, str), "invalid_subnet_pool")
        net = ipaddress.IPv4Network(pool, strict=True)
        require(str(net) == pool and net.prefixlen <= 24 and pool != "10.84.126.0/24" and
                any(net.subnet_of(ipaddress.IPv4Network(b)) for b in
                    ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"]), "invalid_subnet_pool")
    except ValueError:
        raise Problem("invalid_subnet_pool") from None


def backbone(value):
    fields(value, ["name", "secret", "networks"], ["name", "secret", "networks"])
    require(type(value["name"]) is str and type(value["secret"]) is str and
            re.fullmatch("orbit-[0-9a-f]{32}", value["name"]) and
            re.fullmatch("[0-9a-f]{64}", value["secret"]), "invalid_backbone")
    names = value["networks"]
    require(type(names) is list and 1 <= len(names) <= 256 and
            all(type(n) is str and re.fullmatch("room-[a-f0-9]{32}", n) for n in names)
            and len(set(names)) == len(names), "invalid_network_pool")


class Plan:
    def __init__(self, conf):
        require(type(conf) is dict and conf.get("role") in ("hub", "relay"), "expected_hub_or_relay")
        self.hub = conf["role"] == "hub"
        self.quick = conf.get("quick_setup", False)
        require(type(self.quick) is bool, "invalid_quick_setup")
        self.conf = conf
        common = {"role", "relays", "local_relay"}
        if self.hub:
            fields(conf, common | {"device_url", "device_listen", "admin_listen", "ports", "quick_setup",
                                   "room_capacity", "subnet_pool", "relay_transport"},
                   ["relays", "device_listen", "subnet_pool", "admin_listen" if self.quick else "device_url"])
        else:
            fields(conf, common | {"backbone"}, common | {"backbone"})
            backbone(conf["backbone"])
        self.relay_transport = conf.get("relay_transport", "dual")
        require(self.relay_transport in ("dual", "tcp"), "invalid_relay_transport")
        self.relays = conf["relays"]
        if self.quick:
            require(self.relays == [] and "local_relay" not in conf and "device_url" not in conf,
                    "quick_setup_uses_panel_settings")
        else:
            require(type(self.relays) is list and 1 <= len(self.relays) <= 8, "expected_1_to_8_relays")
        ids, endpoints = set(), set()
        self.local = None
        for r in self.relays:
            fields(r, ["id", "endpoint", "listen", "rpc_port"], ["id", "endpoint", "listen"])
            require(type(r["id"]) is str and NAME.fullmatch(r["id"]) and r["id"] not in ids, "invalid_relay_id")
            ids.add(r["id"])
            bind, lp = endpoint(r["listen"])
            advertised, _ = endpoint(r["endpoint"], True)
            require(not bind.is_loopback or advertised.is_loopback, "loopback_relay_not_public")
            require(r["endpoint"] not in endpoints, "duplicate_relay_endpoint")
            endpoints.add(r["endpoint"])
            require(port(r.get("rpc_port", 21111)) != lp, "port_collision")
            if r["id"] == conf.get("local_relay"):
                self.local = r
        require(self.local or (self.hub and "local_relay" not in conf), "missing_local_relay")
        self.sockets = []
        if self.hub:
            self.host = "127.0.0.1" if self.quick else device_host(conf["device_url"])
            self.capacity = conf.get("room_capacity", 32)
            require(type(self.capacity) is int and 1 <= self.capacity <= 256, "invalid_room_capacity")
            subnet(conf["subnet_pool"])
            fields(conf.get("ports", {}), PORTS)
            self.ports = PORTS | conf.get("ports", {})
            for name, p in self.ports.items():
                self.sockets.append((name, "127.0.0.1", port(p), "tcp"))
            for field in ["device_listen", "admin_listen"]:
                if field in conf:
                    ip, p = endpoint(conf[field])
                    self.sockets.append((field, str(ip), p, "tcp"))
        if self.local:
            ip, p = endpoint(self.local["listen"])
            require(ip.is_unspecified or str(ip) == "127.0.0.1" or not self.hub, "hub_relay_requires_local_access")
            self.sockets.extend([("relay", str(ip), p, proto) for proto in ["tcp", "udp"]])
            self.sockets.append(("relay_rpc", "127.0.0.1", self.local.get("rpc_port", 21111), "tcp"))
        seen = set()
        for _, _, p, proto in self.sockets:
            require((p, proto) not in seen, "port_collision")
            seen.add((p, proto))

    def peers(self):
        # Keep both URLs available when an administrator changes the new-room policy.
        return [scheme + "://" + r["endpoint"] for r in self.relays for scheme in ("tcp", "udp")]

    def relay_args(self, mesh):
        backbone(mesh)
        local = self.local
        label = "orbit-" + local["id"]
        args = ["--hostname", label, "--instance-name", label, "--network-name", mesh["name"],
                "--private-mode", "false", "--secure-mode", "true", "--no-tun", "--disable-upnp",
                "--disable-p2p", "--disable-udp-hole-punching", "--disable-tcp-hole-punching",
                "--disable-ipv6", "--bind-device", "false", "--relay-all-peer-rpc", "false",
                "--stun-servers", "--stun-servers-v6", "--rpc-portal-whitelist", "127.0.0.1/32",
                "--rpc-portal", "127.0.0.1:" + str(local.get("rpc_port", 21111)),
                "--console-log-level", "off", "--file-log-level", "off",
                "--listeners", "tcp://" + local["listen"], "udp://" + local["listen"],
                "--mapped-listeners", "tcp://" + local["endpoint"], "udp://" + local["endpoint"]]
        others = ["tcp://" + r["endpoint"] for r in self.relays if r["id"] != local["id"]]
        if others:
            args += ["--peers", *others]
        return [*args, "--relay-network-whitelist", *mesh["networks"]]

    def remote_configs(self, mesh):
        backbone(mesh)
        return {r["id"]: {"role":"relay", "local_relay":r["id"], "relays":self.relays, "backbone":mesh}
                for r in self.relays if r != self.local}

    def runtime_files(self):
        return list(ET) if self.hub else ["easytier-core", "easytier-cli"]

    def environments(self, mesh, credentials):
        backbone(mesh)
        envs = {}
        if self.local:
            envs["relay"] = {"ET_NETWORK_SECRET":mesh["secret"]}
        if not self.hub:
            return envs
        ports = self.ports
        local = lambda name: "127.0.0.1:" + str(ports[name])
        envs["host"] = {"ROOMS_WEB_PORT":ports["web"], "ROOMS_HOOK_PORT":ports["hook"]}
        envs["web"] = {"ROOMS_WEB_TOKEN":credentials["web"], "ROOMS_HOOK_KEY":credentials["hook"]}
        rooms = {
            **envs["web"], "ROOMS_ADMIN_PASSWORD":credentials["admin"], "ROOMS_LAB":"false",
            "ROOMS_TRUST_PROXY_IP":"true", "ROOMS_ADDR":local("admin"), "ROOMS_DEVICE_ADDR":local("device"),
            "ROOMS_HOOK_ADDR":local("hook"), "ROOMS_WEB_URL":"http://"+local("web"),
            "ROOMS_DIR":DATA+"/rooms", "ROOMS_CORE":APP+"/easytier-core", "ROOMS_CLI":APP+"/easytier-cli",
            "ROOMS_RELAY_TRANSPORT":self.relay_transport,
            "ROOMS_NETWORK_POOL":",".join(mesh["networks"]),
            "ROOMS_INITIAL_POOL":self.conf["subnet_pool"],
        }
        if self.quick:
            rooms["ROOMS_QUICK"] = "true"
        else:
            rooms["ROOMS_CONFIG_SERVER"] = "wss://"+self.conf["device_url"][8:]
            rooms["ROOMS_PEERS"] = ",".join(self.peers())
        if self.local:
            rooms["ROOMS_LOCAL_RELAY"] = self.local["endpoint"]
            rooms["ROOMS_LOCAL_RELAY_PORT"] = endpoint(self.local["listen"])[1]
        envs["rooms"] = rooms
        envs["edge"] = {
            "ORBIT_DEVICE_LISTEN":self.conf["device_listen"], "ORBIT_DEVICE_TARGET":local("device"),
            "ORBIT_ADMIN_LISTEN":self.conf.get("admin_listen",""), "ORBIT_ADMIN_TARGET":local("admin"),
            "ORBIT_WS_SOCKET":RUN+"/ws.sock",
        }
        if self.quick:
            envs["edge"]["ORBIT_TLS_OVERRIDE"] = DATA+"/rooms/gateway.pem"
        return envs
