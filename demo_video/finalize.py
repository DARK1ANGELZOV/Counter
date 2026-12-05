"""Fit Adam takes into their slots (atempo only where needed) and install them into vo/ for the narrator; Енот lines stay VITS."""
import json, re, subprocess, shutil
from pathlib import Path
H = Path("/opt/prilavok-video"); FF = str(H / "ffmpeg"); D = H / "el_adam"
rep = json.loads((D / "report.json").read_text())
SLOT = {k: v["slot"] for k, v in rep.items()}
SLOT.update({"m2": 9.85, "m3": 7.25})
TEXT = json.loads((D / "texts.json").read_text())
if not (H / "vo_vits").exists():
    shutil.copytree(H / "vo", H / "vo_vits")
meta = json.loads((H / "vo" / "meta.json").read_text())
dur = lambda p: float(re.search(r"Duration: \d+:\d+:([\d.]+)", subprocess.run([FF, "-i", str(p)], capture_output=True, text=True).stderr).group(1))
for k in SLOT:
    src, dst = D / f"{k}.wav", H / "vo" / f"{k}.wav"
    d = dur(src); f = 1.0
    if d > SLOT[k]:
        f = round(d / (SLOT[k] - .05), 3)
        subprocess.run([FF, "-v", "error", "-y", "-i", str(src), "-af", f"atempo={f}", str(dst)], check=True)
    else:
        shutil.copy(src, dst)
    meta[k] = {"text": TEXT[k], "speaker": 0, "dur": round(dur(dst), 2), "voice": "elevenlabs:Adam (premade)", "atempo": f}
    print(k, round(d, 2), "->", meta[k]["dur"], "/", SLOT[k], "atempo", f)
(H / "vo" / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1))
