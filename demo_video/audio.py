"""Soundtrack for the demo video: synthesized music bed + SFX + the VITS2 voice-over, ducked under the voice.
Everything here is generated (no third-party music). Output: /opt/prilavok-video/mix.wav (48 kHz stereo).
"""
from __future__ import annotations

import json
import subprocess
import wave
from pathlib import Path

import numpy as np

HERE = Path("/opt/prilavok-video")
SR, DUR = 48000, 106.0
N = int(SR * DUR)
rng = np.random.default_rng(7)
t_all = np.arange(N) / SR


def note(m):  # MIDI → Hz
    return 440.0 * 2 ** ((m - 69) / 12)


def env_adsr(n, a, r, sus=1.0):
    e = np.ones(n) * sus
    na, nr = max(1, min(int(a * SR), n // 2)), max(1, min(int(r * SR), n // 2))
    e[:na] = np.linspace(0, sus, na)
    e[-nr:] *= np.linspace(1, 0, nr)
    return e


def lowpass(x, fc):
    a = np.exp(-2 * np.pi * fc / SR)
    y = np.empty_like(x)
    acc = 0.0
    for i in range(len(x)):  # one-pole; fine for short signals
        acc = (1 - a) * x[i] + a * acc
        y[i] = acc
    return y


def lp_fast(x, fc):  # FFT brick-ish lowpass for long signals
    X = np.fft.rfft(x)
    f = np.fft.rfftfreq(len(x), 1 / SR)
    X *= 1 / (1 + (f / fc) ** 4)
    return np.fft.irfft(X, len(x))


def add(buf, sig, at):
    i = int(round(at * SR))
    if i < 0:
        sig, i = sig[-i:], 0
    if i >= len(buf) or not len(sig):
        return
    j = min(len(buf), i + len(sig))
    buf[i:j] += sig[: j - i]


# ---------------- music: light lo-fi hip-hop ----------------
# 78 BPM, swung hats, dusty electric-piano 7th chords with tape wow, round sub bass, vinyl crackle, lowpassed.
BPM = 78
BEAT = 60 / BPM
BAR = BEAT * 4
GRID0 = 10.0 - 3 * BAR            # a bar starts exactly at 10.0 s, where the beat comes in
DRUMS = (10.0, 100.1)             # intro and the final chord stay without drums
STOP = 100.1                      # loop ends, the final chord takes over
# Fmaj7 · Em7 · Dm7 · Cmaj7(add9) — one bar each
CHORDS = [[53, 57, 60, 64], [52, 55, 59, 62], [50, 53, 57, 60], [48, 52, 55, 59, 62]]
ROOTS = [41, 40, 38, 36]
music_l = np.zeros(N)
music_r = np.zeros(N)
drums = np.zeros(N)
wow = lambda tt, t0: 1 + .0028 * np.sin(2 * np.pi * .55 * (tt + t0)) + .0009 * np.sin(2 * np.pi * 6.1 * (tt + t0))


def ep(f, length, t0, g, pan):  # electric-piano-ish: sine + bell partial, soft attack, tremolo
    n = int(length * SR)
    tt = np.arange(n) / SR
    w = wow(tt, t0)
    s = np.sin(2 * np.pi * f * w * tt) + .3 * np.sin(2 * np.pi * 2 * f * w * tt) * np.exp(-tt * 3) + .08 * np.sin(2 * np.pi * 7 * f * tt) * np.exp(-tt * 9)
    s *= np.exp(-tt * .55) * (1 + .12 * np.sin(2 * np.pi * 4.3 * tt)) * env_adsr(n, .015, .35)
    add(music_l, s * g * (1 - pan), t0)
    add(music_r, s * g * pan, t0)


def bass(f, length, t0, g):
    n = int(length * SR)
    tt = np.arange(n) / SR
    s = (np.sin(2 * np.pi * f * tt) + .25 * np.sin(2 * np.pi * 2 * f * tt)) * env_adsr(n, .02, .15) * np.exp(-tt * .8)
    add(music_l, s * g, t0)
    add(music_r, s * g, t0)


def kick(t0, g=.5):
    n = int(.35 * SR)
    tt = np.arange(n) / SR
    ph = 2 * np.pi * np.cumsum(48 + 70 * np.exp(-tt * 28)) / SR
    add(drums, np.sin(ph) * np.exp(-tt * 9) * g, t0)


def snare(t0, g=.16):
    n = int(.28 * SR)
    tt = np.arange(n) / SR
    x = rng.standard_normal(n)
    x = lp_fast(x, 3800) - lp_fast(x, 900)
    add(drums, (x * np.exp(-tt * 16) + .5 * np.sin(2 * np.pi * 185 * tt) * np.exp(-tt * 25)) * g, t0)


def hat(t0, g=.035):
    n = int(.06 * SR)
    tt = np.arange(n) / SR
    x = rng.standard_normal(n)
    x = x - lp_fast(x, 6500)
    add(drums, x * np.exp(-tt * 70) * g, t0)


k = -4
while True:
    t0 = GRID0 + k * BAR
    if t0 >= STOP:
        break
    ci = k % 4
    ch = CHORDS[ci]
    if t0 + BAR > 0:
        L = min(BAR + .6, STOP - t0 + .4)
        for j, m in enumerate(ch):  # slightly strummed, rolled up
            ep(note(m), L, t0 + j * .018, .05, .35 + .3 * j / len(ch))
        ep(note(ch[-1] + 12), BEAT * 1.4, t0 + BEAT * 2.5, .02, .7)  # little answer on «3-and»
        if t0 >= DRUMS[0] - BAR:
            bass(note(ROOTS[ci]), BEAT * 2.3, t0, .11)
            bass(note(ROOTS[ci] + (7 if ci % 2 else 0)), BEAT * 1.2, t0 + BEAT * 2.5, .08)
        if DRUMS[0] - .01 <= t0 and t0 + BAR <= DRUMS[1] + .01:
            sw = BEAT / 2 * 1.32  # swing: the off-beat 8th comes late
            kick(t0)
            kick(t0 + BEAT * 2.5, .42)
            if ci == 3:
                kick(t0 + BEAT * 3.5, .28)
            snare(t0 + BEAT)
            snare(t0 + BEAT * 3)
            for bt in range(4):
                hat(t0 + bt * BEAT, .03)
                hat(t0 + bt * BEAT + sw, .022)
    k += 1

# the loop stops at STOP; the final chord rings out (no drums)
fade_out = np.clip((STOP + .35 - t_all) / .6, 0, 1)
music_l *= fade_out
music_r *= fade_out
for j, m in enumerate([41, 53, 57, 60, 64, 67]):
    ep(note(m), 5.6, STOP + j * .03, .055, .3 + .4 * j / 5)

# a soft pad under everything — glue
pad_l, pad_r = np.zeros(N), np.zeros(N)
for kk in range(-4, 40):
    t0 = GRID0 + kk * BAR
    if t0 >= STOP or t0 + BAR < 0:
        continue
    n = int(min(BAR + 1, DUR - max(t0, 0)) * SR)
    tt = np.arange(n) / SR
    e = env_adsr(n, .8, 1.0)
    for m in CHORDS[kk % 4][:3]:
        f = note(m - 12)
        add(pad_l, np.sin(2 * np.pi * f * .998 * tt) * e * .012, max(t0, 0))
        add(pad_r, np.sin(2 * np.pi * f * 1.002 * tt) * e * .012, max(t0, 0))
music_l += pad_l * fade_out
music_r += pad_r * fade_out

# lo-fi colour: dull the top, vinyl crackle and hiss
music_l, music_r = lp_fast(music_l, 3200), lp_fast(music_r, 3200)
drums = lp_fast(drums, 7000)
crackle = np.zeros(N)
pops = rng.integers(0, N, int(DUR * 9))
crackle[pops] = rng.standard_normal(len(pops)) * .06
crackle = crackle - lp_fast(crackle, 1500) + lp_fast(rng.standard_normal(N) * .004, 5000)
music_l += drums + crackle
music_r += drums + crackle * .9

# ---------------- SFX ----------------
sfx = np.zeros(N)


def whoosh(at, length=.7, g=.045):
    n = int(length * SR)
    x = rng.standard_normal(n)
    x = lp_fast(x, 2200) - lp_fast(x, 300)
    e = np.sin(np.linspace(0, np.pi, n)) ** 2
    add(sfx, x * e * g, at - length * .6)


def click(at, g=.07):
    n = int(.05 * SR)
    tt = np.arange(n) / SR
    add(sfx, np.sin(2 * np.pi * 1900 * tt) * np.exp(-tt * 140) * g, at)


def ding(at, notes=(88, 95), g=.16, decay=2.2):
    n = int(1.6 * SR)
    tt = np.arange(n) / SR
    s = sum(np.sin(2 * np.pi * note(m) * tt) * (1 if j == 0 else .6) for j, m in enumerate(notes))
    s = s * np.exp(-tt * decay)
    s[: int(.003 * SR)] *= np.linspace(0, 1, int(.003 * SR))
    add(sfx, s * g, at)


for at in (6.3, 10.0, 19.6, 34.4, 53.2, 63.5, 70.5, 76.4, 85.3, 93.7, 100.1):
    whoosh(at)
for at in (3.8, 20.6, 26.4, 39.0, 42.5, 55.4, 66.6):
    click(at)
for at in (71.0, 71.35, 71.7, 72.05, 72.4, 82.7, 86.5, 88.4, 90.3, 92.2):  # agent scene: nodes, order card, rules
    click(at, .05)
for at in (78.25, 80.2, 82.15, 84.1):  # MCP answers in the terminal
    click(at, .035)
ding(50.2, (84, 91), .10, 1.6)            # «Оплачено»
ding(58.6, (81, 88), .07, 2.4)       # notification
ding(58.78, (88, 93), .06, 2.4)
ding(90.7, (84, 88), .06, 2.0)       # price under the limit (rule example)
ding(95.6, (77, 81, 84), .07, 1.4)   # 70 / 70

# ---------------- voice-over ----------------
tl = json.loads((HERE / "timeline.json").read_text())
vo = np.zeros(N)
duck = np.zeros(N)
for k, v in tl["vo"].items():
    raw = subprocess.run([str(HERE / "ffmpeg"), "-v", "error", "-i", str(HERE / "vo" / f"{k}.wav"), "-ar", str(SR), "-ac", "1",
                          "-f", "s16le", "-"], capture_output=True, check=True).stdout
    x = np.frombuffer(raw, dtype=np.int16).astype(np.float64) / 32768
    x = x / (np.max(np.abs(x)) + 1e-9) * .72
    add(vo, x, v["at"])
    i0, i1 = int((v["at"] - .15) * SR), int((v["at"] + v["dur"] + .2) * SR)
    duck[max(0, i0):min(N, i1)] = 1
# smooth the ducking envelope (≈150 ms)
kern = np.ones(int(.15 * SR)) / int(.15 * SR)
duck = np.convolve(duck, kern, mode="same")
mg = 1 - .45 * duck
fade = np.clip((DUR - t_all) / 1.2, 0, 1) * np.clip(t_all / .8, 0, 1)
L = (music_l * mg * .6 + sfx + vo) * fade
R = (music_r * mg * .6 + sfx + vo) * fade
peak = max(np.max(np.abs(L)), np.max(np.abs(R)))
L, R = L / peak * .89, R / peak * .89
out = np.stack([L, R], axis=1)
pcm = (out * 32767).astype(np.int16)
with wave.open(str(HERE / "mix_raw.wav"), "wb") as w:
    w.setnchannels(2)
    w.setsampwidth(2)
    w.setframerate(SR)
    w.writeframes(pcm.tobytes())
subprocess.run([str(HERE / "ffmpeg"), "-v", "error", "-y", "-i", str(HERE / "mix_raw.wav"),
                "-af", "loudnorm=I=-14:TP=-1.0:LRA=9", "-ar", str(SR), str(HERE / "mix.wav")], check=True)
print("mix ok", round(DUR, 1), "s")
