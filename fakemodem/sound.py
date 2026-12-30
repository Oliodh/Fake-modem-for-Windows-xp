"""The dial-up modem sound.

The sound is not a recording: it is generated from the actual signals a
V.90 56k modem puts on a phone line, in the same order, at the phone
network's 8000 samples/second:

  1. off-hook click and dial tone          350 + 440 Hz
  2. the touch-tone (DTMF) digits of the number you dialled
  3. ringback from the exchange            440 + 480 Hz   (or busy: 480 + 620 Hz)
  4. the answering modem's ANSam tone      2100 Hz, 15 Hz AM, phase flips every 450 ms
  5. V.8 negotiation: CM / JM              V.21 FSK chirps (980/1180 Hz and 1650/1850 Hz)
  6. V.34 INFO0 + tones A/B                DPSK on 1200 Hz and 2400 Hz  ("dee-dah")
  7. line probing L1 / L2                  multitone 150 Hz ... 3750 Hz  (the "bong")
  8. V.90 digital impairment learning      the warbly "brrrr-dididi"
  9. equaliser / echo-canceller training   the long "SHHHHHHHHH"

The modem goes quiet when it says CONNECT, like ATM1 on a real one.

Other connection types sound like the real thing too:
  V.32bis (14.4k)  plain 2100 Hz answer tone (no V.8 chirps), then the V.32
                   AA tone (1800 Hz), AC (600 + 3000 Hz) and a short hiss
  V.34 (28.8k/33.6k)  like V.90 but without step 8 (no digital learning)
  V.92             "Quick Connect": shorter tones, no line-probe bong
  ISDN             digital: just a relay click, no modem noise at all
  FM-72            FakeModem's own made-up modem (see build_answer_fm72)
  FM-512           its big made-up brother (see build_answer_fm512)

Want a different sound?  Set `sound_file = C:\\path\\to\\your.wav` in
fakemodem.ini and that file is played instead.
"""

import array
import logging
import math
import os
import random
import subprocess
import sys
import tempfile
import threading
import wave

log = logging.getLogger("fakemodem.sound")

RATE = 8000
TWO_PI = 2.0 * math.pi

DTMF = {
    "1": (697, 1209), "2": (697, 1336), "3": (697, 1477), "A": (697, 1633),
    "4": (770, 1209), "5": (770, 1336), "6": (770, 1477), "B": (770, 1633),
    "7": (852, 1209), "8": (852, 1336), "9": (852, 1477), "C": (852, 1633),
    "*": (941, 1209), "0": (941, 1336), "#": (941, 1477), "D": (941, 1633),
}


# ---------------------------------------------------------------- helpers
def _n(seconds):
    return int(seconds * RATE)


def silence(seconds):
    return [0.0] * _n(seconds)


def tones(freqs, seconds, amp=0.3, fade=0.004):
    n = _n(seconds)
    steps = [TWO_PI * f / RATE for f in freqs]
    out = [0.0] * n
    for k in range(n):
        v = 0.0
        for s in steps:
            v += math.sin(s * k)
        out[k] = v * amp
    return _fade(out, fade)


def _fade(buf, seconds):
    m = min(_n(seconds), len(buf) // 2)
    for k in range(m):
        g = float(k) / m
        buf[k] *= g
        buf[-1 - k] *= g
    return buf


def mix(*bufs):
    n = max(len(b) for b in bufs)
    out = [0.0] * n
    for b in bufs:
        for k, v in enumerate(b):
            out[k] += v
    return out


def click(amp=0.6):
    rnd = random.Random(7)
    out = [0.0] * _n(0.03)
    for k in range(len(out)):
        out[k] = rnd.uniform(-amp, amp) * math.exp(-k / 25.0)
    return out


def line_noise(seconds, amp=0.01, seed=1):
    rnd = random.Random(seed)
    return [rnd.uniform(-amp, amp) for _ in range(_n(seconds))]


def fsk(f_mark, f_space, baud, seconds, amp, seed):
    """Continuous-phase FSK, like the V.21 channel V.8 uses."""
    rnd = random.Random(seed)
    n = _n(seconds)
    spb = RATE / float(baud)
    out = [0.0] * n
    phase = 0.0
    bit_end = 0.0
    f = f_mark
    # V.8 CM/JM: 10 ones (preamble) then sync and octets -> mostly random.
    count = 0
    for k in range(n):
        if k >= bit_end:
            bit_end += spb
            count += 1
            f = f_mark if (count <= 10 or rnd.random() < 0.55) else f_space
        phase += TWO_PI * f / RATE
        out[k] = math.sin(phase) * amp
    return _fade(out, 0.005)


def dpsk(carrier, baud, seconds, amp, seed):
    """Differential PSK bursts (V.34 INFO sequences)."""
    rnd = random.Random(seed)
    n = _n(seconds)
    spb = RATE / float(baud)
    w = TWO_PI * carrier / RATE
    out = [0.0] * n
    ph = 0.0
    nxt = spb
    for k in range(n):
        if k >= nxt:
            nxt += spb
            if rnd.random() < 0.5:
                ph += math.pi
        out[k] = math.sin(w * k + ph) * amp
    return _fade(out, 0.005)


def ansam(seconds, amp=0.45):
    """ITU-T V.25/V.8 answer tone: 2100 Hz, 15 Hz AM, phase reversals."""
    n = _n(seconds)
    w = TWO_PI * 2100.0 / RATE
    am = TWO_PI * 15.0 / RATE
    rev = _n(0.45)
    out = [0.0] * n
    for k in range(n):
        ph = math.pi if (k // rev) % 2 else 0.0
        out[k] = math.sin(w * k + ph) * amp * (1.0 + 0.2 * math.sin(am * k)) / 1.2
    return _fade(out, 0.01)


def line_probe(seconds, amp=0.5, seed=3):
    """V.34 L1/L2: 25 tones 150 Hz apart, 150..3750 Hz (some left out)."""
    rnd = random.Random(seed)
    freqs = [150 * i for i in range(1, 26) if i not in (6, 8, 15)]
    phases = [rnd.choice((0.0, math.pi)) for _ in freqs]
    steps = [TWO_PI * f / RATE for f in freqs]
    n = _n(seconds)
    out = [0.0] * n
    norm = amp / math.sqrt(len(freqs)) / 1.6
    for k in range(n):
        v = 0.0
        for s, p in zip(steps, phases):
            v += math.sin(s * k + p)
        out[k] = v * norm
    return _fade(out, 0.004)


def shaped_noise(seconds, amp, seed, lo=0.25, hi=0.8, wobble=0.0):
    """Scrambled modem data sounds like band-limited noise."""
    rnd = random.Random(seed)
    n = _n(seconds)
    out = [0.0] * n
    lp1 = lp2 = slow = 0.0
    for k in range(n):
        x = rnd.uniform(-1.0, 1.0)
        lp1 += hi * (x - lp1)
        lp2 += hi * (lp1 - lp2)
        slow += lo * (lp2 - slow)
        v = (lp2 - slow) * 2.2
        if wobble:
            v *= 0.75 + 0.25 * math.sin(TWO_PI * wobble * k / RATE)
        out[k] = v * amp
    return _fade(out, 0.01)


def dil(seconds, amp=0.4, seed=5):
    """V.90 digital impairment learning: fast-stepping PCM tones."""
    rnd = random.Random(seed)
    out = []
    ph = 0.0
    while len(out) < _n(seconds):
        f = rnd.choice((300, 600, 900, 1500, 2100, 2700, 3300, 3600))
        seg = _n(rnd.choice((0.012, 0.02, 0.03)))
        w = TWO_PI * f / RATE
        a = amp * rnd.uniform(0.4, 1.0)
        for _ in range(seg):
            ph += w
            out.append(math.sin(ph) * a + rnd.uniform(-0.05, 0.05))
    return out[:_n(seconds)]


# ------------------------------------------------------------ the call
def build_answer_part():
    """Everything after the far end picks up (same for every call)."""
    p = []
    p += silence(0.25)
    p += ansam(1.1)
    # Caller's CM (V.21 low channel) overlapping the end of ANSam.
    p += mix(ansam(0.75), fsk(1180, 980, 300, 0.75, 0.35, 11))
    # Answerer's JM (V.21 high channel) while CM continues.
    p += mix(fsk(1650, 1850, 300, 0.6, 0.35, 12), fsk(1180, 980, 300, 0.6, 0.3, 13))
    p += silence(0.08)                                   # CJ, then quiet
    # V.34 phase 2: INFO0 exchange, tones A and B ("dee-dah, dee-dah").
    p += dpsk(1200, 600, 0.12, 0.4, 21)
    p += dpsk(2400, 600, 0.12, 0.4, 22)
    p += tones([1200], 0.18, 0.4) + tones([2400], 0.18, 0.4)
    p += mix(tones([1200], 0.12, 0.3), tones([2400], 0.12, 0.3))
    p += silence(0.04)
    # Line probing: the "bong" (L1 loud, then L2).
    p += line_probe(0.16, 0.8) + line_probe(0.55, 0.55, 4)
    p += tones([2400], 0.12, 0.35) + silence(0.05)
    p += dpsk(1200, 600, 0.1, 0.4, 23) + dpsk(2400, 600, 0.1, 0.4, 24)
    # V.90: digital impairment learning, then the long hiss.
    p += dil(1.3)
    p += silence(0.06)
    p += shaped_noise(0.9, 0.55, 31, lo=0.3, hi=0.9, wobble=7)
    p += shaped_noise(1.6, 0.6, 32, lo=0.15, hi=0.7)
    p += silence(0.05)
    p += shaped_noise(1.4, 0.5, 33, lo=0.2, hi=0.85, wobble=3)
    return p


def ans_plain(seconds, amp=0.45):
    """V.25 answer tone as old modems sent it: 2100 Hz, phase flips, no AM."""
    n = _n(seconds)
    w = TWO_PI * 2100.0 / RATE
    rev = _n(0.45)
    out = [0.0] * n
    for k in range(n):
        ph = math.pi if (k // rev) % 2 else 0.0
        out[k] = math.sin(w * k + ph) * amp
    return _fade(out, 0.01)


def build_answer_v32bis():
    """14.4k: no V.8; ANS, then V.32 AA / AC / CA and echo-canceller training."""
    p = []
    p += silence(0.25)
    p += ans_plain(2.6)
    p += silence(0.08)
    p += tones([1800], 0.6, 0.4)                          # AA from the caller
    p += tones([600, 3000], 0.35, 0.3)                    # AC from the answerer
    p += tones([1800], 0.15, 0.4) + tones([600, 3000], 0.12, 0.3)   # CC / CA
    p += silence(0.05)
    p += shaped_noise(1.1, 0.5, 41, lo=0.25, hi=0.85)     # TRN: "shhhh"
    p += tones([1800], 0.1, 0.35)
    p += shaped_noise(0.9, 0.5, 42, lo=0.2, hi=0.8)
    return p


def _v8_and_probe(probe=True):
    p = []
    p += silence(0.25)
    p += ansam(1.1)
    p += mix(ansam(0.75), fsk(1180, 980, 300, 0.75, 0.35, 11))
    p += mix(fsk(1650, 1850, 300, 0.6, 0.35, 12), fsk(1180, 980, 300, 0.6, 0.3, 13))
    p += silence(0.08)
    p += dpsk(1200, 600, 0.12, 0.4, 21)
    p += dpsk(2400, 600, 0.12, 0.4, 22)
    p += tones([1200], 0.18, 0.4) + tones([2400], 0.18, 0.4)
    p += mix(tones([1200], 0.12, 0.3), tones([2400], 0.12, 0.3))
    p += silence(0.04)
    if probe:
        p += line_probe(0.16, 0.8) + line_probe(0.55, 0.55, 4)
        p += tones([2400], 0.12, 0.35) + silence(0.05)
        p += dpsk(1200, 600, 0.1, 0.4, 23) + dpsk(2400, 600, 0.1, 0.4, 24)
    return p


def build_answer_v34():
    """28.8k / 33.6k: V.8, line probe, then training (no V.90 DIL)."""
    p = _v8_and_probe()
    p += silence(0.06)
    p += shaped_noise(1.2, 0.55, 51, lo=0.3, hi=0.9, wobble=5)
    p += shaped_noise(1.5, 0.6, 52, lo=0.15, hi=0.7)
    return p


def build_answer_v92():
    """V.92 Quick Connect: short ANSam, V.8, no line probe, short DIL/training."""
    p = []
    p += silence(0.2)
    p += ansam(0.6)
    p += mix(ansam(0.4), fsk(1180, 980, 300, 0.4, 0.35, 61))
    p += mix(fsk(1650, 1850, 300, 0.4, 0.35, 62), fsk(1180, 980, 300, 0.4, 0.3, 63))
    p += silence(0.06)
    p += dpsk(1200, 600, 0.1, 0.4, 64) + dpsk(2400, 600, 0.1, 0.4, 65)
    p += dil(0.6, seed=66)
    p += silence(0.05)
    p += shaped_noise(1.2, 0.55, 67, lo=0.2, hi=0.85, wobble=4)
    return p


def build_isdn():
    """ISDN is digital: the terminal adapter's relay clicks, then silence."""
    return silence(0.3) + click(0.5) + silence(0.6) + click(0.35) + silence(0.4)


def sweep(f0, f1, seconds, amp=0.35):
    """A tone gliding from f0 to f1 Hz."""
    n = _n(seconds)
    out = [0.0] * n
    ph = 0.0
    for k in range(n):
        f = f0 + (f1 - f0) * k / float(n)
        ph += TWO_PI * f / RATE
        out[k] = math.sin(ph) * amp
    return _fade(out, 0.01)


def bell(freqs, seconds, amp=0.5, decay=3.0):
    """Struck harmonics that ring out, like a small bell."""
    n = _n(seconds)
    steps = [TWO_PI * f / RATE for f in freqs]
    out = [0.0] * n
    norm = amp / len(freqs) * 1.6
    for k in range(n):
        env = math.exp(-decay * k / float(RATE))
        v = 0.0
        for i, s in enumerate(steps):
            v += math.sin(s * k) / (1.0 + 0.3 * i)
        out[k] = v * norm * env
    return _fade(out, 0.004)


def build_answer_fm72():
    """FM-72: FakeModem's own analog modem. Not a real standard!

      1. "ANSfm"   answer tone 1950 Hz with a slow 4 Hz shimmer
      2. "Hello"   the caller glides up 400->3400 Hz, the answerer glides down
      3. "Duet"    the two modems swap notes (1100/1700 Hz): who can do what
      4. "Bell"    a struck chord of 500..3500 Hz that rings out: line test
      5. "Chug"    rhythmic noise pulses while the equalisers train
      6. "Shimmer" the final hiss, sweeping softly, then silence = CONNECT
    """
    p = []
    p += silence(0.25)
    n = _n(1.0)
    w = TWO_PI * 1950.0 / RATE
    p += _fade([math.sin(w * k) * 0.42 * (0.8 + 0.2 * math.sin(TWO_PI * 4.0 * k / RATE))
                for k in range(n)], 0.01)
    p += silence(0.06)
    p += sweep(400, 3400, 0.55, 0.35) + silence(0.04) + sweep(3400, 400, 0.55, 0.35)
    p += silence(0.06)
    rnd = random.Random(72)
    for i in range(10):
        p += tones([1100 if i % 2 == 0 else 1700, rnd.choice((600, 2300))], 0.075, 0.25)
        p += silence(0.02)
    p += silence(0.05)
    p += bell([500 * i for i in range(1, 8)], 0.9, 0.7)
    for i in range(9):
        p += shaped_noise(0.08, 0.5, 700 + i, lo=0.3, hi=0.9) + silence(0.045)
    p += mix(shaped_noise(1.8, 0.5, 790, lo=0.2, hi=0.8, wobble=1.5),
             sweep(900, 2600, 1.8, 0.06))
    return p


def build_answer_fm512():
    """FM-512: FakeModem's made-up 512k "turbo" analog modem. Not real!

      1. "ANSfm2"  two shimmering answer tones (1950 + 2450 Hz), a chord
      2. "Hello"   two glides at once, up and down, crossing in the middle
      3. "Trio"    a fast three-note duet (900/1400/2000 Hz), twice as quick
      4. "Bells"   two bell chords: low (400..2800) then high (600..3600)
      5. "Turbo"   chugging that speeds up, then a rising "whoosh"
      6. "Hiss"    bright, dense hiss: lots of data being packed in
    """
    p = []
    p += silence(0.25)
    n = _n(0.9)
    w1, w2 = TWO_PI * 1950.0 / RATE, TWO_PI * 2450.0 / RATE
    p += _fade([(math.sin(w1 * k) + math.sin(w2 * k)) * 0.22 *
                (0.8 + 0.2 * math.sin(TWO_PI * 6.0 * k / RATE)) for k in range(n)], 0.01)
    p += silence(0.05)
    p += mix(sweep(400, 3400, 0.6, 0.25), sweep(3400, 400, 0.6, 0.25))
    p += silence(0.05)
    notes = (900, 1400, 2000)
    for i in range(18):
        p += tones([notes[i % 3]], 0.04, 0.3) + silence(0.012)
    p += silence(0.05)
    p += bell([400 * i for i in range(1, 8)], 0.55, 0.65)
    p += bell([600 * i for i in range(1, 7)], 0.7, 0.6, decay=4.0)
    gap = 0.06
    for i in range(12):
        p += shaped_noise(0.06, 0.5, 900 + i, lo=0.35, hi=0.95) + silence(gap)
        gap = max(0.012, gap * 0.8)
    p += mix(shaped_noise(0.7, 0.45, 950, lo=0.3, hi=0.95), sweep(300, 3500, 0.7, 0.12))
    p += shaped_noise(1.6, 0.55, 951, lo=0.4, hi=0.97, wobble=2.5)
    return p


ANSWER_BUILDERS = [
    ("v90", build_answer_part),
    ("v34", build_answer_v34),
    ("v32bis", build_answer_v32bis),
    ("v92", build_answer_v92),
    ("fm72", build_answer_fm72),
    ("fm512", build_answer_fm512),
]


def build_dialing_part(digits):
    p = []
    p += click() + silence(0.08)
    p += mix(tones([350, 440], 1.3, 0.22), line_noise(1.3))
    p += silence(0.12)
    for d in digits[:20]:
        if d in DTMF:
            p += tones(DTMF[d], 0.09, 0.3) + silence(0.075)
    p += line_noise(1.4)
    return p


def build_ringback():
    return mix(tones([440, 480], 1.8, 0.2, fade=0.02), line_noise(1.8)) + line_noise(0.35)


def build_busy():
    p = []
    for _ in range(5):
        p += tones([480, 620], 0.5, 0.22) + line_noise(0.5)
    return p


def to_wav(samples, path, gain):
    pcm = array.array("h", [int(max(-1.0, min(1.0, s * gain)) * 32000) for s in samples])
    if sys.byteorder == "big":
        pcm.byteswap()
    w = wave.open(path, "wb")
    try:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm.tobytes())
    finally:
        w.close()


def wav_seconds(path):
    w = wave.open(path, "rb")
    try:
        return w.getnframes() / float(w.getframerate())
    finally:
        w.close()


# -------------------------------------------------------------- player
class SoundPlayer(object):
    def __init__(self, cfg):
        self.cfg = cfg
        self.proc = None
        self._answers = {}
        self._ring = None
        self._busy = None
        self._built = threading.Event()
        self.tmp = os.path.join(tempfile.gettempdir(), "fakemodem_call.wav")
        # Pre-build the long, fixed part in the background (slow PCs!).
        t = threading.Thread(target=self._prebuild, name="sound-prebuild")
        t.daemon = True
        t.start()
        self._ready = t

    def _prebuild(self):
        self._ring = build_ringback()
        self._busy = build_busy()
        for kind, build in ANSWER_BUILDERS:
            self._answers[kind] = build()
            if kind == "v90":
                self._built.set()            # the normal call is ready first
        self._built.set()

    def _answer_for(self, kind):
        self._built.wait()
        ans = self._answers.get(kind)
        if ans is None:                      # still being built: make it now
            ans = dict(ANSWER_BUILDERS).get(kind, build_answer_part)()
        return ans

    def play_call(self, digits, busy, level, kind="v90"):
        """Start the sound; returns its length in seconds (0 = no sound).

        kind: v90 (56k), v92, v34 (28.8k/33.6k), v32bis (14.4k) or isdn.
        """
        if not self.cfg.sound or self.cfg.sound_volume <= 0:
            return 0
        try:
            custom = self.cfg.sound_file
            if custom and not busy and kind == "v90":
                if not os.path.isfile(custom):
                    log.warning("sound_file %s not found; using the built-in sound", custom)
                else:
                    self._play(custom)
                    return wav_seconds(custom)
            if kind == "isdn" and not busy:
                samples = build_isdn()
            else:
                self._built.wait()
                samples = build_dialing_part(digits)
                if busy:
                    samples += self._busy
                else:
                    samples += self._ring + self._answer_for(kind)
            gain = (0.25, 0.5, 0.75, 1.0)[max(0, min(3, level))] * self.cfg.sound_volume / 100.0
            to_wav(samples, self.tmp, gain)
            self._play(self.tmp)
            return len(samples) / float(RATE)
        except Exception:
            log.exception("Could not play the modem sound (continuing silently)")
            return 0

    def _play(self, path):
        self.stop()
        if sys.platform.startswith("win"):
            import winsound
            winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC |
                               winsound.SND_NODEFAULT)
            return
        for player in (["afplay"], ["aplay", "-q"], ["paplay"]):
            try:
                self.proc = subprocess.Popen(player + [path])
                return
            except OSError:
                continue
        log.info("No audio player found; the call is silent")

    def stop(self):
        if sys.platform.startswith("win"):
            try:
                import winsound
                winsound.PlaySound(None, 0)
            except Exception:
                pass
        if self.proc is not None:
            try:
                self.proc.terminate()
            except OSError:
                pass
            self.proc = None

