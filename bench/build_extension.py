"""Pack extension/ into app/ui/static/prilavok-extension.zip (+ a small JSON with version and checksum)."""
from __future__ import annotations

import hashlib
import json
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "extension"
OUT = ROOT / "app" / "ui" / "static" / "prilavok-extension.zip"


def build() -> dict[str, object]:
    files = sorted(p for p in SRC.rglob("*") if p.is_file())
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as z:
        for p in files:
            z.write(p, Path("prilavok-extension") / p.relative_to(SRC))
    data = OUT.read_bytes()
    meta = {"version": json.loads((SRC / "manifest.json").read_text(encoding="utf-8"))["version"],
            "files": len(files), "size_kb": round(len(data) / 1024, 1), "sha256": hashlib.sha256(data).hexdigest(),
            "built_at": int(time.time())}
    (OUT.with_suffix(".json")).write_text(json.dumps(meta), encoding="utf-8")
    return meta


if __name__ == "__main__":
    print(build())
