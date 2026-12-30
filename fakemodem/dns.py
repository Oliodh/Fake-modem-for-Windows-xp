"""Tiny DNS helpers: read the name out of a query, refuse blocked names,
and remember which IP belongs to which name (for readable logs)."""

import socket
import struct


def read_name(msg, off):
    labels = []
    jumps = 0
    end = None
    while off < len(msg):
        ln = msg[off]
        if ln == 0:
            off += 1
            break
        if ln & 0xC0 == 0xC0:
            if off + 1 >= len(msg) or jumps > 10:
                return None, len(msg)
            if end is None:
                end = off + 2
            off = ((ln & 0x3F) << 8) | msg[off + 1]
            jumps += 1
            continue
        labels.append(bytes(msg[off + 1:off + 1 + ln]).decode("latin-1"))
        off += 1 + ln
    return ".".join(labels).lower(), (end if end is not None else off)


def question(msg):
    """(name, qtype, end_of_question) or None."""
    if len(msg) < 12 or struct.unpack("!H", msg[4:6])[0] < 1:
        return None
    name, off = read_name(msg, 12)
    if name is None or off + 4 > len(msg):
        return None
    qtype = struct.unpack("!H", msg[off:off + 2])[0]
    return name, qtype, off + 4


def refuse(query, qend):
    """An NXDOMAIN answer to `query` ("this name does not exist")."""
    ident = query[:2]
    qflags = struct.unpack("!H", query[2:4])[0]
    flags = 0x8000 | (qflags & 0x7900) | 0x0080 | 3   # QR, opcode, RD, RA, NXDOMAIN
    return ident + struct.pack("!HHHHH", flags, 1, 0, 0, 0) + bytes(query[12:qend])


def no_data(query, qend):
    """A "this name has no records of that type" answer (NOERROR, empty)."""
    ident = query[:2]
    qflags = struct.unpack("!H", query[2:4])[0]
    flags = 0x8000 | (qflags & 0x7900) | 0x0080         # QR, opcode, RD, RA, NOERROR
    return ident + struct.pack("!HHHHH", flags, 1, 0, 0, 0) + bytes(query[12:qend])


def answers_a(msg):
    """List of IPv4 addresses in the answer section."""
    out = []
    try:
        qd, an = struct.unpack("!HH", msg[4:8])
        off = 12
        for _ in range(qd):
            _, off = read_name(msg, off)
            off += 4
        for _ in range(an):
            _, off = read_name(msg, off)
            rtype, _, _, rdlen = struct.unpack("!HHIH", msg[off:off + 10])
            off += 10
            if rtype == 1 and rdlen == 4:
                out.append(socket.inet_ntoa(bytes(msg[off:off + 4])))
            off += rdlen
    except (struct.error, TypeError, IndexError):
        pass
    return out


def rewrite_a(msg, mapper):
    """Copy of a DNS answer with every IPv4 (A) record passed through
    mapper(real_ip_string) -> new 4-byte address."""
    out = bytearray(msg)
    try:
        qd, an = struct.unpack("!HH", msg[4:8])
        off = 12
        for _ in range(qd):
            _, off = read_name(msg, off)
            off += 4
        for _ in range(an):
            _, off = read_name(msg, off)
            rtype, rclass, _, rdlen = struct.unpack("!HHIH", msg[off:off + 10])
            off += 10
            if rtype == 1 and rclass == 1 and rdlen == 4:
                out[off:off + 4] = mapper(socket.inet_ntoa(bytes(msg[off:off + 4])))
            off += rdlen
    except (struct.error, TypeError, IndexError):
        return bytes(msg)
    return bytes(out)


class Blocklist(object):
    def __init__(self, names):
        self.names = set(n.strip().lower().rstrip(".") for n in names if n.strip())

    @classmethod
    def from_file(cls, path):
        names = []
        try:
            with open(path, "r") as f:
                for line in f:
                    line = line.split("#", 1)[0].strip()
                    if not line:
                        continue
                    parts = line.split()
                    # Accept "example.com" and hosts-file "0.0.0.0 example.com".
                    names.append(parts[-1])
        except IOError:
            pass
        return cls(names)

    def blocked(self, name):
        parts = name.lower().rstrip(".").split(".")
        for i in range(len(parts)):
            if ".".join(parts[i:]) in self.names:
                return True
        return False


def build_query(name, ident):
    q = struct.pack("!HHHHHH", ident, 0x0100, 1, 0, 0, 0)
    for part in name.split("."):
        if part:
            b = part.encode("idna") if any(ord(ch) > 127 for ch in part) else part.encode("ascii")
            q += struct.pack("!B", len(b)) + b
    return q + b"\x00" + struct.pack("!HH", 1, 1)
