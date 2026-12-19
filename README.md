# GWT Attention Auction

A small simulator of Global Workspace Theory. Five isolated cognitive modules
(Sentinel, Pragmatist, Skeptic, Empath, Explorer) each propose one thought per
tick and bid for attention. A deterministic gate picks exactly one winner, and
that thought becomes the broadcast every module sees. Losing thoughts stay
private.

A world model then answers the broadcast: it reports what happened, updates the
state of the scenario, and ends the run in success or failure. When a run ends,
an analyst model writes a report from the whole record, losing thoughts included.

## Scenarios

- Municipal Microgrid Heatwave Crisis
- Missing Hikers on Mount Calloway
- Canyon Wildfire Evacuation

Each has a briefing the modules read, hidden facts only the world model reads,
and three pre-baked shocks. You can also type in any outside event.

## Gate policies

Naive (highest bid), Habituation (recent winners tire), Novelty (repeats are
discounted) and Vickrey Credits (second-price auction on a credit budget).

## Run it

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run uvicorn server:app --reload
```

Then open http://127.0.0.1:8000.

Set at least one of these in the environment or in a `.env` file:

- `ANTHROPIC_API_KEY`
- `OPENROUTER_API_KEY_HACKATHON` or `OPENROUTER_API_KEY`
- `OLLAMA_BASE_URL` for local models (default `http://localhost:11434`)

## Batch studies

`batch.py` plays many runs without the dashboard and tabulates how they ended.

```bash
uv run python batch.py studies/models_by_seat.json --estimate   # run count and expected cost
uv run python batch.py studies/models_by_seat.json              # play the study, or resume it
uv run python batch.py studies/models_by_seat.json --summary    # tabulate what is on disk
```

Results go to `data/studies/<name>/`: `runs.jsonl`, `runs.csv` and one
transcript per run. A study file sets the scenarios, the gate policy, the
world model, the shocks, the repeats and a cost cap per run and per study.

Each run is also scored for shock capture, from its transcript: a shock is
captured if the winning thought took it up, blind if only a losing thought
did, and unnoticed if none did. A thought counts as noticing a shock when it
uses two or more words from the shock that nobody in the run had used before.
`--summary` scores older runs the same way.

## Tests

```bash
uv run pytest -q
```

Model calls are stubbed, so the tests need no keys and no network.

## Layout

| File | What it holds |
|---|---|
| `prompts.py` | Module, synthesizer, world and analyst prompts; the scenarios |
| `providers.py` | One async adapter for Anthropic, OpenRouter and Ollama |
| `engine.py` | Tick loop, attention gate, world step, telemetry, run archive |
| `server.py` | FastAPI endpoints and the SSE stream |
| `static/index.html` | The dashboard, plain HTML with inline CSS and JS |
| `batch.py` | Headless runner for studies in `studies/` |
| `test_gate.py` | Tests for the gate, isolation, the world, saved sessions and the batch runner |

Runs are saved to `data/session.json`, which is not committed.
