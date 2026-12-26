# Retrieval | Srujan

## Public discovery

Set TAVILY_API_KEY in the server environment or the ignored root .env file. The adapter reads it at request time. Run tests with that variable unset in the test process so the shared route tests never spend public search credits. The Tavily tests supply a dummy key and mock DNS and HTTPX.

Discovery uses Tavily only when source is absent. Any supplied source, including an empty search_url, selects the benchmark slot. The seeded provider uses a request-scoped account binding and the context module's site-specific session rules. Tavily never receives that account. No provider fallback or secondary search.

[Tavily Search](https://docs.tavily.com/documentation/api-reference/endpoint/search) receives the discovery query, basic depth, max_results 20, include_raw_content false, include_answer false and include_published_date true. HTTPX pins a validated address with the original Host and TLS hostname. Redirects and environment proxies are disabled. The timeout is the smaller of ten seconds and the remaining request budget. Allow at most 1 MiB of identity-encoded response data. No retries.

Discovery keeps the provider order and original SearchCandidate.relevance_score. Skip malformed entries and fail if a nonempty response has no usable entries. A successful empty search yields empty results. Nonempty candidates pass through the baseline ranker.

Missing key or unavailable provider returns unsupported. Destination denials, redirects and authentication denials return blocked. Timeouts, rate limits, other service failures and malformed responses return internal without upstream details.

## Reading pages before listing them

/find reads up to 10 leading candidates within 7 seconds, drops pages that refuse access and orders the rest by how well their own text answers the query. It lists at most 3 with short reasons, because every byte counts as reply tokens. Pages read here are cached, so /inspect is quick. Official hosts are preferred, social and homework sites are pushed down, and for a court case the ruling itself comes before pages about it. Wikipedia search is a second, optional public source. It is skipped for filings, rulings, release notes and pricing. For a cited US ruling, the places that publish its text are worked out from the citation and read like any other candidate. Pages that sell rankings for a commission or say they are out of date are pushed down; first-hand tests move up when a test is asked for.

## Seeded discovery

First live run, 26 Dec: the supplied page has a GET form with one text field. Its results are on sister sites of the same run, <site>-<token>.sites.hack.produck.dev with the same token, so candidates may come from any site with that token and from nowhere else. Results carry a date in a time element, which is used. A form without a method is submitted as GET, the HTML default.

The [organizer guide](https://hack.produck.dev/flame/benchmark/#contract) identifies the test sites and supplied search URL. It does not specify a parameter name, submission method or response schema. The cases below describe supported fixtures. Actual site compatibility is pending an authorized URL.

- Read the supplied HTTPS test-site URL directly. Never append a guessed parameter, probe paths, or fall back to public search. Use context DNS checks, address pinning, body limits and session handling. Search targets and redirects stay on the supplied origin.
- HTML submission requires a GET or POST form, a search control or search form, and one identifiable named input. Keep hidden fields. POST uses URL-encoded forms. A direct HTML listing can supply links without another submission.
- A limited [OpenAPI 3](https://spec.openapis.org/oas/v3.1.0.html#operation-object) description at the supplied URL can declare a single search operation (operationId search), a literal path and either one string query parameter for GET or one string property in a JSON object for POST. No server overrides, references or undocumented action fields. No specification URL is guessed.
- JSON listing fixtures contain an array or a results array of URL records with optional title and snippet. Search term coverage supplies local relevance. Unknown JSON shapes fail without probing. JavaScript-only interfaces and undeclared form methods cannot be submitted automatically.
- For authorized validation, compare the actual interface with these cases, check the returned document URL through inspect and open, and record only redacted observations. No live benchmark call has been made.

## Baseline ranking

Set SAARAM_RANKING_JSON in the server environment or local .env to override the defaults. This example uses default weights and a sample host override.

    SAARAM_RANKING_JSON='{"authority_weight":0.2,"freshness_weight":0.1,"role_title_weight":0.12,"role_snippet_weight":0.08,"role_passage_weight":0.24,"recent_days":90,"authority_by_host":{"docs.example.org":0.8}}'

The override map is empty by default. Use lowercase exact hostnames. Weights and ratings must be in [0, 1]. A zero weight disables that adjustment. Invalid settings fail validation before provider calls.

1. Preserve provider relevance, using reciprocal provider position for missing scores. Add authority_weight × (trust − 0.5) and freshness_weight × age signal. Ties retain provider order.
2. Trust is a source heuristic. Exact host overrides take precedence. The default .gov and .edu rating is 0.65, with 0.5 for other hosts. A domain rating cannot verify individual documents. Explanations give the rating basis, provider evidence and date status. Query-term overlap is descriptive only.
3. Use only complete provider-reported dates. Tavily estimates publication or update time. Invalid or missing dates stay null. Never infer dates from URLs, titles, snippets or retrieval time.
4. Treat max_age_days as a soft preference. Use recent_days for explicit recent-language queries without a window. Compare with UTC today. Within the window counts +1, outside counts −1. Unknown and future dates count zero. Ordinary queries without a window and explicit historical requests get no adjustment. Historical detection uses past years and English cues such as archived, version and as of. These cues take precedence over an age window.
5. Compare URLs without tracking parameters, ordinary fragments or default ports. Preserve other query parameters, hash routes and path case. Collapse matching normalized titles and snippets of at least 80 characters when dates match. Keep the strongest original result. Use the host for missing titles and cap displayed titles at 512 characters. Return up to ten results within 64 KiB of serialized UTF-8 JSON, skipping oversized entries without rewriting URLs.

## Role-aware retrieval

The query stays intact in FindRequest. Discovery derives one primary query. Known roles map to up to two information needs, with at most four added hint words. Role descriptions can also activate a need by describing two distinct aspects of a decision. Unknown roles retain the literal fallback. Null and blank roles do not enrich the query. Existing public secondary sources and the ten-page verification ceiling are unchanged. Seeded discovery remains isolated.

The local rules cover costs, integration constraints, access controls, privacy, contract obligations, purchasing, reliability and troubleshooting. Each need has independent groups of cues. Two groups saturate the score. Repeating a single cue cannot do that. Known-role scoring uses the substance of the decision instead of requiring a job title. This is a small rule-based vocabulary and can miss unfamiliar roles, paraphrases and other languages.

SAARAM_RANKING_JSON accepts role_title_weight (0.12), role_snippet_weight (0.08) and role_passage_weight (0.24). Setting all three to zero disables those bonuses. Page checks use the subject separately from discovery hints. They consider the best excerpt and up to eight short section samples already in memory, rewarding the strongest individual section only on a subject match. Trust stays separate. No additional paid requests or remote models.

## Offline retrieval improvements

Multi-part questions reserve space for missing query terms before the ten-page cutoff and again using read passages before returning at most three results. Verification carries forward role evidence, uses declared page dates when available, and keeps historical requests exempt from age penalties. Short pages can qualify when they contain direct evidence. Unread pages are labelled as listings.

The supplied score showed 0/4 on roles. No individual run traces were available. These are offline reproductions, not a measured benchmark improvement. Six of ten indirect-role cases initially failed and all ten now pass. All 134 retrieval tests and 267 repository tests passed on the revised code. No practice, final or live searches were run.

A local microbenchmark used 20 invented listings and ten synthetic eight-section pages. Across 50 timed samples after warmup, median ranking plus role scoring was 1.66 ms without a role and 15.44 ms for a finance role. This excludes network, parsing and general page verification.

To review an existing practice attempt, open the private result link locally in the original terminal. Record only redacted task IDs, grade reasons and token counts. Never share the address bar, run key, raw prompts or account data.

## Verification

Seeded discovery passed 20 offline cases including the full find, inspect and open chain, explicit GET and POST, session isolation, malformed interfaces and off-site destinations. All 92 retrieval tests passed.

Offline role tests use identical candidate pools for each pair of roles across orchard irrigation, museum lighting and software releases. Tests also cover exact null-role output, provider isolation, Unicode, missing provider scores and weight overrides. All 72 retrieval tests and 124 total tests passed. No live search was made.

Baseline ranking passed 58 retrieval tests and 110 tests overall. Coverage includes fictional corpus HTTP requests, mock Tavily results, deduplication, historical queries, explicit age windows, independent trust, missing dates and UTF-8 limits. No live API or benchmark runs in this step.

The fictional adapter remains test-only. Both slots have fixture coverage. Produck personal workflow search found no match, network workflow search returned HTTP 503 capture_only and theme draw was unavailable. No further retries.

Shared startup tests previously showed intermittent httpx.ConnectTimeout. Coordinate any retry adjustment on main.

## After practice run 4 (17 of 55)

- An "as of" day only means "newest version up to that day" when the query is about releases or versions.
- Official means the project's own host (`ruby-lang`, `djangoproject`), not any host that starts with a query word.
- Drafts, numbered mirrors, other languages, documentation of other versions and reports of another year rank lower.
- `citations.py` adds the page where a well-known project lists its own releases. It holds addresses only, no answers.
- Wikipedia is also searched for the name in the query, and titles that share no word with it are dropped.
