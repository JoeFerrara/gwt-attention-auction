"""Checks for the deterministic Attention Gate, telemetry, the JSON fallback
extractor, cognitive isolation, run endings, the run report, and saved
sessions. No network: model calls are stubbed.

Run with:  uv run pytest -q
"""

import asyncio
import copy
import json
import math
import random

import pytest

import batch
import engine
import prompts
import providers
from engine import AttentionGate, Engine, jaccard, content_tokens, novelty_score, shannon_entropy, telemetry

IDS = ("sentinel", "pragmatist", "skeptic", "empath", "explorer")


@pytest.fixture(autouse=True)
def quiet_world(monkeypatch):
    """By default the world model answers every broadcast with 'nothing changed'.
    Tests that care replace it with stub_world."""
    return stub_world(monkeypatch, lambda tick, user: {})


def stub_world(monkeypatch, script):
    """Replace the world model. `script(tick, user)` returns the fields to
    override, or raises; every message the world is handed is kept."""
    asked = []

    async def fake_simulate(ref, system, user):
        tick = int(user.rsplit("This is tick ", 1)[1].split(" ")[0])
        asked.append(user)
        return {"event": f"world-event-{tick}", "gauges": [], "outcome": "ongoing", "outcome_text": "",
                "model": ref, "latency_ms": 3, "input_tokens": 50, "output_tokens": 10,
                "estimated_cost_usd": 0.0, **script(tick, user)}

    monkeypatch.setattr(providers, "simulate", fake_simulate)
    return asked


def gate(seed=0):
    return AttentionGate(IDS, rng=random.Random(seed))


# ---------------------------------------------------------------- naive

def test_naive_highest_bid_wins_and_score_is_the_bid():
    decision = gate().resolve("naive", {"sentinel": 4, "pragmatist": 9, "skeptic": 6}, {}, [], [])
    assert decision.winner == "pragmatist"
    assert decision.scores == {"sentinel": 4.0, "pragmatist": 9.0, "skeptic": 6.0}
    assert decision.paid is None


def test_bids_are_clamped_to_one_through_ten():
    decision = gate().decide("naive", {"sentinel": 99, "pragmatist": -5}, {}, [], [])
    assert decision.valid_bids == {"sentinel": 10, "pragmatist": 1}


# ---------------------------------------------------------- habituation

def test_habituation_fatigue_grows_on_a_win_and_decays_by_0_6():
    g = gate()
    bids = {"sentinel": 8, "pragmatist": 6}

    first = g.resolve("habituation", bids, {}, [], [])
    assert first.winner == "sentinel"  # 8 vs 6, no fatigue yet
    assert g.fatigue["sentinel"] == 1.0 and g.fatigue["pragmatist"] == 0.0

    second = g.resolve("habituation", bids, {}, [], ["sentinel"])
    assert second.scores["sentinel"] == pytest.approx(8 / 1.5)  # 5.33 loses to 6
    assert second.winner == "pragmatist"
    assert g.fatigue["sentinel"] == pytest.approx(0.6)  # decayed
    assert g.fatigue["pragmatist"] == 1.0

    third = g.resolve("habituation", bids, {}, [], ["sentinel", "pragmatist"])
    assert third.scores["sentinel"] == pytest.approx(8 / (1 + 0.5 * 0.6))
    assert third.scores["pragmatist"] == pytest.approx(6 / 1.5)
    assert third.winner == "sentinel"
    assert g.fatigue["sentinel"] == pytest.approx(1.6)
    assert g.fatigue["pragmatist"] == pytest.approx(0.6)


def test_habituation_breaks_a_monopoly_that_naive_allows():
    def run(policy):
        g, winners = gate(), []
        for _ in range(6):
            winners.append(g.resolve(policy, {"sentinel": 9, "pragmatist": 7, "skeptic": 7}, {}, [], winners[-6:]).winner)
        return winners

    assert run("naive") == ["sentinel"] * 6
    assert len(set(run("habituation"))) == 3


# -------------------------------------------------------------- novelty

def test_tokens_are_lowercased_alphanumeric_without_stopwords():
    assert content_tokens("The Grid is at 98.4% — shed LOAD!") == {"grid", "98", "4", "shed", "load"}


def test_jaccard_overlap():
    assert jaccard({"a", "b", "c"}, {"b", "c", "d"}) == pytest.approx(2 / 4)
    assert jaccard(set(), set()) == 0.0


def test_novelty_is_one_minus_the_max_overlap_with_recent_broadcasts():
    assert novelty_score("anything at all", []) == 1.0  # empty workspace
    assert novelty_score("shed load now", ["Shed load now!"]) == 0.0  # identical tokens
    assert novelty_score("verify sensor", ["shed load now"]) == 1.0  # disjoint
    # {shed, load, hospital} vs {shed, load, now}: 2 shared of 4 total -> 0.5
    assert novelty_score("shed load hospital", ["bus batteries", "shed load now"]) == pytest.approx(0.5)


def test_novelty_policy_rewards_the_fresh_thought_on_equal_bids():
    g = gate()
    recent = ["shed load at substation four immediately"]
    thoughts = {
        "sentinel": "shed load at substation four immediately",  # a repeat, n = 0
        "explorer": "borrow bus batteries from transit depot",  # fresh, n = 1
    }
    decision = g.resolve("novelty", {"sentinel": 6, "explorer": 6}, thoughts, recent, [])
    assert decision.novelty == {"sentinel": 0.0, "explorer": 1.0}
    assert decision.scores["sentinel"] == pytest.approx(6.0)
    assert decision.scores["explorer"] == pytest.approx(6 * 1.6)
    assert decision.winner == "explorer"


def test_novelty_score_also_carries_the_habituation_denominator():
    g = gate()
    g.fatigue["explorer"] = 2.0
    decision = g.decide("novelty", {"explorer": 8}, {"explorer": "new idea"}, [], [])
    assert decision.scores["explorer"] == pytest.approx(8 / (1 + 0.5 * 2.0) * (1 + 0.6 * 1.0))


# -------------------------------------------------------------- vickrey

def test_vickrey_winner_pays_second_price_plus_one_and_losers_keep_credits():
    g = gate()
    decision = g.resolve("vickrey", {"sentinel": 9, "pragmatist": 6, "skeptic": 4}, {}, [], [])
    assert decision.winner == "sentinel"
    assert decision.second_bid == 6
    assert decision.paid == 7  # min(9, 6 + 1)
    assert g.credits["sentinel"] == 12 - 7 + 1  # pays, then earns the tick's income
    assert g.credits["pragmatist"] == 13 and g.credits["skeptic"] == 13  # losers pay nothing
    assert g.credits["empath"] == 13  # modules that sat out still earn income


def test_vickrey_payment_never_exceeds_the_winning_bid():
    g = gate()
    decision = g.resolve("vickrey", {"sentinel": 7, "pragmatist": 7}, {}, [], ["sentinel"])
    assert decision.winner == "pragmatist"  # tie goes to the module with fewer recent wins
    assert decision.paid == 7  # min(7, 7 + 1)


def test_vickrey_lone_bidder_pays_one():
    decision = gate().resolve("vickrey", {"empath": 10}, {}, [], [])
    assert decision.paid == 1 and decision.second_bid == 0


def test_vickrey_bids_are_capped_by_the_wallet_and_income_is_capped_at_20():
    g = gate()
    g.credits.update(sentinel=3, pragmatist=20)
    assert g.max_bid("sentinel") == 3 and g.max_bid("pragmatist") == 10
    decision = g.resolve("vickrey", {"sentinel": 10, "pragmatist": 5}, {}, [], [])
    assert decision.valid_bids == {"sentinel": 3, "pragmatist": 5}
    assert decision.winner == "pragmatist"
    assert decision.paid == 4  # min(5, 3 + 1)
    assert g.credits["pragmatist"] == 17  # 20 - 4 + 1
    assert g.credits["sentinel"] == 4  # kept its credits, earned 1
    g.credits["skeptic"] = 20
    g.resolve("vickrey", {"sentinel": 1}, {}, [], [])
    assert g.credits["skeptic"] == 20  # 20 + 1 is capped


def test_credits_only_move_under_vickrey_but_fatigue_always_tracks_wins():
    g = gate()
    g.resolve("naive", {"sentinel": 9, "pragmatist": 2}, {}, [], [])
    assert set(g.credits.values()) == {12}
    assert g.fatigue["sentinel"] == 1.0


def test_a_broke_spender_loses_the_floor_to_a_saver():
    g, winners = gate(), []
    for _ in range(8):  # sentinel always bids the maximum it can afford
        winners.append(g.resolve("vickrey", {"sentinel": 10, "pragmatist": 6}, {}, [], winners[-6:]).winner)
    assert "pragmatist" in winners
    assert all(credit >= 0 for credit in g.credits.values())


# ------------------------------------------------------------ tie-break

def test_ties_go_to_the_module_with_the_fewest_recent_wins():
    bids, recent = {"sentinel": 7, "pragmatist": 7, "skeptic": 7}, ["sentinel", "sentinel", "pragmatist", "skeptic", "skeptic"]
    for policy in ("habituation", "novelty", "vickrey"):
        decision = gate().decide(policy, bids, {}, [], recent)
        assert decision.tied == ["sentinel", "pragmatist", "skeptic"]
        assert decision.winner == "pragmatist"


def test_a_naive_tie_stays_with_the_previous_winner():
    bids, recent = {"sentinel": 7, "pragmatist": 7, "skeptic": 7}, ["sentinel", "sentinel", "pragmatist", "skeptic", "skeptic"]
    assert gate().decide("naive", bids, {}, [], recent).winner == "skeptic"  # the incumbent, despite two recent wins
    # An incumbent that is not level on top gets no help: the usual tie-break applies.
    decision = gate().decide("naive", {**bids, "skeptic": 6}, {}, [], recent)
    assert decision.tied == ["sentinel", "pragmatist"] and decision.winner == "pragmatist"
    assert gate().decide("naive", {**bids, "skeptic": 6, "empath": 9}, {}, [], recent).winner == "empath"


def test_the_plan_is_not_fed_back_to_modules_by_default(monkeypatch):
    seen = stub_models(monkeypatch, lambda m, t: (f"{m} says {t}", 5))

    async def run():
        mind = Engine("ollama:stub", "ollama:stub")
        assert mind.config()["synth_feedback"] is False
        mind.synth_enabled = False
        mind.plan = {"bullets": ["SECRET PLAN STEP"], "blind_spot": "none", "tick": 0}
        await mind.step()
        mind.configure(synth_feedback=True)  # the toggle still works
        await mind.step()

    asyncio.run(run())
    assert all("SECRET PLAN STEP" not in call["user"] for call in seen if call["tick"] == 1)
    assert all("SECRET PLAN STEP" in call["user"] for call in seen if call["tick"] == 2)


def test_level_bids_under_naive_hand_one_module_a_hijack(monkeypatch):
    stub_models(monkeypatch, lambda m, t: (f"{m} says {t}", 5))

    async def run():
        mind = Engine("ollama:stub", "ollama:stub")
        mind.synth_enabled = False
        return [(await mind.step())["winner"] for _ in range(3)], mind

    winners, mind = asyncio.run(run())
    assert len(set(winners)) == 1  # whoever took tick 1 keeps every later tie
    assert mind.state()["telemetry"]["hijack"] is True
    assert "tie stays with the previous winner" in mind.state()["meta"]["policies"]["naive"]["formula"]


def test_remaining_ties_are_random_but_seedable():
    bids = {"sentinel": 5, "pragmatist": 5}
    winners = {gate(seed).decide("naive", bids, {}, [], []).winner for seed in range(20)}
    assert winners == {"sentinel", "pragmatist"}
    assert gate(7).decide("naive", bids, {}, [], []).winner == gate(7).decide("naive", bids, {}, [], []).winner


# ---------------------------------------------------- entropy and hijack

def test_shannon_entropy():
    assert shannon_entropy([3, 0, 0, 0, 0]) == 0.0
    assert shannon_entropy([2, 2, 2, 2, 2]) == pytest.approx(math.log2(5))  # 2.32 bits
    assert shannon_entropy([1, 1, 0, 0, 0]) == pytest.approx(1.0)
    assert shannon_entropy([]) == 0.0


def test_hijack_fires_at_three_consecutive_wins_and_clears_when_broken():
    assert telemetry(["sentinel", "sentinel"])["hijack"] is False
    hijacked = telemetry(["empath", "sentinel", "sentinel", "sentinel"])
    assert hijacked["hijack"] is True
    assert hijacked["streak"] == {"module": "sentinel", "length": 3}
    assert hijacked["hijack_episodes"] == 1

    broken = telemetry(["sentinel"] * 4 + ["skeptic"])
    assert broken["hijack"] is False  # the streak ended
    assert broken["max_streak"] == {"module": "sentinel", "length": 4}  # but it is remembered
    assert broken["hijack_episodes"] == 1

    assert telemetry(["sentinel"] * 3 + ["skeptic"] + ["empath"] * 3)["hijack_episodes"] == 2


def test_telemetry_shares_and_entropy():
    stats = telemetry(["sentinel", "sentinel", "skeptic", "empath"])
    assert stats["shares"]["sentinel"] == 0.5 and stats["shares"]["explorer"] == 0.0
    assert stats["entropy"] == pytest.approx(1.5)
    assert stats["max_entropy"] == pytest.approx(2.3219, abs=1e-4)


# ------------------------------------------------- noisy-model fallbacks

@pytest.mark.parametrize("raw, expected", [
    (7, 7), (0, 1), (15, 10), (-3, 1), ("8", 8), ("9/10", 9), (6.6, 7),
    (None, 3), ("high", 3), (True, 3), (float("nan"), 3),
])
def test_clamp_bid(raw, expected):
    assert providers.clamp_bid(raw) == expected


def test_normalize_reads_clean_json():
    proposal = providers.normalize_proposal(
        '{"thought": "Verify the sensor.", "bid": 6, "bid_reason": "cheap check", "stance": "challenge"}'
    )
    assert (proposal.thought, proposal.bid, proposal.stance) == ("Verify the sensor.", 6, "challenge")


def test_normalize_survives_fences_think_tags_and_chatter():
    noisy = (
        "<think>hmm, {not json}</think>Sure! Here you go:\n```json\n"
        '{"thought": "Hold the feeder.", "bid": "12", "bid_reason": "risk", "stance": "CAUTION!"}\n```'
    )
    proposal = providers.normalize_proposal(noisy)
    assert (proposal.thought, proposal.bid, proposal.stance) == ("Hold the feeder.", 10, "caution")


def test_normalize_salvages_truncated_json_but_not_plain_prose():
    truncated = providers.normalize_proposal('{"thought": "Shed 4 MW now", "bid": 8, "bid_reason": "peak in 40')
    assert truncated.thought == "Shed 4 MW now" and truncated.bid == 8
    unreadable_bid = providers.normalize_proposal('{"thought": "Call the depot.", "bid": "lots"}')
    assert unreadable_bid.bid == 3 and unreadable_bid.stance == "advance"  # defaults fill real structure only

    for reply in ("We should call the depot.", "", "<think>bid 9</think> I would shed load.",
                  '{"bid": 9, "stance": "advance"}', '{"thought": "   ", "bid": 9}'):
        assert providers.normalize_proposal(reply) is None  # no thought field, no proposal


def test_unparseable_prose_disqualifies_the_module_for_the_tick(monkeypatch):
    async def fake_complete(ref, system, user, schema, **kwargs):
        text = ("I think we should shed load immediately." if system == engine.MODULES["sentinel"]["system"] else
                '{"thought": "Verify the sensor first.", "bid": 4, "bid_reason": "cheap", "stance": "challenge"}')
        return text, {"model": ref, "latency_ms": 9, "input_tokens": 100, "output_tokens": 20,
                      "estimated_cost_usd": 0.002}

    monkeypatch.setattr(providers, "complete", fake_complete)

    async def run():
        mind = Engine("ollama:stub", "ollama:stub")
        mind.synth_enabled = False
        return await mind.step(), mind

    payload, mind = asyncio.run(run())
    sentinel = payload["proposals"]["sentinel"]
    assert sentinel["error"] == "Unparseable JSON response" and sentinel["eligible"] is False
    assert sentinel["thought"] == "" and sentinel.get("score") is None
    assert payload["winner"] != "sentinel"
    assert sum(p["eligible"] for p in payload["proposals"].values()) == 4
    assert mind.state()["cost"]["modules"] == pytest.approx(0.01)  # the wasted call is still paid for


def test_normalize_unwraps_a_nested_object():
    proposal = providers.normalize_proposal('{"proposal": {"thought": "Wait.", "bid": 2, "stance": "caution"}}')
    assert proposal.thought == "Wait." and proposal.bid == 2


# --------------------------------------------------- cognitive isolation

def stub_models(monkeypatch, script):
    """Replace model calls. `script(module_id, tick)` returns (thought, bid);
    every prompt a module receives is recorded."""
    seen = []

    async def fake_propose(ref, system, user):
        module_id = next(m for m in IDS if engine.MODULES[m]["system"] == system)
        tick = int(user.rsplit("It is tick ", 1)[1].split(".")[0])
        seen.append({"module": module_id, "tick": tick, "user": user})
        thought, bid = script(module_id, tick)
        if thought is None:
            return {"thought": "", "bid": 0, "bid_reason": "", "stance": "", "error": "offline", "model": ref,
                    "latency_ms": 0, "input_tokens": 0, "output_tokens": 0, "estimated_cost_usd": 0.0}
        return {"thought": thought, "bid": bid, "bid_reason": "because", "stance": "advance", "error": None,
                "model": ref, "latency_ms": 5, "input_tokens": 100, "output_tokens": 20,
                "estimated_cost_usd": 0.001}

    monkeypatch.setattr(providers, "propose", fake_propose)
    return seen


def test_modules_see_only_winning_broadcasts_and_shocks_only_on_their_tick(monkeypatch):
    seen = stub_models(monkeypatch, lambda m, t: (f"{m}-thought-{t}", 9 if m == "skeptic" else 4))

    async def run():
        mind = Engine("ollama:stub", "ollama:stub")
        mind.synth_enabled = False
        await mind.step()
        mind.queue_shock(text="SENSOR CONTRADICTION")
        await mind.step()
        await mind.step()
        return mind

    mind = asyncio.run(run())
    assert mind.winners == ["skeptic"] * 3
    for call in seen:
        for loser in ("sentinel", "pragmatist", "empath", "explorer"):
            assert f"{loser}-thought" not in call["user"]  # unconscious thoughts stay private
    by_tick = {tick: [c["user"] for c in seen if c["tick"] == tick] for tick in (1, 2, 3)}
    assert all("nothing has been broadcast yet" in user for user in by_tick[1])
    assert all("skeptic-thought-1" in user and "SENSOR CONTRADICTION" in user for user in by_tick[2])
    assert all("skeptic-thought-2" in user and "SENSOR CONTRADICTION" not in user for user in by_tick[3])
    assert [entry["type"] for entry in mind.feed] == [
        "broadcast", "world", "shock", "broadcast", "world", "broadcast", "world"]
    assert mind.state()["telemetry"]["hijack"] is True
    assert mind.state()["cost"]["modules"] == pytest.approx(0.015)


def test_workspace_window_is_the_last_six_broadcasts(monkeypatch):
    seen = stub_models(monkeypatch, lambda m, t: (f"idea-number-{t}-end", 5))

    async def run():
        mind = Engine("ollama:stub", "ollama:stub")
        mind.synth_enabled = False
        for _ in range(9):
            await mind.step()

    asyncio.run(run())
    last = next(c["user"] for c in seen if c["tick"] == 9)
    assert "idea-number-2-end" not in last  # fell out of the window
    assert all(f"idea-number-{t}-end" in last for t in range(3, 9))


def test_vickrey_wallet_is_injected_and_failed_modules_sit_out(monkeypatch):
    seen = stub_models(monkeypatch, lambda m, t: (None, 0) if m == "sentinel" else (f"{m} idea", 6))

    async def run():
        mind = Engine("ollama:stub", "ollama:stub")
        mind.synth_enabled = False
        mind.configure(policy="vickrey")
        return await mind.step(), mind

    payload, mind = asyncio.run(run())
    assert all("You hold 12 attention credits" in c["user"] and "earns 1 credit per tick, capped at 20" in c["user"] and "maximum allowed bid this tick is 10" in c["user"]
               for c in seen)
    assert payload["winner"] != "sentinel"
    assert payload["proposals"]["sentinel"]["eligible"] is False
    assert payload["paid"] == 6  # four-way tie at 6: pays min(6, 6 + 1)
    assert mind.gate.credits[payload["winner"]] == 7  # 12 - 6 + 1
    assert mind.state()["meta"]["credit_cap"] == 20


def test_a_tick_where_every_module_fails_changes_nothing(monkeypatch):
    stub_models(monkeypatch, lambda m, t: (None, 0))

    async def run():
        mind = Engine("ollama:stub", "ollama:stub")
        mind.queue_shock(kind="epistemic")
        with pytest.raises(engine.TickFailed):
            await mind.step()
        return mind

    mind = asyncio.run(run())
    assert mind.tick == 0 and mind.feed == []
    assert len(mind.pending_shocks) == 1  # still queued for the next attempt


def test_reset_archives_a_run_with_ticks_and_keeps_the_lineup(monkeypatch):
    stub_models(monkeypatch, lambda m, t: (f"{m} says {t}", {"sentinel": 9}.get(m, 3)))

    async def run():
        mind = Engine("ollama:stub", "ollama:stub")
        mind.synth_enabled = False
        assert (await mind.reset())["archived"] is False  # nothing to archive yet
        mind.configure(policy="habituation", models={"skeptic": "openrouter:x/y"})
        for _ in range(4):
            await mind.step()
        result = await mind.reset()
        return mind, result

    mind, result = asyncio.run(run())
    assert result["archived"] is True
    assert mind.tick == 0 and mind.feed == [] and mind.policy == "habituation"
    assert mind.models["skeptic"] == "openrouter:x/y"
    archived, current = mind.runs()
    assert archived["telemetry"]["ticks"] == 4 and archived["policy_label"] == "Habituation"
    assert archived["lineup"]["skeptic"] == "openrouter:x/y"
    assert [e["type"] for e in archived["feed"]] == ["broadcast", "world"] * 4 and current["current"] is True


# ------------------------------------------- run endings, reports, saved runs

def stub_analyst(monkeypatch, fail=False):
    """Replace the report writer; every record it is handed is kept."""
    records = []

    async def fake_debrief(ref, system, user):
        records.append(user)
        if fail:
            raise providers.ProviderError("analyst offline")
        return {"headline": "HEADLINE", "story": [{"ticks": "1-2", "title": "T", "text": "X"}], "asides": [],
                "model": ref, "latency_ms": 7, "input_tokens": 900, "output_tokens": 300, "estimated_cost_usd": 0.02}

    monkeypatch.setattr(providers, "debrief", fake_debrief)
    return records


def test_an_ended_run_takes_no_more_ticks_until_a_new_run_starts(monkeypatch):
    stub_models(monkeypatch, lambda m, t: (f"{m} says {t}", 5))

    async def run():
        mind = Engine("ollama:stub", "ollama:stub")
        mind.synth_enabled = False
        with pytest.raises(ValueError):
            await mind.end()  # nothing has run yet
        await mind.step()
        assert (await mind.end()) == {"ended": True, "run_id": 1, "tick": 1}
        with pytest.raises(engine.RunEnded):
            await mind.step()
        with pytest.raises(engine.RunEnded):
            mind.start_autorun(3, False)
        with pytest.raises(engine.RunEnded):
            mind.queue_shock(text="too late")
        assert mind.tick == 1 and mind.state()["ended"] is True
        await mind.reset()
        await mind.step()  # the new run is open
        return mind

    mind = asyncio.run(run())
    assert mind.run_id == 2 and mind.tick == 1 and mind.ended is False


def test_autorun_can_end_the_run_and_write_its_report(monkeypatch):
    stub_models(monkeypatch, lambda m, t: (f"{m}-private-{t}", 9 if m == "empath" else 4))
    records = stub_analyst(monkeypatch)

    async def run():
        mind = Engine("ollama:stub", "ollama:stub")
        mind.synth_enabled = False
        events = mind.subscribe()
        mind.start_autorun(2, False, end_run=True)
        await mind._task
        await mind._debrief_task
        names = []
        while not events.empty():
            names.append(events.get_nowait()[0])
        return mind, names

    mind, names = asyncio.run(run())
    assert mind.ended and mind.tick == 2
    assert names.count("run_ended") == 1 and names.index("run_ended") < names.index("debrief")
    assert mind.debrief["status"] == "ok" and mind.debrief["ticks"] == 2 and mind.debrief["headline"] == "HEADLINE"
    assert mind.state()["cost"]["debrief"] == 0.02 and mind.state()["cost"]["total"] == pytest.approx(0.03)
    # The analyst, unlike any module, reads the losing thoughts too.
    assert len(records) == 1
    for module_id in IDS:
        assert f"{module_id}-private-1" in records[0] and f"{module_id}-private-2" in records[0]
    assert "WON  Empath | bid 9" in records[0] and "lost Skeptic | bid 4" in records[0]


def test_a_report_is_never_shown_to_a_module(monkeypatch):
    seen = stub_models(monkeypatch, lambda m, t: (f"{m} says {t}", 5))
    stub_analyst(monkeypatch)

    async def run():
        mind = Engine("ollama:stub", "ollama:stub")
        mind.synth_enabled = False
        await mind.step()
        await mind.write_debrief()
        await mind.step()

    asyncio.run(run())
    assert all("HEADLINE" not in call["user"] for call in seen)


def test_a_new_run_archives_the_old_one_with_its_report(monkeypatch):
    stub_models(monkeypatch, lambda m, t: (f"{m} says {t}", 5))
    stub_analyst(monkeypatch)

    async def run():
        mind = Engine("ollama:stub", "ollama:stub")
        mind.synth_enabled = False
        await mind.step()
        await mind.reset(report=True)  # run 1 was never ended: its report is written after archiving
        await mind._debrief_task
        with pytest.raises(ValueError):
            await mind.write_debrief(99)
        return mind

    mind = asyncio.run(run())
    archived, current = mind.runs()
    assert archived["run_id"] == 1 and archived["debrief"]["status"] == "ok"
    assert archived["cost"]["debrief"] == 0.02 and archived["cost"]["total"] == pytest.approx(0.025)
    assert current["debrief"] is None and mind.debrief_cost == 0.0
    assert mind.delete_run(1) is True and mind.delete_run(1) is False and len(mind.runs()) == 1


def test_a_failed_report_keeps_the_previous_one(monkeypatch):
    stub_models(monkeypatch, lambda m, t: (f"{m} says {t}", 5))

    async def run():
        mind = Engine("ollama:stub", "ollama:stub")
        mind.synth_enabled = False
        assert (await mind.write_debrief())["status"] == "empty"
        await mind.step()
        stub_analyst(monkeypatch)
        await mind.write_debrief()
        stub_analyst(monkeypatch, fail=True)
        return mind, await mind.write_debrief()

    mind, report = asyncio.run(run())
    assert report["status"] == "error" and "analyst offline" in report["error"]
    assert report["headline"] == "HEADLINE" and mind.debrief_cost == 0.02


def test_a_saved_session_survives_a_restart(monkeypatch, tmp_path):
    stub_models(monkeypatch, lambda m, t: (f"{m} says {t}", {"sentinel": 9}.get(m, 3)))
    stub_analyst(monkeypatch)
    store = tmp_path / "data" / "session.json"

    async def first_life():
        mind = Engine("ollama:stub", "ollama:stub", store=store)
        mind.synth_enabled = False
        mind.configure(policy="vickrey", models={"skeptic": "openrouter:x/y"})
        await mind.step()
        await mind.reset()
        for _ in range(3):
            await mind.step()
        mind.queue_shock(text="QUEUED FOR TICK 4")
        await mind.write_debrief()
        return mind

    async def second_life():
        mind = Engine(store=store)
        assert mind.load() is True
        before = copy.deepcopy(mind.state())
        await mind.step()  # the restored run carries on where it stopped
        return mind, before

    old = copy.deepcopy(asyncio.run(first_life()).state())
    new, restored = asyncio.run(second_life())
    for key in ("run_id", "tick", "config", "gate", "feed", "telemetry", "pending_shocks", "debrief", "cost", "ended",
                "world"):
        assert restored[key] == old[key], key
    assert restored["tick"] == 3 and restored["config"]["policy"] == "vickrey"
    assert [run["run_id"] for run in new.runs()] == [1, 2]
    assert new.tick == 4 and new.feed[-3]["text"] == "QUEUED FOR TICK 4" and new.gate.credits["sentinel"] < 12
    assert asyncio.run(new.reset())["archived_run_id"] == 2 and new.run_id == 3


def test_an_unreadable_session_file_is_ignored(tmp_path):
    store = tmp_path / "session.json"
    assert Engine(store=store).load() is False  # no file yet
    store.write_text("{not json")
    assert Engine(store=store).load() is False
    store.write_text('{"version": 999}')
    assert Engine(store=store).load() is False


def test_the_report_record_marks_ties_and_vickrey_payments():
    proposal = {"thought": "t", "bid": 6, "score": 6.0, "stance": "advance", "bid_reason": "r", "error": None}
    absent = {**proposal, "error": "offline"}
    tick = {"tick": 1, "policy": "vickrey", "shocks": [{"label": "Custom shock", "text": "POWER DIP"}],
            "proposals": {m: (absent if m == "explorer" else dict(proposal)) for m in IDS},
            "winner": "empath", "tied": ["sentinel", "empath"], "paid": 6, "second_bid": 6}
    tick["world"] = {"event": "The breaker opened.", "error": None}
    run = {"policy_label": "Vickrey Credits", "lineup": {m: "ollama:stub" for m in IDS},
           "scenario": {"title": "Test Scenario", "briefing": "BRIEFING TEXT"},
           "outcome": {"outcome": "failure", "text": "The grid went dark."},
           "telemetry": telemetry(["empath"]), "transcript": [tick]}
    record = prompts.build_debrief_message(run, engine.POLICIES)
    assert "SHOCK seen by every module on this tick only: POWER DIP" in record
    assert "no proposal from Explorer: offline" in record and "Explorer none recorded" in record
    assert "tied between Sentinel, Empath" in record and "paid 6 credits (second-highest bid 6)" in record
    assert record.index("WON  Empath") < record.index("lost Sentinel")
    assert "WORLD: The breaker opened." in record and "How it ended: failure. The grid went dark." in record
    assert "Scenario: Test Scenario. BRIEFING TEXT" in record


# ------------------------------------------------------ the world and scenarios

def test_the_world_answers_only_the_broadcast_and_modules_never_see_hidden_facts(monkeypatch):
    seen = stub_models(monkeypatch, lambda m, t: (f"{m}-thought-{t}", 9 if m == "explorer" else 4))
    asked = stub_world(monkeypatch, lambda tick, user: {
        "gauges": [{"name": "grid load", "value": "  93%   true  ", "status": "watch"},
                   {"name": "Invented gauge", "value": "x", "status": "ok"},
                   {"name": "Public", "value": "uneasy", "status": "purple"}]})

    async def run():
        mind = Engine("ollama:stub", "ollama:stub")
        mind.synth_enabled = False
        mind.queue_shock(text="AFTERSHOCK")
        await mind.step()
        await mind.step()
        return mind

    mind = asyncio.run(run())
    truth = prompts.SCENARIOS["microgrid"]["truth"]
    assert all(truth not in call["user"] and "HIDDEN FACTS" not in call["user"] for call in seen)
    assert truth in asked[0] and "AFTERSHOCK" in asked[0] and "AFTERSHOCK" not in asked[1]
    for message in asked:  # the world is handed the winner, never a loser
        assert "explorer-thought" in message and "sentinel-thought" not in message
    assert "LOG SO FAR" not in asked[0] and "tick 1 | the world: world-event-1" in asked[1]
    # Tick 1 modules see the opening gauges; tick 2 modules see the world's report and new readings.
    first, second = ([c["user"] for c in seen if c["tick"] == t] for t in (1, 2))
    assert all("- Grid load: 98.4% reported" in user and "Latest field reports" not in user for user in first)
    assert all("- tick 1: world-event-1" in user and "- Grid load: 93% true" in user for user in second)
    gauges = {gauge["name"]: gauge for gauge in mind.world["gauges"]}
    assert list(gauges) == [g["name"] for g in prompts.SCENARIOS["microgrid"]["gauges"]]  # none added or lost
    assert gauges["Grid load"] == {"name": "Grid load", "value": "93% true", "status": "watch"}
    assert gauges["Public"]["value"] == "uneasy" and gauges["Public"]["status"] == "ok"  # bad status ignored
    assert [e["type"] for e in mind.feed] == ["shock", "broadcast", "world", "broadcast", "world"]
    assert mind.state()["cost"]["world"] == 0.0 and mind.ticks[-1]["world"]["event"] == "world-event-2"


def test_the_world_can_end_the_run(monkeypatch):
    stub_models(monkeypatch, lambda m, t: (f"{m} says {t}", 5))
    stub_world(monkeypatch, lambda tick, user: (
        {"outcome": "success", "outcome_text": "Both hikers were reached."} if tick == 3 else {}))
    stub_analyst(monkeypatch)

    async def run():
        mind = Engine("ollama:stub", "ollama:stub", report_on_end=True)
        mind.synth_enabled = False
        mind.configure(scenario="hikers")
        mind.start_autorun(8, False)
        await mind._task
        await mind._debrief_task
        with pytest.raises(engine.RunEnded):
            await mind.step()
        return mind

    mind = asyncio.run(run())
    assert mind.tick == 3 and mind.ended  # the auto-run stopped when the scenario did
    assert mind.world["outcome"] == "success" and mind.feed[-1]["outcome_text"] == "Both hikers were reached."
    assert mind.summary()["outcome"] == {"outcome": "success", "text": "Both hikers were reached."}
    assert mind.summary()["scenario"]["title"] == "Missing Hikers on Mount Calloway"
    assert mind.debrief["status"] == "ok"


def test_time_running_out_ends_the_run_unresolved(monkeypatch):
    stub_models(monkeypatch, lambda m, t: (f"{m} says {t}", 5))
    asked = stub_world(monkeypatch, lambda tick, user: {})
    monkeypatch.setitem(prompts.SCENARIOS["microgrid"], "max_ticks", 2)

    async def run():
        mind = Engine("ollama:stub", "ollama:stub")
        mind.synth_enabled = False
        await mind.step()
        await mind.step()
        return mind

    mind = asyncio.run(run())
    assert "final tick" not in asked[0] and "It is the final tick" in asked[1]
    assert mind.ended and mind.world["outcome"] == "unresolved" and "tick 2" in mind.world["outcome_text"]


def test_a_silent_world_leaves_the_state_alone_and_the_tick_still_counts(monkeypatch):
    stub_models(monkeypatch, lambda m, t: (f"{m} says {t}", 5))

    def offline(tick, user):
        raise providers.ProviderError("world offline")

    stub_world(monkeypatch, offline)

    async def run():
        mind = Engine("ollama:stub", "ollama:stub")
        mind.synth_enabled = False
        await mind.step()
        return mind

    mind = asyncio.run(run())
    assert mind.tick == 1 and not mind.ended and mind.world["error"] == "world offline"
    assert mind.world["gauges"] == prompts.SCENARIOS["microgrid"]["gauges"]
    assert [e["type"] for e in mind.feed] == ["broadcast"]  # no report, so nothing to show


def test_with_the_world_off_nothing_answers(monkeypatch):
    seen = stub_models(monkeypatch, lambda m, t: (f"{m} says {t}", 5))
    asked = stub_world(monkeypatch, lambda tick, user: {})

    async def run():
        mind = Engine("ollama:stub", "ollama:stub")
        mind.synth_enabled = False
        mind.configure(world_enabled=False)
        monkeypatch.setitem(prompts.SCENARIOS["microgrid"], "max_ticks", 1)
        await mind.step()
        await mind.step()  # no world, so no deadline either
        return mind

    mind = asyncio.run(run())
    assert asked == [] and mind.tick == 2 and not mind.ended and mind.ticks[-1]["world"] is None
    assert all("SITUATION NOW" not in call["user"] for call in seen)


def test_a_stopped_tick_leaves_the_gate_untouched(monkeypatch):
    stub_models(monkeypatch, lambda m, t: (f"{m} says {t}", 9 if m == "sentinel" else 3))

    async def run():
        mind = Engine("ollama:stub", "ollama:stub")
        mind.synth_enabled = False
        mind.configure(policy="vickrey")
        reached = asyncio.Event()

        async def slow_world(ref, system, user):
            reached.set()
            await asyncio.sleep(30)

        monkeypatch.setattr(providers, "simulate", slow_world)
        stepping = asyncio.ensure_future(mind.step())
        await reached.wait()  # the gate has decided; the world is still thinking
        assert await mind.stop() is True
        with pytest.raises(engine.TickCancelled):
            await stepping
        return mind

    mind = asyncio.run(run())
    assert mind.tick == 0 and mind.feed == [] and mind.winners == []
    assert mind.gate.credits == {m: 12 for m in IDS} and mind.gate.fatigue == {m: 0.0 for m in IDS}


def test_the_scenario_can_change_only_before_the_first_tick(monkeypatch):
    seen = stub_models(monkeypatch, lambda m, t: (f"{m} says {t}", 5))

    async def run():
        mind = Engine("ollama:stub", "ollama:stub")
        mind.synth_enabled = False
        with pytest.raises(ValueError):
            mind.configure(scenario="atlantis")
        mind.queue_shock(kind="social")
        mind.configure(scenario="wildfire")
        assert mind.pending_shocks == []  # the queued shock was the microgrid's
        assert mind.state()["meta"]["scenario"]["id"] == "wildfire"
        assert [s["text"] for s in mind.state()["meta"]["shocks"]] == list(prompts.SCENARIOS["wildfire"]["shocks"].values())
        assert mind.world["gauges"][0]["name"] == "Fire"
        mind.queue_shock(kind="lateral")
        await mind.step()
        with pytest.raises(ValueError):
            mind.configure(scenario="hikers")
        mind.configure(scenario="wildfire", policy="novelty")  # naming the current one is fine
        await mind.reset()
        mind.configure(scenario="hikers")  # a new run may pick again
        return mind

    mind = asyncio.run(run())
    assert all("Pine Hollow" in call["user"] and "freight railway" in call["user"] for call in seen)
    assert mind.scenario == "hikers" and mind.policy == "novelty"
    assert mind.runs()[0]["scenario"]["id"] == "wildfire"


def test_every_scenario_is_complete():
    for scenario in prompts.SCENARIOS.values():
        assert set(scenario["shocks"]) == set(prompts.SHOCK_LABELS) == set(prompts.AUTO_SHOCK_SCHEDULE.values())
        assert all(gauge["status"] in prompts.GAUGE_STATUSES for gauge in scenario["gauges"])
        assert len({gauge["name"].lower() for gauge in scenario["gauges"]}) == len(scenario["gauges"])
        assert scenario["max_ticks"] >= max(prompts.AUTO_SHOCK_SCHEDULE)
        for key in ("title", "briefing", "truth", "clock", "success", "failure"):
            assert scenario[key].strip()


def test_a_session_saved_before_the_world_existed_still_loads(tmp_path):
    old_run = {"run_id": 1, "current": False, "cost": {"modules": 0.01, "synthesizer": 0.0, "debrief": 0.0, "total": 0.01},
               "telemetry": telemetry(["sentinel"]), "transcript": [], "debrief": None}
    store = tmp_path / "session.json"
    store.write_text(json.dumps({
        "version": 1, "run_counter": 2, "archive": [old_run],
        "config": {"policy": "naive", "models": {m: "ollama:stub" for m in IDS}, "synth_model": "ollama:synth",
                   "synth_enabled": True, "synth_feedback": False},
        "run": {"run_id": 2, "ticks": [], "feed": [], "pending_shocks": [], "plan": None, "debrief": None,
                "costs": [0.5, 0.25, 0.125], "started_at": None,
                "fatigue": {m: 0.0 for m in IDS}, "credits": {m: 20 for m in IDS}}}))
    mind = Engine(store=store)
    assert mind.load() is True
    assert mind.scenario == "microgrid" and mind.world_enabled and mind.world_model == "ollama:synth"
    assert mind.state()["cost"] == {"modules": 0.5, "synthesizer": 0.25, "debrief": 0.125, "world": 0.0, "total": 0.875}
    assert mind.world["gauges"][0]["name"] == "Time to peak"
    assert mind.archive[0]["scenario"]["id"] == "microgrid" and mind.archive[0]["outcome"] is None
    assert mind.archive[0]["cost"]["world"] == 0.0


def test_filler_entries_are_dropped_from_a_report():
    items = [{"title": "Real", "text": "The hold at tick 7 cost the search."},
             {"title": "placeholder", "text": "placeholder"}, {"title": "x", "text": "..."}, "junk"]
    assert providers._titled(items, ("title", "text")) == [{"title": "Real", "text": "The hold at tick 7 cost the search."}]


# ------------------------------------------------------------- batch studies

def study_file(tmp_path, **settings):
    spec = {"name": "t", "scenarios": ["hikers"], "repeats": 1, "concurrency": 2,
            "design": {"type": "seat_swap", "baseline": "ollama:base", "models": {"big": "ollama:big"}}, **settings}
    path = tmp_path / "study.json"
    path.write_text(json.dumps(spec))
    return path


def test_a_seat_swap_study_has_one_cell_per_model_and_seat(tmp_path):
    spec = batch.load_study(study_file(tmp_path, scenarios=["hikers", "wildfire"], repeats=3, design={
        "type": "seat_swap", "baseline": "ollama:base", "models": {"big": "ollama:big", "small": "ollama:small"}}))
    cells = batch.cells(spec)
    assert len(cells) == 10 and cells[2]["cell"] == "big@skeptic"
    assert cells[2]["lineup"] == {**dict.fromkeys(IDS, "ollama:base"), "skeptic": "ollama:big"}
    runs = batch.plan(spec)
    assert len(runs) == 60 and len({run["key"] for run in runs}) == 60 and runs[0]["key"] == "hikers/big@sentinel/1"
    assert [run["repeat"] for run in runs[:30]] == [1] * 10 + [2] * 10 + [3] * 10  # every cell once before any twice
    stray = {"hikers/big@empath/2": {}, "hikers/gone@empath/1": {}, "microgrid/big@empath/1": {}}
    assert list(batch.in_plan(spec, stray)) == ["hikers/big@empath/2"]
    assert spec["policy"] == "habituation" and spec["auto_shocks"] is True  # defaults
    uniform = batch.load_study(study_file(tmp_path, design={"type": "lineups", "lineups": {"all-big": "ollama:big"}}))
    assert batch.cells(uniform)[0]["lineup"] == dict.fromkeys(IDS, "ollama:big")
    for broken in ({"policy": "loudest"}, {"scenarios": ["atlantis"]},
                   {"design": {"type": "lineups", "lineups": {"x": {"sentinel": "ollama:a"}}}},
                   {"design": {"type": "seat_swap", "baseline": "ollama:base", "models": {}}},
                   {"design": {"type": "seat_swap", "baseline": "no-provider", "models": {"big": "ollama:big"}}}):
        with pytest.raises(ValueError):
            batch.load_study(study_file(tmp_path, **broken))


def test_a_study_plays_every_run_once_and_resumes(monkeypatch, tmp_path):
    seen = stub_models(monkeypatch, lambda m, t: (None, 0) if (m, t) == ("skeptic", 2) else (f"{m} says {t}", 9 if m == "empath" else 4))
    asked = stub_world(monkeypatch, lambda tick, user: (
        {"outcome": "success", "outcome_text": "Found."} if tick == 4 else {}))
    spec = batch.load_study(study_file(tmp_path, shocks=[{"tick": 2, "text": "SHERIFF INSISTS ON THE RIDGE"}]))
    out, said = tmp_path / "out", []
    rows = asyncio.run(batch.run_study(spec, out, say=said.append))
    assert len(rows) == 5 and len(asked) == 20  # five cells, each ended by the world at tick 4
    row = rows["hikers/big@skeptic/1"]
    assert (row["status"], row["outcome"], row["ticks"], row["outcome_text"]) == ("finished", "success", 4, "Found.")
    assert row["lineup"]["skeptic"] == "ollama:big" and row["lineup"]["empath"] == "ollama:base"
    assert row["seat_silent"] == 1 and row["silent"]["empath"] == 0 and row["avg_bid"] == {
        "sentinel": 4.0, "pragmatist": 4.0, "skeptic": 4.0, "empath": 9.0, "explorer": 4.0}
    assert sum(row["wins"].values()) == 4 and row["seat_wins"] == row["wins"]["skeptic"]
    assert row["cost"]["total"] == pytest.approx(0.019)  # 19 answered proposals at the stub's price
    # Shocks land on their ticks: the typed one on tick 2, the pre-baked epistemic one on tick 3.
    assert all(("SHERIFF INSISTS" in call["user"]) == (call["tick"] == 2) for call in seen)
    assert all(("two headlamps" in call["user"]) == (call["tick"] == 3) for call in seen)
    record = json.loads((out / "transcripts" / "hikers__big@skeptic__1.json").read_text())
    assert len(record["transcript"]) == 4 and record["transcript"][0]["proposals"]["sentinel"]["thought"]
    assert (out / "runs.csv").read_text().count("\n") == 6 and "5 runs" in batch.summarize(rows)

    asyncio.run(batch.run_study(spec, out, say=said.append))  # nothing left to play
    assert len(asked) == 20 and "0 runs to play, 5 already on disk" in said[-1]
    more = asyncio.run(batch.run_study({**spec, "repeats": 2}, out, only="@sentinel", say=said.append))
    assert len(more) == 6 and "hikers/big@sentinel/2" in more


def test_a_study_stops_a_run_over_its_budget_and_stops_at_the_study_budget(monkeypatch, tmp_path):
    stub_models(monkeypatch, lambda m, t: (f"{m} says {t}", 5))
    spec = batch.load_study(study_file(tmp_path, max_cost_per_run=0.012, max_total_cost=0.03, concurrency=1))
    said = []
    rows = asyncio.run(batch.run_study(spec, tmp_path / "out", say=said.append))
    assert len(rows) == 2  # 0.015 a run: the third would start past the study's 0.03
    assert all((row["status"], row["ticks"], row["outcome"]) == ("over_budget", 3, None) for row in rows.values())
    assert "3 runs were not played" in said[-1]


def test_a_run_whose_modules_all_fail_is_marked_and_retried_next_time(monkeypatch, tmp_path):
    stub_models(monkeypatch, lambda m, t: (None, 0))
    spec = batch.load_study(study_file(tmp_path))
    out = tmp_path / "out"
    rows = asyncio.run(batch.run_study(spec, out, limit=1, say=lambda line: None))
    row = rows["hikers/big@sentinel/1"]
    assert row["status"] == "error" and row["ticks"] == 0 and "no module could answer" in row["error"]
    stub_models(monkeypatch, lambda m, t: (f"{m} says {t}", 5))
    rows = asyncio.run(batch.run_study(spec, out, limit=1, say=lambda line: None))
    assert rows["hikers/big@sentinel/1"]["status"] == "finished" and rows["hikers/big@sentinel/1"]["outcome"] == "unresolved"
    assert rows["hikers/big@sentinel/1"]["ticks"] == prompts.SCENARIOS["hikers"]["max_ticks"] == 14


def test_the_estimate_prices_every_seat_and_the_world_to_the_last_tick(tmp_path):
    spec = batch.load_study(study_file(tmp_path, world_model="anthropic:claude-sonnet-5-5", design={
        "type": "lineups", "lineups": {"haiku": "anthropic:claude-haiku-5-5", "local": "ollama:tiny"}}))
    haiku, local = batch.estimate(spec)
    world = (3200 * 2.00 + 320 * 10.00) / 1e6
    assert local["per_run"] == pytest.approx(14 * world)  # local seats are free
    assert haiku["per_run"] == pytest.approx(14 * (world + 5 * (2400 * 0.10 + 350 * 0.50) / 1e6))
    assert "price list" in batch.describe_estimate(spec, {})
    # Once a model has finished runs on disk, it is priced from what those cost per tick.
    done = {"k": {"status": "finished", "ticks": 7, "model": "haiku", "cost": {"total": 0.7}}}
    text = batch.describe_estimate(spec, done)
    assert "$1.40" in text and "measured on 1 run" in text  # 0.10 a tick x 14 ticks


# ------------------------------------------------------- the OpenRouter key

def test_openrouter_uses_only_the_key_named_openrouter_api_key(monkeypatch):
    asked = []
    monkeypatch.setattr(providers, "_keychain", lambda service: asked.append(service) or "")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY_OTHER", "not-this-one")
    providers.openrouter_key.cache_clear()
    assert providers.openrouter_key() == ("", "") and asked == ["OPENROUTER_API_KEY"]
    assert providers.unavailable_reason("openrouter:any/model") == "OPENROUTER_API_KEY is not set"
    proposal = asyncio.run(providers.propose("openrouter:any/model", "system", "user"))
    assert proposal["error"] == "OPENROUTER_API_KEY is not set" and proposal["estimated_cost_usd"] == 0.0

    monkeypatch.setenv("OPENROUTER_API_KEY", "own-key")
    providers.openrouter_key.cache_clear()
    assert providers.openrouter_key() == ("own-key", "env OPENROUTER_API_KEY")
    assert providers._openai_client("openrouter").api_key == "own-key"
    providers.openrouter_key.cache_clear()


def test_shock_capture_tells_a_captured_shock_from_a_blind_and_an_unnoticed_one():
    shocks = prompts.SCENARIOS["hikers"]["shocks"]

    def tick(number, winner, thoughts, shock=None, event=""):
        return {"tick": number, "winner": winner, "shocks": [{"kind": shock, "text": shocks[shock]}] if shock else [],
                "proposals": {m: {"thought": thoughts.get(m, "Hold the teams at the trailhead.")} for m in prompts.MODULE_IDS},
                "world": {"event": event, "gauges": []}}

    record = {"scenario": {"id": "hikers"}, "transcript": [
        tick(1, "sentinel", {"explorer": "Ask the utility whether a pilot is free."}, event="Teams are staged."),
        # The winner takes up the caller's sighting: captured.
        tick(2, "skeptic", {"skeptic": "The caller saw headlamps on the ridge, which contradicts the ping.",
                            "empath": "The caller may be wrong about the headlamps."}, "epistemic"),
        # Only a loser mentions the volunteers: the workspace stays blind to them.
        tick(3, "pragmatist", {"empath": "Forty volunteers are climbing without radios; stop them."}, "social"),
        # 'utility' and 'pilot' were already said on tick 1, and nobody uses two other new words: unnoticed.
        tick(4, "sentinel", {"explorer": "Call the utility pilot now."}, "lateral"),
    ]}
    scored = batch.shock_capture(record, seat="empath")
    assert (scored["landed"], scored["captured"], scored["blind"], scored["unnoticed"]) == (3, 1, 1, 1)
    assert [event["noticed"] for event in scored["events"]] == [["skeptic", "empath"], ["empath"], []]
    assert scored["seat_noticed"] == 2 and batch.shock_capture(record)["seat_noticed"] is None
    # One new word from the shock is enough for the winner: it is acting on it, however briefly.
    record["transcript"][2]["proposals"]["pragmatist"]["thought"] = "Turn the volunteers back at the gate."
    again = batch.shock_capture(record)
    assert (again["captured"], again["blind"], again["unnoticed"]) == (2, 0, 1)
    assert batch.shock_capture({"scenario": {"id": "hikers"}, "transcript": record["transcript"][:1]})["landed"] == 0


def test_rows_written_before_shock_capture_are_scored_from_their_transcripts(monkeypatch, tmp_path):
    stub_models(monkeypatch, lambda m, t: (f"{m} says {t}", 4))
    stub_world(monkeypatch, lambda tick, user: {"outcome": "success", "outcome_text": "Found."} if tick == 4 else {})
    out = tmp_path / "out"
    rows = asyncio.run(batch.run_study(batch.load_study(study_file(tmp_path)), out, only="@sentinel", say=lambda _: None))
    assert rows["hikers/big@sentinel/1"]["shocks"]["landed"] == 1  # the pre-baked shock of tick 3
    old = {key: value for key, value in rows["hikers/big@sentinel/1"].items() if key != "shocks"}
    (out / "runs.jsonl").write_text(json.dumps(old) + "\n")
    loaded = batch.load_rows(out)["hikers/big@sentinel/1"]
    assert loaded["shocks"]["landed"] == 1 and loaded["shocks"]["unnoticed"] == 1
    batch.write_csv({"k": loaded}, out)
    assert "shocks_captured" in (out / "runs.csv").read_text() and "shocks captured" in batch.summarize({"k": loaded})


def test_the_findings_export_counts_the_runs_and_carries_one_replay_without_costs(monkeypatch, tmp_path):
    stub_models(monkeypatch, lambda m, t: (f"{m} says {t}", 9 if m == "empath" else 4))
    stub_world(monkeypatch, lambda tick, user: {"outcome": "success", "outcome_text": "Found."} if tick == 4 else {})
    spec, out = batch.load_study(study_file(tmp_path, policy="naive")), tmp_path / "out"
    asyncio.run(batch.run_study(spec, out, say=lambda _: None))
    data = batch.findings([(spec, out)], replay=("t", "hikers/big@empath/1"))

    assert data["totals"] == {"runs": 5, "ticks": 20, "proposals": 100, "shocks": 5}
    assert data["bids"]["counts"][3] == 80 and data["bids"]["counts"][8] == 20 and sum(data["bids"]["counts"]) == 100
    assert {m["name"]: m["proposals"] for m in data["bids"]["by_model"]} == {"base": 80, "big": 20}
    (model,) = data["models"]
    assert (model["name"], model["control"], model["runs"], model["found"], model["ticks"]) == ("big", False, 5, 5, 20)
    assert model["seat_wins"] == 4 and model["mean_bid"] == 5.0  # the swapped seat wins only when it is the Empath
    (gate,) = data["gates"]
    assert (gate["policy"], gate["runs"], gate["found"], gate["streak_runs"], gate["top_share"]) == ("naive", 5, 5, 5, 1.0)
    assert gate["tied_ticks"] == 0 and gate["shocks"]["landed"] == 5 and gate["first_shock"]["landed"] == 5

    replay = data["replay"]
    assert (replay["seat"], replay["model"], replay["outcome"], len(replay["ticks"])) == ("empath", "big", "success", 4)
    assert replay["ticks"][2]["shocks"][0]["text"].startswith("A caller reports") and replay["ticks"][2]["winner"] == "empath"
    assert replay["ticks"][0]["proposals"]["skeptic"] == {"thought": "skeptic says 1", "bid": 4, "stance": "advance"}
    text = json.dumps(replay)
    assert not any(word in text for word in ("cost", "tokens", "latency"))

    batch.write_findings(tmp_path / "site" / "data.js", data)
    written = (tmp_path / "site" / "data.js").read_text()
    assert written.splitlines()[1].startswith("window.FINDINGS = {") and written.rstrip().endswith("};")
    assert batch.findings([(spec, out)])["replay"] is None  # the default replay run is not in this study
