"""Pack extension/ into app/ui/static/prilavok-extension.zip (+ a small JSON with version and checksum).

`python -m bench.build_extension --stores` also writes the store packages to dist/:
  prilavok-chrome-<v>.zip  — Chrome Web Store, Microsoft Edge Add-ons, Opera add-ons (Яндекс Браузер ставит из Chrome и Opera);
  prilavok-firefox-<v>.zip — addons.mozilla.org.
Store packages drop what only the local test bench needs: local hosts (127.0.0.1, localhost) and the other browser's keys."""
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


DEV_HOSTS = ("http://127.0.0.1/*", "http://localhost/*")


def store_manifest(target: str) -> dict[str, object]:
    m = json.loads((SRC / "manifest.json").read_text(encoding="utf-8"))
    m["host_permissions"] = [h for h in m["host_permissions"] if h not in DEV_HOSTS]
    for cs in m["content_scripts"]:
        cs["matches"] = [h for h in cs["matches"] if h not in DEV_HOSTS]
    if target == "chrome":
        m.pop("browser_specific_settings", None)
        m["background"] = {"service_worker": m["background"]["service_worker"]}
    else:
        m.pop("minimum_chrome_version", None)
        m["background"] = {"scripts": m["background"]["scripts"]}
    return m


def build_stores() -> list[dict[str, object]]:
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    out = []
    for target in ("chrome", "firefox"):
        m = store_manifest(target)
        path = dist / f"prilavok-{target}-{m['version']}.zip"
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            for p in sorted(p for p in SRC.rglob("*") if p.is_file()):
                if p.name == "manifest.json":
                    z.writestr("manifest.json", json.dumps(m, ensure_ascii=False, indent=2))
                else:
                    z.write(p, p.relative_to(SRC))
        out.append({"target": target, "file": str(path.relative_to(ROOT)), "size_kb": round(path.stat().st_size / 1024, 1),
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
    return out


if __name__ == "__main__":
    import sys
    print(build_stores() if "--stores" in sys.argv else build())
