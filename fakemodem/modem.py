"""Hayes-compatible AT command modem emulator.

Windows XP's "Standard 56000 bps Modem" driver (Unimodem) sends things like

    AT&FE0V1&C1&D2S0=0      (initialise)
    ATDT5551234             (dial)

and waits for "OK" / "CONNECT 56000".  After CONNECT every byte is PPP data
until XP hangs up (drops DTR, sends +++ATH, or ends the PPP session).
"""

import logging
import time

from .config import SPEEDS

log = logging.getLogger("fakemodem.modem")

COMMAND, DIALING, ONLINE, ONLINE_CMD = "COMMAND", "DIALING", "ONLINE", "ONLINE_CMD"

RESULTS = {
    "OK": 0, "CONNECT": 1, "RING": 2, "NO CARRIER": 3, "ERROR": 4,
    "NO DIALTONE": 6, "BUSY": 7, "NO ANSWER": 8,
}

DEFAULT_S = {0: 0, 1: 0, 2: 43, 3: 13, 4: 10, 5: 8, 6: 2, 7: 50, 8: 2,
             10: 14, 12: 50, 25: 5, 30: 0}


class Modem(object):
    def __init__(self, line, cfg, session_factory, sound=None):
        self.line = line
        self.cfg = cfg
        self.session_factory = session_factory
        self.sound = sound
        self.session = None
        self.last_number = ""
        self.profile = cfg.speed_for("")
        self.last_line = ""
        self.connected_at = None     # time.time() of CONNECT, for the window
        self.muted = False           # "Sound" box in the window
        self.ui_hangup = False       # "Hang up" button in the window
        self.chosen = None           # modem picked in the window (a SPEEDS key), None = by number
        self.reset()

    # ------------------------------------------------------------------
    def reset(self):
        self.s = dict(DEFAULT_S)
        self.echo = True
        self.quiet = False
        self.verbose = True
        self.xlevel = 4
        self.speaker_mode = 1      # ATM: 0 off, 1 on until connect, 2 always
        self.volume = 2            # ATL 0-3
        self.dtr_mode = 2          # AT&D
        self.state = COMMAND if self.session is None else self.state
        self.cmdbuf = bytearray()
        self.dial_until = 0.0
        self.dial_result = None
        self.dial_number = ""
        self.plus_count = 0
        self.last_rx = time.time()
        self.prev_dtr = None

    # ------------------------------------------------------------------
    def run(self, stop_event):
        """Main loop: serve one computer after another until stopped."""
        while not stop_event.is_set():
            if not self.line.t.wait_for_peer(stop_event):
                break
            self.reset()
            self.state = COMMAND
            while not stop_event.is_set():
                data = self.line.read(0.02)
                if data is None:           # computer / VM went away
                    self._hangup(report=False)
                    break
                if data:
                    self.feed(data)
                self.tick()
        self._hangup(report=False)

    # ------------------------------------------------------------------
    def feed(self, data):
        if self.state == ONLINE:
            self._online_bytes(data)
            return
        if self.state == DIALING:
            # A real modem aborts dialling if you press any key.
            log.info("Dial aborted by the computer")
            self._stop_sound()
            self.state = COMMAND
            self._result("NO CARRIER")
            return
        for b in bytearray(data):
            self._command_byte(b)

    def tick(self):
        now = time.time()
        if self.ui_hangup:
            self.ui_hangup = False
            if self.state == DIALING:
                log.info("Hung up from the FakeModem window")
                self._stop_sound()
                self.state = COMMAND
                self._result("NO CARRIER")
            elif self.session is not None:
                log.info("Hung up from the FakeModem window")
                self._hangup(report=True)
        # Watch the DTR wire (XP drops it to hang up).
        dtr = self.line.t.peer_dtr()
        if dtr is not None:
            if self.prev_dtr and not dtr and self.dtr_mode >= 2 \
                    and self.state in (ONLINE, ONLINE_CMD, DIALING):
                log.info("DTR dropped -> hanging up")
                self._stop_sound()
                self._hangup(report=True)
                if self.dtr_mode == 3:
                    self.reset()
            self.prev_dtr = dtr

        if self.state == DIALING and now >= self.dial_until:
            self._finish_dial()
        elif self.state == ONLINE:
            guard = self.s[12] / 50.0
            if self.plus_count == 3 and now - self.last_rx >= guard:
                self.plus_count = 0
                self.state = ONLINE_CMD
                log.info("+++ escape: command mode (call still up)")
                self._result("OK")
        if self.session is not None:
            self.session.tick(now)

    # ---- data mode ------------------------------------------------------
    def _online_bytes(self, data):
        now = time.time()
        guard = self.s[12] / 50.0
        esc = self.s[2]
        for b in bytearray(data):
            if b == esc and self.plus_count < 3 and \
                    (self.plus_count > 0 or now - self.last_rx >= guard):
                self.plus_count += 1
            else:
                self.plus_count = 0
            self.last_rx = now
        if self.session is not None:
            self.session.receive(data)

    def _session_send(self, data):
        if self.state == ONLINE:
            self.line.write(data)

    def remote_hangup(self, why):
        """Called by the PPP session when the call should end."""
        if self.session is None:
            return
        log.info("Call ended: %s", why)
        self._hangup(report=True)

    # ---- command mode ---------------------------------------------------
    def _command_byte(self, b):
        cr, bs = self.s[3], self.s[5]
        if self.echo:
            self.line.write(bytes(bytearray([b])))
        if b == bs or b == 127:
            if self.cmdbuf:
                self.cmdbuf.pop()
            return
        if b == cr:
            text = self.cmdbuf.decode("latin-1")
            self.cmdbuf = bytearray()
            self._command_line(text)
            return
        if b == 10 or b == 0:
            return
        self.cmdbuf.append(b)
        if len(self.cmdbuf) > 255:
            self.cmdbuf = bytearray()
        up = self.cmdbuf.upper()
        if up.endswith(b"A/"):
            self.cmdbuf = bytearray()
            if self.echo:
                self.line.write(b"\r\n")
            self._command_line(self.last_line)

    def _command_line(self, text):
        stripped = text.strip()
        up = stripped.upper()
        idx = up.find("AT")
        if idx < 0:
            return                      # real modems ignore non-AT junk
        self.last_line = stripped[idx:]
        log.debug("AT command: %r", self.last_line)
        res = self._execute(stripped[idx + 2:])
        if res is not None:
            self._result(res)

    def _execute(self, cmd):
        """Run every command on the line. Returns the final result name."""
        out = []
        i = 0
        n = len(cmd)
        up = cmd.upper()

        def num(pos):
            j = pos
            while j < n and up[j].isdigit():
                j += 1
            return (int(up[pos:j]) if j > pos else 0), j

        while i < n:
            c = up[i]
            i += 1
            if c in " \t":
                continue
            if c == "D":
                return self._dial(cmd[i:])
            if c == "A":
                return "NO CARRIER"     # nobody is calling us
            if c == "S":
                reg, i = num(i)
                if i < n and up[i] == "=":
                    val, i = num(i + 1)
                    self.s[reg] = max(0, min(255, val))
                elif i < n and up[i] == "?":
                    i += 1
                    out.append("%03d" % self.s.get(reg, 0))
                continue
            if c in "&\\%*#$-)":
                if i < n:
                    sub = up[i]
                    i += 1
                    val, i = num(i)
                    if c == "&":
                        if sub == "F":
                            self.reset()
                        elif sub == "D":
                            self.dtr_mode = val
                        elif sub == "V":
                            out.append(self._show_config())
                continue
            if c == "+":
                # Extended commands (AT+MS=..., AT+FCLASS=0 ...): accept.
                j = up.find(";", i)
                body = up[i:] if j < 0 else up[i:j]
                i = n if j < 0 else j + 1
                if body.startswith("FCLASS") and body.endswith("?"):
                    out.append("0")
                elif body.startswith("GMI"):
                    out.append("FakeModem")
                elif body.startswith("GMM"):
                    out.append("FakeModem 56K V.90")
                continue
            if c.isalpha():
                val, i = num(i)
                if i < n and up[i] == "?":
                    i += 1
                r = self._basic(c, val, out)
                if r is not None:
                    return r
                continue
            return "ERROR"
        for o in out:
            self._info(o)
        return "OK"

    def _basic(self, c, val, out):
        if c == "E":
            self.echo = bool(val)
        elif c == "Q":
            self.quiet = bool(val)
        elif c == "V":
            self.verbose = bool(val)
        elif c == "X":
            self.xlevel = val
        elif c == "M":
            self.speaker_mode = val
        elif c == "L":
            self.volume = val
        elif c == "Z":
            if self.session is not None:
                self._hangup(report=False)
            self.reset()
        elif c == "H":
            if val == 0 and self.session is not None:
                self._hangup(report=False)
        elif c == "O":
            if self.session is not None:
                self.state = ONLINE
                self.plus_count = 0
                return "CONNECT"
            return "NO CARRIER"
        elif c == "I":
            info = {
                0: "56000",
                1: "000",
                3: "FakeModem 56K V.90 (emulated)",
                4: "FakeModem by you - Ethernet in, phone line out",
            }
            out.append(info.get(val, "FakeModem"))
        # B, C, N, P, T, W, Y and friends: accepted and ignored.
        return None

    def _show_config(self):
        regs = " ".join("S%02d:%03d" % (k, v) for k, v in sorted(self.s.items()))
        return "E%d Q%d V%d X%d M%d L%d &D%d\r\n%s" % (
            self.echo, self.quiet, self.verbose, self.xlevel,
            self.speaker_mode, self.volume, self.dtr_mode, regs)

    # ---- dialling -------------------------------------------------------
    def _dial(self, rest):
        s = rest.strip()
        stay = s.endswith(";")
        if stay:
            s = s[:-1]
        if s.upper().startswith("L"):
            s = self.last_number
        digits = "".join(ch for ch in s.upper() if ch in "0123456789*#ABCD")
        if stay:
            return "OK"
        if not digits:
            digits = self.last_number or "5551234"
        self.last_number = digits
        allowed = self.cfg.phone_numbers
        chosen = self.chosen
        if chosen in SPEEDS:                 # picked in the window: any number works
            self.profile = SPEEDS[chosen]
            preset = True
        else:
            self.profile = self.cfg.speed_for(digits)
            preset = digits in SPEEDS
        busy = bool(allowed) and digits not in allowed and not preset
        log.info("Dialling %s%s", digits, " (not in phonebook -> BUSY)" if busy
                 else " -> %s%s" % (self.profile[0],
                                    " (chosen in the window)" if chosen in SPEEDS else ""))

        duration = self.cfg.dial_seconds
        if self.profile[4] == "isdn":
            duration = min(duration, 2.0)
        if self.sound is not None and self.speaker_mode != 0 and not self.muted:
            played = self.sound.play_call(digits, busy, self.volume, self.profile[4])
            if played:
                duration = played
        self.dial_number = digits
        self.dial_result = "BUSY" if busy else "CONNECT"
        self.dial_until = time.time() + duration
        self.state = DIALING
        return None                     # result comes later

    def _finish_dial(self):
        if self.speaker_mode != 2:
            self._stop_sound()
        if self.dial_result != "CONNECT":
            self.state = COMMAND
            self._result(self.dial_result)
            return
        self.session = self.session_factory(self._session_send, self.remote_hangup,
                                            self.line.backlog)
        self.state = ONLINE
        self.plus_count = 0
        self.last_rx = time.time()
        self.line.t.set_carrier(True)
        self.connected_at = time.time()
        name, down, up = self.profile[0], self.profile[1], self.profile[2]
        if self.cfg.down_bps or self.cfg.up_bps:        # 0/0 = --fast test mode
            self.line.set_rates(down, up)
        log.info("CONNECT - %s: %d bps down, %d bps up", name, down, up)
        self._result("CONNECT")

    def _stop_sound(self):
        if self.sound is not None:
            self.sound.stop()

    # ---- hang up / results ---------------------------------------------
    def _hangup(self, report):
        sess = self.session
        self.session = None
        self.connected_at = None
        if sess is not None:
            try:
                sess.close()
            except Exception:
                log.exception("Error closing session")
        was_up = self.state in (ONLINE, ONLINE_CMD)
        self.state = COMMAND
        self.line.flush_queue()
        self.line.t.set_carrier(False)
        if report and was_up:
            self._result("NO CARRIER")

    def _info(self, text):
        if self.quiet:
            return
        cr, lf = chr(self.s[3]), chr(self.s[4])
        self.line.write((cr + lf + text + cr + lf).encode("latin-1"))

    def _result(self, name):
        if self.quiet:
            return
        if name in ("BUSY", "NO DIALTONE", "NO ANSWER") and self.xlevel < 3:
            name = "NO CARRIER"
        cr, lf = chr(self.s[3]), chr(self.s[4])
        if self.verbose:
            text = name
            if name == "CONNECT" and self.xlevel > 0:
                text = self.profile[3]
            self.line.write((cr + lf + text + cr + lf).encode("latin-1"))
        else:
            self.line.write((str(RESULTS.get(name, 4)) + cr).encode("latin-1"))
