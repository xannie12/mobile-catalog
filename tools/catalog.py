#!/usr/bin/env python3
"""Gamerscore Labs catalog tooling.

Mirrors the published Achievement Labs catalog feed (mobile/v2 index +
title files, v1 manifest + stats bundles), applies local edits from
edits/, and re-signs index/manifest with the GSL ECDSA P-256 key.
Signature format matches the app: base64 IEEE P1363 (r||s) over exact
file bytes, trailing newline.

Local edits (all optional, applied on top of upstream at publish time):
  edits/v2/<titleId>.json        replacement mobile/v2 title file
  edits/v2-index/<titleId>.json  index entry override (merged fields)
  edits/v1-stats/<titleId>.json  replacement/additional stats bundle
An edit that changes a title file gets a fresh content-addressed path,
sha256 and size in the index/manifest automatically.

Private key: keys/catalog-signing-private.pem (0600, never committed).
Run with the venv python that has `cryptography`.
"""
import base64, concurrent.futures, hashlib, json, os, sys, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UP = "https://achievement-labs.github.io/achievement-labs-catalog"
PRIVATE = ROOT / "keys/catalog-signing-private.pem"
PUBLIC = ROOT / "keys/catalog-signing-public.pem"

def fetch(url):
    # curl handles this VM's egress proxy reliably; urllib truncates reads.
    import subprocess
    out = subprocess.run(["curl", "-sf", "--retry", "5", "--retry-all-errors",
                          "-A", "GamerscoreLabs-Catalog/1.0", url],
                         capture_output=True, timeout=180)
    if out.returncode != 0:
        raise RuntimeError(f"fetch failed {url}: {out.stderr.decode(errors='replace')[:200]}")
    return out.stdout

def sha(data): return hashlib.sha256(data).hexdigest()

def sign(data: bytes) -> bytes:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec, utils
    key = serialization.load_pem_private_key(PRIVATE.read_bytes(), password=None)
    der = key.sign(data, ec.ECDSA(hashes.SHA256()))
    r, s = utils.decode_dss_signature(der)
    raw = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    return base64.b64encode(raw) + b"\n"

def verify(data: bytes, sig: bytes) -> bool:
    """Simulates app verification (CatalogFeed.verify)."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec, utils
    from cryptography.exceptions import InvalidSignature
    raw = base64.b64decode(sig.decode("ascii").strip())
    if len(raw) != 64: return False
    r, s = int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")
    der = utils.encode_dss_signature(r, s)
    pub = serialization.load_pem_public_key(PUBLIC.read_bytes())
    try:
        pub.verify(der, data, ec.ECDSA(hashes.SHA256())); return True
    except InvalidSignature:
        return False

def download_all(jobs):
    """jobs: list of (url, dest, expected_sha, expected_size). Skips verified files."""
    todo = []
    for url, dest, esha, esize in jobs:
        if dest.exists() and dest.stat().st_size == esize and sha(dest.read_bytes()) == esha:
            continue
        todo.append((url, dest, esha, esize))
    def one(job):
        url, dest, esha, esize = job
        data = fetch(url)
        assert len(data) == esize and sha(data) == esha, f"mismatch {url}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        return dest.name
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
        done = list(ex.map(one, todo))
    return len(todo), len(done)

def mirror():
    """Fetch upstream index/manifest + every referenced title/stats file."""
    index = fetch(f"{UP}/mobile/v2/index.json")
    manifest = fetch(f"{UP}/v1/manifest.json")
    (ROOT / "upstream").mkdir(exist_ok=True)
    (ROOT / "upstream/index.json").write_bytes(index)
    (ROOT / "upstream/manifest.json").write_bytes(manifest)
    idx, man = json.loads(index), json.loads(manifest)
    jobs = []
    for e in idx["titles"].values():
        if e.get("path"):
            jobs.append((f"{UP}/mobile/v2/{e['path']}", ROOT / "mobile/v2" / e["path"], e["sha256"], e["size"]))
    for e in man["statsTitles"].values():
        if e.get("path"):
            jobs.append((f"{UP}/v1/{e['path']}", ROOT / "v1" / e["path"], e["sha256"], e["size"]))
    needed, got = download_all(jobs)
    state = {"upstream_revision": idx["revision"], "upstream_commit": man.get("commit"),
             "upstream_generatedUtc": idx.get("generatedUtc")}
    (ROOT / "upstream/state.json").write_text(json.dumps(state, indent=1) + "\n")
    print(f"upstream revision {idx['revision']}: {len(jobs)} files referenced, {got} downloaded, {len(jobs)-needed} already verified")
    return idx, man

def repair_template(template):
    """Some upstream templates carry a bare REPLACEMETADATA placeholder
    with no "metadata": key or commas (Spheroids, Atari Flashback,
    Subnautica, Voodoo Vince), so substituting the metadata object
    yields invalid JSON and every stat write fails to parse. Normalize
    to the usual "metadata":REPLACEMETADATA, shape."""
    import re
    if not template or "REPLACEMETADATA" not in template:
        return template
    if re.search(r'"metadata"\s*:\s*REPLACEMETADATA', template):
        return template
    return re.sub(r'REPLACEMETADATA(\s*)(?=")',
                  r'"metadata":REPLACEMETADATA,\1', template, count=1)

def apply_edits(idx, man):
    """Apply edits/ on top of upstream structures. Returns list of changes."""
    changes = []
    for f in sorted((ROOT / "edits/v2").glob("*.json")) if (ROOT / "edits/v2").exists() else []:
        tid, data = f.stem, f.read_bytes()
        json.loads(data)  # must parse
        digest = sha(data)
        path = f"titles/{tid}.{digest[:12]}.json"
        (ROOT / "mobile/v2" / path).write_bytes(data)
        entry = idx["titles"].setdefault(tid, {"name": "", "classification": "Supported", "count": 1, "reason": None})
        entry.update({"path": path, "sha256": digest, "size": len(data), "reason": None})
        changes.append(f"v2 title {tid} overridden ({len(data)} bytes)")
    for f in sorted((ROOT / "edits/v2-index").glob("*.json")) if (ROOT / "edits/v2-index").exists() else []:
        tid = f.stem
        idx["titles"].setdefault(tid, {}).update(json.loads(f.read_text()))
        changes.append(f"v2 index entry {tid} overridden")
    for f in sorted((ROOT / "edits/v1-stats").glob("*.json")) if (ROOT / "edits/v1-stats").exists() else []:
        tid = f.stem
        bundle = json.loads(f.read_bytes())
        # Repair bare-metadata templates and metadata replacements that
        # carry their own "metadata": prefix, so substitution always
        # produces valid JSON.
        template = bundle.get("template") or (bundle.get("stats") or {}).get("StatTemplate")
        repaired = repair_template(template)
        if repaired != template:
            if bundle.get("template"): bundle["template"] = repaired
            else: bundle["stats"]["StatTemplate"] = repaired
            changes.append(f"v1 stats bundle {tid} template repaired")
        for stat in ((bundle.get("stats") or {}).get("Stats") or {}).values():
            for request in stat.values():
                if isinstance(request, dict):
                    metadata = request.get("Metadata")
                    if isinstance(metadata, dict) and isinstance(metadata.get("Replacement"), str) \
                            and metadata["Replacement"].startswith('"metadata":'):
                        metadata["Replacement"] = metadata["Replacement"][len('"metadata":'):]
        data = (json.dumps(bundle, separators=(",", ":")) + "\n").encode()
        digest = sha(data)
        path = f"titles/{tid}.{digest[:12]}.json"
        (ROOT / "v1" / path).write_bytes(data)
        entry = man["statsTitles"].setdefault(tid, {"name": ""})
        entry.update({"path": path, "sha256": digest, "size": len(data)})
        changes.append(f"v1 stats bundle {tid} overridden ({len(data)} bytes)")
    # Upstream leaves 228 index names blank, which makes those games
    # unfindable by name search. Fill from the stats manifest (all 578
    # named), then edits/names.json (verified names for titles with no
    # stats entry), then unlock-order sources.
    known = {}
    names_file = ROOT / "edits/names.json"
    if names_file.exists():
        known.update(json.loads(names_file.read_text()))
    for tid, entry in (man.get("statsTitles") or {}).items():
        if (entry.get("name") or "").strip():
            known[tid] = entry["name"]
    filled = 0
    for tid, entry in idx["titles"].items():
        if (entry.get("name") or "").strip():
            continue
        name = (known.get(tid) or "").strip()
        if not name:
            order_file = ROOT / f"edits/order/{tid}.json"
            if order_file.exists():
                name = (json.loads(order_file.read_text()).get("name") or "").strip()
        if name:
            entry["name"] = name
            filled += 1
    if filled:
        changes.append(f"filled {filled} blank index names")
    return changes

# --- stats trimming -------------------------------------------------------
# Upstream v1 desktop bundles carry achievement data the app never reads;
# editable stats sit in the bundle's trailing "stats" object, split across
# the manifest "titles" and "statsTitles" sections. We publish trimmed
# bundles ({titleId, revision, template?, stats}) for every title with
# editable stats (plus title-based discovery titles) under statsTitles,
# and an empty titles section, so no app lookup can 404 on a fat bundle
# we did not mirror. Trimmed bundles are cached in upstream/stats-cache/
# keyed by upstream bundle sha256; sync only fetches changed bundles.
CACHE = ROOT / "upstream/stats-cache"

def _range_fetch(url, size, tail=512 * 1024):
    import subprocess
    cmd = ["curl", "-sf", "--retry", "5", "--retry-all-errors",
           "-A", "GamerscoreLabs-Catalog/1.0"]
    if size > tail:
        cmd += ["-r", f"{size - tail}-{size - 1}"]
    out = subprocess.run(cmd + [url], capture_output=True, timeout=300)
    if out.returncode != 0:
        raise RuntimeError(f"fetch failed {url}")
    return out.stdout

def _stats_from_tail(data):
    i = data.rfind(b'"stats":')
    if i < 0:
        return None
    frag = data[i + 8:].strip()
    if frag.endswith(b"}"):
        frag = frag[:-1]
    return json.loads(frag)

def _editable(stats):
    if not isinstance(stats, dict):
        return False
    if stats.get("Stats"):
        return True
    return (stats.get("StatsMode") or "").lower() == "titlebased"

def trimmed_bundle(tid, entry, section):
    """Trimmed bundle dict for one upstream title, or None if no stats."""
    CACHE.mkdir(parents=True, exist_ok=True)
    cached = CACHE / f"{tid}.json"
    if cached.exists():
        d = json.loads(cached.read_text())
        if d.get("_upstreamSha") == entry["sha256"]:
            return None if d.get("_noStats") else {k: v for k, v in d.items() if not k.startswith("_")}
    url = f"{UP}/v1/{entry['path']}"
    local = ROOT / "v1" / entry["path"]
    if section == "statsTitles" and local.exists() and sha(local.read_bytes()) == entry["sha256"]:
        bundle = json.loads(local.read_bytes())
        stats, template = bundle.get("stats"), bundle.get("template")
    else:
        stats = _stats_from_tail(_range_fetch(url, entry["size"]))
        template = None
        if stats is not None and stats.get("Stats") and not stats.get("StatTemplate"):
            # App falls back to root template for these; fetch it in full.
            bundle = json.loads(fetch(url))
            stats, template = bundle.get("stats"), bundle.get("template")
    if not _editable(stats):
        cached.write_text(json.dumps({"_upstreamSha": entry["sha256"], "_noStats": True}))
        return None
    out = {"titleId": tid, "revision": entry.get("revision"), "stats": stats}
    if template:
        out["template"] = template
    cached.write_text(json.dumps({**out, "_upstreamSha": entry["sha256"]}))
    return out

def build_stats_manifest(man):
    """Restructure upstream v1 manifest into our trimmed published form."""
    jobs = [(tid, e, "titles") for tid, e in man.get("titles", {}).items() if e.get("path")]
    jobs += [(tid, e, "statsTitles") for tid, e in man.get("statsTitles", {}).items() if e.get("path")]
    def one(job):
        tid, entry, section = job
        return tid, entry, trimmed_bundle(tid, entry, section)
    with concurrent.futures.ThreadPoolExecutor(max_workers=24) as ex:
        results = list(ex.map(one, jobs))
    stats_titles, keep = {}, set()
    for tid, entry, bundle in results:
        if bundle is None:
            continue
        data = (json.dumps(bundle, separators=(",", ":")) + "\n").encode()
        digest = sha(data)
        path = f"titles/{tid}.{digest[:12]}.json"
        (ROOT / "v1" / path).parent.mkdir(parents=True, exist_ok=True)
        (ROOT / "v1" / path).write_bytes(data)
        keep.add(path)
        stats_titles[tid] = {"name": entry.get("name") or (bundle.get("stats") or {}).get("TitleName", ""), "path": path,
                             "revision": entry.get("revision"),
                             "sha256": digest, "size": len(data)}
    # Drop mirrored shell/fat bundles no longer referenced.
    for f in (ROOT / "v1/titles").glob("*.json"):
        if f"titles/{f.name}" not in keep:
            f.unlink()
    man = {k: v for k, v in man.items() if k not in ("titles", "statsTitles")}
    man["titles"] = {}
    man["statsTitles"] = stats_titles
    return man

def publish(revision=None):
    idx = json.loads((ROOT / "upstream/index.json").read_bytes())
    man = build_stats_manifest(json.loads((ROOT / "upstream/manifest.json").read_bytes()))
    changes = apply_edits(idx, man)
    # Our manifest always differs from upstream (trimmed stats), so every
    # publish bumps revision past upstream and past our last published
    # revision (apps reject rollback), unless one is given.
    current = 0
    published = ROOT / "mobile/v2/index.json"
    if published.exists():
        current = json.loads(published.read_bytes()).get("revision", 0)
    rev = revision if revision is not None else max(idx["revision"], man["revision"], current) + 1
    idx["revision"] = man["revision"] = rev
    index_bytes = (json.dumps(idx, indent=1, sort_keys=False) + "\n").encode()
    manifest_bytes = (json.dumps(man, indent=2, sort_keys=True) + "\n").encode()
    (ROOT / "mobile/v2/index.json").write_bytes(index_bytes)
    (ROOT / "mobile/v2/index.json.sig").write_bytes(sign(index_bytes))
    (ROOT / "v1/manifest.json").write_bytes(manifest_bytes)
    (ROOT / "v1/manifest.json.sig").write_bytes(sign(manifest_bytes))
    assert verify(index_bytes, (ROOT / "mobile/v2/index.json.sig").read_bytes())
    assert verify(manifest_bytes, (ROOT / "v1/manifest.json.sig").read_bytes())
    print(f"published revision {idx['revision']}, edits: {changes or 'none'}, signatures verified")

def check():
    """Full local verification, mirroring app rules."""
    ok = True
    for name, data_p, sig_p in [("v2 index", "mobile/v2/index.json", "mobile/v2/index.json.sig"),
                                ("v1 manifest", "v1/manifest.json", "v1/manifest.json.sig")]:
        data, sig = (ROOT / data_p).read_bytes(), (ROOT / sig_p).read_bytes()
        good = verify(data, sig)
        print(name, "signature", "OK" if good else "INVALID"); ok &= good
    idx = json.loads((ROOT / "mobile/v2/index.json").read_bytes())
    man = json.loads((ROOT / "v1/manifest.json").read_bytes())
    for label, entries, base in [("v2", idx["titles"], "mobile/v2"),
                                 ("v1 titles", man.get("titles", {}), "v1"),
                                 ("v1 stats", man["statsTitles"], "v1")]:
        missing = bad = 0
        for tid, e in entries.items():
            if not e.get("path"): continue
            p = ROOT / base / e["path"]
            if not p.exists(): missing += 1; continue
            data = p.read_bytes()
            if len(data) != e["size"] or sha(data) != e["sha256"]: bad += 1
        print(label, f"{len(entries)} entries, missing {missing}, hash/size mismatch {bad}")
        ok &= missing == 0 and bad == 0
    print("CHECK", "PASS" if ok else "FAIL")
    return ok

if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "check"
    if cmd == "mirror": mirror()
    elif cmd == "publish": publish(int(sys.argv[2]) if len(sys.argv) > 2 else None)
    elif cmd == "sync":
        before = json.loads((ROOT / "upstream/state.json").read_text()) if (ROOT / "upstream/state.json").exists() else {}
        idx, man = mirror()
        if idx["revision"] != before.get("upstream_revision"):
            print(f"upstream moved {before.get('upstream_revision')} -> {idx['revision']}; republishing with local edits on top")
            publish()
        else:
            print("upstream unchanged; nothing to republish")
    elif cmd == "check": sys.exit(0 if check() else 1)
    else: print(__doc__); sys.exit(2)
