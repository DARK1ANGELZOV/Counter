"""python -m labs.recommender.check_model URL [MODEL] — how well the local model reads phrases the dictionary does not know."""
from __future__ import annotations

import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from labs.recommender.interpret import interpret, ollama

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    ask = ollama(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "qwen3.5:4b")
    data = json.loads((Path(__file__).parent / "phrases.json").read_text(encoding="utf-8"))
    for part in ("tuned", "held_out"):
        t0 = time.time()
        with ThreadPoolExecutor(2) as pool:
            got = list(pool.map(lambda t: list(interpret([t], ask)["interests"]), data[part]))
        good = 0
        for (text, want), g in zip(data[part].items(), got, strict=True):
            ok = g[0] in want if g else not want
            good += ok
            if not ok:
                print(f"  {text}: ответ {g or 'нет'}, ожидалось {want or 'нет'}")
        print(f"{part}: {good}/{len(got)}, {time.time() - t0:.0f} с")
