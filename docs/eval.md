# Evaluation

Run `python -m pytest -q` in the installed environment. Tests cover schema boundaries, nullable keys, real single-process startup via CLI and PORT, error envelopes, async routing, echoed IDs, UTF-8 caps, deadline cancellation, redaction and outbound destination checks. DNS examples use mocks or numeric IPs. The fictional corpus and search adapter live only in tests/conftest.py. No provider or benchmark calls occur.

After integration, replace the stub expectations in test_api.py and test_startup.py together. Retain independent contract checks. Track query relevance, useful passage coverage, bytes sent, token estimates and elapsed time per route on permitted examples. Never store private task content.

Official smoke cannot pass until real discovery, inspect and open work together. After integration only, with Bash, Node.js 22+, an activated Python environment and a free port, run `MODE=check ENGINE_CMD='python server.py --port "$PORT"' bash run-benchmark.sh`. The runner starts and stops the engine. Choose a supported QUERY if necessary. A smoke pass covers one path through the system.

Keep organizer passes, resume handles, private result links and authenticated data out of Git, logs and progress files. Practice and final require separate team authorization.
