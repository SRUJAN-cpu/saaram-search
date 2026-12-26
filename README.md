# Saaram (ಸಾರ)

Srujan and Phani · Search for Agents · [saaram-search](https://github.com/SRUJAN-cpu/saaram-search)

Produck seeds the data. Our goal is to return the right passages while spending as little agent context as possible. One local FastAPI process exposes three POST routes. All currently return an explicit `unsupported` error. **Official smoke cannot pass until both real modules are integrated.**

## Start locally

Use Python 3.11+ and PowerShell. Clone after the approved foundation has been pushed. In this existing checkout, skip the first two lines.

```powershell
git clone https://github.com/SRUJAN-cpu/saaram-search.git
Set-Location saaram-search
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe server.py --port 8787
```

With the environment activated, use `python server.py --port 8787`. CLI overrides process `PORT`, then local `.env`, then 8787. No credentials needed. Loopback 127.0.0.1 and one worker are fixed. No reload, docs endpoint, fixture switch or public provider.

From a second PowerShell:

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8787/find -ContentType application/json -Body '{"contract":"agent-search/1","query":"indigo","role":null,"freshness":null}'
```

## Handoff after human approval

The initial checkout has no commits. Review every path, including the downloaded runner. After approval, one maintainer runs on main:

```powershell
git add -- .gitattributes .gitignore .env.example README.md AGENTS.md CLAUDE.md requirements.txt server.py app docs tests run-benchmark.sh
git diff --cached --check
git diff --cached --stat
git commit -m "Add Saaram shared search foundation"
git tag saaram-foundation
git push -u origin main
git push origin refs/tags/saaram-foundation
```

Each teammate fetches the agreed tag in their own clone and runs only their branch command. Keep the tag fixed.

```powershell
git fetch origin --tags
# Srujan
git switch -c feature/retrieval saaram-foundation
# Phani (separate clone)
git switch -c feature/context saaram-foundation
```

Read [ownership](AGENTS.md), [contract](docs/contract.md), [interfaces and safety](docs/architecture.md), [runner findings](docs/decisions.md) and [evaluation](docs/eval.md).
