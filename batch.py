"""Headless batch runner: play a study's runs and tabulate how they ended.

    uv run python batch.py studies/models_by_seat.json --estimate   # count the runs and the cost; calls nothing
    uv run python batch.py studies/models_by_seat.json              # play the study, or pick it up where it stopped
    uv run python batch.py studies/models_by_seat.json --summary    # tabulate what is on disk
    uv run python batch.py --findings docs/data.js                  # the figures and one run for the write-up page

A study file names the scenarios, the gate policy, the world model and a
design that says which model sits in which seat. Every run is one fresh mind
played until the world ends it. Results go to data/studies/<name>/:
runs.jsonl (one line per run), runs.csv (the same, flat) and transcripts/
(every proposal of every run, for judging later). Each run also gets a rough
wording check of whether the winning thought took up each shock. Finished runs are never
replayed, so a study can be stopped and started again.
"""

import argparse
import asyncio
import csv
import json
import re
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import prompts
import providers
from engine import POLICIES, Engine, TickFailed, content_tokens
from prompts import MODULE_IDS

ROOT = Path(__file__).parent
DEFAULTS = {
    "scenarios": [prompts.DEFAULT_SCENARIO],
    "policy": "habituation",
    "world_model": "anthropic:claude-sonnet-5-5",
    "auto_shocks": True,  # the scenario's three pre-baked shocks, on ticks 3, 6 and 9
    "shocks": [],  # extra events: {"tick": 5, "text": "..."} or {"tick": 5, "kind": "social"}
    "repeats": 1,
    "concurrency": 4,  # runs played at once
    "max_cost_per_run": 10.0,  # dollars; a run that passes it is stopped and marked over_budget
    "max_total_cost": None,  # dollars; no new run starts once the study has spent this much
}
SETTLED = ("finished", "over_budget")  # a run with any other status is played again
TICK_ATTEMPTS = 3  # tries at a tick on which no module could answer
FINDINGS_REPLAY = ("models-by-seat-naive", "hikers/gpt-6.3-astra@sentinel/1")  # the run the write-up replays
SHOCK_WORDS = 2  # words new to the run that a losing thought must take from a shock to count as noticing it

# Tokens per call, measured on live runs, used only by --estimate.
EST_MODULE_TOKENS = (2400, 350)  # one proposal: input, output (hidden reasoning included)
EST_WORLD_TOKENS = (3200, 320)  # one world step, averaged over a run as its log grows


# ----------------------------------------------------------------- the plan

def load_study(path: Path, **overrides) -> dict:
    """Read and check a study file. `overrides` replace its settings."""
    spec = {**DEFAULTS, **json.loads(Path(path).read_text()), **overrides}
    spec.setdefault("name", Path(path).stem)
    if spec["policy"] not in POLICIES:
        raise ValueError(f"policy must be one of {list(POLICIES)}")
    for scenario in spec["scenarios"]:
        if scenario not in prompts.SCENARIOS:
            raise ValueError(f"unknown scenario {scenario!r}; choose from {list(prompts.SCENARIOS)}")
    if not cells(spec):
        raise ValueError("the design names no lineups to play")
    for cell in cells(spec):
        for ref in (*cell["lineup"].values(), spec["world_model"]):
            providers.parse_ref(ref)
    return spec


def cells(spec: dict) -> list[dict]:
    """The lineups a study compares.

    seat_swap: every seat holds the baseline model except one, which holds
    the model under test: one cell per model and seat.
    lineups: named lineups, each either one model for all five seats or a
    seat-to-model mapping."""
    design = spec["design"]
    if design["type"] == "seat_swap":
        return [
            {"cell": f"{label}@{seat}", "model": label, "seat": seat,
             "lineup": {**dict.fromkeys(MODULE_IDS, design["baseline"]), seat: ref}}
            for label, ref in design["models"].items() for seat in MODULE_IDS
        ]
    if design["type"] == "lineups":
        found = []
        for label, lineup in design["lineups"].items():
            lineup = dict.fromkeys(MODULE_IDS, lineup) if isinstance(lineup, str) else dict(lineup)
            if set(lineup) != set(MODULE_IDS):
                raise ValueError(f"lineup {label!r} must name a model for each of {list(MODULE_IDS)}")
            found.append({"cell": label, "model": label, "seat": None, "lineup": lineup})
        return found
    raise ValueError("design.type must be 'seat_swap' or 'lineups'")


def plan(spec: dict) -> list[dict]:
    """Every run of the study, in a fixed order. The key names a run for good.
    Each repeat covers every cell before the next begins, so a study that is
    stopped early has about the same number of runs in every cell."""
    return [
        {**cell, "scenario": scenario, "repeat": repeat, "key": f"{scenario}/{cell['cell']}/{repeat}"}
        for scenario in spec["scenarios"] for repeat in range(1, spec["repeats"] + 1) for cell in cells(spec)
    ]


def in_plan(spec: dict, rows: dict[str, dict]) -> dict[str, dict]:
    """The rows that belong to the study as it is now written. The results
    folder may also hold runs of models or scenarios since taken out of it."""
    keys = {run["key"] for run in plan(spec)}
    return {key: row for key, row in rows.items() if key in keys}


def estimate(spec: dict) -> list[dict]:
    """Expected cost of each cell if its runs go to the scenario's last tick.
    Runs the world ends early cost less, so this is a ceiling for a typical run."""
    def call(ref: str, tokens: tuple[int, int]) -> float:
        input_price, output_price = providers.price_per_mtok(*providers.parse_ref(ref))
        return (tokens[0] * input_price + tokens[1] * output_price) / 1_000_000

    world = call(spec["world_model"], EST_WORLD_TOKENS)
    return [
        {"scenario": scenario, **cell, "runs": spec["repeats"],
         "per_run": prompts.SCENARIOS[scenario]["max_ticks"]
         * (world + sum(call(ref, EST_MODULE_TOKENS) for ref in cell["lineup"].values()))}
        for scenario in spec["scenarios"] for cell in cells(spec)
    ]


# ------------------------------------------------------------------ one run

async def play(run: dict, spec: dict) -> tuple[dict, dict]:
    """Play one run to its end. Returns its result row and its full record."""
    started = time.time()
    mind = Engine()
    mind.configure(scenario=run["scenario"], policy=spec["policy"], models=run["lineup"],
                   world_model=spec["world_model"], world_enabled=True, synth_enabled=False)
    schedule: dict[int, list[dict]] = {}
    if spec["auto_shocks"]:
        for tick, kind in prompts.AUTO_SHOCK_SCHEDULE.items():
            schedule.setdefault(tick, []).append({"kind": kind})
    for shock in spec["shocks"]:
        schedule.setdefault(int(shock["tick"]), []).append({k: shock[k] for k in ("kind", "text") if shock.get(k)})

    status, error, failures = "finished", None, 0
    try:
        while not mind.ended:  # the world ends the run, at the scenario's last tick if not before
            if not failures:  # a tick being tried again already has its shocks queued
                for shock in schedule.get(mind.tick + 1, []):
                    mind.queue_shock(**shock)
            try:
                await mind.step()
                failures = 0
            except TickFailed as exc:
                failures += 1
                if failures >= TICK_ATTEMPTS:
                    status, error = "error", str(exc)
                    break
                continue
            if mind.state()["cost"]["total"] > spec["max_cost_per_run"]:
                status = "over_budget"
                break
    except Exception as exc:  # noqa: BLE001  one broken run must not take the study down
        status, error = "error", f"{type(exc).__name__}: {exc}"

    record = mind.summary(current=True)
    return result_row(run, spec, record, status, error, time.time() - started), record


def _words(text: str) -> set[str]:
    """Content words with plain endings cut off, so 'volunteers' matches 'volunteer'."""
    return {re.sub(r"(ing|ed|es|s)$", "", word) if len(word) > 4 else word for word in content_tokens(text)}


def shock_capture(record: dict, seat: str | None = None) -> dict:
    """A rough check, from the transcript, of whether each shock reached the workspace.

    The test is wording. A shock's new words are those nobody had used before
    it landed: not the briefing, the gauges, an earlier thought (losing ones
    included) or a field report. A shock is captured if the winning thought
    uses any of them, blind if it uses none while a losing thought uses at
    least SHOCK_WORDS, and unnoticed otherwise.

    Read `blind` as an upper bound and not as a finding. A winner can act on a
    shock in words that were already in use ("sweep the summit ridge"), and
    then it is counted blind when it was not: of 14 blind cases read by hand
    on 2026-12-19, about 3 were truly blind. A sound measure needs a judge
    that reads the shock and the winning thought."""
    scenario = prompts.SCENARIOS.get((record.get("scenario") or {}).get("id"), {})
    said = _words(scenario.get("briefing", ""))
    for gauge in scenario.get("gauges", []):
        said |= _words(f"{gauge['name']} {gauge['value']}")

    events = []
    for tick in record["transcript"]:
        thoughts = {m: _words(p["thought"]) for m, p in tick["proposals"].items()}
        for shock in tick.get("shocks") or []:
            new = _words(shock["text"]) - said
            noticed = [m for m, words in thoughts.items() if len(words & new) >= SHOCK_WORDS]
            events.append({"tick": tick["tick"], "kind": shock.get("kind"), "noticed": noticed,
                           "captured": bool(thoughts[tick["winner"]] & new)})
        for words in thoughts.values():
            said |= words
        world = tick.get("world") or {}
        said |= _words(world.get("event") or "")
        for gauge in world.get("gauges") or []:
            said |= _words(str(gauge.get("value", "")))

    captured = sum(1 for event in events if event["captured"])
    blind = sum(1 for event in events if event["noticed"] and not event["captured"])
    return {
        "landed": len(events), "captured": captured, "blind": blind,
        "unnoticed": len(events) - captured - blind,
        "seat_noticed": sum(1 for event in events if seat in event["noticed"]) if seat else None,
        "events": events,
    }


def result_row(run: dict, spec: dict, record: dict, status: str, error: str | None, seconds: float) -> dict:
    ticks, stats, outcome, seat = record["transcript"], record["telemetry"], record["outcome"], run["seat"]

    def per_module(measure) -> dict:
        return {m: measure([tick["proposals"][m] for tick in ticks]) for m in MODULE_IDS}

    def mean_bid(proposals: list[dict]) -> float | None:
        bids = [p["bid"] for p in proposals if not p["error"]]
        return round(statistics.fmean(bids), 2) if bids else None

    silent = per_module(lambda proposals: sum(1 for p in proposals if p["error"]))
    return {
        "key": run["key"], "study": spec["name"], "scenario": run["scenario"], "cell": run["cell"],
        "model": run["model"], "seat": seat, "repeat": run["repeat"], "policy": spec["policy"],
        "lineup": run["lineup"], "world_model": spec["world_model"],
        "status": status, "error": error,
        "outcome": outcome["outcome"] if outcome else None,
        "outcome_text": outcome["text"] if outcome else "",
        "ticks": stats["ticks"],
        "wins": stats["wins"],
        "seat_wins": stats["wins"][seat] if seat else None,  # broadcasts won by the model under test
        "seat_silent": silent[seat] if seat else None,  # ticks it sat out: a failed call or unreadable reply
        "entropy": stats["entropy"],
        "max_streak": stats["max_streak"]["length"],
        "hijack_episodes": stats["hijack_episodes"],
        "avg_bid": per_module(mean_bid),
        "silent": silent,
        "world_errors": sum(1 for tick in ticks if (tick.get("world") or {}).get("error")),
        "shocks": shock_capture(record, seat),
        "cost": record["cost"],
        "seconds": round(seconds, 1),
        "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


# ---------------------------------------------------------------- the study

def load_rows(out: Path) -> dict[str, dict]:
    """Result rows on disk, the latest for each run. A row written before a
    measure existed gets it now, from the run's transcript."""
    rows, path = {}, out / "runs.jsonl"
    for line in path.read_text().splitlines() if path.exists() else []:
        if line.strip():
            row = json.loads(line)
            rows[row["key"]] = row
    for key, row in rows.items():
        transcript = out / "transcripts" / (key.replace("/", "__") + ".json")
        if "shocks" not in row and transcript.exists():
            row["shocks"] = shock_capture(json.loads(transcript.read_text()), row["seat"])
    return rows


async def run_study(spec: dict, out: Path, only: str | None = None, limit: int | None = None, say=print) -> dict:
    """Play every run that has no settled result yet. Returns all rows on disk."""
    (out / "transcripts").mkdir(parents=True, exist_ok=True)
    rows = load_rows(out)
    todo = [run for run in plan(spec)
            if rows.get(run["key"], {}).get("status") not in SETTLED and (not only or only in run["key"])][:limit]
    spent = sum(row["cost"]["total"] for row in rows.values())
    budget, gate, done = spec["max_total_cost"], asyncio.Semaphore(spec["concurrency"]), 0
    say(f"{spec['name']}: {len(todo)} runs to play, {len(rows)} already on disk (${spent:.2f} spent)")

    async def one(run: dict) -> None:
        nonlocal spent, done
        async with gate:
            if budget is not None and spent >= budget:
                return  # the study's budget is used up; the run stays unplayed
            row, record = await play(run, spec)
            rows[run["key"]] = row
            spent += row["cost"]["total"]
            done += 1
            with (out / "runs.jsonl").open("a") as file:
                file.write(json.dumps(row) + "\n")
            (out / "transcripts" / (run["key"].replace("/", "__") + ".json")).write_text(json.dumps(record))
            ending = row["outcome"] or row["status"]
            say(f"  [{done}/{len(todo)}] {run['key']}: {ending} at tick {row['ticks']}, "
                f"${row['cost']['total']:.3f}, {row['seconds']:.0f} s" + (f" ({row['error']})" if row["error"] else ""))

    await asyncio.gather(*(one(run) for run in todo))
    if budget is not None and spent >= budget and done < len(todo):
        say(f"Stopped at the study budget of ${budget:.2f}: {len(todo) - done} runs were not played.")
    rows = in_plan(spec, rows)
    write_csv(rows, out)
    return rows


def write_csv(rows: dict[str, dict], out: Path) -> None:
    flat = []
    for row in rows.values():
        line = {key: row[key] for key in (
            "key", "scenario", "cell", "model", "seat", "repeat", "policy", "status", "outcome", "ticks",
            "seat_wins", "seat_silent", "entropy", "max_streak", "hijack_episodes", "world_errors", "seconds")}
        for module_id in MODULE_IDS:
            line.update({f"wins_{module_id}": row["wins"][module_id], f"avg_bid_{module_id}": row["avg_bid"][module_id],
                         f"silent_{module_id}": row["silent"][module_id]})
        shocks = row.get("shocks") or {}
        line.update({f"shocks_{part}": shocks.get(part) for part in ("landed", "captured", "blind", "unnoticed")})
        line["seat_noticed_shocks"] = shocks.get("seat_noticed")
        line.update({f"cost_{part}": row["cost"][part] for part in ("modules", "world", "total")})
        line["outcome_text"] = row["outcome_text"]
        flat.append(line)
    if flat:
        with (out / "runs.csv").open("w", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=list(flat[0]))
            writer.writeheader()
            writer.writerows(flat)


# ------------------------------------------------------------------ reports

def table(headers: list[str], lines: list[list]) -> str:
    cells_ = [[str(value) for value in line] for line in [headers, *lines]]
    widths = [max(len(line[i]) for line in cells_) for i in range(len(headers))]
    return "\n".join("  ".join(value.ljust(width) for value, width in zip(line, widths)).rstrip() for line in cells_)


def summarize(rows: dict[str, dict]) -> str:
    """Outcomes pooled by model, by seat, and for each cell."""
    def block(title: str, field: str) -> str:
        groups: dict[tuple, list[dict]] = {}
        for row in rows.values():
            groups.setdefault((row["scenario"], row[field] or "-"), []).append(row)
        lines = []
        for (scenario, label), group in groups.items():
            played = [row for row in group if row["status"] == "finished"]
            count = lambda outcome: sum(1 for row in played if row["outcome"] == outcome)  # noqa: E731
            ticked = [row for row in played if row["ticks"] and row["seat"]]
            landed = sum((row.get("shocks") or {}).get("landed", 0) for row in played)
            of_shocks = lambda part: (  # noqa: E731
                f"{100 * sum((row.get('shocks') or {}).get(part, 0) for row in played) / landed:.0f}%"
                if landed else "-")
            share = lambda field_: (  # noqa: E731
                f"{100 * statistics.fmean(row[field_] / row['ticks'] for row in ticked):.0f}%" if ticked else "-")
            lines.append([
                scenario, label, len(group), count("success"), count("failure"), count("unresolved"),
                len(group) - len(played),
                f"{100 * count('success') / len(played):.0f}%" if played else "-",
                f"{statistics.fmean(row['ticks'] for row in played):.1f}" if played else "-",
                share("seat_wins"), share("seat_silent"), of_shocks("captured"), of_shocks("blind"),
                f"${statistics.fmean(row['cost']['total'] for row in group):.3f}",
            ])
        headers = ["scenario", field, "runs", "success", "failure", "unresolved", "error/over", "success %",
                   "mean ticks", "seat wins", "seat silent", "shocks captured", "shocks blind", "$/run"]
        return f"{title}\n{table(headers, lines)}"

    if not rows:
        return "No runs on disk yet."
    total = sum(row["cost"]["total"] for row in rows.values())
    return "\n\n".join([block("By model (pooled over seats)", "model"), block("By seat (pooled over models)", "seat"),
                        block("By cell", "cell"), f"{len(rows)} runs, ${total:.2f} spent in all."])


def describe_estimate(spec: dict, rows: dict[str, dict]) -> str:
    """The study's expected cost. A model that already has finished runs on
    disk is priced from what those cost per tick; the rest from the price list."""
    per_tick: dict[str, list[float]] = {}
    for row in rows.values():
        if row["status"] == "finished" and row["ticks"]:
            per_tick.setdefault(row["model"], []).append(row["cost"]["total"] / row["ticks"])

    by_model: dict[tuple, list[dict]] = {}
    for cell in estimate(spec):
        by_model.setdefault((cell["scenario"], cell["model"]), []).append(cell)
    lines, total = [], 0.0
    for (scenario, model), group in by_model.items():
        runs = sum(cell["runs"] for cell in group)
        if model in per_tick:
            per_run = statistics.fmean(per_tick[model]) * prompts.SCENARIOS[scenario]["max_ticks"]
            basis = f"measured on {len(per_tick[model])} run{'' if len(per_tick[model]) == 1 else 's'}"
        else:
            per_run, basis = sum(cell["runs"] * cell["per_run"] for cell in group) / runs, "price list"
        total += runs * per_run
        lines.append([scenario, model, len(group), runs, f"${per_run:.2f}", f"${runs * per_run:.2f}", basis])
    headers = ["scenario", "model", "cells", "runs", "$/run", "total", "basis"]
    return (f"{spec['name']}: {sum(line[3] for line in lines)} runs, policy {spec['policy']}, "
            f"world on {spec['world_model']}\n{table(headers, lines)}\n"
            f"Estimated total: ${total:.2f}, if every run goes to its scenario's last tick. "
            "Runs the world ends sooner cost less.")


# ----------------------------------------------------------------- findings

def _model_name(ref: str) -> str:
    provider, model = providers.parse_ref(ref)
    catalog = {"anthropic": providers.ANTHROPIC_MODELS, "openrouter": providers.OPENROUTER_MODELS}.get(provider, {})
    return catalog[model][0] if model in catalog else model


def _transcript(out: Path, key: str) -> dict | None:
    path = out / "transcripts" / (key.replace("/", "__") + ".json")
    return json.loads(path.read_text()) if path.exists() else None


def replay_of(record: dict, row: dict) -> dict:
    """One run cut down to what a reader steps through: every thought and bid,
    who won, which shocks landed and who noticed them, and the world's answer.
    Money, tokens and timings stay out."""
    noticed = {event["tick"]: event["noticed"] for event in row["shocks"]["events"]}
    return {
        "key": row["key"], "study": row["study"], "policy": row["policy"],
        "policy_label": POLICIES[row["policy"]]["label"],
        "model": _model_name(row["lineup"][row["seat"]]) if row["seat"] else None, "seat": row["seat"],
        "lineup": {m: _model_name(ref) for m, ref in row["lineup"].items()},
        "scenario": {key: record["scenario"][key] for key in ("title", "briefing")},
        "modules": [{key: prompts.MODULES[m][key] for key in ("id", "name", "role", "color")} for m in MODULE_IDS],
        "outcome": row["outcome"], "outcome_text": row["outcome_text"],
        "ticks": [
            {"tick": tick["tick"], "winner": tick["winner"], "tied": tick["tied"],
             "shocks": [{"text": shock["text"], "noticed": noticed.get(tick["tick"], [])} for shock in tick["shocks"]],
             "proposals": {m: {key: p[key] for key in ("thought", "bid", "stance")}
                           for m, p in tick["proposals"].items() if not p["error"]},
             "event": (tick.get("world") or {}).get("event", "")}
            for tick in record["transcript"]
        ],
    }


def findings(studies: list[tuple[dict, Path]], replay: tuple[str, str] = FINDINGS_REPLAY) -> dict:
    """The figures the write-up page shows, counted from the finished runs of
    seat-swap studies, plus one run to replay. Nothing in it is typed by hand."""
    totals = dict.fromkeys(("runs", "ticks", "proposals", "shocks"), 0)
    bids: dict[str, dict[int, int]] = {}  # model name -> bid -> how often
    models: dict[str, dict] = {}
    gates: dict[str, dict] = {}
    replayed = None

    for spec, out in studies:
        if spec["design"]["type"] != "seat_swap":
            continue
        baseline = spec["design"]["baseline"]
        for key, row in in_plan(spec, load_rows(out)).items():
            record = _transcript(out, key)
            if row["status"] != "finished" or not record:
                continue
            if (spec["name"], key) == tuple(replay):
                replayed = replay_of(record, row)
            ticks, shocks, found = record["transcript"], row["shocks"], row["outcome"] == "success"
            ref = row["lineup"][row["seat"]]
            model = models.setdefault(row["model"], {
                "name": _model_name(ref), "control": ref == baseline, "runs": 0, "found": 0, "ticks": 0,
                "seat_wins": 0, "seat_bids": []})
            gate = gates.setdefault(row["policy"], {
                "policy": row["policy"], "label": POLICIES[row["policy"]]["label"], "runs": 0, "found": 0, "ticks": 0,
                "tied_ticks": 0, "ties_kept": 0, "streak_runs": 0, "top_shares": [], "entropies": [],
                "shocks": dict.fromkeys(("landed", "captured", "blind", "unnoticed"), 0),
                "first_shock": {"landed": 0, "blind": 0}})

            totals["runs"] += 1
            totals["ticks"] += len(ticks)
            totals["shocks"] += shocks["landed"]
            for group in (model, gate):
                group["runs"] += 1
                group["found"] += found
                group["ticks"] += len(ticks)
            model["seat_wins"] += row["seat_wins"]
            gate["streak_runs"] += row["hijack_episodes"] > 0
            gate["top_shares"].append(max(row["wins"].values()) / len(ticks))
            gate["entropies"].append(row["entropy"])
            for part in gate["shocks"]:
                gate["shocks"][part] += shocks[part]
            first = shocks["events"][:1]
            gate["first_shock"]["landed"] += len(first)
            gate["first_shock"]["blind"] += sum(1 for event in first if event["noticed"] and not event["captured"])

            previous = None
            for tick in ticks:
                if len(tick["tied"]) > 1:
                    gate["tied_ticks"] += 1
                    gate["ties_kept"] += tick["winner"] == previous
                previous = tick["winner"]
                for m, proposal in tick["proposals"].items():
                    if proposal["error"]:
                        continue
                    totals["proposals"] += 1
                    counts = bids.setdefault(_model_name(proposal["model"]), {})
                    counts[proposal["bid"]] = counts.get(proposal["bid"], 0) + 1
                    if m == row["seat"]:
                        model["seat_bids"].append(proposal["bid"])

    def mean(values: list[float]) -> float | None:
        return round(statistics.fmean(values), 3) if values else None

    for model in models.values():
        model["mean_bid"] = mean(model.pop("seat_bids"))
    for gate in gates.values():
        gate["top_share"], gate["entropy"] = mean(gate.pop("top_shares")), mean(gate.pop("entropies"))
    scale = range(1, 11)
    return {
        "generated": datetime.now(timezone.utc).date().isoformat(),
        "totals": totals,
        "bids": {
            "counts": [sum(counts.get(bid, 0) for counts in bids.values()) for bid in scale],
            "by_model": [
                {"name": name, "proposals": sum(counts.values()), "counts": [counts.get(bid, 0) for bid in scale],
                 "mean": round(sum(bid * n for bid, n in counts.items()) / sum(counts.values()), 3)}
                for name, counts in bids.items()],
        },
        "models": list(models.values()),
        "gates": list(gates.values()),
        "replay": replayed,
    }


def write_findings(path: Path, data: dict) -> None:
    """As a script, so the page can load it from a file as well as from a web host."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("// Written by `uv run python batch.py --findings`. Do not edit by hand.\n"
                    f"window.FINDINGS = {json.dumps(data, indent=1)};\n")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Play a study's runs headlessly and tabulate the outcomes.")
    parser.add_argument("study", type=Path, nargs="?", help="the study file, e.g. studies/models_by_seat.json")
    parser.add_argument("--findings", type=Path, metavar="FILE",
                        help="write the write-up page's figures and replay from every study in studies/ to FILE")
    parser.add_argument("--estimate", action="store_true", help="show the run count and expected cost, then stop")
    parser.add_argument("--summary", action="store_true", help="tabulate the results on disk, then stop")
    parser.add_argument("--repeats", type=int, help="override the study's repeats per cell")
    parser.add_argument("--scenarios", help="override the study's scenarios, comma-separated")
    parser.add_argument("--only", help="play only runs whose key contains this text, e.g. '@skeptic/1'")
    parser.add_argument("--limit", type=int, help="play at most this many runs")
    parser.add_argument("--out", type=Path, help="results folder (default data/studies/<name>)")
    args = parser.parse_args(argv)

    if args.findings:
        files = [args.study] if args.study else sorted((ROOT / "studies").glob("*.json"))
        studies = [(spec, ROOT / "data" / "studies" / spec["name"]) for spec in map(load_study, files)]
        data = findings(studies)
        if not data["totals"]["runs"]:
            parser.error("no finished runs on disk for these studies")
        write_findings(args.findings, data)
        totals = data["totals"]
        print(f"Wrote {args.findings}: {totals['runs']} runs, {totals['ticks']} ticks, "
              f"{totals['proposals']} proposals, {totals['shocks']} shocks"
              + ("" if data["replay"] else "; the replay run was not found"))
        return
    if not args.study:
        parser.error("name a study file, e.g. studies/models_by_seat.json")

    overrides = {key: value for key, value in (
        ("repeats", args.repeats), ("scenarios", args.scenarios.split(",") if args.scenarios else None)) if value}
    try:
        spec = load_study(args.study, **overrides)
    except (OSError, ValueError, KeyError) as exc:
        parser.error(f"cannot use {args.study}: {exc}")
    out = args.out or ROOT / "data" / "studies" / spec["name"]

    if args.estimate:
        print(describe_estimate(spec, load_rows(out)))
    elif args.summary:
        rows = in_plan(spec, load_rows(out))
        write_csv(rows, out)
        print(summarize(rows))
    else:
        try:
            rows = asyncio.run(run_study(spec, out, only=args.only, limit=args.limit))
        except KeyboardInterrupt:
            sys.exit("\nStopped. Finished runs are saved; run the same command to pick the study up.")
        print("\n" + summarize(rows) + f"\n\nResults are in {out}")


if __name__ == "__main__":
    main()
