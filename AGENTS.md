# Saaram team agreement

Read docs/contract.md, docs/decisions.md and docs/architecture.md before editing. Preserve the downloaded runner unchanged. Keep one loopback service and a single worker. No hardcoded task answers or production fixtures.

- Srujan owns feature/retrieval, app/retrieval/, tests/retrieval/ and docs/retrieval-progress.md.
- Phani owns feature/context, app/context/, tests/context/ and docs/context-progress.md, including the actual safe fetcher and snapshot lifecycle.
- Start both branches at the approved saaram-foundation tag. Agree together on changes to shared models, routes, core policy, dependencies and integration tests. Land shared changes once on main and sync both branches.
- Update only your own progress file with decisions, blockers and local test evidence. Coordinate interface changes before implementation.
- Run `python -m pytest -q` before handoff. Follow the outbound policy. Never log credentials or commit secrets. No practice or final without explicit authorization.
