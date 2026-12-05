"""Trim ElevenLabs mp3s, measure vs timeline slots, STT-check. Writes el_adam/<k>.wav and el_adam/report.json."""
import difflib, json, re, subprocess, urllib.request
from pathlib import Path
H = Path("/opt/prilavok-video"); FF = str(H / "ffmpeg"); D = H / "el_adam"
SLOT = {"l01": 5.35, "l02": 3.95, "l03": 3.75, "l05": 6.65, "l06": 7.65, "l07": 6.55, "l08": 7.6, "l09": 3.15, "l11": 6.75,
        "m1": 5.55, "m2": 9.35, "m3": 7.3, "l13": 6.55, "l14": 3.8}
TEXT = json.loads((D / "texts.json").read_text())
norm = lambda s: re.sub(r"[^а-я0-9 ]", "", s.lower().replace("ё", "е").replace("эмсипи", "mcp"))
rep = {}
for k in SLOT:
    mp3, wav = D / f"{k}.mp3", D / f"{k}.wav"
    subprocess.run([FF, "-v", "error", "-y", "-i", str(mp3), "-af",
                    "silenceremove=start_periods=1:start_threshold=-45dB,areverse,silenceremove=start_periods=1:start_threshold=-45dB,areverse,apad=pad_dur=0.05",
                    "-ar", "44100", "-ac", "1", str(wav)], check=True)
    d = float(re.search(r"Duration: \d+:\d+:([\d.]+)", subprocess.run([FF, "-i", str(wav)], capture_output=True, text=True).stderr).group(1))
    pcm = subprocess.run([FF, "-v", "error", "-i", str(wav), "-ar", "16000", "-ac", "1", "-f", "wav", "-"], capture_output=True).stdout
    heard = json.loads(urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:18996/stt", data=pcm, headers={"Content-Type": "audio/wav"}), timeout=120).read())["text"]
    m = difflib.SequenceMatcher(None, norm(TEXT[k]), norm(heard)).ratio()
    rep[k] = {"dur": round(d, 2), "slot": SLOT[k], "match": round(m, 2), "heard": heard}
    print(f"{k:4s} {d:5.2f}/{SLOT[k]:4.2f} {'OVER' if d > SLOT[k] else '    '} match {m:.2f} | {heard}")
(D / "report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1))
