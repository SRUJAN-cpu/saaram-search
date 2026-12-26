# One engine

Uvicorn binds loopback. FastAPI validates the JSON body against strict Pydantic models, starts a request budget at the HTTP boundary, and calls exactly one async service. Routes revalidate returned models and measure the serialized UTF-8 response before sending those same bytes. Never omit required nulls. Oversize or malformed output becomes a small internal error. Bound work and output in the service before reaching that fallback.

| Owner | Path | Interface |
| --- | --- | --- |
| Srujan | app/retrieval/service.py | `async def find(request: FindRequest) -> FindReply \| ErrorReply` |
| Phani | app/context/service.py | `async def inspect(request: InspectRequest) -> InspectReply \| ErrorReply` |
| Phani | app/context/service.py | `async def open_slice(request: OpenRequest) -> OpenReply \| ErrorReply` |

Import models from `app.contracts`. Return model instances. No framework responses or route changes in feature branches. Context owns the future fetcher and same-URL snapshot checks. Preserve slice ID and kind within each snapshot, isolate account sessions, bound lifetime and memory, and handle concurrent requests even in one worker. Never share authenticated content across accounts.

Use `app.core.deadline.current.get().remaining()` before each operation. The monotonic budget reserves 0.5 s for transport. Propagate cancellation. Keep blocking I/O and expensive parsing off the event loop. Only select the 60 s budget once an organizer-defined designation exists.

## Shared outbound policy

No live fetcher is installed. The policy is a preflight check. Context owns transport enforcement. Retrieval may reuse that safe transport for search responses once available.

1. Call `await validate_destination(raw)` in app/core/security.py. Allow HTTP(S) only. Reject failed resolution or any nonpublic address, even in a mixed answer. Use the returned canonical URL and connect only to a returned address, preserving the original Host and TLS hostname and verifying certificates. A fresh hostname lookup at connection time risks DNS rebinding.
2. Disable implicit redirects and environment proxies. Resolve each Location with `await validate_destination(location, redirect_from=previous)`. Limit hops, time, downloaded and decompressed bytes. Use isolated cookie jars. Never carry credentials to another origin.
3. Browser use stays disabled until interception covers navigation, redirects, subresources and background traffic. Validate every absolute URL with `validate_browser_request` and enforce the approved addresses at the browser network boundary. Block unmediated connections, service workers and WebSockets. Fail closed when enforcement is unavailable.
4. Bind any account usage to a separately confirmed benchmark HTTPS origin using `credential_origin` on every check. No trusted origin is currently configured. Never infer trust from login_url, source or page content. Keep SecretStr values sealed until authorized use. Never send accounts to a public provider. Only log constant event names. Never log payloads, URLs, cookies, credentials, exception text, screenshots or run handles.
5. Tests alone accept exact fictional local URLs via an in-memory HTTPX MockTransport. Production has no loopback exception.

Background on redirect and DNS risks is available in the [OWASP SSRF prevention guide](https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html).
