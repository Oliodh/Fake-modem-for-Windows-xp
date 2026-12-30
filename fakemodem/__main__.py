"""Start FakeModem:   python -m fakemodem [-c fakemodem.ini] [--port COM9]

--port can be a COM port (COM9) or tcp:HOST:PORT for virtual machines.
"""

import argparse
import logging
import os
import sys
import threading

from . import __version__
from .config import Config
from .dns import Blocklist
from .firewall import Firewall
from .modem import Modem
from .netstack import NetStack
from .ppp import PPPSession
from .sound import SoundPlayer
from .transport import Line, SerialTransport, TcpTransport

BANNER = r"""
  ______    _        __  __           _
 |  ____|  | |      |  \/  |         | |
 | |__ __ _| | _____| \  / | ___   __| | ___ _ __ ___
 |  __/ _` | |/ / _ \ |\/| |/ _ \ / _` |/ _ \ '_ ` _ \
 | | | (_| |   <  __/ |  | | (_) | (_| |  __/ | | | | |
 |_|  \__,_|_|\_\___|_|  |_|\___/ \__,_|\___|_| |_| |_|   56K  v%s
"""


def build_transport(spec):
    if spec.lower().startswith("tcp:"):
        _, host, port = spec.split(":")
        if host not in ("127.0.0.1", "localhost"):
            logging.getLogger("fakemodem").warning(
                "SECURITY: listening on %s - other computers could use your modem!", host)
        return TcpTransport(host, int(port))
    return SerialTransport(spec)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="fakemodem", description="Pretend 56k modem for Windows XP")
    ap.add_argument("-c", "--config", default=None, help="settings file (fakemodem.ini)")
    ap.add_argument("--port", default=None, help="COM9, or tcp:127.0.0.1:2323")
    ap.add_argument("--fast", action="store_true", help="no 56k speed limit")
    ap.add_argument("--quiet", action="store_true", help="no modem sound")
    ap.add_argument("--debug", action="store_true")
    ap.add_argument("--gui", action="store_true", help="show the FakeModem window")
    args = ap.parse_args(argv)

    logbuf = None
    if args.gui:
        try:
            from . import gui
            logbuf = gui.LogBuffer()
        except Exception as e:          # no tkinter: carry on in the black window
            print("The FakeModem window could not open (%s); using text mode." % e)
            args.gui = False

    cfg_path = args.config
    if cfg_path is None:
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for cand in (os.path.join(os.getcwd(), "fakemodem.ini"), os.path.join(here, "fakemodem.ini")):
            if os.path.isfile(cand):
                cfg_path = cand
                break
    cfg = Config(cfg_path)
    if args.port:
        cfg.port = args.port
    if args.fast:
        cfg.down_bps = cfg.up_bps = 0
    if args.quiet:
        cfg.sound = False

    level = logging.DEBUG if (args.debug or cfg.debug) else logging.INFO
    fmt = logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S")
    root = logging.getLogger()
    root.setLevel(level)
    if sys.stdout is not None:          # pythonw.exe has no console
        h = logging.StreamHandler(sys.stdout)
        h.setFormatter(fmt)
        root.addHandler(h)
    if logbuf is not None:
        root.addHandler(logbuf)
    if cfg.logfile:
        try:
            fh = logging.FileHandler(cfg.logfile)
            fh.setFormatter(logging.Formatter("%(asctime)s %(name)s %(message)s"))
            root.addHandler(fh)
        except IOError:
            pass
    log = logging.getLogger("fakemodem")

    if sys.stdout is not None:
        print(BANNER % __version__)
    bad = cfg.problems()
    if bad:
        for b in bad:
            log.error(b)
        if args.gui:
            gui.show_error("FakeModem 56K", "\n\n".join(bad))
        return 2

    if cfg.https_helper:
        from .webhelper import clock_problem
        clock = clock_problem()
        if clock:
            log.warning("WARNING: %s", clock)
    fw = Firewall(cfg)
    blocklist = Blocklist.from_file(cfg.blocklist)
    log.info("Safety: inbound connections impossible | home network %s | TCP ports %s | "
             "DNS via %s | %d blocklisted names",
             "BLOCKED" if cfg.block_private else "allowed",
             "all" if cfg.allow_tcp_ports is None else ",".join(str(p) for p in sorted(cfg.allow_tcp_ports)),
             ", ".join(cfg.dns_servers), len(blocklist.names))

    try:
        transport = build_transport(cfg.port)
    except SystemExit as e:
        if not args.gui:
            raise
        gui.show_error("FakeModem 56K", str(e))
        return 1
    line = Line(transport, cfg.down_bps, cfg.up_bps)
    sound = SoundPlayer(cfg)

    def session_factory(send, hangup, backlog):
        return PPPSession(cfg, send, hangup, backlog,
                          lambda sess: NetStack(cfg, sess, fw, blocklist,
                                                lambda: line.down_rate))

    modem = Modem(line, cfg, session_factory, sound)
    stop = threading.Event()
    log.info("Modem ready on %s. In Windows, dial any number with the "
             "'FakeModem 56K' connection. Ctrl+C to quit.", cfg.port)
    t = threading.Thread(target=modem.run, args=(stop,), name="modem")
    t.daemon = True
    t.start()
    if args.gui:
        win = gui.ModemWindow(modem, line, cfg, sound, logbuf, __version__, stop)
        try:
            win.run()
        except KeyboardInterrupt:
            pass
        log.info("Shutting down...")
    else:
        try:
            while t.is_alive():
                t.join(0.5)
        except KeyboardInterrupt:
            log.info("Shutting down...")
    stop.set()
    t.join(3)
    sound.stop()
    line.close()
    transport.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
