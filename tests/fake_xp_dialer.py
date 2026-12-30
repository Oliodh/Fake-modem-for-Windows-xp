"""End-to-end test: pretends to be Windows XP dialling FakeModem.

It talks to FakeModem over its tcp: line exactly like XP's modem driver and
Dial-Up Networking would: AT commands, ATDT, then PPP (LCP, PAP, IPCP),
DNS, ping, TCP downloads through the NAT, safety-block checks, +++ / ATH.

Run:  python tests/fake_xp_dialer.py
"""

import hashlib
import os
import queue
import socket
import struct
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from fakemodem import hdlc, netstack  # noqa: E402
from fakemodem.__main__ import main as fm_main  # noqa: E402

BIG = os.urandom(150000)
PROXY_REQ = ''
SMALL = os.urandom(12000)
FAILS = []


def check(cond, what):
    print(("  PASS  " if cond else "  FAIL  ") + what)
    if not cond:
        FAILS.append(what)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = BIG if self.path == "/big" else SMALL
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class XP(object):
    def __init__(self, port):
        self.s = socket.create_connection(("127.0.0.1", port))
        self.text = b""
        self.ppp = False
        self.q = queue.Queue()
        self.d = hdlc.Deframer()
        self.lock = threading.Lock()
        t = threading.Thread(target=self._rx)
        t.daemon = True
        t.start()

    def _rx(self):
        while True:
            try:
                data = self.s.recv(65536)
            except OSError:
                return
            if not data:
                return
            with self.lock:
                if not self.ppp:
                    self.text += data
                    if b"CONNECT" in self.text:
                        self.ppp = True
                        rest = self.text.split(b"CONNECT", 1)[1]
                        data = rest[rest.find(b"\n") + 1:] if b"\n" in rest else b""
                    else:
                        continue
                else:
                    self.text += b""
            for f in self.d.feed(data):
                self.q.put(hdlc.decode_frame(f))

    def at(self, cmd, expect, timeout=5):
        with self.lock:
            self.text = b""
        self.s.sendall(cmd.encode() + b"\r")
        end = time.time() + timeout
        while time.time() < end:
            with self.lock:
                if expect.encode() in self.text:
                    return self.text.decode("latin-1")
            time.sleep(0.02)
        return self.text.decode("latin-1")

    def send(self, proto, payload):
        self.s.sendall(hdlc.encode(proto, payload))

    def recv(self, want=None, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            try:
                proto, p = self.q.get(timeout=0.1)
            except queue.Empty:
                continue
            if want is None or want(proto, p):
                return proto, p
            self.unhandled(proto, p)
        return None, None

    def unhandled(self, proto, p):
        pass


def cp(code, ident, data=b""):
    return struct.pack("!BBH", code, ident, len(data) + 4) + data


def opt(t, v):
    return struct.pack("!BB", t, len(v) + 2) + v


ME = bytes([172, 31, 233, 2])
GW = bytes([172, 31, 233, 1])


def ip(proto, dst, payload, src=None):
    return netstack.ip_packet(proto, src or ME, dst, payload, 1)


def udp(dst, sport, dport, data):
    seg = struct.pack("!HHHH", sport, dport, 8 + len(data), 0) + data
    cs = netstack.l4_checksum(17, ME, dst, seg)
    return ip(17, dst, seg[:6] + struct.pack("!H", cs) + seg[8:])


def tcp(dst, sport, dport, seq, ack, flags, data=b"", wnd=17520, opts=b""):
    off = (20 + len(opts)) // 4
    seg = struct.pack("!HHIIBBHHH", sport, dport, seq, ack, off << 4, flags, wnd, 0, 0) + opts + data
    cs = netstack.l4_checksum(6, ME, dst, seg)
    return ip(6, dst, seg[:16] + struct.pack("!H", cs) + seg[18:])


def parse_ip(p):
    ihl = (p[0] & 15) * 4
    return p[9], p[12:16], p[ihl:struct.unpack("!H", p[2:4])[0]]


def is_ip(proto, p):
    return proto == 0x21


def dns_query(name, ident=0x1234, qtype=1):
    q = struct.pack("!HHHHHH", ident, 0x0100, 1, 0, 0, 0)
    for part in name.split("."):
        q += bytes([len(part)]) + part.encode()
    return q + b"\x00" + struct.pack("!HH", qtype, 1)


def tcp_fetch(xp, dst, dport, path, sport):
    """Minimal XP-like TCP client. Returns (body, seconds) or (None, why)."""
    seq = 1000
    xp.send(0x21, tcp(dst, sport, dport, seq, 0, netstack.SYN, opts=struct.pack("!BBH", 2, 4, 1460)))

    def mine(proto, p):
        if proto != 0x21:
            return False
        pr, src, seg = parse_ip(p)
        return pr == 6 and src == dst and struct.unpack("!H", seg[2:4])[0] == sport

    _, p = xp.recv(mine, 15)
    if p is None:
        return None, "no SYN-ACK"
    _, _, seg = parse_ip(p)
    flags = seg[13]
    if flags & netstack.RST:
        return None, "RST"
    if not (flags & netstack.SYN):
        return None, "unexpected flags %x" % flags
    their = (struct.unpack("!I", seg[4:8])[0] + 1) % netstack.MOD
    seq += 1
    req = (("GET %s HTTP/1.0\r\nHost: x\r\n\r\n" % path) if path else PROXY_REQ).encode()
    xp.send(0x21, tcp(dst, sport, dport, seq, their, netstack.ACK))
    xp.send(0x21, tcp(dst, sport, dport, seq, their, netstack.ACK | netstack.PSH, req))
    seq += len(req)
    data = bytearray()
    t0 = time.time()
    got_fin = False
    while not got_fin:
        _, p = xp.recv(mine, 20)
        if p is None:
            return None, "stalled after %d bytes" % len(data)
        _, _, seg = parse_ip(p)
        off = (seg[12] >> 4) * 4
        s = struct.unpack("!I", seg[4:8])[0]
        fl = seg[13]
        pl = seg[off:]
        if fl & netstack.RST:
            return None, "RST mid-transfer"
        if s == their and pl:
            data += pl
            their = (their + len(pl)) % netstack.MOD
        if fl & netstack.FIN and s == (their if not pl else their - len(pl)) % netstack.MOD or \
                (fl & netstack.FIN and s + len(pl) == their):
            their = (their + 1) % netstack.MOD
            got_fin = True
        xp.send(0x21, tcp(dst, sport, dport, seq, their, netstack.ACK))
    dt = time.time() - t0
    xp.send(0x21, tcp(dst, sport, dport, seq, their, netstack.FIN | netstack.ACK))
    body = bytes(data).split(b"\r\n\r\n", 1)[1] if b"\r\n\r\n" in data else b""
    return body, dt


def run_call(port, fast, number="5551234", connect="CONNECT 56000", rate=(3500, 7000)):
    xp = XP(port)
    r = xp.at("AT&FE0V1&C1&D2S0=0", "OK")
    check("OK" in r, "init string answered OK")
    r = xp.at("ATI3", "OK")
    check("FakeModem" in r, "ATI3 identifies the modem")
    r = xp.at("ATS7=60S7?", "OK")
    check("060" in r, "S-registers set/read")
    r = xp.at("ATDT" + number, "CONNECT", timeout=40)
    check(connect in r, "ATDT%s -> %s" % (number, connect))

    # ---- LCP
    magic = b"\x12\x34\x56\x78"
    xp.send(0xC021, cp(1, 1, opt(1, b"\x05\xdc") + opt(2, b"\0\0\0\0") + opt(5, magic) +
                       opt(7, b"") + opt(8, b"") + opt(13, b"\x06")))
    acked_them = acked_us = False
    auth_pap = False
    end = time.time() + 10
    while time.time() < end and not (acked_them and acked_us):
        proto, p = xp.recv(lambda pr, p: pr == 0xC021, 2)
        if p is None:
            continue
        code, ident = p[0], p[1]
        if code == 1:
            body = p[4:]
            auth_pap = b"\x03\x04\xc0\x23" in body
            xp.send(0xC021, cp(2, ident, body))
            acked_them = True
        elif code == 4:
            check(p[4] == 13, "LCP rejects the Callback option")
            xp.send(0xC021, cp(1, 2, opt(1, b"\x05\xdc") + opt(2, b"\0\0\0\0") +
                               opt(5, magic) + opt(7, b"") + opt(8, b"")))
        elif code == 2:
            acked_us = True
    check(acked_them and acked_us, "LCP negotiated")
    check(auth_pap, "server asks for PAP login")

    xp.send(0xC021, cp(9, 7, magic + b"ping"))
    _, p = xp.recv(lambda pr, p: pr == 0xC021 and p[0] == 10, 5)
    check(p is not None, "LCP echo answered")

    # ---- PAP
    user, pw = b"surfer", b"test-pass-123"
    xp.send(0xC023, cp(1, 1, bytes([len(user)]) + user + bytes([len(pw)]) + pw))
    _, p = xp.recv(lambda pr, p: pr == 0xC023, 5)
    check(p is not None and p[0] == 2, "PAP login accepted")

    # ---- IPCP
    zero = b"\0\0\0\0"
    xp.send(0x8021, cp(1, 1, opt(2, b"\x00\x2d\x0f\x01") + opt(3, zero) + opt(129, zero) +
                       opt(130, zero) + opt(131, zero) + opt(132, zero)))
    got_ip = None
    ipcp_ok = acked_srv = False
    ident = 1
    end = time.time() + 10
    while time.time() < end and not (ipcp_ok and acked_srv):
        _, p = xp.recv(lambda pr, p: pr == 0x8021, 2)
        if p is None:
            continue
        code = p[0]
        if code == 1:
            xp.send(0x8021, cp(2, p[1], p[4:]))
            acked_srv = True
        elif code == 4:
            ident += 1
            xp.send(0x8021, cp(1, ident, opt(3, zero) + opt(129, zero) + opt(131, zero)))
        elif code == 3:
            o = p[4:]
            vals = {}
            i = 0
            while i < len(o):
                vals[o[i]] = o[i + 2:i + o[i + 1]]
                i += o[i + 1]
            got_ip = vals.get(3)
            ident += 1
            xp.send(0x8021, cp(1, ident, opt(3, vals[3]) + opt(129, vals[129]) + opt(131, vals[131])))
        elif code == 2:
            ipcp_ok = True
    check(ipcp_ok and acked_srv, "IPCP negotiated")
    check(got_ip == ME, "XP was given IP 172.31.233.2")

    xp.send(0x80FD, cp(1, 1, opt(18, b"\x01\x00\x00\x00")))
    _, p = xp.recv(lambda pr, p: pr == 0xC021 and p[0] == 8, 5)
    check(p is not None, "compression (CCP) protocol-rejected")

    # ---- ping gateway
    echo = b"\x08\x00\x00\x00\x00\x01\x00\x01abcdefgh"
    echo = echo[:2] + struct.pack("!H", netstack.checksum(echo)) + echo[4:]
    xp.send(0x21, ip(1, GW, echo))
    _, p = xp.recv(lambda pr, p: is_ip(pr, p) and p[9] == 1, 5)
    check(p is not None and parse_ip(p)[2][0] == 0, "ping the gateway answered")

    # ---- spoof protection
    xp.send(0x21, udp(b"\x08\x08\x08\x08", 5000, 53, dns_query("example.com")) [:12] +
            b"\x01\x02\x03\x04" + udp(b"\x08\x08\x08\x08", 5000, 53, dns_query("example.com"))[16:])

    # ---- DNS through the safe resolver
    xp.send(0x21, udp(GW, 1053, 53, dns_query("example.com")))
    _, p = xp.recv(lambda pr, p: is_ip(pr, p) and p[9] == 17, 8)
    ok = p is not None
    if ok:
        u = parse_ip(p)[2]
        ok = struct.unpack("!H", u[8 + 6:8 + 8])[0] > 0  # answer count
    check(ok, "DNS lookup of example.com via Quad9 (needs internet)")

    xp.send(0x21, udp(GW, 1054, 53, dns_query("evil-tracker.test", 0x4321)))
    _, p = xp.recv(lambda pr, p: is_ip(pr, p) and p[9] == 17, 5)
    rcode = parse_ip(p)[2][8 + 3] & 15 if p else None
    check(rcode == 3, "blocklisted name answered with 'does not exist'")

    # ---- TCP via NAT (local web server, allowed for the test)
    lo = b"\x7f\x00\x00\x01"
    body, dt = tcp_fetch(xp, lo, HTTP_PORT, "/small", 40001)
    check(body == SMALL, "download 12 KB through the NAT")
    if body == SMALL and not fast:
        speed = len(SMALL) / dt
        print("        throttled speed: %.1f KB/s" % (speed / 1000))
        check(rate[0] < speed < rate[1], "speed is right for %s" % connect)
    if fast:
        body, dt = tcp_fetch(xp, lo, HTTP_PORT, "/big", 40002)
        ok = body is not None and hashlib.sha1(body).digest() == hashlib.sha1(BIG).digest()
        check(ok, "download 150 KB unthrottled, byte-perfect (%s)" % (
            "%.1fs" % dt if ok else dt))

    # ---- the built-in web proxy (how XP's browser uses the modem)
    def via_proxy(req, sport):
        global PROXY_REQ
        PROXY_REQ = req
        return tcp_fetch(xp, GW, 8080, None, sport)
    body, dt = via_proxy("GET http://127.0.0.1:%d/small HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                         "Proxy-Connection: keep-alive\r\n\r\n" % HTTP_PORT, 40020)
    check(body == SMALL, "web proxy: download through 172.31.233.1:8080")
    body, dt = via_proxy("GET http://evil-tracker.test/ HTTP/1.1\r\nHost: evil-tracker.test\r\n\r\n", 40021)
    check(body is not None and b"blocklist" in body, "web proxy: blocklisted site shows a block page")
    body, dt = via_proxy("GET http://192.168.1.1/ HTTP/1.1\r\nHost: 192.168.1.1\r\n\r\n", 40022)
    check(body is not None and b"blocked" in body, "web proxy: home router page is blocked")
    body, dt = via_proxy("GET http://example.com/ HTTP/1.1\r\nHost: example.com\r\n\r\n", 40023)
    check(body is not None and b"Example Domain" in body, "web proxy: real website example.com (needs internet)")
    body, dt = via_proxy("CONNECT example.com:443 HTTP/1.1\r\nHost: example.com:443\r\n\r\n", 40024)
    check(body == b"" or dt == "stalled after 39 bytes", "web proxy: https tunnel opens (200 Connection established) [%s]" % dt)

    # ---- the HTTPS helper (old IE asks http://, FakeModem fetches https://)
    if fast:
        body, dt = via_proxy("GET http://en.wikipedia.org/wiki/Modem HTTP/1.1\r\n"
                             "Host: en.wikipedia.org\r\nUser-Agent: Mozilla/4.0 (compatible; MSIE 6.0; "
                             "Windows NT 5.1)\r\nAccept-Encoding: gzip, deflate\r\n\r\n", 40030)
        ok = body is not None and b"odem" in body and b"https://" not in body and len(body) > 20000
        check(ok, "https helper: Wikipedia over modern TLS, links rewritten (%s)" % (
            "%d bytes" % len(body) if body is not None else dt))
        body, dt = via_proxy("GET http://en.wikipedia.org/wiki/Hayes_AT_command_set HTTP/1.1\r\n"
                             "Host: en.wikipedia.org\r\nUser-Agent: Mozilla/4.0 (compatible; MSIE 6.0; Windows NT 5.1)\r\n\r\n", 40031)
        check(body is not None and b"Hayes" in body, "https helper: second page, site remembered (%s)" % (body[:300] if body is not None else dt))
        body, dt = via_proxy("GET http://expired.badssl.com/ HTTP/1.1\r\nHost: expired.badssl.com\r\n\r\n", 40032)
        body2, dt2 = via_proxy("GET http://self-signed.badssl.com/ HTTP/1.1\r\n"
                               "Host: self-signed.badssl.com\r\n\r\n", 40033)
        check(body is not None and b"Unsafe website" in body and body2 is not None and
              b"Unsafe website" in body2, "https helper: bad certificates are refused (%r %r)" % ((body or dt)[:200], (body2 or dt2)[:200]))
        body, dt = via_proxy("GET http://neverssl.com/ HTTP/1.1\r\nHost: neverssl.com\r\nUser-Agent: Mozilla/4.0 (compatible; MSIE 6.0; Windows NT 5.1)\r\n\r\n", 40034)
        check(body is not None and b"NeverSSL" in body, "https helper: http-only site still works (%s)" % (body[:300] if body is not None else dt))

    # ---- "whole PC" mode: DNS answers stand-in 172.31.x addresses
    xp.send(0x21, udp(GW, 1060, 53, dns_query("example.com", 0x5555)))
    _, p = xp.recv(lambda pr, p: is_ip(pr, p) and p[9] == 17 and parse_ip(p)[2][:2] == b"\x00\x35", 8)
    fake = p is not None and netstack.dns.answers_a(parse_ip(p)[2][8:])
    check(bool(fake) and all(a.startswith("172.31.") for a in fake),
          "DNS answers stand-in modem-line addresses (%s)" % fake)
    xp.send(0x21, udp(GW, 1062, 53, dns_query("example.com", 0x7777, qtype=28)))
    _, p = xp.recv(lambda pr, p: is_ip(pr, p) and p[9] == 17 and parse_ip(p)[2][8:10] == b"\x77\x77", 8)
    msg = p is not None and parse_ip(p)[2][8:]
    check(bool(msg) and struct.unpack("!H", msg[6:8])[0] == 0 and (msg[3] & 15) == 0,
          "no IPv6 (AAAA) answers, so nothing can skip the modem over IPv6")
    stand_in = netstack.FAKE_IPS.fake_for("127.0.0.1")       # = our local test server
    body, dt = tcp_fetch(xp, stand_in, HTTP_PORT, "/small", 40040)
    check(body == SMALL, "download through a stand-in address goes over the modem")
    # XP asking the modem's DNS from its Ethernet address (LAN adapter DNS)
    lan = b"\xc0\xa8\x01\x32"
    xp.send(0x21, ip(17, GW, udp(GW, 1061, 53, dns_query("example.com", 0x6666))[20:], src=lan))
    _, p = xp.recv(lambda pr, p: is_ip(pr, p) and p[9] == 17 and p[16:20] == lan, 8)
    check(p is not None, "DNS question from the Ethernet address is answered")
    unknown = socket.inet_aton("172.31.150.150")
    body, why = tcp_fetch(xp, unknown, 80, "/", 40041)
    check(why == "RST", "unknown stand-in address is refused")

    # ---- safety blocks
    body, why = tcp_fetch(xp, b"\xc0\xa8\x01\x01", 80, "/", 40010)
    check(why == "RST", "home router 192.168.1.1 is blocked")
    body, why = tcp_fetch(xp, b"\x08\x08\x08\x08", 445, "/", 40011)
    check(why == "RST", "SMB port 445 to internet is blocked")

    # ---- hang up like XP: +++ then ATH
    time.sleep(1.2)
    with xp.lock:
        xp.ppp = False
        xp.text = b""
    xp.s.sendall(b"+++")
    end = time.time() + 4
    while time.time() < end and b"OK" not in xp.text:
        time.sleep(0.05)
    check(b"OK" in xp.text, "+++ escape returns to command mode")
    r = xp.at("ATH0", "OK")
    check("OK" in r, "ATH0 hangs up")
    r = xp.at("ATO", "NO CARRIER")
    check("NO CARRIER" in r, "after hang-up there is no call to return to")
    xp.s.close()


def start_modem(port, fast):
    ini = os.path.join(tempfile.gettempdir(), "fm_test_%d.ini" % port)
    bl = os.path.join(tempfile.gettempdir(), "fm_test_block.txt")
    with open(bl, "w") as f:
        f.write("# test\nevil-tracker.test\n")
    with open(ini, "w") as f:
        f.write("[modem]\nport = tcp:127.0.0.1:%d\ndial_seconds = 1\n" % port)
        f.write("[sound]\nenabled = no\n")
        f.write("[login]\nusername = surfer\npassword = test-pass-123\n")
        f.write("[safety]\nallow_lan_hosts = 127.0.0.1\nallow_tcp_ports = 80,443,%d\n"
                "blocklist = %s\n" % (HTTP_PORT, bl))
        f.write("[log]\nlogfile =\n")
    args = ["-c", ini] + (["--fast"] if fast else [])
    t = threading.Thread(target=fm_main, args=(args,))
    t.daemon = True
    t.start()
    time.sleep(0.8)


if __name__ == "__main__":
    srv = HTTPServer(("127.0.0.1", 0), Handler)
    HTTP_PORT = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print("== call 1: real 56k speed ==")
    start_modem(23231, fast=False)
    run_call(23231, fast=False)
    print("== call 2: ISDN 128k (dial 128) ==")
    start_modem(23233, fast=False)
    run_call(23233, fast=False, number="128", connect="CONNECT 128000", rate=(9000, 14500))
    print("== call 2b: FM-72, FakeModem's own modem (dial 72) ==")
    start_modem(23234, fast=False)
    run_call(23234, fast=False, number="72", connect="CONNECT 72000", rate=(5000, 8500))
    print("== call 2c: FM-512, FakeModem's own turbo modem (dial 512) ==")
    start_modem(23235, fast=False)
    run_call(23235, fast=False, number="512", connect="CONNECT 512000", rate=(30000, 56000))
    print("== call 3: unthrottled, big download ==")
    start_modem(23232, fast=True)
    run_call(23232, fast=True)
    print()
    print("ALL PASSED" if not FAILS else "%d FAILED: %s" % (len(FAILS), FAILS))
    sys.exit(1 if FAILS else 0)
