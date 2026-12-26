"""ranker.json + category links learned from all months → app/recs/model.json (the only artefact the site needs)."""

import json
import math
from pathlib import Path

from models import D, Stats

C, E = "computers.components.", "electronics.audio."
# our product type → category codes of the dataset. «id:…» are unnamed there; identified by brands (HyperX, Kingston → memory; Aerocool, Exegate → cases)
MAP = {
    "cpu": [C + "cpu"],
    "mb": [C + "motherboard"],
    "gpu": [C + "videocards"],
    "psu": [C + "power_supply"],
    "cool": [C + "cooler"],
    "ssd": [C + "hdd"],
    "ram": ["id:085701"],
    "case": ["id:585945"],
    "hp_full": [E + "headphone"],
    "hp_tws": [E + "headphone"],
    "hp_sport": [E + "headphone"],
    "speaker": [E + "acoustic"],
    "vacuum": ["appliances.environment.vacuum"],
    "robot_vac": ["appliances.environment.vacuum"],
    "kettle": ["appliances.kitchen.kettle"],
    "router": ["computers.network.router"],
    "drill": ["construction.tools.drill"],
    "mower": ["country_yard.lawn_mower"],
    "hose": ["country_yard.watering"],
    "bike": ["sport.bicycle"],
}
S = Stats(max(e[0] for h in D["hist"].values() for e in h) + 1)  # all five months
MIN_PEOPLE = 300  # a link between types is trusted only if that many people were interested in each of them
big = {k: [c for c in cs if S.cb[c] >= MIN_PEOPLE] for k, cs in MAP.items()}
trans = {}
for a, ca in big.items():
    for b, cb in big.items():
        v = max((S.ct.get(x, {}).get(y, 0) for x in ca for y in cb), default=0) if ca != cb else 0
        if v >= 0.03:
            trans.setdefault(a, {})[b] = round(v, 3)
cat = {c: sum(S.pop[i] for i in ids) for c, ids in S.bycat.items()}
m = max(cat.values())
prior = {k: round(math.log1p(sum(cat[c] for c in cs)) / math.log1p(m), 3) for k, cs in MAP.items()}
r = json.loads(Path("ranker.json").read_text())
r = {
    "about": "LambdaMART trained on an open electronics-store history (REES46, CC BY 4.0); see bench/recs/README.md",
    "features": r["features"],
    "trans": {a: v for a, v in trans.items() if v},
    "cat_prior": prior,
    "trees": r["trees"],
}
out = Path(__file__).resolve().parents[2] / "app/recs/model.json"
out.write_text(json.dumps(r, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
print(out.stat().st_size, json.dumps(r["trans"])[:900], prior)
