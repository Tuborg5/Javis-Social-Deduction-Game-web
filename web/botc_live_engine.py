"""
Live Storyteller (Real-World Game Master) engine for Blood on the Clocktower.

Supports all 3 official Blood on the Clocktower editions ("scripts"):
  - Trouble Brewing ("tb")   -> game_type "botc_live"
  - Bad Moon Rising ("bmr")  -> game_type "botc_bmr_live"
  - Sects & Violets ("snv")  -> game_type "botc_snv_live"

In this mode, a human Storyteller runs the game around a real table:
- The server handles seating, script-accurate role dealing (Baron, Godfather,
  Fang Gu, Vigormortis, Drunk, Lunatic, Evil Twin, Bluffs, Red Herring, etc.),
  zero-spoiler player phones, and a zero-spoiler public Town Square TV display.
- At Night, players close their eyes IRL while the Storyteller follows an
  interactive Night Wake Order checklist with live Grimoire hints.
- During the Day, nominations and hand-raise votes happen in person while the
  Storyteller records votes, ghost votes, on-the-block status, and executions.
- Full Storyteller logging controls let the GM record secret notes, ability
  actions, reminder tokens, role changes, and public events, with a complete
  chronological reveal at Game Over.
"""

from __future__ import annotations

import random
from typing import Any

from botc_roles import (
    ALL_DEMONS,
    ALL_MINIONS,
    ALL_OUTSIDERS,
    ALL_ROLE_DESCRIPTIONS,
    ALL_TOWNSFOLK,
    SETUP_COUNTS,
    botc_role_category,
    get_script,
    is_demon_role,
    is_evil_botc_role,
    is_minion_role,
    script_all_roles,
)

MIN_PLAYERS = 5
MAX_PLAYERS = 15

# Tokens that should normally exist on at most one player at a time
EXCLUSIVE_TOKENS = {
    "Poisoned",
    "Monk Protected",
    "Red Herring",
    "Butler's Master",
    "DA Protected",
    "Grandchild",
    "Exorcised",
    "Good Twin",
    "Cursed (Witch)",
}

SCRIPT_LIVE_GAME_TYPES = {
    "tb": "botc_live",
    "bmr": "botc_bmr_live",
    "snv": "botc_snv_live",
}


def botc_script_board_counts(n_players: int, script: str = "tb") -> dict[str, Any] | None:
    """Return the public base setup counts for n_players (never spoils Baron/Godfather/Fang Gu)."""
    if n_players not in SETUP_COUNTS:
        return None
    s = get_script(script)
    tf, out, mn, dm = SETUP_COUNTS[n_players]
    return {
        "players": n_players,
        "script": script,
        "items": [
            {"label": "Townsfolk", "count": tf, "tone": "good"},
            {"label": "Outsiders", "count": out, "tone": "blue"},
            {"label": "Minions", "count": mn, "tone": "evil"},
            {"label": "Demon", "count": dm, "tone": "evil"},
        ],
        "note": s["board_note"],
    }


def _team_of(role: str) -> str:
    return "Evil" if is_evil_botc_role(role) else "Good"


class BotcLiveEngine:
    """Human-Storyteller (Real-World GM) Blood on the Clocktower engine for TB, BMR, and S&V."""

    def __init__(
        self,
        players: list[tuple[str, str]],
        *,
        script: str = "tb",
        small_game_evil_info: bool = False,
        rng: random.Random | None = None,
        preset_setup: dict[str, Any] | None = None,
    ):
        if not (MIN_PLAYERS <= len(players) <= MAX_PLAYERS):
            raise ValueError(f"Blood on the Clocktower requires {MIN_PLAYERS} to {MAX_PLAYERS} players.")

        self.script: str = script if script in SCRIPT_LIVE_GAME_TYPES else "tb"
        self.game_type: str = SCRIPT_LIVE_GAME_TYPES[self.script]
        self.rng = rng or random.Random()
        self.small_game_evil_info = bool(small_game_evil_info)

        self.players: list[str] = [pid for pid, _ in players]
        self._seat_map: dict[str, int] = {pid: i + 1 for i, pid in enumerate(self.players)}
        self.names: dict[str, str] = {pid: name for pid, name in players}

        # Setup roles
        if preset_setup is not None:
            self.roles: dict[str, str] = dict(preset_setup["roles"])
            self.drunk_shown_as: str | None = preset_setup.get("drunk_shown_as")
            self.lunatic_shown_as: str | None = preset_setup.get("lunatic_shown_as")
            self.bluffs: list[str] = list(preset_setup.get("bluffs", []))
            self.red_herring_id: str | None = preset_setup.get("red_herring_id")
            self.good_twin_id: str | None = preset_setup.get("good_twin_id")
        else:
            setup = self._generate_setup(len(self.players))
            roles_list = list(setup["roles"])
            self.rng.shuffle(roles_list)
            self.roles = dict(zip(self.players, roles_list))
            self.drunk_shown_as = setup["drunk_shown_as"]
            self.lunatic_shown_as = setup["lunatic_shown_as"]
            self.bluffs = list(setup["bluffs"])
            self.red_herring_id = None
            self.good_twin_id = None

        self.initial_roles: dict[str, str] = dict(self.roles)

        # Trouble Brewing Red Herring
        if self.script == "tb" and self.red_herring_id is None:
            good_players = [p for p in self.players if not is_evil_botc_role(self.roles[p])]
            non_ft_good = [p for p in good_players if self.shown_role(p) != "Fortune Teller"]
            pool = non_ft_good or good_players
            self.red_herring_id = self.rng.choice(pool) if pool else None

        # Sects & Violets Good Twin (if Evil Twin in play)
        if self.good_twin_id is None and any(r == "Evil Twin" for r in self.roles.values()):
            good_players = [p for p in self.players if not is_evil_botc_role(self.roles[p])]
            self.good_twin_id = self.rng.choice(good_players) if good_players else None

        # Core live state
        self.alive: list[str] = list(self.players)
        self.dead_vote_used: list[str] = []
        self.night: int = 1
        self.day: int = 0
        self.phase: str = "night"  # "night" | "day" | "day_vote" | "game_over"

        # Storyteller Grimoire tokens & night tracking
        self.tokens: dict[str, list[str]] = {p: [] for p in self.players}
        if self.red_herring_id and self.red_herring_id in self.tokens:
            self.tokens[self.red_herring_id].append("Red Herring")
        if self.good_twin_id and self.good_twin_id in self.tokens:
            self.tokens[self.good_twin_id].append("Good Twin")
        # S&V No Dashii initial Townsfolk neighbours
        nd_pid = next((p for p in self.players if self.roles[p] == "No Dashii"), None)
        if nd_pid is not None:
            for nb in self._nearest_townsfolk_neighbours(nd_pid):
                if "No Dashii Poison" not in self.tokens[nb]:
                    self.tokens[nb].append("No Dashii Poison")

        self.wake_done: list[str] = []
        self.pending_night_deaths: list[str] = []
        self.evil_info_sent: bool = False

        # Day & Manual Vote tracking
        self.executed_today: str | None = None
        self.executed_and_died_today: str | None = None
        self.last_executed_id: str | None = None
        self.nominators: list[str] = []
        self.nominated: list[str] = []
        self.vote_on: str | None = None
        self.vote_nominator: str | None = None
        self.vote_yes_ids: list[str] = []
        self.block: str | None = None
        self.block_votes: int = 0

        # Logs & end state
        self.public_log: list[dict[str, Any]] = []
        self.private_logs: dict[str, list[dict[str, Any]]] = {p: [] for p in self.players}
        self.gm_log: list[dict[str, Any]] = []
        self._next_log_id: int = 1
        self.winner: str | None = None
        self.win_reason: str | None = None

        # Record initial role assignment into each player's private log
        for pid in self.players:
            shown = self.shown_role(pid)
            cat = botc_role_category(shown)
            desc = ALL_ROLE_DESCRIPTIONS.get(shown, "")
            self._add_private(
                pid,
                f"You are Seat {self.seat(pid)}: **{shown}** ({cat}). {desc}",
                kind="role",
            )

        s_cfg = get_script(self.script)
        self._add_public(
            f"Night 1 ({s_cfg['name']}) falls. Close your eyes — the Storyteller will wake players in person.",
            kind="phase",
        )

        # Initial Storyteller setup summary in GM log
        setup_bits = [f"Edition: {s_cfg['name']}", f"Bluffs: {', '.join(self.bluffs)}"]
        if self.drunk_shown_as:
            drunk_pid = next((p for p in self.players if self.roles[p] == "Drunk"), None)
            if drunk_pid:
                setup_bits.append(f"Drunk: {self.label(drunk_pid)} (thinks {self.drunk_shown_as})")
        if self.lunatic_shown_as:
            lun_pid = next((p for p in self.players if self.roles[p] == "Lunatic"), None)
            if lun_pid:
                setup_bits.append(f"Lunatic: {self.label(lun_pid)} (thinks {self.lunatic_shown_as})")
        if self.red_herring_id:
            setup_bits.append(f"Red Herring: {self.label(self.red_herring_id)}")
        if self.good_twin_id:
            setup_bits.append(f"Good Twin: {self.label(self.good_twin_id)}")
        self._add_gm_log(
            "Game started (Live Storyteller Mode). " + " • ".join(setup_bits),
            kind="phase",
            visibility="secret",
            tag="Setup",
        )

    # ------------------------------------------------------------------
    # Setup helper using injected RNG (supports TB, BMR, S&V)
    # ------------------------------------------------------------------

    def _generate_setup(self, n: int) -> dict[str, Any]:
        s = get_script(self.script)
        tf_pool: list[str] = list(s["townsfolk"])
        out_pool: list[str] = list(s["outsiders"])
        min_pool: list[str] = list(s["minions"])
        dem_pool: list[str] = list(s["demons"])

        townsfolk, outsiders, minions, demons = SETUP_COUNTS[n]
        chosen_demons = self.rng.sample(dem_pool, demons)
        chosen_minions = self.rng.sample(min_pool, minions)
        evil_roles = chosen_demons + chosen_minions

        # Script-specific Outsider count modifiers
        if "Baron" in evil_roles:
            delta = min(2, len(out_pool) - outsiders, townsfolk)
            townsfolk -= delta
            outsiders += delta
        if "Godfather" in evil_roles:
            if outsiders == 0:
                delta = 1
            elif outsiders >= len(out_pool):
                delta = -1
            else:
                delta = self.rng.choice([-1, 1])
            if 0 <= outsiders + delta <= len(out_pool) and 0 <= townsfolk - delta <= len(tf_pool):
                outsiders += delta
                townsfolk -= delta
        if "Fang Gu" in evil_roles:
            if outsiders + 1 <= len(out_pool) and townsfolk >= 1:
                outsiders += 1
                townsfolk -= 1
        if "Vigormortis" in evil_roles:
            if outsiders >= 1 and townsfolk + 1 <= len(tf_pool):
                outsiders -= 1
                townsfolk += 1

        good_roles = self.rng.sample(tf_pool, townsfolk) + self.rng.sample(out_pool, outsiders)
        roles = good_roles + evil_roles

        not_in_play = [r for r in tf_pool + out_pool if r not in roles]
        drunk_shown_as = None
        if "Drunk" in roles:
            fake_tf = [r for r in not_in_play if r in tf_pool]
            drunk_shown_as = self.rng.choice(fake_tf)
            not_in_play.remove(drunk_shown_as)

        lunatic_shown_as = None
        if "Lunatic" in roles:
            # Prefer showing the real Demon in play so the Lunatic blends in seamlessly
            lunatic_shown_as = chosen_demons[0] if chosen_demons else self.rng.choice(dem_pool)

        bluffs = self.rng.sample(not_in_play, min(3, len(not_in_play)))
        return {
            "roles": roles,
            "drunk_shown_as": drunk_shown_as,
            "lunatic_shown_as": lunatic_shown_as,
            "bluffs": bluffs,
        }

    # ------------------------------------------------------------------
    # Basic helpers
    # ------------------------------------------------------------------

    def seat(self, pid: str) -> int:
        return self._seat_map[pid]

    def label(self, pid: str) -> str:
        return f"#{self.seat(pid)} {self.names[pid]}"

    def shown_role(self, pid: str) -> str:
        role = self.roles[pid]
        if role == "Drunk" and self.drunk_shown_as:
            return self.drunk_shown_as
        if role == "Lunatic" and self.lunatic_shown_as:
            return self.lunatic_shown_as
        return role

    def can_vote(self, pid: str) -> bool:
        return pid in self.alive or (pid in self.players and pid not in self.dead_vote_used)

    def votes_needed(self) -> int:
        return (len(self.alive) + 1) // 2

    def alive_neighbours(self, pid: str) -> tuple[str, str]:
        idx = self.players.index(pid)
        n = len(self.players)
        left = (idx - 1) % n
        while self.players[left] not in self.alive and left != idx:
            left = (left - 1) % n
        right = (idx + 1) % n
        while self.players[right] not in self.alive and right != idx:
            right = (right + 1) % n
        return self.players[left], self.players[right]

    def _nearest_townsfolk_neighbours(self, pid: str) -> list[str]:
        idx = self.players.index(pid)
        n = len(self.players)
        found: list[str] = []
        for step in (-1, 1):
            cur = (idx + step) % n
            while cur != idx:
                cand = self.players[cur]
                if self.roles[cand] in ALL_TOWNSFOLK:
                    if cand not in found:
                        found.append(cand)
                    break
                cur = (cur + step) % n
        return found

    def _clockmaker_distance(self) -> int | None:
        demons = [i for i, p in enumerate(self.players) if is_demon_role(self.roles[p])]
        minions = [i for i, p in enumerate(self.players) if is_minion_role(self.roles[p])]
        if not demons or not minions:
            return None
        n = len(self.players)
        best = n
        for d in demons:
            for m in minions:
                dist = min((d - m) % n, (m - d) % n)
                if dist < best:
                    best = dist
        return best

    def _show_evil_info(self) -> bool:
        return len(self.players) >= 7 or self.small_game_evil_info

    def _add_public(self, text: str, kind: str = "info") -> None:
        self.public_log.append({
            "phase": self.phase,
            "day": self.day,
            "night": self.night,
            "kind": kind,
            "text": text,
        })

    def _add_private(self, pid: str, text: str, kind: str = "info") -> None:
        self.private_logs[pid].append({
            "phase": self.phase,
            "day": self.day,
            "night": self.night,
            "kind": kind,
            "text": text,
        })

    def _add_gm_log(
        self,
        text: str,
        *,
        kind: str = "note",
        visibility: str = "secret",
        actor_id: str | None = None,
        target_id: str | None = None,
        tag: str | None = None,
    ) -> dict[str, Any]:
        entry = {
            "id": self._next_log_id,
            "phase": self.phase,
            "night": self.night,
            "day": self.day,
            "kind": kind,
            "visibility": visibility,
            "actor_id": actor_id,
            "actor_label": self.label(actor_id) if actor_id in self.names else None,
            "target_id": target_id,
            "target_label": self.label(target_id) if target_id in self.names else None,
            "tag": tag,
            "text": text,
        }
        self._next_log_id += 1
        self.gm_log.append(entry)
        return entry

    def _format_gm_log_for_reveal(self) -> list[str]:
        out: list[str] = []
        for entry in self.gm_log:
            prefix = f"[N{entry['night']}/D{entry['day']}]"
            tag = f" ({entry['tag']})" if entry.get("tag") else ""
            out.append(f"{prefix}{tag} {entry['text']}")
        return out

    # ------------------------------------------------------------------
    # Interactive Night Wake Order with Live Storyteller Hints (TB/BMR/S&V)
    # ------------------------------------------------------------------

    def _hint_for_role(self, pid: str, role: str) -> str:
        notes: list[str] = []
        if self.roles[pid] == "Drunk":
            notes.append("DRUNK — may give false info!")
        if self.roles[pid] == "Lunatic":
            notes.append("LUNATIC — thinks they are the Demon! Tell the real Demon who they pick.")
        if "Poisoned" in self.tokens.get(pid, []) or "No Dashii Poison" in self.tokens.get(pid, []):
            notes.append("POISONED — may give false info!")
        if "Drunk" in self.tokens.get(pid, []):
            notes.append("DRUNK TOKEN — ability impaired!")
        if any(self.roles[p] == "Vortox" and p in self.alive for p in self.players) and role in ALL_TOWNSFOLK:
            notes.append("VORTOX IN PLAY — Townsfolk MUST receive FALSE info!")

        # Trouble Brewing hints
        if role == "Poisoner":
            notes.append("Ask who to poison, then toggle the Poisoned token on their target.")
        elif role == "Washerwoman":
            tfs = [f"{self.label(p)} ({self.roles[p]})" for p in self.players if p != pid and self.roles[p] in ALL_TOWNSFOLK]
            notes.append("In-play Townsfolk: " + (", ".join(tfs) or "none") + ".")
        elif role == "Librarian":
            outs = [f"{self.label(p)} ({self.roles[p]})" for p in self.players if p != pid and self.roles[p] in ALL_OUTSIDERS]
            notes.append("In-play Outsiders: " + (", ".join(outs) or "0 Outsiders") + ".")
        elif role == "Investigator":
            mins = [f"{self.label(p)} ({self.roles[p]})" for p in self.players if p != pid and self.roles[p] in ALL_MINIONS]
            notes.append("In-play Minions: " + (", ".join(mins) or "none") + ".")
        elif role == "Chef":
            n = len(self.players)
            evil_flags = [is_evil_botc_role(self.roles[p]) for p in self.players]
            pairs = sum(1 for i in range(n) if evil_flags[i] and evil_flags[(i + 1) % n])
            extra = [r for r in ("Recluse", "Spy") if any(self.roles[p] == r for p in self.players)]
            suffix = f" ({', '.join(extra)} in play)" if extra else ""
            notes.append(f"True adjacent evil pairs: {pairs}{suffix}.")
        elif role == "Empath":
            left, right = self.alive_neighbours(pid)
            count = int(is_evil_botc_role(self.roles[left])) + int(is_evil_botc_role(self.roles[right]))
            notes.append(f"Alive neighbours: {self.label(left)} ({self.roles[left]}) & {self.label(right)} ({self.roles[right]}) → {count} evil.")
        elif role == "Fortune Teller":
            rh = self.label(self.red_herring_id) if self.red_herring_id else "none set"
            notes.append(f"Red Herring: {rh}.")
        elif role == "Butler":
            notes.append("Ask for their master, then toggle Butler's Master token.")
        elif role == "Monk":
            notes.append("Ask who to protect (not self), then toggle Monk Protected token.")
        elif role == "Scarlet Woman":
            notes.append(f"{len(self.alive)} alive (takes over if Demon dies with 5+ alive).")
        elif role == "Imp":
            notes.append("Ask who to kill → Queue Night Death (or change a Minion to Imp on self-kill star-pass).")
        elif role == "Ravenkeeper":
            notes.append("QUEUED TO DIE TONIGHT — wake them to pick a player!" if pid in self.pending_night_deaths else "Only wake if they died tonight.")
        elif role == "Undertaker":
            if self.last_executed_id:
                ex = self.last_executed_id
                notes.append(f"Executed yesterday: {self.label(ex)} — real role: {self.roles[ex]}.")
            else:
                notes.append("Nobody died by execution yesterday (skip waking).")
        elif role == "Spy":
            notes.append("Show Grimoire in person or click 'Send Grimoire' to send to their phone.")

        # Bad Moon Rising hints
        elif role == "Grandmother":
            goods = [f"{self.label(p)} ({self.roles[p]})" for p in self.players if p != pid and not is_evil_botc_role(self.roles[p])]
            notes.append("Show 1 Good player & their character, then place Grandchild token. Good players: " + ", ".join(goods[:5]) + ".")
        elif role == "Sailor":
            notes.append("Ask for 1 alive player; either Sailor or target becomes Drunk until dusk (place Drunk token).")
        elif role == "Chambermaid":
            notes.append("Ask for 2 other alive players; show how many (0/1/2) woke tonight due to their own ability.")
        elif role == "Exorcist":
            notes.append("Ask for 1 player (different from last night). If Demon, wake Demon to show Exorcist & skip Demon kill!")
        elif role == "Innkeeper":
            notes.append("Ask for 2 players: both are Protected tonight, and 1 gets the Drunk token until dusk.")
        elif role == "Gambler":
            notes.append("Ask for 1 player + character guess. If wrong (and healthy), Queue Night Death on Gambler.")
        elif role == "Courtier":
            notes.append("Once per game: may pick a character to make Drunk for 3 nights & 3 days.")
        elif role == "Professor":
            dead_tf = [f"{self.label(p)} ({self.roles[p]})" for p in self.players if p not in self.alive and self.roles[p] in ALL_TOWNSFOLK]
            notes.append("Once per game: pick a dead player; if Townsfolk, Revive them! Dead Townsfolk: " + (", ".join(dead_tf) or "none") + ".")
        elif role == "Godfather":
            outs = [f"{self.label(p)} ({self.roles[p]})" for p in self.players if self.roles[p] in ALL_OUTSIDERS]
            if self.night == 1:
                notes.append("Show in-play Outsiders: " + (", ".join(outs) or "none") + ".")
            else:
                notes.append("Wake ONLY if an Outsider died today → ask for 1 player to kill (Queue Night Death).")
        elif role == "Devil's Advocate":
            notes.append("Ask for 1 living player (different from last night) → place DA Protected token (survives execution).")
        elif role == "Assassin":
            notes.append("Once per game: may choose 1 player to kill (pierces ALL protection!).")
        elif role == "Gossip":
            notes.append("If Gossip's public statement today was TRUE, Queue Night Death on 1 player of your choice.")
        elif role == "Moonchild":
            notes.append("If dead Moonchild chose a Good player today, Queue Night Death on that player.")
        elif role == "Tinker":
            notes.append("Optional: Storyteller may kill Tinker at any time (Queue Night Death).")
        elif role == "Goon":
            notes.append("Track the 1st player targeting Goon tonight: that player is Drunk, and Goon flips to their alignment!")
        elif role == "Lunatic":
            real_d = [self.label(p) for p in self.players if is_demon_role(self.roles[p])]
            notes.append(f"Remember to inform real Demon ({', '.join(real_d) or 'none'}) who the Lunatic picked!")
        elif role == "Zombuul":
            notes.append("Wake ONLY if nobody died today. First death is fake (register as dead while still secretly alive).")
        elif role == "Pukka":
            notes.append("Ask for 1 player to Poison; the previously Pukka-poisoned player dies tonight (Queue Night Death) & becomes healthy.")
        elif role == "Shabaloth":
            notes.append("Ask for 2 players to kill (Queue Night Deaths). Optionally Revive a player killed last night.")
        elif role == "Po":
            notes.append("Ask for 1 player to kill, OR let them choose no-one to charge 3 kills for next night!")

        # Sects & Violets hints
        elif role == "Clockmaker":
            dist = self._clockmaker_distance()
            notes.append(f"True shortest steps from Demon to nearest Minion: {dist if dist is not None else '?'}.")
        elif role == "Dreamer":
            notes.append("Ask for 1 other player → show 1 Good + 1 Evil character (1 true if healthy & no Vortox).")
        elif role == "Snake Charmer":
            notes.append("Ask for 1 alive player. If Demon: swap their roles & alignments (Change Role) & Poison the old Demon!")
        elif role == "Mathematician":
            notes.append("Show how many players' abilities worked abnormally since dawn due to another character's ability.")
        elif role == "Flowergirl":
            notes.append("Show YES/NO for whether a Demon voted during today's nominations.")
        elif role == "Town Crier":
            notes.append("Show YES/NO for whether a Minion nominated anyone today.")
        elif role == "Oracle":
            dead_evil = [self.label(p) for p in self.players if p not in self.alive and is_evil_botc_role(self.roles[p])]
            notes.append(f"True dead evil players: {len(dead_evil)}" + (f" ({', '.join(dead_evil)})" if dead_evil else "") + ".")
        elif role == "Seamstress":
            notes.append("Once per game: ask for 2 other players → show YES if same alignment, NO if different.")
        elif role == "Philosopher":
            notes.append("Once per game: may pick a Good character to gain its ability (if in play, make that player Drunk).")
        elif role == "Juggler":
            notes.append("On Night 2 (after Juggler's Day 1 public guesses): show how many guesses were correct.")
        elif role == "Sage":
            notes.append("QUEUED TO DIE TONIGHT — show 2 players (1 is the Demon)!" if pid in self.pending_night_deaths else "Only wake if killed by the Demon tonight.")
        elif role == "Barber":
            notes.append("If Barber died today/tonight, wake Demon to optionally swap 2 players' roles (use Change Role).")
        elif role == "Evil Twin":
            gt = self.label(self.good_twin_id) if self.good_twin_id else "pick a Good player"
            notes.append(f"Wake Evil Twin & Good Twin ({gt}) together so they see each other & know each other's roles.")
        elif role == "Witch":
            notes.append("Ask for 1 player → place Cursed (Witch) token (dies if they nominate tomorrow while >3 alive).")
        elif role == "Cerenovus":
            notes.append("Ask for 1 player + Good character → wake target (or Whisper) to make them Mad as that character tomorrow.")
        elif role == "Pit-Hag":
            notes.append("Ask for 1 player + character → if not in play, Change Role on that player (deaths arbitrary if new Demon made).")
        elif role == "Fang Gu":
            outs = [self.label(p) for p in self.players if self.roles[p] in ALL_OUTSIDERS and p in self.alive]
            notes.append("Ask for 1 player to kill. 1st Outsider killed becomes evil Fang Gu & old Fang Gu dies! Alive Outsiders: " + (", ".join(outs) or "none") + ".")
        elif role == "Vigormortis":
            notes.append("Ask for 1 player to kill. Minions killed by Vigormortis keep their ability & poison 1 Townsfolk neighbour.")
        elif role == "No Dashii":
            nbs = [f"{self.label(p)} ({self.roles[p]})" for p in self._nearest_townsfolk_neighbours(pid)]
            notes.append(f"Ask for 1 player to kill. Poisoned Townsfolk neighbours: {', '.join(nbs) or 'none'}.")
        elif role == "Vortox":
            notes.append("Ask for 1 player to kill. Reminder: ALL Townsfolk get FALSE info, and no execution = Evil wins!")

        return " ".join(notes)

    def _build_night_order(self) -> list[dict[str, Any]]:
        s = get_script(self.script)
        order = s["first_night_order"] if self.night == 1 else s["other_nights_order"]
        steps: list[dict[str, Any]] = []

        demons = [p for p in self.players if is_demon_role(self.initial_roles[p])]
        minions = [p for p in self.players if is_minion_role(self.initial_roles[p])]
        lunatics = [p for p in self.players if self.roles[p] == "Lunatic"]

        for entry in order:
            if entry == "~ Minion Info ~":
                if self._show_evil_info():
                    step_id = "special:minion_info"
                    m_labels = ", ".join(self.label(m) for m in minions) or "none"
                    d_labels = ", ".join(self.label(d) for d in demons) or "none"
                    steps.append({
                        "id": step_id,
                        "label": "Minion Info",
                        "is_special": True,
                        "pid": None,
                        "seat_label": m_labels,
                        "alive": True,
                        "is_drunk": False,
                        "is_poisoned": False,
                        "queued_death": False,
                        "hint": f"Wake Minion(s) ({m_labels}) together and point to Demon: {d_labels}.",
                        "done": step_id in self.wake_done,
                    })
                continue

            if entry == "~ Demon Info ~":
                if self._show_evil_info():
                    step_id = "special:demon_info"
                    d_labels = ", ".join(self.label(d) for d in demons) or "none"
                    m_labels = ", ".join(self.label(m) for m in minions) or "none"
                    bluff_str = ", ".join(self.bluffs)
                    lun_note = f" Also tell Demon who the Lunatic is: {', '.join(self.label(l) for l in lunatics)}." if lunatics else ""
                    steps.append({
                        "id": step_id,
                        "label": "Demon Info",
                        "is_special": True,
                        "pid": None,
                        "seat_label": d_labels,
                        "alive": True,
                        "is_drunk": False,
                        "is_poisoned": False,
                        "queued_death": False,
                        "hint": f"Wake Demon ({d_labels}). Point to Minion(s): {m_labels}. Show 3 Bluffs: {bluff_str}.{lun_note}",
                        "done": step_id in self.wake_done,
                    })
                continue

            for pid in self.players:
                # Lunatic wakes at the Lunatic step (not twice at the Demon step)
                if entry == "Lunatic":
                    if self.roles[pid] != "Lunatic":
                        continue
                else:
                    if self.roles[pid] == "Lunatic":
                        continue
                    if self.shown_role(pid) != entry:
                        continue

                step_id = f"role:{entry}:{pid}"
                steps.append({
                    "id": step_id,
                    "label": entry if self.roles[pid] != "Lunatic" else f"Lunatic (thinks {self.lunatic_shown_as})",
                    "is_special": False,
                    "pid": pid,
                    "seat_label": self.label(pid),
                    "alive": pid in self.alive,
                    "is_drunk": self.roles[pid] == "Drunk",
                    "is_poisoned": "Poisoned" in self.tokens.get(pid, []) or "No Dashii Poison" in self.tokens.get(pid, []),
                    "queued_death": pid in self.pending_night_deaths,
                    "hint": self._hint_for_role(pid, entry),
                    "done": step_id in self.wake_done,
                })

        return steps

    # ------------------------------------------------------------------
    # Storyteller Phase Transitions
    # ------------------------------------------------------------------

    def gm_toggle_wake_step(self, step_id: str) -> None:
        if self.phase != "night":
            raise ValueError("Wake checklist is only active during the Night.")
        step_id = str(step_id).strip()
        if not step_id:
            raise ValueError("Invalid wake step.")
        if step_id in self.wake_done:
            self.wake_done.remove(step_id)
        else:
            self.wake_done.append(step_id)

    def gm_queue_night_death(self, pid: str) -> None:
        if self.phase != "night":
            raise ValueError("Night deaths can only be queued during the Night.")
        if pid not in self.players:
            raise ValueError("Unknown player.")
        if pid not in self.alive:
            raise ValueError("Player is already dead.")
        if pid in self.pending_night_deaths:
            self.pending_night_deaths.remove(pid)
            self._add_gm_log(f"Unqueued night death for {self.label(pid)}.", kind="death", target_id=pid, tag="Night")
        else:
            self.pending_night_deaths.append(pid)
            self._add_gm_log(f"Queued night death for {self.label(pid)} (announced at Dawn).", kind="death", target_id=pid, tag="Night")

    def gm_start_day(self) -> None:
        if self.phase == "game_over":
            raise ValueError("Game is already over.")
        if self.phase != "night":
            raise ValueError("Already in the Day phase.")

        self.day += 1
        self.phase = "day"
        self.executed_today = None
        self.executed_and_died_today = None
        self.nominators = []
        self.nominated = []
        self.vote_on = None
        self.vote_nominator = None
        self.vote_yes_ids = []
        self.block = None
        self.block_votes = 0

        died_tonight: list[str] = []
        for pid in list(self.pending_night_deaths):
            if pid in self.alive:
                self.alive.remove(pid)
                died_tonight.append(pid)
        self.pending_night_deaths = []

        # Clear single-night protection tokens at dawn
        for pid in self.players:
            for tok in ("Monk Protected", "Protected"):
                if tok in self.tokens.get(pid, []):
                    self.tokens[pid].remove(tok)

        if self.night == 1 and not died_tonight:
            msg = f"Dawn of Day {self.day}. Eyes open! Discuss, nominate, and vote in person."
            self._add_public(msg, kind="phase")
            self._add_gm_log(msg, kind="phase", visibility="public", tag="Dawn")
        elif died_tonight:
            names = ", ".join(self.label(p) for p in died_tonight)
            msg = (
                f"Dawn of Day {self.day}. Last night, **{names}** died (role stays secret). "
                f"They keep 1 ghost vote for the rest of the game."
            )
            self._add_public(msg, kind="death")
            self._add_gm_log(f"Dawn of Day {self.day}: {names} died in the night.", kind="death", visibility="public", tag="Dawn")
        else:
            msg = f"Dawn of Day {self.day}. **Nobody died last night!**"
            self._add_public(msg, kind="phase")
            self._add_gm_log(f"Dawn of Day {self.day}: Nobody died in the night.", kind="phase", visibility="public", tag="Dawn")

    def gm_start_night(self, *, execute_block: bool = False) -> None:
        if self.phase == "game_over":
            raise ValueError("Game is already over.")
        if self.phase == "night":
            raise ValueError("Already in the Night phase.")

        if self.phase == "day_vote":
            self.gm_cancel_manual_vote()

        if execute_block and self.block is not None:
            self.gm_execute(self.block)
            if self.phase == "game_over":
                return
        elif self.executed_today is None:
            self._add_public(f"Day {self.day} ends with **no execution**.", kind="phase")
            self._add_gm_log(f"Day {self.day} ended with no execution.", kind="phase", visibility="public", tag="Dusk")

        self.last_executed_id = self.executed_and_died_today
        self.night += 1
        self.phase = "night"
        self.wake_done = []
        self.pending_night_deaths = []
        self.vote_on = None
        self.vote_nominator = None
        self.vote_yes_ids = []
        self.block = None
        self.block_votes = 0

        self._add_public(
            f"Night {self.night} falls. Close your eyes — the Storyteller will wake players in person.",
            kind="phase",
        )
        self._add_gm_log(f"Night {self.night} began.", kind="phase", visibility="public", tag="Night")

    # ------------------------------------------------------------------
    # Manual Nomination, Hand-Raise Vote & Execution Controls
    # ------------------------------------------------------------------

    def gm_start_manual_vote(self, nominee_id: str, nominator_id: str | None = None) -> None:
        if self.phase not in ("day", "day_vote"):
            raise ValueError("Manual votes can only be opened during the Day.")
        if nominee_id not in self.players:
            raise ValueError("Invalid nominee.")
        if nominator_id is not None and nominator_id != "" and nominator_id not in self.players:
            raise ValueError("Invalid nominator.")
        nominator = nominator_id if nominator_id else None

        self.phase = "day_vote"
        self.vote_on = nominee_id
        self.vote_nominator = nominator
        self.vote_yes_ids = []

        if nominator and nominator not in self.nominators:
            self.nominators.append(nominator)
        if nominee_id not in self.nominated:
            self.nominated.append(nominee_id)

        needed = max(self.votes_needed(), self.block_votes + 1)
        by_str = f"**{self.label(nominator)}** nominated " if nominator else "Manual vote opened on "
        msg = f"{by_str}**{self.label(nominee_id)}**! Needs {needed} vote(s) to go on the block."
        self._add_public(msg, kind="vote")
        self._add_gm_log(
            f"Opened manual vote on {self.label(nominee_id)}" + (f" (nominated by {self.label(nominator)})" if nominator else "") + f" — needs {needed}.",
            kind="vote",
            visibility="public",
            actor_id=nominator,
            target_id=nominee_id,
            tag="Nomination",
        )

    def gm_toggle_manual_vote(self, pid: str) -> None:
        if self.phase != "day_vote" or self.vote_on is None:
            raise ValueError("No manual vote is currently open.")
        if pid not in self.players:
            raise ValueError("Unknown player.")
        if pid in self.vote_yes_ids:
            self.vote_yes_ids.remove(pid)
        else:
            if not self.can_vote(pid):
                raise ValueError(f"{self.label(pid)} is dead and already spent their ghost vote (toggle ghost vote first if overriding).")
            self.vote_yes_ids.append(pid)

    def gm_finish_manual_vote(self, override_votes: int | None = None) -> None:
        if self.phase != "day_vote" or self.vote_on is None:
            raise ValueError("No manual vote is currently open.")

        nominee = self.vote_on
        nominator = self.vote_nominator
        yes_voters = [p for p in self.players if p in self.vote_yes_ids]

        if override_votes is not None:
            votes = max(0, int(override_votes))
        else:
            votes = len(yes_voters)

        for p in yes_voters:
            if p not in self.alive and p not in self.dead_vote_used:
                self.dead_vote_used.append(p)

        needed = self.votes_needed()
        if votes < needed or votes < self.block_votes:
            result = f"Not enough votes ({votes}/{needed})."
        elif votes == self.block_votes:
            self.block = None
            result = f"Tied at {votes} votes — **nobody** is on the block now."
        else:
            self.block = nominee
            self.block_votes = votes
            result = f"**{self.label(nominee)}** is now on the block with {votes} votes."

        voter_names = ", ".join(self.names[p] for p in yes_voters)
        voters_part = f" ({voter_names})" if voter_names else ""
        pub_msg = f"Manual vote on **{self.label(nominee)}**: **{votes} vote(s)**{voters_part}. {result}"
        self._add_public(pub_msg, kind="vote")
        self._add_gm_log(
            f"Vote on {self.label(nominee)}: {votes} vote(s){voters_part}. " + result.replace("**", ""),
            kind="vote",
            visibility="public",
            actor_id=nominator,
            target_id=nominee,
            tag="Vote",
        )

        self.vote_on = None
        self.vote_nominator = None
        self.vote_yes_ids = []
        self.phase = "day"

    def gm_cancel_manual_vote(self) -> None:
        if self.phase != "day_vote":
            raise ValueError("No manual vote is currently open.")
        nominee = self.vote_on
        self.vote_on = None
        self.vote_nominator = None
        self.vote_yes_ids = []
        self.phase = "day"
        if nominee:
            self._add_gm_log(f"Cancelled manual vote on {self.label(nominee)}.", kind="vote", target_id=nominee, tag="Vote")

    def gm_set_block(self, pid: str | None, votes: int = 0) -> None:
        if self.phase == "game_over":
            raise ValueError("Game is already over.")
        if pid is None or pid == "":
            self.block = None
            self.block_votes = 0
            self._add_gm_log("Cleared the execution block.", kind="vote", tag="Block")
            return
        if pid not in self.players:
            raise ValueError("Unknown player.")
        self.block = pid
        self.block_votes = max(0, int(votes))
        self._add_public(f"**{self.label(pid)}** is placed on the block ({self.block_votes} votes).", kind="vote")
        self._add_gm_log(f"Manually placed {self.label(pid)} on the block ({self.block_votes} votes).", kind="vote", visibility="public", target_id=pid, tag="Block")

    def gm_execute(self, pid: str) -> None:
        if self.phase == "game_over":
            raise ValueError("Game is already over.")
        if pid not in self.players:
            raise ValueError("Unknown player.")
        if self.phase == "day_vote":
            self.gm_cancel_manual_vote()

        self.executed_today = pid
        if pid in self.alive:
            self.alive.remove(pid)
            self.executed_and_died_today = pid
            if pid in self.pending_night_deaths:
                self.pending_night_deaths.remove(pid)
            msg = f"**{self.label(pid)}** is executed (role stays secret). They keep 1 ghost vote."
            self._add_public(msg, kind="death")
            self._add_gm_log(f"Executed {self.label(pid)} ({self.roles[pid]}).", kind="death", visibility="public", target_id=pid, tag="Execution")
        else:
            msg = f"**{self.label(pid)}** is executed, though they were already dead."
            self._add_public(msg, kind="info")
            self._add_gm_log(f"Executed already-dead {self.label(pid)}.", kind="death", visibility="public", target_id=pid, tag="Execution")

        if self.block == pid:
            self.block = None
            self.block_votes = 0

    # ------------------------------------------------------------------
    # Grimoire Controls: Kill, Revive, Tokens, Role Changes, Ghost Votes
    # ------------------------------------------------------------------

    def gm_kill(self, pid: str) -> None:
        if pid not in self.players:
            raise ValueError("Unknown player.")
        if pid not in self.alive:
            raise ValueError("Player is already dead.")
        self.alive.remove(pid)
        if pid in self.pending_night_deaths:
            self.pending_night_deaths.remove(pid)
        self._add_public(f"**{self.label(pid)}** has died. They keep 1 ghost vote.", kind="death")
        self._add_gm_log(f"Marked {self.label(pid)} ({self.roles[pid]}) as dead.", kind="death", visibility="public", target_id=pid, tag="Death")

    def gm_revive(self, pid: str) -> None:
        if pid not in self.players:
            raise ValueError("Unknown player.")
        if pid in self.alive:
            raise ValueError("Player is already alive.")
        self.alive.append(pid)
        self.alive.sort(key=lambda p: self.players.index(p))
        if pid in self.dead_vote_used:
            self.dead_vote_used.remove(pid)
        self._add_public(f"**{self.label(pid)}** has been revived!", kind="ability")
        self._add_gm_log(f"Revived {self.label(pid)}.", kind="ability", visibility="public", target_id=pid, tag="Revive")

    def gm_toggle_ghost_vote(self, pid: str) -> None:
        if pid not in self.players:
            raise ValueError("Unknown player.")
        if pid in self.alive:
            raise ValueError("Only dead players have a ghost vote.")
        if pid in self.dead_vote_used:
            self.dead_vote_used.remove(pid)
            self._add_gm_log(f"Restored ghost vote for {self.label(pid)}.", kind="vote", target_id=pid, tag="Ghost Vote")
        else:
            self.dead_vote_used.append(pid)
            self._add_gm_log(f"Marked ghost vote spent for {self.label(pid)}.", kind="vote", target_id=pid, tag="Ghost Vote")

    def gm_toggle_token(self, pid: str, token: str) -> None:
        if pid not in self.players:
            raise ValueError("Unknown player.")
        clean = str(token).strip()[:40]
        if not clean:
            raise ValueError("Token name cannot be empty.")
        ptokens = self.tokens.setdefault(pid, [])
        if clean in ptokens:
            ptokens.remove(clean)
            if clean == "Red Herring" and self.red_herring_id == pid:
                self.red_herring_id = None
            if clean == "Good Twin" and self.good_twin_id == pid:
                self.good_twin_id = None
            self._add_gm_log(f"Removed token '{clean}' from {self.label(pid)}.", kind="ability", target_id=pid, tag="Token")
        else:
            if clean in EXCLUSIVE_TOKENS:
                for other in self.players:
                    if clean in self.tokens.get(other, []):
                        self.tokens[other].remove(clean)
            ptokens.append(clean)
            if clean == "Red Herring":
                self.red_herring_id = pid
            if clean == "Good Twin":
                self.good_twin_id = pid
            self._add_gm_log(f"Placed token '{clean}' on {self.label(pid)}.", kind="ability", target_id=pid, tag="Token")

    def gm_change_role(self, pid: str, new_role: str, *, notify_player: bool = True) -> None:
        if pid not in self.players:
            raise ValueError("Unknown player.")
        valid_roles = script_all_roles(self.script)
        if new_role not in valid_roles:
            raise ValueError(f"Unknown role for {get_script(self.script)['name']}: {new_role}")
        old_role = self.roles[pid]
        if old_role == new_role:
            return
        self.roles[pid] = new_role
        self._add_gm_log(
            f"Changed {self.label(pid)}'s role: {old_role} → {new_role}.",
            kind="role",
            target_id=pid,
            tag="Role Change",
        )
        if notify_player and new_role not in ("Drunk", "Lunatic"):
            cat = botc_role_category(new_role)
            desc = ALL_ROLE_DESCRIPTIONS.get(new_role, "")
            self._add_private(
                pid,
                f"The Storyteller updated your character to **{new_role}** ({cat}). {desc}",
                kind="role",
            )

    # ------------------------------------------------------------------
    # Storyteller Logging, Announcements & Whispers
    # ------------------------------------------------------------------

    def gm_log_event(
        self,
        text: str,
        *,
        kind: str = "note",
        public: bool = False,
        actor_id: str | None = None,
        target_id: str | None = None,
        tag: str | None = None,
    ) -> dict[str, Any]:
        clean = str(text).strip()[:400]
        if not clean:
            raise ValueError("Log message cannot be empty.")
        allowed_kinds = {"note", "ability", "vote", "death", "phase", "role", "public", "whisper"}
        safe_kind = kind if kind in allowed_kinds else "note"
        actor = actor_id if (actor_id and actor_id in self.players) else None
        target = target_id if (target_id and target_id in self.players) else None
        clean_tag = str(tag).strip()[:32] if tag else None

        prefix_parts = []
        if actor:
            prefix_parts.append(self.label(actor))
        if target:
            prefix_parts.append(f"→ {self.label(target)}")
        full_text = f"{' '.join(prefix_parts)}: {clean}" if prefix_parts else clean

        if public:
            self._add_public(full_text, kind="ability" if safe_kind == "ability" else "info")
        return self._add_gm_log(
            full_text,
            kind=safe_kind,
            visibility="public" if public else "secret",
            actor_id=actor,
            target_id=target,
            tag=clean_tag,
        )

    def gm_delete_log(self, log_id: int) -> None:
        idx = next((i for i, e in enumerate(self.gm_log) if e["id"] == int(log_id)), None)
        if idx is None:
            raise ValueError("Log entry not found.")
        self.gm_log.pop(idx)

    def gm_announce(self, text: str) -> None:
        clean = str(text).strip()[:400]
        if not clean:
            raise ValueError("Announcement cannot be empty.")
        self._add_public(f"**[Storyteller]** {clean}", kind="phase")
        self._add_gm_log(clean, kind="public", visibility="public", tag="Announcement")

    def gm_whisper(self, pid: str, text: str) -> None:
        if pid not in self.players:
            raise ValueError("Unknown player.")
        clean = str(text).strip()[:400]
        if not clean:
            raise ValueError("Message cannot be empty.")
        self._add_private(pid, f"**[Storyteller tells you]** {clean}", kind="night")
        self._add_gm_log(f"Whispered to {self.label(pid)}: {clean}", kind="whisper", target_id=pid, tag="Whisper")

    def gm_send_grimoire(self, pid: str) -> None:
        if pid not in self.players:
            raise ValueError("Unknown player.")
        lines = []
        for p in self.players:
            role = self.roles[p]
            extra = []
            if role == "Drunk" and self.drunk_shown_as:
                extra.append(f"thinks {self.drunk_shown_as}")
            if role == "Lunatic" and self.lunatic_shown_as:
                extra.append(f"thinks {self.lunatic_shown_as}")
            for tok in self.tokens.get(p, []):
                extra.append(tok)
            notes = f" ({', '.join(extra)})" if extra else ""
            dead = " [dead]" if p not in self.alive else ""
            lines.append(f"#{self.seat(p)} {self.names[p]}: {role}{notes}{dead}")
        self._add_private(pid, "**Grimoire Snapshot (from Storyteller):**\n" + "\n".join(lines), kind="night")
        self._add_gm_log(f"Sent Grimoire snapshot to {self.label(pid)}'s phone.", kind="whisper", target_id=pid, tag="Grimoire")

    def gm_send_evil_info(self) -> None:
        if not self._show_evil_info():
            raise ValueError("Evil team info is disabled for 5–6 player games (enable it in Lobby options).")
        demons = [p for p in self.players if is_demon_role(self.initial_roles[p])]
        minions = [p for p in self.players if is_minion_role(self.initial_roles[p])]
        for m in minions:
            demon_str = ", ".join(self.label(d) for d in demons)
            other_m = [self.label(o) for o in minions if o != m]
            msg = f"**Minion Info (from Storyteller):** Your Demon is **{demon_str}**."
            if other_m:
                msg += f" Fellow Minion(s): {', '.join(other_m)}."
            self._add_private(m, msg, kind="night")
        for d in demons:
            minion_str = ", ".join(self.label(m) for m in minions) or "none"
            bluff_str = ", ".join(self.bluffs)
            self._add_private(
                d,
                f"**Demon Info (from Storyteller):** Your Minion(s): **{minion_str}**. Not-in-play bluffs: **{bluff_str}**.",
                kind="night",
            )
        self.evil_info_sent = True
        self._add_gm_log("Sent Evil team info & bluffs to Evil players' phones.", kind="whisper", tag="Evil Info")

    def gm_end_game(self, winner: str, reason: str | None = None) -> None:
        if winner not in ("Good", "Evil"):
            raise ValueError("Winner must be 'Good' or 'Evil'.")
        self.winner = winner
        self.win_reason = (reason or "").strip() or "Declared by the Storyteller."
        self.phase = "game_over"
        self.vote_on = None
        self.vote_nominator = None
        self.vote_yes_ids = []
        self._add_public(f"**{winner} wins!** {self.win_reason}", kind="gameover")
        self._add_gm_log(f"{winner} wins! {self.win_reason}", kind="phase", visibility="public", tag="Game Over")

    # ------------------------------------------------------------------
    # State Views (STRICT ZERO-SPOILER SEPARATION)
    # ------------------------------------------------------------------

    def public_state(self) -> dict[str, Any]:
        s = get_script(self.script)
        players_pub = []
        for pid in self.players:
            row: dict[str, Any] = {
                "id": pid,
                "seat": self.seat(pid),
                "name": self.names[pid],
                "alive": pid in self.alive,
                "has_ghost_vote": pid not in self.alive and pid not in self.dead_vote_used,
                "nominated_today": pid in self.nominated,
                "has_nominated_today": pid in self.nominators,
            }
            if self.phase == "game_over":
                row["role"] = self.roles[pid]
                row["initial_role"] = self.initial_roles[pid]
                row["team"] = _team_of(self.roles[pid])
                row["category"] = botc_role_category(self.roles[pid])
                row["is_drunk"] = self.initial_roles[pid] == "Drunk"
                row["is_lunatic"] = self.initial_roles[pid] == "Lunatic"
                row["is_red_herring"] = pid == self.red_herring_id
            players_pub.append(row)

        vote_info = None
        if self.phase == "day_vote" and self.vote_on is not None:
            eligible = [p for p in self.players if self.can_vote(p)]
            yes_ids = [p for p in self.players if p in self.vote_yes_ids]
            vote_info = {
                "nominee_id": self.vote_on,
                "nominee_label": self.label(self.vote_on),
                "nominator_id": self.vote_nominator,
                "nominator_label": self.label(self.vote_nominator) if self.vote_nominator else "Storyteller",
                "yes_ids": yes_ids,
                "yes_count": len(yes_ids),
                "needed": max(self.votes_needed(), self.block_votes + 1),
                "responded_count": len(yes_ids),
                "eligible_count": len(eligible),
                "manual": True,
            }

        state: dict[str, Any] = {
            "game_type": self.game_type,
            "script": self.script,
            "script_name": s["name"],
            "theme": self.script,
            "live_gm": True,
            "phase": self.phase,
            "night": self.night,
            "day": self.day,
            "alive_count": len(self.alive),
            "board": botc_script_board_counts(len(self.players), self.script),
            "votes_needed": self.votes_needed(),
            "block_id": self.block,
            "block_label": self.label(self.block) if self.block else None,
            "block_votes": self.block_votes,
            "vote": vote_info,
            "progress": None,
            "players": players_pub,
            "public_log": self.public_log[-40:],
            "winner": self.winner,
            "win_reason": self.win_reason,
        }

        if self.phase == "game_over":
            state["reveal"] = {
                "drunk_shown_as": self.drunk_shown_as,
                "lunatic_shown_as": self.lunatic_shown_as,
                "bluffs": self.bluffs,
                "red_herring_label": self.label(self.red_herring_id) if self.red_herring_id else None,
                "good_twin_label": self.label(self.good_twin_id) if self.good_twin_id else None,
                "storyteller_notes": self._format_gm_log_for_reveal(),
            }

        return state

    def player_state(self, pid: str) -> dict[str, Any]:
        if pid not in self.players:
            raise ValueError("Unknown player.")

        shown = self.shown_role(pid)
        action: dict[str, Any] | None = None

        if self.phase == "night":
            action = {
                "type": "live_night",
                "title": f"Night {self.night} — Eyes Closed",
                "prompt": "Close your eyes! The real-world Storyteller will tap and wake players around the circle. Check your Journal if the Storyteller sends you a private message.",
            }
        elif self.phase == "day":
            action = {
                "type": "live_day",
                "title": f"Day {self.day} — Town Square",
                "prompt": "Talk, whisper, and nominate in person! Votes are counted manually by the Storyteller around the circle.",
                "is_alive": pid in self.alive,
                "has_ghost_vote": pid not in self.alive and pid not in self.dead_vote_used,
            }
        elif self.phase == "day_vote" and self.vote_on is not None:
            action = {
                "type": "live_vote",
                "title": f"Manual Vote — {self.label(self.vote_on)}",
                "prompt": "Raise your hand in person when the Storyteller points around the circle!",
                "my_hand_up": pid in self.vote_yes_ids,
                "can_vote": self.can_vote(pid),
                "is_ghost_vote": pid not in self.alive and pid not in self.dead_vote_used,
            }

        return {
            "me": {
                "id": pid,
                "seat": self.seat(pid),
                "name": self.names[pid],
                "alive": pid in self.alive,
                "shown_role": shown,
                "category": botc_role_category(shown),
                "team": _team_of(shown),
                "ability": ALL_ROLE_DESCRIPTIONS.get(shown, ""),
                "extra_info": [],
                "has_ghost_vote": pid not in self.alive and pid not in self.dead_vote_used,
            },
            "action": action,
            "private_log": self.private_logs.get(pid, []),
        }

    def gm_state(self) -> dict[str, Any]:
        s = get_script(self.script)
        rows = []
        for pid in self.players:
            role = self.roles[pid]
            flags = []
            if role == "Drunk" and self.drunk_shown_as:
                flags.append(f"thinks {self.drunk_shown_as}")
            if role == "Lunatic" and self.lunatic_shown_as:
                flags.append(f"thinks {self.lunatic_shown_as}")
            if self.initial_roles.get(pid) != role:
                flags.append(f"was {self.initial_roles[pid]}")
            if pid in self.pending_night_deaths:
                flags.append("☠ Dying Tonight")
            for tok in self.tokens.get(pid, []):
                if tok not in flags:
                    flags.append(tok)

            rows.append({
                "id": pid,
                "seat": self.seat(pid),
                "name": self.names[pid],
                "alive": pid in self.alive,
                "has_ghost_vote": pid not in self.alive and pid not in self.dead_vote_used,
                "role": role,
                "shown_role": self.shown_role(pid),
                "team": _team_of(role),
                "category": botc_role_category(role),
                "tokens": list(self.tokens.get(pid, [])),
                "flags": flags,
                "queued_death": pid in self.pending_night_deaths,
                "vote_yes": pid in self.vote_yes_ids,
                "can_vote": self.can_vote(pid),
                "pending": False,
            })

        return {
            "live_gm": True,
            "script": self.script,
            "script_name": s["name"],
            "players": rows,
            "drunk_shown_as": self.drunk_shown_as,
            "lunatic_shown_as": self.lunatic_shown_as,
            "bluffs": list(self.bluffs),
            "red_herring_label": self.label(self.red_herring_id) if self.red_herring_id else None,
            "good_twin_label": self.label(self.good_twin_id) if self.good_twin_id else None,
            "poisoned_label": next(
                (self.label(p) for p in self.players if "Poisoned" in self.tokens.get(p, [])),
                None,
            ),
            "pending_night_deaths": [self.label(p) for p in self.pending_night_deaths],
            "night_order": self._build_night_order() if self.phase == "night" else [],
            "show_evil_info": self._show_evil_info(),
            "evil_info_sent": self.evil_info_sent,
            "preset_tokens": list(s["preset_tokens"]),
            "all_roles": script_all_roles(self.script),
            "gm_log": list(self.gm_log),
            "storyteller_notes": self._format_gm_log_for_reveal()[-30:],
        }

    # ------------------------------------------------------------------
    # Serialization (JSON crash-recovery)
    # ------------------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        return {
            "game_type": self.game_type,
            "script": self.script,
            "small_game_evil_info": self.small_game_evil_info,
            "players": self.players,
            "names": self.names,
            "roles": self.roles,
            "initial_roles": self.initial_roles,
            "drunk_shown_as": self.drunk_shown_as,
            "lunatic_shown_as": self.lunatic_shown_as,
            "bluffs": self.bluffs,
            "red_herring_id": self.red_herring_id,
            "good_twin_id": self.good_twin_id,
            "alive": self.alive,
            "dead_vote_used": self.dead_vote_used,
            "night": self.night,
            "day": self.day,
            "phase": self.phase,
            "tokens": self.tokens,
            "wake_done": self.wake_done,
            "pending_night_deaths": self.pending_night_deaths,
            "evil_info_sent": self.evil_info_sent,
            "executed_today": self.executed_today,
            "executed_and_died_today": self.executed_and_died_today,
            "last_executed_id": self.last_executed_id,
            "nominators": self.nominators,
            "nominated": self.nominated,
            "vote_on": self.vote_on,
            "vote_nominator": self.vote_nominator,
            "vote_yes_ids": self.vote_yes_ids,
            "block": self.block,
            "block_votes": self.block_votes,
            "public_log": self.public_log,
            "private_logs": self.private_logs,
            "gm_log": self.gm_log,
            "_next_log_id": self._next_log_id,
            "winner": self.winner,
            "win_reason": self.win_reason,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any], rng: random.Random | None = None) -> "BotcLiveEngine":
        eng = cls.__new__(cls)
        eng.rng = rng or random.Random()
        eng.script = data.get("script", "tb")
        eng.game_type = data.get("game_type", SCRIPT_LIVE_GAME_TYPES.get(eng.script, "botc_live"))
        eng.lunatic_shown_as = data.get("lunatic_shown_as")
        eng.good_twin_id = data.get("good_twin_id")
        for k, v in data.items():
            setattr(eng, k, v)
        eng._seat_map = {pid: i + 1 for i, pid in enumerate(eng.players)}
        return eng
