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
- **Accounts** are used only when the page and its `login_url` share one origin of the form `https://<site>-<token>.sites.hack.produck.dev`, as the organiser's guide describes (`app/context/account.py`). Login fills the site's own form. Cookies go to that origin only, and the browser never sees them. Pages read with an account are stored under a per-account key. Nothing is logged. A refused login gives a `login_required` warning and is not retried for a minute.
- **JavaScript** runs only when the page source suggests scripts add content. `app/context/render.py` answers every browser request through the pinned fetcher; the browser itself sits behind a dead proxy, so anything missed fails closed. Other sites can be read but not posted to. WebRTC, WebSockets, service workers, iframes and popups are off. Endless-scroll pages are scrolled until they stop growing or time runs out, which gives a `partial` warning.
- **Outlines are short.** `/inspect` lists at most two slices of a long page, best first. A page of up to 380 tokens is one slice (`page-...`). A long slice is offered as an exact excerpt of about 200 tokens chosen for the query. Its ID is the slice ID plus line numbers (`table-1a2b~0-2.7`), so `/open` can rebuild it without state, and the whole slice still opens under its plain ID.
- **Orders to AI agents** in a page's text are left out and reported with an `injection` warning. An order that the page quotes or reports stays.
- **"As of" dates** in a query pick the table rows of that time.
- **Tables** keep the short lines above them (name, units). Columns that only hold a currency sign or bracket are folded into their figures.
- **Failed name lookups** are tried three times and reported as `internal`, not `blocked`.
- **Charts**: exact values come from Chart.js and Highcharts. Other drawn charts give labels only, with a `partial` warning.
- **`outdated`** is raised only when the page itself says so. Written dates count only when labelled and unambiguous.
- **Next page** links on the same site are reported in a `partial` warning, not followed.
- **PDF** text is read with one section per page. Scanned PDFs have no text.

## Open

- Logins that need JavaScript, and `cookie` values that are not in `name=value` form. The guide does not define the cookie format.
- The guide now starts runs with `TEAM_NAME` and `EMAIL`; the runner in this repo still asks for `PASS`, so it needs a fresh download.

## Setup

`playwright` and `pypdf` are in `requirements.txt` (agreed with Srujan). Without them, those features are skipped with a warning or an `unsupported` error.

`python -m playwright install chromium` once, or set `CHROMIUM_PATH` to an installed Chrome.

## Evidence

Tests run offline with `python -m pytest -q`, including real-browser tests on invented pages. Run live on 26 Dec from a Mac on an IPv6 mobile network: a Wikipedia article in 1.3 s and two JavaScript pages in 6 to 7 s. Not yet run: a login on a real test site, and `run-benchmark.sh` (needs a working `/find`).
