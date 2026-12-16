# Gamerscore Labs mobile catalog

Signed event/stats catalog read by the Gamerscore Labs app (beta and main
share this catalog). Published with GitHub Pages from this repository:

- `mobile/v2/index.json` + `index.json.sig`: signed per-title event index
- `mobile/v2/titles/<id>.<sha12>.json`: per-title event recipes
- `v1/manifest.json` + `manifest.json.sig`: signed manifest; every title
  with editable stats is listed under `statsTitles` (`titles` is empty)
- `v1/titles/<id>.<sha12>.json`: trimmed per-title stats bundles
  (`{titleId, revision, template?, stats}`)

Content mirrors the published Achievement Labs catalog feed, with local
edits from `edits/` applied on top at publish time. `tools/catalog.py`
mirrors upstream, applies edits, and re-signs with the Gamerscore Labs
ECDSA P-256 key. The private key is never committed; the public key is
kept locally and built into the app as a public key.

```
python tools/catalog.py sync     # pull upstream, republish if it moved
python tools/catalog.py publish  # apply edits/, re-sign
python tools/catalog.py check    # verify signatures and every file hash
```
