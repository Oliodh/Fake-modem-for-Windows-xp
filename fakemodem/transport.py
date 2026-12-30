"""The "phone line": how bytes get between Windows XP and FakeModem.

Two kinds of line are supported:

* SerialTransport - a COM port.  On XP this is one end of the virtual
  "cable" the installer sets up: Windows' modem driver sits on one end
  (COM8) and FakeModem on the other (COM9).
* TcpTransport    - a TCP socket.  Use it when XP runs in a virtual machine
  (VirtualBox, QEMU, 86Box, PCem ...) whose COM port is set to "TCP".

On top of either one, `Line` adds a background writer that throttles the
speed so it really feels like 56k.
"""

import collections
import logging
import select
import socket
import threading
import time

log = logging.getLogger("fakemodem.line")


class Transport(object):
    def read(self, timeout):
        """Return bytes (maybe empty) or None if the line went away."""
        raise NotImplementedError

    def write(self, data):
        raise NotImplementedError

    def peer_dtr(self):
        """True/False if we can see the computer's DTR wire, None if not."""
        return None

    def set_carrier(self, on):
        """Raise/lower our DCD (carrier detect) wire, if we can."""

    def wait_for_peer(self, stop_event):
        """Block until the computer side is attached. Returns False on stop."""
        return True

    def close(self):
        pass


class SerialTransport(Transport):
    """A COM port, opened straight through the Windows API (ctypes), so no
    extra Python packages are needed on Windows XP."""

    GENERIC_RW = 0xC0000000
    OPEN_EXISTING = 3
    SETRTS, SETDTR, CLRDTR = 3, 5, 6
    MS_DSR_ON = 0x20

    def __init__(self, port, baud=115200, carrier_on_dtr=False):
        import ctypes
        from ctypes import wintypes
        self.ct = ctypes
        k = ctypes.windll.kernel32
        self.k = k
        name = port if port.startswith("\\\\") else "\\\\.\\" + port
        k.CreateFileW.restype = wintypes.HANDLE
        h = k.CreateFileW(name, wintypes.DWORD(self.GENERIC_RW), 0, None,
                          self.OPEN_EXISTING, 0, None)
        if h is None or h == wintypes.HANDLE(-1).value:
            raise SystemExit("Could not open %s (error %d). Is the FakeModem port "
                             "installed, and is nothing else using it?"
                             % (port, k.GetLastError()))
        h = wintypes.HANDLE(h)
        self.h = h
        k.SetupComm(h, 16384, 16384)
        dcb = ctypes.create_string_buffer(28)
        ctypes.memmove(dcb, ctypes.byref(ctypes.c_uint32(28)), 4)
        k.GetCommState(h, dcb)
        spec = "baud=%d parity=N data=8 stop=1 dtr=on rts=on octs=off odsr=off" % baud
        if not k.BuildCommDCBW(spec, dcb) or not k.SetCommState(h, dcb):
            log.warning("Could not set %s line settings (continuing)", port)
        # Reads return at once with whatever is waiting; writes give up after 5 s.
        timeouts = (ctypes.c_uint32 * 5)(0xFFFFFFFF, 0, 0, 0, 5000)
        k.SetCommTimeouts(h, timeouts)
        self.carrier_on_dtr = carrier_on_dtr
        k.EscapeCommFunction(h, self.SETRTS)
        k.EscapeCommFunction(h, self.CLRDTR if carrier_on_dtr else self.SETDTR)
        self.buf = ctypes.create_string_buffer(4096)
        self.port = port
        self.dead = False
        log.info("Opened %s", port)

    def read(self, timeout):
        if self.dead:
            return None
        ct = self.ct
        n = ct.c_uint32(0)
        deadline = time.time() + timeout
        while True:
            if not self.k.ReadFile(self.h, self.buf, 4096, ct.byref(n), None):
                log.error("COM port read failed (error %d)", self.k.GetLastError())
                self.dead = True
                return None
            if n.value:
                return self.buf.raw[:n.value]
            if time.time() >= deadline:
                return b""
            time.sleep(0.004)

    def write(self, data):
        if self.dead:
            return
        ct = self.ct
        n = ct.c_uint32(0)
        if not self.k.WriteFile(self.h, data, len(data), ct.byref(n), None):
            log.error("COM port write failed (error %d)", self.k.GetLastError())

    def peer_dtr(self):
        st = self.ct.c_uint32(0)
        if not self.k.GetCommModemStatus(self.h, self.ct.byref(st)):
            return None
        return bool(st.value & self.MS_DSR_ON)

    def set_carrier(self, on):
        if self.carrier_on_dtr:
            self.k.EscapeCommFunction(self.h, self.SETDTR if on else self.CLRDTR)

    def close(self):
        try:
            self.k.CloseHandle(self.h)
        except Exception:
            pass


class TcpTransport(Transport):
    """FakeModem listens; the virtual machine's COM port connects to it."""

    def __init__(self, host, port):
        self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server.bind((host, port))
        self.server.listen(1)
        self.server.settimeout(0.5)
        self.client = None
        self.lock = threading.Lock()
        log.info("Waiting for the virtual machine's COM port on tcp://%s:%d",
                 host, port)

    def wait_for_peer(self, stop_event):
        while not stop_event.is_set():
            try:
                c, addr = self.server.accept()
            except socket.timeout:
                continue
            except OSError:
                return False
            c.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            c.setblocking(True)
            with self.lock:
                self.client = c
            log.info("Computer attached from %s:%d", addr[0], addr[1])
            return True
        return False

    def read(self, timeout):
        c = self.client
        if c is None:
            return None
        try:
            r, _, _ = select.select([c], [], [], timeout)
            if not r:
                return b""
            data = c.recv(4096)
        except (OSError, ValueError):
            data = b""
        if not data:
            self._drop()
            return None
        return data

    def write(self, data):
        c = self.client
        if c is None:
            return
        try:
            c.sendall(data)
        except OSError:
            self._drop()

    def _drop(self):
        with self.lock:
            if self.client is not None:
                try:
                    self.client.close()
                except OSError:
                    pass
                self.client = None
                log.info("Computer detached")

    def close(self):
        self._drop()
        try:
            self.server.close()
        except OSError:
            pass


class Line(object):
    """Throttled writer in front of a Transport.

    `down_bps` is the modem speed towards the computer (e.g. 56000) and
    `up_bps` towards the internet (e.g. 33600, as a real V.90 modem).
    Both count 10 bits per byte (8N1 serial framing). 0 = no limit.
    """

    def __init__(self, transport, down_bps=56000, up_bps=33600):
        self.t = transport
        self.down_rate = down_bps / 10.0
        self.up_rate = up_bps / 10.0
        self.queue = collections.deque()
        self.pending = 0
        self.cond = threading.Condition()
        self.stopped = False
        self._up_tokens = 0.0
        self._up_last = time.time()
        # Counters for the FakeModem window (bytes and when they last moved).
        self.bytes_down = 0
        self.bytes_up = 0
        self.last_down = 0.0
        self.last_up = 0.0
        self.thread = threading.Thread(target=self._writer, name="line-writer")
        self.thread.daemon = True
        self.thread.start()

    def set_rates(self, down_bps, up_bps):
        """Change the line speed (each call can be a different modem)."""
        with self.cond:
            self.down_rate = down_bps / 10.0
            self.up_rate = up_bps / 10.0
            self._up_tokens = 0.0

    # ---- computer -> modem --------------------------------------------
    def read(self, timeout):
        data = self.t.read(timeout)
        if data:
            self.bytes_up += len(data)
            self.last_up = time.time()
        if data and self.up_rate > 0:
            # Pretend the bytes need time to arrive over the phone line.
            now = time.time()
            self._up_tokens = min(self._up_tokens + (now - self._up_last) * self.up_rate,
                                  self.up_rate * 0.25)
            self._up_last = now
            self._up_tokens -= len(data)
            if self._up_tokens < 0:
                time.sleep(-self._up_tokens / self.up_rate)
                self._up_last = time.time()
                self._up_tokens = 0.0
        return data

    # ---- modem -> computer --------------------------------------------
    def write(self, data):
        if not data:
            return
        with self.cond:
            self.queue.append(bytes(data))
            self.pending += len(data)
            self.cond.notify()

    def flush_queue(self):
        with self.cond:
            self.queue.clear()
            self.pending = 0

    def backlog(self):
        """Bytes waiting to go to the computer (used for flow control)."""
        return self.pending

    def _writer(self):
        tick = 0.02
        tokens = 0.0
        last = time.time()
        while True:
            with self.cond:
                while not self.queue and not self.stopped:
                    self.cond.wait(0.5)
                    last = time.time()
                    tokens = 0.0
                if self.stopped:
                    return
                if self.down_rate <= 0:
                    chunk = b"".join(self.queue)
                    self.queue.clear()
                else:
                    now = time.time()
                    tokens = min(tokens + (now - last) * self.down_rate,
                                 self.down_rate * tick * 4)
                    last = now
                    want = int(tokens)
                    if want <= 0:
                        chunk = b""
                    else:
                        parts = []
                        got = 0
                        while self.queue and got < want:
                            head = self.queue[0]
                            take = want - got
                            if len(head) <= take:
                                parts.append(self.queue.popleft())
                                got += len(head)
                            else:
                                parts.append(head[:take])
                                self.queue[0] = head[take:]
                                got += take
                        chunk = b"".join(parts)
                        tokens -= len(chunk)
                self.pending -= len(chunk)
            if chunk:
                self.t.write(chunk)
                self.bytes_down += len(chunk)
                self.last_down = time.time()
            if self.down_rate > 0:
                time.sleep(tick)

    def close(self):
        with self.cond:
            self.stopped = True
            self.cond.notify()
