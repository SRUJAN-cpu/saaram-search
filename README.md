# Saaram (ಸಾರ)

A search engine for AI agents. It returns the passage that answers the question, not a list of pages to read.

Built by Srujan and Phani (team Madmaxx) for Hack the Flame 2.0.

An agent pays for every word it reads. Saaram opens the pages itself, checks which ones hold the answer, and returns at most three results with short passages.

## How it works

One local FastAPI process has three POST routes:

| Route | What it returns |
| --- | --- |
| `/find` | The pages most likely to hold the answer, already opened and checked |
| `/inspect` | The sections and tables of one page that fit the question, with their size in tokens |
| `/open` | The exact passage or table rows |

- Candidates come from Tavily, Wikipedia and official addresses worked out from the question, such as court opinions, RFCs and Nobel Prize pages.
- It reads web pages, PDFs, long tables and pages that need a browser to load.
- Text on a page that gives orders to AI agents is flagged and never followed.
- Private network addresses are blocked. Account details go only to the site they belong to.

## Results

Best practice run on the Hack the Flame benchmark: **23 of 55** tasks, with a median of 635 tokens per task. No practice answers are stored in the engine.

## Run it

You need Python 3.11 or newer and a [Tavily](https://tavily.com) API key.

```bash
git clone https://github.com/SRUJAN-cpu/saaram-search.git
cd saaram-search
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m playwright install chromium
echo "TAVILY_API_KEY=your-key" >> .env
python server.py --port 8787
```

Ask it something from a second terminal:

```bash
curl -s http://127.0.0.1:8787/find -H "Content-Type: application/json" \
  -d '{"contract":"agent-search/1","query":"Costco fiscal 2021 10-K total assets","role":null,"freshness":null}'
```

The server listens on 127.0.0.1 only. `.env` is ignored by git, so your key stays on your computer.

## Tests

```bash
python -m pytest -q
```

Leave `TAVILY_API_KEY` unset while testing. The tests use no live search.

## More

[Contract](docs/contract.md) · [Architecture and safety](docs/architecture.md) · [Decisions](docs/decisions.md) · [Evaluation](docs/eval.md) · [Contributors](CONTRIBUTORS.md)
