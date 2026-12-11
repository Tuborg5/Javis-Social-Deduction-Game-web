"""
Official Blood on the Clocktower scripts:
  - Trouble Brewing ("tb")
  - Bad Moon Rising ("bmr")
  - Sects & Violets ("snv")

Only data and pure lookup helpers live here: role pools, descriptions,
setup counts, night orders, and script-specific Storyteller reminder tokens.
Existing imports (TOWNSFOLK, OUTSIDERS, MINIONS, DEMONS, SETUP_COUNTS,
FIRST_NIGHT_ORDER, OTHER_NIGHTS_ORDER) remain Trouble Brewing for full
backwards compatibility with botc.py, botc_cog.py, and existing tests.
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Setup counts for each player count (shared across all 3 official editions)
# (townsfolk, outsiders, minions, demons)
# ---------------------------------------------------------------------------

SETUP_COUNTS = {
    5: (3, 0, 1, 1),
    6: (3, 1, 1, 1),
    7: (5, 0, 1, 1),
    8: (5, 1, 1, 1),
    9: (5, 2, 1, 1),
    10: (7, 0, 2, 1),
    11: (7, 1, 2, 1),
    12: (7, 2, 2, 1),
    13: (9, 0, 3, 1),
    14: (9, 1, 3, 1),
    15: (9, 2, 3, 1),
}

# ---------------------------------------------------------------------------
# 1. Trouble Brewing (22 roles)
# ---------------------------------------------------------------------------

TOWNSFOLK = [
    "Washerwoman", "Librarian", "Investigator", "Chef", "Empath",
    "Fortune Teller", "Undertaker", "Monk", "Ravenkeeper", "Virgin",
    "Slayer", "Soldier", "Mayor",
]
OUTSIDERS = ["Butler", "Drunk", "Recluse", "Saint"]
MINIONS = ["Poisoner", "Spy", "Scarlet Woman", "Baron"]
DEMONS = ["Imp"]

FIRST_NIGHT_ORDER = [
    "~ Minion Info ~",
    "~ Demon Info ~",
    "Poisoner",
    "Washerwoman",
    "Librarian",
    "Investigator",
    "Chef",
    "Empath",
    "Fortune Teller",
    "Butler",
    "Spy",
]

OTHER_NIGHTS_ORDER = [
    "Poisoner",
    "Monk",
    "Scarlet Woman",
    "Imp",
    "Ravenkeeper",
    "Empath",
    "Fortune Teller",
    "Undertaker",
    "Butler",
    "Spy",
]

# ---------------------------------------------------------------------------
# 2. Bad Moon Rising (25 roles)
# ---------------------------------------------------------------------------

BMR_TOWNSFOLK = [
    "Grandmother", "Sailor", "Chambermaid", "Exorcist", "Innkeeper",
    "Gambler", "Gossip", "Courtier", "Professor", "Minstrel",
    "Tea Lady", "Pacifist", "Fool",
]
BMR_OUTSIDERS = ["Tinker", "Moonchild", "Goon", "Lunatic"]
BMR_MINIONS = ["Godfather", "Devil's Advocate", "Assassin", "Mastermind"]
BMR_DEMONS = ["Zombuul", "Pukka", "Shabaloth", "Po"]

BMR_FIRST_NIGHT_ORDER = [
    "~ Minion Info ~",
    "~ Demon Info ~",
    "Sailor",
    "Lunatic",
    "Courtier",
    "Godfather",
    "Devil's Advocate",
    "Pukka",
    "Grandmother",
    "Chambermaid",
    "Goon",
]

BMR_OTHER_NIGHTS_ORDER = [
    "Sailor",
    "Innkeeper",
    "Courtier",
    "Gambler",
    "Devil's Advocate",
    "Exorcist",
    "Lunatic",
    "Zombuul",
    "Pukka",
    "Shabaloth",
    "Po",
    "Assassin",
    "Godfather",
    "Gossip",
    "Moonchild",
    "Tinker",
    "Professor",
    "Chambermaid",
]

# ---------------------------------------------------------------------------
# 3. Sects & Violets (25 roles)
# ---------------------------------------------------------------------------

SNV_TOWNSFOLK = [
    "Clockmaker", "Dreamer", "Snake Charmer", "Mathematician", "Flowergirl",
    "Town Crier", "Oracle", "Savant", "Seamstress", "Philosopher",
    "Artist", "Juggler", "Sage",
]
SNV_OUTSIDERS = ["Mutant", "Sweetheart", "Barber", "Klutz"]
SNV_MINIONS = ["Evil Twin", "Witch", "Cerenovus", "Pit-Hag"]
SNV_DEMONS = ["Fang Gu", "Vigormortis", "No Dashii", "Vortox"]

SNV_FIRST_NIGHT_ORDER = [
    "~ Minion Info ~",
    "~ Demon Info ~",
    "Philosopher",
    "Snake Charmer",
    "Evil Twin",
    "Witch",
    "Cerenovus",
    "Clockmaker",
    "Dreamer",
    "Seamstress",
    "Mathematician",
]

SNV_OTHER_NIGHTS_ORDER = [
    "Philosopher",
    "Snake Charmer",
    "Witch",
    "Cerenovus",
    "Pit-Hag",
    "Fang Gu",
    "Vigormortis",
    "No Dashii",
    "Vortox",
    "Barber",
    "Sage",
    "Dreamer",
    "Flowergirl",
    "Town Crier",
    "Oracle",
    "Seamstress",
    "Juggler",
    "Mathematician",
]

# ---------------------------------------------------------------------------
# Complete Role Descriptions (All 72 Official Roles)
# ---------------------------------------------------------------------------

ALL_ROLE_DESCRIPTIONS: dict[str, str] = {
    # Trouble Brewing
    "Washerwoman": "You start knowing that 1 of 2 players is a particular Townsfolk.",
    "Librarian": "You start knowing that 1 of 2 players is a particular Outsider (or that zero are in play).",
    "Investigator": "You start knowing that 1 of 2 players is a particular Minion.",
    "Chef": "You start knowing how many pairs of evil players there are.",
    "Empath": "Each night, you learn how many of your 2 alive neighbours are evil.",
    "Fortune Teller": "Each night, choose 2 players: you learn if either is a Demon. There is a good player that registers as a Demon to you.",
    "Undertaker": "Each night*, you learn which character died by execution today.",
    "Monk": "Each night*, choose a player (not yourself): they are safe from the Demon tonight.",
    "Ravenkeeper": "If you die at night, you are woken to choose a player: you learn their character.",
    "Virgin": "The 1st time you are nominated, if the nominator is a Townsfolk, they are executed immediately.",
    "Slayer": "Once per game, during the day, publicly choose a player: if they are the Demon, they die.",
    "Soldier": "You are safe from the Demon.",
    "Mayor": "If only 3 players live & no execution occurs, your team wins. If you die at night, another player might die instead.",
    "Butler": "Each night, choose a player (not yourself): tomorrow, you may only vote if they are voting too.",
    "Drunk": "You do not know you are the Drunk. You think you are a Townsfolk character, but you are not.",
    "Recluse": "You might register as evil & as a Minion or Demon, even if dead.",
    "Saint": "If you die by execution, your team loses.",
    "Poisoner": "Each night, choose a player: they are poisoned tonight and tomorrow day.",
    "Spy": "Each night, you see the Grimoire. You might register as good & as a Townsfolk or Outsider, even if dead.",
    "Scarlet Woman": "If there are 5 or more players alive & the Demon dies, you become the Demon.",
    "Baron": "There are extra Outsiders in play. [+2 Outsiders]",
    "Imp": "Each night*, choose a player: they die. If you kill yourself this way, a Minion becomes the Imp.",
    # Bad Moon Rising
    "Grandmother": "You start knowing a good player & their character. If the Demon kills them, you die too.",
    "Sailor": "Each night, choose an alive player: either you or they are drunk until dusk. You can't die.",
    "Chambermaid": "Each night, choose 2 alive players (not yourself): you learn how many woke tonight due to their ability.",
    "Exorcist": "Each night*, choose a player (different to last night): the Demon, if chosen, learns who you are then doesn't wake tonight.",
    "Innkeeper": "Each night*, choose 2 players: they can't die tonight, but 1 is drunk until dusk.",
    "Gambler": "Each night*, choose a player & guess their character: if you guess wrong, you die.",
    "Gossip": "Each day, you may make a public statement. Tonight, if it was true, a player dies.",
    "Courtier": "Once per game, at night, choose a character: they are drunk for 3 nights & 3 days.",
    "Professor": "Once per game, at night*, choose a dead player: if they are a Townsfolk, they are resurrected.",
    "Minstrel": "When a Minion dies by execution, all other players (except Travellers) are drunk until dusk tomorrow.",
    "Tea Lady": "If both your alive neighbours are good, they can't die.",
    "Pacifist": "Executed good players might not die.",
    "Fool": "The 1st time you die, you don't.",
    "Tinker": "You might die at any time.",
    "Moonchild": "When you learn that you died, publicly choose 1 alive player. Tonight, if it was a good player, they die.",
    "Goon": "Each night, the 1st player to choose you with their ability is drunk until dusk. You become their alignment.",
    "Lunatic": "You think you are a Demon, but you are not. The Demon knows who you are & who you choose at night.",
    "Godfather": "You start knowing which Outsiders are in play. If 1 died today, choose a player tonight: they die. [-1 or +1 Outsider]",
    "Devil's Advocate": "Each night, choose a living player (different to last night): if executed tomorrow, they don't die.",
    "Assassin": "Once per game, at night*, choose a player: they die, even if for some reason they could not.",
    "Mastermind": "If the Demon dies by execution (ending the game), play for 1 more day. If a player is then executed, their team loses.",
    "Zombuul": "Each night*, if no-one died today, choose a player: they die. The 1st time you die, you live but register as dead.",
    "Pukka": "Each night, choose a player: they are poisoned. The previously poisoned player dies then becomes healthy.",
    "Shabaloth": "Each night*, choose 2 players: they die. A dead player you chose last night might be regurgitated.",
    "Po": "Each night*, you may choose a player: they die. If your last choice was no-one, choose 3 players tonight.",
    # Sects & Violets
    "Clockmaker": "You start knowing how many steps from the Demon to its nearest Minion.",
    "Dreamer": "Each night, choose a player (not yourself): you learn 1 good & 1 evil character, 1 of which is correct.",
    "Snake Charmer": "Each night, choose an alive player: a chosen Demon swaps characters & alignments with you & is then poisoned.",
    "Mathematician": "Each night, you learn how many players' abilities worked abnormally (since dawn) due to another character's ability.",
    "Flowergirl": "Each night*, you learn if a Demon voted today.",
    "Town Crier": "Each night*, you learn if a Minion nominated today.",
    "Oracle": "Each night*, you learn how many dead players are evil.",
    "Savant": "Each day, you may visit the Storyteller to learn 2 things in private: 1 is true & 1 is false.",
    "Seamstress": "Once per game, at night, choose 2 players (not yourself): you learn if they are the same alignment.",
    "Philosopher": "Once per game, at night, choose a good character: gain that ability. If this character is in play, they are drunk.",
    "Artist": "Once per game, during the day, privately ask the Storyteller any yes/no question.",
    "Juggler": "On your 1st day, publicly guess up to 5 players' characters. That night, you learn how many you got correct.",
    "Sage": "If the Demon kills you, you learn that it is 1 of 2 players.",
    "Mutant": "If you are 'mad' about being an Outsider, you might be executed.",
    "Sweetheart": "When you die, 1 player is drunk from now on.",
    "Barber": "If you died today or tonight, the Demon may choose 2 players (not another Demon) to swap characters.",
    "Klutz": "When you learn that you died, publicly choose 1 alive player: if they are evil, your team loses.",
    "Evil Twin": "You & an opposing player know each other. If the good player is executed, evil wins. Good can't win if you both live.",
    "Witch": "Each night, choose a player: if they nominate tomorrow, they die. If just 3 players live, you lose this ability.",
    "Cerenovus": "Each night, choose a player & a good character: they are 'mad' they are this character tomorrow, or might be executed.",
    "Pit-Hag": "Each night*, choose a player & a character they become (if not in play). If a Demon is made, deaths tonight are arbitrary.",
    "Fang Gu": "Each night*, choose a player: they die. The 1st Outsider this kills becomes an evil Fang Gu & you die instead. [+1 Outsider]",
    "Vigormortis": "Each night*, choose a player: they die. Minions you kill keep their ability & poison 1 Townsfolk neighbour. [-1 Outsider]",
    "No Dashii": "Each night*, choose a player: they die. Your 2 Townsfolk neighbours are poisoned.",
    "Vortox": "Each night*, choose a player: they die. Townsfolk abilities yield false info. Each day, if no-one is executed, evil wins.",
}

# ---------------------------------------------------------------------------
# Unified Script Registry
# ---------------------------------------------------------------------------

SCRIPTS: dict[str, dict] = {
    "tb": {
        "id": "tb",
        "name": "Trouble Brewing",
        "short_name": "Trouble Brewing",
        "tagline": "Classic deduction, hidden drunkenness & poison.",
        "icon": "🕰️",
        "board_note": "Base setup (if Baron is in play: −2 Townsfolk, +2 Outsiders).",
        "townsfolk": TOWNSFOLK,
        "outsiders": OUTSIDERS,
        "minions": MINIONS,
        "demons": DEMONS,
        "first_night_order": FIRST_NIGHT_ORDER,
        "other_nights_order": OTHER_NIGHTS_ORDER,
        "preset_tokens": ["Poisoned", "Monk Protected", "Red Herring", "Butler's Master", "Drunk", "Safe"],
    },
    "bmr": {
        "id": "bmr",
        "name": "Bad Moon Rising",
        "short_name": "Bad Moon Rising",
        "tagline": "Multi-deaths, protection, survival & chaos under a blood moon.",
        "icon": "🌒",
        "board_note": "Base setup (if Godfather is in play: −1 or +1 Outsider).",
        "townsfolk": BMR_TOWNSFOLK,
        "outsiders": BMR_OUTSIDERS,
        "minions": BMR_MINIONS,
        "demons": BMR_DEMONS,
        "first_night_order": BMR_FIRST_NIGHT_ORDER,
        "other_nights_order": BMR_OTHER_NIGHTS_ORDER,
        "preset_tokens": [
            "Drunk", "Poisoned", "Protected", "DA Protected",
            "Grandchild", "Exorcised", "Fool Used", "Mastermind Day",
        ],
    },
    "snv": {
        "id": "snv",
        "name": "Sects & Violets",
        "short_name": "Sects & Violets",
        "tagline": "Wild info, madness, role-swapping & twisted reality.",
        "icon": "🔮",
        "board_note": "Base setup (Fang Gu: +1 Outsider; Vigormortis: −1 Outsider).",
        "townsfolk": SNV_TOWNSFOLK,
        "outsiders": SNV_OUTSIDERS,
        "minions": SNV_MINIONS,
        "demons": SNV_DEMONS,
        "first_night_order": SNV_FIRST_NIGHT_ORDER,
        "other_nights_order": SNV_OTHER_NIGHTS_ORDER,
        "preset_tokens": [
            "Poisoned", "Drunk", "Mad", "Cursed (Witch)",
            "Good Twin", "No Dashii Poison", "Vigor Poison", "Philosopher",
        ],
    },
}

ALL_TOWNSFOLK = set(TOWNSFOLK + BMR_TOWNSFOLK + SNV_TOWNSFOLK)
ALL_OUTSIDERS = set(OUTSIDERS + BMR_OUTSIDERS + SNV_OUTSIDERS)
ALL_MINIONS = set(MINIONS + BMR_MINIONS + SNV_MINIONS)
ALL_DEMONS = set(DEMONS + BMR_DEMONS + SNV_DEMONS)


def get_script(script_id: str) -> dict:
    if script_id not in SCRIPTS:
        raise ValueError(f"Unknown BotC script: {script_id}")
    return SCRIPTS[script_id]


def script_all_roles(script_id: str) -> list[str]:
    s = get_script(script_id)
    return list(s["townsfolk"] + s["outsiders"] + s["minions"] + s["demons"])


def is_evil_botc_role(role: str) -> bool:
    return role in ALL_MINIONS or role in ALL_DEMONS


def is_demon_role(role: str) -> bool:
    return role in ALL_DEMONS


def is_minion_role(role: str) -> bool:
    return role in ALL_MINIONS


def botc_role_category(role: str) -> str:
    if role in ALL_TOWNSFOLK:
        return "Townsfolk"
    if role in ALL_OUTSIDERS:
        return "Outsider"
    if role in ALL_MINIONS:
        return "Minion"
    return "Demon"
