"""The mind's machinery: async tick loop, deterministic Attention Gate,
Global Workspace, telemetry (entropy, hijack detection), the post-run debrief,
and the run archive used for side-by-side comparison (kept on disk when a
store path is given). No LLM ever judges a tick."""

from __future__ import annotations

import asyncio
import json
import math
import os
import random
import re
import time
from dataclasses import dataclass
from pathlib import Path

import prompts
import providers
from prompts import MODULE_IDS, MODULES

POLICIES = {
    "naive": {"label": "Naive", "formula": "score = bid; a tie stays with the previous winner"},
    "habituation": {"label": "Habituation", "formula": "score = bid ÷ (1 + 0.5 × fatigue)"},
    "novelty": {
        "label": "Novelty",
        "formula": "score = bid × (1 + 0.6 × novelty) ÷ (1 + 0.5 × fatigue)",
    },
    "vickrey": {
        "label": "Vickrey Credits",
        "formula": "highest affordable bid wins and pays the second-highest bid + 1",
    },
}

WORKSPACE_WINDOW = 6  # broadcasts a module can see
NOVELTY_WINDOW = 3  # broadcasts a thought is compared against
RECENT_WIN_WINDOW = 6  # ticks counted by the tie-break
HIJACK_STREAK = 3  # consecutive wins that raise the warning

FATIGUE_WEIGHT = 0.5
FATIGUE_DECAY = 0.6
NOVELTY_WEIGHT = 0.6
MAX_BID = 10
START_CREDITS = 12
CREDIT_INCOME = 1
CREDIT_CAP = 20

SYNTH_EVERY = 3
SYNTH_CONTEXT = 12  # broadcasts handed to the synthesizer
WORLD_REPORTS = 3  # field reports from the world that a module sees
WORLD_LOG = 20  # ticks of history handed to the world model
STORE_VERSION = 1  # format of the saved-session file
MAX_ENTROPY = math.log2(len(MODULE_IDS))

STOPWORDS = frozenset(
    "a an and are as at be been but by can could do does for from had has have if in into is it "
    "its may might must no not of on or our should so than that the their then there these this "
    "to was we were will with would you your".split()
)


class EngineBusy(Exception):
    """A tick or auto-run is already in flight."""


class TickFailed(Exception):
    """No module produced a usable proposal, so nothing could be broadcast."""


class RunEnded(Exception):
    """The live run was ended; it takes no more ticks or shocks."""


class TickCancelled(Exception):
    """The tick was stopped before the gate ran; nothing was recorded."""


# ------------------------------------------------------------ pure functions

def content_tokens(text: str) -> set[str]:
    return {token for token in re.findall(r"[a-z0-9]+", text.lower()) if token not in STOPWORDS}


def jaccard(a: set[str], b: set[str]) -> float:
    union = a | b
    return len(a & b) / len(union) if union else 0.0


def novelty_score(thought: str, recent_broadcasts: list[str]) -> float:
    """1 minus the highest token overlap with the recent broadcasts (1.0 if none)."""
    if not recent_broadcasts:
        return 1.0
    tokens = content_tokens(thought)
    return 1.0 - max(jaccard(tokens, content_tokens(text)) for text in recent_broadcasts)


def shannon_entropy(counts) -> float:
    counts = [count for count in counts if count > 0]
    total = sum(counts)
    if not total:
        return 0.0
    return max(0.0, -sum((count / total) * math.log2(count / total) for count in counts))


def telemetry(winners: list[str]) -> dict:
    """Attention statistics for a run, derived only from the winner sequence."""
    wins = {module_id: winners.count(module_id) for module_id in MODULE_IDS}
    total = len(winners)

    streak_module, streak, best_module, best, episodes = None, 0, None, 0, 0
    for winner in winners:
        streak = streak + 1 if winner == streak_module else 1
        streak_module = winner
        if streak == HIJACK_STREAK:
            episodes += 1
        if streak > best:
            best_module, best = winner, streak

    return {
        "ticks": total,
        "wins": wins,
        "shares": {module_id: (count / total if total else 0.0) for module_id, count in wins.items()},
        "entropy": round(shannon_entropy(wins.values()), 4),
        "max_entropy": round(MAX_ENTROPY, 4),
        "streak": {"module": streak_module, "length": streak},
        "hijack": streak >= HIJACK_STREAK,
        "max_streak": {"module": best_module, "length": best},
        "hijack_episodes": episodes,
    }


# ------------------------------------------------------------ attention gate

@dataclass
class GateDecision:
    winner: str
    scores: dict[str, float]
    valid_bids: dict[str, int]
    novelty: dict[str, float]
    tied: list[str]  # modules level on top score before the tie-break
    paid: int | None = None  # Vickrey only
    second_bid: int | None = None  # Vickrey only


class AttentionGate:
    """Picks exactly one winner per tick by arithmetic alone.

    Fatigue follows the winner sequence under every policy, so switching to
    Habituation or Novelty mid-run starts from real history. Credits only move
    under Vickrey.
    """

    def __init__(self, module_ids=MODULE_IDS, rng: random.Random | None = None):
        self.module_ids = tuple(module_ids)
        self.rng = rng or random.Random()
        self.fatigue = {module_id: 0.0 for module_id in self.module_ids}
        self.credits = {module_id: START_CREDITS for module_id in self.module_ids}

    def max_bid(self, module_id: str) -> int:
        return max(0, min(MAX_BID, self.credits[module_id]))

    def decide(
        self,
        policy: str,
        bids: dict[str, int],
        thoughts: dict[str, str],
        recent_broadcasts: list[str],
        recent_winners: list[str],
    ) -> GateDecision:
        """Score every submitted bid and choose a winner. Does not change state."""
        if policy not in POLICIES:
            raise ValueError(f"unknown policy {policy!r}")
        if not bids:
            raise ValueError("no bids to decide between")

        novelty = {m: novelty_score(thoughts.get(m, ""), recent_broadcasts) for m in bids}
        valid = {m: max(1, min(MAX_BID, int(bid))) for m, bid in bids.items()}
        if policy == "vickrey":
            valid = {m: min(bid, self.max_bid(m)) for m, bid in valid.items()}

        scores = {}
        for m, bid in valid.items():
            habituated = bid / (1 + FATIGUE_WEIGHT * self.fatigue[m])
            if policy == "habituation":
                scores[m] = habituated
            elif policy == "novelty":
                scores[m] = habituated * (1 + NOVELTY_WEIGHT * novelty[m])
            else:  # naive and vickrey: the (affordable) bid itself
                scores[m] = float(bid)

        top = max(scores.values())
        tied = [m for m in self.module_ids if m in scores and math.isclose(scores[m], top, abs_tol=1e-9)]
        if policy == "naive" and recent_winners and recent_winners[-1] in tied:
            winner = recent_winners[-1]  # sticky incumbent: Naive does nothing to dislodge a holder
        else:
            fewest = min(recent_winners.count(m) for m in tied)
            candidates = [m for m in tied if recent_winners.count(m) == fewest]
            winner = candidates[0] if len(candidates) == 1 else self.rng.choice(candidates)

        decision = GateDecision(winner, scores, valid, novelty, tied)
        if policy == "vickrey":
            decision.second_bid = max((bid for m, bid in valid.items() if m != winner), default=0)
            decision.paid = min(valid[winner], decision.second_bid + 1)
        return decision

    def commit(self, policy: str, decision: GateDecision) -> None:
        for m in self.module_ids:
            self.fatigue[m] = self.fatigue[m] + 1 if m == decision.winner else self.fatigue[m] * FATIGUE_DECAY
        if policy == "vickrey":
            self.credits[decision.winner] -= decision.paid  # only the winner pays
            for m in self.module_ids:
                self.credits[m] = min(CREDIT_CAP, self.credits[m] + CREDIT_INCOME)

    def resolve(self, policy, bids, thoughts, recent_broadcasts, recent_winners) -> GateDecision:
        decision = self.decide(policy, bids, thoughts, recent_broadcasts, recent_winners)
        self.commit(policy, decision)
        return decision

    def snapshot(self) -> dict:
        return {
            "fatigue": {m: round(value, 3) for m, value in self.fatigue.items()},
            "credits": dict(self.credits),
        }


# -------------------------------------------------------------------- engine

class Engine:
    """One live run plus the archive of finished ones."""

    def __init__(self, module_model: str = "anthropic:claude-haiku-5-5",
                 synth_model: str = "anthropic:claude-sonnet-5-5", store: Path | None = None,
                 report_on_end: bool = False):
        self.store = store  # where runs are saved; None keeps everything in memory
        self.report_on_end = report_on_end  # write the report when the world ends a run
        self.scenario = prompts.DEFAULT_SCENARIO
        self.world_enabled = True  # a world model answers every broadcast
        self.world_model = synth_model
        self.policy = "naive"
        self.models = {module_id: module_model for module_id in MODULE_IDS}
        self.synth_model = synth_model
        self.synth_enabled = True
        self.synth_feedback = False  # observer-only keeps the modules isolated

        self.archive: list[dict] = []
        self._run_counter = 0
        self._listeners: set[asyncio.Queue] = set()
        self._task: asyncio.Task | None = None
        self._synth_task: asyncio.Task | None = None
        self._debrief_task: asyncio.Task | None = None
        self._debriefing: set[int] = set()  # run ids with a debrief in flight
        self._autorun: dict | None = None
        self._new_run()

    def _new_run(self) -> None:
        self._run_counter += 1
        self.run_id = self._run_counter
        self.gate = AttentionGate()
        self.tick = 0
        self.ticks: list[dict] = []
        self.winners: list[str] = []
        self.broadcasts: list[dict] = []  # winning thoughts, oldest first
        self.feed: list[dict] = []  # broadcasts and shock banners, oldest first
        self.pending_shocks: list[dict] = []
        self.plan: dict | None = None
        self.debrief: dict | None = None
        self.ended = False  # an ended run takes no more ticks; a new run must be started
        self.world = self._fresh_world()
        self.module_cost = 0.0
        self.synth_cost = 0.0
        self.debrief_cost = 0.0
        self.world_cost = 0.0
        self.started_at: float | None = None

    def _scenario(self) -> dict:
        return prompts.SCENARIOS[self.scenario]

    def _fresh_world(self) -> dict:
        """The state of the world before anything has been done."""
        return {
            "gauges": [dict(gauge) for gauge in self._scenario()["gauges"]],
            "outcome": "ongoing", "outcome_text": "", "error": None,
        }

    # ---- events -----------------------------------------------------------

    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue()
        self._listeners.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self._listeners.discard(queue)

    def emit(self, event: str, data: dict) -> None:
        for queue in self._listeners:
            queue.put_nowait((event, data))

    def _emit_status(self, phase: str) -> None:
        self.emit("status", {"busy": self.busy, "phase": phase, "tick": self.tick, "autorun": self._autorun})

    # ---- configuration ----------------------------------------------------

    @property
    def busy(self) -> bool:
        return self._task is not None and not self._task.done()

    def config(self) -> dict:
        return {
            "policy": self.policy,
            "models": dict(self.models),
            "synth_model": self.synth_model,
            "synth_enabled": self.synth_enabled,
            "synth_feedback": self.synth_feedback,
            "scenario": self.scenario,
            "world_enabled": self.world_enabled,
            "world_model": self.world_model,
        }

    def configure(self, *, policy=None, models=None, global_model=None, synth_model=None,
                  synth_enabled=None, synth_feedback=None, scenario=None, world_enabled=None,
                  world_model=None) -> dict:
        """Hot-swap settings between ticks. Workspace history is untouched.
        The scenario is the exception: it can only change before the first tick."""
        if policy is not None and policy not in POLICIES:
            raise ValueError(f"policy must be one of {list(POLICIES)}")
        if scenario is not None and scenario not in prompts.SCENARIOS:
            raise ValueError(f"scenario must be one of {list(prompts.SCENARIOS)}")
        new_scenario = scenario is not None and scenario != self.scenario
        if new_scenario and (self.tick > 0 or self.busy):
            raise ValueError("this run has already begun; start a new run to change the scenario")
        for ref in filter(None, [global_model, synth_model, world_model, *(models or {}).values()]):
            providers.parse_ref(ref)
        unknown = set(models or {}) - set(MODULE_IDS)
        if unknown:
            raise ValueError(f"unknown modules: {sorted(unknown)}")

        if policy is not None:
            self.policy = policy
        if global_model:
            self.models = {module_id: global_model for module_id in MODULE_IDS}
        if models:
            self.models.update(models)
        if synth_model:
            self.synth_model = synth_model
        if synth_enabled is not None:
            self.synth_enabled = bool(synth_enabled)
        if synth_feedback is not None:
            self.synth_feedback = bool(synth_feedback)
        if world_model:
            self.world_model = world_model
        if world_enabled is not None:
            self.world_enabled = bool(world_enabled)
        if new_scenario:
            self.scenario = scenario
            self.world = self._fresh_world()
            self.pending_shocks = []  # queued shocks belonged to the old scenario
        self.save()
        self.emit("config", self.config())
        if new_scenario:
            self.emit("reset", self.state())  # the briefing, gauges and shocks all changed
        return self.config()

    # ---- shocks -----------------------------------------------------------

    def queue_shock(self, *, kind: str | None = None, text: str | None = None) -> dict:
        """Queue a shock for the next tick. Every module sees it on that tick only."""
        self._require_open()
        if kind:
            texts = self._scenario()["shocks"]
            if kind not in texts:
                raise ValueError(f"shock kind must be one of {list(texts)}")
            shock = {"kind": kind, "label": prompts.SHOCK_LABELS[kind], "text": texts[kind]}
        else:
            text = " ".join((text or "").split())
            if not text:
                raise ValueError("shock text is empty")
            shock = {"kind": "custom", "label": "Custom shock", "text": text[:500]}
        self.pending_shocks.append(shock)
        self.save()
        self.emit("shock", {"pending_shocks": self.pending_shocks, "next_tick": self.tick + 1})
        return shock

    # ---- ticking ----------------------------------------------------------

    def _wallet(self, module_id: str) -> dict | None:
        if self.policy != "vickrey":
            return None
        return {
            "credits": self.gate.credits[module_id], "max_bid": self.gate.max_bid(module_id),
            "income": CREDIT_INCOME, "cap": CREDIT_CAP,
        }

    def _costs(self) -> dict:
        return {
            "modules": round(self.module_cost, 6),
            "synthesizer": round(self.synth_cost, 6),
            "debrief": round(self.debrief_cost, 6),
            "world": round(self.world_cost, 6),
            "total": round(self.module_cost + self.synth_cost + self.debrief_cost + self.world_cost, 6),
        }

    async def _tick(self) -> dict:
        """Run one tick: five proposals, the gate, then the world's answer to
        the winner. State changes only after all of that, so a cancelled or
        failed tick leaves the run exactly as it was."""
        tick = self.tick + 1
        policy, models, scenario = self.policy, dict(self.models), self._scenario()
        situation = None
        if self.world_enabled:  # what every module can sense: the gauges and the latest reports
            reports = [entry for entry in self.feed if entry["type"] == "world" and entry["event"]]
            situation = {"gauges": self.world["gauges"], "reports": reports[-WORLD_REPORTS:]}
        shocks = list(self.pending_shocks)
        workspace = self.broadcasts[-WORKSPACE_WINDOW:]
        plan = self.plan if self.synth_feedback and self.plan and self.plan.get("bullets") else None
        before = self.gate.snapshot()
        started = time.perf_counter()
        self.emit("status", {"busy": True, "phase": "thinking", "tick": tick, "autorun": self._autorun})

        async def ask(module_id: str) -> dict:
            message = prompts.build_module_message(
                scenario, tick, workspace, [shock["text"] for shock in shocks], self._wallet(module_id),
                plan, situation,
            )
            proposal = await providers.propose(models[module_id], MODULES[module_id]["system"], message)
            self.emit("proposal", {"tick": tick, "module": module_id, "proposal": proposal})
            return proposal

        answers = await asyncio.gather(*(ask(module_id) for module_id in MODULE_IDS))
        proposals = dict(zip(MODULE_IDS, answers))
        eligible = {m: p for m, p in proposals.items() if not p["error"]}
        if not eligible:
            reasons = sorted({p["error"] for p in proposals.values()})
            raise TickFailed("no module could answer: " + "; ".join(reasons))

        decision = self.gate.decide(  # pure: the gate's own state moves at commit
            policy,
            {m: p["bid"] for m, p in eligible.items()},
            {m: p["thought"] for m, p in eligible.items()},
            [entry["thought"] for entry in self.broadcasts[-NOVELTY_WINDOW:]],
            self.winners[-RECENT_WIN_WINDOW:],
        )
        winner = decision.winner
        broadcast = {
            "type": "broadcast", "tick": tick, "module": winner, "name": MODULES[winner]["name"],
            "thought": proposals[winner]["thought"], "stance": proposals[winner]["stance"],
            "bid": proposals[winner]["bid"], "model": proposals[winner]["model"],
        }
        world = None
        if situation is not None:  # the broadcast is what the mind does; the world answers it
            self.emit("status", {"busy": True, "phase": "world", "tick": tick, "winner": winner,
                                 "autorun": self._autorun})
            world = await self._advance_world(scenario, tick, shocks, broadcast)

        # ---- commit ----
        self.gate.commit(policy, decision)
        self.tick = tick
        self.started_at = self.started_at or time.time()
        self.pending_shocks = self.pending_shocks[len(shocks):]
        self.winners.append(winner)
        self.module_cost += sum(p["estimated_cost_usd"] for p in proposals.values())
        entries = [{"type": "shock", "tick": tick, **shock} for shock in shocks] + [broadcast]
        self.broadcasts.append(broadcast)
        if world:
            self.world = {key: world[key] for key in ("gauges", "outcome", "outcome_text", "error")}
            self.world_cost += world["estimated_cost_usd"]
            if world["event"] or world["outcome"] != "ongoing":
                entries.append({"type": "world", "tick": tick, "event": world["event"],
                                "outcome": world["outcome"], "outcome_text": world["outcome_text"]})
        self.feed.extend(entries)

        for m, proposal in proposals.items():
            proposal.update(
                eligible=m in eligible,
                score=round(decision.scores[m], 3) if m in eligible else None,
                valid_bid=decision.valid_bids.get(m),
                novelty=round(decision.novelty[m], 3) if m in eligible else None,
                fatigue=before["fatigue"][m],
                credits=before["credits"][m],
            )
        payload = {
            "run_id": self.run_id,
            "tick": tick,
            "policy": policy,
            "shocks": shocks,
            "proposals": proposals,
            "winner": winner,
            "tied": decision.tied,
            "paid": decision.paid,
            "second_bid": decision.second_bid,
            "world": world,
            "gate": self.gate.snapshot(),
            "telemetry": telemetry(self.winners),
            "cost": self._costs(),
            "duration_ms": round((time.perf_counter() - started) * 1000),
        }
        self.ticks.append(payload)
        self.save()
        self.emit("tick", {**payload, "feed_entries": entries, "pending_shocks": self.pending_shocks})

        if self.synth_enabled and tick % SYNTH_EVERY == 0:
            self._start_synthesis()
        if world and world["outcome"] != "ongoing":  # the world has ended the scenario
            self._close_run(report=self.report_on_end)
        return payload

    async def _advance_world(self, scenario: dict, tick: int, shocks: list[dict], broadcast: dict) -> dict:
        """Ask the world model what this tick's broadcast led to. It reads the
        scenario's hidden facts and the winning thought, never a losing one.
        Never raises: if the model fails, the world stands still for a tick."""
        log = [
            {"tick": past["tick"], "name": MODULES[past["winner"]]["name"],
             "thought": past["proposals"][past["winner"]]["thought"],
             "event": (past.get("world") or {}).get("event", "")}
            for past in self.ticks[-WORLD_LOG:]
        ]
        gauges = self.world["gauges"]
        try:
            result = await providers.simulate(
                self.world_model, prompts.WORLD_SYSTEM,
                prompts.build_world_message(scenario, tick, gauges, log, [s["text"] for s in shocks], broadcast),
            )
            error = None
        except providers.ProviderError as exc:
            error = str(exc)
            result = {"event": "", "gauges": [], "outcome": "ongoing", "outcome_text": "",
                      "model": self.world_model, "latency_ms": 0, "input_tokens": 0, "output_tokens": 0,
                      "estimated_cost_usd": 0.0}

        # Keep the scenario's own gauges, in order; take only the readings from the model.
        answered = {str(g.get("name", "")).strip().lower(): g for g in result["gauges"] if isinstance(g, dict)}
        merged = []
        for gauge in gauges:
            reading = answered.get(gauge["name"].lower(), {})
            value = " ".join(str(reading.get("value") or "").split())[:120] or gauge["value"]
            status = reading.get("status") if reading.get("status") in prompts.GAUGE_STATUSES else gauge["status"]
            merged.append({"name": gauge["name"], "value": value, "status": status})

        outcome, text = result["outcome"], result["outcome_text"]
        if outcome == "ongoing" and tick >= scenario["max_ticks"]:
            outcome, text = "unresolved", f"Time ran out at tick {tick} with the situation still open."
        return {**result, "gauges": merged, "outcome": outcome, "outcome_text": text, "error": error}

    async def step(self) -> dict:
        """Run exactly one tick and return its payload."""
        if self.busy:
            raise EngineBusy("a tick is already running")
        self._require_open()
        task = self._task = asyncio.ensure_future(self._tick())
        try:
            return await task
        except asyncio.CancelledError:
            if task.cancelled():  # halted by stop/reset, not a dropped request
                raise TickCancelled("the tick was stopped before it finished") from None
            raise
        except TickFailed as exc:
            self.emit("engine_error", {"message": str(exc), "tick": self.tick + 1})
            raise
        finally:
            if self._task is task:
                self._task = None
            self._emit_status("idle")

    def start_autorun(self, ticks: int, auto_shocks: bool, pause_ms: int = 0, end_run: bool = False) -> dict:
        """Run `ticks` ticks in the background; progress arrives over the event
        stream. `pause_ms` holds each result on screen before the next tick.
        With `end_run`, the run ends after the last tick and its report is written."""
        if self.busy:
            raise EngineBusy("a tick is already running")
        self._require_open()
        self._autorun = {"target": ticks, "done": 0, "auto_shocks": auto_shocks}
        self._task = asyncio.ensure_future(self._autorun_loop(ticks, auto_shocks, pause_ms, end_run))
        return dict(self._autorun)

    async def _autorun_loop(self, ticks: int, auto_shocks: bool, pause_ms: int, end_run: bool) -> None:
        phase = "idle"
        finished = False
        try:
            for index in range(ticks):
                if index and pause_ms:
                    self._emit_status("reading")
                    await asyncio.sleep(pause_ms / 1000)
                kind = prompts.AUTO_SHOCK_SCHEDULE.get(self.tick + 1) if auto_shocks else None
                if kind and not any(shock["kind"] == kind for shock in self.pending_shocks):
                    self.queue_shock(kind=kind)
                await self._tick()
                self._autorun["done"] += 1
                if self.ended:  # the world ended the scenario before the last tick
                    break
            finished = True
        except TickFailed as exc:
            self.emit("engine_error", {"message": f"Auto-run stopped: {exc}", "tick": self.tick + 1})
        except asyncio.CancelledError:
            phase = "stopped"  # halted on request; the task ends quietly
        finally:
            if self._task is asyncio.current_task():
                self._task = None
                self._autorun = None
            if finished and end_run:
                self._close_run(report=True)
            self._emit_status(phase)

    async def stop(self) -> bool:
        """Cancel the tick or auto-run in flight. Returns whether one was running."""
        task = self._task
        if task is None or task.done():
            return False
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return True

    # ---- ending a run -----------------------------------------------------

    def _require_open(self) -> None:
        if self.ended:
            raise RunEnded("this run has ended; start a new run to go again")

    def _close_run(self, report: bool) -> None:
        if not self.ended:
            self.ended = True
            self.save()
            self.emit("run_ended", {"run_id": self.run_id, "tick": self.tick})
        if report:
            self._start_debrief(self.run_id)

    async def end(self, report: bool = False) -> dict:
        """End the live run: it takes no more ticks. With `report`, the analyst
        writes it up in the background."""
        await self.stop()
        if self.tick == 0:
            raise ValueError("no tick has run yet, so there is nothing to end")
        self._close_run(report)
        return {"ended": True, "run_id": self.run_id, "tick": self.tick}

    # ---- executive synthesizer --------------------------------------------

    def _start_synthesis(self) -> None:
        if self._synth_task is None or self._synth_task.done():
            self._synth_task = asyncio.ensure_future(self.synthesize())

    async def synthesize(self) -> dict:
        """Ask the synthesizer for a plan from the broadcasts alone."""
        run_id, tick = self.run_id, self.tick
        previous = self.plan if self.plan and self.plan.get("bullets") else {}
        if not self.broadcasts:
            plan = {"status": "empty", "error": "Nothing has been broadcast yet."}
        else:
            self.emit("plan", {**previous, "status": "working", "model": self.synth_model})
            try:
                result = await providers.synthesize(
                    self.synth_model, prompts.SYNTH_SYSTEM,
                    prompts.build_synth_message(self.broadcasts[-SYNTH_CONTEXT:]),
                )
                plan = {"status": "ok", "tick": tick, **result}
            except providers.ProviderError as exc:
                plan = {**previous, "status": "error", "error": str(exc), "model": self.synth_model}
        if run_id != self.run_id:  # the run was reset while the model was thinking
            return plan
        if plan["status"] == "ok":
            self.synth_cost += plan["estimated_cost_usd"]
        self.plan = plan
        self.save()
        self.emit("plan", {**plan, "cost": self._costs()})
        return plan

    # ---- debrief ----------------------------------------------------------

    def _find_run(self, run_id: int | None) -> dict | None:
        if run_id in (None, self.run_id):
            return self.summary(current=True)
        return next((run for run in self.archive if run["run_id"] == run_id), None)

    def _start_debrief(self, run_id: int) -> None:
        """Write a run's report in the background, unless one is already being
        written or the stored one covers every tick."""
        run = self._find_run(run_id)
        if run is None or not run["transcript"] or run_id in self._debriefing:
            return
        stored = run["debrief"] or {}
        if stored.get("status") == "ok" and stored.get("ticks") == run["telemetry"]["ticks"]:
            return
        self._debrief_task = asyncio.ensure_future(self.write_debrief(run_id))

    async def write_debrief(self, run_id: int | None = None) -> dict:
        """Ask the analyst for the story of a run and what it implies. The
        analyst sits outside the mind and reads the whole record, losing
        thoughts included. Nothing it writes is ever shown to a module."""
        run = self._find_run(run_id)
        if run is None:
            raise ValueError(f"there is no run {run_id}")
        run_id = run["run_id"]
        if not run["transcript"]:
            return {"status": "empty", "error": "No ticks to debrief yet."}
        if run_id in self._debriefing:
            raise EngineBusy("a debrief of this run is already being written")

        previous = run["debrief"] if run["debrief"] and run["debrief"].get("story") else {}
        self._debriefing.add(run_id)
        self.emit("debrief", {"run_id": run_id,
                              "debrief": {**previous, "status": "working", "model": self.synth_model}})
        try:
            result = await providers.debrief(
                self.synth_model, prompts.DEBRIEF_SYSTEM, prompts.build_debrief_message(run, POLICIES)
            )
            report = {"status": "ok", "ticks": run["telemetry"]["ticks"], **result}
        except providers.ProviderError as exc:
            report = {**previous, "status": "error", "error": str(exc), "model": self.synth_model}
        finally:
            self._debriefing.discard(run_id)

        # The run may have been archived, or deleted, while the analyst wrote.
        spent = report["estimated_cost_usd"] if report["status"] == "ok" else 0.0
        if run_id == self.run_id:
            self.debrief = report
            self.debrief_cost += spent
            cost = self._costs()
        else:
            archived = next((entry for entry in self.archive if entry["run_id"] == run_id), None)
            if archived is None:
                return report
            archived["debrief"] = report
            cost = archived["cost"]
            cost["debrief"] = round(cost.get("debrief", 0.0) + spent, 6)
            cost["total"] = round(cost["total"] + spent, 6)
        self.save()
        self.emit("debrief", {"run_id": run_id, "debrief": report, "cost": cost})
        return report

    # ---- snapshots, archive, reset ----------------------------------------

    def _lineup(self) -> dict[str, str]:
        """Model per module; a mid-run swap reads as 'old → new'."""
        if not self.ticks:
            return dict(self.models)
        lineup = {}
        for module_id in MODULE_IDS:
            used = [tick["proposals"][module_id]["model"] for tick in self.ticks]
            lineup[module_id] = " → ".join(dict.fromkeys(used))
        return lineup

    def summary(self, current: bool = False) -> dict:
        policies = list(dict.fromkeys(tick["policy"] for tick in self.ticks)) or [self.policy]
        latencies = [p["latency_ms"] for tick in self.ticks for p in tick["proposals"].values() if p["eligible"]]
        return {
            "run_id": self.run_id,
            "current": current,
            "ended": self.ended,
            "scenario": {"id": self.scenario, "title": self._scenario()["title"],
                         "briefing": self._scenario()["briefing"]},
            "outcome": ({"outcome": self.world["outcome"], "text": self.world["outcome_text"]}
                        if self.world["outcome"] != "ongoing" else None),
            "started_at": self.started_at,
            "policies": policies,
            "policy_label": " → ".join(POLICIES[policy]["label"] for policy in policies),
            "lineup": self._lineup(),
            "telemetry": telemetry(self.winners),
            "cost": self._costs(),
            "avg_latency_ms": round(sum(latencies) / len(latencies)) if latencies else 0,
            "feed": list(self.feed),
            "plan": self.plan if self.plan and self.plan.get("bullets") else None,
            # Every proposal of every tick, losing ones included: the debrief reads this.
            "transcript": [
                {key: tick.get(key) for key in
                 ("tick", "policy", "shocks", "proposals", "winner", "tied", "paid", "second_bid", "world")}
                for tick in self.ticks
            ],
            "debrief": self.debrief,
        }

    def runs(self) -> list[dict]:
        return [
            {**run, "debriefing": run["run_id"] in self._debriefing}
            for run in (*self.archive, self.summary(current=True))
        ]

    def delete_run(self, run_id: int) -> bool:
        """Drop one archived run. Returns whether it existed."""
        kept = [run for run in self.archive if run["run_id"] != run_id]
        deleted = len(kept) != len(self.archive)
        if deleted:
            self.archive = kept
            self.save()
        return deleted

    def state(self) -> dict:
        return {
            "meta": {
                "scenario": {"id": self.scenario, "title": self._scenario()["title"],
                             "text": self._scenario()["briefing"], "max_ticks": self._scenario()["max_ticks"]},
                "scenarios": [{"id": key, "title": value["title"]} for key, value in prompts.SCENARIOS.items()],
                "modules": [
                    {key: module[key] for key in ("id", "name", "role", "color")} for module in MODULES.values()
                ],
                "policies": POLICIES,
                "shocks": prompts.scenario_shocks(self.scenario),
                "hijack_streak": HIJACK_STREAK,
                "synth_every": SYNTH_EVERY,
                "max_bid": MAX_BID,
                "credit_cap": CREDIT_CAP,
            },
            "config": self.config(),
            "run_id": self.run_id,
            "tick": self.tick,
            "busy": self.busy,
            "ended": self.ended,
            "autorun": self._autorun,
            "pending_shocks": self.pending_shocks,
            "gate": self.gate.snapshot(),
            "last_tick": self.ticks[-1] if self.ticks else None,
            "feed": self.feed,
            "telemetry": telemetry(self.winners),
            "plan": self.plan,
            "debrief": self.debrief,
            "world": self.world,
            "cost": self._costs(),
            "archived_runs": len(self.archive),
        }

    async def reset(self, report: bool = False) -> dict:
        """Archive the run if it has any ticks, then start a clean one.
        Policy and model lineup carry over. With `report`, the archived run
        gets its report written if it does not have an up-to-date one."""
        await self.stop()
        if self._synth_task and not self._synth_task.done():
            self._synth_task.cancel()
        archived = self.summary() if self.tick > 0 else None
        if archived:
            self.archive.append(archived)
        self._new_run()
        self.save()
        self.emit("reset", self.state())
        if archived and report:
            self._start_debrief(archived["run_id"])
        return {"archived": archived is not None, "archived_run_id": archived["run_id"] if archived else None}

    # ---- saving to disk ---------------------------------------------------

    def save(self) -> None:
        """Write the archive and the live run to the store, so a restart or a
        `--reload` does not lose them. Called after every change of state."""
        if self.store is None:
            return
        data = {
            "version": STORE_VERSION,
            "config": self.config(),
            "run_counter": self._run_counter,
            "archive": self.archive,
            "run": {
                "run_id": self.run_id,
                "ticks": self.ticks,
                "feed": self.feed,
                "pending_shocks": self.pending_shocks,
                "plan": self.plan,
                "debrief": self.debrief,
                "ended": self.ended,
                "world": self.world,
                "costs": {"modules": self.module_cost, "synthesizer": self.synth_cost,
                          "debrief": self.debrief_cost, "world": self.world_cost},
                "started_at": self.started_at,
                "fatigue": self.gate.fatigue,
                "credits": self.gate.credits,
            },
        }
        try:
            self.store.parent.mkdir(parents=True, exist_ok=True)
            scratch = self.store.with_suffix(".tmp")
            scratch.write_text(json.dumps(data))
            os.replace(scratch, self.store)  # atomic: a crash never leaves half a file
        except OSError as exc:
            path, self.store = self.store, None  # report once, then stop trying
            self.emit("engine_error", {"message": f"Runs are no longer being saved: could not write {path} ({exc})",
                                       "tick": self.tick})

    def load(self) -> bool:
        """Restore what `save` wrote. Returns whether a saved session was
        loaded; an unreadable or outdated file is ignored."""
        if self.store is None or not self.store.exists():
            return False
        try:
            data = json.loads(self.store.read_text())
            if data["version"] != STORE_VERSION:
                return False
            config, run = data["config"], data["run"]
            feed = run["feed"]
            broadcasts = [entry for entry in feed if entry["type"] == "broadcast"]
            fatigue = {m: float(run["fatigue"][m]) for m in MODULE_IDS}
            credits = {m: int(run["credits"][m]) for m in MODULE_IDS}
            costs = run["costs"]
            if isinstance(costs, list):  # files written before the world model existed
                costs = dict(zip(("modules", "synthesizer", "debrief"), costs))
            costs = {key: float(costs.get(key, 0.0)) for key in ("modules", "synthesizer", "debrief", "world")}
            scenario = config.get("scenario", prompts.DEFAULT_SCENARIO)
            if scenario not in prompts.SCENARIOS:
                return False
            models = {m: str(config["models"][m]) for m in MODULE_IDS}
            if config["policy"] not in POLICIES or len(run["ticks"]) != len(broadcasts):
                return False
            archive, counter, run_id = list(data["archive"]), int(data["run_counter"]), int(run["run_id"])
        except (OSError, ValueError, KeyError, TypeError):
            return False

        self.policy, self.models, self.synth_model = config["policy"], models, str(config["synth_model"])
        self.synth_enabled, self.synth_feedback = bool(config["synth_enabled"]), bool(config["synth_feedback"])
        self.scenario = scenario
        self.world_enabled = bool(config.get("world_enabled", True))
        self.world_model = str(config.get("world_model") or self.synth_model)
        first = prompts.SCENARIOS[prompts.DEFAULT_SCENARIO]
        for old in archive:  # runs archived before scenarios and the world model existed
            old.setdefault("scenario", {"id": prompts.DEFAULT_SCENARIO, "title": first["title"],
                                        "briefing": first["briefing"]})
            old.setdefault("outcome", None)
            old["cost"].setdefault("world", 0.0)
        self.archive = archive
        self._new_run()
        self._run_counter, self.run_id = counter, run_id
        self.ticks, self.feed, self.broadcasts = run["ticks"], feed, broadcasts
        self.winners = [entry["module"] for entry in broadcasts]
        self.tick = len(broadcasts)
        self.pending_shocks = run["pending_shocks"]
        self.plan, self.debrief = run["plan"], run["debrief"]
        self.ended = bool(run.get("ended", False))
        self.module_cost, self.synth_cost = costs["modules"], costs["synthesizer"]
        self.debrief_cost, self.world_cost = costs["debrief"], costs["world"]
        self.world = run.get("world") or self._fresh_world()
        self.started_at = run["started_at"]
        self.gate.fatigue, self.gate.credits = fatigue, credits
        return True
