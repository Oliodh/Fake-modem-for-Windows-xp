# FakeModem 56K: a pretend dial-up modem for Windows XP

Windows XP thinks it has a real 56k modem. You click **Dial** and it plays the
dial-up sound (dial tone, beeps, the screech), says `CONNECT 56000`, and you
browse the web at real 56k speed. Behind the scenes, FakeModem sends the
traffic through your normal Ethernet cable.

Everything runs on the XP computer itself. You don't need a second PC.

> **On Windows XP:** XP doesn't know `.md` files. Double-click this file,
> choose **"Select the program from a list"** and pick **Notepad**
> (in Swedish: *Anteckningar*).

---

## Step 0: get the two downloads (on your modern PC, once)

Right-click `get_downloads.ps1` and choose **Run with PowerShell**. It puts
these into this folder:

| File | What it is |
|---|---|
| `downloads\python-3.4.4.msi` | Python, which runs FakeModem |
| `downloads\com0com\...` | the virtual COM-port cable driver |

Then copy the **whole folder** to a USB stick.

---

## Step 1: install (on Windows XP)

1. Plug in the USB stick and copy the folder to `C:\FakeModem` (recommended).
2. Log in as an Administrator and double-click **`INSTALL.bat`**. It walks you
   through everything:
   * installs Python 3.4
   * installs the virtual cable **COM8 ↔ COM9**. Click **Continue Anyway** if XP
     says it hasn't passed Logo testing.
   * opens the **Install New Modem** wizard, where you pick:
     * ☑ *Don't detect my modem; I will select it from a list*
     * *(Standard Modem Types)* → **Standard 56000 bps Modem** → **COM8**
   * asks you to choose a dial-up password
   * creates the **FakeModem 56K** dial-up connection
   * (optional) locks down XP's network settings

---

## Step 2: surf!

1. Double-click **`Start FakeModem.bat`** on the desktop. The FakeModem
   window opens (**keep it open: that window is the modem**), and then the dial
   window.
2. Type the user name **`surfer`** and your password, then click **Dial**.
3. Open Internet Explorer and type addresses as **`http://...`**.
   For example, `http://en.wikipedia.org` or `http://frogfind.com`.

Internet Explorer is set up to use the modem automatically. For other
browsers, set the proxy (HTTP) to **`172.31.233.1` port `8080`**, and turn the
proxy on only while you're dialled in.

* **Hang up:** right-click the two-computers icon by the clock and choose **Disconnect**.
* **Unplug the modem:** close the FakeModem window (or click **Quit**).

### The FakeModem window

The window looks like the front of an old external modem:

| Light | Means |
|---|---|
| **MR** Modem ready | FakeModem is running |
| **TR** Terminal ready | Windows has the modem port open |
| **OH** Off hook | The modem is dialling or online |
| **CD** Carrier detect | Connected |
| **HS** High speed | Connected faster than 33.6k |
| **RD / SD** | Blink when data is received / sent |
| **AA** Auto answer | Always off (FakeModem never answers calls) |

Under the lights you see the modem type, line speed, how long you have been
online, the speed right now, a 60-second speed graph, and the log.

* **Hang up** ends the call from FakeModem's side.
* **Modem sound** turns the handshake sound on or off.
* **Choose your modem** picks the modem for the next call: the real ones,
  or FM-72 / FM-512 under **Experimental modems**.
* **Dial numbers...** lists the numbers that pick each modem.

If the window can't open (Python without tkinter), the old black text window is
used instead. You can also pick the text window yourself: run
`Start FakeModem.bat text`.

---

## Windows 10 and 11 (works: dialled on Windows 11, December 2026)

FakeModem also runs on modern Windows. Windows 10 and 11 still have the
"Standard 56000 bps Modem" driver and dial-up networking, so Windows really
thinks it has a modem and dials it, with the sound and everything.

**What's different:** Windows 10/11 has no virtual COM cable built in, and
64-bit Windows only loads cable drivers that are signed in a way it still
trusts. You need **one** of these first:

| Cable | Notes |
|---|---|
| **Two USB-to-serial adapters + a null-modem cable** | The sure way. Plug both adapters into the same PC and join them with the null-modem cable. Their drivers are signed, and Windows sees two real COM ports. |
| **com0com 3.0.0.0 "signed"** (x64) | Free. **With Secure Boot on, Windows 11 refuses it (Code 52)**, because its 2016 signature isn't trusted any more. It works on Windows 11 in *test-signing mode*, which needs Secure Boot turned off (see below). |
| **A paid virtual serial port program** | Any program that makes a "pair" of COM ports with a signed driver works. |

**Safest: keep Secure Boot on** and use the adapters or a paid program.
Secure Boot protects the whole computer.

**com0com with Secure Boot off (tested on Windows 11):** turn off Secure Boot
in the BIOS, run `bcdedit /set testsigning on` in an administrator command
prompt, restart (a "Test Mode" text appears in the corner), then install
com0com x64 and run the installer below. This makes your PC easier to attack
before Windows starts, and some games with anti-cheat won't run. To undo:
uninstall com0com, `bcdedit /set testsigning off`, restart, and turn Secure
Boot back on. If your disk uses BitLocker, find your recovery key *before*
touching Secure Boot.

**Install:**

1. Install **Python 3** from python.org (tick *Add python.exe to PATH*).
2. Set up your cable (above).
3. Right-click **`INSTALL on Windows 10 or 11.bat`** and choose *Run as
   administrator*. It finds Python and com0com by itself. With another
   cable, it lists your COM ports and asks which two are the cable.
4. It opens *Add Hardware*: choose *Install the hardware that I manually
   select*, then *Modems*, then *Don't detect my modem*, then
   **Standard 56000 bps Modem** on the modem's port.
5. Then it makes the **FakeModem 56K** dial-up connection and asks for a password.

**Surf:** double-click `Start FakeModem.bat`, click **Connect**, and listen.
Then double-click **`Surf over the modem (Chrome or Edge).bat`** (also on the
desktop). It opens a separate Chrome or Edge window that goes online **only**
through FakeModem, at real modem speed. Your normal browser windows keep
using your normal fast internet. That's why plain Chrome still feels fast.
For Firefox or another browser, set its proxy to **`172.31.233.1` port
`8080`** while you're dialled in. Modern browsers do https themselves, so
the HTTPS helper isn't needed there. "Whole PC on the modem" works on
Windows 11 too (tested): dial in first, then right-click `Whole PC on modem
ON.bat` and choose *Run as administrator*. Every program, this includes Windows
Update, Discord and games, then goes at modem speed. If the call drops there is
no internet until you dial again or run `Whole PC on modem OFF.bat` (also as
administrator).

If Windows hangs up right after connecting, open the connection's
*Properties, Security* tab and allow **Unencrypted password (PAP)**.

---

## Faster (or slower) connections

**Easiest:** pick the modem in the FakeModem window, under **Choose your
modem**. Then any number you dial uses that modem. FM-72 and FM-512 are in
their own box, **Experimental modems**, because they are made up. Your
choice is remembered the next time you start FakeModem. Picking a modem
during a call counts from the next call.

**Or by phone number:** with *By the number you dial* chosen, the number
picks the modem. In the **Connect FakeModem 56K** window (*Anslut* in
Swedish), change the number in the **Dial** field (*Ring upp*) from `5551234`
to one of these:

| Dial | Connection | Speed (down / up) | Sound |
|---|---|---|---|
| `144` | 14.4k modem (V.32bis) | 14 400 / 14 400 bps | long beep, then a short "da-da-shhh" (no chirps) |
| `288` | 28.8k modem (V.34) | 28 800 / 28 800 bps | chirps and the "bong", then hiss |
| `336` | 33.6k modem (V.34+) | 33 600 / 33 600 bps | same as 28.8k (same standard) |
| `5551234` or `56` | 56k modem (V.90) **(normal)** | 56 000 / 33 600 bps | the full classic screech |
| `92` | 56k modem (V.92 Quick Connect) | 56 000 / 48 000 bps | shorter, no "bong" |
| `72` | **FM-72: FakeModem's own modem** (made up!) | 72 000 / 40 000 bps | its own handshake: shimmer tone, glides, a note "duet", a bell, chugging, shimmer |
| `512` | **FM-512: FakeModem's own turbo modem** (made up!) | 512 000 / 128 000 bps | a two-tone chord, crossing glides, a fast three-note "trio", two bells, chugging that speeds up, a whoosh |
| `64` | ISDN, one channel | 64 000 / 64 000 bps | just relay clicks |
| `128` | ISDN, two channels | 128 000 / 128 000 bps | just relay clicks |

Each type plays the handshake its real standard used. ISDN was a digital
phone line, so it never made modem noise: it clicked and was online in about
a second. You can listen to them all in the `extras` folder
(`preview_14k4_V32bis.wav`, `preview_28k8_V34.wav`, `dialup_preview.wav` = 56k,
`preview_56k_V92_quick.wav`, `preview_ISDN.wav`).
FM-512 is the fastest option. Any other number uses the normal 56k modem.

**FM-72** is a modem standard that FakeModem invented. It never existed, and a
real analog phone line couldn't carry 72k. Its handshake is made up too: the
answer tone shimmers, the two modems say hello with gliding tones, swap
notes in a little duet, test the line with a ringing bell chord, then
"chug" while they train. Preview: `extras/preview_FM72_own_modem.wav`.

**FM-512** is FM-72's big made-up brother: about **50 KB/s**, as fast as early
broadband, but it still dials and sings like a modem. Preview:
`extras/preview_FM512_turbo_modem.wav`.

---

## Whole PC on the modem

Normally only Internet Explorer uses FakeModem. Other programs (another
browser, Windows Update, games and so on) go straight out through the network
cable at full speed. To make the **whole computer** go online only through
the modem:

1. Double-click **`Whole PC on modem ON.bat`** (as an Administrator).
2. From now on, **dial in with FakeModem first**. Without it there is **no
   internet at all**, like a real 1999 PC.
3. Every program gets modem speed and FakeModem's safety rules.

To go back to normal internet, double-click **`Whole PC on modem OFF.bat`**.
It puts your old settings back (they're saved in `wholepc_backup.txt`).

How it works: the network cable's DNS server is set to the modem
(`172.31.233.1`). FakeModem answers name lookups with stand-in addresses
(`172.31.x.x`) that only exist on the dial-up line, so Windows has to send
the traffic through the modem. FakeModem itself still reaches the internet
over the cable.

Good to know:
* The safety rules now cover every program, so only web ports are allowed
  (80, 443, 8080, 8443). Games or chat programs that use other ports are
  blocked. To allow them: `fakemodem.ini` → `[safety]` → `allow_tcp_ports = all`.
* Programs that connect to a raw IP address (no name) can still go around
  the modem. That's rare.
* If a site doesn't open right after dialling in, wait a moment and try again.

---

## The HTTPS helper (modern websites)

Internet Explorer on XP is too old for today's secure **https://** websites.
On its own, it shows *"unsafe"* warnings or blank pages on almost every
site. FakeModem fixes that:

* You type **`http://`** + the website in IE, for example `http://en.wikipedia.org`.
* FakeModem opens the real **https://** site itself, using modern
  encryption (TLS 1.2) and an up-to-date list of trusted certificates
  (`fakemodem\cacert.pem`, from Mozilla).
* **Certificates are checked.** A site with a fake, expired or
  self-signed certificate is **not opened**. You get a grey
  *"Unsafe website"* page instead.
* Links on the page are changed from `https://` to `http://`, so the next
  click works too.
* The unencrypted part (IE ↔ FakeModem) never leaves the XP computer.
  It only runs over the virtual modem cable.

Good to know:

* Don't type `https://` in IE, because that skips the helper. Use `http://`.
* Very modern sites (YouTube, Google Maps and so on) may still look broken
  or empty. That's because IE can't run their scripts, not because of the
  modem. Simple sites work best. Some tips:
  * `http://frogfind.com`: a search engine that makes pages simple
  * `http://68k.news`: simple news
  * `http://theoldnet.com`: the web as it looked in the 1990s and 2000s
  * `http://en.wikipedia.org`
* To turn the helper off: `fakemodem.ini` → `[network]` → `https_helper = no`

---

## Safety: what protects your house

Windows XP hasn't had security updates since 2014, so FakeModem keeps it
on a short leash:

* **Nothing on the internet can connect *in* to XP** through the modem.
  FakeModem only carries connections that XP starts itself.
* XP **can't reach your home network** through the modem (the router page,
  other computers, phones, cameras...).
* Only web ports (80, 443, 8080, 8443) are allowed. The ports old Windows
  worms used (135, 137–139, 445, UPnP) are **always** blocked.
* DNS goes to **Quad9** (9.9.9.9), which blocks known malware and phishing sites.
  You can block more sites in `blocklist.txt`.
* The HTTPS helper **refuses websites with bad certificates**.
* The dial-up needs a password. **5 wrong tries locks it for 15 minutes.**
* File and printer sharing is switched off on the dial-up connection.
* The optional lock-down in `INSTALL.bat` turns on the Windows Firewall
  with no exceptions and turns off NetBIOS, Remote Desktop and UPnP.
* Every allowed and blocked connection is written to `fakemodem.log`.

Blocked pages show a grey **"FakeModem stopped this page"** message.

> **Important:** FakeModem needs the Ethernet cable, so XP is still
> plugged into your home network through it. The firewall lock-down in
> `INSTALL.bat` is what protects that side. Your router's normal NAT already
> stops the internet from reaching XP directly. **Don't** put XP in your
> router's "DMZ", and **don't** forward ports to it. Use XP for fun browsing,
> not for banking or passwords you care about.

---

## The sound

The sound is made from the real signals a V.90 modem sends: the dial tone
(350 + 440 Hz), the touch-tone digits of the number you dial, the ring, the
2100 Hz answer tone, the V.8 chirps, the line-probe "bong", and the
training hiss. It stops at `CONNECT`, like a real modem.

* **Volume:** `fakemodem.ini` → `[sound]` → `volume`, or the modem's speaker
  volume slider in the dial-up connection's *Properties → Configure*.
* **Your own sound:** `[sound]` → `sound_file = C:\path\to\yours.wav`
* **Silence:** untick *Enable modem speaker*, or `[sound]` → `enabled = no`

`extras\dialup_preview.wav` is a preview of the built-in sound.

---

## If something goes wrong

| Problem | Fix |
|---|---|
| **Error 692** (something wrong with the modem) | 1. Start FakeModem first, then dial.<br>2. In Device Manager (*Enhetshanteraren*) check that **COM8 and COM9** exist under *com0com*. If they don't, see "Virtual cable missing" below. |
| **Error 633** / "modem in use" | Start FakeModem first, then dial. |
| **Error 691** (access denied) | Wrong user name or password. Check `fakemodem.ini` → `[login]`. |
| **Error 718 / 734 / 919** | Connection → *Properties → Security → Advanced → Settings* → tick **Unencrypted password (PAP)**. |
| You dial but pages don't load | Check the browser proxy (`172.31.233.1` port `8080`) and look in the FakeModem window's log for `BLOCK` lines. |
| "Unsafe" warnings in IE | Type `http://` instead of `https://` (see the HTTPS helper section). |
| No internet at all, even without FakeModem | "Whole PC on modem" mode is on: run `Whole PC on modem OFF.bat`. |
| The FakeModem window doesn't appear, or closes right away | Open `fakemodem.log` in this folder and read the last lines. Or run `Start FakeModem.bat text` from a command prompt to see the error. |
| COM8/COM9 already used | Edit `MODEMPORT`/`FAKEPORT` at the top of `INSTALL.bat` and `port` in `fakemodem.ini`, then run it again. |

### Virtual cable missing (only COM1 and COM2 in Device Manager)

1. Run `downloads\com0com\setup.exe`: click **Next** and **Install**, and click
   **Continue Anyway** on any warnings.
2. *Start → All Programs → com0com → **Setup***.
3. Rename **CNCA0** to **`COM8`** and **CNCB0** to **`COM9`**. Tick
   *use Ports class* if it's there. Click **Apply**.
4. *Control Panel → Phone and Modem Options (Telefon och modem) → Modems*:
   remove *Standard 56000 bps Modem*, then add it again on **COM8**.

### Making the dial-up connection by hand

*Control Panel → Network Connections → Create a new connection → Connect to
the Internet → Set up my connection manually → dial-up modem*, with any
name and number. Then *Properties → Networking → TCP/IP → Advanced* →
**untick** *Use default gateway on remote network*.

---

`UNINSTALL.bat` removes the connection and the virtual cable.
