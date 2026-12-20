# Local catalog edits

Overrides applied on top of the upstream catalog at publish time
(`tools/catalog.py publish`). All optional:

- `v2/<titleId>.json`: replacement mobile/v2 title file
- `v2-index/<titleId>.json`: index entry override (merged fields)
- `v1-stats/<titleId>.json`: replacement/additional trimmed stats bundle
  (`{titleId, revision, template?, stats}`)

Edits always win over upstream syncs. An edit that changes a title file
gets a fresh content-addressed path, sha256 and size automatically.
- `order/<titleId>.json`: true unlock order source (achievement IDs and
  names in unlock sequence, with source note). Run
  `python tools/order.py apply` to validate it against the catalog payload
  and write the `order` field into `v2-index/<titleId>.json`; publish then
  carries it into the signed index. Titles without an order source have no
  `order` field and the app says unlock order is not available yet.
