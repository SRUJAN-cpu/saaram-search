# Context | Phani

## Done: `/inspect` and `/open`

- `app/context/fetch.py`: validated, IP-pinned GET. Checks every redirect, ignores proxies, keeps no cookies between hops, caps downloaded and decompressed bytes at 8 MiB. gzip only.
- `app/context/slicing.py`: sections by heading, data tables (merged cells repeated, long tables split with their header) and labelled charts.
- `app/context/service.py`: snapshots, ranking, warnings and replies.

## Decisions

- **Slice IDs** come from kind, title and content. They do not depend on the query, and an unchanged slice keeps its ID after the snapshot expires. A changed slice gives `not_found`.
- **Tokens** are UTF-8 bytes / 4, rounded up. An estimate, used everywhere.
- **Outline order** is best match for `query` first, then page order. Above 200 slices or 64 KiB, only the best matches are listed, with a `partial` warning.
- **Snapshots** live in memory for 15 minutes, up to 64 pages or about 64 MiB of text. Error pages are not kept.
- **HTTP 404/410** return a `not_found` warning, **401/403/407** a `login_required` warning, and other 4xx/5xx an `internal` error.
- **Injection** wording is flagged by pattern and kept exactly as written. Hidden text is left out, with a warning. Patterns miss reworded attacks and can flag an article quoting one.
- **`date`** is the modified date the page declares, else its published date, else null.
- **Accounts** are accepted but never used or sent, because no trusted origin is configured.
- **JavaScript** runs only when the page source suggests scripts add content. `app/context/render.py` answers every browser request through the pinned fetcher; the browser itself sits behind a dead proxy, so anything missed fails closed. Other sites can be read but not posted to. WebRTC, WebSockets, service workers, iframes and popups are off.
- **Charts**: exact values come from Chart.js and Highcharts. Other drawn charts give labels only, with a `partial` warning.
- **`outdated`** is raised only when the page itself says so. Written dates count only when labelled and unambiguous.
- **Next page** links on the same site are reported in a `partial` warning, not followed.
- **PDF** text is read with one section per page. Scanned PDFs have no text.

## Open

- Account login: needs the confirmed benchmark origin.
- Shared changes needing Srujan's agreement: `playwright` and `pypdf` in `requirements.txt`, and stub expectations in two tests (they fail on this branch until then). Without the packages, those features are skipped with a warning or an `unsupported` error.

## Setup

`python -m playwright install chromium` once, or set `CHROMIUM_PATH` to an installed Chrome.

## Evidence

Tests run offline with `python -m pytest -q`, including real-browser tests on invented pages. Not yet run: a live public page through the pinned fetcher, and `run-benchmark.sh` (needs a working `/find`).
