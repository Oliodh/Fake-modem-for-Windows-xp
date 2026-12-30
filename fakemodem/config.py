"""Settings, read from fakemodem.ini (see the comments in that file)."""

import os
import socket

try:
    import configparser
except ImportError:  # pragma: no cover
    import ConfigParser as configparser


def _ports(text):
    text = text.strip().lower()
    if text in ("all", "any", "*"):
        return None
    out = set()
    for part in text.replace(" ", "").split(","):
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            out.update(range(int(a), int(b) + 1))
        else:
            out.add(int(part))
    return frozenset(out)


def _list(text):
    return [p.strip() for p in text.replace(";", ",").split(",") if p.strip()]


# Dial one of these numbers to get that connection type. Any other number
# gets the normal modem from [modem] speed_down / speed_up (56k).
#   number: (name, down bps, up bps, CONNECT text, sound)
#   sound = which handshake you hear (see sound.py); "isdn" = relay clicks
#   only, because real ISDN was digital and made no modem noise.
SPEEDS = {
    "144": ("14.4k modem (V.32bis)", 14400, 14400, "CONNECT 14400", "v32bis"),
    "288": ("28.8k modem (V.34)", 28800, 28800, "CONNECT 28800", "v34"),
    "336": ("33.6k modem (V.34+)", 33600, 33600, "CONNECT 33600", "v34"),
    "56": ("56k modem (V.90)", 56000, 33600, "CONNECT 56000", "v90"),
    "92": ("56k modem (V.92 Quick Connect)", 56000, 48000, "CONNECT 56000", "v92"),
    "72": ("FM-72 (FakeModem's own modem)", 72000, 40000, "CONNECT 72000", "fm72"),
    "512": ("FM-512 (FakeModem's own turbo modem)", 512000, 128000, "CONNECT 512000", "fm512"),
    "64": ("ISDN 64k (one channel)", 64000, 64000, "CONNECT 64000", "isdn"),
    "128": ("ISDN 128k (two channels)", 128000, 128000, "CONNECT 128000", "isdn"),
}

# The modem list in the FakeModem window, in order. FM-72 and FM-512 are
# made up (no real modem ever did that over a phone line), so the window
# shows them apart, under "Experimental modems".
REAL_MODEMS = ["144", "288", "336", "56", "92", "64", "128"]
EXPERIMENTAL_MODEMS = ["72", "512"]


class Config(object):
    def __init__(self, path=None):
        cp = configparser.RawConfigParser()
        self.path = path
        self.base = os.path.dirname(os.path.abspath(path)) if path else os.getcwd()
        if path:
            if not os.path.isfile(path):
                raise SystemExit("Settings file not found: %s" % path)
            cp.read(path)

        def get(sec, key, default):
            try:
                return cp.get(sec, key).strip()
            except (configparser.NoSectionError, configparser.NoOptionError):
                return default

        def flag(sec, key, default):
            return get(sec, key, "yes" if default else "no").lower() in ("1", "yes", "true", "on")

        def path_of(p):
            if p and not os.path.isabs(p):
                p = os.path.join(self.base, p)
            return p

        # [modem]
        self.port = get("modem", "port", "COM9")
        self.down_bps = int(get("modem", "speed_down", "56000"))
        self.up_bps = int(get("modem", "speed_up", "33600"))
        self.connect_text = get("modem", "connect_text", "CONNECT 56000")
        self.dial_seconds = float(get("modem", "dial_seconds", "6"))
        self.phone_numbers = set(_list(get("modem", "phone_numbers", "")))
        self.carrier_on_dtr = flag("modem", "carrier_on_dtr", False)
        # [sound]
        self.sound = flag("sound", "enabled", True)
        self.sound_volume = int(get("sound", "volume", "80"))
        self.sound_file = path_of(get("sound", "sound_file", ""))
        # [login]
        self.require_login = flag("login", "require_login", True)
        self.username = get("login", "username", "surfer")
        self.password = get("login", "password", "")
        # [network]
        self.gateway_ip = get("network", "gateway_ip", "172.31.233.1")
        self.client_ip = get("network", "client_ip", "172.31.233.2")
        self.dns_servers = _list(get("network", "dns_servers", "9.9.9.9, 149.112.112.112"))
        self.idle_minutes = int(get("network", "idle_minutes", "0"))
        self.proxy_port = int(get("network", "proxy_port", "8080"))
        self.https_helper = flag("network", "https_helper", True)
        self.fake_ip_dns = flag("network", "fake_ip_dns", True)
        # [safety]
        self.block_private = flag("safety", "block_private", True)
        self.allow_lan_hosts = _list(get("safety", "allow_lan_hosts", ""))
        self.allow_tcp_ports = _ports(get("safety", "allow_tcp_ports", "80,443,8080,8443"))
        self.allow_udp_ports = _ports(get("safety", "allow_udp_ports", "123"))
        self.max_connections = int(get("safety", "max_connections", "48"))
        self.blocklist = path_of(get("safety", "blocklist", "blocklist.txt"))
        # [log]
        self.logfile = path_of(get("log", "logfile", "fakemodem.log"))
        self.debug = flag("log", "debug", False)

        self.gateway_ip_bytes = socket.inet_aton(self.gateway_ip)
        self.client_ip_bytes = socket.inet_aton(self.client_ip)

    def speed_for(self, number):
        """(name, down, up, connect_text, sound) for a dialled number."""
        if number in SPEEDS:
            return SPEEDS[number]
        return ("56k modem", self.down_bps, self.up_bps, self.connect_text, "v90")

    def problems(self):
        out = []
        if self.require_login and (not self.password or self.password.lower() in
                                   ("changeme", "password", "1234", "surfer")):
            out.append("Pick a real password in fakemodem.ini ([login] password = ...). "
                       "FakeModem won't start with an empty or default one.")
        if not self.dns_servers:
            out.append("[network] dns_servers is empty.")
        return out
