"""A small PPP server: LCP, PAP login, IPCP and IPv4 delivery.

This is what Windows XP's Dial-Up Networking talks to after CONNECT.
It hands XP an IP address and a DNS server, then passes IP packets to the
NAT in netstack.py.
"""

import logging
import os
import struct
import time

from . import hdlc

log = logging.getLogger("fakemodem.ppp")

LCP, PAP, CHAP, IPCP, IP = 0xC021, 0xC023, 0xC223, 0x8021, 0x0021
CONF_REQ, CONF_ACK, CONF_NAK, CONF_REJ = 1, 2, 3, 4
TERM_REQ, TERM_ACK, CODE_REJ, PROTO_REJ = 5, 6, 7, 8
ECHO_REQ, ECHO_REP, DISCARD, IDENT, TIME_REM = 9, 10, 11, 12, 13

PROTO_NAMES = {0x80FD: "CCP (compression)", 0x8057: "IPv6CP", 0x0057: "IPv6",
               0x802B: "IPXCP", 0x8029: "AppleTalk", 0x803F: "NetBIOS",
               0xC029: "Callback", 0x8031: "Bridging", 0xC025: "LQR"}


def _opts(data):
    out = []
    i = 0
    while i + 2 <= len(data):
        t, ln = data[i], data[i + 1]
        if ln < 2 or i + ln > len(data):
            break
        out.append((t, bytes(data[i + 2:i + ln])))
        i += ln
    return out


def _pack_opts(opts):
    return b"".join(struct.pack("!BB", t, len(v) + 2) + v for t, v in opts)


def _pkt(code, ident, data=b""):
    return struct.pack("!BBH", code, ident & 0xFF, len(data) + 4) + data


class LoginGuard(object):
    """Shared between calls: too many wrong passwords -> locked for a while."""

    def __init__(self):
        self.fails = []
        self.locked_until = 0.0

    def locked(self):
        return time.time() < self.locked_until

    def failed(self, limit=5, window=600, lockout=900):
        now = time.time()
        self.fails = [t for t in self.fails if now - t < window] + [now]
        if len(self.fails) >= limit:
            self.locked_until = now + lockout
            self.fails = []
            log.warning("SECURITY: %d wrong logins - dial-in locked for %d minutes",
                        limit, lockout // 60)


LOGIN_GUARD = LoginGuard()


class _CP(object):
    """Shared bits of the LCP / IPCP option negotiation."""

    name = "?"
    proto = 0

    def __init__(self, sess):
        self.s = sess
        self.req_id = 0
        self.req_opts = []
        self.tries = 0
        self.next_send = 0.0
        self.they_acked = False   # peer accepted our request
        self.we_acked = False     # we accepted peer's request
        self.opened = False
        self.running = False

    def start(self):
        self.running = True
        self.tries = 0
        self.they_acked = False
        self.req_opts = self.initial_opts()
        self._send_req()

    def _send_req(self):
        self.req_id = (self.req_id + 1) & 0xFF
        self.tries += 1
        self.next_send = time.time() + 3.0
        self.s.send(self.proto, _pkt(CONF_REQ, self.req_id, _pack_opts(self.req_opts)))

    def tick(self, now):
        if self.running and not self.they_acked and now >= self.next_send:
            if self.tries >= 10:
                self.s.hangup("%s negotiation timed out" % self.name)
                return
            self._send_req()

    def receive(self, data):
        if len(data) < 4:
            return
        code, ident, length = struct.unpack("!BBH", data[:4])
        body = bytes(data[4:length])
        if code == CONF_REQ:
            if self.running and not self.they_acked and time.time() > self.next_send - 2.5:
                # The other side has just woken up; repeat our request now
                # instead of making it wait for the 3-second retry.
                self._send_req()
            if self.opened:                  # peer restarted negotiation
                self.opened = False
                self.on_down()
                self.start()
            elif not self.running:
                self.start()
            rej, nak, acc = [], [], []
            for t, v in _opts(body):
                verdict, value = self.check_opt(t, v)
                if verdict == "rej":
                    rej.append((t, v))
                elif verdict == "nak":
                    nak.append((t, value))
                else:
                    acc.append((t, v))
            if rej:
                self.s.send(self.proto, _pkt(CONF_REJ, ident, _pack_opts(rej)))
            elif nak:
                self.s.send(self.proto, _pkt(CONF_NAK, ident, _pack_opts(nak)))
            else:
                self.s.send(self.proto, _pkt(CONF_ACK, ident, body))
                self.we_acked = True
                for t, v in acc:
                    self.accepted_opt(t, v)
                self._maybe_open()
        elif code == CONF_ACK and ident == self.req_id:
            self.they_acked = True
            self._maybe_open()
        elif code in (CONF_NAK, CONF_REJ) and ident == self.req_id:
            opts = _opts(body)
            if not self.peer_pushback(code, opts):
                return
            if self.tries > 10:
                self.s.hangup("%s could not agree" % self.name)
                return
            self._send_req()
        elif code == TERM_REQ:
            self.s.send(self.proto, _pkt(TERM_ACK, ident))
            self.on_terminate()
        elif code == TERM_ACK:
            pass
        else:
            self.other_code(code, ident, body, data[:length])

    def _maybe_open(self):
        if self.they_acked and self.we_acked and not self.opened:
            self.opened = True
            self.on_up()

    # hooks
    def initial_opts(self):
        return []

    def check_opt(self, t, v):
        return "rej", None

    def accepted_opt(self, t, v):
        pass

    def peer_pushback(self, code, opts):
        rejected = set(t for t, _ in opts)
        self.req_opts = [(t, v) for t, v in self.req_opts if t not in rejected]
        return True

    def on_up(self):
        pass

    def on_down(self):
        pass

    def on_terminate(self):
        pass

    def other_code(self, code, ident, body, raw):
        self.s.send(self.proto, _pkt(CODE_REJ, self.s.next_id(), bytes(raw)))


class LCPHandler(_CP):
    name = "LCP"
    proto = LCP

    def __init__(self, sess):
        _CP.__init__(self, sess)
        self.magic = os.urandom(4)
        self.peer_mru = 1500

    def initial_opts(self):
        opts = [(2, b"\x00\x00\x00\x00"), (5, self.magic)]
        if self.s.cfg.require_login:
            opts.insert(0, (3, struct.pack("!H", PAP)))
        return opts

    def check_opt(self, t, v):
        if t == 1 and len(v) == 2:                    # MRU
            mru = struct.unpack("!H", v)[0]
            return ("ok", None) if mru >= 576 else ("nak", struct.pack("!H", 1500))
        if t == 2 and len(v) == 4:                    # ACCM (we escape all anyway)
            return "ok", None
        if t == 5 and len(v) == 4:                    # magic number
            if v == self.magic:
                return "nak", os.urandom(4)
            return "ok", None
        if t in (7, 8) and not v:                     # PFC / ACFC
            return "ok", None
        return "rej", None                            # callback, multilink, ...

    def accepted_opt(self, t, v):
        if t == 1:
            self.peer_mru = struct.unpack("!H", v)[0]

    def peer_pushback(self, code, opts):
        for t, v in opts:
            if t == 3 and self.s.cfg.require_login:
                self.s.hangup("the computer refused to log in with a password (PAP). "
                              "In XP: connection Properties > Security > Advanced > "
                              "tick 'Unencrypted password (PAP)'")
                return False
            if t == 5 and code == CONF_NAK:
                self.magic = os.urandom(4)
        if code == CONF_NAK:
            self.req_opts = [(t, self.magic if t == 5 else v) for t, v in self.req_opts]
            return True
        return _CP.peer_pushback(self, code, opts)

    def on_up(self):
        log.info("LCP up (link established)")
        self.s.link_up()

    def on_down(self):
        self.s.link_down()

    def on_terminate(self):
        self.s.hangup("the computer hung up (LCP Terminate)")

    def other_code(self, code, ident, body, raw):
        if code == ECHO_REQ:
            if self.opened:
                self.s.send(LCP, _pkt(ECHO_REP, ident, self.magic + body[4:]))
        elif code in (ECHO_REP, DISCARD, IDENT, TIME_REM, CODE_REJ, PROTO_REJ):
            pass
        else:
            _CP.other_code(self, code, ident, body, raw)


class IPCPHandler(_CP):
    name = "IPCP"
    proto = IPCP

    def initial_opts(self):
        return [(3, self.s.cfg.gateway_ip_bytes)]

    def check_opt(self, t, v):
        cfg = self.s.cfg
        want = {3: cfg.client_ip_bytes, 129: cfg.gateway_ip_bytes,
                131: cfg.gateway_ip_bytes}
        if t in want and len(v) == 4:
            return ("ok", None) if v == want[t] else ("nak", want[t])
        # 2 = Van Jacobson compression, 130/132 = WINS (NetBIOS): refused.
        return "rej", None

    def on_up(self):
        log.info("IPCP up: the computer is %s, gateway/DNS %s",
                 self.s.cfg.client_ip, self.s.cfg.gateway_ip)
        self.s.network_up()

    def on_down(self):
        self.s.network_down()

    def on_terminate(self):
        self.opened = False
        self.s.network_down()


class PPPSession(object):
    def __init__(self, cfg, send_bytes, hangup_fn, backlog_fn, netstack_factory):
        self.cfg = cfg
        self.send_bytes = send_bytes
        self.hangup_fn = hangup_fn
        self.backlog = backlog_fn
        self.netstack_factory = netstack_factory
        self.net = None
        self.deframer = hdlc.Deframer()
        self.lcp = LCPHandler(self)
        self.ipcp = IPCPHandler(self)
        self.authed = not cfg.require_login
        self.auth_deadline = 0.0
        self.hangup_at = 0.0
        self.hangup_why = ""
        self.closed = False
        self.ident = 0
        self.last_traffic = time.time()
        self.started = time.time()
        # XP waits for us to speak first on many setups; start LCP now.
        self.lcp.start()

    def next_id(self):
        self.ident = (self.ident + 1) & 0xFF
        return self.ident

    # ---- in/out --------------------------------------------------------
    def send(self, proto, payload):
        if not self.closed:
            self.send_bytes(hdlc.encode(proto, payload))

    def send_ip(self, packet):
        self.last_traffic = time.time()
        self.send(IP, packet)

    def receive(self, data):
        for frame in self.deframer.feed(data):
            if self.closed:
                return
            proto, payload = hdlc.decode_frame(frame)
            if proto is None:
                continue
            self._dispatch(proto, payload)

    def _dispatch(self, proto, payload):
        if proto == LCP:
            self.lcp.receive(payload)
            return
        if not self.lcp.opened:
            return
        if proto == PAP:
            self._pap(payload)
        elif proto == IPCP:
            if self.authed:
                self.ipcp.receive(payload)
        elif proto == IP:
            if self.ipcp.opened and self.net is not None:
                self.last_traffic = time.time()
                self.net.from_client(payload)
        else:
            name = PROTO_NAMES.get(proto, "0x%04X" % proto)
            log.debug("Refusing protocol %s", name)
            info = struct.pack("!H", proto) + payload[:self.lcp.peer_mru - 10]
            self.send(LCP, _pkt(PROTO_REJ, self.next_id(), info))

    # ---- PAP login ----------------------------------------------------
    def _pap(self, data):
        if len(data) < 6 or data[0] != 1:
            return
        ident = data[1]
        ulen = data[4]
        user = bytes(data[5:5 + ulen])
        plen = data[5 + ulen] if 5 + ulen < len(data) else 0
        pw = bytes(data[6 + ulen:6 + ulen + plen])
        user_s = user.decode("latin-1")
        if self.authed:
            self._pap_reply(2, ident, "Welcome back")
            return
        if LOGIN_GUARD.locked():
            log.warning("SECURITY: login attempt while locked out (user %r)", user_s)
            self._pap_reply(3, ident, "Locked - too many wrong passwords")
            self.hangup("login locked out", delay=1.0)
            return
        ok = (user_s == self.cfg.username and
              pw.decode("latin-1") == self.cfg.password)
        if ok:
            self.authed = True
            log.info("Login OK for user %r", user_s)
            self._pap_reply(2, ident, "Welcome to FakeModem 56K")
            self.ipcp.start()
        else:
            log.warning("SECURITY: wrong user name or password (user %r)", user_s)
            LOGIN_GUARD.failed()
            self._pap_reply(3, ident, "Login incorrect")
            self.hangup("wrong password", delay=2.0)

    def _pap_reply(self, code, ident, msg):
        m = msg.encode("latin-1")
        self.send(PAP, _pkt(code, ident, struct.pack("!B", len(m)) + m))

    # ---- phase changes ---------------------------------------------------
    def link_up(self):
        if self.authed:
            self.ipcp.start()
        else:
            self.auth_deadline = time.time() + 30.0

    def link_down(self):
        self.ipcp.opened = False
        self.ipcp.running = False
        self.network_down()

    def network_up(self):
        if self.net is None:
            self.net = self.netstack_factory(self)

    def network_down(self):
        if self.net is not None:
            self.net.close()
            self.net = None

    # ---- timers / ending -----------------------------------------------
    def tick(self, now):
        if self.closed:
            return
        if self.hangup_at and now >= self.hangup_at:
            self._finish_hangup()
            return
        self.lcp.tick(now)
        if self.authed:
            self.ipcp.tick(now)
        elif self.auth_deadline and now > self.auth_deadline:
            self.hangup("no login received")
        idle = self.cfg.idle_minutes
        if idle and now - self.last_traffic > idle * 60:
            log.info("Idle for %d minutes", idle)
            self.send(LCP, _pkt(TERM_REQ, self.next_id(), b"Idle timeout"))
            self.hangup("idle timeout", delay=1.0)

    def hangup(self, why, delay=0.0):
        if self.hangup_at:
            return
        self.hangup_why = why
        self.hangup_at = time.time() + delay if delay else time.time()
        if not delay:
            self._finish_hangup()

    def _finish_hangup(self):
        self.hangup_fn(self.hangup_why)

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.network_down()
        mins = (time.time() - self.started) / 60.0
        log.info("Session closed after %.1f minutes", mins)
