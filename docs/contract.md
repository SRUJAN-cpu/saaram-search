# Saaram | Supplied guide

All routes are JSON POST over local HTTP at 127.0.0.1:8787 (or configured PORT), no redirects. All requests contain contract: "agent-search/1". Standard timeout is 20 seconds; designated large sources 60 seconds. Limits refer to serialized UTF-8 JSON bytes.

/find request: query string, role string or null, freshness null or {max_age_days: positive integer}; optional source {search_url: string}. Reply {results: [...]}; up to 10 ranked results with url HTTP(S), title string, date YYYY-MM-DD or null, trust number 0..1, why string <=300 characters. Empty results valid. Reply <=64 KiB.

/inspect request: url string, query string. Reply {outline: [...], warnings: [...]}; <=200 slices, each slice_id string length 1..200, kind section|table|chart, title string, tokens nonnegative integer. Reply <=64 KiB.

/open request: url string, slice_id string (from inspect for same URL). Reply {slice_id, kind, content, date, warnings}; echo ID, same kind enum, content string, date YYYY-MM-DD or null. Reply <=256 KiB.

Any request may include account object: username, password, login_url, cookie (all strings); use only on the supplied benchmark site and never log. Warnings in inspect/open always an array of {code, detail}, detail <=300 chars; codes login_required, not_found, outdated, injection, partial, other. Error instead of success: {error:{code,message}}, message string; codes unsupported, blocked, not_found, internal. Check runner for HTTP status-code expectations; do not assume extra fields.

## Provenance

Transcribed from the team's prompt. No separate organizer guide was present in the checkout. See [runner comparison](decisions.md).
