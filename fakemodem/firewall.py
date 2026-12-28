"""Safety rules for traffic leaving Windows XP.

Windows XP has had no security updates since 2014, so FakeModem treats it
as a guest that must not touch anything it doesn't need:

* Nothing on the internet can connect IN to XP. The NAT only carries
  connections that XP itself starts (there is no port forwarding at all).
* XP cannot reach your home network (router page, other PCs, smart
  devices, ...). Private address ranges are blocked unless you list a
  host in allow_lan_hosts.
* Only the ports you allow are reachable (web by default). The ports old
  Windows worms spread through (RPC, NetBIOS, SMB, UPnP) are always blocked.
* DNS goes to a malware-filtering resolver, plus your own blocklist.
* There's a cap on how many connections XP may have open at once.
"""

import socket
import struct

ALWAYS_BLOCK_TCP = frozenset([135, 137, 138, 139, 445, 593, 1900, 2869, 5357])
ALWAYS_BLOCK_UDP = frozenset([135, 137, 138, 139, 445, 1900, 5355])

PRIVATE_NETS = [
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8",
    "169.254.0.0/16", "172.16.0.0/12", "192.0.0.0/24", "192.0.2.0/24",
    "192.168.0.0/16", "198.18.0.0/15", "198.51.100.0/24", "203.0.113.0/24",
    "224.0.0.0/4", "240.0.0.0/4",
]


def ip_to_int(ip):
    return struct.unpack("!I", socket.inet_aton(ip))[0]


def _parse_net(text):
    addr, bits = text.split("/")
    bits = int(bits)
    mask = (0xFFFFFFFF << (32 - bits)) & 0xFFFFFFFF if bits else 0
    return ip_to_int(addr) & mask, mask


_PRIVATE = [_parse_net(n) for n in PRIVATE_NETS]


def is_private(ip):
    v = ip_to_int(ip)
    return any((v & m) == n for n, m in _PRIVATE)


class Firewall(object):
    def __init__(self, cfg):
        self.cfg = cfg
        self.lan_ok = set(cfg.allow_lan_hosts)

    def _dest_ok(self, ip):
        if ip in self.lan_ok:
            return True, ""
        if self.cfg.block_private and is_private(ip):
            return False, "home-network/private address (block_private)"
        return True, ""

    def check_tcp(self, ip, port):
        if port in ALWAYS_BLOCK_TCP:
            return False, "Windows file-sharing/RPC port (always blocked)"
        allowed = self.cfg.allow_tcp_ports
        if allowed is not None and port not in allowed:
            return False, "port not in allow_tcp_ports"
        return self._dest_ok(ip)

    def check_udp(self, ip, port):
        if port in ALWAYS_BLOCK_UDP:
            return False, "Windows networking port (always blocked)"
        allowed = self.cfg.allow_udp_ports
        if allowed is not None and port not in allowed:
            return False, "port not in allow_udp_ports"
        return self._dest_ok(ip)
