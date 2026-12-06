"""Soundtrack of the 60-s film: synthesized score (no third-party music) + SFX on the film's events + narrator,
ducked under the voice. Output: algo/mix.wav (48 kHz stereo, -14 LUFS)."""
from __future__ import annotations

import json
import subprocess
import wave
from pathlib import Path

import numpy as np

A = Path("/opt/prilavok-video/algo")
FF = "/opt/prilavok-video/ffmpeg"
tl = json.loads((A / "timeline.json").read_text())
SR, DUR = 48000, float(tl["dur"])
N = int(SR * DUR)
rng = np.random.default_rng(11)
T = np.arange(N) / SR
SC = {k: v[0] for k, v in tl["sc"].items()}


def note(m):
    return 440.0 * 2 ** ((m - 69) / 12)


def lp(x, fc):
    X = np.fft.rfft(x)
    f = np.fft.rfftfreq(len(x), 1 / SR)
    return np.fft.irfft(X / (1 + (f / fc) ** 4), len(x))


def add(buf, sig, at):
    i = int(round(at * SR))
    if i < 0:
        sig, i = sig[-i:], 0
    if i >= len(buf):
        return
    j = min(len(buf), i + len(sig))
    buf[i:j] += sig[: j - i]


L, R, drums, sfx = np.zeros(N), np.zeros(N), np.zeros(N), np.zeros(N)
BPM = 100
BEAT = 60 / BPM
BAR = BEAT * 4
G0 = SC["s2"] + .4            # the pulse starts with the first stage of the algorithm
END = SC["s6"]                # final chord
# I – V – vi – IV in C, voiced warm (add9 / sus colours)
CH = [[48, 55, 62, 64, 67], [43, 50, 57, 59, 62], [45, 52, 59, 60, 64], [41, 48, 55, 57, 60]]
ARP = [[72, 67, 74, 76], [71, 67, 74, 79], [72, 69, 76, 79], [72, 69, 77, 81]]


def pad(m, length, at, g, det=.0035):
    n = int(length * SR)
    t = np.arange(n) / SR
    e = np.minimum(1, t / .9) * np.minimum(1, (length - t) / 1.1).clip(0)
    f = note(m)
    for d, pan in ((1 - det, .25), (1 + det, .75)):
        s = (np.sin(2 * np.pi * f * d * t) + .35 * np.sin(2 * np.pi * 2 * f * d * t) + .12 * np.sin(2 * np.pi * 3 * f * d * t)) * e * g
        add(L, s * (1 - pan), at)
        add(R, s * pan, at)


def pluck(m, at, g, pan=.5, dec=5.5):
    n = int(.9 * SR)
    t = np.arange(n) / SR
    f = note(m)
    s = (np.sin(2 * np.pi * f * t) + .45 * np.sin(2 * np.pi * 2 * f * t) * np.exp(-t * 9) + .15 * np.sin(2 * np.pi * 3 * f * t) * np.exp(-t * 14)) * np.exp(-t * dec)
    s[: int(.004 * SR)] *= np.linspace(0, 1, int(.004 * SR))
    add(L, s * g * (1 - pan), at)
    add(R, s * g * pan, at)


def sub(m, length, at, g):
    n = int(length * SR)
    t = np.arange(n) / SR
    s = np.sin(2 * np.pi * note(m) * t) * np.minimum(1, t / .02) * np.exp(-t * 1.2) * g
    add(L, s, at)
    add(R, s, at)


def kick(at, g=.55):
    n = int(.4 * SR)
    t = np.arange(n) / SR
    ph = 2 * np.pi * np.cumsum(46 + 90 * np.exp(-t * 30)) / SR
    add(drums, np.sin(ph) * np.exp(-t * 8) * g, at)


def hat(at, g=.03):
    n = int(.05 * SR)
    x = rng.standard_normal(n)
    add(drums, (x - lp(x, 7000)) * np.exp(-np.arange(n) / SR * 80) * g, at)


def clap(at, g=.12):
    n = int(.25 * SR)
    x = rng.standard_normal(n)
    x = lp(x, 4000) - lp(x, 1000)
    add(drums, x * np.exp(-np.arange(n) / SR * 18) * g, at)


# intro pad (S1): the first chord, quiet, opening up
pad(48, G0 + .8, 0, .016)
pad(55, G0 + .8, .2, .013)
pad(64, G0 + .8, .4, .010)
k = 0
while True:
    t0 = G0 + k * BAR
    if t0 >= END - .05:
        break
    c = k % 4
    lift = t0 >= SC["s4"] - .3            # the value scene: fuller and brighter
    calm = SC["s5"] - .2 <= t0             # integrator: a step back before the finale
    for m in CH[c]:
        pad(m, BAR + .9, t0, .010 if not lift else .012)
    sub(CH[c][0] - 12, BAR * .95, t0, .16)
    for s16 in range(16):                  # 16th-note arpeggio
        at = t0 + s16 * BEAT / 4
        if at >= END - .05:
            break
        m = ARP[c][s16 % 4] + (12 if lift and s16 % 8 == 7 else 0)
        g = (.035 if s16 % 4 == 0 else .022) * (.75 if calm else 1)
        pluck(m, at, g, .3 + .4 * ((s16 * 3) % 4) / 3)
    for b in range(4):
        at = t0 + b * BEAT
        if at >= END - .05:
            break
        if t0 >= SC["s3"] - .2 and not calm or b in (0, 2):
            kick(at, .5 if b == 0 else .38)
        if t0 >= SC["s3"] - .2:
            hat(at + BEAT / 2, .028)
            if lift and not calm:
                hat(at + BEAT / 4, .016)
                hat(at + 3 * BEAT / 4, .016)
        if lift and not calm and b in (1, 3):
            clap(at)
    k += 1

# riser into the value scene
n = int(2.2 * SR)
t = np.arange(n) / SR
x = rng.standard_normal(n)
riser = (lp(x, 6000) - lp(x, 400)) * (t / 2.2) ** 2.2 * .05
add(sfx, riser, SC["s4"] - 2.0)
# finale: a wide Cmaj9 that rings out
for j, m in enumerate([36, 48, 55, 62, 64, 67, 71, 74]):
    pad(m, DUR - END + .3, END + j * .02, .016)
for j, m in enumerate([72, 76, 79, 83, 86]):
    pluck(m, END + .05 + j * .07, .05, .3 + .1 * j, 2.2)
kick(END, .6)

# ---------------- SFX on the film's events ----------------
def whoosh(at, length=.6, g=.04):
    n = int(length * SR)
    x = rng.standard_normal(n)
    add(sfx, (lp(x, 2400) - lp(x, 300)) * np.sin(np.linspace(0, np.pi, n)) ** 2 * g, at - length * .6)


def tick(at, g=.05, f=1900):
    n = int(.04 * SR)
    t = np.arange(n) / SR
    add(sfx, np.sin(2 * np.pi * f * t) * np.exp(-t * 160) * g, at)


def ding(at, notes, g=.09, dec=2.2):
    n = int(1.6 * SR)
    t = np.arange(n) / SR
    s = sum(np.sin(2 * np.pi * note(m) * t) * (1 if j == 0 else .6) for j, m in enumerate(notes)) * np.exp(-t * dec)
    s[: int(.003 * SR)] *= np.linspace(0, 1, int(.003 * SR))
    add(sfx, s * g, at)


task = "Надо просверлить бетонную стену под полку, перфоратор есть. До 1000 ₽"
for i in range(len(task)):                 # typing in S1: one soft key per character
    if task[i] != " ":
        tick(.9 + 2.6 * i / len(task), .018 + .006 * rng.random(), 2600 + 500 * rng.random())
tick(SC["s1"] + 3.85, .06, 1200)           # «send»
for s in ("s2", "s3", "s4", "s5", "s6"):
    whoosh(SC[s] + .15)
for lt in (.4, 3.9, 7.4, 11.0):            # algorithm stages light up
    tick(SC["s2"] + lt, .045, 1500)
for lt in (3.9 + 1.1, ):                   # owned types struck
    tick(SC["s2"] + lt, .03, 900)
ding(SC["s2"] + 3.9 + 2.2, (84, 91), .05, 3)       # the model picks
ding(SC["s2"] + 7.4 + 1.8, (79, 86), .05, 3)       # the hit in ИнструментПро
for lt in (1.2, 8.8, 9.9, 11.4):           # MCP answers in the terminal
    tick(SC["s3"] + lt + .45, .035, 2200)
ding(SC["s3"] + 8.8 + .45, (84, 88, 91), .08, 1.8)  # succeeded
for lt in (1.7, 6.0, 8.8, 10.6):
    tick(SC["s4"] + lt, .05, 1300)
for lt in (3.2, 4.5, 5.6, 6.6):
    tick(SC["s5"] + lt, .045, 1500)

# ---------------- voice ----------------
vo, duck = np.zeros(N), np.zeros(N)
for k, v in tl["vo"].items():
    raw = subprocess.run([FF, "-v", "error", "-i", str(A / "vo" / f"{k}.t.wav"), "-ar", str(SR), "-ac", "1", "-f", "s16le", "-"],
                         capture_output=True, check=True).stdout
    x = np.frombuffer(raw, dtype=np.int16).astype(np.float64) / 32768
    add(vo, x / (np.max(np.abs(x)) + 1e-9) * .74, v["at"])
    duck[max(0, int((v["at"] - .15) * SR)):min(N, int((v["at"] + v["dur"] + .2) * SR))] = 1
kern = np.ones(int(.15 * SR)) / int(.15 * SR)
mg = 1 - .5 * np.convolve(duck, kern, mode="same")
music_l, music_r = lp(L, 9000) + lp(drums, 9000), lp(R, 9000) + lp(drums, 9000)
fade = np.clip((DUR - T) / 1.0, 0, 1) * np.clip(T / .5, 0, 1)
outL = (music_l * mg * .75 + sfx + vo) * fade
outR = (music_r * mg * .75 + sfx + vo) * fade
peak = max(np.max(np.abs(outL)), np.max(np.abs(outR)))
pcm = (np.stack([outL, outR], 1) / peak * .89 * 32767).astype(np.int16)
with wave.open(str(A / "mix_raw.wav"), "wb") as w:
    w.setnchannels(2)
    w.setsampwidth(2)
    w.setframerate(SR)
    w.writeframes(pcm.tobytes())
subprocess.run([FF, "-v", "error", "-y", "-i", str(A / "mix_raw.wav"), "-af", "loudnorm=I=-14:TP=-1.0:LRA=9", "-ar", str(SR), str(A / "mix.wav")], check=True)
print("mix ok", DUR)
