"""Comprehensive tests for BotcLiveEngine (Real-World Storyteller / Manual Vote mode)."""

import random

import pytest

from web.botc_live_engine import BotcLiveEngine


def make_players(n: int) -> list[tuple[str, str]]:
    return [(f"p{i}", f"Player{i}") for i in range(1, n + 1)]


def test_live_setup_wake_order_hints_and_zero_spoilers():
    players = make_players(8)
    setup = {
        "roles": {
            "p1": "Washerwoman",
            "p2": "Chef",
            "p3": "Empath",
            "p4": "Fortune Teller",
            "p5": "Undertaker",
            "p6": "Drunk",
            "p7": "Poisoner",
            "p8": "Imp",
        },
        "drunk_shown_as": "Librarian",
        "bluffs": ["Monk", "Soldier", "Mayor"],
        "red_herring_id": "p1",
    }
    eng = BotcLiveEngine(players, rng=random.Random(7), preset_setup=setup)
    assert eng.phase == "night"
    assert eng.night == 1
    assert eng.day == 0

    # Public state has ZERO spoilers before game_over
    pub = eng.public_state()
    assert pub["live_gm"] is True
    assert pub["game_type"] == "botc_live"
    assert "reveal" not in pub
    for p in pub["players"]:
        assert "role" not in p
        assert "tokens" not in p

    # Drunk sees their fake Townsfolk role, never "Drunk"
    drunk_view = eng.player_state("p6")
    assert drunk_view["me"]["shown_role"] == "Librarian"
    assert "Drunk" not in str(drunk_view)
    assert drunk_view["action"]["type"] == "live_night"

    # GM Night 1 wake order starts with Minion Info -> Demon Info -> Poisoner -> ...
    gm = eng.gm_state()
    labels = [s["label"] for s in gm["night_order"]]
    assert labels[:3] == ["Minion Info", "Demon Info", "Poisoner"]
    assert "Librarian" in labels  # Drunk wakes as Librarian!
    lib_step = next(s for s in gm["night_order"] if s["label"] == "Librarian")
    assert lib_step["is_drunk"] is True
    assert lib_step["pid"] == "p6"

    # Live hints are calculated accurately
    chef_step = next(s for s in gm["night_order"] if s["label"] == "Chef")
    assert "True adjacent evil pairs: 1" in chef_step["hint"]  # p7 & p8 sit adjacent
    ft_step = next(s for s in gm["night_order"] if s["label"] == "Fortune Teller")
    assert "#1 Player1" in ft_step["hint"]

    # Toggle wake step done
    eng.gm_toggle_wake_step(labels_step_id := gm["night_order"][0]["id"])
    assert labels_step_id in eng.wake_done
    eng.gm_toggle_wake_step(labels_step_id)
    assert labels_step_id not in eng.wake_done


def test_live_night_deaths_dawn_manual_voting_ghost_votes_and_block_math():
    players = make_players(6)
    setup = {
        "roles": {
            "p1": "Undertaker",
            "p2": "Chef",
            "p3": "Empath",
            "p4": "Ravenkeeper",
            "p5": "Poisoner",
            "p6": "Imp",
        },
        "drunk_shown_as": None,
        "bluffs": ["Monk", "Soldier", "Mayor"],
        "red_herring_id": "p2",
    }
    eng = BotcLiveEngine(players, small_game_evil_info=False, rng=random.Random(3), preset_setup=setup)

    # Small game (6p) with small_game_evil_info=False omits Minion/Demon Info from wake order
    labels_n1 = [s["label"] for s in eng.gm_state()["night_order"]]
    assert "Minion Info" not in labels_n1
    assert "Demon Info" not in labels_n1

    # Place Monk Protected & Poisoned tokens, queue a night death on p4
    eng.gm_toggle_token("p2", "Monk Protected")
    eng.gm_toggle_token("p3", "Poisoned")
    eng.gm_queue_night_death("p4")
    assert "p4" in eng.pending_night_deaths
    # Ravenkeeper hint warns Storyteller they are queued to die!
    rk_step = next((s for s in eng.gm_state()["night_order"] if s["pid"] == "p4"), None)
    assert rk_step is None  # Ravenkeeper doesn't wake on Night 1

    # Wake Town -> Day 1! p4 dies at dawn, Monk Protected clears, Poisoned remains!
    eng.gm_start_day()
    assert eng.phase == "day"
    assert eng.day == 1
    assert "p4" not in eng.alive
    assert "Monk Protected" not in eng.tokens["p2"]
    assert "Poisoned" in eng.tokens["p3"]
    assert any("Player4" in e["text"] and "died" in e["text"] for e in eng.public_log)

    # 5 alive -> votes_needed == 3
    assert eng.votes_needed() == 3

    # Manual Vote 1: p1 nominates p5; p1, p2, and dead p4 (ghost vote!) raise hands -> 3 votes -> p5 on block!
    eng.gm_start_manual_vote("p5", "p1")
    assert eng.phase == "day_vote"
    eng.gm_toggle_manual_vote("p1")
    eng.gm_toggle_manual_vote("p2")
    eng.gm_toggle_manual_vote("p4")
    assert eng.player_state("p4")["action"]["my_hand_up"] is True
    eng.gm_finish_manual_vote()
    assert eng.phase == "day"
    assert eng.block == "p5"
    assert eng.block_votes == 3
    assert "p4" in eng.dead_vote_used  # Ghost vote spent!

    # Manual Vote 2: p2 nominates p6; dead p4 can no longer vote until ghost vote restored!
    eng.gm_start_manual_vote("p6", "p2")
    with pytest.raises(ValueError, match="ghost vote"):
        eng.gm_toggle_manual_vote("p4")

    # Tie at 3 votes (using override_votes=3) clears block while keeping block_votes == 3!
    eng.gm_finish_manual_vote(override_votes=3)
    assert eng.block is None
    assert eng.block_votes == 3

    # Manual Vote 3: 4 votes puts p6 on block!
    eng.gm_start_manual_vote("p6", "p3")
    eng.gm_finish_manual_vote(override_votes=4)
    assert eng.block == "p6"
    assert eng.block_votes == 4

    # Storyteller can restore dead player's ghost vote manually
    eng.gm_toggle_ghost_vote("p4")
    assert "p4" not in eng.dead_vote_used

    # End Day 1 executing block (p6) -> Night 2! Undertaker hint shows p6 was Imp!
    eng.gm_start_night(execute_block=True)
    assert eng.phase == "night"
    assert eng.night == 2
    assert "p6" not in eng.alive
    ut_step = next(s for s in eng.gm_state()["night_order"] if s["label"] == "Undertaker")
    assert "#6 Player6" in ut_step["hint"] and "Imp" in ut_step["hint"]


def test_live_tokens_role_change_event_logging_whispers_and_serialization():
    players = make_players(7)
    setup = {
        "roles": {
            "p1": "Washerwoman",
            "p2": "Chef",
            "p3": "Empath",
            "p4": "Monk",
            "p5": "Spy",
            "p6": "Scarlet Woman",
            "p7": "Imp",
        },
        "drunk_shown_as": None,
        "bluffs": ["Mayor", "Soldier", "Slayer"],
        "red_herring_id": "p1",
    }
    eng = BotcLiveEngine(players, rng=random.Random(11), preset_setup=setup)

    # Exclusive tokens move cleanly between players
    eng.gm_toggle_token("p2", "Poisoned")
    assert "Poisoned" in eng.tokens["p2"]
    eng.gm_toggle_token("p3", "Poisoned")
    assert "Poisoned" not in eng.tokens["p2"]
    assert "Poisoned" in eng.tokens["p3"]

    # Red Herring token updates red_herring_id
    eng.gm_toggle_token("p4", "Red Herring")
    assert eng.red_herring_id == "p4"
    assert "Red Herring" not in eng.tokens["p1"]

    # Custom token add & remove
    eng.gm_toggle_token("p1", "Virgin Used")
    assert "Virgin Used" in eng.tokens["p1"]
    eng.gm_toggle_token("p1", "Virgin Used")
    assert "Virgin Used" not in eng.tokens["p1"]

    # Structured Event Logger: secret stays secret, public goes to public_log
    secret_entry = eng.gm_log_event("Shown #2/#3 as Chef", kind="note", public=False, actor_id="p1", tag="Info Given")
    assert secret_entry["visibility"] == "secret"
    assert not any("Shown #2/#3" in e["text"] for e in eng.public_log)
    assert any("Shown #2/#3" in e["text"] for e in eng.gm_log)

    pub_entry = eng.gm_log_event("Publicly claimed Slayer and missed!", kind="ability", public=True, actor_id="p2", target_id="p5", tag="Slayer")
    assert pub_entry["visibility"] == "public"
    assert any("Publicly claimed Slayer" in e["text"] for e in eng.public_log)

    # Delete mistaken log entry
    eng.gm_delete_log(secret_entry["id"])
    assert not any(e["id"] == secret_entry["id"] for e in eng.gm_log)

    # Send Grimoire to Spy & Evil Info to phones
    eng.gm_send_grimoire("p5")
    assert any("Grimoire Snapshot" in e["text"] and "Imp" in e["text"] for e in eng.private_logs["p5"])
    eng.gm_send_evil_info()
    assert eng.evil_info_sent is True
    assert any("Demon Info" in e["text"] and "Mayor" in e["text"] for e in eng.private_logs["p7"])
    assert any("Minion Info" in e["text"] and "Player7" in e["text"] for e in eng.private_logs["p6"])

    # Role change (Scarlet Woman -> Imp) updates live role, preserves initial_roles, notifies player
    eng.gm_change_role("p6", "Imp", notify_player=True)
    assert eng.roles["p6"] == "Imp"
    assert eng.initial_roles["p6"] == "Scarlet Woman"
    assert any("updated your character to **Imp**" in e["text"] for e in eng.private_logs["p6"])

    # Serialization roundtrip
    data = eng.to_dict()
    restored = BotcLiveEngine.from_dict(data, rng=random.Random(11))
    assert restored.roles == eng.roles
    assert restored.initial_roles == eng.initial_roles
    assert restored.tokens == eng.tokens
    assert restored.gm_log == eng.gm_log
    assert restored.red_herring_id == "p4"

    # End game reveals everything including Storyteller log
    restored.gm_end_game("Good", "The Imp was executed on Day 3!")
    pub_over = restored.public_state()
    assert pub_over["phase"] == "game_over"
    assert pub_over["winner"] == "Good"
    assert pub_over["win_reason"] == "The Imp was executed on Day 3!"
    assert pub_over["reveal"]["bluffs"] == ["Mayor", "Soldier", "Slayer"]
    assert len(pub_over["reveal"]["storyteller_notes"]) >= 3
    p6_row = next(p for p in pub_over["players"] if p["id"] == "p6")
    assert p6_row["role"] == "Imp"
    assert p6_row["initial_role"] == "Scarlet Woman"
