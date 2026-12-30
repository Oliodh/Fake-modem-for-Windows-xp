# FakeModem 56K

A pretend dial-up modem for **Windows XP** (and, new, **Windows 10/11**). XP thinks it has a real
"Standard 56000 bps Modem" on a COM port. You click **Dial**, hear the real
dial-up screech, get `CONNECT 56000`, and surf the web at true 56k speed. In
reality, FakeModem sends the traffic over your normal Ethernet cable.

Everything runs on the XP computer itself.

* Hayes AT command modem on a virtual COM cable (com0com)
* A modem-style window with blinking HS/CD/OH/RD/SD lights, live speed graph, call timer and log
* Pick the modem in the window: 14.4k to ISDN 128k, plus FM-72 and FM-512 under "Experimental modems" (works the same on XP and Windows 10/11)
* PPP with PAP login, IPCP, and a built-in outbound-only NAT
* Dial-up sound made from real V.90 signals (dial tone, DTMF, answer tone, V.8, training)
* Throttled to real 56k speed. Dial `144`, `288`, `336`, `92`, `64` or `128` for 14.4k to ISDN 128k, or `72` / `512` for FM-72 / FM-512, FakeModem's own made-up modems
* **Whole PC mode:** every program goes online through the modem, not just the browser
* **HTTPS helper:** old Internet Explorer gets modern https:// sites, with certificates checked
* Safety: nothing can connect in, the home network and worm ports are blocked,
  DNS goes through Quad9 plus a blocklist, there is a login lock-out, and an
  optional XP lock-down

![The FakeModem window](extras/window_screenshot.png)

**Start here: [READ ME FIRST.md](READ%20ME%20FIRST.md)**

Quick version: on a modern PC, run `get_downloads.ps1` (it fetches Python 3.4.4
and com0com into `downloads/`). Copy the folder to Windows XP, then run
`INSTALL.bat`, then `Start FakeModem.bat`.

On Windows 10/11, see "Windows 10 and 11" in READ ME FIRST: you need a COM-port cable (two USB-serial adapters and a null-modem cable, or a signed virtual pair), then run `INSTALL on Windows 10 or 11.bat`.

Tests: `python tests/fake_xp_dialer.py` simulates XP dialling in (needs internet).
