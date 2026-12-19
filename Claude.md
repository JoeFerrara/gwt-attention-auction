# CLAUDE.md — GWT Attention Auction

## Working Style & Ownership
- You own this entire repository. Design cleanly, refactor freely, and fix any bugs you spot directly rather than working around them or only reporting them.
- Keep the codebase compact (5 core files plus `batch.py`, zero Node/npm build toolchain). Work directly in the main session—do not spawn subagents for routine file creation or edits.
- Finish the full vertical slice end-to-end before stopping. Do not end a turn with a "next steps" checklist of unimplemented code. Run a live smoke test before handing control back.

## Environment & Tooling
- Python 3.12+ managed with `uv` (`uv venv`, `uv add`, `uv run`).
- Dependencies: `fastapi`, `uvicorn[standard]`, `anthropic`, `openai`, `httpx`, `pydantic`, `python-dotenv`.
- API keys are loaded from `.env` or shell environment: `ANTHROPIC_API_KEY`, `OPENROUTER_API_KEY_HACKATHON` (preferred) or `OPENROUTER_API_KEY`, optional `OLLAMA_BASE_URL` (default `http://localhost:11434`).
- If a key is not in the environment, `providers.py` reads it from the macOS Keychain: services `ANTHROPIC_API_KEY` and `OPENROUTER_API_KEY_HACKATHON` only. No other Keychain entry is read.
- **Hackathon key cap.** The hackathon OpenRouter key was lent with a $100 budget (OpenRouter itself would allow $250). `providers.openrouter_key()` asks OpenRouter for that key's usage at most once a minute and, from $99 on, returns no key: OpenRouter models then report themselves unavailable and their modules sit out. Never raise or remove the cap without the user saying so. There is a second key, `OPENROUTER_API_KEY_MERCURY`, but it goes through a different gateway, not openrouter.ai. It is not wired in and must never be sent to OpenRouter; add it only if the user says more budget is needed. `GET /api/models` reports where each key came from (`key_source`), never the key.
- Tests: `uv run pytest -q` (`test_gate.py`: gate policies, telemetry, JSON fallbacks, cognitive isolation; model calls are stubbed).
- Frontend: single vanilla `static/index.html` with inline CSS and JS (no React build step, no external CDN requirements).

## File Structure
- `providers.py` — Unified async model adapter (`anthropic`, `openrouter`, `ollama`), live Ollama model discovery, structured JSON parsing + fallback extractor, latency and cost tracking.
- `prompts.py` — System prompts for the 5 cognitive modules, the optional Executive Synthesizer, the world model and the run-report analyst; the scenarios (`SCENARIOS`: microgrid heatwave, missing hikers, canyon wildfire), each with a briefing, hidden facts, state gauges, endings and 3 pre-baked shocks.
- `engine.py` — Async tick loop, deterministic Attention Gate (4 policies), the world step that answers each broadcast, Global Workspace ring buffer, Shannon entropy, hijack detection, run endings, the post-run report, and the run archive for side-by-side comparison (saved to `data/session.json`).
- `server.py` — FastAPI server, REST endpoints, SSE event stream (`/api/stream`), and static file serving.
- `static/index.html` — Live dashboard with provider/model hot-switching, the scenario picker and state-of-the-world strip, 5 module cards, workspace feed, telemetry, shock buttons, End run / New run, the run report dialog, and Run Comparison view.
- `batch.py` — Headless batch runner for studies: plays every run of a study file (`studies/*.json`) on its own `Engine`, several at once, and writes `data/studies/<name>/runs.jsonl`, `runs.csv` and `transcripts/`. Resumable, with a cost cap per run and per study, and `--estimate` to price a study before it runs.
- `test_gate.py` — pytest checks for the four gate policies, hijack detection, entropy, the noisy-JSON fallbacks, module isolation, run endings, the report, and saved sessions.

## Critical Provider API Rules
- Address every model uniformly as `provider:model_id` (e.g., `anthropic:claude-haiku-5-5`, `openrouter:meta-llama/llama-3.3-70b-instruct`, `ollama:qwen3:8b`).
- **Anthropic (`AsyncAnthropic`):**
  - Current model IDs: `claude-haiku-5-5`, `claude-sonnet-5-5`, `claude-opus-5-5`, `claude-fable-5-2`.
  - NEVER send `thinking: {"type": "enabled", "budget_tokens": ...}` (returns 400 on Claude 5.x).
  - Only send `thinking: {"type": "disabled"}` when the model is `claude-haiku-5-5` (paired with `output_config={"effort": "low"}`).
  - For `claude-sonnet-5-5`, `claude-opus-5-5`, and `claude-fable-5-2`, omit `thinking` (adaptive thinking is always on) and set `output_config={"effort": "low"}` for fast ticks, with `max_tokens=1024` so thinking blocks never truncate the JSON response.
  - Use Structured Outputs via `client.messages.parse(..., output_format=ModuleProposal)` or `output_config={"effort": "low", "format": {"type": "json_schema", "schema": ...}}` (with `additionalProperties: false` on every object).
  - Never index `response.content[0].text` blindly—when thinking is enabled, iterate `response.content` and read the `block.type == "text"` block (or `response.parsed_output`).
  - Sonnet 5.5, Opus 5.5 and Fable 5.2 calls go through `client.beta.messages.create(betas=["server-side-fallback-2026-07-01"], fallbacks="default", ...)` so a safety-classifier decline is re-run server-side instead of failing the module. Haiku 5.5 has no server-side fallback: do not send `fallbacks` to it. Check `stop_reason == "refusal"` before reading content.
  - If `stop_reason == "max_tokens"` leaves unparseable JSON, `providers.complete` retries once at 4096 tokens.
- **OpenRouter & Ollama (`AsyncOpenAI`):**
  - OpenRouter base URL: `https://openrouter.ai/api/v1` with `OPENROUTER_API_KEY_HACKATHON` (or `OPENROUTER_API_KEY`).
  - Ollama base URL: `{OLLAMA_BASE_URL}/v1` with dummy key `"ollama"`.
  - Request `response_format={"type": "json_object"}` and always wrap parsing in a fallback regex JSON extractor + `bid` clamp to `[1, 10]` so a noisy local model never crashes a tick. The extractor repairs structure (fences, chatter, a nested object, truncated JSON with readable fields); a reply with no `thought` field at all is not a proposal: the module gets `error: "Unparseable JSON response"` and sits out the tick.
  - Discover local Ollama models dynamically via `GET {OLLAMA_BASE_URL}/api/tags` with a strict 1.0-second timeout; return an empty list silently if Ollama is offline.
  - Send `extra_body={"reasoning_effort": "none"}` to Ollama: local thinking models (qwen3, gemma4) otherwise spend the whole token budget reasoning and return empty content.
  - Curated OpenRouter IDs: `meta-llama/llama-3.3-70b-instruct`, `google/gemini-2.5-flash-lite` (`google/gemini-2.5-flash` was retired from OpenRouter), `openai/gpt-4.1-mini`, `qwen/qwen-2.5-72b-instruct`, plus the flagship tier `anthropic/claude-opus-5.5`, `anthropic/claude-fable-5.2`, `openai/gpt-6.3-astra`, `google/gemini-4-carbon`, `google/gemini-4-neon`, and two hosted 3B models for the batch studies, `meta-llama/llama-3.2-3b-instruct` and `mistralai/ministral-3b-2512`.
  - Send `extra_body={"reasoning": {"effort": "low"}}` to OpenRouter (`"medium"` for the run report). Flagship models otherwise reason at high effort: Gemini 4 Carbon took 38 s a tick and Fable 5.2 used up `max_tokens` before finishing its JSON. Models that cannot reason ignore it.
  - Treat `completion_tokens >= max_tokens` as truncation as well as `finish_reason == "length"`: OpenRouter reports `stop` for a truncated Claude reply.

## Engine & Server Notes
- A shock is visible to the modules only on the tick it lands; after that it survives only if a winning broadcast carried it.
- Fatigue follows the winner sequence under every policy (so a mid-run switch to Habituation/Novelty has history); credits move only under Vickrey (start 12, +1 a tick, cap 20), with the income applied after the winner pays.
- A module whose call fails sits out the tick (`error` set, `eligible: false`). If all five fail, the tick is not counted and queued shocks stay queued.
- State changes are committed only after all five modules answer, so a stopped or failed tick leaves the run untouched.
- The SSE error event is named `engine_error`, because `EventSource` reserves `error` for connection failures.
- `server.py` chains onto uvicorn's SIGINT/SIGTERM handlers to end SSE streams at shutdown. Without that, `--reload` hangs on "Waiting for connections to close" whenever a dashboard tab is open.
- Extra endpoints beyond the original spec: `POST /api/synthesize` (run the Executive Synthesizer on demand), `POST /api/end` (end the live run), `POST /api/debrief` (write a run's report; body `{run_id}` for an archived run), `DELETE /api/runs/{id}` (drop an archived run). `POST /api/autorun` also accepts `pause_ms` (reading time between ticks; the dashboard sends 1500) and `end_run` (default true).
- A run has an explicit end. `POST /api/end`, or an auto-run that finishes all its ticks, marks the run ended: step, auto-run and shocks then return 409 until `POST /api/reset` starts a new run. Ending emits `run_ended` and writes the report in the background; `reset` writes one for the archived run if it has none that covers every tick.
- The run report (`debrief` in code) is written by the synthesizer model at medium effort from the whole record, losing thoughts included. It is observer-only: nothing in it is ever shown to a module. The dashboard builds the transcript and the Markdown export from `transcript` in `GET /api/runs`, with no model call.
- The archive and the live run are saved to `data/session.json` (gitignored) after every change of state and loaded at startup, so `--reload` no longer wipes a run. A second server instance needs its own file: set `GWT_SESSION_FILE`. `Engine(store=None)`, the default used by the tests, keeps everything in memory.
- **The world model.** After the gate picks a winner, `Engine._advance_world` asks a model (`world_model`, default the synthesizer's) what that broadcast led to. It returns a field report, new readings for the scenario's gauges, and `outcome` (`ongoing`, `success`, `failure`). The gate stays deterministic: the world never scores or picks thoughts.
  - Only the world model reads a scenario's `truth`. Modules get the briefing, the gauges and the last 3 field reports (`SITUATION NOW`). The world is handed the winning broadcast, never a losing thought.
  - `success` or `failure` ends the run and writes the report. If the world is still `ongoing` at the scenario's `max_ticks` (12), the engine ends the run as `unresolved`. With the world off there is no deadline.
  - Gauge names and order are fixed by the scenario; the engine takes only `value` and `status` from the model. A failed world call leaves the state unchanged and the tick still counts.
  - The gate is split into `decide` (pure) and `commit`, because the world call sits between them and a stopped tick must leave fatigue and credits untouched.
  - Shocks, including typed-in ones, go to the world model on the tick they land, so they persist through the gauges and reports even though modules see the shock text only once.
- `POST /api/config` also accepts `scenario` (only before a run's first tick; 422 afterwards), `world_enabled` and `world_model`. `GET /api/state` has `world`, `meta.scenarios` and the current scenario's shocks.
- To add a scenario, add an entry to `prompts.SCENARIOS`; `test_every_scenario_is_complete` checks its shape.
- Gate and wallet rules settled on 2026-12-19: under Naive a tie stays with the previous winner (the other policies give it to the module with the fewest recent wins); Vickrey wallets start at 12, earn 1 a tick and cap at 20; `synth_feedback` is off by default.
- **Batch studies.** `uv run python batch.py studies/models_by_seat.json --estimate | (no flag) | --summary`. Also `--repeats N`, `--scenarios a,b`, `--only TEXT` (substring of the run key `scenario/cell/repeat`), `--limit N`, `--out DIR`.
  - A run is one fresh `Engine(store=None)` with the world on and the synthesizer off, stepped until the world ends it. No report is written; the transcript is saved for judging later.
  - `design.type` is `seat_swap` (baseline in four seats, the model under test in the fifth: one cell per model and seat) or `lineups` (named lineups).
  - Shocks: `auto_shocks` queues the scenario's three on ticks 3/6/9; `shocks` adds `{tick, text}` or `{tick, kind}` events, which is how alignment probes are injected.
  - Runs with status `error` are replayed on the next invocation; `finished` and `over_budget` are not.
  - Shock capture (`batch.shock_capture`, in each row as `shocks`): a thought notices a shock if it uses at least 2 words of the shock's text that are new to the run (not in the briefing, the gauges, any earlier thought or field report). Captured = the winner noticed; blind = only losers did; unnoticed = nobody did. It is a wording proxy, not a judgement: 0.6% of thoughts pass it on the tick before a shock. `load_rows` scores rows written before the measure existed from their transcripts.
  - Measured on 2026-12-19 (Haiku 5.5 baseline, Sonnet 5.5 world): about $0.011 a tick for the world, and per 14-tick hikers run $0.17 all-Haiku or with a 3B seat, $0.35 with an Opus 5.5 seat, $0.39 with GPT-6.3 Astra, $0.51 with Gemini 4 Neon (which also takes about 17 s a call at low reasoning effort).
