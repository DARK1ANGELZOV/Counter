"""Trim silence, measure, STT-check the narrator takes → algo/vo/<k>.wav + algo/vo/meta.json."""
import difflib, json, re, shutil, subprocess, urllib.request
from pathlib import Path
H = Path("/opt/prilavok-video"); A = H / "algo"; FF = str(H / "ffmpeg")
TEXT = json.loads((A / "texts.json").read_text())
(A / "vo").mkdir(exist_ok=True)
norm = lambda s: re.sub(r"[^а-я0-9 ]", "", s.lower().replace("ё", "е")).replace("эмсипи", "mcp")
dur = lambda p: float(re.search(r"Duration: \d+:\d+:([\d.]+)", subprocess.run([FF, "-i", str(p)], capture_output=True, text=True).stderr).group(1))
meta = {}
for k, text in TEXT.items():
    wav = A / "vo" / f"{k}.wav"
    subprocess.run([FF, "-v", "error", "-y", "-i", str(A / "vo_raw" / f"{k}.mp3"), "-af",
                    "silenceremove=start_periods=1:start_threshold=-45dB,areverse,silenceremove=start_periods=1:start_threshold=-45dB,areverse,apad=pad_dur=0.05",
                    "-ar", "44100", "-ac", "1", str(wav)], check=True)
    pcm = subprocess.run([FF, "-v", "error", "-i", str(wav), "-ar", "16000", "-ac", "1", "-f", "wav", "-"], capture_output=True).stdout
    heard = json.loads(urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:18996/stt", data=pcm, headers={"Content-Type": "audio/wav"}), timeout=120).read())["text"]
    m = difflib.SequenceMatcher(None, norm(text), norm(heard)).ratio()
    meta[k] = {"text": text, "dur": round(dur(wav), 2), "match": round(m, 2), "heard": heard, "voice": "elevenlabs:Adam (premade)"}
    print(f"{k} {meta[k]['dur']:5.2f}s match {m:.2f} | {heard}")
# the closing line: the existing Adam take from the main film
shutil.copy(H / "el_adam" / "l14.wav", A / "vo" / "f1.wav")
meta["f1"] = {"text": "Прилавок. Находим дешевле — решаете вы.", "dur": round(dur(A / "vo" / "f1.wav"), 2), "voice": "elevenlabs:Adam (premade)"}
print("f1", meta["f1"]["dur"], "total", round(sum(v["dur"] for v in meta.values()), 1))
(A / "vo" / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1))
