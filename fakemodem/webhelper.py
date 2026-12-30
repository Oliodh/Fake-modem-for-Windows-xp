"""HTTPS helper: lets old Internet Explorer use modern (HTTPS-only) websites.

Internet Explorer on Windows XP only speaks old, broken versions of HTTPS
and has an out-of-date list of trusted certificates, so nearly every website
today shows up as "unsafe" or fails to open.

With the helper, IE asks FakeModem's proxy for  http://site/page  and
FakeModem fetches  https://site/page  itself, using modern TLS 1.2 and an
up-to-date certificate list (cacert.pem, from Mozilla). Certificates ARE
checked: a site whose certificate is not valid is not opened at all.
Links inside the page are changed from https:// to http:// so the next
click comes back through the helper too.

The plain-text part (IE <-> FakeModem) never leaves this computer: it runs
over the virtual modem cable.
"""

import logging
import os
import re
import socket
import ssl
import threading
import time
import zlib

log = logging.getLogger("fakemodem.web")
conlog = logging.getLogger("fakemodem.connections")

CA_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cacert.pem")

# Request headers from IE that are not passed on.
DROP_REQ = frozenset([
    "host", "proxy-connection", "connection", "keep-alive", "proxy-authorization",
    "accept-encoding", "upgrade-insecure-requests", "te", "upgrade", "expect"])
# Response headers that are not passed back to IE.
DROP_RESP = frozenset([
    "transfer-encoding", "connection", "keep-alive", "proxy-connection", "upgrade",
    "strict-transport-security", "content-security-policy",
    "content-security-policy-report-only", "alt-svc", "public-key-pins", "expect-ct",
    "nel", "report-to", "cross-origin-opener-policy", "cross-origin-embedder-policy"])
URL_HEADERS = frozenset(["location", "content-location", "refresh", "link"])
TEXT_TYPES = ("html", "css", "javascript", "ecmascript", "json", "xml", "text/plain")

SWAPS = [(b"https://", b"http://"), (b"https:\\/\\/", b"http:\\/\\/"),
         (b'"https:"', b'"http:"'), (b"'https:'", b"'http:'")]
KEEP = 11                                         # longest pattern - 1
HOST_RE = re.compile(br"https:(?:\\?/){2}([A-Za-z0-9.-]{1,253})")
COOKIE_SECURE = re.compile(r";\s*(secure|partitioned|samesite\s*=[^;]*)\s*(?=;|$)", re.I)
MAX_HOSTS = 5000
# The certificate list is from December 2026, so a clock before this date
# is certainly wrong. A wrong clock makes EVERY certificate look expired or
# "not valid yet", and every website then looks unsafe.
EARLIEST_OK = 1796083200        # 2026-12-01 00:00 UTC
LATEST_OK = 2208988800          # 2040-01-01 00:00 UTC


def clock_problem():
    """A message if this computer's clock is clearly wrong, else None."""
    now = time.time()
    if EARLIEST_OK <= now < LATEST_OK:
        return None
    return ("This computer's clock says %s. With a wrong date every website's "
            "security certificate looks invalid. Double-click the clock (bottom right), "
            "set the right date and time, then try again."
            % time.strftime("%Y-%m-%d %H:%M", time.localtime(now)))


class HelperError(Exception):
    def __init__(self, title, text):
        Exception.__init__(self, title)
        self.title = title
        self.text = text


def swap(data):
    for a, b in SWAPS:
        data = data.replace(a, b)
    return data


class Rewriter(object):
    """Streams a text body, changing https:// links to http://.

    The replacement never produces a pattern again, so the kept-back tail
    can safely be run through it twice; that is what catches a link that
    is split between two network reads.
    """

    def __init__(self, learn):
        self.tail = b""
        self.learn = learn

    def feed(self, data, final=False):
        buf = self.tail + data
        for m in HOST_RE.finditer(buf):
            if final or m.end() < len(buf):
                self.learn(m.group(1).decode("ascii", "replace"))
        buf = swap(buf)
        if final or len(buf) <= KEEP:
            if final:
                self.tail = b""
                return buf
            self.tail = buf
            return b""
        self.tail = buf[-KEEP:]
        return buf[:-KEEP]


class Decoder(object):
    """Undoes gzip/deflate so the text can be rewritten."""

    def __init__(self, encoding):
        self.z = None
        self.encoding = encoding
        if encoding in ("gzip", "x-gzip"):
            self.z = zlib.decompressobj(16 + zlib.MAX_WBITS)
        elif encoding == "deflate":
            self.z = zlib.decompressobj()
        self.first = True

    def feed(self, data):
        if self.z is None:
            return data
        try:
            return self.z.decompress(data)
        except zlib.error:
            if self.encoding == "deflate" and self.first:
                self.z = zlib.decompressobj(-zlib.MAX_WBITS)      # raw deflate
                self.first = False
                return self.z.decompress(data)
            raise
        finally:
            self.first = False

    def flush(self):
        return self.z.flush() if self.z is not None else b""


class HttpsHelper(object):
    def __init__(self):
        self.hosts = set()            # sites known to want https
        self.hosts_lock = threading.Lock()
        self.ctx = self._context()

    @staticmethod
    def _context():
        ctx = ssl.SSLContext(ssl.PROTOCOL_SSLv23)           # = "best available", 1.2 here
        ctx.options |= ssl.OP_NO_SSLv2 | ssl.OP_NO_SSLv3
        try:
            ctx.options |= ssl.OP_NO_TLSv1 | ssl.OP_NO_TLSv1_1
        except AttributeError:
            pass
        ctx.verify_mode = ssl.CERT_REQUIRED
        ctx.check_hostname = True
        try:
            ctx.verify_flags |= 0x8000                      # X509_V_FLAG_TRUSTED_FIRST
        except (AttributeError, ValueError):
            pass
        ctx.load_verify_locations(CA_FILE)
        try:
            ctx.set_ciphers("ECDHE+AESGCM:ECDHE+CHACHA20:DHE+AESGCM:ECDHE+AES:!aNULL:!MD5:!RC4:!3DES")
        except ssl.SSLError:
            pass
        return ctx

    # ---- sites that want https ------------------------------------------
    def learn(self, host):
        host = host.lower().rstrip(".")
        if not host or "." not in host:
            return
        with self.hosts_lock:
            if len(self.hosts) >= MAX_HOSTS:
                self.hosts.clear()
            self.hosts.add(host)

    def wants_https(self, host):
        with self.hosts_lock:
            return host in self.hosts

    # ---- one request ----------------------------------------------------
    def start(self, ns, c, ip):
        t = threading.Thread(target=self._run, args=(ns, c, ip), name="web-helper")
        t.daemon = True
        t.start()

    def _run(self, ns, c, ip):
        px = c.proxy
        sock = None
        try:
            sock = self._fetch(ns, c, ip)
        except HelperError as e:
            conlog.info("FAIL web %s (%s)", px.host, e.title)
            ns.helper_fail(c, e.title, e.text)
        except ssl.CertificateError as e:
            conlog.info("UNSAFE web %s (%s)", px.host, e)
            ns.helper_fail(c, "Unsafe website",
                           "The security certificate of %s is not valid for that name, "
                           "so FakeModem did not open it." % px.host)
        except ssl.SSLError as e:
            clock = clock_problem()
            if "CERTIFICATE_VERIFY_FAILED" in str(e) and clock:
                conlog.info("UNSAFE web %s (certificate not trusted - WRONG CLOCK)", px.host)
                ns.helper_fail(c, "Wrong date on this computer", clock)
            elif "CERTIFICATE_VERIFY_FAILED" in str(e):
                conlog.info("UNSAFE web %s (certificate not trusted)", px.host)
                ns.helper_fail(c, "Unsafe website",
                               "The security certificate of %s could not be verified, "
                               "so FakeModem did not open it." % px.host)
            else:
                conlog.info("FAIL web %s (%s)", px.host, e)
                ns.helper_fail(c, "Secure connection failed",
                               "Could not talk securely to %s (%s)." % (px.host, e))
        except socket.timeout:
            ns.helper_fail(c, "Timed out", "%s took too long to answer." % px.host)
        except (socket.error, IOError, ValueError, zlib.error) as e:
            ns.helper_fail(c, "Connection failed", "%s: %s" % (px.host, e))
        except Exception:
            log.exception("web helper error")
            ns.helper_fail(c, "FakeModem error", "Something went wrong (see fakemodem.log).")
        finally:
            if sock is not None:
                try:
                    sock.close()
                except socket.error:
                    pass
            ns.helper_end(c)

    def _connect(self, ip, port, secure, host):
        try:
            raw = socket.create_connection((ip, port), 20)
        except socket.timeout:
            raise HelperError("Timed out", "%s did not answer." % host)
        except socket.error:
            raise HelperError("Could not connect", "%s refused the connection." % host)
        raw.settimeout(60)
        if not secure:
            return raw
        try:
            return self.ctx.wrap_socket(raw, server_hostname=host)
        except Exception:
            raw.close()
            raise

    def _request_bytes(self, px, secure, path, body):
        hp = px.host if px.port in (80, 443) else "%s:%d" % (px.host, px.port)
        lines = ["%s %s HTTP/1.1" % (px.method, path), "Host: " + hp]
        for name, value in px.headers:
            low = name.lower()
            if low in DROP_REQ:
                continue
            if secure and low in ("referer", "origin") and value.lower().startswith("http://"):
                ref_host = re.split(r"[/:?#]", value[7:], 1)[0].lower()
                if self.wants_https(ref_host) or ref_host == px.host:
                    value = "https://" + value[7:]
            lines.append("%s: %s" % (name, value))
        lines.append("Accept-Encoding: gzip, deflate")
        lines.append("Connection: close")
        return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + body

    def _fetch(self, ns, c, ip):
        px = c.proxy
        body = ns.helper_body(c)
        secure = px.scheme == "https"
        port = px.port
        path = px.path
        for attempt in range(3):
            sock = self._connect(ip, port, secure, px.host)
            sock.sendall(self._request_bytes(px, secure, path, body))
            rfile = sock.makefile("rb")
            status, reason, headers = self._read_head(rfile)
            loc = self._header(headers, "location")
            if (not secure and status in (301, 302, 303, 307, 308) and loc
                    and loc.lower().startswith("https://")):
                rest = loc[8:]
                cut = re.search(r"[/?#]", rest)
                lhost = (rest[:cut.start()] if cut else rest).lower()
                lpath = (rest[cut.start():] if cut else "/") or "/"
                if lpath.startswith("?"):
                    lpath = "/" + lpath
                lhost_name = lhost.split(":")[0]
                self.learn(lhost_name)
                # Same page, just "use https": fetch it securely right here
                # instead of bouncing Internet Explorer around.
                if lhost_name == px.host and lpath == path and ":" not in lhost:
                    ok, why = ns.fw.check_tcp(ip, 443)
                    if not ok:
                        raise HelperError("Blocked port", "Port 443 is not allowed (%s)." % why)
                    rfile.close()
                    sock.close()
                    secure, port = True, 443
                    conlog.info("ALLOW web %s -> https (helper)", px.host)
                    continue
            break
        self._relay(ns, c, rfile, status, reason, headers)
        rfile.close()
        return sock

    @staticmethod
    def _header(headers, name):
        for n, v in headers:
            if n.lower() == name:
                return v
        return None

    @staticmethod
    def _read_head(rfile):
        while True:
            line = rfile.readline(65537)
            if not line:
                raise HelperError("No answer", "The website closed the connection.")
            parts = line.decode("latin-1").rstrip("\r\n").split(" ", 2)
            if len(parts) < 2 or not parts[0].startswith("HTTP/"):
                raise HelperError("Bad answer", "The website sent something that is not HTTP.")
            try:
                status = int(parts[1])
            except ValueError:
                raise HelperError("Bad answer", "The website sent a bad status code.")
            reason = parts[2] if len(parts) > 2 else ""
            headers = []
            total = 0
            while True:
                h = rfile.readline(65537)
                total += len(h)
                if total > 262144:
                    raise HelperError("Bad answer", "The website sent too many headers.")
                h = h.decode("latin-1").rstrip("\r\n")
                if not h:
                    break
                if h[0] in " \t" and headers:
                    headers[-1] = (headers[-1][0], headers[-1][1] + " " + h.strip())
                    continue
                if ":" in h:
                    n, v = h.split(":", 1)
                    headers.append((n.strip(), v.strip()))
            if 100 <= status < 200 and status != 101:
                continue                                # "100 Continue": read the real one
            return status, reason, headers

    def _relay(self, ns, c, rfile, status, reason, headers):
        px = c.proxy
        ctype = (self._header(headers, "content-type") or "").lower()
        enc = (self._header(headers, "content-encoding") or "").strip().lower()
        te = (self._header(headers, "transfer-encoding") or "").lower()
        clen = self._header(headers, "content-length")
        no_body = px.method.upper() == "HEAD" or status in (204, 304) or 100 <= status < 200
        text = any(t in ctype for t in TEXT_TYPES)
        rewrite = text and enc in ("", "identity", "gzip", "x-gzip", "deflate")

        out = ["HTTP/1.0 %d %s" % (status, reason)]
        for n, v in headers:
            low = n.lower()
            if low in DROP_RESP:
                continue
            if low == "content-length" and (rewrite or "chunked" in te):
                continue
            if low == "content-encoding" and rewrite:
                continue
            if low in URL_HEADERS:
                for m in HOST_RE.finditer(v.encode("latin-1", "replace")):
                    self.learn(m.group(1).decode("ascii", "replace"))
                v = swap(v.encode("latin-1", "replace")).decode("latin-1")
            elif low == "set-cookie":
                v = COOKIE_SECURE.sub("", v)
            out.append("%s: %s" % (n, v))
        out.append("Connection: close")
        if not ns.helper_send(c, ("\r\n".join(out) + "\r\n\r\n").encode("latin-1")):
            return
        if no_body:
            return

        dec = Decoder(enc) if rewrite else None
        rw = Rewriter(self.learn) if rewrite else None

        def emit(chunk, final=False):
            if rw is not None:
                chunk = dec.feed(chunk) if chunk else b""
                if final:
                    chunk += dec.flush()
                chunk = rw.feed(chunk, final)
            return not chunk or ns.helper_send(c, chunk)

        if "chunked" in te:
            while True:
                line = rfile.readline(1024)
                if not line:
                    break
                try:
                    size = int(line.split(b";")[0].strip() or b"0", 16)
                except ValueError:
                    break
                if size == 0:
                    while rfile.readline(65537).strip():
                        pass                            # trailers
                    break
                left = size
                while left:
                    piece = rfile.read(min(left, 16384))
                    if not piece:
                        break
                    left -= len(piece)
                    if not emit(piece):
                        return
                rfile.readline(16)                      # CRLF after the chunk
                if left:
                    break
        else:
            left = None
            if clen is not None:
                try:
                    left = max(0, int(clen))
                except ValueError:
                    left = None
            while left is None or left > 0:
                piece = rfile.read1(16384) if hasattr(rfile, "read1") else rfile.read(16384)
                if not piece:
                    break
                if left is not None:
                    piece = piece[:left]
                    left -= len(piece)
                if not emit(piece):
                    return
        emit(b"", final=True)


_helper = None
_helper_lock = threading.Lock()


def get_helper():
    """One shared helper (it remembers which sites want https)."""
    global _helper
    with _helper_lock:
        if _helper is None:
            _helper = HttpsHelper()
        return _helper
