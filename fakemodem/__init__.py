"""FakeModem - a pretend 56k dial-up modem for Windows XP.

Windows XP talks to it through a COM port exactly like a real Hayes modem
(AT commands, ATDT, CONNECT 56000 ...). When XP "dials", FakeModem answers
with a PPP server and forwards XP's traffic out through your normal
Ethernet/Wi-Fi connection, using an outbound-only NAT with safety filters.

Written to run on Python 3.4 (the last Python that runs on Windows XP) and
on any newer Python.
"""

__version__ = "1.0.0"
