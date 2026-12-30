"""The FakeModem window: a modem front panel with lights, the call status,
live speed and the log.  Plain tkinter, so it runs on Python 3.4 / XP.

The modem itself runs in its own thread; this window only looks at it
(10 times a second) and sets two flags: modem.ui_hangup and modem.muted.
"""

import collections
import logging
import os
import time

import tkinter as tk
from tkinter import messagebox

from .config import EXPERIMENTAL_MODEMS, REAL_MODEMS, SPEEDS

PANEL = "#26282c"
PANEL_EDGE = "#3a3d42"
LED_OFF = "#3b2a12"
LED_RED_OFF = "#3a1616"
LED_ON = "#ffb000"
LED_RED_ON = "#ff3b30"
LED_GREEN_ON = "#38e04a"
LED_GREEN_OFF = "#163a1a"

# name, tooltip-ish meaning, colour
LEDS = [
    ("HS", "High speed", "amber"),
    ("AA", "Auto answer", "amber"),
    ("CD", "Carrier detect", "green"),
    ("OH", "Off hook", "red"),
    ("RD", "Receive data", "amber"),
    ("SD", "Send data", "amber"),
    ("TR", "Terminal ready", "green"),
    ("MR", "Modem ready", "green"),
]

STATE_TEXT = {
    "COMMAND": "Waiting for a call",
    "DIALING": "Dialling...",
    "ONLINE": "Connected",
    "ONLINE_CMD": "Connected (command mode)",
}


class LogBuffer(logging.Handler):
    """Keeps log lines for the window (the modem thread writes, the window reads)."""

    def __init__(self):
        logging.Handler.__init__(self)
        self.lines = collections.deque(maxlen=2000)
        self.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S"))

    def emit(self, record):
        try:
            self.lines.append((record.levelno, self.format(record)))
        except Exception:
            pass

    def drain(self):
        out = []
        while self.lines:
            try:
                out.append(self.lines.popleft())
            except IndexError:
                break
        return out


def human_bytes(n):
    if n < 1024:
        return "%d bytes" % n
    if n < 1024 * 1024:
        return "%.1f KB" % (n / 1024.0)
    return "%.2f MB" % (n / (1024.0 * 1024.0))


def human_time(sec):
    sec = int(sec)
    return "%d:%02d:%02d" % (sec // 3600, (sec // 60) % 60, sec % 60)


def show_error(title, text):
    """A message box for problems found before the window opens."""
    root = tk.Tk()
    root.withdraw()
    messagebox.showerror(title, text)
    root.destroy()


class ModemWindow(object):
    def __init__(self, modem, line, cfg, sound, logbuf, version, stop_event):
        self.modem = modem
        self.line = line
        self.cfg = cfg
        self.sound = sound
        self.logbuf = logbuf
        self.stop_event = stop_event
        self.history = collections.deque([0.0] * 60, maxlen=60)
        self.prev_bytes = 0
        self.prev_time = time.time()
        self.speed_now = 0.0
        self.peak = 0.0
        self.blink = False
        self.closing = False

        root = tk.Tk()
        self.root = root
        root.title("FakeModem 56K")
        root.resizable(True, True)
        root.minsize(560, 520)
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        try:
            root.option_add("*Font", "Tahoma 8")
        except tk.TclError:
            pass

        self._build_panel(version)
        self._build_status()
        self._build_buttons()
        self._build_log()
        # Fix the size now, so long texts later don't make the window jump.
        root.update_idletasks()
        root.geometry("%dx%d" % (max(root.winfo_reqwidth(), 600), root.winfo_reqheight()))
        root.after(100, self.update)

    # ---- layout ----------------------------------------------------------
    def _build_panel(self, version):
        c = tk.Canvas(self.root, height=118, bg=PANEL, highlightthickness=0)
        c.pack(fill="x")
        self.panel = c
        self.leds = {}
        self.version = version
        c.bind("<Configure>", lambda e: self._draw_panel())

    def _draw_panel(self):
        c = self.panel
        c.delete("all")
        w = max(c.winfo_width(), 560)
        c.create_rectangle(6, 6, w - 6, 112, outline=PANEL_EDGE, width=2)
        c.create_text(20, 26, text="FakeModem", fill="#e8e8e8", anchor="w",
                      font=("Arial", 16, "bold italic"))
        c.create_text(150, 29, text="56K  ·  v%s" % self.version, fill="#9aa0a6",
                      anchor="w", font=("Arial", 9))
        c.create_text(w - 20, 28, text="EXTERNAL DATA/FAX MODEM", fill="#6b7078",
                      anchor="e", font=("Arial", 7, "bold"))
        n = len(LEDS)
        left, right = 40, w - 40
        step = (right - left) / float(n - 1)
        self.leds = {}
        for i, (name, meaning, _colour) in enumerate(LEDS):
            x = left + i * step
            y = 66
            glow = c.create_oval(x - 11, y - 11, x + 11, y + 11, outline="", fill=PANEL)
            led = c.create_oval(x - 6, y - 6, x + 6, y + 6, outline="#111", width=1,
                                fill=LED_OFF)
            c.create_text(x, y + 22, text=name, fill="#d0d0d0", font=("Arial", 9, "bold"))
            c.create_text(x, y + 36, text=meaning, fill="#7d838a", font=("Arial", 6))
            self.leds[name] = (glow, led)

    def _build_status(self):
        f = tk.Frame(self.root, padx=10, pady=8)
        f.pack(fill="x")
        self.state_var = tk.StringVar(value="Starting...")
        tk.Label(f, textvariable=self.state_var, font=("Tahoma", 14, "bold"),
                 anchor="w").grid(row=0, column=0, columnspan=4, sticky="w")
        self.detail_var = tk.StringVar(value="")
        tk.Label(f, textvariable=self.detail_var, fg="#555", anchor="w").grid(
            row=1, column=0, columnspan=4, sticky="w", pady=(0, 6))

        self.vals = {}
        # (label, key, row, column, columns the value may use)
        cells = [("Modem", "type", 2, 0, 3), ("Line speed", "rate", 3, 0, 3),
                 ("Connected for", "time", 4, 0, 1), ("Speed now", "now", 4, 2, 1),
                 ("Received", "down", 5, 0, 1), ("Sent", "up", 5, 2, 1)]
        for label, key, r, col, span in cells:
            tk.Label(f, text=label + ":", fg="#444", anchor="w").grid(
                row=r, column=col, sticky="w", padx=(0, 6))
            v = tk.StringVar(value="-")
            tk.Label(f, textvariable=v, anchor="w", font=("Tahoma", 8, "bold")).grid(
                row=r, column=col + 1, columnspan=span, sticky="w", padx=(0, 24))
            self.vals[key] = v
        f.columnconfigure(1, weight=1)
        f.columnconfigure(3, weight=1)

        self._build_chooser()

        g = tk.Frame(self.root, padx=10)
        g.pack(fill="x")
        self.graph = tk.Canvas(g, height=60, bg="#0d1a0f", highlightthickness=1,
                               highlightbackground="#808080")
        self.graph.pack(fill="x")

    def _build_chooser(self):
        f = tk.LabelFrame(self.root, text=" Choose your modem ", padx=8, pady=4)
        f.pack(fill="x", padx=10, pady=(0, 8))
        self.choice_var = tk.StringVar(value=self._load_choice())
        self.modem.chosen = None if self.choice_var.get() == "auto" else self.choice_var.get()

        real = tk.Frame(f)
        real.pack(side="left", fill="both", expand=True, anchor="n")
        tk.Radiobutton(real, text="By the number you dial (56, 144, 512 ...)",
                       variable=self.choice_var, value="auto",
                       command=self.on_choose).grid(row=0, column=0, columnspan=2, sticky="w")
        for i, key in enumerate(REAL_MODEMS):
            tk.Radiobutton(real, text=SPEEDS[key][0], variable=self.choice_var, value=key,
                           command=self.on_choose).grid(row=1 + i // 2, column=i % 2,
                                                        sticky="w", padx=(0, 10))

        exp = tk.LabelFrame(f, text=" Experimental modems ", fg="#b04a00", padx=6, pady=2)
        exp.pack(side="left", fill="y", padx=(10, 0))
        for key in EXPERIMENTAL_MODEMS:
            tk.Radiobutton(exp, text=SPEEDS[key][0], variable=self.choice_var, value=key,
                           command=self.on_choose).pack(anchor="w")
        tk.Label(exp, text="Made up by FakeModem: no real\nphone-line modem was this fast.",
                 fg="#777", justify="left").pack(anchor="w", pady=(2, 0))

    def _choice_file(self):
        return os.path.join(getattr(self.cfg, "base", "") or ".", "modem_choice.txt")

    def _load_choice(self):
        try:
            with open(self._choice_file()) as fh:
                val = fh.read().strip()
        except (IOError, OSError):
            return "auto"
        return val if val in SPEEDS else "auto"

    def on_choose(self):
        val = self.choice_var.get()
        self.modem.chosen = None if val == "auto" else val
        try:
            with open(self._choice_file(), "w") as fh:
                fh.write(val + "\n")
        except (IOError, OSError):
            pass
        log = logging.getLogger("fakemodem")
        name = "by the number you dial" if val == "auto" else SPEEDS[val][0]
        if self.modem.session is not None or self.modem.state == "DIALING":
            log.info("Modem chosen: %s (from the next call)", name)
        else:
            log.info("Modem chosen: %s", name)

    def _build_buttons(self):
        f = tk.Frame(self.root, padx=10, pady=8)
        f.pack(fill="x")
        self.hang_btn = tk.Button(f, text="Hang up", width=12, command=self.on_hangup)
        self.hang_btn.pack(side="left")
        self.sound_var = tk.IntVar(value=1 if self.cfg.sound else 0)
        cb = tk.Checkbutton(f, text="Modem sound", variable=self.sound_var,
                            command=self.on_sound)
        cb.pack(side="left", padx=12)
        if not self.cfg.sound:
            cb.configure(state="disabled", text="Modem sound (off in fakemodem.ini)")
        tk.Button(f, text="Quit", width=10, command=self.on_close).pack(side="right")
        tk.Button(f, text="Dial numbers...", width=14,
                  command=self.on_numbers).pack(side="right", padx=6)

    def _build_log(self):
        f = tk.LabelFrame(self.root, text=" Log ", padx=4, pady=4)
        f.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        sb = tk.Scrollbar(f)
        sb.pack(side="right", fill="y")
        t = tk.Text(f, height=8, wrap="word", font=("Lucida Console", 8),
                    yscrollcommand=sb.set, bg="white", state="disabled")
        t.pack(side="left", fill="both", expand=True)
        sb.config(command=t.yview)
        t.tag_configure("warn", foreground="#b35c00")
        t.tag_configure("error", foreground="#c00000")
        self.log_text = t

    # ---- buttons ---------------------------------------------------------
    def on_hangup(self):
        self.modem.ui_hangup = True

    def on_sound(self):
        muted = not self.sound_var.get()
        self.modem.muted = muted
        if muted and self.sound is not None:
            try:
                self.sound.stop()
            except Exception:
                pass

    def on_numbers(self):
        lines = ["With \"By the number you dial\" chosen, the phone number in",
                 "the 'FakeModem 56K' dial-up window picks the modem:", ""]
        for num in REAL_MODEMS:
            lines.append("   %-5s  %s" % (num, SPEEDS[num][0]))
        lines += ["", "Experimental:"]
        for num in EXPERIMENTAL_MODEMS:
            lines.append("   %-5s  %s" % (num, SPEEDS[num][0]))
        lines += ["", "Any other number: 56k modem (V.90).",
                  "Pick a modem in the window and any number uses that one."]
        messagebox.showinfo("FakeModem - dial numbers", "\n".join(lines), parent=self.root)

    def on_close(self):
        if self.closing:
            return
        if self.modem.session is not None:
            if not messagebox.askyesno(
                    "FakeModem 56K",
                    "You are online.\n\nHang up and unplug the modem?", parent=self.root):
                return
        self.closing = True
        self.stop_event.set()
        self.root.destroy()

    # ---- refresh ---------------------------------------------------------
    def _led(self, name, on):
        if name not in self.leds:
            return
        colour = dict((n, c) for n, _m, c in LEDS)[name]
        if colour == "red":
            fill, off, glow = LED_RED_ON, LED_RED_OFF, "#4a1c1a"
        elif colour == "green":
            fill, off, glow = LED_GREEN_ON, LED_GREEN_OFF, "#1d3d20"
        else:
            fill, off, glow = LED_ON, LED_OFF, "#4a3a14"
        g, led = self.leds[name]
        self.panel.itemconfigure(led, fill=fill if on else off)
        self.panel.itemconfigure(g, fill=glow if on else PANEL)

    def update(self):
        if self.closing:
            return
        try:
            self._refresh()
        except Exception:
            logging.getLogger("fakemodem").exception("Window refresh failed")
        if not self.stop_event.is_set():
            self.root.after(100, self.update)
        elif not self.closing:
            self.state_var.set("FakeModem stopped")
            self.root.after(500, self.update)

    def _refresh(self):
        m, line = self.modem, self.line
        now = time.time()
        self.blink = not self.blink
        state = m.state
        online = m.session is not None
        prof = m.profile

        # lights
        self._led("MR", not self.stop_event.is_set())
        self._led("TR", bool(m.prev_dtr))
        self._led("AA", m.s.get(0, 0) > 0)
        self._led("OH", state in ("DIALING", "ONLINE", "ONLINE_CMD"))
        self._led("CD", online)
        self._led("HS", online and prof[1] > 33600)
        self._led("RD", now - line.last_down < 0.12)
        self._led("SD", now - line.last_up < 0.12)

        # status text
        text = STATE_TEXT.get(state, state)
        if state == "DIALING":
            text = "Dialling %s..." % m.dial_number
            detail = "Listen to the handshake: %s" % prof[0]
        elif online:
            detail = "Dialled %s  -  surf away!" % m.last_number
        elif self.stop_event.is_set():
            text, detail = "FakeModem stopped", "Close this window and start it again."
        else:
            detail = "On %s. Open 'FakeModem 56K' in Network Connections and press Dial." \
                     % self.cfg.port
        self.state_var.set(text)
        self.detail_var.set(detail)

        # speed (once a second)
        if now - self.prev_time >= 1.0:
            total = line.bytes_down
            self.speed_now = (total - self.prev_bytes) / (now - self.prev_time)
            self.prev_bytes, self.prev_time = total, now
            self.history.append(self.speed_now if online else 0.0)
            self._draw_graph()

        if online or state == "DIALING":
            self.vals["type"].set(prof[0])
            if line.down_rate > 0:
                self.vals["rate"].set("%s down / %s up" % (self._bps(prof[1]), self._bps(prof[2])))
            else:
                self.vals["rate"].set("no limit (--fast)")
        else:
            self.vals["type"].set("-")
            self.vals["rate"].set("-")
        if m.connected_at:
            self.vals["time"].set(human_time(now - m.connected_at))
        else:
            self.vals["time"].set("-")
        self.vals["now"].set("%.1f KB/s" % (self.speed_now / 1024.0) if online else "-")
        self.vals["down"].set(human_bytes(line.bytes_down))
        self.vals["up"].set(human_bytes(line.bytes_up))
        self.hang_btn.configure(state="normal" if (online or state == "DIALING") else "disabled")

        # log
        new = self.logbuf.drain()
        if new:
            t = self.log_text
            t.configure(state="normal")
            for level, msg in new:
                tag = "error" if level >= logging.ERROR else ("warn" if level >= logging.WARNING else "")
                t.insert("end", msg + "\n", tag)
            if int(t.index("end-1c").split(".")[0]) > 1500:
                t.delete("1.0", "500.0")
            t.see("end")
            t.configure(state="disabled")

    @staticmethod
    def _bps(n):
        if n >= 1000:
            return "%g kbps" % (n / 1000.0)
        return "%d bps" % n

    def _draw_graph(self):
        c = self.graph
        c.delete("all")
        w = max(c.winfo_width(), 100)
        h = max(c.winfo_height(), 40)
        for i in range(1, 4):
            y = h * i / 4.0
            c.create_line(0, y, w, y, fill="#17331b")
        top = max(max(self.history), 1024.0)
        pts = []
        n = len(self.history)
        for i, v in enumerate(self.history):
            x = w * i / float(n - 1)
            y = h - 4 - (h - 10) * (v / top)
            pts.extend((x, y))
        c.create_line(*pts, fill="#38e04a", width=2)
        c.create_text(6, 4, anchor="nw", fill="#7fdc8a", font=("Lucida Console", 7),
                      text="download speed, last 60 s  (top %.1f KB/s)" % (top / 1024.0))

    def run(self):
        self.root.mainloop()
