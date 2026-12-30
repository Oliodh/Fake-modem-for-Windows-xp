"""Outbound-only NAT: turns XP's IP packets into normal sockets.

Windows XP sends IP packets over PPP. FakeModem does not route them; it
reads them, and for each TCP connection or UDP flow XP starts, it opens an
ordinary socket on this computer (which uses your Ethernet/Wi-Fi). Replies
are packed back into IP packets for XP. Since nothing is routed, nothing on
the internet can ever reach XP directly.

Supported: TCP (web, etc.), UDP (allowed ports), DNS (through the safe
resolver + blocklist), ping to the gateway address, and a web proxy on
GATEWAY:8080.

The proxy is what makes FakeModem work on the XP computer itself: there the
dial-up connection must NOT become XP's default route (or FakeModem's own
Ethernet traffic would loop back into the modem), so the web browser is set
to use the proxy, which lives on the modem link.
"""

import errno
import logging
import os
import select
import socket
import struct
import threading
import time

from . import dns
from .firewall import is_private
from . import webhelper

log = logging.getLogger("fakemodem.net")
conlog = logging.getLogger("fakemodem.connections")

FIN, SYN, RST, PSH, ACK = 0x01, 0x02, 0x04, 0x08, 0x10
MOD = 1 << 32
RCV_WINDOW = 32768
SENDBUF_MAX = 65536
BACKLOG_LIMIT = 1600         # bytes queued on the "phone line" before we pause


def dst_is_gw_dns(pkt, ihl, gw):
    return (bytes(pkt[16:20]) == gw and len(pkt) >= ihl + 4
            and struct.unpack("!H", pkt[ihl + 2:ihl + 4])[0] == 53)


def seq_lt(a, b):
    return ((a - b) & 0xFFFFFFFF) > 0x7FFFFFFF


def seq_le(a, b):
    return a == b or seq_lt(a, b)


def checksum(data):
    if len(data) % 2:
        data = data + b"\x00"
    s = sum(struct.unpack("!%dH" % (len(data) // 2), data))
    while s >> 16:
        s = (s & 0xFFFF) + (s >> 16)
    return (~s) & 0xFFFF


def ip_packet(proto, src, dst, payload, ident):
    hdr = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + len(payload), ident & 0xFFFF,
                      0x4000, 64, proto, 0, src, dst)
    c = checksum(hdr)
    return hdr[:10] + struct.pack("!H", c) + hdr[12:] + payload


def l4_checksum(proto, src, dst, seg):
    pseudo = src + dst + struct.pack("!BBH", 0, proto, len(seg))
    return checksum(pseudo + seg)


class TcpConn(object):
    def __init__(self, key, sock, iss, rcv_nxt, mss):
        self.key = key            # (client_port, dst_ip, dst_port)
        self.sock = sock
        self.state = "CONNECTING"
        self.iss = iss
        self.snd_una = iss
        self.snd_nxt = (iss + 1) % MOD
        self.sendbuf = bytearray()      # data from snd_una (+1 for SYN) on
        self.rcv_nxt = rcv_nxt
        self.peer_wnd = 8192
        self.mss = mss
        self.to_host = bytearray()
        self.host_eof = False
        self.fin_sent = False
        self.fin_acked = False
        self.client_fin = False
        self.shut_wr = False
        self.rto = 3.0
        self.rto_at = 0.0
        self.retries = 0
        self.created = time.time()
        self.last = time.time()
        self.adv_wnd = RCV_WINDOW
        self.bytes_in = 0
        self.bytes_out = 0
        self.proxy = None         # ProxyState for connections to GATEWAY:8080

    def upstream_open(self):
        return self.sock is not None and (self.proxy is None or self.proxy.stage == "OPEN")

    def upstream_connecting(self):
        if self.proxy is not None:
            return self.proxy.stage == "CONNECT"
        return self.state == "CONNECTING"


class FakeIPs(object):
    """Stand-in addresses that only exist on the modem line.

    FakeModem's DNS answers with these instead of the real addresses.
    Windows sends traffic for 172.31.x.x over the dial-up link (that is the
    modem's own network), so EVERY program, not just the browser, has to
    go through FakeModem: modem speed, firewall rules and all. FakeModem
    itself talks to the real addresses over the Ethernet cable.
    """
    FIRST = (172 << 24) | (31 << 16) | 1          # 172.31.0.1
    LAST = (172 << 24) | (31 << 16) | (199 << 8) | 254   # 172.31.199.254

    def __init__(self):
        self.lock = threading.Lock()
        self.to_fake = {}
        self.to_real = {}
        self.next = self.FIRST

    def is_fake(self, ip):
        n = struct.unpack("!I", socket.inet_aton(ip))[0]
        return self.FIRST <= n <= self.LAST

    def fake_for(self, real):
        with self.lock:
            f = self.to_fake.get(real)
            if f is None:
                while True:
                    n = self.next
                    self.next = self.FIRST if n >= self.LAST else n + 1
                    if n & 0xFF not in (0, 255):
                        break
                f = socket.inet_ntoa(struct.pack("!I", n))
                old = self.to_real.pop(f, None)       # pool wrapped round
                if old is not None:
                    self.to_fake.pop(old, None)
                self.to_fake[real] = f
                self.to_real[f] = real
            return socket.inet_aton(f)

    def real_for(self, fake):
        with self.lock:
            return self.to_real.get(fake)


FAKE_IPS = FakeIPs()          # shared by all calls, so XP's DNS cache stays valid


class ProxyState(object):
    def __init__(self):
        self.stage = "HDR"        # HDR -> RESOLVE -> CONNECT -> OPEN, or DONE
        self.host = ""
        self.port = 80
        self.tunnel = False
        self.request = b""
        self.helper = False       # fetched by the HTTPS helper (webhelper.py)
        self.scheme = "http"
        self.method = "GET"
        self.path = "/"
        self.headers = []
        self.body = b""
        self.started = time.time()


ERROR_PAGE = (
    "<html><head><title>FakeModem</title></head><body bgcolor=#c0c0c0>"
    "<h2>FakeModem 56K stopped this page</h2><p><b>%s</b></p><p>%s</p>"
    "<hr><small>FakeModem safety filter</small></body></html>")


class NetStack(object):
    def __init__(self, cfg, session, firewall, blocklist, rate_fn=None):
        self.cfg = cfg
        self.sess = session
        self.fw = firewall
        self.blocklist = blocklist
        self.gw = cfg.gateway_ip_bytes
        self.client = cfg.client_ip_bytes
        self.lock = threading.RLock()
        self.tcp = {}
        self.udp = {}               # key -> [sock, last_used]
        self.dnsq = {}              # sock -> [client_port, orig_dst, query, sent_at, server_idx]
        self.graveyard = []
        self.names = {}             # ip -> hostname (for nicer logs)
        self.ident = 0
        self.rr = 0
        self.running = True
        self.down_rate = (cfg.down_bps / 10.0) if cfg.down_bps else 0
        self.rate_fn = rate_fn          # the current call's speed (bytes/s)
        self.helper = webhelper.get_helper() if cfg.https_helper else None
        self.thread = threading.Thread(target=self._loop, name="netstack")
        self.thread.daemon = True
        self.thread.start()

    # ================================================================ output
    def _send_ip(self, proto, src, dst, payload):
        self.ident += 1
        self.sess.send_ip(ip_packet(proto, src, dst, payload, self.ident))

    def _send_tcp(self, c, flags, data=b"", seq=None, opts=b""):
        dst_ip = socket.inet_aton(c.key[1])
        if seq is None:
            seq = c.snd_nxt
        wnd = max(0, RCV_WINDOW - len(c.to_host))
        c.adv_wnd = wnd
        off = (20 + len(opts)) // 4
        hdr = struct.pack("!HHIIBBHHH", c.key[2], c.key[0], seq, c.rcv_nxt if flags & ACK else 0,
                          off << 4, flags, wnd, 0, 0) + opts
        seg = hdr + bytes(data)
        cs = l4_checksum(6, dst_ip, self.client, seg)
        seg = seg[:16] + struct.pack("!H", cs) + seg[18:]
        self._send_ip(6, dst_ip, self.client, seg)

    def _rst_reply(self, sport, dst, dport, seq, ack, had_ack, seglen):
        """Refuse a connection attempt (XP sees "connection refused")."""
        if had_ack:
            flags, s, a = RST, ack, 0
        else:
            flags, s, a = RST | ACK, 0, (seq + seglen) % MOD
        hdr = struct.pack("!HHIIBBHHH", dport, sport, s, a, 5 << 4, flags, 0, 0, 0)
        cs = l4_checksum(6, dst, self.client, hdr)
        hdr = hdr[:16] + struct.pack("!H", cs) + hdr[18:]
        self._send_ip(6, dst, self.client, hdr)

    def _send_udp(self, src_ip_b, sport, dport, data, to=None):
        to = to or self.client
        seg = struct.pack("!HHHH", sport, dport, 8 + len(data), 0) + bytes(data)
        cs = l4_checksum(17, src_ip_b, to, seg) or 0xFFFF
        seg = seg[:6] + struct.pack("!H", cs) + seg[8:]
        self._send_ip(17, src_ip_b, to, seg)

    # ================================================================ input
    def from_client(self, pkt):
        with self.lock:
            if not self.running:
                return
            try:
                self._handle(pkt)
            except Exception:
                log.exception("Bad packet from XP (ignored)")

    def _handle(self, pkt):
        if len(pkt) < 20 or pkt[0] >> 4 != 4:
            return
        ihl = (pkt[0] & 0x0F) * 4
        total = struct.unpack("!H", pkt[2:4])[0]
        frag = struct.unpack("!H", pkt[6:8])[0]
        proto = pkt[9]
        src, dst = bytes(pkt[12:16]), bytes(pkt[16:20])
        if src != self.client:
            # One exception: XP may ask the modem's DNS from its Ethernet
            # address (in "whole PC" mode). Only DNS, only to the gateway.
            ihl0 = (pkt[0] & 0x0F) * 4
            if not (pkt[9] == 17 and dst_is_gw_dns(pkt, ihl0, self.gw)
                    and is_private(socket.inet_ntoa(src))):
                log.warning("SECURITY: dropped spoofed packet from %s", socket.inet_ntoa(src))
                return
        if frag & 0x3FFF:
            return                                  # fragments: not supported
        body = bytes(pkt[ihl:total])
        if src != self.client:
            self._udp_in(dst, body, peer=src)
        elif proto == 6:
            self._tcp_in(dst, body)
        elif proto == 17:
            self._udp_in(dst, body)
        elif proto == 1:
            self._icmp_in(dst, body)

    # ---- ICMP ------------------------------------------------------------
    def _icmp_in(self, dst, body):
        if dst == self.gw and len(body) >= 8 and body[0] == 8:
            reply = b"\x00\x00\x00\x00" + body[4:]
            cs = checksum(reply)
            reply = reply[:2] + struct.pack("!H", cs) + reply[4:]
            self._send_ip(1, self.gw, self.client, reply)

    # ---- UDP / DNS -------------------------------------------------------
    def _udp_in(self, dst, body, peer=None):
        if len(body) < 8:
            return
        sport, dport, ln = struct.unpack("!HHH", body[:6])
        data = body[8:ln]
        dst_s = socket.inet_ntoa(dst)
        if dport == 53:
            self._dns_query(sport, dst, data, peer)
            return
        if dst == self.gw or peer is not None:
            return
        real = dst_s
        if FAKE_IPS.is_fake(dst_s):
            real = FAKE_IPS.real_for(dst_s)
            if real is None:
                return
        ok, why = self.fw.check_udp(real, dport)
        if not ok:
            conlog.info("BLOCK udp %s:%d (%s)", dst_s, dport, why)
            return
        key = (sport, dst_s, dport)
        ent = self.udp.get(key)
        if ent is None:
            if len(self.udp) >= self.cfg.max_connections:
                return
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setblocking(False)
            ent = [s, time.time()]
            self.udp[key] = ent
            conlog.info("ALLOW udp %s:%d", self._label(real), dport)
        ent[1] = time.time()
        try:
            ent[0].sendto(data, (real, dport))
        except socket.error:
            pass

    def _dns_query(self, sport, orig_dst, data, peer=None):
        q = dns.question(data)
        if q is None:
            return
        name, qtype, qend = q
        if self.blocklist.blocked(name):
            conlog.info("BLOCK dns %s (in blocklist)", name)
            self._send_udp(orig_dst, 53, sport, dns.refuse(data, qend), peer)
            return
        if self.cfg.fake_ip_dns and qtype in (28, 65):
            # Whole-PC mode: no IPv6 addresses (AAAA) or address hints (HTTPS
            # records), or programs could connect to the real address over
            # IPv6 / the normal network and skip the modem. IPv4 only.
            self._send_udp(orig_dst, 53, sport, dns.no_data(data, qend), peer)
            return
        if len(self.dnsq) > 64:
            return
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setblocking(False)
        self.dnsq[s] = [sport, orig_dst, data, time.time(), 0, None, peer]
        self._dns_send(s)

    def _resolve(self, name, callback):
        """Look up `name` with the safe DNS servers; callback(list_of_ips)."""
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setblocking(False)
        query = dns.build_query(name, struct.unpack("!H", os.urandom(2))[0])
        self.dnsq[s] = [0, None, query, time.time(), 0, callback, None]
        self._dns_send(s)

    def _dns_send(self, s):
        ent = self.dnsq[s]
        servers = self.cfg.dns_servers
        try:
            s.sendto(ent[2], (servers[ent[4] % len(servers)], 53))
        except socket.error:
            pass
        ent[3] = time.time()

    def _dns_answer(self, s):
        ent = self.dnsq.pop(s, None)
        try:
            data = s.recv(4096)
        except socket.error:
            data = b""
        self.graveyard.append(s)
        if not ent:
            return
        if not data:
            if ent[5]:
                ent[5]([])
            return
        q = dns.question(data)
        ips = dns.answers_a(data)
        for ip in ips:
            if q:
                self.names[ip] = q[0]
        if len(self.names) > 2000:
            self.names.clear()
        if ent[5]:
            ent[5](ips)
        else:
            if self.cfg.fake_ip_dns:
                data = dns.rewrite_a(data, FAKE_IPS.fake_for)
            self._send_udp(ent[1], 53, ent[0], data, ent[6])

    def _label(self, ip):
        if FAKE_IPS.is_fake(ip):
            ip = FAKE_IPS.real_for(ip) or ip
        n = self.names.get(ip)
        return "%s (%s)" % (n, ip) if n else ip

    # ---- TCP -------------------------------------------------------------
    def _tcp_in(self, dst, seg):
        if len(seg) < 20:
            return
        sport, dport, seq, ack, offb, flags, wnd = struct.unpack("!HHIIBBH", seg[:16])
        off = (offb >> 4) * 4
        payload = seg[off:]
        dst_s = socket.inet_ntoa(dst)
        key = (sport, dst_s, dport)
        c = self.tcp.get(key)
        seglen = len(payload) + (1 if flags & SYN else 0) + (1 if flags & FIN else 0)

        if flags & SYN and not flags & ACK:
            if c is not None:
                if (seq + 1) % MOD == c.rcv_nxt:
                    if c.state == "SYNACK":
                        self._send_synack(c)
                    return
                self._kill(c, rst=False)
            self._new_conn(key, dst, seq, wnd, seg[20:off])
            return

        if c is None:
            if not flags & RST:
                self._rst_reply(sport, dst, dport, seq, ack, flags & ACK, seglen)
            return
        c.last = time.time()
        if flags & RST:
            self._kill(c, rst=False)
            return
        if flags & ACK:
            self._on_ack(c, ack, wnd)
            if c.key not in self.tcp:
                return
        if c.state == "CONNECTING":
            return
        if payload or flags & FIN:
            if seq == c.rcv_nxt:
                space = max(0, RCV_WINDOW - len(c.to_host))
                take = payload[:space]
                if take:
                    c.to_host += take
                    c.rcv_nxt = (c.rcv_nxt + len(take)) % MOD
                    c.bytes_out += len(take)
                if flags & FIN and len(take) == len(payload) and not c.client_fin:
                    c.client_fin = True
                    c.rcv_nxt = (c.rcv_nxt + 1) % MOD
            self._send_tcp(c, ACK)      # ack (or dup-ack when out of order)
            if c.proxy is not None and c.key in self.tcp:
                if c.proxy.stage == "HDR":
                    self._proxy_header(c)
                elif c.proxy.stage == "DONE":
                    del c.to_host[:]
                if c.client_fin and c.proxy.stage in ("HDR", "RESOLVE", "CONNECT"):
                    self._kill(c)
                    return
        self._maybe_done(c)

    def _new_conn(self, key, dst, seq, wnd, opts):
        sport, dst_s, dport = key
        if dst == self.gw:
            if dport != self.cfg.proxy_port or not self.cfg.proxy_port:
                self._rst_reply(sport, dst, dport, seq, 0, False, 1)
                return
            if len(self.tcp) >= self.cfg.max_connections:
                self._rst_reply(sport, dst, dport, seq, 0, False, 1)
                return
            iss = struct.unpack("!I", os.urandom(4))[0]
            c = TcpConn(key, None, iss, (seq + 1) % MOD, self._mss(opts))
            c.peer_wnd = wnd
            c.proxy = ProxyState()
            self.tcp[key] = c
            self._connected(c)
            return
        real = dst_s
        if FAKE_IPS.is_fake(dst_s):
            real = FAKE_IPS.real_for(dst_s)
            if real is None:                  # unknown stand-in address
                self._rst_reply(sport, dst, dport, seq, 0, False, 1)
                return
        ok, why = self.fw.check_tcp(real, dport)
        if ok and len(self.tcp) >= self.cfg.max_connections:
            ok, why = False, "too many connections (max_connections)"
        if not ok:
            conlog.info("BLOCK tcp %s:%d (%s)", self._label(real), dport, why)
            self._rst_reply(sport, dst, dport, seq, 0, False, 1)
            return
        mss = self._mss(opts)
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setblocking(False)
        try:
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except socket.error:
            pass
        err = s.connect_ex((real, dport))
        iss = struct.unpack("!I", os.urandom(4))[0]
        c = TcpConn(key, s, iss, (seq + 1) % MOD, mss)
        c.peer_wnd = wnd
        self.tcp[key] = c
        conlog.info("ALLOW tcp %s:%d", self._label(real), dport)
        if err not in (0, errno.EINPROGRESS, errno.EWOULDBLOCK, 10035, 10036):
            self._connect_failed(c)

    def _mss(self, opts):
        mss = 536
        i = 0
        while i < len(opts):
            kind = opts[i]
            if kind == 0:
                break
            if kind == 1:
                i += 1
                continue
            if i + 1 >= len(opts):
                break
            ln = opts[i + 1]
            if kind == 2 and ln == 4:
                mss = struct.unpack("!H", opts[i + 2:i + 4])[0]
            i += max(2, ln)
        return max(256, min(mss, self.sess.lcp.peer_mru - 40, 1460))

    def _send_synack(self, c):
        self._send_tcp(c, SYN | ACK, seq=c.iss, opts=struct.pack("!BBH", 2, 4, c.mss))
        c.rto_at = time.time() + c.rto

    def _connected(self, c):
        c.state = "SYNACK"
        c.rto = 3.0
        self._send_synack(c)

    def _connect_failed(self, c):
        conlog.info("FAIL tcp %s:%d (could not connect)", self._label(c.key[1]), c.key[2])
        dst = socket.inet_aton(c.key[1])
        self._rst_reply(c.key[0], dst, c.key[2], (c.rcv_nxt - 1) % MOD, 0, False, 1)
        self._kill(c, rst=False)

    def _on_ack(self, c, ack, wnd):
        c.peer_wnd = wnd
        if not (seq_lt(c.snd_una, ack) and seq_le(ack, c.snd_nxt)):
            return
        n = (ack - c.snd_una) % MOD
        if c.state == "SYNACK":
            c.state = "EST"
            n -= 1
        if c.fin_sent and ack == c.snd_nxt:
            c.fin_acked = True
            n -= 1
        if n > 0:
            del c.sendbuf[:n]
        c.snd_una = ack
        c.retries = 0
        c.rto = 3.0
        c.rto_at = 0.0 if c.snd_una == c.snd_nxt else self._rto_deadline(c)

    def _backlog_limit(self):
        """Bytes allowed to wait on the line: ~0.1 s worth, at least 1600."""
        rate = self.rate_fn() if self.rate_fn else self.down_rate
        return max(BACKLOG_LIMIT, int(rate * 0.1)) if rate else BACKLOG_LIMIT

    def _rto_deadline(self, c):
        wait = c.rto
        rate = self.rate_fn() if self.rate_fn else self.down_rate
        if rate:
            wait += self.sess.backlog() / rate
        return time.time() + wait

    def _maybe_done(self, c):
        if c.client_fin and c.fin_acked:
            self._kill(c, rst=False)

    def _kill(self, c, rst=True):
        if self.tcp.get(c.key) is c:
            del self.tcp[c.key]
        if rst and c.state != "CONNECTING":
            self._send_tcp(c, RST | ACK)
        if c.sock is not None:
            self.graveyard.append(c.sock)

    # ---- pump data towards XP -------------------------------------------
    def _pump(self, now):
        conns = [c for c in self.tcp.values() if c.state == "EST"]
        if not conns:
            return
        progress = True
        while progress and self.sess.backlog() < self._backlog_limit():
            progress = False
            self.rr += 1
            for i in range(len(conns)):
                c = conns[(i + self.rr) % len(conns)]
                if c.key not in self.tcp:
                    continue
                in_flight = (c.snd_nxt - c.snd_una) % MOD
                if c.fin_sent:
                    continue
                unsent = len(c.sendbuf) - in_flight
                window = min(c.peer_wnd, 16384)
                if in_flight == 0:
                    window = max(window, 1)        # zero-window probe
                room = window - in_flight
                if unsent > 0 and room > 0:
                    n = min(c.mss, room, unsent)
                    self._send_tcp(c, ACK | PSH, c.sendbuf[in_flight:in_flight + n])
                    c.snd_nxt = (c.snd_nxt + n) % MOD
                    c.bytes_in += n
                    if not c.rto_at:
                        c.rto_at = self._rto_deadline(c)
                    progress = True
                elif unsent == 0 and c.host_eof:
                    self._send_tcp(c, FIN | ACK)
                    c.snd_nxt = (c.snd_nxt + 1) % MOD
                    c.fin_sent = True
                    if not c.rto_at:
                        c.rto_at = self._rto_deadline(c)
                    progress = True
                if self.sess.backlog() >= self._backlog_limit():
                    break

    def _timers(self, now):
        for c in list(self.tcp.values()):
            if c.state == "CONNECTING" and now - c.created > 25:
                self._connect_failed(c)
                continue
            if c.proxy is not None and c.proxy.stage in ("RESOLVE", "CONNECT") \
                    and now - c.proxy.started > 25:
                self._proxy_fail(c, "Timed out", "%s took too long to answer." % c.proxy.host)
            elif c.proxy is not None and c.proxy.stage == "HDR" and now - c.created > 60:
                self._kill(c)
                continue
            if c.rto_at and now >= c.rto_at and self.sess.backlog() < self._backlog_limit():
                c.retries += 1
                if c.retries > 8:
                    conlog.info("DROP tcp %s:%d (XP stopped answering)",
                                self._label(c.key[1]), c.key[2])
                    self._kill(c)
                    continue
                c.rto = min(c.rto * 2, 60.0)
                if c.state == "SYNACK":
                    self._send_synack(c)
                    continue
                # go back and resend everything not yet acknowledged
                c.snd_nxt = c.snd_una
                c.fin_sent = False
                c.rto_at = 0.0
            if c.state == "EST":
                # window re-opened after XP's buffer drained -> tell it
                if c.adv_wnd < c.mss and RCV_WINDOW - len(c.to_host) >= c.mss:
                    self._send_tcp(c, ACK)
                idle = now - c.last
                if (c.host_eof and c.fin_acked and idle > 120) or idle > 7200:
                    self._kill(c)
        for key, ent in list(self.udp.items()):
            if now - ent[1] > 120:
                del self.udp[key]
                self.graveyard.append(ent[0])
        for s, ent in list(self.dnsq.items()):
            if now - ent[3] > 2.0:
                ent[4] += 1
                if ent[4] >= 2 * len(self.cfg.dns_servers):
                    del self.dnsq[s]
                    self.graveyard.append(s)
                    if ent[5]:
                        ent[5]([])
                else:
                    self._dns_send(s)

    # ================================================================ loop
    def _loop(self):
        while self.running:
            with self.lock:
                for s in self.graveyard:
                    try:
                        s.close()
                    except socket.error:
                        pass
                self.graveyard = []
                rl, wl, xl = [], [], []
                for c in self.tcp.values():
                    if c.sock is None:
                        continue
                    if c.upstream_connecting():
                        wl.append(c.sock)
                        xl.append(c.sock)
                        continue
                    if not c.upstream_open():
                        continue
                    if not c.host_eof and len(c.sendbuf) < SENDBUF_MAX:
                        rl.append(c.sock)
                    if c.to_host:
                        wl.append(c.sock)
                for ent in self.udp.values():
                    rl.append(ent[0])
                rl.extend(self.dnsq.keys())
                bymap = {}
                for c in self.tcp.values():
                    if c.sock is not None:
                        bymap[c.sock] = c
            if rl or wl or xl:
                try:
                    r, w, x = select.select(rl, wl, xl, 0.03)
                except (select.error, ValueError, OSError):
                    r, w, x = [], [], []
                    time.sleep(0.01)
            else:
                r, w, x = [], [], []
                time.sleep(0.03)
            with self.lock:
                if not self.running:
                    break
                try:
                    self._service(r, w, x, bymap)
                    now = time.time()
                    self._timers(now)
                    self._pump(now)
                except Exception:
                    log.exception("netstack error (continuing)")
        with self.lock:
            for c in list(self.tcp.values()):
                if c.sock is not None:
                    self.graveyard.append(c.sock)
            for ent in self.udp.values():
                self.graveyard.append(ent[0])
            self.graveyard.extend(self.dnsq.keys())
            for s in self.graveyard:
                try:
                    s.close()
                except socket.error:
                    pass
            self.tcp, self.udp, self.dnsq, self.graveyard = {}, {}, {}, []

    def _service(self, r, w, x, bymap):
        for s in x:
            c = bymap.get(s)
            if c is not None and c.key in self.tcp and c.upstream_connecting():
                if c.proxy is not None:
                    self._proxy_fail(c, "Could not connect",
                                     "%s did not answer." % c.proxy.host)
                else:
                    self._connect_failed(c)
        for s in w:
            c = bymap.get(s)
            if c is None or c.key not in self.tcp:
                continue
            if c.upstream_connecting():
                err = s.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
                if c.proxy is not None:
                    if err:
                        self._proxy_fail(c, "Could not connect",
                                         "%s did not answer." % c.proxy.host)
                    else:
                        self._proxy_open(c)
                elif err:
                    self._connect_failed(c)
                else:
                    self._connected(c)
                continue
            if not c.upstream_open():
                continue
            if c.to_host:
                try:
                    n = s.send(bytes(c.to_host))
                    del c.to_host[:n]
                except socket.error as e:
                    if e.args and e.args[0] in (errno.EWOULDBLOCK, 10035):
                        continue
                    self._kill(c)
                    continue
            if c.client_fin and not c.to_host and not c.shut_wr:
                c.shut_wr = True
                try:
                    s.shutdown(socket.SHUT_WR)
                except socket.error:
                    pass
        for s in r:
            if s in self.dnsq:
                self._dns_answer(s)
                continue
            c = bymap.get(s)
            if c is not None:
                if c.key not in self.tcp:
                    continue
                try:
                    data = s.recv(16384)
                except socket.error as e:
                    if e.args and e.args[0] in (errno.EWOULDBLOCK, 10035):
                        continue
                    self._kill(c)
                    continue
                if data:
                    c.sendbuf += data
                    c.last = time.time()
                else:
                    c.host_eof = True
                continue
            for key, ent in list(self.udp.items()):
                if ent[0] is s:
                    try:
                        data, addr = s.recvfrom(65535)
                    except socket.error:
                        break
                    ent[1] = time.time()
                    # reply "from" the address XP sent to (may be a fake one)
                    self._send_udp(socket.inet_aton(key[1]), key[2], key[0], data)
                    break
        # client half-closed and nothing left to write: shut our side
        for c in list(self.tcp.values()):
            if c.client_fin and not c.to_host and not c.shut_wr and c.state == "EST" \
                    and c.upstream_open():
                c.shut_wr = True
                try:
                    c.sock.shutdown(socket.SHUT_WR)
                except socket.error:
                    pass
            self._maybe_done(c)

    # ================================================================ proxy
    def _proxy_header(self, c):
        px = c.proxy
        buf = bytes(c.to_host)
        end = buf.find(b"\r\n\r\n")
        if end < 0:
            if len(buf) > 16384:
                self._proxy_fail(c, "Bad request", "The request was too big.")
            return
        head, rest = buf[:end].decode("latin-1"), buf[end + 4:]
        lines = head.split("\r\n")
        parts = lines[0].split(" ")
        if len(parts) != 3:
            self._proxy_fail(c, "Bad request", "That did not look like a web request.")
            return
        method, target, version = parts
        if method.upper() == "CONNECT":
            hostport = target
            px.tunnel = True
            px.port = 443
            path = ""
        else:
            low = target.lower()
            if not low.startswith("http://"):
                self._proxy_fail(c, "Not supported", "Only http:// and https:// addresses work.")
                return
            rest_url = target[7:]
            slash = rest_url.find("/")
            hostport = rest_url if slash < 0 else rest_url[:slash]
            path = "/" if slash < 0 else rest_url[slash:]
            px.port = 80
        if "@" in hostport:
            hostport = hostport.split("@")[-1]
        if hostport.startswith("["):
            self._proxy_fail(c, "Not supported", "IPv6 addresses are not supported.")
            return
        if ":" in hostport:
            h, p = hostport.rsplit(":", 1)
            try:
                px.port = int(p)
            except ValueError:
                self._proxy_fail(c, "Bad request", "Bad port number.")
                return
        else:
            h = hostport
        px.host = h.strip().lower().rstrip(".")
        if not px.tunnel and self.helper is not None:
            px.helper = True
            px.method = method
            px.path = path
            px.headers = [tuple(x.strip() for x in l.split(":", 1)) for l in lines[1:] if ":" in l]
            px.body = rest
            if px.port == 80 and self.helper.wants_https(px.host):
                px.scheme, px.port = "https", 443
        elif not px.tunnel:
            keep = [l for l in lines[1:] if l.split(":", 1)[0].strip().lower()
                    not in ("proxy-connection", "connection", "keep-alive", "proxy-authorization")]
            req = "%s %s %s\r\n" % (method, path, version) + "".join(l + "\r\n" for l in keep)
            px.request = (req + "Connection: close\r\n\r\n").encode("latin-1") + rest
        else:
            px.request = rest
        del c.to_host[:]
        if self.blocklist.blocked(px.host):
            conlog.info("BLOCK web %s (in blocklist)", px.host)
            self._proxy_fail(c, "Blocked site", "%s is on the FakeModem blocklist." % px.host)
            return
        ok, why = self.fw.check_tcp("8.8.8.8", px.port)   # port rules only
        if not ok:
            conlog.info("BLOCK web %s:%d (%s)", px.host, px.port, why)
            self._proxy_fail(c, "Blocked port", "Port %d is not allowed (%s)." % (px.port, why))
            return
        px.stage = "RESOLVE"
        px.started = time.time()
        try:
            socket.inet_aton(px.host)
            literal = px.host.count(".") == 3
        except socket.error:
            literal = False
        if literal:
            self._proxy_resolved(c, [px.host])
        else:
            self._resolve(px.host, lambda ips, c=c: self._proxy_resolved(c, ips))

    def _proxy_resolved(self, c, ips):
        px = c.proxy
        if self.tcp.get(c.key) is not c or px.stage != "RESOLVE":
            return
        if not ips:
            self._proxy_fail(c, "Site not found",
                             "Could not find %s (or the safe DNS blocked it as dangerous)." % px.host)
            return
        ip = ips[0]
        ok, why = self.fw.check_tcp(ip, px.port)
        if not ok:
            conlog.info("BLOCK web %s -> %s:%d (%s)", px.host, ip, px.port, why)
            self._proxy_fail(c, "Blocked", "%s (%s) is blocked: %s." % (px.host, ip, why))
            return
        if px.helper:
            px.stage = "HELPER"
            conlog.info("ALLOW web %s %s:%d (helper)", px.scheme, px.host, px.port)
            self.helper.start(self, c, ip)
            return
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setblocking(False)
        err = s.connect_ex((ip, px.port))
        c.sock = s
        px.stage = "CONNECT"
        conlog.info("ALLOW web %s %s:%d", "https" if px.tunnel else "http", px.host, px.port)
        if err not in (0, errno.EINPROGRESS, errno.EWOULDBLOCK, 10035, 10036):
            self._proxy_fail(c, "Could not connect", "%s refused the connection." % px.host)

    def _proxy_open(self, c):
        px = c.proxy
        px.stage = "OPEN"
        if px.tunnel:
            c.sendbuf += b"HTTP/1.0 200 Connection established\r\n\r\n"
        c.to_host[:0] = px.request
        px.request = b""

    def _proxy_fail(self, c, title, text):
        px = c.proxy
        if px.stage in ("DONE",):
            return
        px.stage = "DONE"
        if c.sock is not None:
            self.graveyard.append(c.sock)
            c.sock = None
        body = (ERROR_PAGE % (title, text)).encode("latin-1", "replace")
        c.sendbuf += ("HTTP/1.0 403 %s\r\nContent-Type: text/html\r\nContent-Length: %d\r\n"
                      "Connection: close\r\n\r\n" % (title, len(body))).encode("latin-1") + body
        del c.to_host[:]
        c.host_eof = True

    # ---- called from the HTTPS helper's threads -------------------------
    def _alive(self, c):
        return self.running and self.tcp.get(c.key) is c

    def helper_body(self, c):
        """The request body IE sends (for forms that POST)."""
        px = c.proxy
        want = 0
        for n, v in px.headers:
            if n.lower() == "content-length":
                try:
                    want = max(0, int(v))
                except ValueError:
                    want = 0
        if want > 8 * 1024 * 1024:
            raise webhelper.HelperError("Too big", "That upload is too big.")
        body = bytearray(px.body[:want])
        deadline = time.time() + 120
        while len(body) < want:
            with self.lock:
                if not self._alive(c):
                    raise webhelper.HelperError("Gone", "Internet Explorer went away.")
                take = c.to_host[:want - len(body)]
                del c.to_host[:len(take)]
                body += take
            if len(body) < want:
                if time.time() > deadline:
                    raise webhelper.HelperError("Timed out", "The upload stalled.")
                time.sleep(0.05)
        return bytes(body)

    def helper_send(self, c, data):
        """Queue part of the answer for IE; waits while the line is full."""
        while True:
            with self.lock:
                if not self._alive(c):
                    return False
                if len(c.sendbuf) < SENDBUF_MAX:
                    c.sendbuf += data
                    c.last = time.time()
                    return True
            time.sleep(0.05)

    def helper_fail(self, c, title, text):
        with self.lock:
            if self._alive(c) and c.proxy.stage == "HELPER" and not c.sendbuf \
                    and c.snd_nxt == (c.iss + 1) % MOD:
                self._proxy_fail(c, title, text)

    def helper_end(self, c):
        with self.lock:
            if self._alive(c):
                c.proxy.stage = "DONE"
                del c.to_host[:]
                c.host_eof = True

    def close(self):
        with self.lock:
            if not self.running:
                return
            self.running = False
            n = len(self.tcp)
        log.info("Network down (%d open connections closed)", n)
