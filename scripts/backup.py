"""Database backup with rotation. Safe while the app is running (SQLite online backup API).

    python -m scripts.backup [--dir /var/backups/prilavok] [--keep-daily 14] [--keep-weekly 8] [--tag pre-deploy]

Each copy is integrity-checked before it is kept, then gzipped. Daily copies older than --keep-daily days are
removed except one per ISO week, kept for --keep-weekly weeks. Tagged copies (pre-deploy) are kept 30 days.
Restore: see docs/RUNBOOK.md («Восстановление из бэкапа»).
"""
from __future__ import annotations

import argparse
import gzip
import shutil
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app import db

NAME = "prilavok-{stamp}{tag}.db.gz"


def make_backup(dest_dir: Path, tag: str = "") -> Path:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    raw = dest_dir / f".tmp-{stamp}.db"
    db.backup(raw)  # raises if the copy fails the integrity check
    out = dest_dir / NAME.format(stamp=stamp, tag=f"-{tag}" if tag else "")
    with raw.open("rb") as src, gzip.open(out.with_suffix(".gz.tmp"), "wb", compresslevel=6) as dst:
        shutil.copyfileobj(src, dst)
    out.with_suffix(".gz.tmp").replace(out)
    raw.unlink()
    out.chmod(0o600)  # contains personal data of buyers
    return out


def _stamp(p: Path) -> datetime | None:
    try:
        return datetime.strptime(p.name.split("-")[1][:16], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    except (IndexError, ValueError):
        return None


def rotate(dest_dir: Path, keep_daily: int, keep_weekly: int, now: datetime | None = None) -> list[Path]:
    now = now or datetime.now(UTC)
    removed, weeks_kept = [], set()
    for p in sorted(dest_dir.glob("prilavok-*.db.gz"), reverse=True):  # newest first
        ts = _stamp(p)
        if ts is None:
            continue
        age = now - ts
        tagged = p.name.count("-") > 1
        if tagged:
            keep = age <= timedelta(days=30)
        elif age <= timedelta(days=keep_daily):
            keep = True
        else:
            week = ts.isocalendar()[:2]
            keep = age <= timedelta(weeks=keep_weekly) and week not in weeks_kept
            weeks_kept.add(week)
        if not keep:
            p.unlink()
            removed.append(p)
    return removed


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dir", default="/var/backups/prilavok")
    ap.add_argument("--keep-daily", type=int, default=14)
    ap.add_argument("--keep-weekly", type=int, default=8)
    ap.add_argument("--tag", default="", help="e.g. pre-deploy")
    a = ap.parse_args(argv)
    if a.tag and not a.tag.replace("_", "").replace("-", "").isalpha():
        ap.error("--tag: letters, - and _ only")
    dest = Path(a.dir)
    dest.mkdir(parents=True, exist_ok=True, mode=0o700)
    t0 = time.monotonic()
    out = make_backup(dest, a.tag.replace("-", "_"))
    removed = rotate(dest, a.keep_daily, a.keep_weekly)
    print(f"backup {out} {out.stat().st_size // 1024} KiB in {time.monotonic() - t0:.1f}s; rotated out {len(removed)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
