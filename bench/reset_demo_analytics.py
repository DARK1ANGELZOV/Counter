"""Mark everything recorded so far as test data, so product metrics start from zero.

Nothing is deleted: buyers are re-labelled with the `bench:pre:` prefix that metrics already
exclude, and experiment runs get a `test-` participant prefix. Shops, catalogs and benchmark
results are kept. Run before a pilot / demo:  make reset-analytics
"""
from __future__ import annotations

import sys

from app import db


def main(path: str | None = None) -> None:
    if path:
        import os
        os.environ["PRILAVOK_DB_PATH"] = path
        from app.config import get_settings
        get_settings.cache_clear()
    with db.transaction() as conn:
        ev = conn.execute("UPDATE events SET buyer_id='bench:pre:' || COALESCE(buyer_id, '') "
                          "WHERE buyer_id IS NULL OR buyer_id NOT LIKE 'bench:%'").rowcount
        orders = conn.execute("UPDATE orders SET buyer_id='bench:pre:' || buyer_id "
                              "WHERE buyer_id NOT LIKE 'bench:%' AND buyer_id NOT LIKE 'verify:%' "
                              "AND buyer_id NOT LIKE 'rt:%'").rowcount
        exp = conn.execute("UPDATE experiment_tasks SET participant='test-' || participant "
                           "WHERE participant NOT LIKE 'test%'").rowcount
    print(f"marked as test data: events={ev}, orders={orders}, experiment runs={exp}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None)
