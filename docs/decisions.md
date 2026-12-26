# Runner comparison and open decisions

The original checkout contained run-benchmark.sh and an empty directory named docs/contract.md. That directory was preserved as docs/contract.md.empty locally. The [supplied summary](contract.md) is the schema reference pending the full organizer guide.

| Evidence in run-benchmark.sh | Foundation decision |
| --- | --- |
| callEngine uses JSON POST, 127.0.0.1, PORT default 8787, rejects 3xx and parses other statuses without checking response.ok. | HTTP 200 for success and contract errors is a local choice. The separate benchmark API checks response.ok. Disable slash redirects. |
| limits are 65536, 65536 and 262144 bytes. Runner counts body chunks up to the smaller of route cap and call maxBytes. | Enforce route caps. A smaller remote limit is invisible to the engine unless separately documented. |
| checkEngine sends agent-search/1 and 20 s per call. play passes through timeoutMs and body from the organizer. | 60 s and how large sources are identified cannot be verified from the script. No extra request fields. |
| Smoke needs a first HTTP(S) result, first nonempty slice ID, warnings arrays and echoed ID with string content. It rejects every error. | Empty results remain contract-valid. Smoke is stricter on nonemptiness and checks only a subset of the schema. It cannot establish ranking, dates, warnings, counts, credentials, source semantics or full scoring rules. |

No direct contradiction found. Omitted account and source are allowed. Explicit null for either is rejected per the object-only wording. Invalid requests map to unsupported, policy blocks to blocked, unexpected failures and deadline expiry to internal. These mappings are local choices.

## Unresolved

- Srujan needs a permitted public search provider and the official search_url query and response semantics. Leave that string opaque.
- Both owners need Produck product integration details, site origin, credential flow, large-source designation and the full organizer guide. No credential assumptions.
- Confirm closing deadline and time zone with organizers. The runner contains no closing time.
- Human approval, first commit and publication must precede branching. No practice or final runs during foundation work.
