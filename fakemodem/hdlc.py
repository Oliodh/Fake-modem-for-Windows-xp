"""PPP in HDLC-like framing (RFC 1662): 0x7E flags, 0x7D escapes, FCS-16."""

import struct

FLAG = 0x7E
ESC = 0x7D
GOOD_FCS = 0xF0B8
MAX_FRAME = 4096


def _make_table():
    table = []
    for b in range(256):
        v = b
        for _ in range(8):
            v = (v >> 1) ^ 0x8408 if v & 1 else v >> 1
        table.append(v & 0xFFFF)
    return table


FCS_TABLE = _make_table()


def fcs16(data, fcs=0xFFFF):
    t = FCS_TABLE
    for b in bytearray(data):
        fcs = (fcs >> 8) ^ t[(fcs ^ b) & 0xFF]
    return fcs


def encode(protocol, payload):
    """Build one escaped frame. We never compress the address/control or
    protocol fields and always escape every control character: that is
    always allowed, whatever the other side negotiated."""
    body = bytearray(b"\xff\x03")
    body += struct.pack("!H", protocol)
    body += payload
    fcs = fcs16(body) ^ 0xFFFF
    body += struct.pack("<H", fcs)
    out = bytearray([FLAG])
    for b in body:
        if b < 0x20 or b == FLAG or b == ESC:
            out.append(ESC)
            out.append(b ^ 0x20)
        else:
            out.append(b)
    out.append(FLAG)
    return bytes(out)


def decode_frame(frame):
    """Split a checked frame into (protocol, payload). Handles the
    compressed address/control (ACFC) and protocol (PFC) forms."""
    f = frame
    if len(f) >= 2 and f[0] == 0xFF and f[1] == 0x03:
        f = f[2:]
    if not f:
        return None, b""
    if f[0] & 1:                    # 1-byte compressed protocol
        return f[0], bytes(f[1:])
    if len(f) < 2:
        return None, b""
    return (f[0] << 8) | f[1], bytes(f[2:])


class Deframer(object):
    def __init__(self):
        self.buf = bytearray()
        self.esc = False
        self.bad = 0

    def feed(self, data):
        frames = []
        buf = self.buf
        for b in bytearray(data):
            if b == FLAG:
                if len(buf) >= 4:
                    if fcs16(buf) == GOOD_FCS:
                        frames.append(bytes(buf[:-2]))
                    else:
                        self.bad += 1
                del buf[:]
                self.esc = False
            elif b == ESC:
                self.esc = True
            else:
                if self.esc:
                    b ^= 0x20
                    self.esc = False
                if len(buf) < MAX_FRAME:
                    buf.append(b)
        return frames
