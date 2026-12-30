"""Windows side of the FakeModem install (run by INSTALL.bat on XP and by
"INSTALL on Windows 10 or 11.bat" on modern Windows).

  1. asks for the dial-up user name/password and saves them in fakemodem.ini
  2. creates the "FakeModem 56K" Dial-Up Networking connection
  3. sets Internet Explorer to use FakeModem's proxy on that connection
  4. puts "Start FakeModem" and "Dial FakeModem" on the desktop

Usage:  python setup\\xp_setup.py install COM8
        python setup\\xp_setup.py uninstall
        python setup\\xp_setup.py setport COM9     (FakeModem's end of the cable)
"""

import os
import re
import struct
import sys
import uuid

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INI = os.path.join(HERE, "fakemodem.ini")
ENTRY = "FakeModem 56K"
PROXY = "172.31.233.1:8080"
PY = sys.executable


def is_xp():
    return sys.getwindowsversion()[0] < 6


def pbk_path():
    allusers = os.environ.get("ALLUSERSPROFILE", r"C:\Documents and Settings\All Users")
    if is_xp():
        d = os.path.join(allusers, "Application Data", "Microsoft", "Network", "Connections", "Pbk")
    else:   # Vista ... Windows 11: C:\ProgramData\Microsoft\Network\Connections\Pbk
        d = os.path.join(allusers, "Microsoft", "Network", "Connections", "Pbk")
    if not os.path.isdir(d):
        os.makedirs(d)
    return os.path.join(d, "rasphone.pbk")


def remove_entry(text):
    """Drop our [FakeModem 56K] section from a phonebook."""
    out, skip = [], False
    for line in text.splitlines():
        if line.startswith("["):
            skip = line.strip() == "[%s]" % ENTRY
        if not skip:
            out.append(line)
    return "\r\n".join(out).strip() + "\r\n" if out else ""


ENTRY_TEXT = r"""[{name}]
Encoding=1
Type=1
AutoLogon=0
UseRasCredentials=1
DialParamsUID=1975
Guid={guid}
BaseProtocol=1
VpnStrategy=0
ExcludedProtocols=0
LcpExtensions=1
DataEncryption=0
SwCompression=0
NegotiateMultilinkAlways=0
SkipNwcWarning=0
SkipDownLevelDialog=0
SkipDoubleDialDialog=0
DialMode=1
DialPercent=75
DialSeconds=120
HangUpPercent=10
HangUpSeconds=120
OverridePref=15
RedialAttempts=3
RedialSeconds=60
IdleDisconnectSeconds=0
RedialOnLinkFailure=0
CallbackMode=0
CustomDialDll=
CustomDialFunc=
CustomRasDialDll=
AuthenticateServer=0
ShareMsFilePrint=0
BindMsNetClient=0
SharedPhoneNumbers=0
GlobalDeviceSettings=0
PrerequisiteEntry=
PrerequisitePbk=
PreferredPort={port}
PreferredDevice=Standard 56000 bps Modem
PreviewUserPw=1
PreviewDomain=0
PreviewPhoneNumber=0
ShowDialingProgress=1
ShowMonitorIconInTaskBar=1
CustomAuthKey=0
TypicalAuth=1
IpPrioritizeRemote=0
IpHeaderCompression=0
IpAddress=0.0.0.0
IpDnsAddress=0.0.0.0
IpDns2Address=0.0.0.0
IpWinsAddress=0.0.0.0
IpWins2Address=0.0.0.0
IpAssign=1
IpNameAssign=1
IpFrameSize=1006
IpDnsFlags=0
IpNBTFlags=0
TcpWindowSize=0
UseFlags=0
IpSecFlags=0
IpDnsSuffix=

NETCOMPONENTS=
ms_server=0
ms_msclient=0

MEDIA=serial
Port={port}
Device=Standard 56000 bps Modem
ConnectBPS=115200

DEVICE=modem
PhoneNumber=5551234
AreaCode=
CountryCode=1
CountryID=1
UseDialingRules=0
Comment=
LastSelectedPhone=0
PromoteAlternates=0
TryNextAlternateOnFail=1
HwFlowControl=1
Protocol=1
Compression=0
Speaker=1
MdmProtocol=0
"""


MODEM_CLASS = r"SYSTEM\CurrentControlSet\Control\Class\{4D36E96D-E325-11CE-BFC1-08002BE10318}"


def modem_name(port):
    """The name Windows gave the modem on `port`. It depends on the Windows
    language: "Standard 56000 bps Modem" in English, "Standardmodem, 56000"
    in Swedish. The dial-up connection must use exactly that name."""
    try:
        import winreg
        cls = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, MODEM_CLASS)
    except (ImportError, OSError):
        return "Standard 56000 bps Modem"
    i = 0
    while True:
        try:
            sub = winreg.EnumKey(cls, i)
        except OSError:
            break
        i += 1
        try:
            k = winreg.OpenKey(cls, sub)
            attached = winreg.QueryValueEx(k, "AttachedTo")[0]
            if attached.upper() == port.upper():
                for value in ("FriendlyName", "DriverDesc"):
                    try:
                        return winreg.QueryValueEx(k, value)[0]
                    except OSError:
                        pass
        except OSError:
            pass
    return "Standard 56000 bps Modem"


def make_connection(port):
    path = pbk_path()
    old = ""
    if os.path.isfile(path):
        with open(path, "r") as f:
            old = f.read()
    text = remove_entry(old)
    entry = ENTRY_TEXT.format(name=ENTRY, port=port, guid=uuid.uuid4().hex.upper())
    name = modem_name(port)
    entry = entry.replace("=Standard 56000 bps Modem\n", "=%s\n" % name)
    with open(path, "w") as f:
        f.write((text + "\n" if text.strip() else "") + entry.replace("\r\n", "\n"))
    print("  Dial-up connection '%s' created (%s on %s, number 555-1234)." % (ENTRY, name, port))
    print("  Note: it does NOT take over your normal internet route (on purpose).")


def set_ie_proxy(on):
    try:
        import winreg
    except ImportError:
        return
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings\Connections"
    try:
        k = winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path)
        if on:
            proxy = PROXY.encode("ascii")
            bypass = b"<local>"
            blob = struct.pack("<III", 0x46, 1, 0x03)
            blob += struct.pack("<I", len(proxy)) + proxy
            blob += struct.pack("<I", len(bypass)) + bypass
            blob += struct.pack("<I", 0) + b"\x00" * 32
            winreg.SetValueEx(k, ENTRY, 0, winreg.REG_BINARY, blob)
            print("  Internet Explorer will use the FakeModem proxy (%s) on this connection." % PROXY)
        else:
            try:
                winreg.DeleteValue(k, ENTRY)
            except OSError:
                pass
        winreg.CloseKey(k)
    except OSError as e:
        print("  Could not set the IE proxy automatically (%s) - see READ ME FIRST.txt." % e)


def ask_login():
    with open(INI, "r") as f:
        ini = f.read()
    cur = re.search(r"(?m)^password[ \t]*=[ \t]*(.*)$", ini)
    if cur and cur.group(1).strip():
        print("  A password is already set in fakemodem.ini (keeping it).")
        user = re.search(r"(?m)^username[ \t]*=[ \t]*(.*)$", ini).group(1).strip()
        return user, None
    print()
    print("  Pick the password your dial-up connection will log in with.")
    print("  (Only this computer uses it. At least 6 characters, no spaces.)")
    while True:
        pw = input("  Password: ").strip()
        if len(pw) < 6 or " " in pw:
            print("  At least 6 characters and no spaces, please.")
            continue
        if pw.lower() in ("changeme", "password", "surfer", "123456"):
            print("  That one is too easy to guess - try another.")
            continue
        if input("  Type it again: ").strip() != pw:
            print("  Those didn't match, try again.")
            continue
        break
    ini = re.sub(r"(?m)^password[ \t]*=.*$", "password = " + pw.replace("\\", "\\\\"), ini, count=1)
    with open(INI, "w") as f:
        f.write(ini)
    user = re.search(r"(?m)^username[ \t]*=[ \t]*(.*)$", ini).group(1).strip()
    print("  Saved. User name: %s" % user)
    return user, pw


def desktop_shortcuts():
    desk = os.path.join(os.environ.get("USERPROFILE", "C:\\"), "Desktop")
    if not os.path.isdir(desk):
        return
    start = os.path.join(desk, "Start FakeModem.bat")
    with open(start, "w") as f:
        f.write('@echo off\ncd /d "%s"\ncall "Start FakeModem.bat"\n' % HERE)
    print("  Desktop: 'Start FakeModem.bat'")
    if not is_xp():
        surf = os.path.join(desk, "Surf over the modem.bat")
        with open(surf, "w") as f:
            f.write('@echo off\ncall "%s"\n' % os.path.join(HERE, "Surf over the modem (Chrome or Edge).bat"))
        print("  Desktop: 'Surf over the modem.bat' (Chrome/Edge window that uses the modem)")


def uninstall():
    path = pbk_path()
    if os.path.isfile(path):
        with open(path, "r") as f:
            text = f.read()
        with open(path, "w") as f:
            f.write(remove_entry(text).replace("\r\n", "\n"))
        print("  Removed the '%s' connection." % ENTRY)
    set_ie_proxy(False)
    desk = os.path.join(os.environ.get("USERPROFILE", "C:\\"), "Desktop", "Start FakeModem.bat")
    if os.path.isfile(desk):
        os.remove(desk)
    surf = os.path.join(os.environ.get("USERPROFILE", "C:\\"), "Desktop", "Surf over the modem.bat")
    if os.path.isfile(surf):
        os.remove(surf)


def set_port(port):
    """Write FakeModem's end of the cable into fakemodem.ini."""
    port = port.strip().upper()
    if not re.match(r"^COM[0-9]{1,3}$", port):
        print("  '%s' is not a COM port name (like COM9)." % port)
        return 1
    with open(INI, "r") as f:
        ini = f.read()
    ini = re.sub(r"(?m)^port[ \t]*=.*$", "port = " + port, ini, count=1)
    with open(INI, "w") as f:
        f.write(ini)
    print("  fakemodem.ini: FakeModem listens on %s." % port)
    return 0


def main():
    if len(sys.argv) >= 2 and sys.argv[1] == "uninstall":
        uninstall()
        return
    if len(sys.argv) >= 3 and sys.argv[1] == "setport":
        sys.exit(set_port(sys.argv[2]))
    port = sys.argv[2] if len(sys.argv) >= 3 else "COM8"
    user, pw = ask_login()
    make_connection(port)
    set_ie_proxy(True)
    desktop_shortcuts()
    print()
    print("  When Windows asks you to log in to '%s', use:" % ENTRY)
    print("      User name: %s" % user)
    print("      Password : %s" % (pw if pw else "(the one in fakemodem.ini)"))
    print("  and tick 'Save this user name and password'.")


if __name__ == "__main__":
    main()
