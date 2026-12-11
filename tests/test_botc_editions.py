"""Comprehensive tests for Bad Moon Rising (BMR), Sects & Violets (S&V), Live GM editions, and visual themes."""

import asyncio
import json
import random

import pytest
import websockets

from botc_roles import ALL_ROLE_DESCRIPTIONS, SCRIPTS, botc_role_category, script_all_roles
from web.botc_engine import BotcEngine
from web.botc_live_engine import BotcLiveEngine
from web.server import GameRoom, start_server


def make_players(n: int) -> list[tuple[str, str]]:
    return [(f"p{i}", f"Player{i}") for i in range(1, n + 1)]


def submit_all_night(
    eng: BotcEngine,
    overrides: dict[str, dict] | None = None,
    rng: random.Random | None = None,
) -> None:
    overrides = overrides or {}
    rng = rng or random.Random(1)
    for pid in list(eng._required_night_submitters()):
        if pid in eng.night_submissions:
            continue
        prompt = eng._night_prompt_for(pid)
        if pid in overrides:
            ov = overrides[pid]
            eng.submit_night_action(
                pid,
                ov.get("targets", []),
                role=ov.get("role"),
                skip=bool(ov.get("skip", False)),
            )
        elif prompt["type"] == "decoy":
            eng.submit_night_action(pid, [], skip=True)
        else:
            picks = int(prompt.get("picks", 0))
            targets = prompt["allowed"][:picks] if picks > 0 else []
            role = prompt["role_choices"][0] if prompt.get("role_choices") else None
            eng.submit_night_action(pid, targets, role=role, skip=False)


def advance_dawn(eng: BotcEngine) -> None:
    if eng.phase == "night_results":
        eng.ready_for_dawn("p1", force=True)


# ------------------------------------------------------------------
# 1. Script Data Integrity
# ------------------------------------------------------------------

def test_all_three_scripts_complete_and_valid():
    assert set(SCRIPTS.keys()) == {"tb", "bmr", "snv"}
    assert len(script_all_roles("tb")) == 22
    assert len(script_all_roles("bmr")) == 25
    assert len(script_all_roles("snv")) == 25
    for sid in ("tb", "bmr", "snv"):
        for r in script_all_roles(sid):
            assert r in ALL_ROLE_DESCRIPTIONS, f"Missing description for {r}"
            assert botc_role_category(r) in ("Townsfolk", "Outsider", "Minion", "Demon")


# ------------------------------------------------------------------
# 2. Bad Moon Rising (Autonomous GM) Mechanics
# ------------------------------------------------------------------

def test_bmr_grandmother_pukka_da_fool_assassin_and_gambler():
    players = make_players(8)
    setup = {
        "roles": {
            "p1": "Grandmother",
            "p2": "Fool",
            "p3": "Gambler",
            "p4": "Chambermaid",
            "p5": "Gossip",
            "p6": "Devil's Advocate",
            "p7": "Assassin",
            "p8": "Pukka",
        },
        "grandchild_id": "p5",
        "bluffs": ["Sailor", "Exorcist", "Pacifist"],
    }
    eng = BotcEngine(players, script="bmr", rng=random.Random(1), preset_setup=setup)
    assert eng.game_type == "botc_bmr"
    assert eng.public_state()["theme"] == "bmr"

    # Night 1: Pukka poisons p5 (Grandchild), DA protects p2 (Fool)
    submit_all_night(eng, overrides={
        "p8": {"targets": ["p5"]},
        "p6": {"targets": ["p2"]},
        "p4": {"targets": ["p6", "p8"]},
    })
    assert eng.phase == "night_results"
    assert any("Player5" in m and "Gossip" in m for m in eng.night_briefings["p1"])
    assert any("**2**" in m for m in eng.night_briefings["p4"])  # Both p6 & p8 woke!

    advance_dawn(eng)
    # Day 1: DA protected p2 -> executing p2 does NOT kill them!
    eng.nominate("p1", "p2")
    for p in ("p1", "p3", "p4", "p5"):
        eng.cast_vote(p, "yes")
    eng.close_vote()
    eng.toggle_end_day_ready("p1", force=True)  # Executes p2 -> saved by DA -> Night 2!
    assert "p2" in eng.alive
    assert eng.night == 2

    # Night 2: Pukka poisons p4 -> previous victim p5 dies (AND Grandmother p1 dies too!)
    # Gambler (p3) guesses WRONG on p8 ("Sailor" instead of "Pukka") -> Gambler dies!
    # Assassin (p7) kills p2 (Fool) -> PIERCES Fool's 1st-death immunity!
    submit_all_night(eng, overrides={
        "p8": {"targets": ["p4"]},
        "p6": {"targets": ["p4"]},
        "p3": {"targets": ["p8"], "role": "Sailor"},
        "p7": {"targets": ["p2"]},
        "p4": {"targets": ["p3", "p7"]},
    })
    assert "p5" not in eng.alive  # Pukka delayed kill
    assert "p1" not in eng.alive  # Grandmother died with grandchild!
    assert "p3" not in eng.alive  # Gambler wrong guess!
    assert "p2" not in eng.alive  # Assassin pierced Fool!


def test_bmr_po_charge_and_lunatic_and_zombuul_and_mastermind():
    # A. Po charges Night 2 -> picks 3 kills on Night 3!
    players = make_players(7)
    setup = {
        "roles": {
            "p1": "Chambermaid", "p2": "Gossip", "p3": "Fool", "p4": "Tea Lady",
            "p5": "Lunatic", "p6": "Mastermind", "p7": "Po",
        },
        "lunatic_shown_as": "Po",
        "bluffs": ["Sailor", "Exorcist", "Courtier"],
    }
    eng = BotcEngine(players, script="bmr", rng=random.Random(2), preset_setup=setup)
    # Lunatic thinks they are Po (Evil) and gets fake Demon info
    lun = eng.player_state("p5")
    assert lun["me"]["shown_role"] == "Po"
    assert "Lunatic" not in str(lun)
    # Real Demon (p7) is told who the Lunatic is!
    assert "Player5" in eng.player_state("p7")["action"]["evil_info"]

    submit_all_night(eng)
    advance_dawn(eng)
    eng.toggle_end_day_ready("p1", force=True)  # Night 2

    # Po skips to charge; Lunatic picks p1 -> real Demon informed!
    submit_all_night(eng, overrides={
        "p7": {"skip": True},
        "p5": {"targets": ["p1"]},
    })
    assert eng.po_charged is True
    assert any("Lunatic" in m and "Player1" in m for m in eng.night_briefings["p7"])

    advance_dawn(eng)
    eng.toggle_end_day_ready("p1", force=True)  # Night 3
    assert eng._night_prompt_for("p7")["picks"] == 3  # Po gets 3 kills!

    # B. Mastermind extra day after Demon executed
    eng2 = BotcEngine(players, script="bmr", rng=random.Random(3), preset_setup=setup)
    submit_all_night(eng2)
    advance_dawn(eng2)
    # Execute Po (p7) while Mastermind (p6) is alive -> game continues for Mastermind Day!
    eng2.nominate("p1", "p7")
    for p in ("p1", "p2", "p3", "p4"):
        eng2.cast_vote(p, "yes")
    eng2.close_vote()
    eng2.toggle_end_day_ready("p1", force=True)
    assert eng2.mastermind_day is True
    assert eng2.phase == "night_actions"
    submit_all_night(eng2)
    advance_dawn(eng2)
    # Execute Good player (p1) on Mastermind day -> Evil wins!
    eng2.nominate("p2", "p1")
    for p in ("p2", "p3", "p4", "p6"):
        eng2.cast_vote(p, "yes")
    eng2.close_vote()
    eng2.toggle_end_day_ready("p2", force=True)
    assert eng2.phase == "game_over"
    assert eng2.winner == "Evil"


def test_bmr_zombuul_fake_death_and_gossip():
    players = make_players(5)
    setup = {
        "roles": {"p1": "Gossip", "p2": "Fool", "p3": "Sailor", "p4": "Assassin", "p5": "Zombuul"},
        "bluffs": ["Grandmother", "Exorcist", "Pacifist"],
    }
    eng = BotcEngine(players, script="bmr", rng=random.Random(4), preset_setup=setup)
    submit_all_night(eng, overrides={"p3": {"targets": ["p3"]}})
    advance_dawn(eng)

    # Gossip makes TRUE statement ("p5 is Evil")
    eng.claim_gossip("p1", "is_evil", "p5")
    assert eng.gossip_true_today is True

    # Execute Zombuul (p5) -> 1st death is FAKE (appears dead, game continues!)
    eng.nominate("p1", "p5")
    for p in ("p1", "p2", "p3"):
        eng.cast_vote(p, "yes")
    eng.close_vote()
    eng.toggle_end_day_ready("p1", force=True)
    assert eng.zombuul_fake_dead is True
    assert eng.phase != "game_over"
    assert eng.is_visibly_alive("p5") is False
    assert "p5" in eng.alive  # Secretly alive!


# ------------------------------------------------------------------
# 3. Sects & Violets (Autonomous GM) Mechanics
# ------------------------------------------------------------------

def test_snv_clockmaker_vortox_evil_twin_dreamer_savant_artist_juggler_witch():
    players = make_players(8)
    setup = {
        "roles": {
            "p1": "Clockmaker",
            "p2": "Dreamer",
            "p3": "Savant",
            "p4": "Artist",
            "p5": "Juggler",
            "p6": "Witch",
            "p7": "Evil Twin",
            "p8": "Vortox",
        },
        "good_twin_id": "p1",
        "bluffs": ["Oracle", "Flowergirl", "Town Crier"],
    }
    eng = BotcEngine(players, script="snv", rng=random.Random(10), preset_setup=setup)
    assert eng.game_type == "botc_snv"
    assert eng.public_state()["theme"] == "snv"

    # Evil Twin & Good Twin learn each other immediately at setup!
    assert any("Good Twin" in line and "Player1" in line for line in eng.player_state("p7")["me"]["extra_info"])
    assert any("Evil Twin" in line and "Player7" in line for line in eng.player_state("p1")["me"]["extra_info"])

    # Night 1: Witch curses p2; Dreamer checks p8 (Vortox -> Townsfolk info MUST be FALSE!)
    submit_all_night(eng, overrides={
        "p2": {"targets": ["p8"]},
        "p6": {"targets": ["p2"]},
    })
    assert eng.phase == "night_results"
    # True Clockmaker distance between p8 (Vortox) and p7 (Evil Twin) is 1, so Vortox forces != 1!
    cm_msg = next(m for m in eng.night_briefings["p1"] if "Clockmaker" in m)
    assert "**1**" not in cm_msg
    # Dreamer checked Vortox under Vortox -> must NOT show "Vortox"!
    dr_msg = next(m for m in eng.night_briefings["p2"] if "Dreamer" in m)
    assert "Vortox" not in dr_msg

    advance_dawn(eng)

    # Day 1 abilities: Savant, Artist, Juggler
    eng.use_savant("p3")
    assert any("Savant" in e["text"] for e in eng.private_logs["p3"])
    eng.use_artist("p4", "target_evil", target_a="p8")
    # Under Vortox, Artist asking "Is p8 (Vortox) Evil?" gets FALSE -> NO!
    assert any("Artist Q:" in e["text"] and "**NO**" in e["text"] for e in eng.private_logs["p4"])
    eng.use_juggler("p5", {"p8": "Vortox", "p7": "Evil Twin"})
    assert "p5" in eng.juggler_guesses

    # Witch-cursed p2 nominates p3 -> p2 dies immediately from Witch curse!
    eng.nominate("p2", "p3")
    assert "p2" not in eng.alive
    eng.close_vote()

    # Day ends with NO execution while Vortox lives -> Evil wins immediately!
    eng.toggle_end_day_ready("p1", force=True)
    assert eng.phase == "game_over"
    assert eng.winner == "Evil"
    assert "Vortox" in eng.win_reason


def test_snv_fang_gu_jump_no_dashii_and_snake_charmer():
    players = make_players(7)
    setup = {
        "roles": {
            "p1": "Snake Charmer",
            "p2": "Clockmaker",
            "p3": "Oracle",
            "p4": "Flowergirl",
            "p5": "Sweetheart",
            "p6": "Cerenovus",
            "p7": "Fang Gu",
        },
        "bluffs": ["Dreamer", "Savant", "Artist"],
    }
    eng = BotcEngine(players, script="snv", rng=random.Random(5), preset_setup=setup)
    submit_all_night(eng, overrides={
        "p1": {"targets": ["p2"]},  # SC misses Demon on Night 1
        "p6": {"targets": ["p2"], "role": "Savant"},
    })
    assert any("Cerenovus Madness" in m and "Savant" in m for m in eng.night_briefings["p2"])
    advance_dawn(eng)
    eng.toggle_end_day_ready("p1", force=True)  # Night 2

    # Fang Gu kills Sweetheart (p5, Outsider) -> p5 becomes Evil Fang Gu, p7 dies!
    submit_all_night(eng, overrides={
        "p1": {"targets": ["p3"]},
        "p6": {"targets": ["p3"], "role": "Artist"},
        "p7": {"targets": ["p5"]},
    })
    assert eng.fang_gu_jumped is True
    assert eng.roles["p5"] == "Fang Gu"
    assert eng.alignments["p5"] == "Evil"
    assert "p7" not in eng.alive
    assert "p5" in eng.alive

    # Night 3: Snake Charmer picks the new Fang Gu (p5) -> swaps roles & alignments!
    advance_dawn(eng)
    eng.toggle_end_day_ready("p1", force=True)
    submit_all_night(eng, overrides={
        "p1": {"targets": ["p5"]},
        "p6": {"targets": ["p2"], "role": "Dreamer"},
        "p5": {"targets": ["p2"]},
    })
    assert eng.roles["p1"] == "Fang Gu"
    assert eng.alignments["p1"] == "Evil"
    assert eng.roles["p5"] == "Snake Charmer"
    assert eng.alignments["p5"] == "Good"


# ------------------------------------------------------------------
# 4. Fuzz Simulations across 5..15 Players for BOTH BMR and S&V
# ------------------------------------------------------------------

@pytest.mark.parametrize("script", ["bmr", "snv"])
@pytest.mark.parametrize("n_players", range(5, 16))
def test_bmr_and_snv_full_game_fuzz_simulation(script, n_players):
    """Simulate full autonomous games across every player count 5..15 for BMR and S&V."""
    for seed in range(2):
        rng = random.Random((1000 if script == "bmr" else 2000) + n_players * 10 + seed)
        eng = BotcEngine(make_players(n_players), script=script, rng=rng)
        assert eng.public_state()["theme"] == script

        # Verify serialization roundtrip right after setup
        restored = BotcEngine.from_dict(eng.to_dict(), rng=rng)
        assert restored.script == script
        assert restored.roles == eng.roles
        eng = restored

        safety = 0
        while eng.phase != "game_over":
            safety += 1
            assert safety < 600, f"{script} ({n_players}p, seed={seed}) stuck at phase {eng.phase}"

            if eng.phase == "night_actions":
                for pid in list(eng._required_night_submitters()):
                    if pid in eng.night_submissions:
                        continue
                    prompt = eng._night_prompt_for(pid)
                    if prompt["type"] == "decoy":
                        eng.submit_night_action(pid, [], skip=True)
                    elif prompt.get("allow_skip") and rng.random() < 0.3:
                        eng.submit_night_action(pid, [], skip=True)
                    else:
                        picks = int(prompt.get("picks", 0))
                        chosen = rng.sample(prompt["allowed"], picks) if picks > 0 else []
                        role = rng.choice(prompt["role_choices"]) if prompt.get("role_choices") else None
                        eng.submit_night_action(pid, chosen, role=role, skip=False)
            elif eng.phase == "night_ravenkeeper":
                eng.submit_night_action(eng.ravenkeeper_id, [rng.choice(eng.players)])
            elif eng.phase == "night_results":
                eng.ready_for_dawn("p1", force=True)
            elif eng.phase == "day_discussion":
                vis_alive = eng.visible_alive_players()
                nom_cands = [p for p in vis_alive if p not in eng.nominators]
                target_cands = [p for p in eng.players if p not in eng.nominated]
                if nom_cands and target_cands and rng.random() < 0.75:
                    eng.nominate(rng.choice(nom_cands), rng.choice(target_cands))
                else:
                    eng.toggle_end_day_ready(vis_alive[0] if vis_alive else "p1", force=True)
            elif eng.phase == "day_vote":
                for pid in eng.players:
                    if eng.can_vote(pid):
                        try:
                            eng.cast_vote(pid, rng.choice(["yes", "no"]))
                        except ValueError:
                            eng.cast_vote(pid, "no")
                eng.close_vote()

        assert eng.winner in ("Good", "Evil")
        pub = eng.public_state()
        assert "reveal" in pub
        assert all("role" in p for p in pub["players"])


# ------------------------------------------------------------------
# 5. Live Storyteller Mode for BMR & S&V + WebSocket Theme Switching
# ------------------------------------------------------------------

@pytest.mark.parametrize("script,expected_gt", [("bmr", "botc_bmr_live"), ("snv", "botc_snv_live")])
def test_live_storyteller_supports_bmr_and_snv(script, expected_gt):
    eng = BotcLiveEngine(make_players(9), script=script, rng=random.Random(42))
    assert eng.game_type == expected_gt
    assert eng.public_state()["theme"] == script
    assert eng.public_state()["script"] == script
    gm = eng.gm_state()
    assert gm["script"] == script
    assert len(gm["all_roles"]) == 25
    assert len(gm["night_order"]) >= 2

    # Roundtrip serialization
    restored = BotcLiveEngine.from_dict(eng.to_dict(), rng=random.Random(42))
    assert restored.script == script
    assert restored.game_type == expected_gt
    assert restored.roles == eng.roles


def test_websocket_theme_switching_and_all_gamemodes(tmp_path):
    async def run():
        room = GameRoom(
            lan_ip="127.0.0.1",
            port=0,
            state_file=tmp_path / "themes.json",
            rng=random.Random(99),
        )
        server = await start_server(room, host="127.0.0.1", port=0)
        ws_url = f"ws://127.0.0.1:{room.port}/ws"

        async def recv_state(ws, pred=None):
            for _ in range(30):
                msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=3.0))
                if msg.get("type") == "state" and (pred is None or pred(msg)):
                    return msg
            raise AssertionError("Timed out waiting for state")

        try:
            async with websockets.connect(ws_url) as host_ws, websockets.connect(ws_url) as tv_ws:
                await host_ws.send(json.dumps({"type": "hello", "role": "host"}))
                await recv_state(host_ws)
                await tv_ws.send(json.dumps({"type": "hello", "role": "tv"}))
                await recv_state(tv_ws)

                # Add 7 bots via host
                for _ in range(7):
                    await host_ws.send(json.dumps({"type": "add_bot"}))
                await recv_state(host_ws, lambda m: len(m["room"]["lobby_players"]) == 7)

                # Switch through all 4 visual themes & verify TV receives matching theme metadata!
                for gt, expected_theme in [
                    ("botc", "tb"),
                    ("botc_bmr", "bmr"),
                    ("botc_bmr_live", "bmr"),
                    ("botc_snv", "snv"),
                    ("botc_snv_live", "snv"),
                    ("javis", "javis"),
                ]:
                    await host_ws.send(json.dumps({"type": "set_config", "game_type": gt}))
                    tv_st = await recv_state(tv_ws, lambda m: m["room"]["game_type"] == gt)
                    assert tv_st["room"]["theme"] == expected_theme

                # Start a Sects & Violets Autonomous game & verify persistence reload
                await host_ws.send(json.dumps({"type": "set_config", "game_type": "botc_snv"}))
                await host_ws.send(json.dumps({"type": "start_game"}))
                tv_snv = await recv_state(tv_ws, lambda m: m["game"] is not None)
                assert tv_snv["game"]["game_type"] == "botc_snv"
                assert tv_snv["game"]["theme"] == "snv"
                assert tv_snv["game"]["script"] == "snv"

                reloaded = GameRoom(lan_ip="127.0.0.1", port=0, state_file=tmp_path / "themes.json")
                assert reloaded.engine is not None
                assert reloaded.engine.game_type == "botc_snv"
                assert reloaded.engine.script == "snv"
        finally:
            server.close()
            await server.wait_closed()

    asyncio.run(run())
