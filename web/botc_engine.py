"""
Fully Autonomous Game Master engine for Blood on the Clocktower.

Supports all 3 official Blood on the Clocktower editions ("scripts"):
  - Trouble Brewing ("tb")   -> game_type "botc"     (22 roles)
  - Bad Moon Rising ("bmr")  -> game_type "botc_bmr" (25 roles)
  - Sects & Violets ("snv")  -> game_type "botc_snv" (25 roles)

Features 2-stage parallel nights (with decoy prompts so nobody leaks info IRL),
immediate Evil team info before Night 1 actions, Smart Storyteller heuristics
(plausible misinformation, misregistration, Mayor bounce, Imp star-pass,
Lunatic illusions, Savant/Artist/Juggler/Gossip day abilities, Vortox,
Mastermind, Evil Twin, Fang Gu jump, Vigormortis, No Dashii, Zombuul, Po,
Shabaloth, Pukka, and full crash-recovery JSON serialization).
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
    DEMONS,
    MINIONS,
    OUTSIDERS,
    SETUP_COUNTS,
    TOWNSFOLK,
    botc_role_category,
    get_script,
    is_demon_role,
    is_evil_botc_role,
    is_minion_role,
    script_all_roles,
)

MIN_PLAYERS = 5
MAX_PLAYERS = 15

# Backwards-compatible Trouble Brewing exports
ALL_ROLES = TOWNSFOLK + OUTSIDERS + MINIONS + DEMONS
ROLE_DESCRIPTIONS: dict[str, str] = ALL_ROLE_DESCRIPTIONS

SCRIPT_AUTO_GAME_TYPES = {
    "tb": "botc",
    "bmr": "botc_bmr",
    "snv": "botc_snv",
}


def is_evil_role(role: str) -> bool:
    return is_evil_botc_role(role)


def team_of_role(role: str) -> str:
    return "Evil" if is_evil_botc_role(role) else "Good"


def botc_board_counts(n_players: int, script: str = "tb") -> dict[str, Any] | None:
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


class BotcEngine:
    """Autonomous Blood on the Clocktower Storyteller supporting TB, BMR, and S&V."""

    def __init__(
        self,
        players: list[tuple[str, str]],
        *,
        script: str = "tb",
        small_game_evil_info: bool = False,
        misregister_prob: float = 0.5,
        rng: random.Random | None = None,
        preset_setup: dict[str, Any] | None = None,
    ):
        if not (MIN_PLAYERS <= len(players) <= MAX_PLAYERS):
            raise ValueError(f"Blood on the Clocktower requires {MIN_PLAYERS} to {MAX_PLAYERS} players.")

        self.script: str = script if script in SCRIPT_AUTO_GAME_TYPES else "tb"
        self.game_type: str = SCRIPT_AUTO_GAME_TYPES[self.script]
        self.rng = rng or random.Random()
        self.small_game_evil_info = bool(small_game_evil_info)
        self.misregister_prob = float(misregister_prob)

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
            self.grandchild_id: str | None = preset_setup.get("grandchild_id")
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
            self.grandchild_id = None

        self.initial_roles: dict[str, str] = dict(self.roles)
        self.alignments: dict[str, str] = {p: team_of_role(self.roles[p]) for p in self.players}

        # TB Red Herring
        if self.script == "tb" and self.red_herring_id is None:
            good_players = [p for p in self.players if not is_evil_role(self.roles[p])]
            non_ft_good = [p for p in good_players if self.shown_role(p) != "Fortune Teller"]
            pool = non_ft_good or good_players
            self.red_herring_id = self.rng.choice(pool) if pool else None

        # BMR Lunatic fake bluffs & fake minions
        self.lunatic_fake_bluffs: list[str] = []
        self.lunatic_fake_minions: list[str] = []
        lunatic_pid = next((p for p in self.players if self.roles[p] == "Lunatic"), None)
        if lunatic_pid is not None:
            s = get_script(self.script)
            good_pool = [r for r in s["townsfolk"] + s["outsiders"] if r not in ("Lunatic", "Drunk")]
            self.lunatic_fake_bluffs = self.rng.sample(good_pool, min(3, len(good_pool)))
            n_minions = sum(1 for p in self.players if is_minion_role(self.roles[p]))
            others = [p for p in self.players if p != lunatic_pid]
            self.lunatic_fake_minions = self.rng.sample(others, min(n_minions, len(others)))

        # BMR Grandmother grandchild
        gm_pid = next((p for p in self.players if self.roles[p] == "Grandmother"), None)
        if gm_pid is not None and self.grandchild_id is None:
            good_others = [p for p in self.players if p != gm_pid and not is_evil_role(self.roles[p])]
            self.grandchild_id = self.rng.choice(good_others) if good_others else None

        # S&V Good Twin (paired with Evil Twin)
        et_pid = next((p for p in self.players if self.roles[p] == "Evil Twin"), None)
        if et_pid is not None and self.good_twin_id is None:
            good_players = [p for p in self.players if not is_evil_role(self.roles[p])]
            self.good_twin_id = self.rng.choice(good_players) if good_players else None

        # Core live state
        self.alive: list[str] = list(self.players)
        self.dead_vote_used: list[str] = []
        self.night: int = 0
        self.day: int = 0
        self.phase: str = "setup"

        # Trouble Brewing ongoing trackers
        self.poisoned_id: str | None = None
        self.monk_protected_id: str | None = None
        self.butler_master_id: str | None = None
        self.virgin_used: bool = False
        self.slayer_claims_used: list[str] = []

        # Bad Moon Rising ongoing trackers
        self.sailor_drunk_id: str | None = None
        self.innkeeper_protected: list[str] = []
        self.innkeeper_drunk_id: str | None = None
        self.courtier_used: bool = False
        self.courtier_drunk_role: str | None = None
        self.courtier_nights_left: int = 0
        self.professor_used: bool = False
        self.assassin_used: bool = False
        self.da_protected_id: str | None = None
        self.da_last_target: str | None = None
        self.exorcist_last_target: str | None = None
        self.exorcised_demon_id: str | None = None
        self.goon_drunk_id: str | None = None
        self.pukka_poisoned_id: str | None = None
        self.shabaloth_last_targets: list[str] = []
        self.po_charged: bool = False
        self.fool_used: bool = False
        self.zombuul_fake_dead: bool = False
        self.minstrel_drunk_today: bool = False
        self.outsider_died_today: bool = False
        self.any_died_today: bool = False
        self.mastermind_day: bool = False
        self.gossip_used_today: list[str] = []
        self.gossip_true_today: bool = False
        self.moonchild_pending_id: str | None = None
        self.moonchild_target_id: str | None = None

        # Sects & Violets ongoing trackers
        self.no_dashii_poisoned: list[str] = []
        self.vigormortis_minions: list[str] = []
        self.vigormortis_poisoned: list[str] = []
        self.sweetheart_drunk_id: str | None = None
        self.fang_gu_jumped: bool = False
        self.witch_cursed_id: str | None = None
        self.cerenovus_mad: dict[str, str] | None = None  # {"pid": ..., "role": ...}
        self.seamstress_used: bool = False
        self.philosopher_used: bool = False
        self.philosopher_gained: dict[str, str] = {}
        self.philosopher_drunk_id: str | None = None
        self.savant_used_today: bool = False
        self.artist_used: bool = False
        self.juggler_guesses: dict[str, dict[str, str]] = {}  # pid -> {target_id: role}
        self.juggler_used: list[str] = []
        self.klutz_pending_id: str | None = None
        self.barber_died_flag: bool = False
        self.demon_voted_today: bool = False
        self.minion_nominated_today: bool = False
        self.abnormal_count_tonight: int = 0
        self.woke_tonight: list[str] = []

        self._refresh_no_dashii_poison()

        # Night step tracking
        self.night_submissions: dict[str, Any] = {}
        self.night_ready: list[str] = []
        self.pending_night_deaths: list[str] = []
        self.pending_night_revivals: list[str] = []
        self.ravenkeeper_id: str | None = None
        self.pending_ft_picks: dict[str, list[str]] = {}
        self.last_night_summary: list[str] = []

        # Day tracking
        self.executed_today: str | None = None
        self.executed_and_died_today: str | None = None
        self.nominators: list[str] = []
        self.nominated: list[str] = []
        self.vote_on: str | None = None
        self.vote_nominator: str | None = None
        self.vote_choices: dict[str, str] = {}
        self.block: str | None = None
        self.block_votes: int = 0
        self.end_day_ready: list[str] = []

        # Logs & end state
        self.public_log: list[dict[str, Any]] = []
        self.private_logs: dict[str, list[dict[str, Any]]] = {p: [] for p in self.players}
        self.night_briefings: dict[str, list[str]] = {p: [] for p in self.players}
        self.storyteller_notes: list[str] = []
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

        # Deliver Evil team info (Minion Info / Demon Info) & Lunatic fake info & Evil Twin pairing
        # BEFORE Night 1 actions so Evil teammates know each other before acting!
        for pid in self.players:
            evil_info = self._evil_team_info(pid)
            if evil_info is not None:
                self._add_private(pid, evil_info["message"], kind="role")

        # Lunatic gets fake Demon Info on setup so they believe they are the Demon!
        if lunatic_pid is not None and self._show_evil_info():
            fake_m = ", ".join(self.label(m) for m in self.lunatic_fake_minions) or "none"
            fake_b = ", ".join(self.lunatic_fake_bluffs)
            self._add_private(
                lunatic_pid,
                f"**Demon Info:** Your Minion(s): **{fake_m}**. Not-in-play bluffs: **{fake_b}**.",
                kind="role",
            )

        # Evil Twin & Good Twin learn each other immediately at setup
        if et_pid is not None and self.good_twin_id is not None:
            gt = self.good_twin_id
            self._add_private(
                et_pid,
                f"**Evil Twin:** Your Good Twin is **{self.label(gt)}** ({self.roles[gt]}).",
                kind="role",
            )
            self._add_private(
                gt,
                f"**Evil Twin Warning:** **{self.label(et_pid)}** is the **Evil Twin**! You are their Good Twin ({self.roles[gt]}). If you are executed, Evil wins!",
                kind="role",
            )

        # Immediately start Night 1
        self._start_night()

    # ------------------------------------------------------------------
    # Setup helper using injected RNG (TB, BMR, S&V)
    # ------------------------------------------------------------------

    def _generate_setup(self, n: int) -> dict[str, Any]:
        s = get_script(self.script)
        tf_pool = list(s["townsfolk"])
        out_pool = list(s["outsiders"])
        min_pool = list(s["minions"])
        dem_pool = list(s["demons"])

        townsfolk, outsiders, minions, demons = SETUP_COUNTS[n]
        chosen_demons = self.rng.sample(dem_pool, demons)
        chosen_minions = self.rng.sample(min_pool, minions)
        evil_roles = chosen_demons + chosen_minions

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
            lunatic_shown_as = chosen_demons[0] if chosen_demons else self.rng.choice(dem_pool)

        bluffs = self.rng.sample(not_in_play, min(3, len(not_in_play)))
        return {
            "roles": roles,
            "drunk_shown_as": drunk_shown_as,
            "lunatic_shown_as": lunatic_shown_as,
            "bluffs": bluffs,
        }

    # ------------------------------------------------------------------
    # Basic helpers & health/alignment checks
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

    def effective_role(self, pid: str) -> str:
        """The role whose ability pid is currently using (accounts for Philosopher)."""
        if self.roles[pid] == "Philosopher" and pid in self.philosopher_gained:
            return self.philosopher_gained[pid]
        return self.roles[pid]

    def effective_shown_role(self, pid: str) -> str:
        if self.roles[pid] == "Philosopher" and pid in self.philosopher_gained:
            return self.philosopher_gained[pid]
        return self.shown_role(pid)

    def is_player_evil(self, pid: str) -> bool:
        return self.alignments.get(pid, team_of_role(self.roles[pid])) == "Evil"

    def is_visibly_alive(self, pid: str) -> bool:
        """Whether town sees pid as alive (Zombuul appears dead once fake-dead)."""
        if pid not in self.alive:
            return False
        if self.roles[pid] == "Zombuul" and self.zombuul_fake_dead:
            return False
        return True

    def visible_alive_players(self) -> list[str]:
        return [p for p in self.players if self.is_visibly_alive(p)]

    def is_healthy(self, pid: str) -> bool:
        role = self.roles[pid]
        if role == "Drunk":
            return False
        if pid == self.poisoned_id:
            return False
        if pid == self.pukka_poisoned_id:
            return False
        if pid == self.sailor_drunk_id:
            return False
        if pid == self.innkeeper_drunk_id:
            return False
        if pid == self.goon_drunk_id:
            return False
        if pid == self.sweetheart_drunk_id:
            return False
        if pid == self.philosopher_drunk_id:
            return False
        if pid in self.no_dashii_poisoned or pid in self.vigormortis_poisoned:
            return False
        if self.courtier_nights_left > 0 and self.courtier_drunk_role and role == self.courtier_drunk_role:
            return False
        if self.minstrel_drunk_today and role != "Minstrel":
            return False
        return True

    def ability_works(self, pid: str) -> bool:
        if pid in self.vigormortis_minions:
            return self.is_healthy(pid)
        return pid in self.alive and self.is_healthy(pid)

    def _vortox_active(self) -> bool:
        return any(self.roles[p] == "Vortox" and self.ability_works(p) for p in self.alive)

    def _info_is_true(self, pid: str) -> bool:
        """Whether pid's Townsfolk/Good info ability yields true info (checks health + Vortox)."""
        healthy = self.ability_works(pid)
        if not healthy:
            self.abnormal_count_tonight += 1
            return False
        eff = self.effective_role(pid)
        if self._vortox_active() and eff in ALL_TOWNSFOLK:
            self.abnormal_count_tonight += 1
            return False
        return True

    def _refresh_no_dashii_poison(self) -> None:
        self.no_dashii_poisoned = []
        for pid in self.players:
            if self.roles[pid] == "No Dashii" and pid in self.alive:
                # Check healthy without no_dashii_poisoned loop
                if pid != self.poisoned_id and pid != self.sweetheart_drunk_id:
                    idx = self.players.index(pid)
                    n = len(self.players)
                    for step in (-1, 1):
                        cur = (idx + step) % n
                        while cur != idx:
                            cand = self.players[cur]
                            if self.roles[cand] in ALL_TOWNSFOLK:
                                if cand not in self.no_dashii_poisoned:
                                    self.no_dashii_poisoned.append(cand)
                                break
                            cur = (cur + step) % n

    def can_vote(self, pid: str) -> bool:
        return self.is_visibly_alive(pid) or (pid in self.players and pid not in self.dead_vote_used)

    def alive_neighbours(self, pid: str) -> tuple[str, str]:
        idx = self.players.index(pid)
        n = len(self.players)
        left = (idx - 1) % n
        while not self.is_visibly_alive(self.players[left]) and left != idx:
            left = (left - 1) % n
        right = (idx + 1) % n
        while not self.is_visibly_alive(self.players[right]) and right != idx:
            right = (right + 1) % n
        return self.players[left], self.players[right]

    def votes_needed(self) -> int:
        return (len(self.visible_alive_players()) + 1) // 2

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

    def _add_briefing(self, pid: str, text: str) -> None:
        self.night_briefings[pid].append(text)
        self._add_private(pid, text, kind="night")

    def _note(self, text: str) -> None:
        self.storyteller_notes.append(f"[N{self.night}/D{self.day}] {text}")

    # ------------------------------------------------------------------
    # Option 1 Smart Rules: Misregistration & Plausible Misinformation
    # ------------------------------------------------------------------

    def _registers_as_evil(self, pid: str, allow_dead_misreg: bool = False) -> bool:
        role = self.roles[pid]
        can_misreg = self.is_healthy(pid) and (allow_dead_misreg or pid in self.alive)
        if role == "Recluse" and can_misreg:
            if self.rng.random() < self.misregister_prob:
                self._note(f"Recluse ({self.label(pid)}) registered as Evil.")
                return True
            return False
        if role == "Spy" and can_misreg:
            if self.rng.random() < self.misregister_prob:
                self._note(f"Spy ({self.label(pid)}) registered as Good.")
                return False
            return True
        return self.is_player_evil(pid)

    def _registers_as_demon(self, pid: str, *, for_slayer: bool = False) -> bool:
        role = self.roles[pid]
        if is_demon_role(role):
            return True
        if role == "Recluse" and self.is_healthy(pid):
            prob = 0.25 if for_slayer else self.misregister_prob
            if self.rng.random() < prob:
                self._note(f"Recluse ({self.label(pid)}) registered as the Demon.")
                return True
        return False

    def _registers_as_townsfolk(self, pid: str) -> bool:
        role = self.roles[pid]
        if role in ALL_TOWNSFOLK:
            return True
        if role == "Spy" and self.ability_works(pid):
            if self.rng.random() < self.misregister_prob:
                self._note(f"Spy ({self.label(pid)}) registered as a Townsfolk.")
                return True
        return False

    def _character_seen_by_ability(self, pid: str, *, allow_dead_misreg: bool = True) -> str:
        role = self.roles[pid]
        can_misreg = self.is_healthy(pid) and (allow_dead_misreg or pid in self.alive)
        s = get_script(self.script)
        if role == "Recluse" and can_misreg and self.rng.random() < self.misregister_prob:
            fake = self.rng.choice(s["minions"] + s["demons"])
            self._note(f"Recluse ({self.label(pid)}) registered as {fake}.")
            return fake
        if role == "Spy" and can_misreg and self.rng.random() < self.misregister_prob:
            good_bluffs = [r for r in self.bluffs if r in s["townsfolk"] + s["outsiders"]]
            fake = self.rng.choice(good_bluffs or s["townsfolk"])
            self._note(f"Spy ({self.label(pid)}) registered as {fake}.")
            return fake
        return role

    def _plausible_fake_role(self, exclude: set[str], pool: list[str] | None = None) -> str:
        all_script_roles = script_all_roles(self.script)
        candidates = [r for r in (pool or all_script_roles) if r not in exclude]
        preferred = [r for r in candidates if r in self.bluffs or r not in self.roles.values()]
        return self.rng.choice(preferred or candidates or all_script_roles)

    def _grimoire_snapshot(self, perturb: bool = False) -> list[dict[str, Any]]:
        roles_map = dict(self.roles)
        if perturb:
            non_spies = [p for p in self.players if self.roles[p] != "Spy"]
            if len(non_spies) >= 2:
                a, b = self.rng.sample(non_spies, 2)
                roles_map[a], roles_map[b] = roles_map[b], roles_map[a]
        rows = []
        for pid in self.players:
            role = roles_map[pid]
            extra = []
            if role == "Drunk" and self.drunk_shown_as:
                extra.append(f"thinks {self.drunk_shown_as}")
            if role == "Lunatic" and self.lunatic_shown_as:
                extra.append(f"thinks {self.lunatic_shown_as}")
            if pid == self.poisoned_id and not perturb:
                extra.append("Poisoned")
            if pid == self.red_herring_id:
                extra.append("Red Herring")
            rows.append({
                "id": pid,
                "seat": self.seat(pid),
                "name": self.names[pid],
                "role": role,
                "alive": self.is_visibly_alive(pid),
                "notes": extra,
            })
        return rows

    # ------------------------------------------------------------------
    # Evil Team Info (Delivered BEFORE Night 1 Actions)
    # ------------------------------------------------------------------

    def _show_evil_info(self) -> bool:
        return len(self.players) >= 7 or self.small_game_evil_info

    def _evil_team_info(self, pid: str) -> dict[str, Any] | None:
        """Return Night 1 Evil team info for a starting Demon or Minion (None for Good/Drunk/Lunatic)."""
        initial_role = self.initial_roles.get(pid, self.roles[pid])
        if not is_evil_role(initial_role):
            return None

        if not self._show_evil_info():
            return {
                "revealed": False,
                "message": "Small game (5–6 players): Evil players do not learn each other or bluffs on Night 1.",
                "extra_lines": ["Small game (5–6p): Evil players do not learn teammates or bluffs."],
                "teammates": {},
            }

        demons = [p for p in self.players if is_demon_role(self.initial_roles.get(p, self.roles[p]))]
        minions = [p for p in self.players if is_minion_role(self.initial_roles.get(p, self.roles[p]))]

        if is_minion_role(initial_role):
            demon_str = ", ".join(self.label(d) for d in demons)
            other_minions = [o for o in minions if o != pid]
            other_m = [self.label(o) for o in other_minions]
            promoted = self.roles[pid] != initial_role
            if promoted:
                msg = f"**Evil Team Info:** Starting Demon: **{demon_str}**."
            else:
                msg = f"**Minion Info:** Your Demon is **{demon_str}**."
            if other_m:
                msg += f" Fellow Minion(s): {', '.join(other_m)}."
            demon_label = "Starting Demon" if promoted else "Your Demon"
            extra_lines = [f"{demon_label}: {demon_str}"]
            if other_m:
                extra_lines.append(f"Fellow Minion(s): {', '.join(other_m)}")
            teammates = {d: "Demon" for d in demons}
            for o in other_minions:
                teammates[o] = "Minion"
            return {
                "revealed": True,
                "message": msg,
                "extra_lines": extra_lines,
                "teammates": teammates,
            }

        minion_str = ", ".join(self.label(m) for m in minions) or "none"
        bluff_str = ", ".join(self.bluffs)
        lunatics = [self.label(p) for p in self.players if self.roles[p] == "Lunatic"]
        lun_suffix = f" The **Lunatic** is **{', '.join(lunatics)}**." if lunatics else ""
        msg = f"**Demon Info:** Your Minion(s): **{minion_str}**. Not-in-play bluffs: **{bluff_str}**.{lun_suffix}"
        extra = [f"Your Minion(s): {minion_str}", f"Bluffs: {bluff_str}"]
        if lunatics:
            extra.append(f"Lunatic: {', '.join(lunatics)}")
        return {
            "revealed": True,
            "message": msg,
            "extra_lines": extra,
            "teammates": {m: "Minion" for m in minions},
        }

    # ------------------------------------------------------------------
    # Night phase lifecycle & prompts (TB, BMR, S&V)
    # ------------------------------------------------------------------

    def _can_act_at_night(self, pid: str) -> bool:
        if pid in self.alive:
            return True
        if pid in self.vigormortis_minions:
            return True
        return False

    def _night_prompt_for(self, pid: str) -> dict[str, Any]:
        """Build the night_actions prompt for one player (including decoys!)."""
        if not self._can_act_at_night(pid):
            return {"type": "wait", "title": f"Night {self.night}", "prompt": "You are dead. Rest while the living act."}

        shown = self.effective_shown_role(pid)
        s = get_script(self.script)
        all_p = list(self.players)
        others = [p for p in self.players if p != pid]
        alive_p = self.visible_alive_players()
        alive_others = [p for p in alive_p if p != pid]
        dead_p = [p for p in self.players if not self.is_visibly_alive(p)]
        all_script_roles = script_all_roles(self.script)
        good_script_roles = list(s["townsfolk"] + s["outsiders"])

        prompt: dict[str, Any] | None = None

        # ---- Trouble Brewing prompts ----
        if shown == "Poisoner":
            prompt = {
                "type": "pick_players", "picks": 1, "allowed": all_p,
                "title": f"Night {self.night} — Poisoner",
                "prompt": "Choose 1 player to poison tonight and tomorrow.",
            }
        elif shown == "Butler":
            prompt = {
                "type": "pick_players", "picks": 1, "allowed": others,
                "title": f"Night {self.night} — Butler",
                "prompt": "Choose your master (not yourself). Tomorrow you may only vote if they vote.",
            }
        elif shown == "Fortune Teller":
            prompt = {
                "type": "pick_players", "picks": 2, "allowed": all_p,
                "title": f"Night {self.night} — Fortune Teller",
                "prompt": "Choose 2 players to sense if either is the Demon.",
            }
        elif self.night > 1 and shown == "Monk":
            prompt = {
                "type": "pick_players", "picks": 1, "allowed": others,
                "title": f"Night {self.night} — Monk",
                "prompt": "Choose 1 other player to protect from the Demon tonight.",
            }
        elif self.night > 1 and shown == "Imp":
            prompt = {
                "type": "pick_players", "picks": 1, "allowed": all_p,
                "title": f"Night {self.night} — Imp",
                "prompt": "Choose 1 player to kill tonight (choose yourself to star-pass to a Minion).",
            }

        # ---- Bad Moon Rising prompts ----
        elif shown == "Sailor":
            pool = alive_p or all_p
            prompt = {
                "type": "pick_players", "picks": 1, "allowed": pool,
                "title": f"Night {self.night} — Sailor",
                "prompt": "Choose an alive player to drink with (either you or they become drunk until dusk).",
            }
        elif shown == "Chambermaid":
            pool = alive_others if len(alive_others) >= 2 else others
            prompt = {
                "type": "pick_players", "picks": 2, "allowed": pool,
                "title": f"Night {self.night} — Chambermaid",
                "prompt": "Choose 2 other alive players: learn how many woke tonight due to their ability.",
            }
        elif shown == "Courtier" and not self.courtier_used:
            prompt = {
                "type": "pick_players", "picks": 0, "allowed": [],
                "allow_skip": True,
                "role_choices": all_script_roles,
                "title": f"Night {self.night} — Courtier (1/game)",
                "prompt": "Once per game: choose a character to make drunk for 3 nights & 3 days, or skip.",
            }
        elif shown == "Devil's Advocate":
            pool = [p for p in alive_p if p != self.da_last_target] or alive_p or all_p
            prompt = {
                "type": "pick_players", "picks": 1, "allowed": pool,
                "title": f"Night {self.night} — Devil's Advocate",
                "prompt": "Choose 1 living player (different from last night): if executed tomorrow, they survive.",
            }
        elif self.night > 1 and shown == "Exorcist":
            pool = [p for p in all_p if p != self.exorcist_last_target] or all_p
            prompt = {
                "type": "pick_players", "picks": 1, "allowed": pool,
                "title": f"Night {self.night} — Exorcist",
                "prompt": "Choose 1 player (different from last night): if Demon, they learn you & can't kill tonight.",
            }
        elif self.night > 1 and shown == "Innkeeper":
            pool = alive_p if len(alive_p) >= 2 else all_p
            prompt = {
                "type": "pick_players", "picks": 2, "allowed": pool,
                "title": f"Night {self.night} — Innkeeper",
                "prompt": "Choose 2 players: they can't die tonight, but 1 is drunk until dusk.",
            }
        elif self.night > 1 and shown == "Gambler":
            prompt = {
                "type": "pick_players", "picks": 1, "allowed": all_p,
                "role_choices": all_script_roles,
                "title": f"Night {self.night} — Gambler",
                "prompt": "Choose 1 player & guess their character: if you guess wrong, you die tonight.",
            }
        elif self.night > 1 and shown == "Professor" and not self.professor_used and dead_p:
            prompt = {
                "type": "pick_players", "picks": 1, "allowed": dead_p,
                "allow_skip": True,
                "title": f"Night {self.night} — Professor (1/game)",
                "prompt": "Once per game: choose 1 dead player to resurrect (if they are a Townsfolk), or skip.",
            }
        elif self.night > 1 and shown == "Assassin" and not self.assassin_used:
            prompt = {
                "type": "pick_players", "picks": 1, "allowed": all_p,
                "allow_skip": True,
                "title": f"Night {self.night} — Assassin (1/game)",
                "prompt": "Once per game: choose 1 player to kill (pierces all protection!), or skip.",
            }
        elif self.night > 1 and shown == "Godfather" and self.outsider_died_today:
            prompt = {
                "type": "pick_players", "picks": 1, "allowed": all_p,
                "title": f"Night {self.night} — Godfather",
                "prompt": "An Outsider died today! Choose 1 player to kill tonight.",
            }
        elif shown == "Pukka":
            prompt = {
                "type": "pick_players", "picks": 1, "allowed": all_p,
                "title": f"Night {self.night} — Pukka",
                "prompt": "Choose 1 player to poison tonight (your previously poisoned victim dies tonight).",
            }
        elif self.night > 1 and shown == "Zombuul" and not self.any_died_today:
            prompt = {
                "type": "pick_players", "picks": 1, "allowed": all_p,
                "title": f"Night {self.night} — Zombuul",
                "prompt": "Nobody died today! Choose 1 player to kill tonight.",
            }
        elif self.night > 1 and shown == "Shabaloth":
            pool = all_p
            picks = min(2, len(pool))
            prompt = {
                "type": "pick_players", "picks": picks, "allowed": pool,
                "title": f"Night {self.night} — Shabaloth",
                "prompt": "Choose 2 players to kill tonight.",
            }
        elif self.night > 1 and shown == "Po":
            is_lunatic = self.roles[pid] == "Lunatic"
            charged = False if is_lunatic else self.po_charged
            if charged:
                picks = min(3, len(all_p))
                prompt = {
                    "type": "pick_players", "picks": picks, "allowed": all_p,
                    "title": f"Night {self.night} — Po (CHARGED: 3 Kills!)",
                    "prompt": "You charged last night! Choose 3 players to kill tonight.",
                }
            else:
                prompt = {
                    "type": "pick_players", "picks": 1, "allowed": all_p,
                    "allow_skip": True,
                    "title": f"Night {self.night} — Po",
                    "prompt": "Choose 1 player to kill tonight, OR Skip to charge 3 kills for tomorrow night!",
                }

        # ---- Sects & Violets prompts ----
        elif shown == "Dreamer":
            prompt = {
                "type": "pick_players", "picks": 1, "allowed": others,
                "title": f"Night {self.night} — Dreamer",
                "prompt": "Choose 1 other player: learn 1 Good & 1 Evil character (1 is their true character).",
            }
        elif shown == "Snake Charmer":
            pool = alive_p or all_p
            prompt = {
                "type": "pick_players", "picks": 1, "allowed": pool,
                "title": f"Night {self.night} — Snake Charmer",
                "prompt": "Choose an alive player: if they are the Demon, you swap roles & alignments!",
            }
        elif shown == "Seamstress" and not self.seamstress_used:
            pool = others if len(others) >= 2 else all_p
            prompt = {
                "type": "pick_players", "picks": 2, "allowed": pool,
                "allow_skip": True,
                "title": f"Night {self.night} — Seamstress (1/game)",
                "prompt": "Once per game: choose 2 other players to learn if they share an alignment, or skip.",
            }
        elif shown == "Philosopher" and not self.philosopher_used and pid not in self.philosopher_gained:
            prompt = {
                "type": "pick_players", "picks": 0, "allowed": [],
                "allow_skip": True,
                "role_choices": [r for r in good_script_roles if r != "Philosopher"],
                "title": f"Night {self.night} — Philosopher (1/game)",
                "prompt": "Once per game: choose a Good character to gain its ability (drunks them if in play), or skip.",
            }
        elif shown == "Witch" and len(self.visible_alive_players()) > 3:
            prompt = {
                "type": "pick_players", "picks": 1, "allowed": all_p,
                "title": f"Night {self.night} — Witch",
                "prompt": "Choose 1 player to curse: if they nominate tomorrow, they die immediately.",
            }
        elif shown == "Cerenovus":
            prompt = {
                "type": "pick_players", "picks": 1, "allowed": all_p,
                "role_choices": good_script_roles,
                "title": f"Night {self.night} — Cerenovus",
                "prompt": "Choose 1 player & a Good character: they must be 'mad' as that character tomorrow.",
            }
        elif self.night > 1 and shown == "Pit-Hag":
            prompt = {
                "type": "pick_players", "picks": 1, "allowed": all_p,
                "allow_skip": True,
                "role_choices": all_script_roles,
                "title": f"Night {self.night} — Pit-Hag",
                "prompt": "Choose 1 player & a character they become (if not in play), or skip.",
            }
        elif self.night > 1 and shown in ("Fang Gu", "Vigormortis", "No Dashii", "Vortox"):
            prompt = {
                "type": "pick_players", "picks": 1, "allowed": all_p,
                "title": f"Night {self.night} — {shown}",
                "prompt": f"Choose 1 player to kill tonight ({shown}).",
            }

        if prompt is None:
            prompt = {
                "type": "decoy",
                "title": f"Night {self.night}",
                "prompt": "Tap below to confirm you are awake/ready (everyone taps at night so abilities stay secret).",
            }

        # Attach Evil team info (or Lunatic's fake Demon info!) before they act
        evil_info = self._evil_team_info(pid)
        if evil_info is not None:
            if evil_info["revealed"]:
                if self.night == 1 or prompt["type"] == "pick_players":
                    prompt["evil_info"] = evil_info["message"]
                if prompt["type"] == "pick_players" and evil_info["teammates"]:
                    prompt["teammates"] = dict(evil_info["teammates"])
            elif self.night == 1:
                prompt["evil_info"] = evil_info["message"]
        elif self.roles[pid] == "Lunatic" and self._show_evil_info():
            if self.night == 1 or prompt["type"] == "pick_players":
                fake_m = ", ".join(self.label(m) for m in self.lunatic_fake_minions) or "none"
                fake_b = ", ".join(self.lunatic_fake_bluffs)
                prompt["evil_info"] = f"**Demon Info:** Your Minion(s): **{fake_m}**. Not-in-play bluffs: **{fake_b}**."
                if prompt["type"] == "pick_players" and self.lunatic_fake_minions:
                    prompt["teammates"] = {m: "Minion" for m in self.lunatic_fake_minions}

        return prompt

    def _required_night_submitters(self) -> list[str]:
        return [p for p in self.players if self._can_act_at_night(p)]

    def _start_night(self) -> None:
        self.night += 1
        self.phase = "night_actions"
        self.night_submissions = {}
        self.night_ready = []
        self.pending_night_deaths = []
        self.pending_night_revivals = []
        self.ravenkeeper_id = None
        self.pending_ft_picks = {}
        self.last_night_summary = []
        self.monk_protected_id = None
        self.innkeeper_protected = []
        self.exorcised_demon_id = None
        self.abnormal_count_tonight = 0
        self.woke_tonight = []
        self.night_briefings = {p: [] for p in self.players}
        self._add_public(f"Night {self.night} falls. Everyone look at your phone.", kind="phase")

    def submit_night_action(
        self,
        pid: str,
        targets: list[str] | None = None,
        *,
        role: str | None = None,
        skip: bool = False,
    ) -> None:
        """Submit a player's night action (or decoy confirm, or Ravenkeeper pick)."""
        if pid not in self.players:
            raise ValueError("Unknown player.")

        if self.phase == "night_ravenkeeper":
            if pid != self.ravenkeeper_id:
                raise ValueError("Waiting for another player right now.")
            targets = list(targets or [])
            if len(targets) != 1 or targets[0] not in self.players:
                raise ValueError("Choose exactly 1 player.")
            self._resolve_ravenkeeper_choice(pid, targets[0])
            return

        if self.phase != "night_actions":
            raise ValueError("Not currently accepting night actions.")
        if not self._can_act_at_night(pid):
            raise ValueError("Dead players do not act at night.")

        prompt = self._night_prompt_for(pid)
        if prompt["type"] == "decoy":
            self.night_submissions[pid] = {"type": "decoy", "targets": [], "role": None, "skip": True}
        elif skip and prompt.get("allow_skip"):
            self.night_submissions[pid] = {"type": "skip", "targets": [], "role": None, "skip": True}
        else:
            targets = list(targets or [])
            picks = int(prompt.get("picks", 0))
            allowed = set(prompt.get("allowed", []))
            if len(targets) != picks or len(set(targets)) != picks:
                raise ValueError(f"Choose exactly {picks} distinct player(s).")
            if not all(t in allowed for t in targets):
                raise ValueError("Invalid target selection.")
            chosen_role = None
            if prompt.get("role_choices"):
                if not role or role not in prompt["role_choices"]:
                    raise ValueError("Choose a valid character.")
                chosen_role = role
            self.night_submissions[pid] = {
                "type": "pick",
                "targets": targets,
                "role": chosen_role,
                "skip": False,
            }

        if all(p in self.night_submissions for p in self._required_night_submitters()):
            self._resolve_night_stage_one()

    # ------------------------------------------------------------------
    # Protection & Death Engine (Unified across TB, BMR, S&V)
    # ------------------------------------------------------------------

    def _is_protected_from_death(self, target: str, *, by_demon: bool = True, pierce_all: bool = False) -> bool:
        if pierce_all:
            return False
        if by_demon and target == self.monk_protected_id:
            return True
        if by_demon and self.roles[target] == "Soldier" and self.ability_works(target):
            return True
        if target in self.innkeeper_protected:
            return True
        if self.roles[target] == "Sailor" and self.ability_works(target):
            return True
        # Tea Lady: if both alive neighbours of healthy Tea Lady are Good, they can't die
        for tl in self.alive:
            if self.roles[tl] == "Tea Lady" and self.ability_works(tl):
                l_nb, r_nb = self.alive_neighbours(tl)
                if target in (l_nb, r_nb) and not self.is_player_evil(l_nb) and not self.is_player_evil(r_nb):
                    return True
        return False

    def _check_goon_trigger(self, actor: str, targets: list[str]) -> bool:
        """If actor is the 1st player targeting a healthy alive Goon tonight, actor becomes drunk & Goon flips."""
        if self.goon_drunk_id is not None:
            return False
        for t in targets:
            if t != actor and self.roles[t] == "Goon" and self.ability_works(t):
                self.goon_drunk_id = actor
                new_align = self.alignments.get(actor, "Good")
                old_align = self.alignments.get(t, "Good")
                self.alignments[t] = new_align
                self.abnormal_count_tonight += 1
                self._note(f"Goon ({self.label(t)}) drunked {self.label(actor)} and became {new_align}.")
                if new_align != old_align:
                    self._add_briefing(t, f"**Goon:** You were targeted tonight and are now **{new_align}**!")
                return True
        return False

    def _try_kill_at_night(
        self,
        target: str,
        *,
        by_demon: bool = False,
        pierce_all: bool = False,
        allow_sw_takeover: bool = True,
        cause: str = "Demon",
    ) -> bool:
        if target not in self.alive:
            return False
        if self._is_protected_from_death(target, by_demon=by_demon, pierce_all=pierce_all):
            self._note(f"{cause} attacked {self.label(target)}, but protection saved them.")
            return False
        # Fool survives 1st death
        if not pierce_all and self.roles[target] == "Fool" and not self.fool_used and self.ability_works(target):
            self.fool_used = True
            self._note(f"Fool ({self.label(target)}) survived their 1st death.")
            return False
        # Zombuul 1st death -> secretly stays alive, registers dead
        if not pierce_all and self.roles[target] == "Zombuul" and not self.zombuul_fake_dead and self.ability_works(target):
            self.zombuul_fake_dead = True
            self.pending_night_deaths.append(target)
            self._note(f"Zombuul ({self.label(target)}) faked their 1st death at night.")
            return True

        self._kill_at_night(target, allow_sw_takeover=allow_sw_takeover, by_demon=by_demon)
        return True

    def _kill_at_night(self, pid: str, *, allow_sw_takeover: bool = True, by_demon: bool = False) -> None:
        if pid not in self.alive:
            return
        alive_before = len(self.visible_alive_players())
        was_demon = is_demon_role(self.roles[pid])
        was_poisoner = self.roles[pid] == "Poisoner"
        was_sweetheart = self.roles[pid] == "Sweetheart"
        was_barber = self.roles[pid] == "Barber"
        was_moonchild = self.roles[pid] == "Moonchild"
        was_klutz = self.roles[pid] == "Klutz"
        was_sage = self.effective_role(pid) == "Sage"
        was_healthy = self.is_healthy(pid)

        self.alive.remove(pid)
        if pid not in self.pending_night_deaths:
            self.pending_night_deaths.append(pid)
        if was_poisoner:
            self.poisoned_id = None
        if self.roles[pid] == "No Dashii":
            self._refresh_no_dashii_poison()

        # Grandmother dies if Demon killed their grandchild
        if by_demon and pid == self.grandchild_id:
            for gm in list(self.alive):
                if self.roles[gm] == "Grandmother" and self.ability_works(gm):
                    self._note(f"Grandmother ({self.label(gm)}) died alongside grandchild {self.label(pid)}.")
                    self._kill_at_night(gm, allow_sw_takeover=False, by_demon=False)

        # Sweetheart drunks 1 random Good player permanently
        if was_sweetheart and was_healthy and self.sweetheart_drunk_id is None:
            goods = [p for p in self.alive if not self.is_player_evil(p)]
            if goods:
                self.sweetheart_drunk_id = self.rng.choice(goods)
                self._note(f"Sweetheart died → {self.label(self.sweetheart_drunk_id)} is permanently drunk.")

        if was_barber and was_healthy:
            self.barber_died_flag = True
        if was_moonchild and was_healthy:
            self.moonchild_pending_id = pid
        if was_klutz and was_healthy:
            self.klutz_pending_id = pid

        # Sage learns 2 players (1 is the Demon) when killed by the Demon
        if by_demon and was_sage:
            demons = [p for p in self.alive if is_demon_role(self.roles[p])]
            others = [p for p in self.players if p != pid]
            if demons and len(others) >= 2:
                true_d = demons[0]
                if was_healthy and not self._vortox_active():
                    decoy = self.rng.choice([p for p in others if p != true_d])
                    pair = [true_d, decoy]
                else:
                    non_d = [p for p in others if p not in demons]
                    pair = self.rng.sample(non_d, 2) if len(non_d) >= 2 else self.rng.sample(others, 2)
                self.rng.shuffle(pair)
                self._add_briefing(
                    pid,
                    f"**Sage:** You were killed by the Demon! One of **{self.label(pair[0])}** or **{self.label(pair[1])}** is the Demon.",
                )

        if was_demon and allow_sw_takeover:
            self._check_scarlet_woman_takeover(alive_before)

    # ------------------------------------------------------------------
    # Night Resolution (Stage 1: Control/Drunk/Kills -> Stage 2: Info)
    # ------------------------------------------------------------------

    def _resolve_night_stage_one(self) -> None:
        # Clear single-night/dusk-expiring effects
        self.poisoned_id = None
        self.monk_protected_id = None
        self.butler_master_id = None
        self.sailor_drunk_id = None
        self.innkeeper_protected = []
        self.innkeeper_drunk_id = None
        self.goon_drunk_id = None
        self.witch_cursed_id = None
        self.cerenovus_mad = None
        self.da_protected_id = None
        self.exorcised_demon_id = None

        # Tick down Courtier 3-night drunkenness
        if self.courtier_nights_left > 0:
            self.courtier_nights_left -= 1
            if self.courtier_nights_left == 0:
                self.courtier_drunk_role = None

        # Track who woke due to their own ability tonight (for Chambermaid)
        for pid, sub in self.night_submissions.items():
            if sub.get("type") in ("pick", "skip") and self.roles[pid] != "Drunk":
                if pid not in self.woke_tonight:
                    self.woke_tonight.append(pid)

        # ---- Control, Poison, Drunk & Protection (before info & kills) ----

        # Philosopher (S&V)
        for pid in list(self.alive):
            if self.roles[pid] == "Philosopher" and not self.philosopher_used:
                sub = self.night_submissions.get(pid)
                if sub and not sub.get("skip") and sub.get("role"):
                    self.philosopher_used = True
                    chosen = sub["role"]
                    if self.ability_works(pid):
                        self.philosopher_gained[pid] = chosen
                        for other in self.players:
                            if other != pid and self.roles[other] == chosen:
                                self.philosopher_drunk_id = other
                                self._note(f"Philosopher ({self.label(pid)}) gained {chosen}, drunking {self.label(other)}.")
                        self._add_briefing(pid, f"**Philosopher:** You now have the **{chosen}** ability!")

        # Courtier (BMR)
        for pid in list(self.alive):
            if self.roles[pid] == "Courtier" and not self.courtier_used:
                sub = self.night_submissions.get(pid)
                if sub and not sub.get("skip") and sub.get("role"):
                    self.courtier_used = True
                    if self.ability_works(pid):
                        self.courtier_drunk_role = sub["role"]
                        self.courtier_nights_left = 3
                        self._note(f"Courtier ({self.label(pid)}) drunked {self.courtier_drunk_role} for 3 nights.")
                        self._add_briefing(pid, f"**Courtier:** You drank with the **{self.courtier_drunk_role}** (drunk for 3 nights).")

        # Sailor (BMR)
        for pid in list(self.alive):
            if self.roles[pid] == "Sailor":
                sub = self.night_submissions.get(pid)
                if sub and sub.get("targets"):
                    target = sub["targets"][0]
                    self._check_goon_trigger(pid, [target])
                    if self.ability_works(pid):
                        if self.is_player_evil(target) or self.rng.random() < 0.5:
                            self.sailor_drunk_id = pid
                            self._note(f"Sailor ({self.label(pid)}) drank with {self.label(target)} → Sailor is drunk.")
                        else:
                            self.sailor_drunk_id = target
                            self._note(f"Sailor ({self.label(pid)}) drank with {self.label(target)} → {self.label(target)} is drunk.")

        # Poisoner (TB)
        for pid in list(self._required_night_submitters()):
            if self.roles[pid] == "Poisoner" and self.ability_works(pid):
                sub = self.night_submissions.get(pid)
                if sub and sub.get("targets"):
                    self.poisoned_id = sub["targets"][0]
                    self._note(f"Poisoner ({self.label(pid)}) poisoned {self.label(self.poisoned_id)}.")

        # Snake Charmer (S&V)
        for pid in list(self.alive):
            if self.effective_role(pid) == "Snake Charmer":
                sub = self.night_submissions.get(pid)
                if sub and sub.get("targets"):
                    target = sub["targets"][0]
                    if self.ability_works(pid) and is_demon_role(self.roles[target]):
                        demon_role = self.roles[target]
                        self.roles[pid] = demon_role
                        self.alignments[pid] = "Evil"
                        self.roles[target] = "Snake Charmer"
                        self.alignments[target] = "Good"
                        self.poisoned_id = target
                        self._refresh_no_dashii_poison()
                        self._note(f"Snake Charmer ({self.label(pid)}) swapped with Demon ({self.label(target)}, {demon_role})!")
                        self._add_briefing(pid, f"**Snake Charmer:** You charmed the Demon! You are now the **Evil {demon_role}**!")
                        self._add_briefing(target, "**Snake Charmer:** You were charmed! You are now a **Good, poisoned Snake Charmer**!")

        # Butler (TB)
        for pid in list(self.alive):
            if self.roles[pid] == "Butler":
                sub = self.night_submissions.get(pid)
                if sub and sub.get("targets"):
                    self.butler_master_id = sub["targets"][0]
                    self._add_briefing(pid, f"Your master tomorrow is **{self.label(self.butler_master_id)}**.")

        # Devil's Advocate (BMR)
        for pid in list(self._required_night_submitters()):
            if self.roles[pid] == "Devil's Advocate" and self.ability_works(pid):
                sub = self.night_submissions.get(pid)
                if sub and sub.get("targets"):
                    target = sub["targets"][0]
                    self._check_goon_trigger(pid, [target])
                    if self.ability_works(pid):
                        self.da_protected_id = target
                        self.da_last_target = target
                        self._note(f"Devil's Advocate ({self.label(pid)}) protected {self.label(target)} from execution.")

        # Witch (S&V)
        for pid in list(self._required_night_submitters()):
            if self.roles[pid] == "Witch" and self.ability_works(pid) and len(self.visible_alive_players()) > 3:
                sub = self.night_submissions.get(pid)
                if sub and sub.get("targets"):
                    self.witch_cursed_id = sub["targets"][0]
                    self._note(f"Witch ({self.label(pid)}) cursed {self.label(self.witch_cursed_id)}.")

        # Cerenovus (S&V)
        for pid in list(self._required_night_submitters()):
            if self.roles[pid] == "Cerenovus" and self.ability_works(pid):
                sub = self.night_submissions.get(pid)
                if sub and sub.get("targets") and sub.get("role"):
                    t = sub["targets"][0]
                    r = sub["role"]
                    self.cerenovus_mad = {"pid": t, "role": r}
                    self._note(f"Cerenovus ({self.label(pid)}) made {self.label(t)} mad as {r}.")
                    self._add_briefing(t, f"**Cerenovus Madness:** You are **mad** that you are the **{r}** tomorrow (claim {r} or you may be executed!).")

        # Lunatic pick report to real Demon (BMR)
        for pid in list(self.alive):
            if self.roles[pid] == "Lunatic":
                sub = self.night_submissions.get(pid)
                if sub and sub.get("targets"):
                    t_str = ", ".join(self.label(t) for t in sub["targets"])
                    for d in self.alive:
                        if is_demon_role(self.roles[d]):
                            self._add_briefing(d, f"**Lunatic ({self.label(pid)}):** Tonight the Lunatic chose **{t_str}**.")

        # Pukka acts on Night 1 too (poisons target; Night 2+ kills previous victim)
        for pid in list(self.alive):
            if self.roles[pid] == "Pukka":
                sub = self.night_submissions.get(pid)
                if sub and sub.get("targets"):
                    target = sub["targets"][0]
                    self._check_goon_trigger(pid, [target])
                    if self.ability_works(pid):
                        prev = self.pukka_poisoned_id
                        self.pukka_poisoned_id = target
                        self._note(f"Pukka ({self.label(pid)}) poisoned {self.label(target)}.")
                        if self.night > 1 and prev is not None:
                            self._try_kill_at_night(prev, by_demon=True, cause="Pukka")

        # Capture Fortune Teller picks for Stage 2
        self.pending_ft_picks = {}
        for pid in list(self.alive):
            if self.shown_role(pid) == "Fortune Teller":
                sub = self.night_submissions.get(pid)
                if sub and len(sub.get("targets", [])) == 2:
                    self.pending_ft_picks[pid] = list(sub["targets"])

        if self.night == 1:
            self._resolve_night_one_info()
            self._enter_night_results()
            return

        # ---- Night 2+ Protection, Exorcist, Pit-Hag, Gambler, Demon Kills, Assassin, Godfather, Gossip, Moonchild, Professor ----

        # Monk (TB)
        for pid in list(self.alive):
            if self.roles[pid] == "Monk" and self.ability_works(pid):
                sub = self.night_submissions.get(pid)
                if sub and sub.get("targets"):
                    target = sub["targets"][0]
                    if target != pid:
                        self.monk_protected_id = target
                        self._note(f"Monk ({self.label(pid)}) protected {self.label(target)}.")

        # Innkeeper (BMR)
        for pid in list(self.alive):
            if self.roles[pid] == "Innkeeper":
                sub = self.night_submissions.get(pid)
                if sub and len(sub.get("targets", [])) == 2:
                    t1, t2 = sub["targets"]
                    self._check_goon_trigger(pid, [t1, t2])
                    if self.ability_works(pid):
                        self.innkeeper_protected = [t1, t2]
                        self.innkeeper_drunk_id = self.rng.choice([t1, t2])
                        self._note(f"Innkeeper protected {self.label(t1)} & {self.label(t2)}; {self.label(self.innkeeper_drunk_id)} is drunk.")

        # Exorcist (BMR)
        for pid in list(self.alive):
            if self.roles[pid] == "Exorcist":
                sub = self.night_submissions.get(pid)
                if sub and sub.get("targets"):
                    target = sub["targets"][0]
                    self.exorcist_last_target = target
                    self._check_goon_trigger(pid, [target])
                    if self.ability_works(pid) and is_demon_role(self.roles[target]):
                        self.exorcised_demon_id = target
                        self._note(f"Exorcist ({self.label(pid)}) exorcised Demon ({self.label(target)})!")
                        self._add_briefing(target, f"**Exorcist:** **{self.label(pid)}** is the Exorcist! You do not kill tonight.")

        # Pit-Hag (S&V)
        for pid in list(self._required_night_submitters()):
            if self.roles[pid] == "Pit-Hag" and self.ability_works(pid):
                sub = self.night_submissions.get(pid)
                if sub and not sub.get("skip") and sub.get("targets") and sub.get("role"):
                    t = sub["targets"][0]
                    new_r = sub["role"]
                    if new_r not in self.roles.values():
                        old_r = self.roles[t]
                        self.roles[t] = new_r
                        self._refresh_no_dashii_poison()
                        self._note(f"Pit-Hag ({self.label(pid)}) turned {self.label(t)} from {old_r} into {new_r}.")
                        self._add_briefing(t, f"**Pit-Hag:** Your character has changed to **{new_r}** ({botc_role_category(new_r)})!")
                        # If a new Demon was created, arbitrary death: kill old Demon if another exists
                        if is_demon_role(new_r):
                            old_demons = [p for p in self.alive if p != t and is_demon_role(self.roles[p])]
                            if old_demons:
                                self._try_kill_at_night(old_demons[0], by_demon=False, cause="Pit-Hag")

        # Gambler (BMR)
        for pid in list(self.alive):
            if self.roles[pid] == "Gambler":
                sub = self.night_submissions.get(pid)
                if sub and sub.get("targets") and sub.get("role"):
                    t = sub["targets"][0]
                    guess = sub["role"]
                    self._check_goon_trigger(pid, [t])
                    if self.ability_works(pid) and self.roles[t] != guess:
                        self._note(f"Gambler ({self.label(pid)}) guessed {guess} for {self.label(t)} (actually {self.roles[t]}) → Gambler dies!")
                        self._try_kill_at_night(pid, by_demon=False, cause="Gambler")

        # Demon Kills (Imp, Zombuul, Shabaloth, Po, Fang Gu, Vigormortis, No Dashii, Vortox)
        demon_ids = [p for p in list(self.alive) if is_demon_role(self.roles[p])]
        for d_id in demon_ids:
            d_role = self.roles[d_id]
            if d_role == "Pukka":
                continue  # Already handled above!
            if d_id == self.exorcised_demon_id:
                self._note(f"Demon ({self.label(d_id)}) was exorcised — no kill tonight.")
                continue
            sub = self.night_submissions.get(d_id)
            if not sub:
                continue

            if d_role == "Po":
                if sub.get("skip") or not sub.get("targets"):
                    if self.ability_works(d_id):
                        self.po_charged = True
                        self._note(f"Po ({self.label(d_id)}) charged for 3 kills next night.")
                        self._add_briefing(d_id, "**Po:** You charged! Tomorrow night you may choose **3 players** to kill.")
                    continue
                self.po_charged = False

            targets = list(sub.get("targets") or [])
            if not targets:
                continue
            self._check_goon_trigger(d_id, targets)
            if not self.ability_works(d_id):
                self._note(f"{d_role} ({self.label(d_id)}) was drunk/poisoned — kill failed.")
                continue

            if d_role == "Imp":
                self._resolve_imp_attack(d_id, targets[0])
            elif d_role == "Shabaloth":
                # Chance to regurgitate a dead player chosen last night
                dead_prev = [p for p in self.shabaloth_last_targets if p not in self.alive]
                if dead_prev and self.rng.random() < 0.35:
                    rev = self.rng.choice(dead_prev)
                    self._revive_at_night(rev, "Shabaloth regurgitation")
                self.shabaloth_last_targets = list(targets)
                for t in targets:
                    self._try_kill_at_night(t, by_demon=True, cause="Shabaloth")
            elif d_role == "Fang Gu":
                t = targets[0]
                if t in self.alive and self.roles[t] in ALL_OUTSIDERS and not self.fang_gu_jumped:
                    self.fang_gu_jumped = True
                    old_role = self.roles[t]
                    self.roles[t] = "Fang Gu"
                    self.alignments[t] = "Evil"
                    self._note(f"Fang Gu jump! {self.label(t)} ({old_role}) became the new Evil Fang Gu; {self.label(d_id)} died.")
                    self._add_briefing(t, f"**Fang Gu:** You were jumped by the Fang Gu! You are now the **Evil Fang Gu** (previously {old_role})!")
                    self._kill_at_night(d_id, allow_sw_takeover=False, by_demon=True)
                else:
                    self._try_kill_at_night(t, by_demon=True, cause="Fang Gu")
            elif d_role == "Vigormortis":
                t = targets[0]
                killed = self._try_kill_at_night(t, by_demon=True, cause="Vigormortis")
                if killed and is_minion_role(self.roles[t]):
                    if t not in self.vigormortis_minions:
                        self.vigormortis_minions.append(t)
                    l_nb, r_nb = self.alive_neighbours(t)
                    tf_nbs = [nb for nb in (l_nb, r_nb) if self.roles[nb] in ALL_TOWNSFOLK and nb not in self.vigormortis_poisoned]
                    if tf_nbs:
                        vp = self.rng.choice(tf_nbs)
                        self.vigormortis_poisoned.append(vp)
                        self._note(f"Vigormortis kept {self.label(t)}'s ability & poisoned {self.label(vp)}.")
            else:
                # Zombuul, Po, No Dashii, Vortox
                for t in targets:
                    self._try_kill_at_night(t, by_demon=True, cause=d_role)

        # Assassin (BMR) — pierces all protection!
        for pid in list(self._required_night_submitters()):
            if self.roles[pid] == "Assassin" and not self.assassin_used:
                sub = self.night_submissions.get(pid)
                if sub and not sub.get("skip") and sub.get("targets"):
                    self.assassin_used = True
                    t = sub["targets"][0]
                    if self.ability_works(pid):
                        self._note(f"Assassin ({self.label(pid)}) assassinated {self.label(t)}.")
                        self._try_kill_at_night(t, by_demon=False, pierce_all=True, cause="Assassin")

        # Godfather extra kill if Outsider died today (BMR)
        if self.outsider_died_today:
            for pid in list(self._required_night_submitters()):
                if self.roles[pid] == "Godfather" and self.ability_works(pid):
                    sub = self.night_submissions.get(pid)
                    if sub and sub.get("targets"):
                        self._try_kill_at_night(sub["targets"][0], by_demon=False, cause="Godfather")

        # Gossip true statement extra kill (BMR)
        if self.gossip_true_today:
            self.gossip_true_today = False
            candidates = [p for p in self.alive if not is_demon_role(self.roles[p])]
            if candidates:
                victim = self.rng.choice(candidates)
                self._note(f"True Gossip statement killed {self.label(victim)} tonight.")
                self._try_kill_at_night(victim, by_demon=False, cause="Gossip")

        # Moonchild kill (BMR)
        if self.moonchild_target_id:
            mt = self.moonchild_target_id
            self.moonchild_target_id = None
            if mt in self.alive and not self.is_player_evil(mt):
                self._note(f"Moonchild curse killed Good player {self.label(mt)}.")
                self._try_kill_at_night(mt, by_demon=False, cause="Moonchild")

        # Tinker random death (BMR)
        for pid in list(self.alive):
            if self.roles[pid] == "Tinker" and self.ability_works(pid) and self.rng.random() < 0.2:
                self._note(f"Tinker ({self.label(pid)}) randomly died tonight.")
                self._try_kill_at_night(pid, by_demon=False, cause="Tinker")

        # Professor resurrection (BMR)
        for pid in list(self.alive):
            if self.roles[pid] == "Professor" and not self.professor_used:
                sub = self.night_submissions.get(pid)
                if sub and not sub.get("skip") and sub.get("targets"):
                    self.professor_used = True
                    t = sub["targets"][0]
                    if self.ability_works(pid) and t not in self.alive and self.roles[t] in ALL_TOWNSFOLK:
                        self._revive_at_night(t, "Professor")

        # Check win conditions before waking Ravenkeeper
        if self._check_win_conditions():
            return

        # Ravenkeeper (TB)
        rk_victim = next(
            (p for p in self.pending_night_deaths if self.shown_role(p) == "Ravenkeeper"),
            None,
        )
        if rk_victim is not None:
            self.ravenkeeper_id = rk_victim
            self.phase = "night_ravenkeeper"
            self._add_private(
                rk_victim,
                "You died in the night! As the **Ravenkeeper**, choose 1 player to learn their character.",
                kind="prompt",
            )
            return

        self._resolve_night_stage_two()

    def _revive_at_night(self, pid: str, cause: str) -> None:
        if pid not in self.alive:
            self.alive.append(pid)
            self.alive.sort(key=lambda p: self.players.index(p))
            if pid in self.dead_vote_used:
                self.dead_vote_used.remove(pid)
            self.pending_night_revivals.append(pid)
            self._note(f"{self.label(pid)} was resurrected ({cause}).")

    def _resolve_imp_attack(self, imp_id: str, target: str) -> None:
        if target not in self.alive:
            self._note(f"Imp targeted already-dead {self.label(target)} (sink kill).")
            return
        if target == self.monk_protected_id:
            self._note(f"Imp attacked {self.label(target)}, but Monk protection saved them.")
            return

        if target == imp_id:
            self._kill_at_night(imp_id, allow_sw_takeover=False, by_demon=True)
            self._note(f"Imp ({self.label(imp_id)}) killed themselves (star-pass).")
            alive_minions = [p for p in self.alive if is_minion_role(self.roles[p])]
            if alive_minions:
                sw = next((p for p in alive_minions if self.roles[p] == "Scarlet Woman" and self.is_healthy(p)), None)
                healthy_minions = [p for p in alive_minions if self.is_healthy(p)]
                new_imp = sw or (self.rng.choice(healthy_minions) if healthy_minions else self.rng.choice(alive_minions))
                old_role = self.roles[new_imp]
                self.roles[new_imp] = "Imp"
                self._note(f"Star-pass: {self.label(new_imp)} ({old_role}) became the new Imp.")
                self._add_briefing(
                    new_imp,
                    f"The Imp star-passed to you! You are now the **Imp** (previously {old_role}).",
                )
            return

        if self.roles[target] == "Soldier" and self.ability_works(target):
            self._note(f"Imp attacked Soldier ({self.label(target)}), who is safe from the Demon.")
            return

        if self.roles[target] == "Mayor" and self.ability_works(target):
            bounce_pool = [
                p for p in self.alive
                if p != target
                and p != imp_id
                and p != self.monk_protected_id
                and not (self.roles[p] == "Soldier" and self.ability_works(p))
            ]
            good_bounce = [p for p in bounce_pool if not self.is_player_evil(p)]
            if len(self.alive) > 4 and good_bounce:
                bounce_pool = good_bounce
            if bounce_pool:
                victim = self.rng.choice(bounce_pool)
                self._note(f"Mayor bounce! Imp targeted {self.label(target)}, bounced to {self.label(victim)}.")
                self._kill_at_night(victim, by_demon=True)
                return

        self._kill_at_night(target, by_demon=True)

    def _resolve_ravenkeeper_choice(self, rk_id: str, target: str) -> None:
        if self.is_healthy(rk_id):
            seen = self._character_seen_by_ability(target, allow_dead_misreg=True)
        else:
            seen = self._plausible_fake_role({self.roles[target]})
            self._note(f"Broken Ravenkeeper ({self.label(rk_id)}) shown fake role {seen} for {self.label(target)}.")
        self._add_briefing(rk_id, f"**Ravenkeeper:** {self.label(target)} is the **{seen}**.")
        self.ravenkeeper_id = None
        self._resolve_night_stage_two()

    def _resolve_night_one_info(self) -> None:
        # Include Evil team info in Night 1 Report briefings (already logged to private_logs at setup)
        for pid in self.players:
            evil_info = self._evil_team_info(pid)
            if evil_info is not None:
                self.night_briefings[pid].append(evil_info["message"])
            elif self.roles[pid] == "Lunatic" and self._show_evil_info():
                fake_m = ", ".join(self.label(m) for m in self.lunatic_fake_minions) or "none"
                fake_b = ", ".join(self.lunatic_fake_bluffs)
                self.night_briefings[pid].append(
                    f"**Demon Info:** Your Minion(s): **{fake_m}**. Not-in-play bluffs: **{fake_b}**."
                )

        # First night info roles across all 3 scripts
        for pid in self.players:
            eff = self.effective_shown_role(pid)
            healthy = self._info_is_true(pid)
            # TB
            if eff == "Washerwoman":
                self._give_pair_info(pid, "Townsfolk", healthy)
            elif eff == "Librarian":
                self._give_pair_info(pid, "Outsider", healthy)
            elif eff == "Investigator":
                self._give_pair_info(pid, "Minion", healthy)
            elif eff == "Chef":
                self._give_chef_info(pid, healthy)
            elif eff == "Empath":
                self._give_empath_info(pid, healthy)
            elif eff == "Fortune Teller":
                self._give_ft_info(pid, healthy)
            elif eff == "Spy":
                self._give_spy_info(pid, self.ability_works(pid))
            # BMR
            elif eff == "Grandmother":
                self._give_grandmother_info(pid, healthy)
            elif eff == "Godfather":
                self._give_godfather_info(pid, self.ability_works(pid))
            elif eff == "Chambermaid":
                self._give_chambermaid_info(pid, healthy)
            # S&V
            elif eff == "Clockmaker":
                self._give_clockmaker_info(pid, healthy)
            elif eff == "Dreamer":
                self._give_dreamer_info(pid, healthy)
            elif eff == "Seamstress":
                self._give_seamstress_info(pid, healthy)
            elif eff == "Mathematician":
                self._give_mathematician_info(pid, healthy)

    def _resolve_night_stage_two(self) -> None:
        """Compute Night 2+ info roles (after deaths) and check win conditions."""
        for pid in list(self.alive):
            eff = self.effective_shown_role(pid)
            healthy = self._info_is_true(pid)
            # TB
            if eff == "Empath":
                self._give_empath_info(pid, healthy)
            elif eff == "Fortune Teller":
                self._give_ft_info(pid, healthy)
            elif eff == "Undertaker":
                self._give_undertaker_info(pid, healthy)
            elif eff == "Spy":
                self._give_spy_info(pid, self.ability_works(pid))
            # BMR
            elif eff == "Chambermaid":
                self._give_chambermaid_info(pid, healthy)
            # S&V
            elif eff == "Dreamer":
                self._give_dreamer_info(pid, healthy)
            elif eff == "Seamstress":
                self._give_seamstress_info(pid, healthy)
            elif eff == "Flowergirl":
                self._give_flowergirl_info(pid, healthy)
            elif eff == "Town Crier":
                self._give_town_crier_info(pid, healthy)
            elif eff == "Oracle":
                self._give_oracle_info(pid, healthy)
            elif eff == "Juggler" and pid in self.juggler_guesses:
                self._give_juggler_info(pid, healthy)
            elif eff == "Mathematician":
                self._give_mathematician_info(pid, healthy)

        if self._check_win_conditions():
            return

        self._enter_night_results()

    def _enter_night_results(self) -> None:
        self.phase = "night_results"
        self.night_ready = []
        for pid in self.players:
            if not self.night_briefings[pid]:
                if self.is_visibly_alive(pid):
                    self.night_briefings[pid].append("You have no new information tonight.")
                else:
                    self.night_briefings[pid].append("You are dead. Waiting for dawn.")

    # ------------------------------------------------------------------
    # Specific info role generators (TB + BMR + S&V)
    # ------------------------------------------------------------------

    def _give_pair_info(self, pid: str, target_category: str, healthy: bool) -> None:
        others = [p for p in self.players if p != pid]
        s = get_script(self.script)
        pool_map = {
            "Townsfolk": s["townsfolk"],
            "Outsider": s["outsiders"],
            "Minion": s["minions"],
        }
        category_pool = pool_map[target_category]

        if healthy:
            true_targets: list[tuple[str, str]] = []
            for p in others:
                r = self.roles[p]
                if r in category_pool:
                    true_targets.append((p, r))
                elif target_category in ("Townsfolk", "Outsider") and r == "Spy" and self.ability_works(p):
                    if self.rng.random() < self.misregister_prob * 0.5:
                        fake_r = self._plausible_fake_role(set(self.roles.values()), category_pool)
                        true_targets.append((p, fake_r))
                elif target_category == "Minion" and r == "Recluse" and self.ability_works(p):
                    if self.rng.random() < self.misregister_prob * 0.5:
                        fake_r = self.rng.choice(s["minions"])
                        true_targets.append((p, fake_r))

            if not true_targets:
                self._add_briefing(pid, f"**{self.shown_role(pid)}:** There are **0 {target_category}s** in play.")
                return

            true_p, shown_r = self.rng.choice(true_targets)
            decoy_pool = [p for p in others if p != true_p]
            if target_category == "Minion":
                if self.is_player_evil(true_p):
                    opposite = [p for p in decoy_pool if not self.is_player_evil(p)]
                else:
                    opposite = [p for p in decoy_pool if self.is_player_evil(p)]
                if opposite:
                    decoy_pool = opposite
            decoy_p = self.rng.choice(decoy_pool)
            pair = [true_p, decoy_p]
            self.rng.shuffle(pair)
            self._add_briefing(
                pid,
                f"**{self.shown_role(pid)}:** One of **{self.label(pair[0])}** or **{self.label(pair[1])}** is the **{shown_r}**.",
            )
            return

        if target_category == "Outsider":
            has_outsider = any(self.roles[p] in category_pool for p in others)
            if has_outsider and self.rng.random() < 0.35:
                self._note(f"Broken Librarian ({self.label(pid)}) told 0 Outsiders.")
                self._add_briefing(pid, "**Librarian:** There are **0 Outsiders** in play.")
                return

        non_matching = [p for p in others if self.roles[p] not in category_pool]
        pair = self.rng.sample(non_matching, 2) if len(non_matching) >= 2 else self.rng.sample(others, 2)
        exclude = {self.roles[pair[0]], self.roles[pair[1]]}
        fake_role = self._plausible_fake_role(exclude, category_pool)
        self._note(
            f"Broken {self.shown_role(pid)} ({self.label(pid)}) shown false pair "
            f"{self.label(pair[0])}/{self.label(pair[1])} as {fake_role}."
        )
        self._add_briefing(
            pid,
            f"**{self.shown_role(pid)}:** One of **{self.label(pair[0])}** or **{self.label(pair[1])}** is the **{fake_role}**.",
        )

    def _give_chef_info(self, pid: str, healthy: bool) -> None:
        evil_flags = [self._registers_as_evil(p) for p in self.players]
        n = len(self.players)
        pairs = sum(1 for i in range(n) if evil_flags[i] and evil_flags[(i + 1) % n])
        if not healthy:
            fake = 1 if pairs == 0 else self.rng.choice([pairs - 1, pairs + 1])
            self._note(f"Broken Chef ({self.label(pid)}) shown {fake} instead of {pairs}.")
            pairs = fake
        noun = "pair" if pairs == 1 else "pairs"
        self._add_briefing(pid, f"**Chef:** There {'is' if pairs == 1 else 'are'} **{pairs}** adjacent {noun} of evil players.")

    def _give_empath_info(self, pid: str, healthy: bool) -> None:
        left, right = self.alive_neighbours(pid)
        count = int(self._registers_as_evil(left)) + int(self._registers_as_evil(right))
        if not healthy:
            wrong_options = [c for c in (0, 1, 2) if c != count]
            fake = self.rng.choice(wrong_options)
            self._note(f"Broken Empath ({self.label(pid)}) shown {fake} instead of {count}.")
            count = fake
        self._add_briefing(
            pid,
            f"**Empath:** Between your alive neighbours ({self.label(left)} & {self.label(right)}), **{count}** {'is' if count == 1 else 'are'} evil.",
        )

    def _give_ft_info(self, pid: str, healthy: bool) -> None:
        picks = self.pending_ft_picks.get(pid)
        if not picks or len(picks) != 2:
            return
        a, b = picks
        real_yes = any(t == self.red_herring_id or self._registers_as_demon(t) for t in (a, b))
        result = real_yes
        if not healthy:
            if self.rng.random() < 0.8:
                result = not real_yes
            self._note(
                f"Broken Fortune Teller ({self.label(pid)}) checked {self.label(a)} & {self.label(b)}: "
                f"shown {'YES' if result else 'NO'} (true was {'YES' if real_yes else 'NO'})."
            )
        verdict = "YES — one of them registers as a Demon" if result else "NO — neither registers as a Demon"
        self._add_briefing(pid, f"**Fortune Teller ({self.label(a)} & {self.label(b)}):** **{verdict}**.")

    def _give_undertaker_info(self, pid: str, healthy: bool) -> None:
        executed = self.executed_and_died_today
        if executed is None:
            self._add_briefing(pid, "**Undertaker:** Nobody died by execution yesterday.")
            return
        if healthy:
            seen = self._character_seen_by_ability(executed, allow_dead_misreg=True)
        else:
            seen = self._plausible_fake_role({self.roles[executed]})
            self._note(f"Broken Undertaker ({self.label(pid)}) shown {seen} for executed {self.label(executed)}.")
        self._add_briefing(pid, f"**Undertaker:** {self.label(executed)} (executed yesterday) was the **{seen}**.")

    def _give_spy_info(self, pid: str, healthy: bool) -> None:
        snapshot = self._grimoire_snapshot(perturb=not healthy)
        lines = [
            f"#{r['seat']} {r['name']}: {r['role']}"
            + (f" ({', '.join(r['notes'])})" if r["notes"] else "")
            + (" [dead]" if not r["alive"] else "")
            for r in snapshot
        ]
        self._add_briefing(pid, "**Spy Grimoire:**\n" + "\n".join(lines))

    # ---- BMR Info Generators ----

    def _give_grandmother_info(self, pid: str, healthy: bool) -> None:
        if healthy and self.grandchild_id:
            gc = self.grandchild_id
            self._add_briefing(
                pid,
                f"**Grandmother:** Your Grandchild is **{self.label(gc)}**, the **{self.roles[gc]}**.",
            )
            return
        others = [p for p in self.players if p != pid]
        fake_p = self.rng.choice(others)
        s = get_script(self.script)
        fake_r = self._plausible_fake_role({self.roles[fake_p]}, s["townsfolk"] + s["outsiders"])
        self._note(f"Broken Grandmother ({self.label(pid)}) shown {self.label(fake_p)} as {fake_r}.")
        self._add_briefing(pid, f"**Grandmother:** Your Grandchild is **{self.label(fake_p)}**, the **{fake_r}**.")

    def _give_godfather_info(self, pid: str, healthy: bool) -> None:
        s = get_script(self.script)
        outs = [self.roles[p] for p in self.players if self.roles[p] in s["outsiders"]]
        if not healthy:
            outs = self.rng.sample(s["outsiders"], min(1, len(s["outsiders"])))
        msg = ", ".join(outs) if outs else "none (0 Outsiders)"
        self._add_briefing(pid, f"**Godfather:** Outsiders in play: **{msg}**.")

    def _give_chambermaid_info(self, pid: str, healthy: bool) -> None:
        sub = self.night_submissions.get(pid)
        if not sub or len(sub.get("targets", [])) != 2:
            return
        a, b = sub["targets"]
        real = int(a in self.woke_tonight) + int(b in self.woke_tonight)
        shown_n = real
        if not healthy:
            shown_n = self.rng.choice([c for c in (0, 1, 2) if c != real])
            self._note(f"Broken Chambermaid ({self.label(pid)}) shown {shown_n} instead of {real}.")
        self._add_briefing(
            pid,
            f"**Chambermaid ({self.label(a)} & {self.label(b)}):** **{shown_n}** of them woke tonight due to their ability.",
        )

    # ---- S&V Info Generators ----

    def _give_clockmaker_info(self, pid: str, healthy: bool) -> None:
        n = len(self.players)
        demons = [i for i, p in enumerate(self.players) if is_demon_role(self.roles[p])]
        minions = [i for i, p in enumerate(self.players) if is_minion_role(self.roles[p])]
        dist = 1
        if demons and minions:
            dist = min(min((d - m) % n, (m - d) % n) for d in demons for m in minions)
        shown_d = dist
        if not healthy:
            max_d = max(2, n // 2)
            alts = [d for d in range(1, max_d + 1) if d != dist]
            shown_d = self.rng.choice(alts) if alts else dist + 1
            self._note(f"Broken/Vortox Clockmaker ({self.label(pid)}) shown {shown_d} instead of {dist}.")
        step_word = "step" if shown_d == 1 else "steps"
        self._add_briefing(pid, f"**Clockmaker:** There {'is' if shown_d == 1 else 'are'} **{shown_d}** {step_word} from the Demon to its nearest Minion.")

    def _give_dreamer_info(self, pid: str, healthy: bool) -> None:
        sub = self.night_submissions.get(pid)
        if not sub or not sub.get("targets"):
            return
        t = sub["targets"][0]
        s = get_script(self.script)
        good_pool = list(s["townsfolk"] + s["outsiders"])
        evil_pool = list(s["minions"] + s["demons"])
        real_r = self.roles[t]

        if healthy:
            if real_r in good_pool:
                good_r, evil_r = real_r, self.rng.choice(evil_pool)
            else:
                good_r, evil_r = self._plausible_fake_role({real_r}, good_pool), real_r
        else:
            good_r = self._plausible_fake_role({real_r}, good_pool)
            evil_r = self._plausible_fake_role({real_r}, evil_pool)
            self._note(f"Broken/Vortox Dreamer ({self.label(pid)}) shown false pair {good_r}/{evil_r} for {self.label(t)}.")

        self._add_briefing(pid, f"**Dreamer ({self.label(t)}):** They are either the **{good_r}** or the **{evil_r}**.")

    def _give_seamstress_info(self, pid: str, healthy: bool) -> None:
        sub = self.night_submissions.get(pid)
        if not sub or sub.get("skip") or len(sub.get("targets", [])) != 2 or self.seamstress_used:
            return
        self.seamstress_used = True
        a, b = sub["targets"]
        same = self.is_player_evil(a) == self.is_player_evil(b)
        shown_same = same if healthy else (not same)
        if not healthy:
            self._note(f"Broken/Vortox Seamstress ({self.label(pid)}) shown {'SAME' if shown_same else 'DIFFERENT'} (true: {'SAME' if same else 'DIFFERENT'}).")
        verdict = "YES — they are the SAME alignment" if shown_same else "NO — they are DIFFERENT alignments"
        self._add_briefing(pid, f"**Seamstress ({self.label(a)} & {self.label(b)}):** **{verdict}**.")

    def _give_flowergirl_info(self, pid: str, healthy: bool) -> None:
        real = self.demon_voted_today
        shown_v = real if healthy else (not real)
        verdict = "YES — a Demon voted today" if shown_v else "NO — no Demon voted today"
        self._add_briefing(pid, f"**Flowergirl:** **{verdict}**.")

    def _give_town_crier_info(self, pid: str, healthy: bool) -> None:
        real = self.minion_nominated_today
        shown_v = real if healthy else (not real)
        verdict = "YES — a Minion nominated today" if shown_v else "NO — no Minion nominated today"
        self._add_briefing(pid, f"**Town Crier:** **{verdict}**.")

    def _give_oracle_info(self, pid: str, healthy: bool) -> None:
        dead = [p for p in self.players if not self.is_visibly_alive(p)]
        real = sum(1 for p in dead if self.is_player_evil(p))
        shown_n = real
        if not healthy:
            alts = [c for c in range(0, max(2, len(dead) + 1)) if c != real]
            shown_n = self.rng.choice(alts) if alts else real + 1
        self._add_briefing(pid, f"**Oracle:** **{shown_n}** dead player{' is' if shown_n == 1 else 's are'} evil.")

    def _give_juggler_info(self, pid: str, healthy: bool) -> None:
        guesses = self.juggler_guesses.pop(pid, {})
        real = sum(1 for t, r in guesses.items() if t in self.roles and self.roles[t] == r)
        shown_n = real
        if not healthy:
            alts = [c for c in range(0, max(2, len(guesses) + 1)) if c != real]
            shown_n = self.rng.choice(alts) if alts else real + 1
        self._add_briefing(pid, f"**Juggler:** You got **{shown_n}** of your Day 1 guesses correct!")

    def _give_mathematician_info(self, pid: str, healthy: bool) -> None:
        real = self.abnormal_count_tonight
        shown_n = real
        if not healthy:
            alts = [c for c in range(0, max(3, real + 2)) if c != real]
            shown_n = self.rng.choice(alts) if alts else real + 1
        self._add_briefing(pid, f"**Mathematician:** **{shown_n}** player{'s ability' if shown_n == 1 else 's abilities'} worked abnormally tonight.")

    # ------------------------------------------------------------------
    # Dawn transition
    # ------------------------------------------------------------------

    def ready_for_dawn(self, pid: str, *, force: bool = False) -> None:
        if self.phase != "night_results":
            raise ValueError("Not currently in night results phase.")
        if not force:
            if pid not in self.players:
                raise ValueError("Unknown player.")
            if pid not in self.night_ready:
                self.night_ready.append(pid)
            required = set(self.visible_alive_players()) | set(self.pending_night_deaths)
            if not required.issubset(set(self.night_ready)):
                return
        self._start_day()

    def _start_day(self) -> None:
        self.day += 1
        self.phase = "day_discussion"
        self.executed_today = None
        self.executed_and_died_today = None
        self.nominators = []
        self.nominated = []
        self.vote_on = None
        self.vote_nominator = None
        self.vote_choices = {}
        self.block = None
        self.block_votes = 0
        self.end_day_ready = []
        self.outsider_died_today = False
        self.any_died_today = False
        self.gossip_used_today = []
        self.savant_used_today = False
        self.demon_voted_today = False
        self.minion_nominated_today = False

        if self.night == 1 and not self.pending_night_deaths:
            self._add_public(f"Dawn of Day {self.day}. Discuss and nominate when ready!", kind="phase")
        elif self.pending_night_deaths:
            names = ", ".join(self.label(p) for p in self.pending_night_deaths)
            self._add_public(
                f"Dawn of Day {self.day}. Last night, **{names}** died (role stays secret). "
                f"They keep 1 ghost vote for the rest of the game.",
                kind="death",
            )
        else:
            self._add_public(f"Dawn of Day {self.day}. **Nobody died last night!**", kind="phase")

        if self.pending_night_revivals:
            rnames = ", ".join(self.label(p) for p in self.pending_night_revivals)
            self._add_public(f"Miracle at Dawn! **{rnames}** returned to life!", kind="ability")

        if self.moonchild_pending_id:
            self._add_private(
                self.moonchild_pending_id,
                "**Moonchild:** You died! Publicly choose 1 alive player during Day discussion.",
                kind="prompt",
            )
        if self.klutz_pending_id:
            self._add_private(
                self.klutz_pending_id,
                "**Klutz:** You died! Publicly choose 1 alive player during Day discussion (if Evil, Evil wins!).",
                kind="prompt",
            )

        self.pending_night_deaths = []
        self.pending_night_revivals = []

    # ------------------------------------------------------------------
    # Day actions: Slayer, Gossip, Savant, Artist, Juggler, Moonchild, Klutz, Nominate, Vote, End Day
    # ------------------------------------------------------------------

    def claim_slayer(self, shooter_id: str, target_id: str) -> None:
        if self.phase != "day_discussion":
            raise ValueError("Slayer can only shoot during day discussion.")
        if shooter_id not in self.alive:
            raise ValueError("Only living players can claim Slayer.")
        if target_id not in self.players:
            raise ValueError("Invalid target.")
        if shooter_id in self.slayer_claims_used:
            raise ValueError("You already used your Slayer claim this game.")

        self.slayer_claims_used.append(shooter_id)
        self._add_public(
            f"**{self.label(shooter_id)}** publicly claims **Slayer** and shoots **{self.label(target_id)}**!",
            kind="ability",
        )

        hit = (
            self.roles[shooter_id] == "Slayer"
            and self.ability_works(shooter_id)
            and target_id in self.alive
            and self._registers_as_demon(target_id, for_slayer=True)
        )
        if hit:
            alive_before = len(self.visible_alive_players())
            was_demon = is_demon_role(self.roles[target_id])
            was_poisoner = self.roles[target_id] == "Poisoner"
            self.alive.remove(target_id)
            self.any_died_today = True
            if was_poisoner:
                self.poisoned_id = None
            self._add_public(f"**{self.label(target_id)}** drops dead!", kind="death")
            if was_demon:
                self._check_scarlet_woman_takeover(alive_before)
            self._check_win_conditions()
        else:
            self._add_public("Nothing happens.", kind="info")

    def claim_gossip(self, pid: str, statement_type: str, target_id: str, role_guess: str | None = None) -> None:
        """Bad Moon Rising: any living player may publicly make a Gossip statement during Day."""
        if self.script != "bmr" or self.phase != "day_discussion":
            raise ValueError("Gossip statements are only available during Bad Moon Rising day discussion.")
        if not self.is_visibly_alive(pid):
            raise ValueError("Only living players can make a Gossip statement.")
        if pid in self.gossip_used_today:
            raise ValueError("You already made a Gossip statement today.")
        if target_id not in self.players:
            raise ValueError("Invalid target player.")

        if statement_type == "is_evil":
            stmt = f"{self.label(target_id)} is Evil"
            is_true = self.is_player_evil(target_id)
        elif statement_type == "is_good":
            stmt = f"{self.label(target_id)} is Good"
            is_true = not self.is_player_evil(target_id)
        elif statement_type == "is_role" and role_guess:
            stmt = f"{self.label(target_id)} is the {role_guess}"
            is_true = self.roles[target_id] == role_guess
        else:
            raise ValueError("Invalid Gossip statement.")

        self.gossip_used_today.append(pid)
        self._add_public(f"**{self.label(pid)}** gossips: *\"{stmt}!\"*", kind="ability")
        if self.roles[pid] == "Gossip" and self.ability_works(pid) and is_true:
            self.gossip_true_today = True
            self._note(f"Gossip ({self.label(pid)}) made a TRUE statement: '{stmt}'.")

    def use_moonchild(self, pid: str, target_id: str) -> None:
        if self.phase != "day_discussion" or pid != self.moonchild_pending_id:
            raise ValueError("No Moonchild choice is pending for you.")
        if target_id not in self.visible_alive_players():
            raise ValueError("Choose a living player.")
        self.moonchild_pending_id = None
        self.moonchild_target_id = target_id
        self._add_public(f"**{self.label(pid)}** publicly claims **Moonchild** and chooses **{self.label(target_id)}**!", kind="ability")

    def use_savant(self, pid: str) -> None:
        """Sects & Violets: Savant consults the Storyteller once per day for 1 true & 1 false statement."""
        if self.script != "snv" or self.phase != "day_discussion":
            raise ValueError("Savant consultation is only available during Sects & Violets day discussion.")
        if self.effective_role(pid) != "Savant" or pid not in self.alive:
            raise ValueError("Only the living Savant can consult the Storyteller.")
        if self.savant_used_today:
            raise ValueError("You already consulted the Storyteller today.")
        self.savant_used_today = True

        # Build pool of verifiable true/false statements from live game state
        facts: list[tuple[str, bool]] = []
        n = len(self.players)
        half = n // 2
        evil_first_half = any(self.is_player_evil(p) for p in self.players[:half])
        facts.append((f"At least one Evil player sits in Seats 1–{half}.", evil_first_half))
        demon_p = next((p for p in self.alive if is_demon_role(self.roles[p])), None)
        if demon_p:
            facts.append((f"The Demon sits in an even-numbered seat.", self.seat(demon_p) % 2 == 0))
            l_nb, r_nb = self.alive_neighbours(demon_p)
            facts.append(("The Demon sits next to at least one Evil player.", self.is_player_evil(l_nb) or self.is_player_evil(r_nb)))
        outs_count = sum(1 for p in self.players if self.roles[p] in ALL_OUTSIDERS)
        facts.append(("There are at least 2 Outsiders in play.", outs_count >= 2))
        facts.append(("There are 0 Outsiders in play.", outs_count == 0))
        facts.append(("An Evil Twin is in play.", any(self.roles[p] == "Evil Twin" for p in self.players)))
        facts.append(("A Vortox is in play.", any(self.roles[p] == "Vortox" for p in self.players)))

        trues = [s for s, val in facts if val]
        falses = [s for s, val in facts if not val]

        healthy = self._info_is_true(pid)
        if healthy and trues and falses:
            pair = [self.rng.choice(trues), self.rng.choice(falses)]
        elif len(falses) >= 2:
            pair = self.rng.sample(falses, 2)
        else:
            pair = [facts[0][0], facts[-1][0]]
        self.rng.shuffle(pair)
        self._add_private(
            pid,
            f"**Savant (Day {self.day}):**\n1) {pair[0]}\n2) {pair[1]}\n*(One is true and one is false.)*",
            kind="night",
        )

    def use_artist(self, pid: str, question_type: str, target_a: str | None = None, target_b: str | None = None, role_guess: str | None = None) -> None:
        """Sects & Violets: once per game during Day, Artist asks a structured yes/no question."""
        if self.script != "snv" or self.phase != "day_discussion":
            raise ValueError("Artist question is only available during Sects & Violets day discussion.")
        if self.effective_role(pid) != "Artist" or pid not in self.alive:
            raise ValueError("Only the living Artist can ask the Storyteller.")
        if self.artist_used:
            raise ValueError("You already used your Artist question this game.")

        n = len(self.players)
        half = n // 2
        if question_type == "target_evil" and target_a in self.players:
            q_text = f"Is {self.label(target_a)} Evil?"
            real = self.is_player_evil(target_a)
        elif question_type == "same_team" and target_a in self.players and target_b in self.players:
            q_text = f"Are {self.label(target_a)} and {self.label(target_b)} on the same team?"
            real = self.is_player_evil(target_a) == self.is_player_evil(target_b)
        elif question_type == "demon_first_half":
            q_text = f"Is the Demon in Seats 1–{half}?"
            real = any(is_demon_role(self.roles[p]) for p in self.players[:half])
        elif question_type == "role_in_play" and role_guess:
            q_text = f"Is the {role_guess} in play?"
            real = role_guess in self.roles.values()
        else:
            raise ValueError("Invalid Artist question.")

        self.artist_used = True
        healthy = self._info_is_true(pid)
        ans = real if healthy else (not real)
        self._add_private(pid, f"**Artist Q:** {q_text} → **{'YES' if ans else 'NO'}**.", kind="night")

    def use_juggler(self, pid: str, guesses: dict[str, str]) -> None:
        """Sects & Violets: on Day 1, any living player may publicly submit up to 5 player->role guesses."""
        if self.script != "snv" or self.phase != "day_discussion" or self.day != 1:
            raise ValueError("Juggler guesses can only be made on Day 1 of Sects & Violets.")
        if not self.is_visibly_alive(pid):
            raise ValueError("Only living players can juggle.")
        if pid in self.juggler_used:
            raise ValueError("You already made Juggler guesses.")
        valid_roles = set(script_all_roles(self.script))
        cleaned: dict[str, str] = {}
        for tid, r in list(guesses.items())[:5]:
            if tid in self.players and r in valid_roles:
                cleaned[tid] = r
        if not cleaned:
            raise ValueError("Submit at least 1 valid player→character guess.")
        self.juggler_used.append(pid)
        self.juggler_guesses[pid] = cleaned
        summary = ", ".join(f"{self.label(t)} = {r}" for t, r in cleaned.items())
        self._add_public(f"**{self.label(pid)}** publicly juggles: {summary}.", kind="ability")

    def use_klutz(self, pid: str, target_id: str) -> None:
        if self.phase != "day_discussion" or pid != self.klutz_pending_id:
            raise ValueError("No Klutz choice is pending for you.")
        if target_id not in self.visible_alive_players():
            raise ValueError("Choose a living player.")
        self.klutz_pending_id = None
        self._add_public(f"**{self.label(pid)}** publicly claims **Klutz** and chooses **{self.label(target_id)}**!", kind="ability")
        if self.is_healthy(pid) and self.is_player_evil(target_id):
            self._finish("Evil", f"The Klutz ({self.label(pid)}) chose Evil player {self.label(target_id)}!")

    def nominate(self, nominator_id: str, nominee_id: str) -> None:
        if self.phase != "day_discussion":
            raise ValueError("Nominations are only open during day discussion.")
        if not self.is_visibly_alive(nominator_id):
            raise ValueError("Only living players can nominate.")
        if nominator_id in self.nominators:
            raise ValueError("You have already nominated today.")
        if nominee_id not in self.players:
            raise ValueError("Invalid nominee.")
        if nominee_id in self.nominated:
            raise ValueError("That player has already been nominated today.")

        self.nominators.append(nominator_id)
        self.nominated.append(nominee_id)
        self.end_day_ready = []

        if is_minion_role(self.roles[nominator_id]):
            self.minion_nominated_today = True

        # Witch curse (S&V): cursed nominator dies immediately!
        if nominator_id == self.witch_cursed_id and len(self.visible_alive_players()) > 3:
            self.witch_cursed_id = None
            self._add_public(
                f"**{self.label(nominator_id)}** tried to nominate **{self.label(nominee_id)}** — "
                f"the **Witch's curse** strikes! **{self.label(nominator_id)}** dies immediately!",
                kind="death",
            )
            self._kill_during_day(nominator_id)
            if self.phase == "game_over":
                return

        # Virgin ability (TB)
        if self.roles[nominee_id] == "Virgin" and not self.virgin_used and nominee_id in self.alive:
            self.virgin_used = True
            if self.ability_works(nominee_id) and self._registers_as_townsfolk(nominator_id):
                self._add_public(
                    f"**{self.label(nominator_id)}** nominated **{self.label(nominee_id)}** — "
                    f"the **Virgin's** power triggers! **{self.label(nominator_id)}** is executed immediately!",
                    kind="death",
                )
                self._execute_player(nominator_id, skip_saint_check=False)
                if self.phase != "game_over":
                    self._start_night()
                return
            else:
                self._note(f"Virgin ({self.label(nominee_id)}) nominated for 1st time by {self.label(nominator_id)} — did not trigger.")

        self.phase = "day_vote"
        self.vote_on = nominee_id
        self.vote_nominator = nominator_id
        self.vote_choices = {}
        self._add_public(
            f"**{self.label(nominator_id)}** nominated **{self.label(nominee_id)}**! "
            f"Needs {max(self.votes_needed(), self.block_votes + 1)} vote(s) to go on the block.",
            kind="vote",
        )

    def _kill_during_day(self, pid: str) -> None:
        if pid not in self.alive:
            return
        alive_before = len(self.visible_alive_players())
        was_demon = is_demon_role(self.roles[pid])
        if self.roles[pid] in ALL_OUTSIDERS:
            self.outsider_died_today = True
        self.any_died_today = True
        self.alive.remove(pid)
        if self.roles[pid] == "Poisoner":
            self.poisoned_id = None
        if self.roles[pid] == "Moonchild" and self.is_healthy(pid):
            self.moonchild_pending_id = pid
        if self.roles[pid] == "Klutz" and self.is_healthy(pid):
            self.klutz_pending_id = pid
        if was_demon:
            self._check_scarlet_woman_takeover(alive_before)
        self._check_win_conditions()

    def cast_vote(self, pid: str, choice: str) -> None:
        if self.phase != "day_vote" or self.vote_on is None:
            raise ValueError("No vote is open right now.")
        if choice not in ("yes", "no"):
            raise ValueError("Vote must be 'yes' or 'no'.")
        if not self.can_vote(pid):
            raise ValueError("You are dead and have already spent your ghost vote.")

        if choice == "yes" and self.roles[pid] == "Butler" and pid in self.alive and self.butler_master_id:
            if self.vote_choices.get(self.butler_master_id) != "yes":
                raise ValueError(
                    f"As the Butler, you may only vote YES while your master ({self.label(self.butler_master_id)}) has their hand up."
                )

        self.vote_choices[pid] = choice

        if choice == "no" and pid == self.butler_master_id:
            for bp in self.alive:
                if self.roles[bp] == "Butler" and self.vote_choices.get(bp) == "yes":
                    self.vote_choices[bp] = "no"

    def close_vote(self) -> None:
        if self.phase != "day_vote" or self.vote_on is None:
            raise ValueError("No vote is open right now.")

        nominee = self.vote_on
        yes_voters = [p for p in self.players if self.vote_choices.get(p) == "yes"]
        votes = len(yes_voters)

        for p in yes_voters:
            if is_demon_role(self.roles[p]):
                self.demon_voted_today = True
            if not self.is_visibly_alive(p) and p not in self.dead_vote_used:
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

        voter_names = ", ".join(self.names[p] for p in yes_voters) or "nobody"
        self._add_public(
            f"Vote on **{self.label(nominee)}** closed: {votes} vote(s) ({voter_names}). {result}",
            kind="vote",
        )
        self.vote_on = None
        self.vote_nominator = None
        self.vote_choices = {}
        self.phase = "day_discussion"

    def toggle_end_day_ready(self, pid: str, *, force: bool = False) -> None:
        if self.phase != "day_discussion":
            raise ValueError("Can only end the day during day discussion.")
        if not force:
            if not self.is_visibly_alive(pid):
                raise ValueError("Only living players vote to end the day.")
            if pid in self.end_day_ready:
                self.end_day_ready.remove(pid)
                return
            self.end_day_ready.append(pid)
            if len(self.end_day_ready) < (len(self.visible_alive_players()) // 2 + 1):
                return
        self._end_day()

    def _end_day(self) -> None:
        target = self.block
        self.block = None
        self.block_votes = 0
        self.end_day_ready = []
        self.minstrel_drunk_today = False

        # Mastermind extra day resolution
        if self.mastermind_day:
            self.mastermind_day = False
            if target is None:
                self._finish("Good", "No execution occurred on Mastermind day — Good wins!")
            else:
                winner = "Good" if self.is_player_evil(target) else "Evil"
                self._finish(winner, f"Mastermind day execution of {self.label(target)} — {winner} wins!")
            return

        if target is None:
            self._add_public(f"Day {self.day} ends with **no execution**.", kind="phase")
            # Vortox win condition: no execution -> Evil wins!
            if self._vortox_active():
                self._finish("Evil", "No execution occurred while the Vortox is alive!")
                return
            # Mayor 3-alive win condition
            if len(self.visible_alive_players()) == 3:
                for p in self.alive:
                    if self.roles[p] == "Mayor" and self.ability_works(p):
                        self._finish("Good", f"3 players live, no execution occurred, and the Mayor ({self.label(p)}) is sober and healthy!")
                        return
            self._start_night()
            return

        self._execute_player(target)
        if self.phase != "game_over":
            self._start_night()

    def _execute_player(self, target: str, *, skip_saint_check: bool = False) -> None:
        self.executed_today = target
        if target not in self.alive:
            self._add_public(f"**{self.label(target)}** is executed, though they were already dead.", kind="info")
            return

        # BMR execution protections (Devil's Advocate, Sailor, Tea Lady, Fool, Pacifist)
        if target == self.da_protected_id:
            self._add_public(f"**{self.label(target)}** is executed, but miraculously survives!", kind="ability")
            self._note(f"Devil's Advocate saved {self.label(target)} from execution.")
            return
        if self._is_protected_from_death(target, by_demon=False):
            self._add_public(f"**{self.label(target)}** is executed, but does not die!", kind="ability")
            self._note(f"Protection (Sailor/Tea Lady) saved {self.label(target)} from execution.")
            return
        if self.roles[target] == "Fool" and not self.fool_used and self.ability_works(target):
            self.fool_used = True
            self._add_public(f"**{self.label(target)}** is executed, but does not die!", kind="ability")
            self._note(f"Fool ({self.label(target)}) survived their 1st execution.")
            return
        if not self.is_player_evil(target) and any(self.roles[p] == "Pacifist" and self.ability_works(p) for p in self.alive):
            if self.rng.random() < 0.5:
                self._add_public(f"**{self.label(target)}** is executed, but does not die!", kind="ability")
                self._note(f"Pacifist saved Good player {self.label(target)} from execution.")
                return

        # Zombuul 1st death by execution -> appears dead, stays secretly alive!
        if self.roles[target] == "Zombuul" and not self.zombuul_fake_dead and self.ability_works(target):
            self.zombuul_fake_dead = True
            self.any_died_today = True
            self.executed_and_died_today = target
            self._add_public(f"**{self.label(target)}** is executed (role stays secret). They keep 1 ghost vote.", kind="death")
            self._note(f"Zombuul ({self.label(target)}) faked their 1st death by execution.")
            return

        # Saint (TB)
        if not skip_saint_check and self.roles[target] == "Saint" and self.ability_works(target):
            self.alive.remove(target)
            self.executed_and_died_today = target
            self._add_public(f"**{self.label(target)}** is executed — they were the **Saint**!", kind="death")
            self._finish("Evil", f"The Saint ({self.label(target)}) was executed!")
            return

        # Evil Twin (S&V): executing the Good Twin -> Evil wins!
        if target == self.good_twin_id and any(self.roles[p] == "Evil Twin" and self.ability_works(p) for p in self.alive):
            self.alive.remove(target)
            self.executed_and_died_today = target
            self._add_public(f"**{self.label(target)}** is executed — they were the **Good Twin**!", kind="death")
            self._finish("Evil", f"The Good Twin ({self.label(target)}) was executed while the Evil Twin lived!")
            return

        alive_before = len(self.visible_alive_players())
        was_demon = is_demon_role(self.roles[target])
        was_minion = is_minion_role(self.roles[target])
        was_outsider = self.roles[target] in ALL_OUTSIDERS
        was_poisoner = self.roles[target] == "Poisoner"
        was_healthy = self.is_healthy(target)

        self.alive.remove(target)
        self.executed_and_died_today = target
        self.any_died_today = True
        if was_outsider:
            self.outsider_died_today = True
        if was_poisoner:
            self.poisoned_id = None
        if self.roles[target] == "No Dashii":
            self._refresh_no_dashii_poison()
        if self.roles[target] == "Sweetheart" and was_healthy and self.sweetheart_drunk_id is None:
            goods = [p for p in self.alive if not self.is_player_evil(p)]
            if goods:
                self.sweetheart_drunk_id = self.rng.choice(goods)
                self._note(f"Sweetheart executed → {self.label(self.sweetheart_drunk_id)} is permanently drunk.")
        if self.roles[target] == "Moonchild" and was_healthy:
            self.moonchild_pending_id = target
        if self.roles[target] == "Klutz" and was_healthy:
            self.klutz_pending_id = target

        self._add_public(
            f"**{self.label(target)}** is executed (role stays secret). They keep 1 ghost vote.",
            kind="death",
        )

        # Minstrel (BMR): if a Minion dies by execution, everyone else is drunk until dusk tomorrow!
        if was_minion and any(self.roles[p] == "Minstrel" and self.ability_works(p) for p in self.alive):
            self.minstrel_drunk_today = True
            self._note("Minstrel triggered! Everyone else is drunk until tomorrow dusk.")

        if was_demon:
            self._check_scarlet_woman_takeover(alive_before)
            # Mastermind (BMR): if Demon died by execution and Mastermind is alive & healthy -> 1 extra day!
            if not any(is_demon_role(self.roles[p]) for p in self.alive):
                if any(self.roles[p] == "Mastermind" and self.ability_works(p) for p in self.alive):
                    self.mastermind_day = True
                    self._note("Mastermind triggered! Playing 1 extra day before declaring Good victory.")
                    return

        self._check_win_conditions()

    # ------------------------------------------------------------------
    # Scarlet Woman & Win Condition Checks
    # ------------------------------------------------------------------

    def _check_scarlet_woman_takeover(self, alive_before_death: int) -> None:
        if alive_before_death < 5:
            return
        if any(is_demon_role(self.roles[p]) for p in self.alive):
            return
        for p in self.alive:
            if self.roles[p] == "Scarlet Woman" and self.ability_works(p):
                self.roles[p] = "Imp"
                self._note(f"Scarlet Woman ({self.label(p)}) became the Imp ({alive_before_death} players were alive).")
                self._add_private(
                    p,
                    "The Demon died with 5+ players alive! As the **Scarlet Woman**, you are now the **Imp**!",
                    kind="role",
                )
                return

    def _evil_twin_blocks_good_win(self) -> bool:
        if self.good_twin_id not in self.alive:
            return False
        return any(self.roles[p] == "Evil Twin" and self.ability_works(p) for p in self.alive)

    def _check_win_conditions(self) -> bool:
        if self.phase == "game_over":
            return True

        alive_demons = [p for p in self.alive if is_demon_role(self.roles[p])]
        if not alive_demons and not self.mastermind_day:
            if not self._evil_twin_blocks_good_win():
                self._finish("Good", "The Demon is dead!")
                return True

        if len(self.visible_alive_players()) <= 2:
            self._finish("Evil", "Only 2 players remain alive!")
            return True

        return False

    def _finish(self, winner: str, reason: str) -> None:
        self.winner = winner
        self.win_reason = reason
        self.phase = "game_over"
        self._add_public(f"**{winner} wins!** {reason}", kind="gameover")

    # ------------------------------------------------------------------
    # State Views (STRICT ZERO-SPOILER SEPARATION)
    # ------------------------------------------------------------------

    def public_state(self) -> dict[str, Any]:
        s = get_script(self.script)
        players_pub = []
        for pid in self.players:
            vis_alive = self.is_visibly_alive(pid)
            row: dict[str, Any] = {
                "id": pid,
                "seat": self.seat(pid),
                "name": self.names[pid],
                "alive": vis_alive,
                "has_ghost_vote": (not vis_alive) and pid not in self.dead_vote_used,
                "nominated_today": pid in self.nominated,
                "has_nominated_today": pid in self.nominators,
            }
            if self.phase == "game_over":
                row["role"] = self.roles[pid]
                row["initial_role"] = self.initial_roles[pid]
                row["team"] = self.alignments.get(pid, team_of_role(self.roles[pid]))
                row["category"] = botc_role_category(self.roles[pid])
                row["is_drunk"] = self.initial_roles[pid] == "Drunk"
                row["is_lunatic"] = self.initial_roles[pid] == "Lunatic"
                row["is_red_herring"] = pid == self.red_herring_id
            players_pub.append(row)

        vote_info = None
        if self.phase == "day_vote" and self.vote_on is not None:
            eligible = [p for p in self.players if self.can_vote(p)]
            yes_ids = [p for p in self.players if self.vote_choices.get(p) == "yes"]
            responded_ids = [p for p in eligible if p in self.vote_choices]
            vote_info = {
                "nominee_id": self.vote_on,
                "nominee_label": self.label(self.vote_on),
                "nominator_id": self.vote_nominator,
                "nominator_label": self.label(self.vote_nominator) if self.vote_nominator else "",
                "yes_ids": yes_ids,
                "yes_count": len(yes_ids),
                "needed": max(self.votes_needed(), self.block_votes + 1),
                "responded_count": len(responded_ids),
                "eligible_count": len(eligible),
            }

        progress = None
        if self.phase == "night_actions":
            req = self._required_night_submitters()
            progress = {"done": len(self.night_submissions), "total": len(req), "label": "Night actions"}
        elif self.phase == "night_ravenkeeper":
            progress = {"done": 0, "total": 1, "label": "Finalizing night"}
        elif self.phase == "night_results":
            req = set(self.visible_alive_players()) | set(self.pending_night_deaths)
            done = len([p for p in req if p in self.night_ready])
            progress = {"done": done, "total": len(req), "label": "Ready for Dawn"}
        elif self.phase == "day_discussion":
            needed = len(self.visible_alive_players()) // 2 + 1
            progress = {"done": len(self.end_day_ready), "total": needed, "label": "End Day votes"}

        state: dict[str, Any] = {
            "game_type": self.game_type,
            "script": self.script,
            "script_name": s["name"],
            "theme": self.script,
            "phase": self.phase,
            "night": self.night,
            "day": self.day,
            "alive_count": len(self.visible_alive_players()),
            "board": botc_board_counts(len(self.players), self.script),
            "votes_needed": self.votes_needed(),
            "block_id": self.block,
            "block_label": self.label(self.block) if self.block else None,
            "block_votes": self.block_votes,
            "vote": vote_info,
            "progress": progress,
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
                "storyteller_notes": self.storyteller_notes,
            }

        return state

    def player_state(self, pid: str) -> dict[str, Any]:
        if pid not in self.players:
            raise ValueError("Unknown player.")

        shown = self.shown_role(pid)
        action: dict[str, Any] | None = None

        if self.phase == "night_actions":
            if pid in self.night_submissions:
                action = {"type": "submitted", "title": f"Night {self.night}", "prompt": "Choice locked in. Waiting for other players..."}
            else:
                action = self._night_prompt_for(pid)
        elif self.phase == "night_ravenkeeper":
            if pid == self.ravenkeeper_id:
                action = {
                    "type": "pick_players",
                    "picks": 1,
                    "allowed": list(self.players),
                    "title": f"Night {self.night} — Ravenkeeper!",
                    "prompt": "You died tonight! Choose 1 player to learn their exact character.",
                }
            else:
                action = {"type": "wait", "title": f"Night {self.night}", "prompt": "Finalizing night events..."}
        elif self.phase == "night_results":
            action = {
                "type": "night_results",
                "title": f"Night {self.night} Report",
                "messages": list(self.night_briefings.get(pid, [])),
                "ready": pid in self.night_ready,
            }
        elif self.phase == "day_discussion":
            vis_alive = self.is_visibly_alive(pid)
            action = {
                "type": "day_discussion",
                "script": self.script,
                "can_nominate": vis_alive and pid not in self.nominators,
                "nominatable": [p for p in self.players if p not in self.nominated],
                "can_claim_slayer": self.script == "tb" and vis_alive and pid not in self.slayer_claims_used,
                "can_claim_gossip": self.script == "bmr" and vis_alive and pid not in self.gossip_used_today,
                "can_use_savant": self.script == "snv" and vis_alive and self.effective_role(pid) == "Savant" and not self.savant_used_today,
                "can_use_artist": self.script == "snv" and vis_alive and self.effective_role(pid) == "Artist" and not self.artist_used,
                "can_use_juggler": self.script == "snv" and vis_alive and self.day == 1 and pid not in self.juggler_used,
                "pending_moonchild": pid == self.moonchild_pending_id,
                "pending_klutz": pid == self.klutz_pending_id,
                "script_roles": script_all_roles(self.script) if self.script in ("bmr", "snv") else [],
                "end_day_ready": pid in self.end_day_ready,
                "is_alive": vis_alive,
            }
        elif self.phase == "day_vote":
            butler_blocked = (
                self.roles[pid] == "Butler"
                and pid in self.alive
                and self.butler_master_id is not None
                and self.vote_choices.get(self.butler_master_id) != "yes"
            )
            action = {
                "type": "day_vote",
                "can_vote": self.can_vote(pid),
                "is_ghost_vote": (not self.is_visibly_alive(pid)) and pid not in self.dead_vote_used,
                "my_choice": self.vote_choices.get(pid),
                "butler_blocked": butler_blocked,
                "butler_master_label": self.label(self.butler_master_id) if (self.roles[pid] == "Butler" and self.butler_master_id) else None,
            }

        extra_info: list[str] = []
        evil_info = self._evil_team_info(pid)
        if evil_info is not None:
            extra_info.extend(evil_info["extra_lines"])
        elif self.roles[pid] == "Lunatic" and self._show_evil_info():
            fake_m = ", ".join(self.label(m) for m in self.lunatic_fake_minions) or "none"
            extra_info.append(f"Your Minion(s): {fake_m}")
            extra_info.append(f"Bluffs: {', '.join(self.lunatic_fake_bluffs)}")

        if self.roles[pid] == "Evil Twin" and self.good_twin_id:
            extra_info.append(f"Good Twin: {self.label(self.good_twin_id)} ({self.roles[self.good_twin_id]})")
        if pid == self.good_twin_id:
            et = next((p for p in self.players if self.roles[p] == "Evil Twin"), None)
            if et:
                extra_info.append(f"Evil Twin: {self.label(et)} (don't get executed!)")
        if pid in self.philosopher_gained:
            extra_info.append(f"Gained ability: {self.philosopher_gained[pid]}")
        if self.cerenovus_mad and self.cerenovus_mad["pid"] == pid and self.phase in ("day_discussion", "day_vote"):
            extra_info.append(f"MAD: claim you are the {self.cerenovus_mad['role']} today!")

        vis_alive = self.is_visibly_alive(pid)
        shown_team = "Evil" if (self.roles[pid] == "Lunatic") else (
            self.alignments.get(pid, team_of_role(shown)) if self.roles[pid] != "Drunk" else "Good"
        )

        return {
            "me": {
                "id": pid,
                "seat": self.seat(pid),
                "name": self.names[pid],
                "alive": vis_alive,
                "shown_role": shown,
                "category": botc_role_category(shown),
                "team": shown_team,
                "ability": ALL_ROLE_DESCRIPTIONS.get(shown, ""),
                "extra_info": extra_info,
                "has_ghost_vote": (not vis_alive) and pid not in self.dead_vote_used,
            },
            "action": action,
            "private_log": self.private_logs.get(pid, []),
        }

    # ------------------------------------------------------------------
    # Host / Gamemaster Total Control Overrides
    # ------------------------------------------------------------------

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
            if pid == self.poisoned_id or pid == self.pukka_poisoned_id:
                flags.append("Poisoned")
            if pid in self.no_dashii_poisoned:
                flags.append("No Dashii Poison")
            if pid in self.vigormortis_poisoned:
                flags.append("Vigor Poison")
            if pid in (self.sailor_drunk_id, self.innkeeper_drunk_id, self.goon_drunk_id, self.sweetheart_drunk_id, self.philosopher_drunk_id):
                flags.append("Drunk")
            if pid == self.monk_protected_id or pid in self.innkeeper_protected:
                flags.append("Protected")
            if pid == self.da_protected_id:
                flags.append("DA Protected")
            if pid == self.red_herring_id:
                flags.append("Red Herring")
            if pid == self.butler_master_id:
                flags.append("Butler's Master")
            if pid == self.good_twin_id:
                flags.append("Good Twin")
            if pid == self.grandchild_id:
                flags.append("Grandchild")
            if pid == self.witch_cursed_id:
                flags.append("Witch Cursed")
            if self.cerenovus_mad and self.cerenovus_mad["pid"] == pid:
                flags.append(f"Mad: {self.cerenovus_mad['role']}")
            if role == "Zombuul" and self.zombuul_fake_dead:
                flags.append("Fake Dead")
            if self.initial_roles.get(pid) != role:
                flags.append(f"was {self.initial_roles[pid]}")

            pending = False
            if self.phase == "night_actions" and self._can_act_at_night(pid) and pid not in self.night_submissions:
                pending = True
            elif self.phase == "night_ravenkeeper" and pid == self.ravenkeeper_id:
                pending = True
            elif self.phase == "night_results" and pid in (set(self.visible_alive_players()) | set(self.pending_night_deaths)) and pid not in self.night_ready:
                pending = True
            elif self.phase == "day_vote" and self.can_vote(pid) and pid not in self.vote_choices:
                pending = True

            rows.append({
                "id": pid,
                "seat": self.seat(pid),
                "name": self.names[pid],
                "alive": self.is_visibly_alive(pid),
                "role": role,
                "shown_role": self.shown_role(pid),
                "team": self.alignments.get(pid, team_of_role(role)),
                "category": botc_role_category(role),
                "flags": flags,
                "pending": pending,
            })

        return {
            "script": self.script,
            "script_name": s["name"],
            "players": rows,
            "drunk_shown_as": self.drunk_shown_as,
            "lunatic_shown_as": self.lunatic_shown_as,
            "bluffs": list(self.bluffs),
            "red_herring_label": self.label(self.red_herring_id) if self.red_herring_id else None,
            "good_twin_label": self.label(self.good_twin_id) if self.good_twin_id else None,
            "poisoned_label": self.label(self.poisoned_id) if self.poisoned_id else None,
            "storyteller_notes": list(self.storyteller_notes[-30:]),
        }

    def gm_force_resolve_night(self) -> None:
        if self.phase == "night_ravenkeeper":
            self.ravenkeeper_id = None
            self._resolve_night_stage_two()
            return
        if self.phase != "night_actions":
            raise ValueError("Not currently in night actions phase.")
        for pid in self._required_night_submitters():
            if pid not in self.night_submissions:
                self.night_submissions[pid] = {"type": "skipped_by_host", "targets": [], "role": None, "skip": True}
        self._resolve_night_stage_one()

    def gm_kill(self, pid: str) -> None:
        if pid not in self.alive:
            raise ValueError("Player is not alive.")
        alive_before = len(self.visible_alive_players())
        was_demon = is_demon_role(self.roles[pid])
        was_poisoner = self.roles[pid] == "Poisoner"
        self.alive.remove(pid)
        if was_poisoner:
            self.poisoned_id = None
        if self.roles[pid] == "No Dashii":
            self._refresh_no_dashii_poison()
        self._add_public(f"**{self.label(pid)}** has died (GM). They keep 1 ghost vote.", kind="death")
        if was_demon:
            self._check_scarlet_woman_takeover(alive_before)
        self._check_win_conditions()

    def gm_revive(self, pid: str) -> None:
        if pid not in self.players:
            raise ValueError("Unknown player.")
        if pid in self.alive and not (self.roles[pid] == "Zombuul" and self.zombuul_fake_dead):
            raise ValueError("Player is already alive.")
        if pid not in self.alive:
            self.alive.append(pid)
            self.alive.sort(key=lambda p: self.players.index(p))
        if self.roles[pid] == "Zombuul":
            self.zombuul_fake_dead = False
        if pid in self.dead_vote_used:
            self.dead_vote_used.remove(pid)
        self._add_public(f"**{self.label(pid)}** has been revived by the Game Master!", kind="ability")

    def gm_announce(self, text: str) -> None:
        clean = text.strip()[:400]
        if not clean:
            raise ValueError("Announcement cannot be empty.")
        self._add_public(f"**[Game Master]** {clean}", kind="phase")

    def gm_whisper(self, pid: str, text: str) -> None:
        if pid not in self.players:
            raise ValueError("Unknown player.")
        clean = text.strip()[:400]
        if not clean:
            raise ValueError("Message cannot be empty.")
        msg = f"**[Game Master tells you]** {clean}"
        if self.phase == "night_results":
            self._add_briefing(pid, msg)
        else:
            self._add_private(pid, msg, kind="night")

    def gm_end_game(self, winner: str, reason: str | None = None) -> None:
        if winner not in ("Good", "Evil"):
            raise ValueError("Winner must be 'Good' or 'Evil'.")
        self._finish(winner, reason or "Declared by the Game Master.")

    # ------------------------------------------------------------------
    # Serialization (JSON crash-recovery)
    # ------------------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        return {
            "game_type": self.game_type,
            "script": self.script,
            "small_game_evil_info": self.small_game_evil_info,
            "misregister_prob": self.misregister_prob,
            "players": self.players,
            "names": self.names,
            "roles": self.roles,
            "initial_roles": self.initial_roles,
            "alignments": self.alignments,
            "drunk_shown_as": self.drunk_shown_as,
            "lunatic_shown_as": self.lunatic_shown_as,
            "lunatic_fake_bluffs": self.lunatic_fake_bluffs,
            "lunatic_fake_minions": self.lunatic_fake_minions,
            "bluffs": self.bluffs,
            "red_herring_id": self.red_herring_id,
            "good_twin_id": self.good_twin_id,
            "grandchild_id": self.grandchild_id,
            "alive": self.alive,
            "dead_vote_used": self.dead_vote_used,
            "night": self.night,
            "day": self.day,
            "phase": self.phase,
            "poisoned_id": self.poisoned_id,
            "monk_protected_id": self.monk_protected_id,
            "butler_master_id": self.butler_master_id,
            "virgin_used": self.virgin_used,
            "slayer_claims_used": self.slayer_claims_used,
            "sailor_drunk_id": self.sailor_drunk_id,
            "innkeeper_protected": self.innkeeper_protected,
            "innkeeper_drunk_id": self.innkeeper_drunk_id,
            "courtier_used": self.courtier_used,
            "courtier_drunk_role": self.courtier_drunk_role,
            "courtier_nights_left": self.courtier_nights_left,
            "professor_used": self.professor_used,
            "assassin_used": self.assassin_used,
            "da_protected_id": self.da_protected_id,
            "da_last_target": self.da_last_target,
            "exorcist_last_target": self.exorcist_last_target,
            "exorcised_demon_id": self.exorcised_demon_id,
            "goon_drunk_id": self.goon_drunk_id,
            "pukka_poisoned_id": self.pukka_poisoned_id,
            "shabaloth_last_targets": self.shabaloth_last_targets,
            "po_charged": self.po_charged,
            "fool_used": self.fool_used,
            "zombuul_fake_dead": self.zombuul_fake_dead,
            "minstrel_drunk_today": self.minstrel_drunk_today,
            "outsider_died_today": self.outsider_died_today,
            "any_died_today": self.any_died_today,
            "mastermind_day": self.mastermind_day,
            "gossip_used_today": self.gossip_used_today,
            "gossip_true_today": self.gossip_true_today,
            "moonchild_pending_id": self.moonchild_pending_id,
            "moonchild_target_id": self.moonchild_target_id,
            "no_dashii_poisoned": self.no_dashii_poisoned,
            "vigormortis_minions": self.vigormortis_minions,
            "vigormortis_poisoned": self.vigormortis_poisoned,
            "sweetheart_drunk_id": self.sweetheart_drunk_id,
            "fang_gu_jumped": self.fang_gu_jumped,
            "witch_cursed_id": self.witch_cursed_id,
            "cerenovus_mad": self.cerenovus_mad,
            "seamstress_used": self.seamstress_used,
            "philosopher_used": self.philosopher_used,
            "philosopher_gained": self.philosopher_gained,
            "philosopher_drunk_id": self.philosopher_drunk_id,
            "savant_used_today": self.savant_used_today,
            "artist_used": self.artist_used,
            "juggler_guesses": self.juggler_guesses,
            "juggler_used": self.juggler_used,
            "klutz_pending_id": self.klutz_pending_id,
            "barber_died_flag": self.barber_died_flag,
            "demon_voted_today": self.demon_voted_today,
            "minion_nominated_today": self.minion_nominated_today,
            "abnormal_count_tonight": self.abnormal_count_tonight,
            "woke_tonight": self.woke_tonight,
            "night_submissions": self.night_submissions,
            "night_ready": self.night_ready,
            "pending_night_deaths": self.pending_night_deaths,
            "pending_night_revivals": self.pending_night_revivals,
            "ravenkeeper_id": self.ravenkeeper_id,
            "pending_ft_picks": self.pending_ft_picks,
            "last_night_summary": self.last_night_summary,
            "executed_today": self.executed_today,
            "executed_and_died_today": self.executed_and_died_today,
            "nominators": self.nominators,
            "nominated": self.nominated,
            "vote_on": self.vote_on,
            "vote_nominator": self.vote_nominator,
            "vote_choices": self.vote_choices,
            "block": self.block,
            "block_votes": self.block_votes,
            "end_day_ready": self.end_day_ready,
            "public_log": self.public_log,
            "private_logs": self.private_logs,
            "night_briefings": self.night_briefings,
            "storyteller_notes": self.storyteller_notes,
            "winner": self.winner,
            "win_reason": self.win_reason,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any], rng: random.Random | None = None) -> "BotcEngine":
        eng = cls.__new__(cls)
        eng.rng = rng or random.Random()
        # Safe defaults for older saved TB games
        defaults: dict[str, Any] = {
            "script": "tb",
            "game_type": "botc",
            "lunatic_shown_as": None,
            "lunatic_fake_bluffs": [],
            "lunatic_fake_minions": [],
            "good_twin_id": None,
            "grandchild_id": None,
            "sailor_drunk_id": None,
            "innkeeper_protected": [],
            "innkeeper_drunk_id": None,
            "courtier_used": False,
            "courtier_drunk_role": None,
            "courtier_nights_left": 0,
            "professor_used": False,
            "assassin_used": False,
            "da_protected_id": None,
            "da_last_target": None,
            "exorcist_last_target": None,
            "exorcised_demon_id": None,
            "goon_drunk_id": None,
            "pukka_poisoned_id": None,
            "shabaloth_last_targets": [],
            "po_charged": False,
            "fool_used": False,
            "zombuul_fake_dead": False,
            "minstrel_drunk_today": False,
            "outsider_died_today": False,
            "any_died_today": False,
            "mastermind_day": False,
            "gossip_used_today": [],
            "gossip_true_today": False,
            "moonchild_pending_id": None,
            "moonchild_target_id": None,
            "no_dashii_poisoned": [],
            "vigormortis_minions": [],
            "vigormortis_poisoned": [],
            "sweetheart_drunk_id": None,
            "fang_gu_jumped": False,
            "witch_cursed_id": None,
            "cerenovus_mad": None,
            "seamstress_used": False,
            "philosopher_used": False,
            "philosopher_gained": {},
            "philosopher_drunk_id": None,
            "savant_used_today": False,
            "artist_used": False,
            "juggler_guesses": {},
            "juggler_used": [],
            "klutz_pending_id": None,
            "barber_died_flag": False,
            "demon_voted_today": False,
            "minion_nominated_today": False,
            "abnormal_count_tonight": 0,
            "woke_tonight": [],
            "pending_night_revivals": [],
        }
        for k, v in defaults.items():
            setattr(eng, k, v)
        for k, v in data.items():
            setattr(eng, k, v)
        if not hasattr(eng, "alignments"):
            eng.alignments = {p: team_of_role(eng.roles[p]) for p in eng.players}
        eng._seat_map = {pid: i + 1 for i, pid in enumerate(eng.players)}
        return eng
