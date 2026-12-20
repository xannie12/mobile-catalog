#!/usr/bin/env python3
"""True unlock order pipeline.

Source files: edits/order/<titleId>.json
  {"name": "...", "source": "where the order came from",
   "achievements": [{"id": "1", "name": "..."}, ...]}  # in true unlock order

`python tools/order.py apply` validates every source against the current
catalog payload (achievement IDs must match the title's recipe IDs exactly,
no duplicates, full coverage of the Supported count) and writes
edits/v2-index/<titleId>.json {"order": [ids...]} merged with any existing
index override fields. catalog.py publish then carries `order` into the
signed index, so order data survives upstream syncs and needs no app build.
Games without an order source simply have no `order` field; the app says
unlock order is not available for them yet instead of approximating.
"""
import json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent

def apply():
    idx = json.loads((ROOT / "mobile/v2/index.json").read_text())
    done = []
    for f in sorted((ROOT / "edits/order").glob("*.json")):
        tid = f.stem
        src = json.loads(f.read_text())
        entry = idx["titles"].get(tid)
        if not entry:
            raise SystemExit(f"{tid}: not a catalog title")
        if not entry.get("path"):
            raise SystemExit(f"{tid}: no catalog payload (count {entry.get('count')}); order needs achievement IDs from Xbox list")
        payload = json.loads((ROOT / "mobile/v2" / entry["path"]).read_text())
        recipe_ids = set(payload["recipes"]["recipes"].keys())
        order = [str(a["id"]) for a in src["achievements"]]
        names = [a["name"] for a in src["achievements"]]
        if len(order) != len(set(order)):
            raise SystemExit(f"{tid}: duplicate achievement IDs in order source")
        if set(order) != recipe_ids:
            raise SystemExit(f"{tid}: order IDs {sorted(set(order) ^ recipe_ids)} do not match catalog recipe IDs")
        if len(order) != entry["count"]:
            raise SystemExit(f"{tid}: order has {len(order)}, catalog count is {entry['count']}")
        if len(names) != len(set(n.lower() for n in names)):
            raise SystemExit(f"{tid}: duplicate achievement names in order source")
        out = ROOT / "edits/v2-index" / f"{tid}.json"
        override = json.loads(out.read_text()) if out.exists() else {}
        override["order"] = order
        out.write_text(json.dumps(override, indent=1) + "\n")
        done.append(f"{tid} {src.get('name','')} ({len(order)})")
    print("order applied:", "; ".join(done) or "none")
    import collections
    by=collections.Counter(e.get("classification") for e in idx["titles"].values())
    done_by=collections.Counter(idx["titles"][d.split()[0]].get("classification") for d in done)
    print("coverage by classification:", {k:f"{done_by.get(k,0)}/{v}" for k,v in by.items()}, f"total {len(done)}/{len(idx['titles'])}")

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "apply":
        apply()
    else:
        print(__doc__); sys.exit(2)
