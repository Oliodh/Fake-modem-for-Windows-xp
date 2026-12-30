"""Switch "whole PC on the modem" mode ON or OFF (Windows XP).

ON:
  * the network cable's DNS server becomes the modem (172.31.233.1). FakeModem
    answers with stand-in addresses that only exist on the dial-up line, so
    every program's traffic has to go through the modem: modem speed and
    all the safety rules. Without dialling in there is no internet at all,
    just like a real 1999 PC.
  * Internet Explorer uses the FakeModem proxy on the network cable too
    (it already does on the dial-up connection).
  * The WinHTTP proxy (used by Windows Update and some programs) is set too.
  The old settings are saved in wholepc_backup.txt.

OFF puts the saved settings back.

Usage:  python setup\\wholepc.py on|off
"""

import binascii
import json
import os
import subprocess
import struct
import sys

try:
    import winreg
except ImportError:  # pragma: no cover - not Windows
    winreg = None

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKUP = os.path.join(HERE, "wholepc_backup.txt")
MODEM_DNS = "172.31.233.1"
PROXY = "172.31.233.1:8080"
IFACES = r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces"
INET = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings\Connections"


def run(cmd):
    try:
        return subprocess.call(cmd, shell=True, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
    except OSError:
        return -1


def lan_interfaces():
    """{guid: current NameServer} for adapters that have an IP address."""
    out = {}
    k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, IFACES)
    i = 0
    while True:
        try:
            guid = winreg.EnumKey(k, i)
        except OSError:
            break
        i += 1
        try:
            sub = winreg.OpenKey(k, guid)
        except OSError:
            continue

        def val(name, default=""):
            try:
                return winreg.QueryValueEx(sub, name)[0]
            except OSError:
                return default
        addrs = []
        for name in ("DhcpIPAddress", "IPAddress"):
            v = val(name, "")
            addrs += v if isinstance(v, list) else [v]
        addrs = [a for a in addrs if a and a != "0.0.0.0" and not a.startswith("172.31.")]
        if addrs:
            out[guid] = val("NameServer", "")
        winreg.CloseKey(sub)
    winreg.CloseKey(k)
    return out


def set_dns(guid, servers):
    """servers: "a,b" or "" (= get DNS automatically again)."""
    try:
        sub = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, IFACES + "\\" + guid, 0,
                             winreg.KEY_SET_VALUE)
        winreg.SetValueEx(sub, "NameServer", 0, winreg.REG_SZ, servers)
        winreg.CloseKey(sub)
    except OSError as e:
        print("  Could not change the DNS setting (%s). Run this as an Administrator." % e)
        return False
    # Tell Windows right away (the registry alone counts after a restart).
    names = [s for s in servers.replace(" ", ",").split(",") if s]
    if has_tool("wbem\\wmic.exe"):                        # Windows XP
        lst = ",".join('"%s"' % s for s in names)
        run('wmic nicconfig where "SettingID=\'%s\'" call SetDNSServerSearchOrder (%s)' % (guid, lst))
    else:                                                  # Windows 10/11: no wmic
        what = ("-ServerAddresses " + ",".join(names)) if names else "-ResetServerAddresses"
        run('powershell -NoProfile -Command "Get-NetAdapter | Where-Object '
            '{ $_.InterfaceGuid -eq \'%s\' } | Set-DnsClientServerAddress %s"' % (guid, what))
    return True


def has_tool(name):
    return os.path.isfile(os.path.join(os.environ.get("SystemRoot", r"C:\WINDOWS"),
                                       "System32", name))


def winhttp_proxy(on):
    """The proxy for Windows' own background downloads (WinHTTP)."""
    if has_tool("proxycfg.exe"):                           # Windows XP
        run('proxycfg -p %s "<local>"' % PROXY if on else "proxycfg -d")
    else:                                                  # Windows Vista and newer
        run('netsh winhttp set proxy %s "<local>"' % PROXY if on else "netsh winhttp reset proxy")


def ie_lan_proxy(blob):
    k = winreg.CreateKey(winreg.HKEY_CURRENT_USER, INET)
    try:
        old = winreg.QueryValueEx(k, "DefaultConnectionSettings")[0]
    except OSError:
        old = None
    if blob is None:
        try:
            winreg.DeleteValue(k, "DefaultConnectionSettings")
        except OSError:
            pass
    else:
        winreg.SetValueEx(k, "DefaultConnectionSettings", 0, winreg.REG_BINARY, blob)
    winreg.CloseKey(k)
    return old


def proxy_blob():
    proxy = PROXY.encode("ascii")
    bypass = b"<local>"
    b = struct.pack("<III", 0x46, 2, 0x03)
    b += struct.pack("<I", len(proxy)) + proxy
    b += struct.pack("<I", len(bypass)) + bypass
    return b + struct.pack("<I", 0) + b"\x00" * 32


def turn_on():
    if os.path.isfile(BACKUP):
        print("  Whole-PC mode is already ON (run the OFF file to undo it).")
        return 0
    ifaces = lan_interfaces()
    if not ifaces:
        print("  No network cable connection with an address was found.")
        print("  Plug in the Ethernet cable and try again.")
        return 1
    old_ie = ie_lan_proxy(proxy_blob())
    backup = {"dns": ifaces, "ie": binascii.hexlify(old_ie).decode("ascii") if old_ie else None}
    with open(BACKUP, "w") as f:
        json.dump(backup, f, indent=1)
    for guid in ifaces:
        set_dns(guid, MODEM_DNS)
    winhttp_proxy(True)
    run("ipconfig /flushdns")
    print("  ON: the whole computer now goes online only through FakeModem.")
    print("  * Dial in with FakeModem first. Without it there is no internet.")
    print("  * Every program gets modem speed and FakeModem's safety rules.")
    print("  * To go back to normal internet, run 'Whole PC on modem OFF.bat'.")
    return 0


def turn_off():
    if not os.path.isfile(BACKUP):
        print("  Whole-PC mode is not on. Making sure DNS is automatic again...")
        for guid, ns in lan_interfaces().items():
            if MODEM_DNS in ns:
                set_dns(guid, "")
        ie_lan_proxy(None)
        winhttp_proxy(False)
        run("ipconfig /flushdns")
        return 0
    with open(BACKUP) as f:
        backup = json.load(f)
    for guid, servers in backup.get("dns", {}).items():
        set_dns(guid, servers)
    ie = backup.get("ie")
    ie_lan_proxy(bytes.fromhex(ie) if ie else None)
    winhttp_proxy(False)
    run("ipconfig /flushdns")
    os.remove(BACKUP)
    print("  OFF: normal internet is back (straight through the network cable).")
    return 0


def main():
    if winreg is None:
        print("This only works on Windows.")
        return 1
    what = sys.argv[1].lower() if len(sys.argv) > 1 else ""
    if what == "on":
        return turn_on()
    if what == "off":
        return turn_off()
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main())
