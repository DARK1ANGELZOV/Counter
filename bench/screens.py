"""UI screenshots + end-to-end browser checks (desktop 1440 and mobile 390), simulator shops only.

Runs the smoke scenarios against a running server and writes PNGs to docs/screens/.
These runs create test orders: afterwards run `make reset-analytics` before a pilot.
"""
from __future__ import annotations

import os
import runpy
import sys

HERE = os.path.dirname(__file__)

if __name__ == "__main__":
    for name in ("smoke_buyer", "smoke_decline", "smoke_merchant", "smoke_exp"):
        if name == "smoke_merchant" and not os.environ.get("PRILAVOK_ADMIN_TOKEN"):
            print("skip smoke_merchant: PRILAVOK_ADMIN_TOKEN not set")
            continue
        print(f"== {name}")
        sys.argv = [name]
        runpy.run_path(os.path.join(HERE, f"{name}.py"), run_name="__main__")
