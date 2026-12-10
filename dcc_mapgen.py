#!/usr/bin/env python3
"""
dcc_mapgen.py - Dungeon Crawler Carl style floor generator (Floors 1 - 11).

No dependencies beyond the standard library. Output is Markdown.

Usage:
    python dcc_mapgen.py --floor 1 --size medium
    python dcc_mapgen.py --floor 2 --size large --scaling distance --seed 42
    python dcc_mapgen.py --floor 1 --size small --days 5 --out floor1.md
    python dcc_mapgen.py --floor 2 --size large --seed 9 --out f2.md --image f2.svg
    python dcc_mapgen.py --floor 2 --size large --save maps/     # writes maps/floor2_large_seedNNN.md + .png

Sizes:
    small    1 neighborhood, 1 neighborhood boss,  +1 hidden stairwell
    medium   1 borough  (2x2 neighborhoods), 1 borough boss, 4 nbhd bosses, +2 hidden
    large    1 city     (4x4 neighborhoods, 4 boroughs), 1 city boss, 4 borough
             bosses, 16 nbhd bosses, +4 hidden
    huge/giant/massive/continent (floors 1-2 only): tiles "large" c x c times, each tile
             its own City (4x4 neighborhoods, 4 boroughs, 1 City Boss), plus one top-tier
             boss overseeing every City Boss on the floor:
               huge      = County    2x2 = 4  Cities,  64 nbhds
               giant     = State     3x3 = 9  Cities, 144 nbhds
               massive   = Country   4x4 = 16 Cities, 256 nbhds
               continent = Continent 5x5 = 25 Cities, 400 nbhds
             Use --stair-chance and --borough-boss-rate to thin out neighborhood
             stairwells / borough bosses on any size.

Floor 3 (the Over City) uses a different layout: settlements on a grid of
wilderness regions (small 3x3, medium 4x4, large 5x5), roaming bosses, locked
stairwells, quests, and one Elite.

Floor 4 (the Iron Tangle) is a rail map: size sets how many colored lines are
detailed (2/4/7) and how many named trains ride over them (1/2/3). Output is a
schematic transit map.

Floor 5 (the Bubbles) is one bubble with its four quadrants and castles; size
sets how deeply each castle is detailed (small: castle + boss; medium: adds
approach and interior obstacle; large: adds a chamber-by-chamber list).

Floor 6 (the Hunting Grounds) is Floor 3's grid in jungle, with Zockau pinned
north, a river, hunter parties (3/6/10 detailed), a thorn wall, and a bounty
board.

Floor 7 (the Great Race) is a one-way maze of glass tubes between hubs, run
as a race: at every hub a choice of tubes labelled by threat (an empty tube
that takes half the floor, a puzzle gate, mobs, elites, traps, or a boss
corridor from borough up), a pitstop at every hub, and the exit portals pulling
the whole way. Size sets the choices, the rows and the days (3/5/6, 5/7/9,
7/9/12).

Floor 8 (the Ghosts of Earth) is one region as
a polar map: 3 rings x 4/6/8 wedges of folklore mobs with T'Ghee totem cards,
a Phase 2 deckmaster ladder, rival squads, and card loot. --region picks the
folklore archetype.

Floor 9 (Faction Wars) is the fixed nine-slice pie around Larracos; the
generator fills warlords (--warlords canon|generated), an optional --wildcard
crawler team, a projected outcome (--winner/--runner-up, DM material), events,
recruitment offers, and three stance paths.

Floor 10 (Don't Come In Last) is a seven-heat race season: garage, vehicle
(--vehicle, --party), upgrade catalog with mechanical track requirements,
rival fields, and a DM projection. Images are one file per heat.

Floor 11 (A Parade of Horribles): a random one-word theme with float ideas,
judges, a 3 km route with events, and an arena with a generated floor boss
and 2/4/6 former crawlers by size.

Word banks live in ./data/*.json — edit those to add content.

Every neighborhood boss chamber contains a stairwell by default (canon); --stair-chance turns
that into a probability instead of a guarantee. Borough and city boss chambers also contain
one (canon) unless --no-boss-stairs is passed. Borough bosses are likewise one per borough by
default; --borough-boss-rate turns that into a probability too.
"""

# Annotations are read lazily, as Python 3.14 reads them anyway. Without this, a
# return type naming a class defined further down ("-> Mob") is a NameError on
# 3.12, which CI and the release builds run, while 3.14 never notices.
from __future__ import annotations

import argparse
import contextlib
import copy
import functools
import math
import random
import re
import sys
import textwrap
import threading
import zlib
from dataclasses import MISSING, dataclass, field, fields, is_dataclass, replace
from typing import Dict, List, Optional, Tuple, Union, get_args, get_origin, get_type_hints


class MapgenError(Exception):
    """A bad option combination or a missing optional dependency.

    Carries a message meant to be shown to a person as-is. The CLI turns it into a
    sys.exit; a GUI shows it in a dialog. Generation code raises this instead of
    calling sys.exit directly so it stays usable outside a terminal."""

# ---------------------------------------------------------------------------
# Floor tuning
# ---------------------------------------------------------------------------

FLOOR_CFG = {
    1: {
        "mob_band": (1, 5),          # standard mob levels
        "days": (4, 6),              # random day count range
        "boss_offset": {"neighborhood": 2, "borough": 4, "city": 6, "top": 9},
        "janitor_level": (1, 3),
        "safe_rooms": (1, 3),
        "guild_chance": 0.45,
        "bosses_roam": False,
        "pack_bonus": 0,
    },
    2: {
        "mob_band": (2, 8),
        "days": (5, 7),
        "boss_offset": {"neighborhood": 3, "borough": 5, "city": 8, "top": 12},
        "janitor_level": (2, 5),
        "safe_rooms": (1, 3),
        "guild_chance": 0.35,
        "bosses_roam": True,
        "pack_bonus": 1,             # packs run one size larger
    },
}

SIZE_CFG = {
    "small":  {"grid": 1, "hidden": 1},
    "medium": {"grid": 2, "hidden": 2},
    "large":  {"grid": 4, "hidden": 4},   # 1 city (2x2 boroughs), 1 City Boss
    # Floors 1-2 only (see --size validation in main()): each step is "large" (one City,
    # 2x2 boroughs) tiled c x c times, plus one top-tier boss overseeing all the City Bosses.
    # Cities-per-side grows by +1 a step rather than doubling, to keep neighborhood counts
    # from exploding the way a literal county-of-cities/state-of-counties nesting would.
    "huge":      {"grid": 8,  "hidden": 6},   # County:    2x2 = 4  cities,  64 nbhds
    "giant":     {"grid": 12, "hidden": 8},   # State:     3x3 = 9  cities, 144 nbhds
    "massive":   {"grid": 16, "hidden": 10},  # Country:   4x4 = 16 cities, 256 nbhds
    "continent": {"grid": 20, "hidden": 12},  # Continent: 5x5 = 25 cities, 400 nbhds
}
BIG_SIZES = ("huge", "giant", "massive", "continent")   # floors 1-2 only
TOP_TIER_NAME = {"huge": "County", "giant": "State", "massive": "Country", "continent": "Continent"}

# Extra filler rooms added per neighborhood on top of its mandatory rooms (entrance,
# boss chamber, safe rooms, guild hall, hidden passages) — never eats into that budget.
# Per-neighborhood detail doesn't grow with the overall city size, so huge+ sizes reuse
# "large"'s range.
ROOM_FILLER_COUNT_BY_SIZE = {
    "small":  (2, 3),
    "medium": (4, 5),
    "large":  (5, 6),
    "huge":   (5, 6),
    "giant":  (5, 6),
    "massive": (5, 6),
    "continent": (5, 6),
}


# ---------------------------------------------------------------------------
# Word banks live in data/*.json next to this script. Edit those to add content.
# ---------------------------------------------------------------------------

import json
import os

# When frozen by PyInstaller, data files are unpacked under sys._MEIPASS instead of
# living next to this .py file.
_BASE_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(_BASE_DIR, "data")


def _load_bank(name: str) -> dict:
    path = os.path.join(DATA_DIR, name + ".json")
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        sys.exit(f"missing word bank: {path}")


_BANK_KEYS = {}        # what each bank file holds, by its name
for _bank in ("common", "floor1_2", "floor3", "floor4", "floor5", "floor6", "floor7", "floor8", "floor9", "floor10", "floor11"):
    _BANK_KEYS[_bank] = list(_load_bank(_bank))
    globals().update(_load_bank(_bank))
MOB_QUIRKS = [tuple(x) for x in MOB_QUIRKS]   # (text, danger modifier)


# ---------------------------------------------------------------------------
# CREW LEVEL
# Every floor is written for the books' crawlers: MOB_BUILDS.crew_levels has
# the level its best crawler arrives at. A DM whose crew is ahead of that, or
# behind, gives its highest level, and every level on the floor moves by the
# difference: mob bands, bosses, janitors, guards, hunters, deckmasters, rival
# squads, shopkeepers. Nothing else about the floor changes, since a band
# moved whole is rolled the same way.
#
# The levels are in each floor's settings, and Floor 4's in its bank, so the
# move is made there, for as long as a floor is being built or drawn, and put
# back after. A floor remembers the crew level it was built for (crew_level),
# and is drawn with the same move.
# ---------------------------------------------------------------------------

# Which of a floor's settings are levels. Floor 10 has none.
_LEVEL_KEYS = {
    1: ("mob_band", "janitor_level"),
    2: ("mob_band", "janitor_level"),
    3: ("mob_band", "city_boss_level", "janitor_level", "guard_level"),
    4: ("mob_band", "janitor_level", "mimic_level"),
    5: ("mob_band", "city_boss_level"),
    6: ("mob_band", "city_boss_level", "janitor_level", "guard_level", "hunter_level"),
    7: ("mob_band", "mob_climb", "boss_level"),
    8: ("ring_bands", "deckmaster_levels", "keymaster_level", "legendary_levels",
        "unique_level", "door_levels", "holder_levels"),
    9: ("forest_band",),
    11: ("boss_level", "former_level"),
}
_CREW_LOCK = threading.RLock()
_CREW = {"floor": None, "shift": 0, "depth": 0}     # the move in force, if one is


def _level_slots(floor: int) -> list:
    """Where a floor's levels are kept, as (holder, key) pairs."""
    cfg = FLOOR_CFG[floor] if floor in (1, 2) else globals()[f"FLOOR{floor}_CFG"]
    slots = [(cfg, k) for k in _LEVEL_KEYS[floor]]
    if floor == 7:
        slots.append((cfg["pursuer"], "level"))
    if floor == 4:
        # Its bank's mobs, but for what a dead mob leaves behind: grubs and
        # hatchlings start at Level 1 or 2 whoever is on the train.
        def walk(v):
            if isinstance(v, dict):
                if "level" in v and _lowest(v["level"]) > 2:
                    slots.append((v, "level"))
                for x in v.values():
                    walk(x)
            elif isinstance(v, list):
                for x in v:
                    walk(x)
        for name in _BANK_KEYS["floor4"]:
            walk(globals()[name])
    return slots


def _moved(v, by: int):
    """A level, a band or a table of them, every level moved."""
    if isinstance(v, bool) or not isinstance(v, (int, tuple, list, dict)):
        return v
    if isinstance(v, int):
        return v + by
    if isinstance(v, dict):
        return {k: _moved(x, by) for k, x in v.items()}
    return type(v)(_moved(x, by) for x in v)


def _lowest(v) -> int:
    if isinstance(v, dict):
        v = list(v.values())
    return min(_lowest(x) for x in v) if isinstance(v, (tuple, list)) else v


def crew_base(floor: int) -> Optional[int]:
    """The level a floor is written for: its best crawler's as they arrive.
    None for a floor with no levels to move."""
    return MOB_BUILDS["crew_levels"][str(floor)] if floor in _LEVEL_KEYS else None


def crew_shift(floor: int, crew: Optional[int]) -> int:
    """How far a floor's levels move for a crew whose highest is `crew`: the
    difference from the level it's written for, but never so far down that its
    lowest level would drop below 1."""
    with _CREW_LOCK:
        if _CREW["depth"]:
            return _CREW["shift"]
        if crew is None or crew_base(floor) is None:
            return 0
        lowest = min(_lowest(box[k]) for box, k in _level_slots(floor))
        return max(crew - crew_base(floor), 1 - lowest)


@contextlib.contextmanager
def crew_levels(floor: int, crew: Optional[int]):
    """Hold a floor's levels where a crew of that level puts them, for as long
    as it is being built or drawn. Gives how far they moved."""
    with _CREW_LOCK:
        if _CREW["depth"]:              # already held, by whatever called this
            _CREW["depth"] += 1
            try:
                yield _CREW["shift"]
            finally:
                _CREW["depth"] -= 1
            return
        by = crew_shift(floor, crew)
        saved = [(box, k, box[k]) for box, k in _level_slots(floor)] if by else []
        for box, k, v in saved:
            box[k] = _moved(v, by)
        _CREW.update(floor=floor, shift=by, depth=1)
        try:
            yield by
        finally:
            for box, k, v in saved:
                box[k] = v
            _CREW.update(floor=None, shift=0, depth=0)


def _at_crew_level(fn):
    """Run a function of a floor with that floor's levels where its crew put them."""
    @functools.wraps(fn)
    def run(fl, *args, **kwargs):
        with crew_levels(getattr(fl, "number", 0), getattr(fl, "crew_level", None)):
            return fn(fl, *args, **kwargs)
    return run


def crew_line(fl) -> Optional[str]:
    """The Summary's line for a floor built for a crew's level. Read with the
    floor's levels held (crew_levels), as the write-up is."""
    crew, base = getattr(fl, "crew_level", None), crew_base(getattr(fl, "number", 0))
    if crew is None or base is None:
        return None
    by = crew_shift(fl.number, crew)
    said = f"- **Crew level:** the crew's highest crawler arrives at Level {crew}. "
    if not by:
        return said + (f"The floor is written for Level {base}, so its levels are as written."
                       if crew == base else
                       f"The floor is written for Level {base}, and its lowest mobs are Level 1 "
                       f"already, so its levels are as written.")
    said += (f"The floor is written for Level {base}, so every level on it is "
             f"{abs(by)} {'higher' if by > 0 else 'lower'}.")
    if by != crew - base:
        said += " That's as far down as it goes: its lowest mobs are Level 1."
    return said

# Behavioral quirk: (text, danger modifier in [-1, 0, +1])

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_TITLE_SMALL = {"a", "an", "and", "as", "at", "but", "by", "for", "from", "in",
                "nor", "of", "on", "or", "the", "to", "with", "who"}


def cap_words(text: str) -> str:
    """Title-case for display. Not str.title(), which capitalizes after an
    apostrophe ("Magistrate'S Seal") and does not know to leave the small words
    alone ("Set Of Certified Scales")."""
    out = []
    for i, word in enumerate(text.split()):
        keep = i and word.lower() in _TITLE_SMALL
        out.append(word.lower() if keep else word[:1].upper() + word[1:])
    return " ".join(out)


def possessive(name: str) -> str:
    """"the Brine Knights'", not "the Brine Knights's"; "the Camel-folk's"."""
    return name + ("'" if name.endswith("s") else "'s")


def and_list(items) -> str:
    """ "A", "A and B", "A, B and C"."""
    items = list(items)
    if len(items) < 2:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def mid_phrase(name: str) -> str:
    """A proper name used inside a phrase: "The Sunken Market" reads better as
    "Business in the Sunken Market" than as "Business in The Sunken Market"."""
    return name[0].lower() + name[1:] if name.startswith("The ") else name


def singular(noun: str) -> str:
    if noun.endswith("ies"):
        return noun[:-3] + "y"
    if noun.endswith("es") and noun[:-2].endswith(("ch", "sh", "x", "o")):
        return noun[:-2]
    if noun.endswith("s"):
        return noun[:-1]
    return noun

def person_of(race: str) -> str:
    """One of a people, in a sentence: "Dwarves" is a dwarf, "City Elves" a city
    elf, "Lizardmen" a lizardman and "Goblins (civilized)" a goblin. singular()
    is for mob nouns, and makes dwarves into "dwarve"."""
    word = re.sub(r"\s*\(.*\)$", "", race).lower()
    if word.endswith("ves"):
        return word[:-3] + "f"
    if word.endswith("men"):
        return word[:-3] + "man"
    return singular(word)

def article(word: str) -> str:
    return "an" if word[0].lower() in "aeiou" else "a"

class Deck:
    """Deals from a pool without repeating until the pool runs out, then reshuffles.

    Boss mechanics were drawn with an independent sample per boss, which dedupes
    the two a single boss gets and nothing else. A large floor 1 fields 21 bosses
    across 33 mechanic slots, so the same trick came up five times on one floor and
    twelve times on a huge one -- a boss run turned into the same fight repeatedly.
    Dealing from a shuffled deck means a floor sees every mechanic once before it
    sees any of them twice."""

    def __init__(self, rng, items):
        self.rng = rng
        self.items = list(items)
        self._pile = []

    def draw(self) -> str:
        if not self._pile:
            self._pile = list(self.items)
            self.rng.shuffle(self._pile)
        return self._pile.pop()

    def draw_many(self, k: int) -> List[str]:
        return [self.draw() for _ in range(k)]


def boss_mechanics(decks, tier: str) -> str:
    """Mechanics for one boss: grander bosses get an arena-scale trick as well.

    `decks` is the (any, grand) pair a generator keeps for the whole floor. Tiers
    above neighborhood take one from each, so a city boss reshapes the room while a
    level-7 neighborhood boss keeps to things that fit a room."""
    any_deck, grand_deck = decks
    if tier == "neighborhood":
        return any_deck.draw()
    return f"{grand_deck.draw()} {any_deck.draw()}"


def make_mechanic_decks(rng) -> Tuple["Deck", "Deck"]:
    return Deck(rng, BOSS_MECHANICS["any"]), Deck(rng, BOSS_MECHANICS["grand"])


class BossNamer:
    """Names every boss on one floor, keeping them distinct in shape as well as in
    wording.

    Two shapes used to split the whole game between them -- "{first} {title}" or
    "The {adj} {noun} {title}", on a coin flip -- so a boss montage fell into a
    rhythm even on the floors where no two bosses shared a name. Shapes are dealt
    from a deck now, so a floor runs through all of them before reusing one.

    The old per-floor guards are kept: a first name or a title claimed by one boss
    is never recombined into another on the same floor, which is what stops
    "Vexnia the Auditor" standing two rooms from "Vexnia the Landlord"."""

    MAX_LEN = 50     # past this a name stops fitting a map legend, or a sentence

    def __init__(self, rng, adjs):
        self.rng = rng
        self.adjs = adjs
        self.shapes = Deck(rng, [shape for shape, weight in BOSS_NAME_FORM
                                 for _ in range(weight)])
        self.names = set()
        self.firsts = set()
        self.titles = set()

    def name(self, mob_noun: str) -> str:
        """A fresh name for a boss of a given mob. Falls back to the last candidate
        rather than looping forever once a small floor has drained the banks."""
        for _ in range(8):
            shape = self.shapes.draw()
            for _ in range(25):
                parts = self._parts(mob_noun)
                cand = shape.format(**parts)
                if not self._clashes(shape, parts, cand):
                    self._claim(shape, parts, cand)
                    return cand
        self._claim(shape, parts, cand)
        return cand

    def _parts(self, mob_noun: str) -> dict:
        first, second = self.rng.sample(BOSS_FIRST, 2)
        return {"first": first, "second": second,
                "surname": self.rng.choice(BOSS_SURNAME),
                "nick": self.rng.choice(BOSS_NICKNAME),
                "title": self.rng.choice(BOSS_TITLE),
                "adj": self.rng.choice(self.adjs),
                "noun": singular(mob_noun)}

    def _clashes(self, shape: str, parts: dict, cand: str) -> bool:
        # Length is checked because a shape that stacks a title onto an already
        # multi-word mob produces things like "The Burning Goblin Bomb Bard the
        # Non-Disclosure Agreement", which is nobody's idea of a name.
        if cand in self.names or len(cand) > self.MAX_LEN:
            return True
        if "{first}" in shape and parts["first"] in self.firsts:
            return True
        if "{second}" in shape and parts["second"] in self.firsts:
            return True
        return "{title}" in shape and parts["title"] in self.titles

    def _claim(self, shape: str, parts: dict, cand: str) -> None:
        self.names.add(cand)
        for key in ("first", "second"):
            if "{%s}" % key in shape:
                self.firsts.add(parts[key])
        if "{title}" in shape:
            self.titles.add(parts["title"])


def mob_words(rng, floor: int) -> Tuple[str, str]:
    """An (adjective, noun) pair drawn from the pools a floor can host.

    Mob vocabulary lives in one place, tagged by where it can show up, rather than
    a private list per floor: a rail map had 16 adjectives against 20 nouns to its
    name, which is 320 possible mobs before a repeat. Drawing from the shared pool
    instead gives every floor the whole dungeon's fauna.

    The tag is picked first, by weight, and the word uniformly from it. Picking a
    word uniformly across the merged pools would drown each floor's own character,
    since "anywhere" is several times the size of any habitat.
    """
    weights = FLOOR_MOB_TAGS.get(str(floor), {"anywhere": 1})

    def pick(bank):
        tags = [t for t in weights if bank.get(t)]
        if not tags:
            tags = [t for t in bank if bank[t]]
        tag = rng.choices(tags, weights=[weights.get(t, 1) for t in tags])[0]
        return rng.choice(bank[tag])

    return pick(MOB_ADJ), pick(MOB_NOUN)


def mob_decks(rng, used=()) -> Tuple["Deck", "Deck"]:
    """A floor's decks of quirks and descriptions: each dealt out once before
    any comes round again, so a floor repeats neither until the bank runs out.
    `used` is Mobs already on the floor: a second deck (the outskirts', on its
    own stream) deals what they haven't got first, then the rest."""
    quirks = {m.quirk for m in used}
    templates = {description_template(m) for m in used}
    return (_deck_fresh_first(rng, MOB_QUIRKS, lambda q: q[0] in quirks),
            _deck_fresh_first(rng, SYSTEM_DESC, lambda t: t in templates))


def _deck_fresh_first(rng, items, stale) -> "Deck":
    """A deck of all the items, dealing the ones `stale` is false for first.
    Leaving the stale ones out altogether made a deck of one when a floor had
    used all but one quirk, and every mob after it got that quirk."""
    deck = Deck(rng, items)
    fresh = [x for x in items if not stale(x)]
    rest = [x for x in items if stale(x)]
    rng.shuffle(fresh)
    rng.shuffle(rest)
    deck._pile = rest + fresh            # dealt from the end: the fresh ones first
    return deck


def _desc_fields(adj: str, noun: str) -> dict:
    return dict(a=article(adj), b=f"{adj.lower()} {singular(noun).lower()}",
                noun=noun, noun_l=noun.lower(), adj_l=adj.lower(),
                noun_sing=singular(noun).lower())


def description_template(m: Mob) -> Optional[str]:
    """Which of SYSTEM_DESC a mob's description came from, or None if it was
    edited into something else. A janitor's is the template with "Janitor mob."
    in front, so the end of the description is what is matched."""
    fields = _desc_fields(m.adj, m.noun)
    return next((t for t in SYSTEM_DESC if m.description.endswith(t.format(**fields))), None)


def describe_mob(rng, adj: str, noun: str, decks=None) -> Mob:
    """The System's write-up of one mob. Shared by every floor that has mobs.
    A floor hands over its decks, so its mobs share no quirk or description
    while the banks last; without them the two are rolled."""
    quirk, mod = decks[0].draw() if decks else rng.choice(MOB_QUIRKS)
    template = decks[1].draw() if decks else rng.choice(SYSTEM_DESC)
    return Mob(adj, noun, quirk, mod, template.format(**_desc_fields(adj, noun)))


def grid_label(i: int) -> str:
    """Spreadsheet-column-style label: 0->A, 25->Z, 26->AA, ... — plain A-Z runs out past
    26 neighborhoods, which huge/giant/massive floors need."""
    i += 1
    s = ""
    while i > 0:
        i, r = divmod(i - 1, 26)
        s = chr(ord("A") + r) + s
    return s

def block_label(br: int, bc: int, k: int, solo: str) -> str:
    """Label for the block at (br, bc) in a k x k grid of same-size blocks (used for both
    boroughs, k x k blocks of 2x2 neighborhoods, and cities, k x k blocks of 2x2 boroughs).
    `solo` is the label to use when there's only one block (k == 1): "Borough" or "City"."""
    if k == 1:
        return solo
    if k == 2:
        return ("N" if br == 0 else "S") + ("W" if bc == 0 else "E")
    return f"Row {br + 1} Col {bc + 1}"

def compass(r: int, c: int, n: int) -> str:
    """Compass label for a cell in an n x n grid."""
    if n == 1:
        return "Center"
    ns = "N" if r < n / 2 else "S"
    ew = "W" if c < n / 2 else "E"
    if n <= 2:
        return ns + ew
    inner_r = 1 <= r <= n - 2
    inner_c = 1 <= c <= n - 2
    if inner_r and inner_c:
        return f"Inner {ns}{ew}"
    return f"Outer {ns}{ew}"


def layout_table(rows: List[List[Tuple[str, List[str]]]]) -> List[str]:
    """A floor's grid as a Markdown table, north at the top: each cell its label
    and what is there in words ("B: entry, stairwell"). A screen reader walks a
    table cell by cell and names the row and column; a grid drawn in characters
    it can only spell out. Padded so the table lines up in the .md file too."""
    n = len(rows[0])
    head = [""] + [f"{c + 1}" + (" west" if c == 0 else " east" if c == n - 1 else "")
                   for c in range(n)]
    body = []
    for r, row in enumerate(rows):
        side = " north" if r == 0 else " south" if r == len(rows) - 1 else ""
        body.append([f"{r + 1}{side}"] + [label + (": " + ", ".join(notes) if notes else "")
                                          for label, notes in row])
    widths = [max(len(line[i]) for line in [head] + body) for i in range(n + 1)]

    def line(cells):
        return "| " + " | ".join(c.ljust(w) for c, w in zip(cells, widths)) + " |"

    return [line(head), "|" + "|".join("-" * (w + 2) for w in widths) + "|"] + [line(b) for b in body]


def layout_where(found: List[Tuple[str, str, List[str]]]) -> List[str]:
    """Where each kind of place is, as a list: ("Entry", "Entries", ["P"]) gives
    "- **Entry:** P". A kind with nowhere to be is left out."""
    return [f"- **{one if len(labels) == 1 else many}:** {', '.join(labels)}"
            for one, many, labels in found if labels]

# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass
class Mob:
    adj: str
    noun: str
    quirk: str
    danger_mod: int
    description: str

    @property
    def name(self) -> str:
        return f"{self.adj} {self.noun}"

@dataclass
class Boss:
    name: str
    tier: str
    level: int
    form: str
    mechanic: str
    chamber: str
    has_stairwell: bool

@dataclass
class Elite:
    name: str
    show: str
    form: str
    plot_armor: str
    settlement: str
    region: str

@dataclass
class CrawlerTeam:
    """A team of other survivors, carried across the floors of one campaign.

    Identity -- the name, who they were before the Collapse, and where they stand
    with the party -- persists. The report (status, outcome, day, place) is rerolled
    on every floor the team lives to see.

    The reaction text is deliberately *not* stored: it is looked up from the
    disposition when rendered, so editing a team's standing in a roster file, or in
    the app, changes what they do as well as what they are called."""
    name: str
    origin: str
    surname: str = ""              # the bare place name, kept so it is never reused
    disposition: str = "wary"      # hostile..allied; how they take the party
    # Who is actually in the group: one {"race", "class"} per crawler, empty until
    # the floor 3 selection. Race never changes after that; the class can upgrade.
    members: List[dict] = field(default_factory=list)
    # How many crawlers a group has before it has any members to count -- set only
    # by the DM, on floors 1-2. Floor 3 deals exactly this many, and clears it.
    headcount: Optional[int] = None
    # -- this floor's report, rerolled each floor --
    status: str = ""
    outcome: str = "steady"        # steady/thriving/costly/fatal
    day: Optional[int] = None      # None on floors with no day countdown
    floor: int = 1
    # -- campaign record --
    first_seen: int = 1
    died_on: Optional[int] = None
    history: List[dict] = field(default_factory=list)
    # Met at the table rather than dealt by the generator. Such a team carries
    # from floor to floor like any other, but is never renamed and never has its
    # standing re-dealt: the DM gave it both.
    added: bool = False

    @property
    def alive(self) -> bool:
        return self.died_on is None

    @property
    def crawler_count(self) -> Optional[int]:
        """How many crawlers are in the group, or None if nobody has said: a group
        the generator met on floor 1 or 2 has no number until floor 3 deals one."""
        return len(self.members) if self.members else self.headcount

    @property
    def reaction(self) -> str:
        return disposition_reaction(self.disposition)


def disposition_reaction(label: str) -> str:
    """What a standing means in play. Unknown labels are the user's own wording,
    so they are passed through rather than corrected."""
    for d in TEAM_DISPOSITION:
        if d["label"] == label:
            return d["reaction"]
    return f"treats the party as {label}"


def disposition_labels() -> List[str]:
    return [d["label"] for d in TEAM_DISPOSITION]


# The players' own group. Not a stance towards the party -- it is the party -- so
# the generator never deals it: a group the DM sets to it is carried from floor to
# floor and otherwise left to the table.
US = "us"


def is_us(team: "CrawlerTeam") -> bool:
    return team.disposition.strip().lower() == US


def standing_labels() -> List[str]:
    """Every standing the app offers: the five that come with reaction text, then
    the players' own group."""
    return disposition_labels() + [US]


@dataclass
class RankedCrawler:
    """Someone who has been on the Dungeon Leaderboard: the Top Ten by ratings,
    each with a bounty on their head, from Floor 4.

    Kept once they fall off, as a dead team is kept on the roster. A crawler who
    comes back to the list keeps the multiplier they had, and the campaign keeps a
    record of who was ranked when."""
    name: str
    race: str = ""
    klass: str = ""                # their class; "class" in the roster file
    team: str = ""                 # the roster group they belong to; "" for a stranger
    rank: Optional[int] = None     # 1-10 while on the list, None once off it
    # Every floor they have spent on the list. The multiplier counts these, which
    # is what lets it remember: ranked on floors 4 and 5, off on 6 and back on 7
    # is x3, not x1.
    floors: List[int] = field(default_factory=list)
    # The DM's correction to that count. Setting a multiplier stores the
    # difference, so each later floor still adds one to whatever the DM set.
    bonus: int = 0
    died_on: Optional[int] = None
    added: bool = False            # put on the list by the DM rather than dealt
    # When they came onto the list and went off it: {"floor", "event", "rank"},
    # the event one of entered, fell off, returned, died or revived. "by_dm"
    # marks a change the DM made.
    history: List[dict] = field(default_factory=list)

    @property
    def alive(self) -> bool:
        return self.died_on is None

    @property
    def multiplier(self) -> int:
        return max(1, len(self.floors) + self.bonus)

    @property
    def bounty(self) -> int:
        """Gold on their head: their rank's bounty times their multiplier. Nothing
        while they are off the list."""
        return bounty_for(self.rank, self.multiplier) if self.rank else 0


def bounty_for(rank: int, multiplier: int = 1) -> int:
    """The bounty on whoever holds a rank, in gold."""
    return LEADERBOARD["bounties"][rank - 1] * multiplier


_RANKED_FIELDS = ("name", "race", "klass", "team", "rank", "floors", "bonus",
                  "died_on", "added", "history")


def _ranked_to_dict(c: RankedCrawler) -> dict:
    raw = {f: getattr(c, f) for f in _RANKED_FIELDS}
    raw["class"] = raw.pop("klass")
    return raw


def _ranked_from_dict(raw: dict) -> RankedCrawler:
    if not raw.get("name"):
        raise MapgenError("a crawler on the campaign's leaderboard has no name")
    known = {k: v for k, v in raw.items() if k in _RANKED_FIELDS}
    known["klass"] = raw.get("class", raw.get("klass", ""))
    return RankedCrawler(**known)


@dataclass
class CampaignRoster:
    """Teams followed across a run of floors, including the ones that did not make it.

    The dead are kept: a campaign wants to remember who died on floor 4, and floor
    11 parades crawlers who already died. So is everyone who was ever on the
    leaderboard."""
    teams: List[CrawlerTeam] = field(default_factory=list)
    leaderboard: List[RankedCrawler] = field(default_factory=list)

    def active(self) -> List["CrawlerTeam"]:
        return [t for t in self.teams if t.alive]

    def to_dict(self) -> dict:
        return {"version": ROSTER_VERSION,
                "teams": [_team_to_dict(t) for t in self.teams],
                "leaderboard": [_ranked_to_dict(c) for c in self.leaderboard]}

    @classmethod
    def from_dict(cls, raw: dict) -> "CampaignRoster":
        version = raw.get("version")
        if version not in (None, ROSTER_VERSION):
            raise MapgenError(
                f"campaign roster is version {version}, this build reads "
                f"version {ROSTER_VERSION}")
        return cls(teams=[_team_from_dict(t) for t in raw.get("teams", [])],
                   leaderboard=[_ranked_from_dict(c) for c in raw.get("leaderboard", [])])


# Still 1 with `members`, `headcount`, `added` and the leaderboard added: a roster
# written before parties existed loads fine (the field defaults to empty and fills
# on the next floor 3+), and an older build reading a newer file drops the key it
# does not know. Bumping this would reject both, for no incompatibility.
ROSTER_VERSION = 1
_TEAM_FIELDS = ("name", "origin", "surname", "disposition", "members", "headcount",
                "status", "outcome", "day", "floor", "first_seen", "died_on", "history",
                "added")


def _team_to_dict(t: CrawlerTeam) -> dict:
    return {f: getattr(t, f) for f in _TEAM_FIELDS}


def _team_from_dict(raw: dict) -> CrawlerTeam:
    if not raw.get("name"):
        raise MapgenError("a team in the campaign roster has no name")
    known = {k: v for k, v in raw.items() if k in _TEAM_FIELDS}
    known.setdefault("origin", "an unrecorded group")
    return CrawlerTeam(**known)


def load_roster(path: str) -> CampaignRoster:
    """Read a campaign roster, or hand back an empty one if it isn't there yet --
    the first floor of a campaign has nothing to carry."""
    if not os.path.exists(path):
        return CampaignRoster()
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except json.JSONDecodeError as e:
        raise MapgenError(f"campaign roster {path} is not valid JSON: {e}")
    except OSError as e:
        raise MapgenError(f"could not read campaign roster {path}: {e}")
    return CampaignRoster.from_dict(raw)


def save_roster(roster: CampaignRoster, path: str) -> None:
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(roster.to_dict(), f, indent=2, ensure_ascii=False)
            f.write("\n")
    except OSError as e:
        raise MapgenError(f"could not write campaign roster {path}: {e}")

@dataclass
class Room:
    id: str              # neighborhood label + index, e.g. "A1"
    kind: str             # Entrance/Den/Junction/Cache/Overlook/Shrine/Safe Room/Guild Hall/Hidden Passage/Boss Chamber
    description: str
    connects_to: List[str] = field(default_factory=list)

@dataclass
class Neighborhood:
    idx: int
    label: str          # A, B, C...
    name: str
    row: int
    col: int
    borough: Optional[str]
    city: Optional[str]
    mob: Mob
    level_range: Tuple[int, int]
    boss: Boss
    loot: str
    safe_rooms: int
    tutorial_guild: bool
    feature: str
    hidden_stairs: List[str] = field(default_factory=list)
    distance: int = 0
    is_entry: bool = False
    loot_tier: str = ""
    rooms: List[Room] = field(default_factory=list)
    corridor_encounters: List[Tuple[str, str, str]] = field(default_factory=list)
    # Where it crosses into the neighborhoods beside it: (a room here, the room
    # it comes out in next door), one for each neighbor.
    crossings: List[Tuple[str, str]] = field(default_factory=list)
    # Its ways into the boss chambers at its corners, where a borough's boss, a
    # city's or the whole floor's sits between four neighborhoods: (a room here,
    # "borough" | "city" | "top", the corner it is at, e.g. "southeast").
    chamber_ways: List[Tuple[str, str, str]] = field(default_factory=list)

# Rooms a crossing can't be in: somewhere to rest, the guild, the stairwell's
# secret way, and the boss's lair, which sits deepest in on purpose.
NO_CROSSING = {"Safe Room", "Guild Hall", "Hidden Passage", "Boss Chamber"}
# Which way a neighbor lies, by (row, col) step.
COMPASS4 = {(-1, 0): "north", (1, 0): "south", (0, -1): "west", (0, 1): "east"}
CORNERS = ("northwest", "northeast", "southwest", "southeast")


def chamber_corners(nb, grid: int, borough_bosses, city_bosses, top_boss) -> List[Tuple[str, str]]:
    """The boss chambers at a neighborhood's corners, as (tier, corner): its
    borough's, at the corner the borough's four neighborhoods share; its city's,
    where the city's four boroughs meet; the top boss's, at the floor's middle.
    Only chambers with a boss in them."""
    out = []
    ns = lambda south: "south" if south else "north"
    ew = lambda east: "east" if east else "west"
    if nb.borough in borough_bosses:
        out.append(("borough", ns(nb.row % 2 == 0) + ew(nb.col % 2 == 0)))
    if grid >= 4 and nb.city in city_bosses and nb.row % 4 in (1, 2) and nb.col % 4 in (1, 2):
        out.append(("city", ns(nb.row % 4 == 1) + ew(nb.col % 4 == 1)))
    mid = grid // 2
    if top_boss is not None and nb.row in (mid - 1, mid) and nb.col in (mid - 1, mid):
        out.append(("top", ns(nb.row == mid - 1) + ew(nb.col == mid - 1)))
    return out


def chamber_boss(fl, nb, tier):
    """The boss in a chamber a neighborhood has a way into, and its path from
    the floor: (boss, path), or (None, None) if there is none."""
    if tier == "borough":
        b = getattr(fl, "borough_bosses", {}).get(nb.borough)
        return (b, ("borough_bosses", nb.borough)) if b else (None, None)
    if tier == "city":
        b = getattr(fl, "city_bosses", {}).get(nb.city)
        return (b, ("city_bosses", nb.city)) if b else (None, None)
    b = getattr(fl, "top_boss", None)
    return (b, ("top_boss",)) if b else (None, None)


def chamber_word(fl, tier) -> str:
    """What the write-up calls a chamber's tier: "borough", "city", "county"..."""
    if tier == "top":
        return (getattr(fl, "top_tier_name", "") or "top-tier").lower()
    return tier


def room_ways(fl, nb, rid, owner) -> str:
    """The rest of a room's line after its corridors: where it crosses into a
    neighborhood next door, and where it leads into a boss chamber."""
    out = []
    cross = [f"{COMPASS4.get((owner[t].row - nb.row, owner[t].col - nb.col), 'over')} into "
             f"{t} ({owner[t].label}. {owner[t].name})"
             for h, t in nb.crossings if h == rid and t in owner]
    if cross:
        out.append("crossing " + ", ".join(cross))
    for h, tier, corner in nb.chamber_ways:
        boss, _ = chamber_boss(fl, nb, tier)
        if h == rid and boss is not None:
            out.append(f"way {corner} into the {chamber_word(fl, tier)} boss chamber ({boss.name})")
    return "".join(f"; {x}" for x in out)


def crossing_side(fl, here, there) -> Optional[str]:
    """Which way a crossing from one room leads, by the neighborhoods the two
    rooms are in: "north", "south", "east" or "west"."""
    owner = {r.id: nb for nb in fl.neighborhoods for r in nb.rooms}
    a, b = owner.get(here), owner.get(there)
    if a is None or b is None:
        return None
    return COMPASS4.get((b.row - a.row, b.col - a.col))

@dataclass
class Floor:
    number: int
    size: str
    name: str
    days: int
    janitor: Mob
    janitor_level: int
    storyline: str
    grid: int
    neighborhoods: List[Neighborhood]
    borough_bosses: dict           # borough label -> Boss
    city_bosses: dict              # city label -> Boss (single entry {"City": ...} for small/medium/large)
    top_boss: Optional[Boss]       # oversees multiple cities (County/State/Country/Continent); None below huge
    top_tier_name: str             # "County"/"State"/"Country"/"Continent"; "" when top_boss is None
    scaling: str
    seed: int
    elite: Optional[Elite] = None
    other_crawlers: List[CrawlerTeam] = field(default_factory=list)
    crew_level: Optional[int] = None    # the crew's highest level it was built for, if one was given
    collapse_note: str = ""
    guildmaster_form: str = ""
    guildmaster_blurb: str = ""

# ---------------------------------------------------------------------------
# Generation
# ---------------------------------------------------------------------------

class Generator:
    def __init__(self, floor: int, size: str, scaling: str, seed: int,
                 days: Optional[int], boss_stairs: bool,
                 stair_chance: float = 1.0, borough_boss_rate: float = 1.0):
        # Floors 1 and 2 share this generator, and sharing a seed with it meant
        # sharing a dungeon: --floor 1 --seed 4242 and --floor 2 --seed 4242 came
        # back with the same neighborhoods, the same mobs and -- the way this was
        # noticed -- the same 21 bosses, name for name. Every generator mixes its
        # floor into the stream for the same reason; see Generator3.
        self.rng = random.Random(f"floor{floor}|{seed}")
        self.seed = seed
        self.floor = floor
        self.size = size
        self.scaling = scaling
        self.cfg = FLOOR_CFG[floor]
        self.grid = SIZE_CFG[size]["grid"]
        self.hidden = SIZE_CFG[size]["hidden"]
        self.days_override = days
        self.boss_stairs = boss_stairs
        self.stair_chance = stair_chance
        self.borough_boss_rate = borough_boss_rate
        self.used_mobs = set()
        self.mech_decks = make_mechanic_decks(self.rng)
        self.mob_decks = mob_decks(self.rng)
        self.namer = BossNamer(self.rng, NBHD_ADJ)
        # Loot and features are dealt, not rolled. Both banks used to be fifteen
        # entries sampled independently per cell, so a large floor 3 covered 18
        # regions with 11 loot themes and one of them three times over, and a huge
        # floor 1 put the same loot theme on eight of its 64 neighborhoods. Dealing
        # spreads them: repeats only start once the bank is exhausted, and then
        # evenly, instead of clumping wherever the dice fell.
        self.loot_deck = Deck(self.rng, LOOT_THEMES)
        self.feature_deck = Deck(self.rng, NOTABLE_FEATURES)
        self.used_names = set()
        self.used_forms = set()

    # -- pieces --------------------------------------------------------------

    def _distinct(self, bank, k: int) -> list:
        """k picks from `bank` with no repeats, unless the bank is smaller than k.

        A bank too small to fill the request is a content problem, not a reason to
        fail a generation, so the shortfall is topped up with repeats rather than
        raising -- someone trimming a word bank still gets a floor out of it."""
        if k <= len(bank):
            return self.rng.sample(bank, k)
        out = self.rng.sample(bank, len(bank))
        out += [self.rng.choice(bank) for _ in range(k - len(bank))]
        return out

    def make_mob(self) -> Mob:
        for _ in range(100):
            adj, noun = mob_words(self.rng, self.floor)
            if (adj, noun) not in self.used_mobs:
                break
        self.used_mobs.add((adj, noun))
        return describe_mob(self.rng, adj, noun, self.mob_decks)

    def make_boss(self, tier: str, mob: Mob, base_level: int) -> Boss:
        name = self.namer.name(mob.noun)
        self.used_names.add(name)        # shared with the neighborhood names
        size = {"neighborhood": (8, 15), "borough": (15, 30), "city": (30, 60), "top": (60, 100)}[tier]
        for _ in range(200):
            sz = self.rng.randint(*size)
            form = self.rng.choice(BOSS_FORMS).format(
                size=sz, a_size=("an" if sz in (8, 11, 18) or 80 <= sz < 90 else "a"),
                noun_l=mob.noun.lower(), noun_sing=singular(mob.noun).lower())
            if form not in self.used_forms:
                break
        self.used_forms.add(form)
        level = base_level + self.cfg["boss_offset"][tier]
        mechanics = boss_mechanics(self.mech_decks, tier)
        stair = (self.rng.random() < self.stair_chance) if tier == "neighborhood" else self.boss_stairs
        return Boss(name, tier, level, form, mechanics,
                    self.rng.choice(CHAMBER_STYLE), stair)

    def nbhd_name(self) -> str:
        for _ in range(100):
            name = f"The {self.rng.choice(NBHD_ADJ)} {self.rng.choice(NBHD_PLACE)}"
            if name not in self.used_names:
                break
        self.used_names.add(name)
        return name

    def level_range(self, distance: int, max_distance: int) -> Tuple[int, int]:
        lo, hi = self.cfg["mob_band"]
        if self.scaling == "distance" and max_distance > 0:
            frac = distance / max_distance
            # Rounded as the band is written, so a crew's level moves a
            # neighborhood's levels whole.
            s = _CREW["shift"]
            center = lo + frac * (hi - lo) - s
            a = max(lo, int(round(center - 1)) + s)
            b = min(hi, int(round(center + 1)) + s)
            return (a, max(a, b))
        a = self.rng.randint(lo, hi - 1)
        b = min(hi, a + self.rng.randint(1, 2))
        return (a, b)

    def make_rooms(self, nb: "Neighborhood", guildmaster_form: str) -> Tuple[List[Room], List[Tuple[str, str, str]]]:
        """Build a connected room graph for one neighborhood: mandatory rooms (entrance,
        safe rooms, guild hall, hidden passages, boss chamber) plus size-scaled filler rooms."""
        from collections import deque
        counter = 1
        rooms: List[Room] = []

        def add_room(kind: str, desc: str) -> Room:
            nonlocal counter
            r = Room(id=f"{nb.label}{counter}", kind=kind, description=desc)
            counter += 1
            rooms.append(r)
            return r

        entrance = add_room("Entrance", self.rng.choice(ROOM_ENTRANCE_DESC))

        pending = []
        for _ in range(nb.safe_rooms):
            pending.append(("Safe Room", self.rng.choice(SAFE_ROOM_DESC)))
        if nb.tutorial_guild:
            pending.append(("Guild Hall", f"Mordecai's guild hall (local form: {guildmaster_form}). "
                                           f"{self.rng.choice(TUTORIAL_GUILD_BLURB)}"))
        for hs in nb.hidden_stairs:
            pending.append(("Hidden Passage", hs))

        filler_kinds = list(ROOM_KINDS)
        for _ in range(self.rng.randint(*ROOM_FILLER_COUNT_BY_SIZE[self.size])):
            kind = self.rng.choice(filler_kinds)
            pending.append((kind, self.rng.choice(ROOM_KINDS[kind]).format(mob=nb.mob.noun.lower())))

        self.rng.shuffle(pending)
        for kind, desc in pending:
            r = add_room(kind, desc)
            parent = self.rng.choice(rooms[:-1])
            r.connects_to.append(parent.id)
            parent.connects_to.append(r.id)

        # Fold the neighborhood's notable feature into a random filler room (else the entrance).
        fillers = [r for r in rooms if r.kind in filler_kinds]
        feat_room = self.rng.choice(fillers) if fillers else entrance
        if nb.feature:              # re-rolled rooms may have none to fold in
            feat_room.description += " " + nb.feature

        # Boss chamber attaches to whichever room is deepest from the entrance.
        graph = {r.id: r.connects_to for r in rooms}
        depth = {entrance.id: 0}
        queue = deque([entrance.id])
        while queue:
            cur = queue.popleft()
            for nxt in graph[cur]:
                if nxt not in depth:
                    depth[nxt] = depth[cur] + 1
                    queue.append(nxt)
        max_depth = max(depth.values())
        deepest_id = self.rng.choice([rid for rid, d in depth.items() if d == max_depth])
        boss_room = add_room("Boss Chamber", nb.boss.chamber)
        boss_room.connects_to.append(deepest_id)
        next(r for r in rooms if r.id == deepest_id).connects_to.append(boss_room.id)

        # A handful of random encounters happen in transit, not inside a fixed room.
        edges = {tuple(sorted((r.id, other))) for r in rooms for other in r.connects_to}
        encounter_ct = min(1 if self.size == "small" else 2, len(edges))
        # sorted(), not list(): a set of string tuples iterates in hash order, which varies
        # per process, so sampling the raw set made --seed give a different map every run.
        corridor_encounters = [(a, b, self.rng.choice(RANDOM_ENCOUNTERS))
                                for a, b in self.rng.sample(sorted(edges), encounter_ct)]

        return rooms, corridor_encounters

    def make_crossings(self, nbhds: List["Neighborhood"]) -> None:
        """Where each neighborhood crosses into the ones beside it: a room on each
        side of every edge two of them share. A neighborhood's Entrance is its
        crossing from the neighbor nearer the floor's entry, the way crawlers
        come in; the rest are its ordinary rooms, a different one for each
        neighbor while there are enough.

        Drawn from a stream of their own, so that a floor generated before
        crossings were kept comes out the same, with its crossings added."""
        rng = random.Random(f"floor{self.floor}|{self.seed}|crossings")
        by_pos = {(nb.row, nb.col): nb for nb in nbhds}

        def beside(nb):
            return [by_pos[(nb.row + dr, nb.col + dc)] for dr, dc in COMPASS4
                    if (nb.row + dr, nb.col + dc) in by_pos]

        # The way in: the first neighbor, north, south, west, east, a step nearer
        # the entry. The entry neighborhood's own Entrance is where the floor starts.
        way_in = {nb.label: next((o.label for o in beside(nb) if o.distance < nb.distance), None)
                  for nb in nbhds}
        used = {nb.label: set() for nb in nbhds}

        def door(nb, other):
            if way_in[nb.label] == other.label:
                return nb.rooms[0].id
            plain = [r.id for r in nb.rooms if r.kind not in NO_CROSSING and r.kind != "Entrance"]
            fresh = [rid for rid in plain if rid not in used[nb.label]]
            rid = rng.choice(fresh or plain) if plain else nb.rooms[0].id
            used[nb.label].add(rid)
            return rid

        for nb in nbhds:
            for other in beside(nb):
                if (other.row, other.col) > (nb.row, nb.col):     # each shared edge once
                    here, there = door(nb, other), door(other, nb)
                    nb.crossings.append((here, there))
                    other.crossings.append((there, here))
        for nb in nbhds:
            # North, south, west, east, the order the write-up and the map give them.
            order = {other.label: k for k, other in enumerate(beside(nb))}
            owner = {r.id: o.label for o in beside(nb) for r in o.rooms}
            nb.crossings.sort(key=lambda c: order[owner[c[1]]])

    def make_chamber_ways(self, nbhds, borough_bosses, city_bosses, top_boss) -> None:
        """Each neighborhood's way into the boss chambers at its corners: one of
        its ordinary rooms, another than its crossings while there are enough.
        A stream of their own again, so nothing else on the floor moves."""
        rng = random.Random(f"floor{self.floor}|{self.seed}|chambers")
        for nb in nbhds:
            taken = {h for h, _ in nb.crossings}
            plain = [r.id for r in nb.rooms if r.kind not in NO_CROSSING and r.kind != "Entrance"]
            for tier, corner in chamber_corners(nb, self.grid, borough_bosses, city_bosses, top_boss):
                fresh = [rid for rid in plain if rid not in taken]
                rid = rng.choice(fresh or plain) if plain else nb.rooms[0].id
                taken.add(rid)
                nb.chamber_ways.append((rid, tier, corner))

    # -- assembly ------------------------------------------------------------

    def build(self) -> Floor:
        n = self.grid
        cells = [(r, c) for r in range(n) for c in range(n)]
        guildmaster_form = MORDECAI_FORMS.get(str(self.floor), "a local guildmaster")

        # Entry point: random edge cell (or the only cell).
        edges = [(r, c) for r, c in cells if r in (0, n - 1) or c in (0, n - 1)]
        entry = self.rng.choice(edges)
        max_dist = max(abs(r - entry[0]) + abs(c - entry[1]) for r, c in cells)

        k = n // 2       # boroughs are 2x2 blocks of neighborhoods, arranged k x k
        c_side = n // 4  # cities are 2x2 blocks of boroughs, arranged c_side x c_side
        nbhds: List[Neighborhood] = []
        for i, (r, c) in enumerate(cells):
            dist = abs(r - entry[0]) + abs(c - entry[1])
            borough = block_label(r // 2, c // 2, k, "Borough") if k >= 1 else None
            city = block_label(r // 4, c // 4, c_side, "City") if c_side >= 1 else None
            mob = self.make_mob()
            lr = self.level_range(dist, max_dist)
            boss = self.make_boss("neighborhood", mob, lr[1])
            tier_idx = min(len(LOOT_BOX_TIERS) - 1, dist + self.rng.randint(0, 1))
            nbhds.append(Neighborhood(
                idx=i, label=grid_label(i), name=self.nbhd_name(),
                row=r, col=c, borough=borough, city=city, mob=mob, level_range=lr,
                boss=boss, loot=self.loot_deck.draw(),
                safe_rooms=self.rng.randint(*self.cfg["safe_rooms"]),
                tutorial_guild=self.rng.random() < self.cfg["guild_chance"],
                feature=self.feature_deck.draw(),
                distance=dist, is_entry=(r, c) == entry,
                loot_tier=LOOT_BOX_TIERS[tier_idx],
            ))

        # Hidden stairwells, spread across distinct neighborhoods when possible.
        pool = nbhds[:]
        self.rng.shuffle(pool)
        spots = self.rng.sample(HIDDEN_STAIR_SPOTS, self.hidden)
        for hs_i in range(self.hidden):
            pool[hs_i % len(pool)].hidden_stairs.append(spots[hs_i])

        # Borough bosses. Not every borough necessarily gets one — see --borough-boss-rate.
        borough_bosses = {}
        if n >= 2:
            names = sorted({nb.borough for nb in nbhds})
            for bname in names:
                if self.rng.random() >= self.borough_boss_rate:
                    continue
                members = [nb for nb in nbhds if nb.borough == bname]
                top = max(nb.level_range[1] for nb in members)
                mob = self.rng.choice(members).mob
                borough_bosses[bname] = self.make_boss("borough", mob, top)

        # City bosses: one per city, always (bosses cap at city tier within a city — huge+
        # sizes add more cities, not a bigger city boss).
        city_bosses = {}
        if n >= 4:
            for cname in sorted({nb.city for nb in nbhds}):
                members = [nb for nb in nbhds if nb.city == cname]
                top = max(nb.level_range[1] for nb in members)
                mob = self.rng.choice(members).mob
                city_bosses[cname] = self.make_boss("city", mob, top)

        # Top-tier boss (County/State/Country/Continent): one overseeing every City Boss,
        # only when there's more than one city to oversee.
        top_boss = None
        top_tier_name = TOP_TIER_NAME.get(self.size, "")
        if c_side >= 2:
            top = max(nb.level_range[1] for nb in nbhds)
            top_boss = self.make_boss("top", self.rng.choice(nbhds).mob, top)

        janitor = self.make_mob()
        janitor.quirk = self.rng.choice(JANITOR_MECHANICS)
        janitor.description = "Janitor mob. " + janitor.description

        for nb in nbhds:
            nb.rooms, nb.corridor_encounters = self.make_rooms(nb, guildmaster_form)
        self.make_crossings(nbhds)
        self.make_chamber_ways(nbhds, borough_bosses, city_bosses, top_boss)

        days = self.days_override or self.rng.randint(*self.cfg["days"])
        title = {"small": "Neighborhood", "medium": "Borough", "large": "City"}.get(
            self.size, TOP_TIER_NAME.get(self.size, "City"))
        floor_name = f"The {self.rng.choice(NBHD_ADJ)} {title}"

        elite_host = self.rng.choice(nbhds)
        elite = Elite(
            name=f"{self.rng.choice(BOSS_FIRST)} {self.rng.choice(ELITE_TITLE)}",
            show=self.rng.choice(ELITE_SHOW).format(
                noun=singular(elite_host.mob.noun), adj=self.rng.choice(NBHD_ADJ)),
            form=self.rng.choice(ELITE_FORM).format(race=singular(elite_host.mob.noun).lower()),
            plot_armor=self.rng.choice(PLOT_ARMOR),
            settlement=elite_host.name, region=floor_name)


        return Floor(
            number=self.floor, size=self.size, name=floor_name, days=days,
            janitor=janitor, janitor_level=self.rng.randint(*self.cfg["janitor_level"]),
            storyline=self.rng.choice(STORYLINES), grid=n, neighborhoods=nbhds,
            borough_bosses=borough_bosses, city_bosses=city_bosses,
            top_boss=top_boss, top_tier_name=top_tier_name,
            scaling=self.scaling, seed=self.seed,
            elite=elite,
            collapse_note=self.rng.choice(COLLAPSE_NOTES),
            guildmaster_form=guildmaster_form,
            guildmaster_blurb=self.rng.choice(TUTORIAL_GUILD_BLURB),
        )

# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

def night_threat(entry) -> Tuple[str, str]:
    """A night-threat line, and the shift its region still needs a mob for.

    Plain strings are the common case: one mob holds the region around the clock
    and behaves differently after dark. An entry written as [text, "day"] or
    [text, "night"] means the listed mob only holds half the cycle, and the tag
    names the half that is left over. "Dormant by day" needs a daylight mob; a
    region whose real predator comes out at night needs that predator. One of
    these used to end with "(roll a second mob)", which is a generator telling
    the table to do its job for it."""
    if isinstance(entry, (list, tuple)):
        return entry[0], entry[1]
    return entry, ""


def boss_box(tier: str, floor: int) -> str:
    """The Boss Box a boss drops: a base by boss tier, a step for how deep the floor
    is, capped short of Celestial. Worked out at render time from what the boss
    already is, so it draws nothing from any rng and moves no map."""
    bb = LOOT_BOXES["boss_box"]
    idx = min(bb["base"].get(tier, 0) + bb["depth"].get(str(floor), 0), bb["cap"])
    return f"{LOOT_BOX_TIERS[idx]} Boss Box"


def box_types_for(floor: int) -> List[dict]:
    """Box types that exist by this floor. Sponsors arrive on Floor 4, and with
    them Benefactor boxes; the leaderboard arrives there too, and Bounty boxes."""
    return [t for t in LOOT_BOXES["types"] if t["from_floor"] <= floor]


def _fit_kind(pool: str) -> str:
    """Which enchantment deck an item draws from. A weapon takes "on a hit"
    effects, worn gear takes equipment effects, and a scroll or a wand takes only
    the ones that read on anything. A leather jacket that "deals extra damage to
    undead" is what happens without this."""
    return "+".join(LOOT_BOXES["effect_kinds"].get(pool, ["any"]))


# Plain pools (potions, tools, explosives, oddities) take no enchantment, so they
# scale by band instead: a Celestial box does not hold a ten-foot pole.
LOOT_BANDS = {"Bronze": "low", "Silver": "low", "Gold": "mid", "Platinum": "mid",
              "Legendary": "high", "Celestial": "high"}

_BOX_RE = re.compile(r"\b(" + "|".join(LOOT_BOX_TIERS) +
                     r")\s+((?:[A-Z][\w']*\s+)*?[A-Z][\w']*)\s+Box\b")


def find_box_type(name: str) -> dict:
    """A box type by name, case-insensitively.

    A name the bank does not know is still a box: achievements name their own
    after whatever earned them, so "Podiatrist" is a perfectly good box type. It
    opens from the Adventurer pools and keeps the name it was given."""
    wanted = name.strip().lower()
    for t in LOOT_BOXES["types"] + LOOT_BOXES["themed_types"]:
        if t["name"].lower() == wanted:
            return t
    base = next(t for t in LOOT_BOXES["types"] if t["name"] == "Adventurer")
    return {"name": cap_words(name.strip()), "pools": base["pools"],
            "earned": "an achievement of its own", "unknown": True}


def parse_box(text: str) -> Tuple[str, dict]:
    """Read a box the way a DM would write it, or paste it off a write-up:
    "a Silver Boss Box", "Silver Boss", "gold weapon box". Returns (tier, type).
    Raises MapgenError when there is no tier to read."""
    words = text.strip().rstrip(".").split()
    if words and words[0].lower() in ("a", "an", "the"):
        words = words[1:]
    if words and words[-1].lower() == "box":
        words = words[:-1]
    tiers = {t.lower(): t for t in LOOT_BOX_TIERS}
    if len(words) < 2 or words[0].lower() not in tiers:
        raise MapgenError(f"cannot read a box from {text!r}: expected a tier "
                          f"({', '.join(LOOT_BOX_TIERS)}) then a type, "
                          f"as in \"Silver Boss\" or \"a Gold Weapon Box\"")
    return tiers[words[0].lower()], find_box_type(" ".join(words[1:]))


@dataclass
class OpenedBox:
    tier: str                  # what the label says
    box_type: str
    opened_at: str             # what the contents were rolled at
    items: List[str]
    note: str = ""
    gold: int = 0              # none on Floor 1
    floor: int = 1
    item_tiers: List[str] = field(default_factory=list)   # one per item, headline first
    outcome: str = ""          # a Fan box's vote: good, neutral or bad
    threat: str = ""           # what a Benefactor box was prepared for
    sponsor_note: str = ""     # who sent a Benefactor box, and what they said
    # The kind of each item, for pricing; "" for something no shop would buy.
    item_pools: List[str] = field(default_factory=list)

    @property
    def label(self) -> str:
        return f"{self.tier} {self.box_type} Box"

    def sale_value(self) -> int:
        """What a general store would pay for everything in the box, before
        Charisma. Nothing before the Third Floor, where shops open."""
        if self.floor < SHOP_RULES["from_floor"]:
            return 0
        total = sum(store_pays(t, p, self.floor)
                    for t, p in zip(self.item_tiers, self.item_pools) if p)
        # Rounded like the prices it adds up: "about 14,342" is false precision.
        return _two_figures(total) if total else 0

    def markdown(self) -> str:
        """The box on one line, its items grouped under the tier each rolled at:
        a plain potion or tool says nothing about its own tier, and a DM handing
        it out needs to know. A Fan box groups under the vote instead."""
        note = f" *({self.note})*" if self.note else ""
        if self.outcome:
            head = self.outcome.title()
            if self.outcome == "good":
                head += f", {self.opened_at}"
            body = f"{head}: " + "; ".join(self.items)
        elif self.item_tiers:
            groups = {}
            for tier, item in zip(self.item_tiers, self.items):
                groups.setdefault(tier, []).append(item)
            body = ". ".join(f"{tier}: " + "; ".join(items) for tier, items in groups.items())
        else:
            body = "; ".join(self.items)           # a bounty, not a set of items
        gold = f". **{self.gold:,} gold**" if self.gold else ""
        worth = self.sale_value()
        sale = f" A general store would pay about {worth:,} gold for the lot." if worth else ""
        # The sponsor's note goes last: it ends in a quote with its own stop.
        sponsor = f" {self.sponsor_note}" if self.sponsor_note else ""
        return f"- **{self.label}**{note} — {body}{gold}.{sale}{sponsor}"


def benefactor_threats() -> List[str]:
    """The threats a sponsor can prepare a Benefactor box for, in bank order."""
    return list(LOOT_BOXES["benefactor"]["threats"])


@dataclass
class ThreatSign:
    threat: str            # a key find_threat accepts
    label: str
    count: int             # how many lines of the floor point at it
    example: str           # one of them, trimmed around the word that matched


# Sections every floor carries whatever is on it. Scanning them would find the same
# threats everywhere -- the loot section lists all twelve by name.
_SHARED_SECTIONS = ("## Other Crawlers", "## Achievements", "## Bestiary",
                    "## What's Switched On", "## Shops and Prices", "## Loot Boxes",
                    "## Crawler Stats", "## Combat")


def floor_body(markdown: str) -> str:
    """A write-up cut off before the first section every floor shares."""
    cut = len(markdown)
    for head in _SHARED_SECTIONS:
        at = markdown.find("\n" + head)
        if at != -1:
            cut = min(cut, at)
    return markdown[:cut]


def _threat_patterns() -> dict:
    """One pattern per threat. Kept for callers that want to look at a single one."""
    return {key: re.compile(r"\b(?:" + "|".join(re.escape(w) for w in t["signs"]) + r")\b",
                            re.IGNORECASE)
            for key, t in LOOT_BOXES["benefactor"]["threats"].items()}


_WORD = re.compile(r"\w+")


def _sign_index():
    """Which threats each sign belongs to, and a pattern for the few signs that
    are more than one word.

    Single words are looked up in a dict, one token at a time. A regex of all
    250-odd signs tries every one of them at every character, and running one
    pattern per threat over every line made the scan as slow as building the
    floor. Tokens split on \\w+, which is exactly where the old \\b boundaries
    fell, so "Rot-Touched" still yields "rot"."""
    owners = {}
    for key, t in LOOT_BOXES["benefactor"]["threats"].items():
        for word in t["signs"]:
            owners.setdefault(word.lower(), []).append(key)
    phrases = sorted((w for w in owners if not _WORD.fullmatch(w)), key=len, reverse=True)
    phrase_re = (re.compile(r"\b(?:" + "|".join(re.escape(p) for p in phrases) + r")\b",
                            re.IGNORECASE) if phrases else None)
    return owners, phrase_re


_BOND_TAIL = re.compile(r" Bonds?: [^.]*[.]")


def threat_suggestions(text: str, top: int = 3) -> List[ThreatSign]:
    """The threats a floor's own text points to, strongest first.

    Counts lines rather than words, so a boss whose mechanic says "fire" three
    times is one sign, and a floor with fire in four different places is four.
    Pass a floor's body (floor_body) rather than its whole write-up. Nothing here
    is rolled: the same floor always suggests the same threats."""
    threats = LOOT_BOXES["benefactor"]["threats"]
    owners, phrase_re = _sign_index()
    hits = {key: [] for key in threats}
    in_code = in_layout = in_mayor = in_puzzle = False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
            continue
        if line.startswith("## "):
            # The layout says where each place is, not what is there: a river
            # crossing six cells is one river, told of in the cells' own sections.
            # Nor do Floor 8's totem bonds: Tide and Ember are marks on a card,
            # told of once for every creature that carries them.
            in_layout = line.strip() in ("## Layout", "## Totem Synergies")
        # A mayor is who runs a town, not what the floor throws at a party: one
        # who once turned back a flood is no sign of deep water.
        in_mayor = line.startswith("- **Mayor:**") or (in_mayor and line.startswith("  "))
        # Nor is a hunter's gear: an enchantment names what it is good against,
        # not what the floor holds.
        gear = line.lstrip().startswith(("- Gear: ", "- Smuggled in: "))
        # Nor a Floor 7 puzzle gate's question, or its note: a joke about the
        # galaxy, not what the floor holds.
        in_puzzle = "A puzzle gate:" in line or (in_puzzle and line.startswith("    "))
        if in_code or in_layout or in_mayor or gear or in_puzzle or not line.strip():
            continue
        line = _BOND_TAIL.sub("", line)             # a card's bonds, on its creature's line
        found = {}                                  # threat -> its matches on this line
        matches = [m for m in _WORD.finditer(line) if m.group(0).lower() in owners]
        if phrase_re is not None:
            matches += list(phrase_re.finditer(line))
        matches.sort(key=lambda m: m.start())
        for m in matches:
            if _inside_a_name(line, m):
                continue
            for key in owners[m.group(0).lower()]:
                found.setdefault(key, []).append(m)
        for key, ms in found.items():
            hits[key].append((len(ms), line, ms[0].start(), ms[0].end()))
    # One stray word is not a theme; it takes a few to mean the floor is about it.
    least = LOOT_BOXES["benefactor"]["min_signs"]
    ranked = sorted((k for k in threats if len(hits[k]) >= least),
                    key=lambda k: (-len(hits[k]), k))
    out = []
    for key in ranked[:top]:
        # The example is the line that says it most, which tends to be the most
        # specific one: a hazard spelled out rather than a map key's "~ = river".
        _, line, start, end = max(hits[key], key=lambda h: h[0])
        out.append(ThreatSign(key, threats[key]["label"], len(hits[key]),
                              _excerpt(line, start, end)))
    return out


_NAME_WORD = re.compile(r"[A-Z][\w'’-]*")


def _inside_a_name(line: str, m) -> bool:
    """A capitalised match straight after another capitalised word is part of a
    name: the warlord Peregrine Ember, the boss The Burning Goblin, the Ossuary
    Water Tower. Those say nothing about the floor. One after a label or a comma
    -- "Mob: Fire Changelings", "Air, Land, Sea" -- still counts.

    Only the one word before the match is looked at. Searching the whole start
    of the line for it, as a regex anchored at the end does, made the scan as
    slow as building the floor."""
    if not m.group(0)[0].isupper():
        return False
    before = line[:m.start()]
    if not before[-1:].isspace():
        return False
    words = before.split()
    return bool(words) and bool(_NAME_WORD.fullmatch(words[-1]))


def _excerpt(line: str, start: int, end: int, width: int = 48) -> str:
    """The words around a match, without the line's markdown."""
    lo, hi = max(0, start - width), min(len(line), end + width)
    snippet = line[lo:hi]
    # Headings and list markers are layout, not evidence -- and a "###" inside a
    # table cell reads as a stray heading.
    snippet = re.sub(r"[*_`]", "", snippet).lstrip("# ").strip(" -|")
    snippet = re.sub(r"\s+", " ", snippet)
    return ("…" if lo > 0 else "") + snippet + ("…" if hi < len(line) else "")


def find_threat(name: str) -> str:
    """A threat key from what a DM typed: "fire", "Fire", or its label, "the
    undead". Raises MapgenError naming the choices when nothing matches."""
    wanted = name.strip().lower()
    for key, t in LOOT_BOXES["benefactor"]["threats"].items():
        if wanted in (key, t["label"].lower()):
            return key
    raise MapgenError(f"no threat called {name!r}; a sponsor can prepare for: "
                      + ", ".join(benefactor_threats()))


def fan_odds(liked: float) -> dict:
    """The audience votes twice. Two likes is good, two dislikes bad, a split
    neutral, so at 70% liked the odds are 49% good, 42% neutral and 9% bad, and
    only a crowd that loved it (100%) or hated it (0%) is ever certain."""
    if not 0 <= liked <= 100:
        raise MapgenError(f"how much the audience liked it is 0 to 100 (got {liked})")
    p = liked / 100
    return {"good": p * p, "neutral": 2 * p * (1 - p), "bad": (1 - p) * (1 - p)}


class LootRoller:
    """Opens loot boxes on demand, with no floor involved.

    Boxes are generated apart from the map so that what a floor suggests -- "a
    Silver Boss Box" -- is a suggestion: a DM can hand it out as it stands, or
    make it Gold, or make it a Weapon box, and only then roll it. The decks live
    as long as the roller does, so a session of rolls works through each bank
    before it repeats anything. Seeded, a roller reproduces its whole sequence."""

    def __init__(self, seed: Optional[int] = None, rng: Optional[random.Random] = None):
        self.seed = seed if seed is not None else random.randrange(1_000_000)
        # A floor dealing gear from these banks hands over a stream of its own.
        self.rng = rng or random.Random(f"boxes|{self.seed}")
        self._decks = {}

    def _deck(self, key: str, items) -> Deck:
        # Made on first use. The order decks are made in depends only on the order
        # of the rolls, so a seeded roller replays exactly.
        if key not in self._decks:
            self._decks[key] = Deck(self.rng, items)
        return self._decks[key]

    def _item(self, pool: str, quality: str) -> str:
        items = LOOT_BOXES["items"][pool]
        if isinstance(items, dict):
            band = LOOT_BANDS[quality]
            return self._deck(f"{pool}:{band}", items[band]).draw()
        return self._deck(pool, items).draw()

    def _effects(self, quality: str, pool: str, count: int) -> List[str]:
        kind = _fit_kind(pool)
        deck = self._deck(f"fx:{quality}:{kind}",
                          [text for text, fits in LOOT_BOXES["effects"][quality]
                           if fits in kind.split("+")])
        out = []
        while len(out) < count:                   # distinct even across a reshuffle
            effect = deck.draw()
            if effect not in out:
                out.append(effect)
        return out

    def _make(self, pool: str, quality: str, headline: bool,
              counter: Optional[str] = None) -> str:
        """One item from a pool, at a quality: enchanted if the pool takes it and
        the quality has any to give, named if it is a Legendary or Celestial
        headline. Plain pools draw from the quality's band instead. `counter` is
        a Benefactor box's threat counter, and takes one of the enchantment
        slots rather than adding one."""
        lb = LOOT_BOXES
        item = self._item(pool, quality)
        fx_count = lb["effects_per_item"][quality]
        if fx_count and pool in lb["enchantable"]:
            effects = self._effects(quality, pool, fx_count - (1 if counter else 0))
            if counter:
                effects = [counter] + effects
            item = f"{item} ({'; '.join(effects)})"
            if headline and quality in ("Legendary", "Celestial"):
                name = self._deck("first", BOSS_FIRST).draw()
                epithet = self._deck("epithet", lb["epithets"]).draw()
                item = f"**{name}'s {epithet}**, {item}"
        return item

    def _weighted_pool(self, pools: List[str]) -> str:
        """A pool picked in proportion to its size, so every item is equally likely."""
        sizes = []
        for p in pools:
            bank = LOOT_BOXES["items"][p]
            sizes.append(sum(map(len, bank.values())) if isinstance(bank, dict) else len(bank))
        return self.rng.choices(pools, weights=sizes)[0]

    def _lesser_pool(self, main_pool: str) -> str:
        """Which pool a lesser item comes from, by LOOT_BOXES["secondary"]: the
        main item's own pool 15% of the time, other equipment 35%, consumables 50%.

        Equipment leaves out the main item's pool, so a Weapon box reaches another
        weapon only through the 15% -- counted twice, it would be closer to 27%.
        Within a category a pool is picked in proportion to its size, so every
        item in it is equally likely and the 16 pairs of shoes do not turn up as
        often as the 50 weapons."""
        sec = LOOT_BOXES["secondary"]
        kinds = list(sec["weights"])
        kind = self.rng.choices(kinds, weights=[sec["weights"][k] for k in kinds])[0]
        if kind == "same":
            return main_pool
        pools = (sec["equip_pools"] if kind == "equip" else sec["consumable_pools"])
        pools = [p for p in pools if p != main_pool] or pools
        return self._weighted_pool(pools)

    def _gold(self, tier: str, floor: int) -> int:
        lb = LOOT_BOXES
        if floor < lb["gold"]["from_floor"]:
            return 0
        lo, hi = lb["gold"]["roll"]
        return self.rng.randint(lo, hi) * floor ** lb["gold"]["tier_power"][tier]

    def open(self, tier: str, box_type, floor: int = 1, *,
             threat: Optional[str] = None, liked: Optional[float] = None) -> OpenedBox:
        """Open one box. `box_type` is a type dict or a name; unknown names are
        achievement boxes and open from the Adventurer pools. `floor` sets the
        gold: none on Floor 1, then (1-10) x floor ^ tier.

        Exactly one item is at the box's tier, and it is of the box's type: a
        Celestial Weapon box is one god-tier weapon, not four. Every other item
        is lesser, and rolls its own tier from LOOT_BOXES["contents"] -- a
        Celestial box's three from Gold to Legendary, a Legendary box's two from
        Silver to Platinum, a Gold box's four from Bronze or Silver. A Benefactor
        box opens three tiers above its label, which is how the books put a
        Bronze one ahead of a Gold Adventurer box -- but the promotion stops at
        Legendary, and never demotes a box already above it.

        `threat` prepares a Benefactor box for what its sponsor can see coming;
        `liked` is how much the audience liked whatever earned a Fan box, 0-100.
        Each is ignored by every other type."""
        lb = LOOT_BOXES
        if isinstance(box_type, str):
            box_type = find_box_type(box_type)
        if tier not in LOOT_BOX_TIERS:
            raise MapgenError(f"{tier!r} is not a tier: {', '.join(LOOT_BOX_TIERS)}")
        if floor < 1:
            raise MapgenError(f"floor must be 1 or deeper (got {floor})")
        if box_type.get("special"):
            # A Bounty or Venison box is gold already: the bounty, not a roll.
            return OpenedBox(tier, box_type["name"], tier, [box_type["holds"]],
                             box_type.get("note", ""), floor=floor)
        if box_type["name"] == "Fan":
            return self._open_fan(tier, box_type, floor, 50 if liked is None else liked)
        idx = LOOT_BOX_TIERS.index(tier)
        benefactor = box_type["name"] == "Benefactor"
        if benefactor:
            cap = LOOT_BOX_TIERS.index(lb["benefactor_cap"])
            idx = max(idx, min(idx + lb["benefactor_bonus"], cap))
        top = LOOT_BOX_TIERS[idx]
        pools = box_type["pools"]
        enchantable = [p for p in pools if p in lb["enchantable"]]
        contents = lb["contents"][top]
        prepared = find_threat(threat) if (benefactor and threat) else None
        counters = lb["benefactor"]["threats"][prepared] if prepared else None

        # The headline comes from a pool that can carry the tier, so a Gold box
        # always shows it is Gold instead of turning out to be all rope.
        lead = enchantable if enchantable and lb["effects_per_item"][top] else pools
        main_pool = self.rng.choice(lead)
        counter = None
        if counters and main_pool in lb["enchantable"]:
            band = LOOT_BANDS[top]
            counter = self._deck(f"counterfx:{prepared}:{band}",
                                 counters["effects"][band]).draw()
        items = [self._make(main_pool, top, headline=True, counter=counter)]
        tiers = [top]
        kinds = [main_pool]
        # Each lesser item rolls its own tier, evenly, from the box's list, and
        # its own kind: mostly support for the main item rather than more of it.
        # A prepared Benefactor box spends every lesser item on the threat: the
        # sponsor has seen what is coming and is not paying for anything else.
        lesser = []
        for _ in range(contents["extras"]):
            t = self.rng.choice(contents["extra_tiers"])
            if counters:
                band = LOOT_BANDS[t]
                item = self._deck(f"counter:{prepared}:{band}",
                                  counters["items"][band]).draw()
                # A counter is bought for one threat, so a shop prices it as an
                # oddity rather than as whatever it happens to look like.
                pool = "oddities"
            else:
                pool = self._lesser_pool(main_pool)
                item = self._make(pool, t, headline=False)
            lesser.append((t, item, pool))
        # Best first, so the line reads down the tiers; sorting after the rolls
        # changes nothing about what was rolled.
        lesser.sort(key=lambda entry: -LOOT_BOX_TIERS.index(entry[0]))
        tiers += [t for t, _, _ in lesser]
        items += [item for _, item, _ in lesser]
        kinds += [pool for _, _, pool in lesser]

        sponsor_note = ""
        if benefactor:
            sponsor = self._deck("sponsor", lb["benefactor"]["sponsors"]).draw()
            line = (self._deck(f"note:{prepared}", counters["notes"]).draw() if counters
                    else self._deck("note:any", lb["benefactor"]["untargeted_notes"]).draw())
            sponsor_note = f"From {sponsor}: \"{line}\""
        gold = self._gold(top, floor)
        note = box_type.get("note", "")
        if box_type.get("unknown"):
            note = "an achievement box; opened from the Adventurer pools"
        if prepared:
            note = (f"opened at {top}; prepared for {counters['label']}")
        return OpenedBox(tier, box_type["name"], top, items, note, gold=gold, floor=floor,
                         item_tiers=tiers, threat=prepared or "", sponsor_note=sponsor_note,
                         item_pools=kinds)

    def _open_fan(self, tier: str, box_type: dict, floor: int, liked: float) -> OpenedBox:
        """A Fan box is whatever the audience decided. Good is one useful thing at
        the box's tier; neutral is something harmless and probably at the
        crawler's expense; bad costs them, and costs more the bigger the box.
        Good and neutral boxes still carry the floor's gold; a bad one does not."""
        fan = LOOT_BOXES["fan"]
        odds = fan_odds(liked)
        outcome = self.rng.choices(list(odds), weights=list(odds.values()))[0]
        pool = ""                 # a joke or a punishment: nothing a shop would buy
        if outcome == "good":
            pool = self._weighted_pool(fan["good_pools"])
            item = self._make(pool, tier, headline=True)
        elif outcome == "neutral":
            item = self._deck("fan:neutral", fan["neutral"]).draw()
        else:
            band = LOOT_BANDS[tier]
            item = self._deck(f"fan:bad:{band}", fan["bad"][band]).draw()
        gold = 0 if outcome == "bad" else self._gold(tier, floor)
        note = (f"{liked:g}% liked it: {odds['good']:.0%} good, {odds['neutral']:.0%} "
                f"neutral, {odds['bad']:.0%} bad")
        return OpenedBox(tier, box_type["name"], tier, [item], note, gold=gold, floor=floor,
                         item_tiers=[tier], outcome=outcome, item_pools=[pool])

    def open_text(self, text: str, floor: int = 1, *, threat: Optional[str] = None,
                  liked: Optional[float] = None) -> OpenedBox:
        """Open a box written the way a write-up names it: "a Silver Boss Box"."""
        tier, box_type = parse_box(text)
        return self.open(tier, box_type, floor, threat=threat, liked=liked)


@dataclass
class BoxSuggestion:
    tier: str
    box_type: str
    kind: str          # what hands it out: "neighborhood boss", "quest", "achievement"
    source: str        # which one

    @property
    def label(self) -> str:
        return f"{self.tier} {self.box_type} Box"


def floor_bosses(fl) -> List[Boss]:
    """Every boss on a floor, wherever that floor keeps it."""
    out = []
    for attr in ("neighborhoods", "cells"):
        out += [c.boss for c in getattr(fl, attr, None) or [] if getattr(c, "boss", None)]
    for h in fl.hubs if isinstance(fl, Floor7) else []:            # floor 7
        out += [t.boss for t in h.tubes if t.boss]
    for group in ("borough_bosses", "city_bosses"):
        out += list((getattr(fl, group, None) or {}).values())
    for q in getattr(fl, "quadrants", None) or []:
        if getattr(q, "castle", None):
            out += [q.castle.boss] + q.castle.guardians
    for attr in ("top_boss", "boss"):
        if getattr(fl, attr, None):
            out.append(getattr(fl, attr))
    return out


def floor_box_suggestions(fl) -> List[BoxSuggestion]:
    """The boxes a floor itself names: what each boss drops, what each quest pays,
    what each achievement listed on it awards. These are what the write-up hands
    a DM as starting points; nothing about them is rolled."""
    out = []
    for b in floor_bosses(fl):
        tier = boss_box(b.tier, fl.number).split()[0]
        out.append(BoxSuggestion(tier, "Boss", f"{b.tier} boss", b.name))
    for cell in getattr(fl, "cells", None) or []:
        for q in getattr(cell, "quests", None) or []:
            m = _BOX_RE.search(q.reward)
            if m:
                out.append(BoxSuggestion(m.group(1), m.group(2), "quest",
                                         f"{q.title}, {cell.name}"))
    # Floor 4 keeps its station quests on the floor, and a quest on every named
    # train.
    for q in getattr(fl, "quests", None) or []:
        m = _BOX_RE.search(q.reward)
        if m:
            out.append(BoxSuggestion(m.group(1), m.group(2), "quest", q.title))
    for t in getattr(fl, "named", None) or []:
        quest = getattr(t, "quest", None)
        m = quest and _BOX_RE.search(quest["reward"])
        if m:
            out.append(BoxSuggestion(m.group(1), m.group(2), "quest",
                                     f"{quest['title']}, {t.name}"))
    if getattr(fl, "neighborhoods", None):           # floors 1 and 2 list them
        achievements = ACHIEVEMENTS
    else:                                            # and floor 4 its own
        achievements = getattr(fl, "achievements", None) or []
    for name, _, reward in achievements:
        m = _BOX_RE.search(reward)
        if m:
            out.append(BoxSuggestion(m.group(1), m.group(2), "achievement", name))
    return out


def loot_box_section(fl, body: str = "") -> List[str]:
    """Loot boxes on this floor: the rules, the tiers, the types that exist yet,
    and the boxes the floor itself names as suggestions. Nothing here is rolled:
    a box is opened apart from the floor, after a DM has decided what it is."""
    floor = fl.number
    lb = LOOT_BOXES
    o = ["## Loot Boxes", ""]
    o += [f"- {rule}" for rule in lb["rules"]]
    o.append("")
    if getattr(fl, "neighborhoods", None):
        o.append("Neighborhoods farther from the entry skew toward higher tiers; each one "
                 "lists the tier its own boxes run at.")
        o.append("")
    gold = lb["gold"]
    with_gold = floor >= gold["from_floor"]
    if with_gold:
        o.append(f"| Tier | Items | Gold on Floor {floor} | What it holds |")
        o.append("|---|---:|---:|---|")
    else:
        o.append("| Tier | Items | What it holds |")
        o.append("|---|---:|---|")
    lo, hi = gold["roll"]
    for tier, desc in lb["tier_guide"]:
        n = 1 + lb["contents"][tier]["extras"]
        if with_gold:
            scale = floor ** gold["tier_power"][tier]
            o.append(f"| {tier} | {n} | {lo * scale:,}–{hi * scale:,} | {desc} |")
        else:
            o.append(f"| {tier} | {n} | {desc} |")
    o.append("")
    if not with_gold:
        o.append(f"Boxes hold no gold until Floor {gold['from_floor']}.")
        o.append("")
    o.append("| Box | Earned for |")
    o.append("|---|---|")
    for t in box_types_for(floor):
        note = f" ({t['note']})" if t.get("note") else ""
        o.append(f"| {t['name']} | {t['earned']}{note} |")
    o.append("")
    later = [t for t in lb["types"] if t["from_floor"] > floor]
    if later:
        o.append("Not on this floor yet: " + ", ".join(
            f"{t['name']} (from Floor {t['from_floor']})" for t in later) + ".")
        o.append("")

    suggestions = floor_box_suggestions(fl)
    if suggestions:
        o.append("### What this floor hands out")
        o.append("")
        o.append("Every box this write-up names, grouped. Treat them as suggestions: "
                 "hand one out as it stands, or change its tier or type first.")
        o.append("")
        o.append("| Box | How many | From |")
        o.append("|---|---:|---|")
        groups = {}
        for sg in suggestions:
            key = (LOOT_BOX_TIERS.index(sg.tier), sg.label, sg.kind)
            groups.setdefault(key, []).append(sg)
        for (_, label, kind), members in sorted(groups.items()):
            src = (f"{kind}: {members[0].source}" if len(members) == 1
                   else f"{len(members)} {kind}{'es' if kind.endswith('s') else 's'}")
            o.append(f"| {label} | {len(members)} | {src} |")
        o.append("")

    benefactor_from = next(t for t in lb["types"] if t["name"] == "Benefactor")["from_floor"]
    threats = threat_suggestions(body) if floor >= benefactor_from else []
    if threats:
        o.append("### What a sponsor would see coming")
        o.append("")
        o.append("The threats this floor's own bosses, mobs and hazards point to, "
                 "strongest first. A sponsor watching would prepare a Benefactor box for "
                 "one of them; pick whichever fits what the party is about to walk into.")
        o.append("")
        o.append("| Prepare for | Signs | For example |")
        o.append("|---|---:|---|")
        for t in threats:
            o.append(f"| `--for {t.threat}` ({t.label}) | {t.count} | {t.example.replace('|', '/')} |")
        o.append("")

    o.append("### Opening a box")
    o.append("")
    o.append("Boxes are rolled on their own, not with the floor, so a DM decides what "
             "a box is before anything is in it, and rolling one never changes the map. "
             "Paste any box from this write-up, as written or edited:")
    o.append("")
    o.append("```")
    o.append(f'python dcc_mapgen.py --open-box "a Silver Boss Box" --floor {floor}')
    o.append(f'python dcc_mapgen.py --open-box "Gold Weapon" --count 3 --floor {floor}')
    if floor >= next(t for t in lb["types"] if t["name"] == "Benefactor")["from_floor"]:
        lead = threats[0].threat if threats else "fire"
        o.append(f'python dcc_mapgen.py --open-box "Gold Benefactor" --for {lead} --floor {floor}')
    o.append(f'python dcc_mapgen.py --open-box "Silver Fan" --liked 70 --floor {floor}')
    o.append("```")
    o.append("")
    o.append("A Fan box is the audience's call: `--liked` is how much they liked whatever "
             "earned it, and sets the odds of a good, neutral or bad box. A Benefactor box "
             "can be prepared with `--for` for what its sponsor can see coming: "
             + ", ".join(benefactor_threats()) + ".")
    o.append("")
    o.append("`--floor` sets the gold, so keep it matching the floor the box was earned on. "
             "In the desktop app, the **Loot Boxes** tab lists this floor's boxes to "
             "start from and fills in the floor. Boxes opened together, or in one app "
             "session, work through the whole bank before repeating an item.")
    o.append("")
    return o


def _mana_regen_for(score: int) -> str:
    """The regeneration row that applies at a score, which is the last row at or
    below it -- the table is sparse on purpose."""
    best = CRAWLER_STATS["mana_regen"][0][1]
    for at, text in CRAWLER_STATS["mana_regen"]:
        if score >= at:
            best = text
    return best


def systems_on(floor: int) -> List[dict]:
    """Every system on for this floor: switched on here or earlier, not yet
    switched off, and not something that only happened on an earlier floor."""
    return [s for s in SYSTEMS if s["from"] <= floor
            and floor <= s.get("until", 99) and not (s.get("once") and s["from"] < floor)]


def systems_section(floor: int) -> List[str]:
    """What's switched on: the dungeon's systems arrive a floor at a time, and a
    DM running Floor 6 should not have to remember which floor brought guilds."""
    new = [s for s in SYSTEMS if s["from"] == floor]
    off = [s for s in SYSTEMS if s.get("until") == floor - 1]
    still = [s for s in systems_on(floor) if s["from"] < floor]
    upcoming = [s for s in SYSTEMS if s["from"] == floor + 1]
    # Names are kept in sentence case for the lists ("the HUD, gold, Game
    # Guides"), and capitalized where one starts a bullet.
    def head(s):
        return s["name"][0].upper() + s["name"][1:]

    o = ["## What's Switched On", "",
         "The dungeon's systems arrive a floor at a time, and a few go away again.", ""]
    if new:
        o += [f"**New on Floor {floor}:**", ""]
        o += [f"- **{head(s)}:** {s['text']}." for s in new]
        o.append("")
    if off:
        o += ["**Switched off:**", ""]
        o += [f"- **{head(s)}:** {s['off']}." for s in off]
        o.append("")
    if still:
        o += ["**Still on from earlier floors:**", ""]
        for f in sorted({s["from"] for s in still}):
            names = [s["name"] for s in still if s["from"] == f]
            o.append(f"- Floor {f}: {', '.join(names)}.")
        o.append("")
    if upcoming and floor + 1 in FLOORS:
        o.append(f"**Next floor:** {', '.join(s['name'] for s in upcoming)}.")
        o.append("")
    return o


# -- shops and prices -------------------------------------------------------------

def _two_figures(x: float) -> int:
    """A price as a shop would mark it: two significant figures, never under 1."""
    return max(1, int(round(float(f"{x:.2g}"))))


def _kind(pool: str) -> dict:
    return next(k for k in SHOP_RULES["kinds"] if k["pool"] == pool)


def list_price(tier: str, pool: str, floor: int) -> int:
    """What a specialist charges for an item of this tier and kind on this floor:
    about the gold in a box of the same tier, so an item found is worth about the
    gold it could have been."""
    power = LOOT_BOXES["gold"]["tier_power"][tier]
    return _two_figures(SHOP_RULES["base"] * _kind(pool)["mult"] * floor ** power)


def store_pays(tier: str, pool: str, floor: int) -> int:
    """What a general store pays a crawler for one, before Charisma."""
    return _two_figures(list_price(tier, pool, floor) * SHOP_RULES["general_pays"])


def shop_purse(floor: int) -> int:
    p = SHOP_RULES["purse"]
    return _two_figures(p["per"] * floor ** p["power"])


def bed_price(floor: int) -> int:
    b = SHOP_RULES["bed"]
    return _two_figures(b["per"] * floor ** b["power"])


def shopkeeper_levels(floor: int) -> Tuple[int, int]:
    k = SHOP_RULES["shopkeeper_level"]
    lo = max(1, k["per_floor"] * floor + _CREW["shift"])     # they move with the floor's levels
    return lo, lo + k["spread"]


def shops_section(floor: int) -> List[str]:
    """Where to buy, where to sell, and what things cost on this floor. Nothing
    before the Third Floor, where marketplaces open."""
    s = SHOP_RULES
    if floor < s["from_floor"]:
        return []
    knobs = CRAWLER_STATS["knobs"]
    lo, hi = shopkeeper_levels(floor)
    specialists = list(dict.fromkeys(k["shop"] for k in s["kinds"]))
    tiers = LOOT_BOX_TIERS
    o = ["## Shops and Prices", "",
         f"Marketplaces open on the Third Floor. These are Floor {floor}'s prices; "
         f"everything costs more a floor down, the same way the gold in a loot box "
         f"grows.", "",
         f"- **General stores** are everywhere and will buy anything, but they sell at "
         f"{_COUNT_WORD.get(s['general_markup'], s['general_markup'])} times a "
         f"specialist's price. Sell to them; buy elsewhere.",
         f"- **Specialists** ({', '.join(specialists)}) are only in settlements. They "
         f"sell at list price and do not buy from crawlers.",
         f"- **Selling:** a general store pays {s['general_pays']:.0%} of list, out of a "
         f"purse of {shop_purse(floor):,} gold on this floor that refills overnight. An "
         f"empty purse buys nothing.",
         f"- **Charisma:** each point takes {knobs['discount_per']}% off what a crawler "
         f"pays and adds {knobs['discount_per']}% to what a store pays them, up to "
         f"{knobs['discount_cap']}%.",
         f"- **Shopkeepers** here are level {lo}–{hi}. They cannot lie about an item, "
         f"but they exaggerate; a crawler whose Charisma is higher than the shopkeeper's "
         f"level hears it straight.", "",
         f"**List prices on Floor {floor}**, in gold, as a specialist charges them. An "
         f"item's tier is the one it rolled in its box.", "",
         "| Kind | Sold by | " + " | ".join(tiers) + " |",
         "| --- | --- | " + " | ".join("---:" for _ in tiers) + " |"]
    for k in s["kinds"]:
        o.append(f"| {k['name']} | {k['shop']} | "
                 + " | ".join(f"{list_price(t, k['pool'], floor):,}" for t in tiers) + " |")
    o += ["", "**Services:**", "",
          f"- A bed in a safe room: {bed_price(floor):,} gold a night (free on the first "
          f"two floors)."]
    o += [f"- {sv['what']}: {sv['price']}." for sv in s["services"] if sv["from"] <= floor]
    o.append("")
    return o


# -- the bestiary: mobs statted from their level ----------------------------------

STAT_ORDER = ("STR", "DEX", "CON", "INT", "CHA")


# ===========================================================================
# COMBAT
# The table's house rules for a hit, from COMBAT in data/common.json: a mob's
# dice by its tier, a crawler's weapon or spell by the milestone multiplier.
# The Bestiary's hits and the Combat section's tables are both worked out from
# it, so they cannot disagree. Every division rounds down, as the rules say.
# ===========================================================================

def combat_mult(level: int) -> int:
    """The milestone multiplier of a skill's or a spell's level: x2 from 5, x3
    from 10, x4 at 15, then 6, 7, 8, 9, and x12 from 20 up. Unskilled is x1."""
    m = 1
    for at, value in COMBAT["mult"]:
        if level >= at:
            m = value
    return m


def floor_mult(floor: int) -> float:
    """What every mob's and boss's damage is multiplied by on a floor: half the
    floor's number, plus one. x1.5 on the First Floor, x5 on the Eighth."""
    fm = COMBAT["floor_mult"]
    return fm["base"] + fm["per_floor"] * max(0, floor)


def mult_text(m: float) -> str:
    """ "×5", "×1.5" """
    return f"×{m:g}"


def mob_xp(level: int, tier: int = 1) -> int:
    """What a mob or a boss is worth: 100 to the power of (1 + level / 1000)
    times (1 + tier / 10), rounded down. The tier is its rung on the ladder in
    COMBAT xp: 1 for an ordinary mob up to 8 for a floor boss."""
    x = COMBAT["xp"]
    return int(x["mob_base"] ** ((1 + max(0, level) / x["level_per"]) * (1 + tier / x["tier_per"])))


def xp_tier(row: str) -> int:
    """A COMBAT row's rung on the XP ladder; an ordinary mob's for one it doesn't name."""
    return COMBAT["xp"]["tiers"].get(row, 1)


def level_for_xp(xp: float) -> int:
    """A crawler's level from their XP: min(250, floor(ln(XP / 25,000 + 1) / ln 1.02) + 1)."""
    c = COMBAT["xp"]["curve"]
    return min(c["cap"], int(math.log(max(0, xp) / c["per"] + 1) / math.log(c["growth"])) + 1)


def xp_for_level(level: int) -> int:
    """The least XP that makes a level, by the curve."""
    c = COMBAT["xp"]["curve"]
    level = min(max(1, level), c["cap"])
    xp = max(0, int(c["per"] * (c["growth"] ** (level - 1) - 1)) - 2)
    while level_for_xp(xp) < level:
        xp += 1
    return xp


def dice_avg(n: int, sides: int) -> float:
    return n * (sides + 1) / 2


def dice_roll(rng, n: int, sides: int) -> int:
    return sum(rng.randint(1, sides) for _ in range(n))


def _dice_total(dice, rng) -> float:
    """Dice as (count, sides) pairs: rolled on rng, or their averages without one."""
    return sum(dice_roll(rng, n, s) if rng else dice_avg(n, s) for n, s in dice)


def weapon_damage(dice, item_bonus: int, skill: int, strength: int = 0, uses_str: bool = True,
                  bonus_dice=(), rng=None) -> float:
    """A weapon's damage: its dice times the skill's multiplier, plus any bonus
    dice an item or an ability adds (at x1), the item's bonus, the skill level,
    and a third of Strength for a melee or a hand-thrown weapon. A gun, a bow,
    a crossbow or a mount takes no Strength."""
    return (_dice_total(dice, rng) * combat_mult(skill) + _dice_total(bonus_dice, rng)
            + item_bonus + skill + (strength // COMBAT["stat_per"] if uses_str else 0))


def secondary_strike(dice, item_bonus: int, strength: int, rng=None) -> float:
    """A free off-hand, butt or ferrule strike: its dice, the item's bonus and
    a third of Strength. No multiplier, no skill level."""
    return _dice_total(dice, rng) + item_bonus + strength // COMBAT["stat_per"]


def spell_damage(level: int, intelligence: int, dice=None, rng=None) -> float:
    """A damage spell or a direct heal: its dice (2d6 unless the spell says)
    times the level's multiplier, plus the level and a third of Intelligence.
    An area spell rolls once and applies it to every target."""
    dice = [tuple(x) for x in (dice or [COMBAT["spell_dice"]])]
    return _dice_total(dice, rng) * combat_mult(level) + level + intelligence // COMBAT["stat_per"]


def stored_cell(cast: float) -> float:
    """What a cell keeps of a cast stored in it: at most the cap."""
    return min(cast, COMBAT["cell_cap"])


def bank_discharge(cells, overclock: bool = False, wet: bool = False, stunned: bool = False) -> int:
    """A bank of stored cells going off: their sum, times 2 overclocked, and
    times 1.5 each for a wet target and a stunned one."""
    total = sum(cells)
    for on, key in ((overclock, "overclock"), (wet, "wet"), (stunned, "stunned")):
        if on:
            total *= COMBAT["bank"][key]
    return int(total)


def hot_tick(level: int, target_max_hp: int) -> int:
    """A heal-over-time's heal each turn, for ten turns: 3% of the target's full
    health times the level's multiplier. Intelligence adds nothing."""
    h = COMBAT["hot"]
    return int(h["share"] * combat_mult(level) * target_max_hp)


def potion_heal(grade: str, target_max_hp: int) -> int:
    """A potion's heal: its grade's share of the target's full health."""
    shares = {name.split()[0]: share for name, share in COMBAT["potions"]}
    return int(shares[grade] * target_max_hp)


def pet_attack(level: int, die: int, gear_flat: int = 0, gear_pct: float = 0.0, rng=None) -> float:
    """A pet's or a minion's hit: one die, and one more for every five of its
    own levels, plus its gear's flat bonus, all times one plus its gear's
    percentage (+50% is x1.5)."""
    n = 1 + level // COMBAT["levels_per_die"]
    base = dice_roll(rng, n, die) if rng else dice_avg(n, die)
    return (base + gear_flat) * (1 + gear_pct)


def hit_tier(tier: str, name: str = "") -> str:
    """The COMBAT row a mob or boss hits by. An ordinary mob rolls the ordinary
    row, and an elite (an "Elite ..." mob), a mayor and a hunter the elite row,
    both by the mob rule; a boss rolls its own tier's row of the boss dice, and a
    top boss a county's unless it is given its own tier."""
    if tier == "mob" and name.startswith("Elite "):
        return "elite"
    t = COMBAT["tier_of"].get(tier, tier)
    return t if t in COMBAT["tiers"] or t in COMBAT["boss_dice"] else "ordinary"


def is_boss_row(row: str) -> bool:
    """Whether a COMBAT row is a boss tier's, hitting by the boss rule."""
    return row in COMBAT["boss_dice"]


def tier_attacks(row: str) -> int:
    return (COMBAT["boss_dice"].get(row) or COMBAT["tiers"][row])[1]


def mob_dice(level: int, tier: str = "ordinary") -> Tuple[int, int]:
    """(dice, sides) for a mob: one die, and one more every five levels, of its row's."""
    return 1 + level // COMBAT["levels_per_die"], COMBAT["tiers"][tier][0]


def mob_hit(level: int, strength: int, tier: str = "ordinary", trick_int=None, rng=None) -> float:
    """A mob's hit: its dice plus a third of its STR, or of its INT when a
    damaging trick hits harder than its melee."""
    n, die = mob_dice(level, tier)
    stat = strength if trick_int is None else trick_int
    return (dice_roll(rng, n, die) if rng else dice_avg(n, die)) + stat // COMBAT["stat_per"]


def mob_max_hit(level: int, strength: int, tier: str = "ordinary") -> int:
    n, die = mob_dice(level, tier)
    return n * die + strength // COMBAT["stat_per"]


def boss_dice(level: int, tier: str) -> Tuple[int, int]:
    """(dice, sides) for a boss: one die, and one more every five levels, of its
    tier's die, which climbs with the boss tiers (d6 for a neighborhood boss up
    to d100)."""
    return 1 + level // COMBAT["levels_per_die"], COMBAT["boss_dice"][tier][0]


def boss_hit(level: int, stat: int, tier: str, rng=None) -> float:
    """A boss's hit: its dice of its tier's die, plus a third of its main stat
    (INT for a caster, STR for the rest)."""
    n, die = boss_dice(level, tier)
    return (dice_roll(rng, n, die) if rng else dice_avg(n, die)) + stat // COMBAT["stat_per"]


def boss_max_hit(level: int, stat: int, tier: str) -> int:
    n, die = boss_dice(level, tier)
    return n * die + stat // COMBAT["stat_per"]


def mob_to_hit_bonus(level: int) -> int:
    return level // COMBAT["to_hit"]["mob_level_per"]


def dex_edge(att_dex: int, def_dex: int, defender_sees_it: bool = True) -> int:
    """The attacker's Dexterity edge: a third of theirs, less a quarter of the
    defender's if the defender sees it coming, never beyond the cap."""
    t = COMBAT["to_hit"]
    edge = att_dex // t["att_dex_per"] - (def_dex // t["def_dex_per"] if defender_sees_it else 0)
    return max(-t["dex_cap"], min(t["dex_cap"], edge))


def hits(d20: int, skill_bonus: int, item_bonus: int, att_dex: int, def_dex: int, armor: int,
         defender_sees_it: bool = True) -> bool:
    """Whether a d20 hits: a natural 20 always, a natural 1 never, otherwise the
    roll plus the skill bonus (half the skill level for a crawler, a fifth of
    the level for a pet or a mob), the item bonus and the Dexterity edge against
    10 plus the defender's armor."""
    if d20 == 20:
        return True
    if d20 == 1:
        return False
    return (d20 + skill_bonus + item_bonus + dex_edge(att_dex, def_dex, defender_sees_it)
            >= COMBAT["to_hit"]["base"] + armor)


def hit_chance(skill_bonus: int, item_bonus: int, att_dex: int, def_dex: int, armor: int,
               defender_sees_it: bool = True) -> float:
    return sum(hits(r, skill_bonus, item_bonus, att_dex, def_dex, armor, defender_sees_it)
               for r in range(1, 21)) / 20


@dataclass
class MobBuild:
    """One mob or boss, statted the way a crawler is but on fewer points a level."""
    name: str
    where: str
    level: int
    band: Tuple[int, int]
    tier: str                  # "mob", or the boss tier
    kind: str                  # brute, skirmisher, ...
    stats: Dict[str, int]
    poor: str = ""             # how it is badly built, if it is
    hit_tier: str = ""         # the COMBAT tier it hits as, if not its own tier's
    title: str = ""            # what it is called instead of its tier's boss: a Floor 8 "Legendary"
    mult: float = 1.0          # its floor's multiplier on every hit (floor_mult)
    xp_rung: int = 0           # its rung on the XP ladder, if not its tier's or its dice's

    @property
    def hp(self) -> int:
        return self.stats["CON"] * CRAWLER_STATS["knobs"]["hp_per_con"]

    @property
    def mp(self) -> int:
        return self.stats["INT"]                    # mana is INT, as for a crawler

    @property
    def melee(self) -> int:
        return self.stats["STR"] // CRAWLER_STATS["knobs"]["attack_per"]

    @property
    def tricks(self) -> int:
        """How many times it can use its trick on purpose before it runs dry."""
        return self.mp // MOB_BUILDS["trick_cost"]

    # -- what it hits for, by the house rules (see COMBAT) --------------------

    @property
    def hits_as(self) -> str:
        return self.hit_tier or hit_tier(self.tier, self.name)

    @property
    def is_boss(self) -> bool:
        return is_boss_row(self.hits_as)

    @property
    def xp_tier(self) -> int:
        """Its rung on the XP ladder: its tier's, or the row's it hits by if
        that is higher (an elite, a mayor and a hunter are on the third)."""
        return self.xp_rung or max(xp_tier(hit_tier(self.tier, self.name)), xp_tier(self.hits_as))

    @property
    def xp(self) -> int:
        return mob_xp(self.level, self.xp_tier)

    @property
    def dice(self) -> Tuple[int, int]:
        """(dice, sides): one die, and one more every five levels, of its row's
        die; a boss's from the boss dice."""
        if self.is_boss:
            return boss_dice(self.level, self.hits_as)
        return mob_dice(self.level, self.hits_as)

    @property
    def attacks(self) -> int:
        return tier_attacks(self.hits_as)

    @property
    def to_hit(self) -> int:
        return mob_to_hit_bonus(self.level)

    @property
    def behind(self) -> str:
        """What is behind its hit. A boss's is its main stat: INT for a caster,
        STR for the rest. A mob's is its STR, or its trick off its INT if that is
        the bigger and it has the MP for one use; ties go to the blow."""
        if self.is_boss:
            return "INT" if self.kind == "caster" else "STR"
        trick = self.stats["INT"] if self.tricks else 0
        return "trick" if trick > self.stats["STR"] else "STR"

    @property
    def flat(self) -> int:
        """The third of a stat every hit adds."""
        return self.stats["STR" if self.behind == "STR" else "INT"] // COMBAT["stat_per"]

    @property
    def hit(self) -> Tuple[int, str]:
        """Its biggest single hit, every die at its most, times its floor's
        multiplier and rounded down, and what is behind it."""
        n, die = self.dice
        return int((n * die + self.flat) * self.mult), self.behind

    @property
    def hit_avg(self) -> float:
        n, die = self.dice
        return (dice_avg(n, die) + self.flat) * self.mult

    @property
    def round_max(self) -> int:
        """One round of its hardest hits."""
        return self.hit[0] * self.attacks

    @property
    def round_avg(self) -> float:
        return self.hit_avg * self.attacks

    @property
    def points(self) -> int:
        return sum(self.stats.values())

    def crawlers_at(self, level: int) -> float:
        """How many crawlers of this level its stat points are worth."""
        return self.points / crawler_points(level)

    def drops_in_a_round(self, level: int, half: bool = False) -> bool:
        """Whether one round of its hardest hits drops a crawler of this level
        outright."""
        return self.round_max >= crawler_hp(level, half)

    def rounds_to_drop(self, level: int) -> int:
        """Rounds of average hits to drop a crawler of this level, their points
        spread evenly."""
        return max(1, math.ceil(crawler_hp(level) / self.round_avg))

    @property
    def even_for(self) -> int:
        """The crawler level with as many stat points: what it matches point for
        point, before a crawler's gear and class and before its own trick."""
        spent = sum(self.stats.values()) - MOB_BUILDS["base"] * len(STAT_ORDER)
        return max(1, round(spent / CRAWLER_STATS["knobs"]["points_per_level"]))


def crawler_points(level: int) -> int:
    """A crawler's stat points at a level: 4 in each stat, plus their points a level."""
    return (MOB_BUILDS["base"] * len(STAT_ORDER)
            + CRAWLER_STATS["knobs"]["points_per_level"] * level)


def crawler_hp(level: int, half: bool = False) -> int:
    """A crawler's health at a level: CON x hp_per_con, with CON at 4 plus a fifth
    of their points (spread evenly) or, with half, half of them -- the build of a
    veteran who has learned where the points go."""
    k = CRAWLER_STATS["knobs"]
    spent = k["points_per_level"] * level
    con = MOB_BUILDS["base"] + (spent // 2 if half else spent // len(STAT_ORDER))
    return con * k["hp_per_con"]


def lives_through(hit: int, half: bool = False) -> int:
    """The lowest crawler level that lives through a hit, with HP to spare."""
    level = 1
    while crawler_hp(level, half) <= hit:
        level += 1
    return level


def party_levels(floor: int, beasts: List["MobBuild"]) -> Tuple[int, int, bool]:
    """The two crawler levels a boss is measured against on a floor, and whether
    the first was read from the floor: an ordinary crawler, where the floor's
    ordinary mobs top out, and one on the leaderboard.

    "Top out" is the median of the mobs' band tops, not the highest: Floor 4's
    mimic spawn at the very end of the line would otherwise set the level for
    every boss on the floor. A floor with no ordinary mobs takes it from the bank."""
    ordinary, leader = (max(1, n + _CREW["shift"])           # a crew's level moves both
                        for n in MOB_BUILDS["party_levels"][str(floor)])
    tops = sorted(b.band[1] for b in beasts if b.tier == "mob")
    if tops:
        ordinary = tops[len(tops) // 2]
    return ordinary, max(leader, ordinary + 1), bool(tops)


def _tokens(text: str) -> List[str]:
    return re.findall(r"[a-z]+", text.lower())


def mob_kind(name: str, default: Optional[str] = None,
             sentence: bool = False) -> Tuple[str, List[float]]:
    """A mob's type from its words. In a name the head noun comes last and decides
    first -- "Goblin Shamankas" are shamans, "Tunnel Trolls" trolls -- then the
    rest; in a sentence describing a boss, the first word that names a type wins,
    so "a stone effigy animated by the spite of the librarians" is an effigy. A
    word matches a type if it starts with one of that type's words, types tried
    in MOB_BUILDS order. Anything unmatched is the default."""
    words = _tokens(name)
    if not sentence and words:
        words = [words[-1]] + words[:-1]
    for w in words:
        for t in MOB_BUILDS["types"]:
            if any(w.startswith(k) for k in t["words"]):
                return t["type"], list(t["weights"])
    kind = default or MOB_BUILDS["default_type"]
    match = next((t for t in MOB_BUILDS["types"] if t["type"] == kind), None)
    return kind, list(match["weights"] if match else MOB_BUILDS["default_weights"])


def build_mob(name: str, level: int, tier: str = "mob", *, kind_from: str = "",
              description: str = "", where: str = "", band: Optional[Tuple[int, int]] = None,
              default_kind: Optional[str] = None, sentence: bool = False,
              kind: Optional[str] = None, well_built: bool = False,
              per_level: Optional[int] = None, hit_tier: str = "") -> MobBuild:
    """Stat a mob or boss from its level.

    Every stat starts at 4, as an average adult human's does; then the mob gets
    MOB_BUILDS["tier_points"][tier] points a level -- 1 for an ordinary mob, 2 for
    a neighborhood boss and so on up, against a crawler's 3, unless `per_level`
    says otherwise -- spread by its type
    (from `kind_from`, its noun, unless `kind` names it) and leant by the words of
    `description`. About one in eight is poorly built instead, unless it is
    `well_built`. Seeded by the mob itself, so the same mob at the same level is
    always the same build, and statting a floor never moves anything else on it."""
    mb = MOB_BUILDS
    # By the level it is written at, so a crew's level moves its points and
    # leaves what kind of thing it is alone.
    rng = random.Random(f"build|{name}|{level - _CREW['shift']}|{tier}")
    if kind:
        match = next((t for t in mb["types"] if t["type"] == kind), None)
        weights = list(match["weights"] if match else mb["default_weights"])
    else:
        kind, weights = mob_kind(kind_from or name, default_kind, sentence)
    base = {s: mb["base"] for s in STAT_ORDER}
    poor = None
    if not well_built and rng.randrange(mb["poorly_built_in"]) == 0:
        poor = rng.choice(mb["poor_builds"])
        weights = list(poor["weights"])
        for s in poor["dump"]:
            moved = base[s] - 1
            base[s] = 1
            weights[STAT_ORDER.index(s)] = 0       # a dumped stat stays dumped
            if poor["main"]:
                base[poor["main"]] += moved
    else:
        words = set(_tokens(description))
        for key, lean in mb["leanings"].items():
            if key in words or key + "s" in words:
                for s, factor in lean.items():
                    weights[STAT_ORDER.index(s)] *= factor
    weights = [w * rng.uniform(0.85, 1.15) for w in weights]
    if per_level is None:
        per_level = mb["tier_points"].get(tier, mb["tier_points"]["neighborhood"])
    points = per_level * max(1, level)
    # Largest remainder, so the points add up exactly.
    total_w = sum(weights)
    shares = [points * w / total_w for w in weights]
    whole = [int(s) for s in shares]
    for i in sorted(range(len(shares)), key=lambda i: shares[i] - whole[i],
                    reverse=True)[:points - sum(whole)]:
        whole[i] += 1
    stats = {s: base[s] + whole[i] for i, s in enumerate(STAT_ORDER)}
    return MobBuild(name, where, level, band or (level, level), tier, kind, stats,
                    poor["name"] if poor else "", hit_tier)


def _middle(band) -> int:
    lo, hi = band
    return (lo + hi) // 2


def floor_bestiary(fl) -> List[MobBuild]:
    """Every mob and boss a floor names with a level, statted, in the order the
    write-up meets them. A mob with a band is statted at the middle of it."""
    out = []

    def mob(m, band, where):
        if m is None:
            return
        if isinstance(m, str):
            out.append(build_mob(m, _middle(band), where=where, band=tuple(band),
                                 description=m))
        else:
            out.append(build_mob(m.name, _middle(band), kind_from=m.noun,
                                 description=f"{m.adj} {m.quirk} {m.description}",
                                 where=where, band=tuple(band)))

    def boss(b, where, noun="", hit_tier=""):
        if b is None:
            return
        out.append(build_mob(b.name, b.level, b.tier, kind_from=noun or b.form,
                             description=f"{b.form} {b.mechanic}", where=where, hit_tier=hit_tier,
                             default_kind="brute", sentence=not noun))

    for nb in getattr(fl, "neighborhoods", None) or []:             # floors 1-2
        mob(nb.mob, nb.level_range, f"neighborhood {nb.label}")
        boss(nb.boss, f"neighborhood {nb.label}", nb.mob.noun)
    for name, b in (getattr(fl, "borough_bosses", None) or {}).items():
        boss(b, f"borough {name}")
    for name, b in (getattr(fl, "city_bosses", None) or {}).items():
        boss(b, f"city {name}")
    if getattr(fl, "top_boss", None):
        # A County, State, Country or Continent boss hits as its tier does.
        boss(fl.top_boss, getattr(fl, "top_tier_name", "") or "the top",
             hit_tier=(getattr(fl, "top_tier_name", "") or "county").lower())
    for c in getattr(fl, "cells", None) or []:                     # floors 3 and 6
        if getattr(c, "mob", None):
            mob(c.mob, c.level_range,
                f"around settlement {c.label}" if isinstance(c, Settlement) else f"region {c.label}")
            if getattr(c, "second_mob", None):
                mob(c.second_mob, c.level_range, f"region {c.label}")
            boss(getattr(c, "boss", None), f"region {c.label}", c.mob.noun)
    for q in getattr(fl, "quadrants", None) or []:                 # floor 5
        mob(q.mob, q.level_range, f"the {q.name} quadrant")
        for om in getattr(q, "other_mobs", None) or []:
            mob(om.mob, om.level_range, f"the {q.name} quadrant")
        if getattr(q, "white", None):
            w = q.white
            out.append(build_mob(w.name, _middle(w.level_range), description=w.hazard,
                                 where=f"the {q.name} quadrant, white-tagged",
                                 band=tuple(w.level_range)))
        castle = getattr(q, "castle", None)
        boss(castle.boss if castle else None, f"the {q.name} castle", q.mob.noun)
        for g in castle.guardians if castle else []:
            boss(g, f"the {q.name} quadrant", q.mob.noun)
    for h in fl.hubs if isinstance(fl, Floor7) else []:            # floor 7
        for t in h.tubes:
            where = f"tube {h.label} \u2192 {t.to}"
            if t.mob:
                mob(t.mob, t.level_range, where)
            boss(t.boss, where)
    if isinstance(fl, Floor7) and fl.pursuer:
        out.append(pursuer_build(fl.pursuer))

    def zone8(z, where):
        """A Floor 8 zone's creatures, then its Legendary and the region's
        Unique if they are here: each on a boss tier's points and dice, and
        never poorly built."""
        builds, ranks = FLOOR8_CFG["card_builds"], list(CARD_RARITIES)
        for card in z.creatures:
            points, hits = builds.get(card.rarity, (None, ""))
            well = (card.rarity in ranks
                    and ranks.index(card.rarity) >= ranks.index(FLOOR8_CFG["well_built_from"]))
            b = build_mob(creature_name(card.name), _middle(z.level_range), where=where,
                          band=tuple(z.level_range), description=card.name,
                          per_level=points, hit_tier=hits, well_built=well)
            b.title = card.rarity if card.rarity in builds else ""
            b.xp_rung = FLOOR8_CFG["card_xp"].get(card.rarity, 0)
            out.append(b)
        for rarity, text, level in (("Legendary", z.legendary, z.legendary_level),
                                    ("Unique", z.unique, z.unique_level)):
            if text and level:
                name = creature_name(text)
                points, hits = builds[rarity]
                b = build_mob(name[:1].upper() + name[1:], level, FLOOR8_CFG["card_tiers"][rarity],
                              where=where, description=text, default_kind="brute", sentence=True,
                              well_built=True, per_level=points, hit_tier=hits)
                b.title = rarity
                b.xp_rung = FLOOR8_CFG["card_xp"][rarity]
                out.append(b)

    for z in getattr(fl, "zones", None) or []:                     # floor 8
        zone8(z, f"zone {z.label}")
    for part in (getattr(fl, "phase2", None), getattr(fl, "no_key", None)):
        reg = getattr(part, "region", None)                        # floor 8's other regions
        for z in reg.zones if reg is not None else []:
            zone8(z, f"{_city8(reg.place)}, zone {z.label}")
    for name, band in getattr(fl, "forest_mobs", None) or []:      # floor 9
        mob(name, band, "the forest")
    if getattr(fl, "lines", None):                                 # floor 4
        for ln in fl.lines:
            mob(ln.line_mob, ln.mob_levels, f"the {ln.color} Line")
        for gs in fl.ghoul_stations[1:]:       # 12 is the janitors', statted below
            g = gs["ghoul"]
            out.append(build_mob(g["name"], _middle(g["level"]), where=f"station {gs['number']}",
                                 band=tuple(g["level"]), description=g["does"]))
            if gs["merged"]:
                m = gs["merged"]
                out.append(build_mob(m["name"], _middle(m["level"]), m["tier"].split()[0],
                                     where=f"station {gs['number']}", band=tuple(m["level"]),
                                     description=m["does"], default_kind="brute"))
        sup, spawn = fl.supplier, fl.mimic_spawn
        out.append(build_mob(sup["name"], _middle(sup["level"]), where="every exit cavern",
                             band=tuple(sup["level"]), description=sup["does"]))
        c4 = FLOOR4_CFG
        out.append(build_mob("Station Mimic", c4["mimic_level"], "city",
                             where=f"station {c4['mimic_station']}",
                             description="a station-sized mouth", default_kind="brute"))
        out.append(build_mob(spawn["name"].capitalize(), _middle(spawn["level"]),
                             where=f"station {c4['mimic_station']}", band=tuple(spawn["level"]),
                             description=spawn["does"]))
    if getattr(fl, "janitor", None):
        mob(fl.janitor, (fl.janitor_level, fl.janitor_level), "the janitors")
    if getattr(fl, "boss", None) and isinstance(fl.boss, Boss):    # floor 11
        boss(fl.boss, "the arena")
    for b in out:                   # everything on a floor hits by the floor's multiplier
        b.mult = floor_mult(fl.number)
    return out


def bestiary_section(fl) -> List[str]:
    """The floor's mobs and bosses with stat lines, for a DM who wants numbers."""
    beasts = floor_bestiary(fl)
    if not beasts:
        return []
    mb, k = MOB_BUILDS, CRAWLER_STATS["knobs"]
    tp = mb["tier_points"]
    o = ["## Bestiary", "",
         f"Every mob and boss on this floor, statted the way a crawler is but on fewer "
         f"points: each stat starts at {mb['base']}, then a crawler gains "
         f"{k['points_per_level']} points a level, an ordinary mob {tp['mob']}, a "
         f"neighborhood boss {tp['neighborhood']}, a borough boss {tp['borough']}, a city "
         f"boss {tp['city']}, and so on up. A mob with a level band is shown at the middle "
         f"of it; each level either way moves its points.", "",
         f"HP is CON x {k['hp_per_con']} and MP is INT, as for a crawler. Melee adds 1 per "
         f"{k['attack_per']} STR. A mob's MP is fuel for its trick: each use on purpose costs "
         f"{mb['trick_cost']}, and the MP comes back at a crawler's rate for the same INT. "
         f"What it simply is — exploding, regenerating, hunting by sound — costs nothing. "
         f"*Even for* is the crawler level with as many points to spend: a fair fight on "
         f"paper, before a crawler's gear and class, and before the trick, which is what "
         f"usually decides it. *XP* is what it's worth dead, at the level shown; the rule is "
         f"under Combat.", "",
         "| Mob | Where | Level | Build | STR | DEX | CON | INT | CHA | HP | MP | Melee | Even for | XP |",
         "| --- | --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    if isinstance(fl, Floor8):
        cb = FLOOR8_CFG["card_builds"]
        o[-2:-2] = [
            "On this floor a creature's points come from its card's rarity, not from being an "
            "ordinary mob: " + ", ".join(f"{r} {cb[r][0]}" for r in CARD_RARITIES if r in cb)
            + f" a level. From {FLOOR8_CFG['well_built_from']} up none is poorly built. Every one "
              f"hits as a mob does, one attack a round, a Legendary and a Unique included. A "
              f"summoned totem has its creature's stats.", ""]
    for b in beasts:
        lo, hi = b.band
        level = f"{b.level}" if lo == hi else f"{b.level} ({lo}–{hi})"
        kind = b.kind + (", poorly built" if b.poor else "")
        if b.title and b.tier == "mob":
            kind = f"{b.title}, {kind}"
        elif b.title:
            kind = f"{b.title}, {kind}"
        elif b.tier != "mob":
            kind = f"{b.tier} boss, {kind}"
        s = b.stats
        o.append(f"| {b.name} | {b.where} | {level} | {kind} | " +
                 " | ".join(str(s[x]) for x in STAT_ORDER) +
                 f" | {b.hp:,} | {b.mp} | +{b.melee} | {b.even_for} | {b.xp:,} |")
    poor = [b for b in beasts if b.poor]
    if poor:
        o += ["", "**Poorly built**, and it shows:", ""]
        o += [f"- **{b.name}:** {b.poor}." for b in poor]
    bosses = [b for b in beasts if b.tier != "mob"]
    if bosses:
        ordinary, leader, read = party_levels(fl.number, beasts)
        why = ("about where its ordinary mobs top out" if read
               else "a typical crawler this deep")
        o += ["", "### Bosses against a party", "",
              f"How many crawlers each boss's stat points are worth, at three levels: an "
              f"ordinary crawler on this floor (level {ordinary}, {why}), one on the "
              f"leaderboard (level {leader}), and one of the boss's own level. A crawler "
              f"has {crawler_points(1) - k['points_per_level']} points plus "
              f"{k['points_per_level']} a level.", "",
              "Stat points only, and stat points do not care how a crawler fights: a "
              "caster's Intelligence counts the same as a brawler's Strength. What the "
              "table leaves out is gear and class, and both count for more the deeper the "
              "floor: by the middle floors a crawler's enchanted kit and abilities can be "
              "worth more than their own points, so a well-equipped party needs fewer "
              "people than this says. It leaves out the boss's own mechanic too, and that "
              "can need more.", "",
              "*One round* means one round of the boss's hardest hits drops a crawler of that "
              "level outright, with their points spread evenly, and then no number of them is "
              "enough. **You're going to die**, below, gives the level each boss stops doing "
              "it.", "",
              f"| Boss | Level | Points | Crawlers at L{ordinary} | Crawlers at L{leader} "
              f"| Crawlers of its level |",
              "| --- | ---: | ---: | ---: | ---: | ---: |"]

        def against(b, level):
            return "one round" if b.drops_in_a_round(level) else f"{b.crawlers_at(level):.1f}"
        for b in bosses:
            o.append(f"| {b.name} | {b.level} | {b.points:,} | {against(b, ordinary)} | "
                     f"{against(b, leader)} | {against(b, b.level)} |")
    o += _going_to_die(beasts, fl.number)
    o.append("")
    return o


def _going_to_die(beasts: List[MobBuild], floor: int) -> List[str]:
    """What each mob and boss hits for, by the house rules, and what that does to
    a crawler: the rounds that drop an ordinary one and a leaderboard one, and
    the level below which one round of its hardest hits drops a crawler outright,
    where a party of any size loses one crawler at a time. The floor's own cutoff
    is from its ordinary mobs."""
    c = COMBAT
    ordinary, leader, _ = party_levels(floor, beasts)
    rows = {**c["tiers"], **c["boss_dice"]}
    present = [t for t in rows if any(b.hits_as == t for b in beasts)]

    def dice(group):
        return ", ".join({"ordinary": "an ordinary mob", "elite": "an elite"}.get(t, f"a {t} boss")
                         + f" d{rows[t][0]}" + (f" with {rows[t][1]} attacks a round" if rows[t][1] > 1 else "")
                         for t in present if t in group)
    said = []
    if dice(c["tiers"]):
        said.append(f"A mob's hit is one die, and one more every {c['levels_per_die']} levels, of "
                    f"its die ({dice(c['tiers'])}), plus a third of its STR, or of its INT if its "
                    f"trick hits harder and it has the MP for one use.")
    if dice(c["boss_dice"]):
        said.append(f"A boss's hit is one die, and one more every {c['levels_per_die']} levels, "
                    f"of its tier's die ({dice(c['boss_dice'])}), plus a third of its STR, or of "
                    f"its INT if it is a caster.")
    said.append(f"On this floor every hit is then multiplied by {mult_text(floor_mult(floor))}: "
                f"half the floor's number, plus one.")
    said.append(f"Each hits on a d20 plus a fifth of its level, against {c['to_hit']['base']} "
                f"plus the crawler's armor. The rules are under Combat, near the end.")
    o = ["", "### You're going to die", "", " ".join(said), "",
         f"Below, for each: its dice, its biggest hit after the multiplier, and its attacks a "
         f"round; how many rounds of average hits "
         f"drop an ordinary crawler on this floor (level {ordinary}, {crawler_hp(ordinary):,} HP "
         f"with their points spread evenly) and one on the leaderboard (level {leader}, "
         f"{crawler_hp(leader):,} HP); and the level below which one round of its hardest "
         f"hits drops a crawler outright, with their points spread evenly and with half of "
         f"them in Constitution, as veterans learn to do.", ""]
    mobs = [b for b in beasts if b.tier == "mob"]
    if mobs:
        worst = max(mobs, key=lambda b: b.round_max)
        cutoff = lives_through(worst.round_max)
        if cutoff == 1:
            o += [f"**Nothing ordinary on this floor drops a crawler in one round**, not even "
                  f"at level 1: the hardest round among its ordinary mobs is {worst.round_max:,}, "
                  f"from {worst.name}.", ""]
        else:
            o += [f"**This floor's cutoff is level {cutoff}.** Below it, a crawler with their "
                  f"points spread evenly can be dropped in one round by the floor's "
                  f"hardest-hitting ordinary mob: {worst.name}, up to {worst.round_max:,} a "
                  f"round. With half their points in Constitution, a crawler lives through it "
                  f"from level {lives_through(worst.round_max, half=True)}.", ""]

    def below(hit, half=False):
        level = lives_through(hit, half)
        return "—" if level == 1 else f"below L{level}"
    o += [f"| Mob or boss | Level | To hit | Hit | Max | Attacks | Rounds at L{ordinary} "
          f"| Rounds at L{leader} | One round, spread evenly | One round, half in CON |",
          "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for b in sorted(beasts, key=lambda b: -b.round_max):
        n, die = b.dice
        trick = {"trick": " (trick)", "INT": " (INT)"}.get(b.behind, "")
        times = f" {mult_text(b.mult)}" if b.mult != 1 else ""
        o.append(f"| {b.name} | {b.level} | +{b.to_hit} | ({n}d{die}+{b.flat}){times}{trick} | {b.hit[0]:,} "
                 f"| {b.attacks} | {b.rounds_to_drop(ordinary)} | {b.rounds_to_drop(leader)} "
                 f"| {below(b.round_max)} | {below(b.round_max, half=True)} |")
    return o


def combat_section() -> List[str]:
    """The table's house rules for a hit, the same on every floor, formatted
    from COMBAT so the prose, the tables and the Bestiary cannot disagree."""
    c, per = COMBAT, COMBAT["stat_per"]
    third = "a third" if per == 3 else f"a {per}th"
    o = ["## Combat", "", f"{c['note']} The Bestiary's hits are worked out by these.", ""]
    o += ["### The milestone multiplier", "",
          "A skill's or a spell's level sets a multiplier on its dice. Unskilled is level 0.", "",
          "| Level | Multiplier |", "|---|---:|"]
    steps = [(0, 1)] + [tuple(x) for x in c["mult"]]
    for (at, value), nxt in zip(steps, steps[1:] + [None]):
        if nxt is None:
            span = f"{at} and up"
        elif nxt[0] - 1 > at:
            span = f"{at}–{nxt[0] - 1}"
        else:
            span = str(at)
        o.append(f"| {span} | ×{value} |")
    o.append("")
    o += ["### Weapons", "",
          f"Damage is the weapon's dice times the skill's multiplier, plus any bonus dice an item "
          f"or an ability adds (at ×1), the item's bonus, the skill's level, and {third} of "
          f"Strength for a melee or a hand-thrown weapon; a gun, a bow, a crossbow or a mount "
          f"takes no Strength. A free second strike — an off-hand, a butt, a ferrule — is "
          f"its dice plus the item's bonus and {third} of Strength, with no multiplier and no "
          f"skill level. A 1d8 sword at skill 10 with a +2 item and Strength 12 averages "
          f"{weapon_damage([(1, 8)], 2, 10, 12):g}.", ""]
    sd = c["spell_dice"]
    o += ["### Spells", "",
          f"A damage spell or a direct heal is its dice ({sd[0]}d{sd[1]} unless the spell says) "
          f"times its level's multiplier, plus its level and {third} of Intelligence. An area "
          f"spell rolls once and applies it to every target. At level 10 with Intelligence 30 "
          f"that averages {spell_damage(10, 30):g}.", ""]
    bank = c["bank"]
    o += ["### Cells and banks", "",
          f"A cast stored in a cell keeps at most {c['cell_cap']}. A bank going off does the sum "
          f"of its cells, ×{bank['overclock']:g} overclocked, ×{bank['wet']:g} on a wet "
          f"target and ×{bank['stunned']:g} on a stunned one.", ""]
    h = c["hot"]
    o += ["### Healing over time and potions", "",
          f"A heal-over-time heals {h['share']:.0%} of the target's full health, times its "
          f"level's multiplier, each turn for {h['turns']} turns; Intelligence adds nothing. A "
          f"potion heals a share of full health: "
          + ", ".join(f"{name} {share:.0%}" for name, share in c["potions"]) + ".", ""]
    o += ["### Pets and minions", "",
          f"A pet's hit is one die, and one more for every {c['levels_per_die']} of its own "
          f"levels, plus its gear's flat bonus, all times one plus its gear's percentage (+50% "
          f"is ×1.5). It hits on a d20 plus a fifth of its level.", ""]
    o += ["### Mobs", "",
          f"A mob's hit is one die, and one more every {c['levels_per_die']} levels, of its "
          f"die, plus {third} of its STR, or of its INT when a damaging trick hits harder; its "
          f"biggest hit is every die at its most. An elite, a mayor and a hunter roll the "
          f"elite's die. It hits on a d20 plus a fifth of its level.", "",
          "| Mob | Die | Attacks a round |", "|---|---:|---:|"]
    for t, (die, att) in c["tiers"].items():
        o.append(f"| {t} | d{die} | {att} |")
    o += ["", "### The floor multiplier", "",
          "Every mob's and boss's damage is multiplied by half the floor's number, plus one: the "
          "whole hit, dice and stat both, rounded down. A mob that rolls 20 on the Eighth Floor "
          f"does {int(20 * floor_mult(8))}. It's on what a mob or a boss does, not on a crawler "
          "or a pet.", "",
          "| Floor | " + " | ".join(str(f) for f in FLOORS) + " |",
          "|---|" + "---:|" * len(FLOORS),
          "| Damage | " + " | ".join(mult_text(floor_mult(f)) for f in FLOORS) + " |"]
    n, die = boss_dice(30, "borough")
    o += ["", "### Bosses", "",
          f"A boss's hit is one die, and one more every {c['levels_per_die']} levels, of its "
          f"tier's die, plus {third} of its main stat: INT for a caster, STR for the rest. A "
          f"level-30 borough boss with STR 30 hits for {n}d{die}+{30 // per}, "
          f"{boss_hit(30, 30, 'borough'):g} on average and {boss_max_hit(30, 30, 'borough')} at "
          f"most, before the floor's multiplier. The die climbs with the boss tiers; a top boss of a huge Floor 1 or 2 rolls "
          f"its own tier's. It hits on a d20 plus a fifth of its level.", "",
          "| Tier | Die | Attacks a round |", "|---|---:|---:|"]
    for t, (die, att) in c["boss_dice"].items():
        o.append(f"| {t} | d{die} | {att} |")
    o += ["", "The attacks a round past city are this project's extension of the table.", ""]
    x = c["xp"]
    cv = x["curve"]
    rungs = {}
    for row, rung in x["tiers"].items():
        rungs.setdefault(rung, []).extend({"ordinary": ["ordinary mobs"],
                                           "elite": ["elites", "mayors", "hunters"]}
                                          .get(row, [f"{row} bosses"]))
    levels = [lv for lv in (1, 10, 25, 50, 75, 100, 150) if lv <= cv["cap"]]
    o += ["### Experience", "",
          f"A mob or a boss is worth {x['mob_base']} to the power of (1 + its level ÷ "
          f"{x['level_per']:,}) × (1 + its tier ÷ {x['tier_per']}), rounded down. The tier is its "
          f"rung on this ladder. The Bestiary gives each one's XP.", "",
          "| Tier | What | " + " | ".join(f"XP at L{lv}" for lv in levels) + " |",
          "|---:|---|" + "---:|" * len(levels)]
    for rung in sorted(rungs):
        o.append(f"| {rung} | {and_list(rungs[rung])} | "
                 + " | ".join(f"{mob_xp(lv, rung):,}" for lv in levels) + " |")
    marks = [lv for lv in (2, 5, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 125, 150, 200, 250)
             if lv <= cv["cap"]]
    o += ["", "### Levels", "",
          f"A crawler's level is the whole part of ln(XP ÷ {cv['per']:,} + 1) ÷ ln {cv['growth']:g}, "
          f"plus one, and never past {cv['cap']}. Each level takes {cv['growth'] - 1:.0%} more XP "
          f"than the one before: {xp_for_level(2):,} for Level 2.", "",
          "| Level | " + " | ".join(str(lv) for lv in marks) + " |",
          "|---|" + "---:|" * len(marks),
          "| XP in all | " + " | ".join(f"{xp_for_level(lv):,}" for lv in marks) + " |",
          "| XP from the level before | "
          + " | ".join(f"{xp_for_level(lv) - xp_for_level(lv - 1):,}" for lv in marks) + " |", ""]
    th = c["to_hit"]
    o += ["### To hit", "",
          f"Provisional. A d20, plus the attacker's skill bonus (a half of their skill level for "
          f"a crawler, a fifth of their level for a pet or a mob), their item bonus and their "
          f"Dexterity edge, against {th['base']} plus the defender's armor. A natural 20 hits "
          f"and a natural 1 misses. The edge is a third of the attacker's Dexterity, less a "
          f"quarter of the defender's if the defender sees it coming, and never beyond "
          f"±{th['dex_cap']}. Skill 10 (+5), no item, both at Dexterity 12, armor 5: a hit "
          f"{hit_chance(5, 0, 12, 12, 5):.0%} of the time.", ""]
    return o


def stat_rules_section() -> List[str]:
    """The crawler stat rules, identical on every floor.

    Reference rather than generated content, so it reads the same every time and
    sits at the end of the write-up with the campaign material. Every number comes
    out of CRAWLER_STATS["knobs"] -- the prose is formatted with it and the table
    is computed from it, so retuning a dial moves both and they cannot disagree.

    The five stats, the 3-5 starting range, the 9-10 natural ceiling, mana being
    equal to Intelligence rather than a multiple of it, and the two ends of the
    regeneration curve are all out of the books. Everything else is this project's
    own arithmetic, sanity-checked against the anchors the books do give rather
    than derived from them: Strength 30 comes out at seven and a half average
    humans' worth of lift here, against the books' "as strong as six ordinary
    humans", which is the right neighbourhood and not a match."""
    cs = CRAWLER_STATS
    k = cs["knobs"]
    o = ["## Crawler Stats", ""]
    o.append("Five stats, and the System sets them from what a crawler actually was "
             "before the Collapse. Everything below is per point, with no hidden "
             "modifier table — if a number is not here, it is not in the maths.")
    o.append("")
    o.append("| Score | What it means |")
    o.append("|---:|---|")
    for score, meaning in cs["benchmarks"]:
        o.append(f"| {score} | {meaning} |")
    o.append("")

    for st in cs["stats"]:
        o.append(f"**{st['name']} ({st['abbr']})** — {st['governs']}.")
        o.append("")
        for rule in st["rules"]:
            o.append(f"- {rule.format(**k)}")
        o.append("")

    o.append("### Mana regeneration")
    o.append("")
    o.append("| INT | Recovers |")
    o.append("|---:|---|")
    for at, text in cs["mana_regen"]:
        o.append(f"| {at} | {text} |")
    o.append("")

    o.append("### At a glance")
    o.append("")
    o.append("| Score | Comfortable lift | Max lift | Melee / ranged | Max health | "
             "Mana | Regeneration | Shop |")
    o.append("|---:|---:|---:|---:|---:|---:|---|---:|")
    for s in cs["example_scores"]:
        o.append(
            f"| {s} | {s * k['lift_comfortable']:,} lb | {s * k['lift_max']:,} lb "
            f"| +{s // k['attack_per']} | {s * k['hp_per_con']:,} | {s} "
            f"| {_mana_regen_for(s)} "
            f"| -{min(s * k['discount_per'], k['discount_cap'])}% |")
    o.append("")

    o.append("### Growing them")
    o.append("")
    for line in cs["growth"]:
        o.append(f"- {line.format(**k)}")
    o.append("")
    o.append(cs["npc_note"].format(**k))
    o.append("")
    return o


def second_mob_lines(reg) -> List[str]:
    """The mob that holds a region for the half of the cycle its listed mob does
    not. Same level band -- it is the same region, at a different hour."""
    if not reg.second_mob:
        return []
    label = ("Holds the region by day" if reg.second_shift == "day"
             else "Takes the region after dark")
    return [f"- **{label}:** {reg.second_mob.name}, same level band",
            f"  - {reg.second_mob.quirk}",
            f"  - *{reg.second_mob.description}*"]


def crawler_section(fl) -> List[str]:
    """The Other Crawlers section, identical on every floor that has a roster.

    Returns no lines at all when there are no teams, so a floor generated outside a
    campaign reads exactly as it did before there was one."""
    teams = getattr(fl, "other_crawlers", None)
    if not teams:
        return []
    days = getattr(fl, "days", None)
    o = ["## Other Crawlers", ""]
    if days:
        o.append(f"Other survivors sharing this floor. Each report is dated to a day of "
                 f"the {days}-day countdown — it is what the death feed and the rumor "
                 f"mill carry on that day, not something already true when the party "
                 f"arrives.")
    else:
        o.append("Other survivors sharing this floor, as the death feed and the rumor "
                 "mill have them. This floor runs too short to date them to a day.")
    if any(t.members for t in teams):
        o.append("")
        o.append("Everyone still breathing chose a race and a class on floor 3. The race "
                 "is permanent; classes with a level 6 upgrade show it from floor 6 down.")
    o.append("")
    for ct in teams:
        lead = f"Day {ct.day} — {ct.name}" if ct.day else ct.name
        carried = "" if ct.first_seen == ct.floor else f" — met on floor {ct.first_seen}"
        o.append(f"- **{lead}** (*{ct.disposition}*{carried}) — formed from "
                 f"{ct.origin}; {ct.status}.")
        if ct.crawler_count:
            o.append(f"  - {party_line(ct)}")
    o.append("")
    # The reactions are listed once rather than per team: with more teams than
    # points on the scale they repeat, and the same two sentences under every
    # entry buries the part that differs.
    o.append("How they take the party on contact:")
    o.append("")
    seen = []
    for ct in teams:
        if ct.disposition not in seen:
            seen.append(ct.disposition)
    for label in disposition_labels():
        if label in seen:
            o.append(f"- ***{label}*** — {disposition_reaction(label)}.")
    for label in seen:                       # standings the user invented themselves
        if label not in disposition_labels():
            o.append(f"- ***{label}*** — {disposition_reaction(label)}.")
    o.append("")
    o.extend(leaderboard_section(fl))
    return o


def render_layout(fl: Floor) -> List[str]:
    """The neighborhood grid as a table, then where the entry and the hidden
    stairwells are."""
    by_pos = {(nb.row, nb.col): nb for nb in fl.neighborhoods}
    in_order = [by_pos[(r, c)] for r in range(fl.grid) for c in range(fl.grid)]

    def notes(nb):
        out = ["entry"] if nb.is_entry else []
        k = len(nb.hidden_stairs)
        if k:
            out.append("hidden stairwell" if k == 1 else f"{k} hidden stairwells")
        return out

    o = []
    if fl.grid > 1:
        o += ["North is at the top. Each cell is a neighborhood, by its letter.", ""]
        o += layout_table([[(nb.label, notes(nb)) for nb in in_order[r * fl.grid:(r + 1) * fl.grid]]
                           for r in range(fl.grid)])
        o.append("")
    stairs = [nb.label + (f" ({len(nb.hidden_stairs)})" if len(nb.hidden_stairs) > 1 else "")
              for nb in in_order if nb.hidden_stairs]
    o += layout_where([("Entry", "Entries", [nb.label for nb in in_order if nb.is_entry]),
                       ("Hidden stairwell", "Hidden stairwells", stairs)])
    return o

def boss_block(b: Boss, floor: int, label: Optional[str] = None) -> List[str]:
    out = [
        f"- **{label or b.tier.title()} Boss:** {b.name} (Level {b.level})",
        f"  - Form: {b.form}.",
        f"  - Chamber: {b.chamber}.",
        f"  - Mechanic: {b.mechanic}",
        f"  - Drops: a {boss_box(b.tier, floor)}",
        f"  - Stairwell in chamber: {'yes' if b.has_stairwell else 'no'}",
    ]
    return out

def render(fl: Floor) -> str:
    cfg = FLOOR_CFG[fl.number]
    n_nb = len(fl.neighborhoods)
    n_bor = len(fl.borough_bosses)
    n_city = len(fl.city_bosses)
    n_top = 1 if fl.top_boss else 0
    # Count actual has_stairwell=True bosses rather than assuming every boss has one —
    # --stair-chance and --borough-boss-rate can both leave a boss without a stairwell.
    boss_stairs_ct = (sum(1 for nb in fl.neighborhoods if nb.boss.has_stairwell)
                      + sum(1 for b in fl.borough_bosses.values() if b.has_stairwell)
                      + sum(1 for b in fl.city_bosses.values() if b.has_stairwell)
                      + (1 if fl.top_boss and fl.top_boss.has_stairwell else 0))
    hidden_ct = sum(len(nb.hidden_stairs) for nb in fl.neighborhoods)
    entry = next(nb for nb in fl.neighborhoods if nb.is_entry)

    o = []
    o.append(f"# Floor {fl.number} — {fl.name} ({fl.size})")
    o.append("")
    o.append("## Summary")
    o.append("")
    o.append(f"- **Countdown:** {fl.days} days")
    zones = f"- **Zones:** {n_nb} neighborhood{'s' if n_nb != 1 else ''}"
    if n_bor > 1:
        zones += f", {n_bor} boroughs"
    elif n_bor == 1:
        zones += ", 1 borough"
    if n_city > 1:
        zones += f", {n_city} cities"
    elif n_city == 1:
        zones += ", 1 city"
    if n_top:
        zones += f", 1 {fl.top_tier_name.lower()}"
    o.append(zones)
    bosses = f"- **Bosses:** {n_nb} neighborhood, {n_bor} borough, {n_city} city"
    if n_top:
        bosses += f", 1 {fl.top_tier_name.lower()}"
    o.append(bosses)
    o.append(f"- **Stairwells:** {boss_stairs_ct} in boss chambers, {hidden_ct} hidden")
    lo, hi = cfg["mob_band"]
    o.append(f"- **Standard mob levels:** {lo}–{hi} ({fl.scaling} scaling)")
    o.append(f"- **Bosses roam:** {'yes' if cfg['bosses_roam'] else 'no — confined to chambers'}")
    o.append(f"- **Janitor mob:** {fl.janitor.name} (Level {fl.janitor_level}). {fl.janitor.quirk}")
    o.append(f"  - *{fl.janitor.description}*")
    o.append(f"- **Floor storyline:** {fl.storyline}")
    o.append(f"- **Entry point:** {entry.label} — {entry.name} ({compass(entry.row, entry.col, fl.grid)})")
    o.append(f"- **Seed:** {fl.seed}")
    o.append("")

    o.append("## The Collapse")
    o.append("")
    o.append(fl.collapse_note)
    o.append("")

    o.append("## Layout")
    o.append("")
    o.extend(render_layout(fl))
    o.append("")
    if fl.grid >= 4:
        c_side = fl.grid // 4
        if c_side <= 1:
            o.append("Boroughs are the four 2x2 quadrants (NW, NE, SW, SE). Each borough boss "
                     "chamber sits at the center of its quadrant, reachable from all four of "
                     "its neighborhoods. The city boss chamber sits at the seam where the four "
                     "boroughs meet.")
        else:
            o.append(f"The {fl.top_tier_name} is {c_side * c_side} Cities arranged in a "
                     f"{c_side}x{c_side} grid. Each City is its own 2x2-borough block (4x4 "
                     "neighborhoods, same shape as a large floor on its own) with its own City "
                     "Boss at its center — every City gets one, though not every borough within "
                     "it necessarily has a borough boss (see Borough Bosses below). One "
                     f"{fl.top_tier_name} Boss oversees every City Boss on the floor; bosses "
                     f"cap out at {fl.top_tier_name} tier regardless of how many Cities make up "
                     "the map.")
    elif fl.grid == 2:
        o.append("The four neighborhoods form one borough. The borough boss chamber sits at "
                 "the center, reachable from all four neighborhoods.")
    else:
        o.append("A single neighborhood. The boss chamber is at the far end from the entry.")
    o.append("")

    def reached(tier, place=None):
        """The rooms with a way into a chamber, from the neighborhoods around it."""
        rooms = [h for nb in fl.neighborhoods for h, t, _ in nb.chamber_ways
                 if t == tier and (place is None or {"borough": nb.borough, "city": nb.city}[tier] == place)]
        return [f"- **Reached from:** {', '.join(rooms)}"] if rooms else []

    if fl.top_boss:
        o.append(f"## {fl.top_tier_name} Boss")
        o.append("")
        o.extend(boss_block(fl.top_boss, fl.number, label=fl.top_tier_name))
        o.extend(reached("top"))
        o.append("")

    if len(fl.city_bosses) == 1:
        o.append("## City Boss")
        o.append("")
        o.extend(boss_block(next(iter(fl.city_bosses.values())), fl.number))
        o.extend(reached("city"))
        o.append("")
    elif fl.city_bosses:
        o.append("## City Bosses")
        o.append("")
        for cname, b in fl.city_bosses.items():
            members = [nb.label for nb in fl.neighborhoods if nb.city == cname]
            city_boroughs = sorted({nb.borough for nb in fl.neighborhoods if nb.city == cname})
            o.append(f"### City {cname} ({len(members)} neighborhoods, "
                     f"boroughs {', '.join(city_boroughs)})")
            o.append("")
            o.extend(boss_block(b, fl.number))
            o.extend(reached("city", cname))
            o.append("")

    if fl.borough_bosses:
        o.append("## Borough Bosses")
        o.append("")
        for bname, b in fl.borough_bosses.items():
            members = [nb.label for nb in fl.neighborhoods if nb.borough == bname]
            head = "The Borough" if fl.grid == 2 else f"Borough {bname}"
            o.append(f"### {head} (neighborhoods {', '.join(members)})")
            o.append("")
            o.extend(boss_block(b, fl.number))
            o.extend(reached("borough", bname))
            o.append("")

    o.append("## Neighborhoods")
    o.append("")
    owner = {r.id: n for n in fl.neighborhoods for r in n.rooms}
    for nb in fl.neighborhoods:
        pos = compass(nb.row, nb.col, fl.grid)
        adj = []
        for other in fl.neighborhoods:
            if abs(other.row - nb.row) + abs(other.col - nb.col) == 1:
                adj.append(other.label)
        o.append(f"### {nb.label}. {nb.name}")
        o.append("")
        loc = f"- **Location:** {pos}"
        if nb.city and fl.grid // 4 >= 2:
            loc += f", City {nb.city}"
        if nb.borough and fl.grid >= 4:
            loc += f", Borough {nb.borough}"
        if adj:
            loc += f". Adjacent to {', '.join(adj)}"
        loc += f". Distance from entry: {nb.distance}"
        if nb.is_entry:
            loc += " (ENTRY)"
        o.append(loc + ".")
        o.append(f"- **Mob:** {nb.mob.name}, Level {nb.level_range[0]}–{nb.level_range[1]}")
        o.append(f"  - {nb.mob.quirk}")
        o.append(f"  - *{nb.mob.description}*")
        o.extend(boss_block(nb.boss, fl.number))
        o.append(f"- **Loot theme:** {nb.loot} ({nb.loot_tier}-tier loot box)")
        o.append(f"- **Rooms:** ({len(nb.rooms)})")
        for r in nb.rooms:
            conn = ", ".join(r.connects_to) if r.connects_to else "none"
            o.append(f"  - **{r.id} {r.kind}:** {r.description} → connects to {conn}"
                     + room_ways(fl, nb, r.id, owner))
        if nb.corridor_encounters:
            o.append("- **Corridor encounters:**")
            for a_id, b_id, text in nb.corridor_encounters:
                o.append(f"  - **{a_id} ↔ {b_id}:** {text}")
        o.append("")

    guild_nbs = [nb for nb in fl.neighborhoods if nb.tutorial_guild]
    if guild_nbs:
        o.append("## Tutorial Guild")
        o.append("")
        o.append(f"Guildmaster's local form: **{fl.guildmaster_form}** (a former crawler bound to a "
                 "non-combatant contract; cannot attack or be attacked).")
        o.append(f"- {fl.guildmaster_blurb}")
        o.append(f"- Present in: {', '.join(nb.label + ' (' + nb.name + ')' for nb in guild_nbs)}")
        o.append("")

    o.append("## Elite")
    o.append("")
    o.append(f"- **{fl.elite.name}** — star of *{fl.elite.show}*. "
             f"{fl.elite.form[0].upper() + fl.elite.form[1:]}. Based in {fl.elite.settlement}; "
             f"storyline plays out across {fl.elite.region}. {fl.elite.plot_armor}")
    o.append("")

    o.extend(crawler_section(fl))

    o.append("## Achievements")
    o.append("")
    o.append("System-wide behaviors, not unique to this floor, but most commonly earned here:")
    o.append("")
    for name, trigger, reward in ACHIEVEMENTS:
        o.append(f"- **{name}:** {trigger} → {reward}")
    o.append("")

    return "\n".join(o)

# ---------------------------------------------------------------------------
# Image rendering (SVG, no dependencies; PNG via optional resvg-py)
# ---------------------------------------------------------------------------

def _svg_to_png(svg: str, path: str) -> None:
    try:
        import resvg_py  # type: ignore
    except ImportError:
        raise MapgenError("PNG output needs resvg-py (pip install resvg-py); or use a .svg path.")
    png_bytes = bytes(resvg_py.svg_to_bytes(svg_string=svg))
    with open(path, "wb") as f:
        f.write(png_bytes)

CELL = 230
PAD = 40
HEADER = 70
LEGEND = 110

MOB_PALETTE = [
    "#e8c4a0", "#b8d8b8", "#c4c8e8", "#e8d8a0", "#d8b8c8", "#a8d8d8",
    "#e0b8b8", "#c8e0a8", "#d0c0e0", "#f0d0b0", "#b0d0e8", "#d8d0a8",
    "#c0d8c8", "#e8c8d8", "#d0d8b8", "#c8c0d8",
]

def _esc(t: str) -> str:
    return (t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))

def _text(x, y, t, size=12, weight="normal", anchor="start", fill="#222", style=""):
    return (f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" '
            f'text-anchor="{anchor}" fill="{fill}" style="{style}">{_esc(t)}</text>')

def _px(v: float) -> float:
    """A map coordinate worked out with sin or cos, rounded before it reaches an
    SVG. Python's trig comes from the platform's C library, and Linux's and
    Windows' disagree in the last bit for some angles; written at full precision,
    a label's position then differs between the two, and so does the map's hash."""
    return round(v, 2)

def _fit(t: str, max_chars: int) -> str:
    return t if len(t) <= max_chars else t[: max_chars - 1] + "…"


KEY_LINE = 18          # a key line under a map
KEY_GAP = 10           # and the space above a key's heading


def _key_block(rows, W: int, lx: int, heading: str) -> List[Tuple[Optional[tuple], str, bool]]:
    """A key to go under a map: its heading, then each row's text wrapped to the
    map's width rather than cut short, since the point of a key is to list
    everything. rows: (the part a click on it picks, its text). Each line is
    (that part, or None for the heading; its text; whether it carries a row on)."""
    if not rows:
        return []
    width = int((W - 2 * lx) / 6.4)
    out = [(None, heading, False)]
    for path, text in rows:
        for k, line in enumerate(textwrap.wrap(text, width - 3, break_on_hyphens=False)):
            out.append((path, line, k > 0))
    return out


def _key_height(block) -> int:
    return KEY_LINE * len(block) + KEY_GAP if block else 0


def _draw_key(o: list, block, lx: int, ky: int, W: int) -> None:
    """A key from _key_block, its heading's baseline at ky; every line of a row
    picks the row's part."""
    for path, line, more in block:
        if path is None:
            o.append(_text(lx, ky, line, size=12, weight="bold"))
        else:
            o.append(_text(lx + (16 if more else 0), ky, line, size=12))
            _hit(path, "rect", lx, ky - 13, W - 2 * lx, 17)
        ky += KEY_LINE

def _stair_icon(x, y, hidden=False):
    """Small stair glyph; dashed outline if hidden."""
    dash = ' stroke-dasharray="3,2"' if hidden else ""
    fill = "#fff" if hidden else "#333"
    pts = f"{x},{y+14} {x},{y+9} {x+5},{y+9} {x+5},{y+4} {x+10},{y+4} {x+10},{y} {x+15},{y} {x+15},{y+14}"
    return f'<polygon points="{pts}" fill="{fill}" stroke="#333" stroke-width="1.5"{dash}/>'

LEGEND_GAP = 28        # horizontal space between legend entries
LEGEND_ROW_GAP = 12    # vertical space between legend rows
BOSS_R = {"neighborhood": 13, "borough": 22, "city": 30, "top": 38}


def _legend_entries(fl) -> List[Tuple[str, object, str]]:
    """(kind, detail, label) for each marker this map actually uses.

    Only listing what is on the map keeps a small floor from advertising the city
    and top-tier bosses it does not have -- every size below huge used to show all
    four boss tiers in the key regardless."""
    out = [("boss", "neighborhood", "Neighborhood boss")]
    if fl.borough_bosses:
        out.append(("boss", "borough", "Borough boss"))
    if fl.city_bosses:
        out.append(("boss", "city", "City boss"))
    if fl.top_boss:
        out.append(("boss", "top", f"{fl.top_tier_name or 'Top-tier'} boss"))
    out.append(("stair", False, "Stairwell"))
    if any(nb.hidden_stairs for nb in fl.neighborhoods):
        out.append(("stair", True, "Hidden stairwell"))
    out.append(("entry", None, "Entry"))
    return out


def _legend_half(kind, detail) -> float:
    """Half the height (and width) of one legend marker."""
    if kind == "boss":
        return BOSS_R[detail]
    return 8.0 if kind == "stair" else 9.0


def _legend_width(entry) -> float:
    kind, detail, label = entry
    # 6.2 px/char approximates 11px Helvetica closely enough to flow rows with.
    return 2 * _legend_half(kind, detail) + 8 + len(label) * 6.2 + LEGEND_GAP


def _legend_layout(entries, avail: float):
    """Flow entries into rows no wider than `avail`, as (rows, total height)."""
    rows, cur, cur_w = [], [], 0.0
    for e in entries:
        w = _legend_width(e)
        if cur and cur_w + w > avail:
            rows.append(cur)
            cur, cur_w = [], 0.0
        cur.append(e)
        cur_w += w
    if cur:
        rows.append(cur)
    height = sum(max(_legend_half(k, d) for k, d, _ in row) * 2 for row in rows)
    height += LEGEND_ROW_GAP * (len(rows) - 1)
    return rows, height


# ---------------------------------------------------------------------------
# Where a map draws each part of its floor, for the desktop app to find the
# part under a click. A map drawer notes each part as it draws it; nothing is
# noted (and nothing changes in the SVG) unless map_hits asked for it.
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class HitArea:
    """Where a map shows one part of its floor."""
    path: tuple              # from the floor, as the edit panel finds parts
    # "rect" (x, y, w, h), "circle" (cx, cy, r), or "sector" (cx, cy, r0, r1,
    # a0, a1): a slice of a ring, its angles in degrees clockwise from east, as
    # an SVG measures them (a pie slice has r0 0).
    shape: str
    box: tuple

    def contains(self, x: float, y: float) -> bool:
        if self.shape == "circle":
            cx, cy, r = self.box
            return (x - cx) ** 2 + (y - cy) ** 2 <= r * r
        if self.shape == "sector":
            cx, cy, r0, r1, a0, a1 = self.box
            if not r0 <= math.hypot(x - cx, y - cy) <= r1:
                return False
            return (math.degrees(math.atan2(y - cy, x - cx)) - a0) % 360 <= a1 - a0
        bx, by, w, h = self.box
        return bx <= x <= bx + w and by <= y <= by + h

    def outline(self, steps: int = 24) -> List[Tuple[float, float]]:
        """A sector's edge as points, to draw it with."""
        cx, cy, r0, r1, a0, a1 = self.box
        arc = [a0 + (a1 - a0) * k / steps for k in range(steps + 1)]
        pts = [(cx + r1 * math.cos(math.radians(a)), cy + r1 * math.sin(math.radians(a))) for a in arc]
        if r0 > 0:
            pts += [(cx + r0 * math.cos(math.radians(a)), cy + r0 * math.sin(math.radians(a)))
                    for a in reversed(arc)]
        else:
            pts.append((cx, cy))
        return pts

    def middle(self) -> Tuple[float, float]:
        """A point well inside: where to aim a click, or scroll to."""
        if self.shape == "circle":
            return self.box[0], self.box[1]
        if self.shape == "sector":
            cx, cy, r0, r1, a0, a1 = self.box
            a, r = math.radians((a0 + a1) / 2), (r0 + r1) / 2
            return cx + r * math.cos(a), cy + r * math.sin(a)
        bx, by, w, h = self.box
        return bx + w / 2, by + h / 2

    def bounds(self) -> Tuple[float, float, float, float]:
        """(x0, y0, x1, y1) around it."""
        if self.shape == "circle":
            cx, cy, r = self.box
            return cx - r, cy - r, cx + r, cy + r
        if self.shape == "sector":
            xs, ys = zip(*self.outline(90))
            return min(xs), min(ys), max(xs), max(ys)
        bx, by, w, h = self.box
        return bx, by, bx + w, by + h


_HITS = threading.local()


def _hit(path, shape: str, *box) -> None:
    """Note that a part of the floor is drawn here, if anyone asked."""
    hits = getattr(_HITS, "found", None)
    if hits is not None:
        hits.append(HitArea(tuple(path), shape, tuple(float(b) for b in box)))


def hit_at(hits: List[HitArea], x: float, y: float) -> Optional[HitArea]:
    """The part on top at a point of a map: the last drawn there, so a boss's
    line inside its neighborhood's square wins over the square."""
    return next((h for h in reversed(hits) if h.contains(x, y)), None)


def _boss_marker(cx, cy, tier, label):
    r = BOSS_R[tier]
    color = {"neighborhood": "#cd7f32", "borough": "#a8a9ad", "city": "#d4af37", "top": "#7a1f7a"}[tier]
    out = [f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{color}" stroke="#222" stroke-width="2"/>']
    glyph = {"neighborhood": "N", "borough": "B", "city": "C", "top": "★"}[tier]
    out.append(_text(cx, cy + 5, glyph, size=r, weight="bold", anchor="middle"))
    return out

def render_svg(fl: Floor, boss_stairs: bool) -> str:
    n = fl.grid
    W = max(PAD * 2 + CELL * n, 800)
    key_lines = len(fl.borough_bosses) + len(fl.city_bosses) + (1 if fl.top_boss else 0)
    # The legend is laid out before anything is emitted, because how many rows it
    # flows into decides the image height.
    legend_rows, legend_h = _legend_layout(_legend_entries(fl), W - PAD * 2)
    H = HEADER + PAD + CELL * n + 30 + legend_h + 28 + 18 * key_lines + PAD
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
         f'font-family="Helvetica, Arial, sans-serif">',
         f'<rect width="{W}" height="{H}" fill="#f6f2ea"/>']

    # Header
    o.append(_text(PAD, 32, f"Floor {fl.number} — {fl.name}", size=22, weight="bold"))
    lo, hi = FLOOR_CFG[fl.number]["mob_band"]
    o.append(_text(PAD, 54,
                   f"{fl.days} days  •  mobs L{lo}–{hi} ({fl.scaling})  •  janitor: "
                   f"{fl.janitor.name} L{fl.janitor_level}  •  seed {fl.seed}", size=12, fill="#555"))

    ox, oy = (W - CELL * n) // 2, HEADER + PAD

    # Neighborhood cells
    for i, nb in enumerate(fl.neighborhoods):
        x = ox + nb.col * CELL
        y = oy + nb.row * CELL
        color = MOB_PALETTE[nb.idx % len(MOB_PALETTE)]
        o.append(f'<rect x="{x}" y="{y}" width="{CELL}" height="{CELL}" fill="{color}" '
                 f'stroke="#555" stroke-width="1.5"/>')
        _hit(("neighborhoods", i), "rect", x, y, CELL, CELL)
        o.append(_text(x + 10, y + 26, nb.label, size=24, weight="bold"))
        o.append(_text(x + 42, y + 24, _fit(nb.name, 22), size=13, weight="bold"))
        o.append(_text(x + 10, y + 48, _fit(nb.mob.name, 30), size=12))
        _hit(("neighborhoods", i, "mob"), "rect", x + 6, y + 36, CELL - 12, 16)
        o.append(_text(x + 10, y + 64, f"Level {nb.level_range[0]}–{nb.level_range[1]}", size=12))
        o.append(_text(x + 10, y + 84, "Boss: " + _fit(nb.boss.name, 24), size=11, fill="#444"))
        o.append(_text(x + 10, y + 99, f"L{nb.boss.level}  •  {nb.safe_rooms} safe room"
                       + ("s" if nb.safe_rooms != 1 else "")
                       + ("  •  guild" if nb.tutorial_guild else ""), size=11, fill="#444"))
        _hit(("neighborhoods", i, "boss"), "rect", x + 6, y + 72, CELL - 12, 32)
        # neighborhood boss chamber, bottom-right corner
        bx, by = x + CELL - 30, y + CELL - 30
        o.extend(_boss_marker(bx, by, "neighborhood", ""))
        _hit(("neighborhoods", i, "boss"), "circle", bx, by, BOSS_R["neighborhood"] + 2)
        if nb.boss.has_stairwell:
            o.append(_stair_icon(bx - 32, by - 7))
        # hidden stairs, bottom-left
        for hs_i, _ in enumerate(nb.hidden_stairs):
            o.append(_stair_icon(x + 12 + hs_i * 22, y + CELL - 24, hidden=True))
        # entry
        if nb.is_entry:
            o.append(f'<rect x="{x+3}" y="{y+3}" width="{CELL-6}" height="{CELL-6}" fill="none" '
                     f'stroke="#c0392b" stroke-width="4"/>')
            o.append(_text(x + CELL // 2, y + CELL - 12, "ENTRY", size=14, weight="bold",
                           anchor="middle", fill="#c0392b"))

    # Borough outlines + bosses. Every block gets an outline; only blocks that actually
    # rolled a borough boss (see --borough-boss-rate) get a marker and stairwell icon.
    k = n // 2
    if k >= 1:
        blocks = [(0, 0, "Borough")] if k == 1 else \
                 [(br, bc, block_label(br, bc, k, "Borough")) for br in range(k) for bc in range(k)]
        for br, bc, bname in blocks:
            x, y = ox + bc * 2 * CELL, oy + br * 2 * CELL
            o.append(f'<rect x="{x}" y="{y}" width="{CELL*2}" height="{CELL*2}" fill="none" '
                     f'stroke="#222" stroke-width="4"/>')
            b = fl.borough_bosses.get(bname)
            if b:
                o.extend(_boss_marker(x + CELL, y + CELL, "borough", ""))
                _hit(("borough_bosses", bname), "circle", x + CELL, y + CELL, BOSS_R["borough"] + 2)
                if boss_stairs and b.has_stairwell:
                    o.append(_stair_icon(x + CELL + 26, y + CELL - 28))

    # City outlines + bosses. Every City gets a boss (unlike boroughs, no --city-boss-rate).
    c_side = n // 4
    if c_side >= 1:
        cities = [(0, 0, "City")] if c_side == 1 else \
                 [(cr, cc, block_label(cr, cc, c_side, "City")) for cr in range(c_side) for cc in range(c_side)]
        for cr, cc, cname in cities:
            x, y = ox + cc * 4 * CELL, oy + cr * 4 * CELL
            o.append(f'<rect x="{x}" y="{y}" width="{CELL*4}" height="{CELL*4}" fill="none" '
                     f'stroke="#000" stroke-width="7"/>')
            b = fl.city_bosses.get(cname)
            if b:
                o.extend(_boss_marker(x + CELL * 2, y + CELL * 2, "city", ""))
                _hit(("city_bosses", cname), "circle", x + CELL * 2, y + CELL * 2, BOSS_R["city"] + 2)
                if boss_stairs and b.has_stairwell:
                    o.append(_stair_icon(x + CELL * 2 + 40, y + CELL * 2 - 42))

    # Top-tier boss (County/State/Country/Continent): sits at the seam where all Cities
    # meet — only present once there's more than one City to oversee.
    if fl.top_boss:
        cx, cy = ox + n * CELL / 2, oy + n * CELL / 2
        o.extend(_boss_marker(cx, cy, "top", ""))
        _hit(("top_boss",), "circle", cx, cy, BOSS_R["top"] + 2)
        if boss_stairs and fl.top_boss.has_stairwell:
            o.append(_stair_icon(cx + 44, cy - 46))

    # Legend. Entries were previously pinned to hardcoded offsets on two fixed rows,
    # which put the top-tier circle (r=38, centred just 30px below a row whose city
    # circle already reaches 30px down) on top of the first row's marker and label.
    # Flowing them instead keeps every marker clear of its neighbours at any size.
    ly = oy + CELL * n + 30
    y = prev_half = 0.0
    for i, row in enumerate(legend_rows):
        half = max(_legend_half(k, d) for k, d, _ in row)
        y = ly + half if i == 0 else y + prev_half + LEGEND_ROW_GAP + half
        x = float(PAD)
        for kind, detail, label in row:
            h = _legend_half(kind, detail)
            if kind == "boss":
                o.extend(_boss_marker(x + h, y, detail, ""))
            elif kind == "stair":
                o.append(_stair_icon(x + h - 7.5, y - 7, hidden=detail))
            else:
                o.append(f'<rect x="{x}" y="{y-9}" width="18" height="18" fill="none" '
                         f'stroke="#c0392b" stroke-width="3"/>')
            o.append(_text(x + 2 * h + 8, y + 4, label, size=11))
            x += _legend_width((kind, detail, label))
        prev_half = half

    # Boss key
    lx = PAD
    ky = y + prev_half + 28
    if fl.top_boss:
        o.append(_text(lx, ky, f"{fl.top_tier_name} boss: {fl.top_boss.name} (L{fl.top_boss.level})",
                       size=12, weight="bold"))
        _hit(("top_boss",), "rect", lx, ky - 13, W - 2 * lx, 17)
        ky += 18
    for cname, b in fl.city_bosses.items():
        tag = "City" if n == 4 else f"City {cname}"
        o.append(_text(lx, ky, f"{tag} boss: {b.name} (L{b.level})", size=12, weight="bold"))
        _hit(("city_bosses", cname), "rect", lx, ky - 13, W - 2 * lx, 17)
        ky += 18
    for bname, b in fl.borough_bosses.items():
        tag = "Borough" if n == 2 else f"Borough {bname}"
        o.append(_text(lx, ky, f"{tag} boss: {b.name} (L{b.level})", size=12))
        _hit(("borough_bosses", bname), "rect", lx, ky - 13, W - 2 * lx, 17)
        ky += 18

    o.append("</svg>")
    return "\n".join(o)

def render_room_svg(nb: Neighborhood, fl: Floor) -> str:
    """Standalone section map: this neighborhood's room graph, laid out in BFS-depth columns
    with the Entrance at the left and the Boss Chamber at the deepest (rightmost) column."""
    from collections import deque
    W = 1000
    graph = {r.id: r.connects_to for r in nb.rooms}
    entrance_id = nb.rooms[0].id
    depth = {entrance_id: 0}
    queue = deque([entrance_id])
    while queue:
        cur = queue.popleft()
        for nxt in graph[cur]:
            if nxt not in depth:
                depth[nxt] = depth[cur] + 1
                queue.append(nxt)
    cols = {}
    for rid, d in depth.items():
        cols.setdefault(d, []).append(rid)
    max_depth = max(depth.values())

    # Ways out of this neighborhood that aren't its own corridors: crossings into
    # the neighborhoods beside it, each on the side it leads out of, and ways
    # into the boss chambers at its corners. Each gets a tag on its own edge or
    # corner of the map, which makes room for it there.
    owner = {r.id: n for n in getattr(fl, "neighborhoods", ()) for r in n.rooms}
    sides = {}
    for here, there in nb.crossings:
        nxt = owner.get(there)
        side = nxt and COMPASS4.get((nxt.row - nb.row, nxt.col - nb.col))
        if side and here in graph:
            sides[side] = (here, there, nxt)
    corners = {}
    for here, tier, corner in nb.chamber_ways:
        boss, path = chamber_boss(fl, nb, tier)
        if boss is not None and here in graph and corner in CORNERS:
            corners[corner] = (here, tier, boss, path)
    band_n = "north" in sides or any(c.startswith("north") for c in corners)
    band_s = "south" in sides or any(c.startswith("south") for c in corners)
    TAG_W, TAG_H = 190, 22
    CORNER_W = 240                      # a chamber's tag: its boss's marker, tier and name
    x0 = 12 + TAG_W + 24 if "west" in sides else 80
    x1 = W - 12 - TAG_W - 24 if "east" in sides else W - 80
    graph_top = 130 + (40 if band_n else 0)
    graph_bottom = graph_top + 210
    col_w = (x1 - x0) / max_depth
    pos = {}
    for d in sorted(cols):
        ids = cols[d]
        x = x0 + d * col_w
        for i, rid in enumerate(ids):
            y = graph_top + (i + 1) * (graph_bottom - graph_top) / (len(ids) + 1)
            pos[rid] = (x, y)

    # How each way runs: out of its room into the gap beside the room's column,
    # then up or down, to a tag above or below the rooms, or along a lane over or
    # under them to a tag at an edge or a corner. It never passes through another
    # room, so it can't be taken for a corridor.
    hop = min(col_w / 2, 36)
    lanes = {"top": graph_top - 14, "bottom": graph_bottom + 14}
    lane_use = {}                       # lane -> the stretch of it a way runs along
    gaps = []                           # where ways already run up or down

    open_lo = 12 + TAG_W + 6 if "west" in sides else 6        # clear of the side tags
    open_hi = W - 12 - TAG_W - 6 if "east" in sides else W - 6

    def gap(x, step):
        """A place in the gap beside a column for a way to run up or down,
        clear of any other way there, and of the tags at the sides."""
        if not open_lo <= x + step <= open_hi:
            step = -step
        gx = x + step
        while any(abs(gx - g) < 6 for g in gaps):
            gx += 10 if step > 0 else -10
        gaps.append(gx)
        return gx

    routes = []                         # (way, tag x, tag y, arrow or None, kind, what)
    # East and west first: they take the lanes, and the south band goes under a lane in use.
    for side in ("west", "east"):
        if side not in sides:
            continue
        here, there, nxt = sides[side]
        x, y = pos[here]
        gx = gap(x, -hop if side == "west" else hop)
        tx = 12 + TAG_W / 2 if side == "west" else W - 12 - TAG_W / 2
        out = -1 if side == "west" else 1
        edge = tx - out * TAG_W / 2
        stretch = (min(gx, edge), max(gx, edge))
        lane = "top" if y - graph_top <= graph_bottom - y else "bottom"
        busy = lane_use.get(lane)
        if busy and busy[0] < stretch[1] and stretch[0] < busy[1]:
            lane = "bottom" if lane == "top" else "top"
        lane_use[lane] = stretch
        ty = lanes[lane]
        tip = [(tx + out * (TAG_W / 2 + 9), ty), (tx + out * TAG_W / 2, ty - 6), (tx + out * TAG_W / 2, ty + 6)]
        routes.append(([(x, y), (gx, y), (gx, ty), (edge, ty)], tx, ty, tip, "crossing", (there, nxt)))

    corner_s = any(c.startswith("south") for c in corners)
    band_y = {"north": 109,
              "south": graph_bottom + 36 + (26 if "bottom" in lane_use else 0) + (14 if corner_s else 0)}
    for side in ("north", "south"):
        if side not in sides:
            continue
        here, there, nxt = sides[side]
        x, y = pos[here]
        # Clear of a corner's tag at either end of the band.
        lo = 12 + TAG_W / 2 + (CORNER_W + 10 if side + "west" in corners else 0)
        hi = W - 12 - TAG_W / 2 - (CORNER_W + 10 if side + "east" in corners else 0)
        gx = gap(x, hop if x + hop <= x1 else -hop)
        tx = min(max(gx, lo), hi)
        ty = band_y[side]
        up = -1 if side == "north" else 1
        edge = ty - up * TAG_H / 2                  # the tag's side facing the rooms
        tip = [(tx, edge + up * (TAG_H + 9)), (tx - 6, edge + up * TAG_H), (tx + 6, edge + up * TAG_H)]
        if not lo - TAG_W / 2 <= gx <= hi + TAG_W / 2:
            way = [(x, y), (gx, y), (gx, (edge + y) / 2), (tx, (edge + y) / 2), (tx, edge)]
        else:
            way = [(x, y), (gx, y), (gx, edge)]
        routes.append((way, tx, ty, tip, "crossing", (there, nxt)))
    for corner in CORNERS:
        if corner not in corners:
            continue
        here, tier, boss, path = corners[corner]
        x, y = pos[here]
        north, east = corner.startswith("north"), corner.endswith("east")
        gx = gap(x, hop if east else -hop)
        tx = W - 12 - CORNER_W / 2 if east else 12 + CORNER_W / 2
        ty = band_y["north" if north else "south"]
        edge = ty + TAG_H / 2 if north else ty - TAG_H / 2
        lane_y = edge + 8 if north else edge - 8     # just inside the band, clear of its tags
        way = [(x, y), (gx, y), (gx, lane_y), (tx, lane_y), (tx, edge)]
        routes.append((way, tx, ty, None, tier, (boss, path, east)))

    low = band_s or "bottom" in lane_use
    list_top = (graph_bottom + 20 + (46 if low else 0) + (26 if band_s and "bottom" in lane_use else 0)
                + (14 if corner_s else 0))
    H = list_top + 80 + 18 * (len(nb.rooms) + len(nb.corridor_encounters) + 3)

    # Where this neighborhood is in its floor, for noting what is drawn where: a
    # neighborhood whose rooms were re-rolled on their own has no floor to be in.
    at = next((("neighborhoods", i) for i, n in enumerate(getattr(fl, "neighborhoods", ()))
               if n is nb), None)

    def hit(rest, shape, *box):
        if at is not None:
            _hit(at + rest, shape, *box)

    o = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
         f'font-family="Helvetica, Arial, sans-serif">',
         f'<rect width="{W}" height="{H}" fill="#f6f2ea"/>']
    o.append(_text(30, 32, f"Floor {fl.number} \u2014 {nb.label}. {nb.name}", size=20, weight="bold"))
    hit((), "rect", 30, 12, W - 60, 26)
    o.append(_text(30, 54, f"{nb.mob.name} L{nb.level_range[0]}\u2013{nb.level_range[1]}  \u2022  "
                   f"boss: {nb.boss.name} L{nb.boss.level}  \u2022  {len(nb.rooms)} rooms  \u2022  "
                   f"seed {fl.seed}", size=12, fill="#555"))

    # Legend
    lx, ly_leg = 30, 76
    o.append(f'<circle cx="{lx}" cy="{ly_leg}" r="8" fill="#2e8b57" stroke="#222" stroke-width="1.5"/>')
    o.append(_text(lx + 14, ly_leg + 4, "Entrance", size=10))
    lx += 90
    o.append(f'<rect x="{lx-7}" y="{ly_leg-7}" width="14" height="14" fill="#3a6ea5" stroke="#222" stroke-width="1.5"/>')
    o.append(_text(lx + 14, ly_leg + 4, "Safe Room", size=10))
    lx += 100
    o.append(f'<circle cx="{lx}" cy="{ly_leg}" r="8" fill="#7a1f7a" stroke="#222" stroke-width="1.5"/>')
    o.append(_text(lx + 14, ly_leg + 4, "Guild Hall", size=10))
    lx += 100
    o.append(_stair_icon(lx - 7, ly_leg - 7, hidden=True))
    o.append(_text(lx + 14, ly_leg + 4, "Hidden Passage", size=10))
    lx += 130
    o.extend(_boss_marker(lx, ly_leg, "neighborhood", ""))
    o.append(_text(lx + 18, ly_leg + 4, "Boss Chamber", size=10))
    lx += 130
    o.append(f'<circle cx="{lx}" cy="{ly_leg}" r="8" fill="#cfcac0" stroke="#666" stroke-width="1.5"/>')
    o.append(_text(lx + 14, ly_leg + 4, "Other room (Den/Junction/Cache/Overlook/Shrine)", size=10))

    encounter_edges = {tuple(sorted((a, b))): text for a, b, text in nb.corridor_encounters}
    encounter_at = {tuple(sorted((a, b))): k for k, (a, b, _) in enumerate(nb.corridor_encounters)}
    drawn = set()
    for r in nb.rooms:
        for other in r.connects_to:
            key = tuple(sorted((r.id, other)))
            if key in drawn:
                continue
            drawn.add(key)
            x1, y1 = pos[r.id]
            x2, y2 = pos[other]
            hot = key in encounter_edges
            o.append(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" '
                     f'stroke="{"#b8860b" if hot else "#999"}" stroke-width="{2.5 if hot else 1.5}"/>')
            if hot:
                mx, my = (x1 + x2) / 2, (y1 + y2) / 2
                o.append(f'<circle cx="{mx}" cy="{my}" r="9" fill="#fff" stroke="#b8860b" stroke-width="2"/>')
                o.append(_text(mx, my + 4, "!", size=12, weight="bold", anchor="middle", fill="#b8860b"))
                hit(("corridor_encounters", encounter_at[key]), "circle", mx, my, 11)

    # The ways out, along the routes worked out above: a crossing's tag names the
    # neighborhood next door and the room it comes out in; a chamber's, its boss.
    for way, tx, ty, tip, kind, what in routes:
        ink = "#2e86c1" if kind == "crossing" else "#9a6b1f"
        o.append('<polyline points="' + " ".join(f"{px},{py}" for px, py in way) + '" fill="none" '
                 f'stroke="{ink}" stroke-width="1.8" stroke-dasharray="5,4"/>')
        tw = TAG_W if kind == "crossing" else CORNER_W
        o.append(f'<rect x="{tx - tw / 2}" y="{ty - TAG_H / 2}" width="{tw}" height="{TAG_H}" rx="4" '
                 f'fill="{"#eaf2f8" if kind == "crossing" else "#f6ecd9"}" stroke="{ink}" stroke-width="1.5"/>')
        if kind == "crossing":
            there, nxt = what
            o.append('<polygon points="' + " ".join(f"{px},{py}" for px, py in tip) + f'" fill="{ink}"/>')
            o.append(_text(tx, ty + 4, f"To {nxt.label}. {_fit(nxt.name, 19)} ({there})", size=10,
                           weight="bold", anchor="middle", fill="#1b4f72"))
            if at is not None:
                # A click opens the room it comes out in; a double-click, that room's map.
                k = next(k for k, r in enumerate(nxt.rooms) if r.id == there)
                j = next(j for j, n in enumerate(fl.neighborhoods) if n is nxt)
                _hit(("neighborhoods", j, "rooms", k), "rect", tx - TAG_W / 2, ty - TAG_H / 2, TAG_W, TAG_H)
        else:
            boss, path, east = what
            # The boss's marker at the tag's outer end, as the overview draws it.
            mx = tx + (CORNER_W / 2 - 13 if east else -(CORNER_W / 2 - 13))
            fill = {"borough": "#a8a9ad", "city": "#d4af37", "top": "#7a1f7a"}[kind]
            glyph = {"borough": "B", "city": "C", "top": "★"}[kind]
            o.append(f'<circle cx="{mx}" cy="{ty}" r="8" fill="{fill}" stroke="#222" stroke-width="1.5"/>')
            o.append(_text(mx, ty + 3.5, glyph, size=9, weight="bold", anchor="middle"))
            tier = chamber_word(fl, kind).capitalize()
            o.append(_text(tx + (-9 if east else 9), ty + 4, f"{tier} boss: {_fit(boss.name, 21)}", size=10,
                           weight="bold", anchor="middle", fill="#5a3d0c"))
            if at is not None:
                _hit(path, "rect", tx - CORNER_W / 2, ty - TAG_H / 2, CORNER_W, TAG_H)

    for j, r in enumerate(nb.rooms):
        x, y = pos[r.id]
        hit(("rooms", j), "circle", x, y, 14)
        if r.kind == "Boss Chamber":
            o.extend(_boss_marker(x, y, "neighborhood", ""))
        elif r.kind == "Hidden Passage":
            o.append(_stair_icon(x - 7, y - 7, hidden=True))
        elif r.kind == "Safe Room":
            o.append(f'<rect x="{x-10}" y="{y-10}" width="20" height="20" fill="#3a6ea5" stroke="#222" stroke-width="1.5"/>')
        elif r.kind == "Guild Hall":
            o.append(f'<circle cx="{x}" cy="{y}" r="11" fill="#7a1f7a" stroke="#222" stroke-width="1.5"/>')
        elif r.kind == "Entrance":
            o.append(f'<circle cx="{x}" cy="{y}" r="11" fill="#2e8b57" stroke="#222" stroke-width="1.5"/>')
        else:
            o.append(f'<circle cx="{x}" cy="{y}" r="9" fill="#cfcac0" stroke="#666" stroke-width="1.5"/>')
            o.append(_text(x, y + 4, r.kind[0], size=10, weight="bold", anchor="middle"))
        o.append(_text(x, y - 16, r.id, size=11, weight="bold", anchor="middle"))
    # The ids' hits after every marker's, so a click on an id picks its room
    # even where another room's marker sits under it.
    for j, r in enumerate(nb.rooms):
        x, y = pos[r.id]
        hit(("rooms", j), "rect", x - 16, y - 29, 32, 15)        # its id, above

    ly = list_top
    o.append(_text(30, ly, "Rooms:", size=13, weight="bold"))
    ly += 20
    leads = {}
    for side, (here, there, _) in sides.items():
        leads.setdefault(here, []).append(f"{side} to {there}")
    for corner, (here, tier, _, _) in corners.items():
        leads.setdefault(here, []).append(f"{corner} to the {chamber_word(fl, tier)} boss")
    for j, r in enumerate(nb.rooms):
        conn = ", ".join(r.connects_to) if r.connects_to else "none"
        conn += "".join(f"; {w}" for w in leads.get(r.id, []))
        o.append(_text(30, ly, f"{r.id} {r.kind}: {_fit(r.description, 90)} (\u2192 {conn})", size=11))
        hit(("rooms", j), "rect", 30, ly - 12, W - 60, 16)
        ly += 18
    if nb.corridor_encounters:
        ly += 8
        o.append(_text(30, ly, "Corridor encounters:", size=13, weight="bold"))
        ly += 20
        for k, (a_id, b_id, text) in enumerate(nb.corridor_encounters):
            o.append(_text(30, ly, f"{a_id} \u2194 {b_id}: {_fit(text, 100)}", size=11))
            hit(("corridor_encounters", k), "rect", 30, ly - 12, W - 60, 16)
            ly += 18

    o.append("</svg>")
    return "\n".join(o)

def floor_svg(fl, boss_stairs: bool) -> str:
    """The main map for any floor, as SVG source."""
    if isinstance(fl, Floor11):
        return render11_svg(fl)
    if isinstance(fl, Floor9):
        return render9_svg(fl)
    if isinstance(fl, Floor8):
        return render8_svg(fl)
    if isinstance(fl, Floor7):
        return render7_svg(fl)
    if isinstance(fl, Floor6):
        return render6_svg(fl)
    if isinstance(fl, Floor5):
        return render5_svg(fl)
    if isinstance(fl, Floor4):
        return render4_svg(fl)
    if isinstance(fl, Floor3):
        return render3_svg(fl)
    return render_svg(fl, boss_stairs)

@_at_crew_level
def floor_svgs(fl, boss_stairs: bool = True) -> List[Tuple[str, str]]:
    """Every map a floor produces, as (filename suffix, SVG source) pairs, in the
    order they should be shown. The main map's suffix is "" and it comes first;
    floors 1-2 add one room map per neighborhood, floor 10 is heat maps only
    (it has no overview map)."""
    if isinstance(fl, Floor10):
        return [(f"_heat{h.number}", render10_heat_svg(fl, h)) for h in fl.heats]
    out = [("", floor_svg(fl, boss_stairs))]
    if isinstance(fl, Floor):
        out += [(f"_room_{nb.label}", render_room_svg(nb, fl)) for nb in fl.neighborhoods]
    if isinstance(fl, Floor8):
        out += [(suffix, render8_svg(fl, phase)) for suffix, phase in floor8_maps(fl)]
    return out


def floor8_maps(fl) -> List[Tuple[str, int]]:
    """Floor 8's maps after its main one, the squad's own region: Phase 2's
    region, and the region a squad without a key goes to for Phase 3."""
    ph, nk = getattr(fl, "phase2", None), getattr(fl, "no_key", None)
    return ([("_phase2", 2)] if ph is not None and ph.region is not None else []) + \
           ([("_phase3", 3)] if nk is not None and nk.region is not None else [])


def part_map(fl, path) -> Optional[str]:
    """The map that shows a part of the floor up close, by its suffix as
    floor_svgs names maps: a neighborhood's room map for the neighborhood or
    anything in it, a heat's map for the heat. None for a part with no map of
    its own."""
    path = tuple(path)
    if isinstance(fl, Floor) and len(path) >= 2 and path[0] == "neighborhoods":
        return f"_room_{fl.neighborhoods[path[1]].label}"
    if isinstance(fl, Floor10) and len(path) >= 2 and path[0] == "heats":
        return f"_heat{fl.heats[path[1]].number}"
    if isinstance(fl, Floor8) and path:
        # The deckmasters are in Phase 2's region, on its map.
        suffix = {"phase2": "_phase2", "deckmasters": "_phase2", "no_key": "_phase3"}.get(path[0])
        if suffix in dict(floor8_maps(fl)):
            return suffix
    return None


@_at_crew_level
def map_hits(fl, suffix: str, boss_stairs: bool = True) -> List[HitArea]:
    """Where one of a floor's maps (named by its suffix, as floor_svgs names
    them) shows each part of the floor, in the order drawn: the map is drawn
    again, noting each part as it goes. Floors whose maps don't note their parts
    yet give none."""
    _HITS.found = []
    try:
        if suffix.startswith("_room_") and isinstance(fl, Floor):
            label = suffix[len("_room_"):]
            nb = next((n for n in fl.neighborhoods if n.label == label), None)
            if nb is not None:
                render_room_svg(nb, fl)
        elif suffix.startswith("_heat") and isinstance(fl, Floor10):
            heat = next((h for h in fl.heats if f"_heat{h.number}" == suffix), None)
            if heat is not None:
                render10_heat_svg(fl, heat)
        elif isinstance(fl, Floor8) and suffix in dict(floor8_maps(fl)):
            render8_svg(fl, dict(floor8_maps(fl))[suffix])
        elif not suffix:
            floor_svg(fl, boss_stairs)
        return _HITS.found
    finally:
        _HITS.found = None

def _write_svg(svg: str, path: str) -> None:
    if path.lower().endswith(".png"):
        _svg_to_png(svg, path)
    else:
        with open(path, "w", encoding="utf-8") as f:
            f.write(svg)

def write_image(fl, path: str, boss_stairs: bool) -> None:
    _write_svg(floor_svg(fl, boss_stairs), path)

def save_svgs(svgs: List[Tuple[str, str]], path: str) -> List[str]:
    """Write already-rendered (suffix, SVG) pairs, named off `path`, and return the
    paths written. A .png path converts each one; anything else is saved as SVG."""
    import os
    root, ext = os.path.splitext(path)
    out = []
    for suffix, svg in svgs:
        p = path if not suffix else f"{root}{suffix}{ext}"
        _write_svg(svg, p)
        out.append(p)
    return out

def write_images(fl, path: str, boss_stairs: bool = True) -> List[str]:
    """Render and write every map for `fl`, named off `path`."""
    return save_svgs(floor_svgs(fl, boss_stairs), path)

# ===========================================================================
# FLOOR 3 — THE OVER CITY
# Settlements (sanctuaries) on a grid of ruined wilderness regions.
# ===========================================================================

FLOOR3_CFG = {
    "mob_band": (8, 20),            # wilderness mobs
    "days": (8, 12),                # canon: 20 traditionally, AI forced 8
    "boss_offset": {"neighborhood": 8, "borough": 25},
    "city_boss_level": 85,          # canon Grimaldi
    "janitor_level": (8, 12),
    "guard_level": {"tiny": 60, "small": 65, "medium": 75, "large": 80, "xl": 90},
}

# grid, main settlement size, satellite sizes, boss counts, stairwells
SIZE3_CFG = {
    "small":  {"grid": 3, "main": "medium", "satellites": [],
               "neighborhood": 1, "borough": 0, "city": 0, "stairs": 1},
    "medium": {"grid": 4, "main": "large",  "satellites": ["small", "tiny", "tiny"],
               "neighborhood": 3, "borough": 1, "city": 0, "stairs": 2},
    "large":  {"grid": 5, "main": "xl",     "satellites": ["medium", "small", "small", "tiny", "tiny", "tiny"],
               "neighborhood": 6, "borough": 2, "city": 1, "stairs": 4},
}

LAW_TEXT = ("Don't mess with the NPCs. Attacking, robbing, or killing a citizen in view "
            "of a guard is a death sentence; there is no jail, and survivors are barred from "
            "the settlement for good. If no guard saw it and the NPC is dead, well. "
            "You might just get off scot-free.")

@dataclass
class Quest:
    title: str
    giver: str
    objective: str
    flavor: str
    reward: str
    unlocks: Optional[str] = None      # stairwell label

@dataclass
class Mayor:
    """Who runs a settlement: an NPC, not a boss, but a strong one. Statted from
    name, level and the settlement's size the way the Bestiary stats a mob, so
    changing the name or the level restats them."""
    name: str
    level: int
    background: str                    # what they were before the office
    kind: str                          # the build that background gives: brute, caster, ...

@dataclass
class Settlement:
    idx: int
    label: str
    name: str
    size: str
    row: int
    col: int
    race: str
    guard_level: int
    tutorial_guild: bool
    shops: List[str]
    race_guilds: List[str]
    class_guilds: List[str]
    club: bool
    quests: List[Quest]
    distance: int = 0
    hostile: bool = False
    on_river: bool = False
    mayor: Optional[Mayor] = None
    # An entrance to Club Vanquisher, the Desperado Club's counterpart; `club`
    # is the Desperado's. Floor 6 always has one of each outside Zockau.
    club_vanquisher: bool = False
    # The town takes up part of its cell. The rest is wilderness, with a mob of
    # its own and no boss, though one may wander in from a region nearby.
    outskirts: str = ""
    mob: Optional[Mob] = None
    level_range: Tuple[int, int] = (0, 0)

@dataclass
class Stairwell:
    label: str
    region_label: str
    condition: str

@dataclass
class Region:
    idx: int
    label: str
    name: str
    row: int
    col: int
    mob: Mob
    night: str
    level_range: Tuple[int, int]
    loot: str
    feature: str
    # Some night threats mean the listed mob only holds the region for half the
    # cycle. The other half gets its own mob, on the same level band, and
    # second_shift says which half that is -- "day" or "night".
    second_mob: Optional[Mob] = None
    second_shift: str = ""
    boss: Optional[Boss] = None
    # How many cells from here the region's boss wanders: every cell within that
    # many steps, settlements' outskirts included.
    roam_range: Optional[int] = None
    stairwell: Optional[Stairwell] = None
    distance: int = 0
    is_entry: bool = False
    river: Optional[str] = None
    flora: Optional[str] = None
    camp: Optional[str] = None

@dataclass
class Floor3:
    size: str
    name: str
    days: int
    janitor: Mob
    janitor_level: int
    elite: Elite
    grid: int
    cells: list                       # Settlement | Region, in row-major order
    stairs: List[Stairwell]
    scaling: str
    seed: int
    number: int = 3
    other_crawlers: List[CrawlerTeam] = field(default_factory=list)
    crew_level: Optional[int] = None    # the crew's highest level it was built for, if one was given

def grid_level_range(rng, band, scaling: str, dist: int, max_dist: int) -> Tuple[int, int]:
    """A Floor 3 or 6 cell's mob levels: rising with its distance from the hub,
    or rolled anywhere in the floor's band."""
    lo, hi = band
    if scaling == "distance" and max_dist > 0:
        # Rounded as the band is written, so a crew's level moves a cell's
        # levels whole (a half rounds to the even number, wherever it falls).
        s = _CREW["shift"]
        c = lo + (dist / max_dist) * (hi - lo) - s
        a = max(lo, int(round(c - 2)) + s)
        b = min(hi, int(round(c + 2)) + s)
        return (a, max(a, b))
    a = rng.randint(lo, hi - 2)
    return (a, min(hi, a + rng.randint(2, 4)))


class Generator3:
    FLOOR = 3

    def __init__(self, size, scaling, seed, days):
        # Each floor gets its own stream off the shared seed. Without this every
        # generator started from random.Random(seed), so two floors built from one
        # campaign seed drew the same cards in the same order out of the banks they
        # share: floors 3 and 6, which share this generator, came back at the same
        # seed with 85% of their loot, 83% of their features and a third of their
        # boss names in common. FLOOR is a class attribute so that a subclass can
        # say which floor it is without reaching into its parent's constructor.
        self.rng = random.Random(f"floor{self.FLOOR}|{seed}")
        self.seed = seed
        self.size = size
        self.scaling = scaling
        self.cfg = FLOOR3_CFG
        self.sc = SIZE3_CFG[size]
        self.days_override = days
        self.used = set()
        self.mech_decks = make_mechanic_decks(self.rng)
        self.mob_decks = mob_decks(self.rng)
        self.namer = BossNamer(self.rng, RUIN_ADJ)
        # Dealt rather than rolled, for the reasons in Generator.
        self.loot_deck = Deck(self.rng, LOOT_THEMES)
        self.feature_deck = Deck(self.rng, RUIN_FEATURES)
        # Quests too, and for the same reason with more force: a town posts three
        # times as many as it used to, so a large floor carries about thirty and
        # every component of them would otherwise be drawn from a bank of ten.
        self.quest_decks = {name: Deck(self.rng, bank) for name, bank in (
            ("objective", QUEST_OBJECTIVE), ("item", QUEST_ITEM),
            ("role", QUEST_GIVER_ROLE), ("reward", QUEST_REWARD),
            ("flavor", QUEST_FLAVOR), ("title", QUEST_TITLE))}
        self.night_deck = Deck(self.rng, NIGHT_THREATS)

    def _unique(self, fn):
        for _ in range(100):
            v = fn()
            if v not in self.used:
                break
        self.used.add(v)
        return v

    def settlement_name(self):
        return self._unique(lambda: self.rng.choice(SETTLEMENT_PREFIX) + self.rng.choice(SETTLEMENT_SUFFIX))

    def region_name(self):
        return self._unique(lambda: f"The {self.rng.choice(RUIN_ADJ)} {self.rng.choice(RUIN_PLACE)}")

    def make_mob(self) -> Mob:
        adj, noun = self._unique(lambda: mob_words(self.rng, 3))
        return describe_mob(self.rng, adj, noun, self.mob_decks)

    # Quests a settlement posts, by its size.
    QUESTS = {"tiny": 3, "small": 3, "medium": 6, "large": 6, "xl": 9}
    # Shops, race guildhalls, class guildhalls and a club, by a settlement's size.
    SETTLEMENT_COUNTS = {"tiny": (1, 0, 1, 0), "small": (2, 1, 2, 0), "medium": (3, 2, 3, 0),
                         "large": (4, 3, 4, 0), "xl": (6, 5, 6, 1)}

    def make_settlement(self, i, label, r, c, sz, dist, name=None) -> "Settlement":
        """A settlement of a size, without its quests. A name given keeps it."""
        n_shop, n_rg, n_cg, club = self.SETTLEMENT_COUNTS[sz]
        return Settlement(
            idx=i, label=label, name=name or self.settlement_name(), size=sz, row=r, col=c,
            race=self.rng.choice(NPC_RACES), guard_level=self.cfg["guard_level"][sz],
            tutorial_guild=sz in ("medium", "large", "xl"),
            shops=self.rng.sample(SHOPS, n_shop),
            race_guilds=sorted(self.rng.sample(RACE_GUILDS, n_rg)),
            class_guilds=sorted(self.rng.sample(CLASS_GUILDS, n_cg)),
            club=bool(club), quests=[], distance=dist)

    def make_boss(self, tier: str, mob: Mob, base: int) -> Boss:
        name = self.namer.name(mob.noun)
        self.used.add(name)              # shared with the settlement and region names
        sizes = {"neighborhood": (10, 18), "borough": (18, 35), "city": (35, 70)}[tier]
        sz = self.rng.randint(*sizes)
        form = self.rng.choice(BOSS_FORMS).format(
            size=sz, a_size=("an" if sz in (8, 11, 18) else "a"),
            noun_l=mob.noun.lower(), noun_sing=singular(mob.noun).lower())
        level = self.cfg["city_boss_level"] if tier == "city" else base + self.cfg["boss_offset"][tier]
        mech = boss_mechanics(self.mech_decks, tier)
        chamber = "roams the ruins; no fixed chamber"
        return Boss(name, tier, level, form, mech, chamber, False)

    def level_range(self, dist, max_dist):
        return grid_level_range(self.rng, self.cfg["mob_band"], self.scaling, dist, max_dist)

    def make_quest(self, s_name, region_names, settlement_names, mob_names, unlocks=None) -> Quest:
        d = self.quest_decks
        role = d["role"].draw()
        giver = f"{self.rng.choice(BOSS_FIRST)} the {role}"
        others = [n for n in settlement_names if n != s_name] or [s_name]
        # The subject is drawn before the objective rather than inline in the
        # format call, so the title can name the thing the quest is about. The old
        # five title forms all keyed off the giver's trade or the town, which a
        # town posting nine quests repeats immediately.
        item, region = d["item"].draw(), self.rng.choice(region_names)
        mob, elsewhere = self.rng.choice(mob_names), self.rng.choice(others)
        form = d["objective"].draw()
        obj = form.format(
            item=item, region=mid_phrase(region), mob=mob, settlement=elsewhere,
            giver=giver.split()[0], relative=self.rng.choice(QUEST_RELATIVE),
            role=d["role"].draw())
        # A title may only name a subject the objective actually used, or it
        # announces "The Price of the Town Charter" over a boundary dispute that
        # has no charter in it. Forms built from the giver's trade or the town
        # always fit, so there is always something to fall back on.
        subjects = {k for k in ("item", "region", "mob") if "{%s}" % k in form}
        for _ in range(8):
            title_form = d["title"].draw()
            if {k for k in ("item", "region", "mob") if "{%s}" % k in title_form} <= subjects:
                break
        # {settlement} in an objective is somewhere else; {town} in a title is the
        # place posting the quest. Two names because they are two things.
        title = title_form.format(
            role=cap_words(role.split(" (")[0].split(" who")[0]), town=s_name,
            item=cap_words(item), mob=mob, region=mid_phrase(region),
            giver=giver.split()[0])
        reward = d["reward"].draw()
        if unlocks:
            reward += f"; unlocks stairwell {unlocks}"
        return Quest(title, giver, obj, d["flavor"].draw(), reward, unlocks)

    def build(self) -> Floor3:
        n = self.sc["grid"]
        center = (n // 2, n // 2)
        cells = [(r, c) for r in range(n) for c in range(n)]

        # Settlement placement: main at center, satellites spread out.
        settle_pos = {center: self.sc["main"]}
        far = [p for p in cells if abs(p[0] - center[0]) + abs(p[1] - center[1]) >= 2]
        self.rng.shuffle(far)
        for sz in self.sc["satellites"]:
            for pos in far:
                if pos in settle_pos:
                    continue
                if all(abs(pos[0] - q[0]) + abs(pos[1] - q[1]) >= 2 for q in settle_pos):
                    settle_pos[pos] = sz
                    break
            else:  # fallback: allow adjacency rather than drop a settlement
                for pos in far:
                    if pos not in settle_pos:
                        settle_pos[pos] = sz
                        break

        # Entry: random edge cell that is not a settlement.
        edges = [p for p in cells if (p[0] in (0, n - 1) or p[1] in (0, n - 1)) and p not in settle_pos]
        entry = self.rng.choice(edges)
        max_dist = max(abs(r - center[0]) + abs(c - center[1]) for r, c in cells) or 1

        grid = {}
        for i, (r, c) in enumerate(cells):
            label = chr(ord("A") + i)
            dist = abs(r - center[0]) + abs(c - center[1])   # distance from the hub
            if (r, c) in settle_pos:
                grid[(r, c)] = self.make_settlement(i, label, r, c, settle_pos[(r, c)], dist)
            else:
                after_dark, shift = night_threat(self.night_deck.draw())
                grid[(r, c)] = Region(
                    idx=i, label=label, name=self.region_name(), row=r, col=c,
                    mob=self.make_mob(), night=after_dark,
                    # A threat that takes the listed mob off the board for half the
                    # day leaves the region to something else, so that something
                    # gets rolled here rather than left to the DM.
                    second_mob=self.make_mob() if shift else None, second_shift=shift,
                    level_range=self.level_range(dist, max_dist),
                    loot=self.loot_deck.draw(), feature=self.feature_deck.draw(),
                    distance=dist, is_entry=(r, c) == entry)

        regions = [v for v in grid.values() if isinstance(v, Region)]
        settlements = [v for v in grid.values() if isinstance(v, Settlement)]

        def neighbors(cell):
            return [grid[(cell.row + dr, cell.col + dc)] for dr, dc in ((1, 0), (-1, 0), (0, 1), (0, -1))
                    if (cell.row + dr, cell.col + dc) in grid]

        # Bosses: city boss farthest from hub, others random distinct regions.
        pool = regions[:]
        self.rng.shuffle(pool)
        if self.sc["city"]:
            far_reg = max(regions, key=lambda x: x.distance)
            far_reg.boss = self.make_boss("city", far_reg.mob, far_reg.level_range[1])
            pool.remove(far_reg)
        for tier, count in (("borough", self.sc["borough"]), ("neighborhood", self.sc["neighborhood"])):
            for _ in range(count):
                if not pool:
                    break
                reg = pool.pop()
                reg.boss = self.make_boss(tier, reg.mob, reg.level_range[1])
        for reg in regions:
            if reg.boss:
                adj = [x for x in neighbors(reg) if isinstance(x, Region)]
                # A boss used to roam to one neighbor, drawn here. How far it
                # roams is dealt after the floor is built now; the draw stays so
                # nothing after it on the floor moves.
                if adj:
                    self.rng.choice(adj)

        # Stairwells: distinct regions; condition depends on what's there.
        stairs = []
        cand = regions[:]
        self.rng.shuffle(cand)
        chosen = cand[: self.sc["stairs"]]
        region_names = [r.name for r in regions]
        mob_names = [r.mob.name for r in regions]
        settlement_names = [s.name for s in settlements]
        for k, reg in enumerate(chosen):
            slabel = f"S{k + 1}"
            roll = self.rng.random()
            if reg.boss and roll < 0.75:
                cond = f"guarded by {reg.boss.name} ({reg.boss.tier} boss, L{reg.boss.level}); opens on its death"
            elif roll < 0.8:
                st = min(settlements, key=lambda s_: abs(s_.row - reg.row) + abs(s_.col - reg.col))
                q = self.make_quest(st.name, region_names, settlement_names, mob_names, unlocks=slabel)
                st.quests.append(q)
                cond = f"locked; keyed to the quest \"{q.title}\" in {st.name}"
            else:
                cond = (f"locked; opens for a crawler holding the {self.rng.choice(BENEFIT_NAMES)} "
                        f"benefit (gamble — the benefit doesn't say which stairwell it fits)")
            sw = Stairwell(slabel, reg.label, cond)
            reg.stairwell = sw
            stairs.append(sw)

        # Ordinary quests.
        # Three times what this used to post. A large floor carries about thirty
        # quests across seven towns, which is why every component above is dealt
        # from a deck instead of rolled.
        qcount = self.QUESTS
        for st in settlements:
            while len(st.quests) < qcount[st.size]:
                st.quests.append(self.make_quest(st.name, region_names, settlement_names, mob_names))

        # Janitor.
        jan = self.make_mob()
        jan.quirk = self.rng.choice(JANITOR_MECHANICS) + " Emerge only at night."
        jan.description = "Janitor mob. " + jan.description

        # Elite.
        host = self.rng.choice(settlements)
        reg = self.rng.choice(regions)
        elite = Elite(
            name=f"{self.rng.choice(BOSS_FIRST)} {self.rng.choice(ELITE_TITLE)}",
            show=self.rng.choice(ELITE_SHOW).format(noun=singular(reg.mob.noun), adj=self.rng.choice(RUIN_ADJ)),
            form=self.rng.choice(ELITE_FORM).format(race=person_of(host.race)),
            plot_armor=self.rng.choice(PLOT_ARMOR), settlement=host.name, region=reg.name)

        days = self.days_override or self.rng.randint(*self.cfg["days"])
        name = f"The {self.rng.choice(RUIN_ADJ)} Over City"
        return Floor3(size=self.size, name=name, days=days, janitor=jan,
                      janitor_level=self.rng.randint(*self.cfg["janitor_level"]), elite=elite,
                      grid=n, cells=[grid[p] for p in cells], stairs=stairs,
                      scaling=self.scaling, seed=self.seed)


# A mayor is this many levels below their own town's guards: taking a
# settlement is part of the dungeon.
MAYOR_UNDER_GUARDS = (25, 30)


def _floor_words(v, out: set) -> set:
    """Every word written anywhere on a floor, outside the campaign's record."""
    if isinstance(v, str):
        out.update(re.findall(r"[A-Za-z]+", v))
    elif is_dataclass(v) and not isinstance(v, type):
        for k, x in vars(v).items():
            if k not in EDIT_HIDDEN:
                _floor_words(x, out)
    elif isinstance(v, dict):
        for x in v.values():
            _floor_words(x, out)
    elif isinstance(v, (list, tuple)):
        for x in v:
            _floor_words(x, out)
    return out


def add_mayors(fl) -> None:
    """Give every settlement on a Floor 3 or 6 that has no mayor one.

    Drawn on a stream of their own, after the floor is built: adding mayors moved
    nothing else on any floor. Every settlement draws in turn whether it needs a
    mayor or not, so a floor file from before mayors gets the ones a fresh build
    of its seed would. No first name is one already on the floor, a boss's or a
    quest giver's, and no two mayors share a background or an epithet."""
    if all(c.mayor for c in fl.cells if isinstance(c, Settlement)):
        return
    rng = random.Random(f"floor{fl.number}|{fl.seed}|mayors")
    used = _floor_words(fl, set())
    backgrounds, epithets = Deck(rng, MAYOR_BACKGROUND), Deck(rng, MAYOR_EPITHET)
    for st in fl.cells:
        if not isinstance(st, Settlement):
            continue
        first = rng.choice([n for n in BOSS_FIRST if n not in used] or BOSS_FIRST)
        used.add(first)
        bg = backgrounds.draw()
        mayor = Mayor(name=f"{first} {epithets.draw()}",
                      level=max(1, st.guard_level - rng.randint(*MAYOR_UNDER_GUARDS)),
                      background=bg["was"], kind=bg["kind"])
        if st.mayor is None:
            st.mayor = mayor


def mayor_points(st: Settlement) -> int:
    """A mayor's stat points a level, by the size of their settlement."""
    return MOB_BUILDS["mayor_points"].get(st.size, 1)


def roam_cap(grid: int) -> int:
    """The farthest a boss wanders, in cells, by the map's size: one on a small
    floor's 3x3, two on a medium 4x4, three on a large 5x5."""
    return max(1, grid - 2)


def roam_cells(fl, reg) -> list:
    """Every other cell within a region's boss's range, in the floor's order."""
    reach = reg.roam_range or 0
    return [c for c in fl.cells if c is not reg
            and abs(c.row - reg.row) + abs(c.col - reg.col) <= reach]


def wanderers(fl, cell) -> List[Tuple[int, "Region"]]:
    """(index, region) of each boss that may wander into a cell from elsewhere."""
    return [(j, c) for j, c in enumerate(fl.cells)
            if isinstance(c, Region) and c.boss and c is not cell
            and any(x is cell for x in roam_cells(fl, c))]


def add_roaming(fl) -> None:
    """Deal each boss on a Floor 3 or 6 how far it roams: one cell to the map's
    cap. Dealt on a stream of its own after the floor is built, so nothing else
    moved; a floor file from before ranges gets the ones a fresh build would."""
    regions = [c for c in fl.cells if isinstance(c, Region)]
    for r in regions:
        if "roams_to" in vars(r):                    # the one neighbor, before ranges
            delattr(r, "roams_to")
    if all(r.roam_range is not None for r in regions if r.boss):
        return
    rng = random.Random(f"floor{fl.number}|{fl.seed}|roaming")
    cap = roam_cap(fl.grid)
    for r in regions:
        if r.boss:
            reach = rng.randint(1, cap)
            if r.roam_range is None:
                r.roam_range = reach


def add_outskirts(fl) -> None:
    """Give the land around every Floor 3 or 6 settlement a description, a mob
    no other cell on the floor has, and that mob's levels by its distance from
    the hub, as a region's are. No boss: one may only wander in. Dealt on a
    stream of its own, so nothing else moved; every settlement draws in turn, so
    a floor file from before outskirts gets the ones a fresh build would."""
    settlements = [c for c in fl.cells if isinstance(c, Settlement)]
    if all(s.mob for s in settlements):
        return
    rng = random.Random(f"floor{fl.number}|{fl.seed}|outskirts")
    deck = Deck(rng, JUNGLE_OUTSKIRTS if fl.number == 6 else SETTLEMENT_OUTSKIRTS)
    # Their own decks, leaving out what the floor's mobs already have.
    decks = mob_decks(rng, [m for c in fl.cells for m in (getattr(c, "mob", None), getattr(c, "second_mob", None)) if m]
                      + [fl.janitor])
    band = (FLOOR6_CFG if fl.number == 6 else FLOOR3_CFG)["mob_band"]
    used = {m.name for c in fl.cells for m in (getattr(c, "mob", None), getattr(c, "second_mob", None)) if m}
    used.add(fl.janitor.name)
    hub = fl.grid // 2
    max_dist = max(abs(c.row - hub) + abs(c.col - hub) for c in fl.cells) or 1
    for s in settlements:
        for _ in range(100):
            adj, noun = mob_words(rng, fl.number)
            if f"{adj} {noun}" not in used:
                break
        mob = describe_mob(rng, adj, noun, decks)
        used.add(mob.name)
        levels = grid_level_range(rng, band, fl.scaling, s.distance, max_dist)
        outskirts = deck.draw()
        if s.mob is None:
            s.mob, s.level_range, s.outskirts = mob, levels, outskirts


def roam_line(fl, reg) -> str:
    cells = roam_cells(fl, reg)
    if not cells:
        return "  - Stays in this region."
    names = [c.label if isinstance(c, Region) else f"{c.label} (around {c.name})" for c in cells]
    r = reg.roam_range
    return f"  - Roams up to {r} cell{'' if r == 1 else 's'} from here: {', '.join(names)}."


def outskirts_lines(fl, st: Settlement) -> List[str]:
    o = []
    if st.outskirts:
        o.append(f"- **Around it:** {st.outskirts}.")
    if st.mob:
        lo, hi = st.level_range
        o.append(f"- **Mob:** {st.mob.name}, Level {lo}–{hi}")
        o.append(f"  - {st.mob.quirk}")
        o.append(f"  - *{st.mob.description}*")
    w = wanderers(fl, st)
    if w:
        o.append("- **Bosses that may wander in:** " + "; ".join(
            f"{r.boss.name} ({r.boss.tier} boss, Level {r.boss.level}) from {r.label}"
            for _, r in w) + ".")
    return o


def _settlement_svg(o: list, c: Settlement, x: int, y: int, ground: str, under=()) -> None:
    """A settlement's cell: the ground around it, anything that runs under the
    town (a river), and the town as a box in the top of the cell. The town's own
    lines go in the box; then _outskirts_svg."""
    fill = "#e8b4a0" if c.hostile else "#f2dfa8"
    stroke = "#8a1a1a" if c.hostile else "#8a5a1a"
    o.append(f'<rect x="{x}" y="{y}" width="{CELL}" height="{CELL}" fill="{ground}" stroke="#555" stroke-width="1.5"/>')
    o.extend(under)
    o.append(f'<rect x="{x + 6}" y="{y + 6}" width="{CELL - 12}" height="{TOWN_H}" fill="{fill}" '
             f'stroke="{stroke}" stroke-width="3"/>')


def _outskirts_svg(o: list, fl, c: Settlement, i: int, x: int, y: int) -> None:
    """Under the town's box: the mob around it, and who may wander in."""
    if c.name == fl.elite.settlement:
        o.append(_text(x + CELL - 14, y + TOWN_H, "ELITE", size=13, weight="bold", anchor="end", fill="#7a1f7a"))
        _hit(("elite",), "rect", x + CELL - 66, y + TOWN_H - 15, 56, 20)
    top = y + TOWN_H + 6
    if c.mob:
        o.append(_text(x + 10, top + 20, _fit(c.mob.name, 30), size=12))
        _hit(("cells", i, "mob"), "rect", x + 6, top + 8, CELL - 12, 16)
        o.append(_text(x + 10, top + 36, f"Level {c.level_range[0]}–{c.level_range[1]}", size=12))
    w = wanderers(fl, c)
    for k, (j, r) in enumerate(w[:2]):
        yy = top + 54 + 15 * k
        if k == 1 and len(w) > 2:
            o.append(_text(x + 10, yy, f"+{len(w) - 1} more may wander in", size=11, fill="#444"))
            break
        o.append(_text(x + 10, yy, f"Wanders in: " + _fit(r.boss.name, 18) + f" (L{r.boss.level})",
                       size=11, fill="#444"))
        _hit(("cells", j, "boss"), "rect", x + 6, yy - 12, CELL - 12, 15)


def mayor_build(st: Settlement) -> MobBuild:
    m = st.mayor
    return build_mob(m.name, m.level, "mayor", kind=m.kind, description=m.background,
                     well_built=True, per_level=mayor_points(st))


def mayors_note() -> List[str]:
    """How a mayor is statted, once, ahead of the settlements."""
    mb, k = MOB_BUILDS, CRAWLER_STATS["knobs"]
    lo, hi = MAYOR_UNDER_GUARDS
    sizes = ", ".join(f"{'XL' if size == 'xl' else size} {p}"
                      for size, p in mb["mayor_points"].items())
    return [f"Every settlement has a mayor: an NPC, not a boss, {lo} to {hi} levels below "
            f"their own town's guards, since taking a settlement is part of the dungeon. A "
            f"mayor is statted the way the Bestiary stats a mob, with points a level by the "
            f"size of their town ({sizes}), against an ordinary mob's "
            f"{mb['tier_points']['mob']} and a crawler's {k['points_per_level']}: every stat "
            f"starts at {mb['base']}, HP is CON x {k['hp_per_con']}, MP is INT, and melee "
            f"adds 1 per {k['attack_per']} STR.", ""]


def mayor_lines(st: Settlement) -> List[str]:
    m = st.mayor
    if m is None:
        return []
    b, per = mayor_build(st), mayor_points(st)
    stats = ", ".join(f"{s} {b.stats[s]}" for s in STAT_ORDER)
    return [f"- **Mayor:** {m.name}, a level {m.level} {person_of(st.race)}, once {m.background}.",
            f"  - {stats}; HP {b.hp:,}, MP {b.mp}, melee +{b.melee}. A {b.kind}'s build at "
            f"{per} point{'' if per == 1 else 's'} a level, with the stat points of a level "
            f"{b.even_for} crawler."]


def render3(fl: Floor3) -> str:
    settlements = [c for c in fl.cells if isinstance(c, Settlement)]
    regions = [c for c in fl.cells if isinstance(c, Region)]
    entry = next(r for r in regions if r.is_entry)
    bosses = [r.boss for r in regions if r.boss]
    lo, hi = FLOOR3_CFG["mob_band"]
    o = []
    o.append(f"# Floor 3 — {fl.name} ({fl.size})")
    o.append("")
    o.append("## Summary")
    o.append("")
    o.append(f"- **Countdown:** {fl.days} days")
    o.append(f"- **Zones:** {len(settlements)} settlements, {len(regions)} wilderness regions")
    o.append(f"- **Bosses:** {sum(b.tier=='neighborhood' for b in bosses)} neighborhood, "
             f"{sum(b.tier=='borough' for b in bosses)} borough, {sum(b.tier=='city' for b in bosses)} city (all roam)")
    o.append(f"- **Stairwells:** {len(fl.stairs)}, all locked")
    for sw in fl.stairs:
        reg = next(r for r in regions if r.label == sw.region_label)
        o.append(f"  - {sw.label} in {reg.label} ({reg.name}): {sw.condition}")
    o.append(f"- **Wilderness mob levels:** {lo}–{hi} ({fl.scaling} scaling from the main settlement)")
    o.append("- **Day/night:** mobs roam at all hours but are far more dangerous at night; see each region's night line.")
    o.append(f"- **Janitor mob:** {fl.janitor.name} (Level {fl.janitor_level}). {fl.janitor.quirk}")
    o.append(f"  - *{fl.janitor.description}*")
    o.append(f"- **Law:** {LAW_TEXT}")
    o.append(f"- **Elite:** {fl.elite.name} — star of *{fl.elite.show}*. {fl.elite.form[0].upper() + fl.elite.form[1:]}. "
             f"Based in {fl.elite.settlement}; storyline plays out in {fl.elite.region}. {fl.elite.plot_armor}")
    o.append(f"- **Entry point:** {entry.label} — {entry.name} ({compass(entry.row, entry.col, fl.grid)})")
    o.append(f"- **Seed:** {fl.seed}")
    o.append("")
    o.append("## Layout")
    o.append("")
    o.append("North is at the top. Each cell is a settlement or a wilderness region, by its letter.")
    o.append("")

    def notes(c):
        if isinstance(c, Settlement):
            return ["settlement"]
        return [w for w, on in (("entry", c.is_entry), ("stairwell", c.stairwell),
                                ("boss", c.boss)) if on]

    o.extend(layout_table([[(c.label, notes(c)) for c in fl.cells[r * fl.grid:(r + 1) * fl.grid]]
                           for r in range(fl.grid)]))
    o.append("")
    o.extend(layout_where([
        ("Settlement", "Settlements", [c.label for c in settlements]),
        ("Entry", "Entries", [c.label for c in regions if c.is_entry]),
        ("Stairwell", "Stairwells", [c.label for c in regions if c.stairwell]),
        ("Boss", "Bosses", [c.label for c in regions if c.boss]),
    ]))
    o.append("")

    o.append("## Settlements")
    o.append("")
    o += mayors_note()
    for st in settlements:
        o.append(f"### {st.label}. {st.name} ({st.size} {st.race.lower()} settlement)")
        o.append("")
        o.append(f"- **Location:** {compass(st.row, st.col, fl.grid)}. Guards: Level {st.guard_level}. "
                 f"Safe-room inn present{'; tutorial guild hall' if st.tutorial_guild else ''}"
                 f"{'; nightclub access (Desperado-style)' if st.club else ''}"
                 f"{'; Club Vanquisher entrance' if st.club_vanquisher else ''}.")
        o += mayor_lines(st)
        o.append(f"- **Shops:** {', '.join(st.shops)}")
        o.append(f"- **Race guildhalls:** {', '.join(st.race_guilds) if st.race_guilds else 'none'}")
        o.append(f"- **Class guildhalls:** {', '.join(st.class_guilds)}")
        o.append("- **Quests:**")
        for q in st.quests:
            o.append(f"  - **{q.title}** — from {q.giver}. {q.objective} Reward: {q.reward}.")
            o.append(f"    - *{q.flavor}*")
        o += outskirts_lines(fl, st)
        o.append("")

    o.append("## Wilderness Regions")
    o.append("")
    for reg in regions:
        adj = [c.label for c in fl.cells if abs(c.row - reg.row) + abs(c.col - reg.col) == 1]
        o.append(f"### {reg.label}. {reg.name}")
        o.append("")
        o.append(f"- **Location:** {compass(reg.row, reg.col, fl.grid)}. Adjacent to {', '.join(adj)}. "
                 f"Distance from hub: {reg.distance}{' (ENTRY)' if reg.is_entry else ''}.")
        o.append(f"- **Mob:** {reg.mob.name}, Level {reg.level_range[0]}–{reg.level_range[1]}")
        o.append(f"  - {reg.mob.quirk}")
        o.append(f"  - Night: {reg.night}")
        o.append(f"  - *{reg.mob.description}*")
        o += second_mob_lines(reg)
        if reg.boss:
            b = reg.boss
            o.append(f"- **{b.tier.title()} Boss:** {b.name} (Level {b.level})")
            o.append(f"  - Form: {b.form}.")
            o.append(roam_line(fl, reg))
            o.append(f"  - Mechanic: {b.mechanic}")
            o.append(f"  - Drops: a {boss_box(b.tier, fl.number)}")
        if reg.stairwell:
            o.append(f"- **Stairwell {reg.stairwell.label}:** {reg.stairwell.condition}.")
        o.append(f"- **Loot theme:** {reg.loot}")
        o.append(f"- **Notable feature:** {reg.feature}")
        o.append("")
    o.extend(crawler_section(fl))
    return "\n".join(o)

# How tall a settlement's town is in its cell; the rest is its outskirts.
TOWN_H = 140


def _mayor_svg(c: Settlement, i: int, x: int, y: int) -> List[str]:
    """A settlement cell's mayor line, with its baseline at y."""
    if c.mayor is None:
        return []
    _hit(("cells", i, "mayor"), "rect", x + 6, y - 12, CELL - 12, 16)
    return [_text(x + 10, y, f"Mayor L{c.mayor.level}: " + _fit(c.mayor.name, 26),
                  size=11, fill="#444")]


def settlement_guild_rows(fl) -> List[Tuple[tuple, str]]:
    """Every settlement's guilds, for the key under the map: the tutorial guild
    hall, then its race and its class guildhalls. A settlement with none is left
    out."""
    rows = []
    for i, c in enumerate(fl.cells):
        if not isinstance(c, Settlement):
            continue
        parts = ((["tutorial guild hall"] if c.tutorial_guild else [])
                 + ([f"race: {', '.join(c.race_guilds)}"] if c.race_guilds else [])
                 + ([f"class: {', '.join(c.class_guilds)}"] if c.class_guilds else []))
        if parts:
            rows.append((("cells", i), f"{c.label} {c.name}: " + "; ".join(parts)))
    return rows


def _roam_svg(c: "Region") -> str:
    r = c.roam_range or 0
    return f"roams {r} cell{'' if r == 1 else 's'}" if r else "stays here"


def render3_svg(fl: Floor3) -> str:
    n = fl.grid
    W = max(PAD * 2 + CELL * n, 800)
    stairs_lines = len(fl.stairs)
    guilds = _key_block(settlement_guild_rows(fl), W, PAD, "Guildhalls, by settlement")
    H = HEADER + PAD + CELL * n + LEGEND + 18 * (stairs_lines + 1) + _key_height(guilds) + PAD
    ox, oy = (W - CELL * n) // 2, HEADER + PAD
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" font-family="Helvetica, Arial, sans-serif">',
         f'<rect width="{W}" height="{H}" fill="#f6f2ea"/>',
         _text(PAD, 32, f"Floor 3 — {fl.name}", size=22, weight="bold")]
    lo, hi = FLOOR3_CFG["mob_band"]
    o.append(_text(PAD, 54, f"{fl.days} days  •  wilderness mobs L{lo}–{hi} ({fl.scaling})  •  janitor: "
                   f"{fl.janitor.name} L{fl.janitor_level}  •  seed {fl.seed}", size=12, fill="#555"))
    for i, c in enumerate(fl.cells):
        x, y = ox + c.col * CELL, oy + c.row * CELL
        _hit(("cells", i), "rect", x, y, CELL, CELL)
        if isinstance(c, Settlement):
            _settlement_svg(o, c, x, y, "#d9d6cf")
            o.append(_text(x + 10, y + 26, c.label, size=24, weight="bold"))
            o.append(_text(x + 42, y + 24, _fit(c.name, 22), size=13, weight="bold"))
            o.append(_text(x + 10, y + 48, f"{c.size.upper()} settlement — {c.race}", size=12))
            o.append(_text(x + 10, y + 64, f"Guards L{c.guard_level}  •  inn" + ("  •  guild" if c.tutorial_guild else "")
                           + ("  •  club" if c.club else ""), size=11, fill="#444"))
            o += _mayor_svg(c, i, x, y + 80)
            o.append(_text(x + 10, y + 98, "Shops: " + _fit(", ".join(c.shops), 32), size=11, fill="#444"))
            o.append(_text(x + 10, y + 114, f"Quests: {len(c.quests)}", size=11, fill="#444"))
            if c.quests:
                _hit(("cells", i, "quests"), "rect", x + 6, y + 102, CELL - 12, 16)
            if any(q.unlocks for q in c.quests):
                o.append(_text(x + 10, y + 130, "Unlocks: " + ", ".join(q.unlocks for q in c.quests if q.unlocks),
                               size=11, weight="bold", fill="#8a5a1a"))
                _hit(("cells", i, "quests"), "rect", x + 6, y + 118, CELL - 12, 16)
            _outskirts_svg(o, fl, c, i, x, y)
        else:
            o.append(f'<rect x="{x}" y="{y}" width="{CELL}" height="{CELL}" fill="#d9d6cf" stroke="#555" stroke-width="1.5"/>')
            o.append(_text(x + 10, y + 26, c.label, size=24, weight="bold"))
            o.append(_text(x + 42, y + 24, _fit(c.name, 22), size=13, weight="bold"))
            o.append(_text(x + 10, y + 48, _fit(c.mob.name, 30), size=12))
            _hit(("cells", i, "mob"), "rect", x + 6, y + 36, CELL - 12, 16)
            o.append(_text(x + 10, y + 64, f"Level {c.level_range[0]}–{c.level_range[1]}", size=12))
            if c.boss:
                o.append(_text(x + 10, y + 84, f"{c.boss.tier.title()} boss: " + _fit(c.boss.name, 18), size=11, fill="#444"))
                roam = _roam_svg(c)
                o.append(_text(x + 10, y + 99, f"L{c.boss.level}, {roam}", size=11, fill="#444"))
                _hit(("cells", i, "boss"), "rect", x + 6, y + 72, CELL - 12, 32)
                o.extend(_boss_marker(x + CELL - 30, y + CELL - 30, c.boss.tier, ""))
                _hit(("cells", i, "boss"), "circle", x + CELL - 30, y + CELL - 30, BOSS_R[c.boss.tier] + 2)
            if c.stairwell:
                o.append(_stair_icon(x + 12, y + CELL - 26))
                o.append(_text(x + 32, y + CELL - 12, f"{c.stairwell.label} (locked)", size=11, weight="bold"))
                _hit(("cells", i, "stairwell"), "rect", x + 8, y + CELL - 30, 100, 24)
            if c.is_entry:
                o.append(f'<rect x="{x+3}" y="{y+3}" width="{CELL-6}" height="{CELL-6}" fill="none" stroke="#c0392b" stroke-width="4"/>')
                o.append(_text(x + CELL // 2, y + CELL - 12, "ENTRY", size=14, weight="bold", anchor="middle", fill="#c0392b"))
    ly = oy + CELL * n + 30
    lx = PAD
    o.extend(_boss_marker(lx + 13, ly, "neighborhood", "")); o.append(_text(lx + 32, ly + 4, "Neighborhood boss", size=11))
    o.extend(_boss_marker(lx + 170, ly, "borough", "")); o.append(_text(lx + 198, ly + 4, "Borough boss", size=11))
    o.extend(_boss_marker(lx + 320, ly, "city", "")); o.append(_text(lx + 356, ly + 4, "City boss", size=11))
    o.append(_stair_icon(lx + 440, ly - 8)); o.append(_text(lx + 462, ly + 4, "Locked stairwell", size=11))
    o.append(f'<rect x="{lx+580}" y="{ly-9}" width="18" height="18" fill="#f2dfa8" stroke="#8a5a1a" stroke-width="3"/>')
    o.append(_text(lx + 604, ly + 4, "Settlement", size=11))
    o.append(f'<rect x="{lx+690}" y="{ly-9}" width="18" height="18" fill="none" stroke="#c0392b" stroke-width="3"/>')
    o.append(_text(lx + 714, ly + 4, "Entry", size=11))
    ky = ly + 52
    for k, sw in enumerate(fl.stairs):
        o.append(_text(lx, ky, f"{sw.label} ({sw.region_label}): {_fit(sw.condition, 110)}", size=12))
        _hit(("stairs", k), "rect", lx, ky - 13, W - 2 * lx, 17)
        ky += 18
    o.append(_text(lx, ky, f"Elite: {fl.elite.name} — {fl.elite.show} (based in {fl.elite.settlement})", size=12, fill="#7a1f7a"))
    _hit(("elite",), "rect", lx, ky - 13, W - 2 * lx, 17)
    _draw_key(o, guilds, lx, ky + KEY_LINE + KEY_GAP, W)
    o.append("</svg>")
    return "\n".join(o)

# ===========================================================================
# FLOOR 4 — THE IRON TANGLE
# Colored rail lines from trainyards (ring 10) toward the Abyss (436).
# ===========================================================================

FLOOR4_CFG = {
    "days": 10,                    # this season; the 'normal' allotment is 15
    "normal_days": 15,
    "mob_band": (15, 30),
    "janitor_level": (16, 20),
    "stairwell_numbers": [12, 24, 36, 48, 72],
    "spawn_range": (73, 140),
    "mimic_station": 433,
    "employee_portal": 435,
    "abyss": 436,
    "yard_ring": 10,
    "mimic_level": 80,
    # What every mob and crew member on the floor is hooked on, and what aboard
    # call it.
    "drug": "Rev-Up Amazing Cure-All Vitamin Immunity Shot",
    "drug_short": "Rev-Up",
    # The interdiction depot, where the repair carts wait for a derailment; the
    # books put it at 75 and its carts at five times a train's speed.
    "depot": 75,
    "cart_speed": 5,
    # Getting around. The books give the anchors: a stop every 2 to 20 minutes,
    # about three days to ride from 11 to 435, stations a block or two apart up
    # to 72, and 40 or 50 miles apart out past 300. The curves between them are
    # ours: minutes per stop climb evenly from the first figure to the second,
    # and the spacing holds at block_miles up to 72, then grows by the same
    # factor each station until it reaches far_miles at far_station.
    "ride_minutes": (2, 18),
    "block_miles": 0.15,
    "far_station": 300,
    "far_miles": 45,
    "walk_mph": 3,
}

SIZE4_CFG = {
    "small":  {"lines": 2, "named": 1, "hubs": 1},
    "medium": {"lines": 4, "named": 2, "hubs": 1},
    "large":  {"lines": 7, "named": 3, "hubs": 2},
}

F4_RULES = [
    "No early descent. Stairwells open six hours before collapse and not before.",
    "Every colored line has a stairwell at stations 12, 24, 36, 48 and 72, and nowhere else. Crawlers spawn past 72, so the game is getting backwards.",
    "A transfer station has a safe room only if its number is prime (11, 13, 17 and so on). Transfers ending in 1 also have a Desperado Club; those ending in 9, a Club Vanquisher.",
    "Exit-only caverns sit at every fifth station. Mobs disembark there for their Rev-Up shot from the supplier; a rollercoaster track at the back runs to the trainyard.",
    "A train can be derailed, and a steam engine with nobody tending it builds pressure until it blows. Either one brings the interdiction crews out of station 75.",
    "Control sigils are glowing circles that stop one kind of mob from passing. Only a crawler with a knack for finding the way out can see them. The showrunners switch them on and off, not the dungeon, and they break easily.",
    "Mobs get off every five stops. A mob that misses its stop panics; it cannot stay aboard and live. They break into cars 10 and 15, never car 5.",
    "Trains reset to the trainyard (ring 10) after every run. Employees remember 435, then blink, then they are boarding again.",
]


def _is_prime(n: int) -> bool:
    return n > 1 and all(n % d for d in range(2, int(n ** 0.5) + 1))


# -- getting around the Iron Tangle ------------------------------------------------
# Station n's "gap" is the stretch from n to n + 1. Trains run one way only, from
# the yard toward the Abyss, so a ride always goes up the numbers.

def f4_gap_minutes(n: int) -> float:
    """Minutes a colored-line train takes from station n to n + 1, stop included."""
    c = FLOOR4_CFG
    lo, hi = c["ride_minutes"]
    first, last = c["yard_ring"] + 1, c["employee_portal"] - 1
    return lo + (hi - lo) * (min(max(n, first), last) - first) / (last - first)


def f4_gap_miles(n: int) -> float:
    """How far apart stations n and n + 1 are."""
    c = FLOOR4_CFG
    edge = c["stairwell_numbers"][-1]
    if n < edge:
        return c["block_miles"]
    growth = (c["far_miles"] / c["block_miles"]) ** (1 / (c["far_station"] - edge))
    # Held at far_miles past far_station: left to grow, the last gap before the
    # Abyss would be over a thousand miles.
    return c["block_miles"] * growth ** (min(n, c["far_station"]) - edge)


def f4_ride_minutes(a: int, b: int) -> float:
    """Riding a colored line from station a to station b, a before b."""
    return sum(f4_gap_minutes(n) for n in range(a, b))


def f4_walk_miles(a: int, b: int) -> float:
    """The tunnel between two stations, either way round."""
    lo, hi = sorted((a, b))
    return sum(f4_gap_miles(n) for n in range(lo, hi))


def f4_walk_minutes(a: int, b: int) -> float:
    return f4_walk_miles(a, b) / FLOOR4_CFG["walk_mph"] * 60


def duration_text(minutes: float) -> str:
    """"about 25 minutes", "about 7 hours", "about 2 days and 18 hours"."""
    m = round(minutes)
    if m < 60:
        n = max(5, int(5 * round(m / 5)))
        return f"about {n} minutes"
    hours = round(m / 60)
    if hours < 24:
        return f"about {hours} hour{'s' if hours != 1 else ''}"
    days, hours = divmod(hours, 24)
    text = f"about {days} day{'s' if days != 1 else ''}"
    return text + (f" and {hours} hour{'s' if hours != 1 else ''}" if hours else "")


@dataclass
class Station:
    number: int
    kind: str                     # spawn | stairwell | transfer | exit_cavern
    note: str
    transfer_to: List[str] = field(default_factory=list)
    has_stairwell: bool = False
    safe_room: bool = False
    hub_lines: int = 0            # a hub: how many lines meet here, most not detailed

    # What a transfer station has follows from its number: a safe room if it is
    # prime, a Desperado Club if it ends in 1, a Club Vanquisher if it ends in 9.
    # Only transfers have any of them. A hub is dealt, not numbered.
    @property
    def desperado(self) -> bool:
        return bool(self.transfer_to) and self.number % 10 == 1

    @property
    def vanquisher(self) -> bool:
        return bool(self.transfer_to) and self.number % 10 == 9

    def amenities(self) -> List[str]:
        return ([name for name, has in (("safe room", self.safe_room),
                                        ("Desperado Club", self.desperado),
                                        ("Club Vanquisher", self.vanquisher)) if has]
                + ([f"hub of {self.hub_lines} lines"] if self.hub_lines else []))


@dataclass
class RailLine:
    color: str
    hex: str
    yard: str
    engineer: str
    engineer_species: str
    line_mob: Mob
    roster: List[str]
    withdrawal: str               # how this line's crew and mobs take it
    spawn: int
    stations: List[Station]
    stage2_day: int = 0           # the day withdrawal reaches stage 2 on this line
    stage3_day: int = 0
    mob_levels: Tuple[int, int] = (0, 0)   # the line mob's band, as its roster line gives it


@dataclass
class NamedTrain:
    name: str
    stock: str
    interval: int
    cars: int
    stops: List[Tuple[str, int]]   # (line color, station number)
    entry: str
    gimmick: str
    crew: Mob
    # The quest boarding starts: title, objective, minutes, reward, failure.
    quest: Optional[dict] = None


@dataclass
class Floor4:
    size: str
    name: str
    days: int
    janitor: Mob
    janitor_level: int
    lines: List[RailLine]
    named: List[NamedTrain]
    mimic_tell: str
    story: List[str]
    seed: int
    number: int = 4
    other_crawlers: List[CrawlerTeam] = field(default_factory=list)
    crew_level: Optional[int] = None    # the crew's highest level it was built for, if one was given
    # One pick per withdrawal stage: {"symptom", "toll", "risen"}, from WITHDRAWAL.
    withdrawal: List[dict] = field(default_factory=list)
    last_day: List[str] = field(default_factory=list)
    stair_notes: Dict[int, str] = field(default_factory=dict)   # by station number
    # The five stairwell stations, each where one kind of ghoul gathers: number,
    # name, ghoul {name, level, does, from}, feed, tide, opening, and at one of
    # them a merged boss.
    ghoul_stations: List[dict] = field(default_factory=list)
    # Safe rooms are businesses: number, lines, business {name, what, offers},
    # proprietor, quest. Hubs: number, lines, n_lines, shops, guilds, sight, quest.
    safe_rooms: List[dict] = field(default_factory=list)
    hubs: List[dict] = field(default_factory=list)
    quests: List[Quest] = field(default_factory=list)      # every station quest
    achievements: List[list] = field(default_factory=list)
    supplier: dict = field(default_factory=dict)       # who hands out the shots
    hr: dict = field(default_factory=dict)             # the non-combatants at 435
    depot: dict = field(default_factory=dict)          # station 75's repair carts
    mimic_spawn: dict = field(default_factory=dict)    # what the Station Mimic belches up
    yards: dict = field(default_factory=dict)          # supervisor, and a feature per yard
    special_lines: dict = field(default_factory=dict)  # the backward line and the staff line


class Generator4:
    FLOOR = 4

    def __init__(self, size, seed, days):
        self.rng = random.Random(f"floor{self.FLOOR}|{seed}")
        self.seed = seed
        self.size = size
        self.cfg = FLOOR4_CFG
        self.sc = SIZE4_CFG[size]
        self.days_override = days
        self.used = set()
        self.mech_decks = make_mechanic_decks(self.rng)
        self.mob_decks = mob_decks(self.rng)

    def _unique(self, fn):
        for _ in range(100):
            v = fn()
            if v not in self.used:
                break
        self.used.add(v)
        return v

    def make_mob(self) -> Mob:
        adj, noun = self._unique(lambda: mob_words(self.rng, 4))
        return describe_mob(self.rng, adj, noun, self.mob_decks)

    def build(self) -> Floor4:
        n_lines = self.sc["lines"]
        colors = self.rng.sample(list(LINE_COLORS), n_lines)
        lo, hi = self.cfg["mob_band"]
        c = self.cfg
        days = self.days_override or c["days"]
        # Each line declines at its own pace, as a fraction of the countdown, so
        # a five-day floor gets a five-day decline rather than stages dated past
        # the collapse.
        paces = _pick_distinct(self.rng, WITHDRAWAL["pace"], n_lines)

        lines: List[RailLine] = []
        for color, pace in zip(colors, paces):
            mob = self.make_mob()
            spawn = self.rng.randint(*c["spawn_range"])
            lvl_a = self.rng.randint(lo, hi - 5)
            roster = [
                f"Porters and conductors (L{lvl_a}–{lvl_a + 4}), board at {c['yard_ring']}",
                f"{mob.name} (L{lvl_a + 2}–{lvl_a + 7}), board at {self.rng.choice([15, 20, 25, 30])}",
                "Janitor ghouls, board at 12",
                "Engineer, aboard from the yard; only leaves the cab for a derailment",
            ]
            # Stage 3 by the last day at the latest, and stage 2 at least a day
            # before it, however short the countdown.
            stage3 = min(days, max(3, math.ceil(days * pace["stage3"])))
            stage2 = max(1, min(stage3 - 1, max(2, math.ceil(days * pace["stage2"]))))
            lines.append(RailLine(
                color=color, hex=LINE_COLORS[color], yard=self.rng.choice("ABCDEFGHIJKLMNOPQ"),
                engineer=f"{self.rng.choice(BOSS_FIRST)} the {self.rng.choice(['7th', 'Elder', 'Unblinking', 'Punctual', 'Second-Shift', 'Late'])}",
                engineer_species=self.rng.choice(ENGINEER_SPECIES),
                line_mob=mob, roster=roster, withdrawal=pace["text"],
                spawn=spawn, stations=[], stage2_day=stage2, stage3_day=stage3,
                mob_levels=(lvl_a + 2, lvl_a + 7)))

        # The five stairwell stations are the same five numbers on every line, so
        # each gets one note for the floor rather than one per line.
        stairs = c["stairwell_numbers"]
        stair_notes = dict(zip(stairs, _pick_distinct(self.rng, STATION_FLAVOR["stairwell"],
                                                      len(stairs))))

        stmap = {ln.color: {} for ln in lines}
        # A transfer is one station on two lines, so one note: the safe room at
        # 103 is the same safe room whichever line the party arrives on. Dealt
        # from decks, so two transfers on a floor differ while the bank lasts.
        transfer_notes = {}
        transfer_deck = Deck(self.rng, STATION_FLAVOR["transfer"])
        # A safe room is a business: the station's note names it, and the Safe
        # Rooms and Hubs section has its proprietor, what it offers, and a quest.
        business_deck = Deck(self.rng, SAFE_ROOMS4["businesses"])
        businesses = {}

        def transfer_note(number):
            if number not in transfer_notes:
                if _is_prime(number):
                    b = businesses[number] = business_deck.draw()
                    transfer_notes[number] = f"Safe room: {b['name']}, {b['what']}."
                else:
                    transfer_notes[number] = transfer_deck.draw()
            return transfer_notes[number]

        def add(ln, number, kind, **kw):
            d = stmap[ln.color]
            if number in d:
                st = d[number]
                if kind == "transfer":
                    st.transfer_to.extend(kw.get("transfer_to", []))
                    st.safe_room = _is_prime(number)
                    # A transfer landing on a line's spawn platform: if it makes
                    # a safe room, the business is what that line should say too.
                    if st.safe_room:
                        st.note = transfer_note(number)
                return st
            if kind == "stairwell":
                note = stair_notes[number]
            elif kind == "transfer":
                note = transfer_note(number)
            else:
                note = self.rng.choice(STATION_FLAVOR[kind]) if kind in STATION_FLAVOR else ""
            st = Station(number, kind, note, list(kw.get("transfer_to", [])),
                         has_stairwell=(kind == "stairwell"),
                         safe_room=(kind == "transfer" and _is_prime(number)))
            d[number] = st
            return st

        for ln in lines:
            add(ln, ln.spawn, "spawn")
            for num in stairs:
                add(ln, num, "stairwell")
            cav = ((ln.spawn // 5) + 1) * 5
            add(ln, cav, "exit_cavern")
            add(ln, self.rng.choice([15, 20, 25, 30, 35, 40, 45, 50, 55, 60, 65, 70]), "exit_cavern")

        # Transfers: spanning path + extras so the network is connected. Never on
        # a multiple of five (the exit caverns) or a stairwell station. The first
        # is always prime: a safe room is only ever at a prime transfer, and the
        # lines a floor details should share at least one.
        order = lines[:]
        self.rng.shuffle(order)
        pairs = [(order[i], order[i + 1]) for i in range(len(order) - 1)]
        extra = max(0, n_lines - 2)
        for _ in range(extra):
            a, b = self.rng.sample(lines, 2)
            pairs.append((a, b))
        for i, (a, b) in enumerate(pairs):
            top = min(max(a.spawn, b.spawn) + 40, 420)
            choices = [n for n in range(11, top + 1)
                       if n % 5 and n not in stairs and (i or _is_prime(n))]
            num = self.rng.choice(choices)
            add(a, num, "transfer", transfer_to=[b.color])
            add(b, num, "transfer", transfer_to=[a.color])

        # Most stations on the Iron Tangle are transfers, to far more lines than a
        # floor details, and a prime one is a safe room. So each line also meets
        # lines the floor does not detail: at a prime in each stretch a party uses
        # -- the yard to the stairwells, the stairwells to its spawn, and ahead of
        # that -- unless it already has a safe room there. At a number no other
        # line here uses, where there is one: two lines at the same number read as
        # one station. Where there is not, it meets the line that has it.
        undetailed = Deck(self.rng, [col for col in LINE_COLORS if col not in colors])
        edge = stairs[-1]
        for ln in lines:
            mine = stmap[ln.color]
            top = min(ln.spawn + 40, 420)
            for first, last in ((11, edge - 1), (edge + 1, ln.spawn - 1), (ln.spawn + 1, top)):
                primes = [n for n in range(first, last + 1) if _is_prime(n)]
                if not primes or any(n in mine for n in primes):
                    continue
                taken = {n for d in stmap.values() for n in d}
                free = [n for n in primes if n not in taken]
                if free:
                    add(ln, self.rng.choice(free), "transfer", transfer_to=[undetailed.draw()])
                    continue
                num = self.rng.choice(primes)
                other = next(o for o in lines if num in stmap[o.color])
                add(ln, num, "transfer", transfer_to=[other.color])
                add(other, num, "transfer", transfer_to=[ln.color])
        for ln in lines:
            ln.stations = sorted(stmap[ln.color].values(), key=lambda s_: s_.number)

        # Hubs: transfers where many lines meet -- far more than the floor details --
        # with shops and guilds. Not a safe room where there is a choice: a hub
        # is a concourse, and a safe room is somebody's business.
        transfers = sorted({st.number for ln in lines for st in ln.stations if st.transfer_to})
        plain = [n for n in transfers if not _is_prime(n)]
        hub_numbers = sorted(self.rng.sample(plain, min(self.sc["hubs"], len(plain)))
                             if plain else transfers[:1])
        hubs = []
        lo_lines, hi_lines = HUBS4["lines"]
        for num in hub_numbers:
            through = [ln.color for ln in lines
                       if any(st.number == num and st.transfer_to for st in ln.stations)]
            n_lines = self.rng.randint(max(lo_lines, len(through)), hi_lines)
            for ln in lines:
                for st in ln.stations:
                    if st.number == num and st.transfer_to:
                        st.hub_lines = n_lines
            hubs.append({"number": num, "lines": through, "n_lines": n_lines,
                         "shops": self.rng.sample(HUBS4["shops"], 2),
                         "guilds": self.rng.sample(HUBS4["guilds"], self.rng.randint(1, 2)),
                         "sight": self.rng.choice(HUBS4["sights"])})

        # Named trains: loops over 3-4 detailed stations on 2+ lines. Not the
        # stairwell stations: every line has all five, and a loop of them would
        # crowd out everything else.
        named = []
        # Every named train starts a quest when boarded, none the same on a floor.
        train_quests = Deck(self.rng, TRAIN_QUESTS4["quests"])
        for _ in range(self.sc["named"]):
            name = self._unique(lambda: f"{self.rng.choice(NAMED_PREFIX)} {self.rng.choice(NAMED_SUFFIX)}")
            k = self.rng.randint(3, 4)
            stops = []
            pool = [(ln.color, st.number) for ln in lines for st in ln.stations
                    if st.kind != "stairwell"]
            self.rng.shuffle(pool)
            seen_lines = set()
            for color, num in pool:
                if len(stops) >= k:
                    break
                if color in seen_lines and len(seen_lines) < min(2, n_lines):
                    continue
                stops.append((color, num))
                seen_lines.add(color)
            if self.rng.random() < 0.5:
                stops.append(("Abyss", c["abyss"]))
            crew = self.make_mob()
            tq = train_quests.draw()
            minutes = self.rng.randint(*TRAIN_QUESTS4["minutes"])
            quest = {"title": tq["title"], "minutes": minutes,
                     "objective": tq["objective"].format(minutes=minutes, crew=crew.name),
                     "reward": tq["reward"],
                     "failure": tq["failure"].format(minutes=minutes, crew=crew.name)}
            named.append(NamedTrain(
                name=name, stock=self.rng.choice(NAMED_STOCK),
                interval=self.rng.choice([30, 45, 48, 60, 75, 90, 120]),
                cars=self.rng.choice([2, 3, 6, 12, 24, 38, 40]),
                stops=stops, entry=self.rng.choice(NAMED_ENTRY),
                gimmick=self.rng.choice(NAMED_GIMMICK), crew=crew, quest=quest))

        jan = self.make_mob()
        jan.quirk = self.rng.choice(JANITOR_MECHANICS) + " Board at station 12 and ride to 435."
        jan.description = "Janitor mob. " + jan.description
        story = self.rng.sample(F4_STORY, 2)
        # Withdrawal for the whole floor: one symptom, toll and risen form per
        # stage, and two things that happen on the last day.
        withdrawal = [{"symptom": self.rng.choice(st["symptoms"]),
                       "toll": self.rng.choice(st["toll"]),
                       "risen": self.rng.choice(st["risen"])}
                      for st in WITHDRAWAL["stages"]]
        last_day = self.rng.sample(WITHDRAWAL["last_day"], 2)
        janitor_level = self.rng.randint(*c["janitor_level"])
        ghoul_stations = self._ghoul_stations(stairs, stair_notes, days, jan, janitor_level,
                                              withdrawal)

        # Each safe room's proprietor has a quest, and so does each hub's
        # noticeboard. Built last, since a quest can send the party to a ghoul
        # station.
        decks = self._quest_decks()
        owners = Deck(self.rng, SAFE_ROOMS4["proprietors"])
        safe_rooms, quests = [], []
        for num in sorted(businesses):
            owner = f"{owners.draw()}, {self.rng.choice(SAFE_ROOMS4['species'])}"
            q = self._station_quest(num, owner.split(",")[0], lines, ghoul_stations, decks)
            through = [ln.color for ln in lines
                       if any(st.number == num and st.transfer_to for st in ln.stations)]
            others = sorted({col for ln in lines for st in ln.stations if st.number == num
                             for col in st.transfer_to} - set(colors))
            safe_rooms.append({"number": num, "lines": through, "others": others,
                               "business": businesses[num], "proprietor": owner, "quest": q})
            quests.append(q)
        for hub in hubs:
            hub["quest"] = self._station_quest(hub["number"], "the station noticeboard", lines,
                                               ghoul_stations, decks)
            quests.append(hub["quest"])

        # The floor's systems: who hands out the shots, who meets the crew at 435,
        # the repair depot at 75, the mimic's spawn, the yards, the special lines.
        depot = {"carts": self.rng.randint(*DEPOT4["carts"]),
                 "repair": self.rng.choice(DEPOT4["repair_crews"]),
                 "security": self.rng.choice(DEPOT4["security"]),
                 "controls": self.rng.choice(DEPOT4["controls"]),
                 "state": self.rng.choice(DEPOT4["states"])}
        yard_letters = sorted({ln.yard for ln in lines})
        yards = {"supervisor": dict(self.rng.choice(YARDS4["supervisors"])),
                 "features": dict(zip(yard_letters, self.rng.sample(YARDS4["features"],
                                                                    len(yard_letters))))}
        special = {k: self.rng.choice(SPECIAL_LINES4[k])
                   for k in ("backward", "backward_how", "staff", "staff_how")}

        return Floor4(size=self.size, name=f"The {self.rng.choice(NAMED_PREFIX)} Tangle", days=days,
                      janitor=jan, janitor_level=janitor_level,
                      lines=lines, named=named, mimic_tell=self.rng.choice(MIMIC_TELL),
                      story=story, seed=self.seed, withdrawal=withdrawal,
                      last_day=last_day, stair_notes=stair_notes,
                      ghoul_stations=ghoul_stations, safe_rooms=safe_rooms, hubs=hubs,
                      quests=quests, achievements=[list(a) for a in ACHIEVEMENTS4],
                      supplier=dict(self.rng.choice(SUPPLIERS4)), hr=dict(self.rng.choice(HR4)),
                      depot=depot, mimic_spawn=dict(self.rng.choice(MIMIC_MINIONS4)),
                      yards=yards, special_lines=special)

    def _quest_decks(self) -> dict:
        """What every station quest on a floor is dealt from, and the titles the
        floor has used."""
        sq = STATION_QUESTS4
        return {"objective": Deck(self.rng, sq["objectives"]), "item": Deck(self.rng, sq["items"]),
                "title": Deck(self.rng, sq["titles"]), "reward": Deck(self.rng, sq["rewards"]),
                "flavor": Deck(self.rng, sq["flavor"]), "titled": set()}

    def _station_quest(self, number, giver, lines, ghoul_stations, decks) -> Quest:
        """A quest given at a station: by a safe room's proprietor, or posted on a
        hub's noticeboard. It sends the party along a line that stops there."""
        ln = self.rng.choice([ln for ln in lines
                              if any(st.number == number and st.transfer_to
                                     for st in ln.stations)])
        elsewhere = [st.number for st in ln.stations
                     if st.number != number and st.kind != "stairwell"]
        caverns = [st.number for st in ln.stations if st.kind == "exit_cavern"]
        gs = self.rng.choice(ghoul_stations)
        item = decks["item"].draw()
        form = decks["objective"].draw()
        objective = form.format(item=item, line=ln.color,
                                station=f"station {self.rng.choice(elsewhere)}",
                                mob=ln.line_mob.name, cavern=self.rng.choice(caverns),
                                ghoul_station=gs["name"], ghoul_number=gs["number"])
        # A title names the item only if the objective has one, and a noticeboard
        # is not somebody a favor can be for. No two quests on a floor share one: a
        # title skipped for one quest is still in the deck when it reshuffles,
        # behind titles already used. Two decks' worth of draws always takes in
        # one whole pass, so a title is reused only when every one that fits is.
        bare = re.sub(r"^(?:a|an|the)\s+", "", item)
        title = None
        for _ in range(2 * len(decks["title"].items)):
            title_form = decks["title"].draw()
            if "{Item}" in title_form and "{item}" not in form:
                continue
            if "{giver}" in title_form and giver.startswith("the "):
                continue
            title = title_form.format(giver=giver, line=ln.color, Item=cap_words(bare))
            if title not in decks["titled"]:
                break
        decks["titled"].add(title)
        return Quest(title, giver, objective, decks["flavor"].draw(), decks["reward"].draw())

    def _ghoul_stations(self, stairs, stair_notes, days, jan, janitor_level, withdrawal):
        """Who gathers at each of the five stairwell stations, and what it means.

        Station 12 is the janitors': they board there already. The other four
        hold what each stage of withdrawal raises, and one ghoul from the bank, in
        an order dealt per floor. At one of those four, enough of them together
        merge into a boss."""
        gs = GHOUL_STATIONS
        others = [dict(w["risen"], source=f"what stage {n} of withdrawal raises")
                  for n, w in enumerate(withdrawal, start=1)]
        others.append(dict(self.rng.choice(gs["ghouls"]), source="made here, not by withdrawal"))
        self.rng.shuffle(others)
        ghouls = [{"name": jan.name, "level": [janitor_level, janitor_level],
                   "does": "they board here, ride to 435, and clean up whatever the floor "
                           "leaves lying about",
                   "source": "the floor's janitors"}] + others
        early = max(1, round(days * 0.3))
        mid = max(early, round(days * 0.5))
        late = max(mid, days - 1)
        names = self.rng.sample(gs["names"], len(stairs))
        feeds = self.rng.sample(gs["feeds"], len(stairs))
        tides = self.rng.sample(gs["tides"], len(stairs))
        openings = self.rng.sample(gs["openings"], len(stairs))
        sigils = self.rng.sample(SIGILS4, len(stairs))
        merge_at = self.rng.choice(stairs[1:])
        merged = self.rng.choice(gs["merged"])
        stations = []
        for i, num in enumerate(stairs):
            stations.append({
                "number": num, "name": names[i], "stair": stair_notes[num],
                "ghoul": ghouls[i], "feed": feeds[i],
                "tide": tides[i].format(early=early, mid=mid, late=late),
                "opening": openings[i],
                "sigil": sigils[i].format(ghoul=ghouls[i]["name"]),
                "merged": merged if num == merge_at else None})
        return stations


def _miles_text(miles: float) -> str:
    if miles < 1:
        return "under a mile"
    n = round(miles)
    return f"{n} mile{'s' if n != 1 else ''}"


def _lines_text(colors: List[str]) -> str:
    if len(colors) == 1:
        return f"{colors[0]} Line"
    return f"{', '.join(colors[:-1])} and {colors[-1]} Lines"


def _quest_lines(q: Quest, label: str) -> List[str]:
    return [f"- **{label} — {q.title}.** {q.objective} Reward: {q.reward}.",
            f"  - *{q.flavor}*"]


def _safe_rooms_and_hubs4(fl: Floor4) -> List[str]:
    """The safe rooms the detailed lines pass, each somebody's business, and the
    hubs where far more lines meet than the floor details."""
    o = ["## Safe Rooms and Hubs", "",
         "A safe room on the Iron Tangle is somebody's business, and its proprietor always "
         "has something that needs doing. Only a prime-numbered transfer has one, and most "
         "stations are transfers, so every line here has at least one between the yard and "
         "the stairwells, one between the stairwells and where its crawlers start, and one "
         "ahead of that. A hub is where far more lines meet than this floor details: a "
         "concourse with shops and guilds, and a noticeboard.", ""]
    for sr in fl.safe_rooms:
        b = sr["business"]
        st = next(s for ln in fl.lines for s in ln.stations
                  if s.number == sr["number"] and s.transfer_to)
        also = [a for a in st.amenities() if a != "safe room"]
        change = f"; change for the {_lines_text(sr['others'])}" if sr["others"] else ""
        o.append(f"### {sr['number']} — {b['name']} ({_lines_text(sr['lines'])}{change})")
        o.append("")
        o.append(f"- **What it is:** {b['what']}."
                 + (f" Also here: {', '.join(also)}." if also else ""))
        o.append(f"- **Proprietor:** {sr['proprietor']}.")
        o.append(f"- **On offer:** {b['offers']}.")
        o += _quest_lines(sr["quest"], "Proprietor's quest")
        o.append("")
    for h in fl.hubs:
        o.append(f"### {h['number']} — Hub, {h['n_lines']} lines ({_lines_text(h['lines'])} "
                 f"among them)")
        o.append("")
        o.append(f"- **Shops:** {'; '.join(h['shops'])}.")
        o.append(f"- **Guilds:** {'; '.join(h['guilds'])}.")
        o.append(f"- **Also:** {h['sight']}.")
        o += _quest_lines(h["quest"], "On the noticeboard")
        o.append("")
    return o


def _getting_around4(fl: Floor4) -> List[str]:
    """How a colored-line train is made up, and how long anything takes."""
    c = FLOOR4_CFG
    first, end, edge = c["yard_ring"] + 1, c["employee_portal"], c["stairwell_numbers"][-1]
    lo, hi = c["ride_minutes"]
    o = ["## Getting Around", "",
         "Every colored-line train is made up the same way. Crawlers start the floor aboard "
         "one, with their party, in the passenger cars.", "",
         "| Car | Who rides in it |", "| --- | --- |",
         "| 1 | The engineer, in the cab. |",
         "| 5 | The employee break room, and the conductor. No mob ever comes in. |",
         "| 10 | The porters. Mobs board here. |",
         f"| 15 | The janitors: {fl.janitor.name}. Mobs board here too. |",
         "| The rest | Passengers. This is where crawlers ride. |", ""]
    o.append(f"The trains run one way only, from the yard toward the Abyss. A full run from "
             f"{first} to {end} takes {duration_text(f4_ride_minutes(first, end))}: near the "
             f"yard a stop comes every {lo} minutes, and by the far end every {hi} or so.")
    o.append("")
    o.append(f"Up to {edge} the stations are a block or two apart, and the whole stretch from "
             f"{first} to {edge} can be walked in {duration_text(f4_walk_minutes(first, edge))} "
             f"({_miles_text(f4_walk_miles(first, edge))}) if nothing is in the tunnel. Past "
             f"{edge} they spread out, until by station {c['far_station']} they are "
             f"{c['far_miles']} miles apart. Each line below says how long its crawlers have "
             f"before their train reaches {end}, and how far they are from the stairwells on foot.")
    o.append("")
    sp = fl.special_lines
    o.append("Two services run outside the colored lines:")
    o.append("")
    o.append(f"- **{sp['backward'][0].upper() + sp['backward'][1:]}** is the only train that "
             f"runs the other way, from the stairwell stations back toward the yard: "
             f"{sp['backward_how']}.")
    o.append(f"- **{sp['staff'][0].upper() + sp['staff'][1:]}** is for the staff only: "
             f"{sp['staff_how']}.")
    o.append("")
    return o


def _depot4(fl: Floor4) -> List[str]:
    """Station 75, where the repair carts wait for something to come off the rails."""
    c, d = FLOOR4_CFG, fl.depot
    at, speed = c["depot"], c["cart_speed"]
    first, end = c["yard_ring"] + 1, c["employee_portal"]
    return [
        f"## Station {at}: the Interdiction Depot", "",
        f"Where the floor's repair carts wait. Every line's tracks run past its sidings, so "
        f"a cart can reach any of them.", "",
        f"- **The carts:** {d['carts']} of them, flat-topped, twelve-wheeled, and {speed} "
        f"times as fast as a train in either direction: from {at} out to {end} in "
        f"{duration_text(f4_ride_minutes(at, end) / speed)}, or back to the yard in "
        f"{duration_text(f4_ride_minutes(first, at) / speed)}.",
        f"- **The crews:** {d['repair']} do the repairs; {d['security']} keep an eye on "
        f"them, because the company does not trust the {d['repair']}.",
        f"- **Making one go:** {d['controls']}.",
        "- **The scoop:** the front of every cart is a scoop that clears the line by sending "
        "whatever it picks up somewhere else: to a train yard, or into the Abyss. Switching "
        "between them takes ten seconds.",
        "- **When they go out:** whenever a train comes off its rails or a boiler blows, "
        "anywhere on the floor.",
        f"- **Right now:** {d['state']}", ""]


def _tail4(fl: Floor4) -> List[str]:
    """The last three stations on every line."""
    c, hr, sp = FLOOR4_CFG, fl.hr, fl.mimic_spawn
    return [
        "## The Tail", "",
        "The last three stations, the same on every line.", "",
        f"### {c['mimic_station']} — The Station Mimic", "",
        f"- **What it is:** advertised as a transit hub, and a city boss "
        f"(L{c['mimic_level']}): a station-sized mouth waiting for a train to pull in. The "
        f"tell is that {fl.mimic_tell}.",
        "- **Fighting it:** blunt weapons and spells do nothing. Only cutting works, and it "
        "does not die until more than half of it has been cut away.",
        f"- **What it belches up:** {sp['name']} (L{sp['level'][0]}–{sp['level'][1]}): "
        f"{sp['does']}.", "",
        f"### {c['employee_portal']} — End of the Line", "",
        "- **What it is:** the last stop for passengers on every line. The crew get off "
        f"here and portal home to the yard; the cars go on to {c['abyss']} to be dumped in "
        "the pit, with anyone still aboard.",
        f"- **Who meets the crew:** the **{hr['name']}**, {hr['what']}. {hr['does'][0].upper()}"
        f"{hr['does'][1:]}. Non-combatants: they do not fight.", "",
        f"### {c['abyss']} — The Abyss", "",
        "- **What it is:** a bare platform, one steep stair, and an hour's climb to a catwalk "
        "over the pit. The pit is a mile across and thousands of feet deep, and the wreckage "
        "of every train that ever reached it burns at the bottom while the janitors pick "
        "through it.",
        "- **Flying:** stray too far from the catwalk and the pit pulls you down.",
        "- **The walls:** lined with portals.", ""]


def _yards4(fl: Floor4) -> List[str]:
    """Station 10, where every train starts and every run resets."""
    c, y = FLOOR4_CFG, fl.yards
    sup = y["supervisor"]
    o = ["## The Train Yards", "",
         f"Station {c['yard_ring']}: the yards every colored line runs from, lettered A to Q, "
         f"where the trains reset after every run. A turntable the size of a ball field turns "
         f"them into their service bays, and the yards' substation is run by {sup['name']}, "
         f"{sup['what']}. The fenced sections are full of ghouls. A crawler gets here from the "
         f"Abyss, or on an interdiction cart.", ""]
    for letter, feature in sorted(y["features"].items()):
        users = [ln.color for ln in fl.lines if ln.yard == letter]
        o.append(f"- **Yard {letter}** ({_lines_text(users)}): {feature}.")
    o.append("")
    return o


def render4(fl: Floor4) -> str:
    c = FLOOR4_CFG
    o = [f"# Floor 4 — {fl.name} ({fl.size})", "", "## Summary", ""]
    o.append(f"- **Countdown:** {fl.days} days (the normal allotment is {c['normal_days']})")
    o.append(f"- **Lines detailed:** {len(fl.lines)} colored lines, {len(fl.named)} named "
             f"train{'s' if len(fl.named) != 1 else ''}")
    stairs = c["stairwell_numbers"]
    o.append(f"- **Stairwells:** stations {', '.join(map(str, stairs[:-1]))} and {stairs[-1]} "
             f"on every line, sealed until six hours before collapse. "
             f"See [Ghoul Stations](#ghoul-stations).")
    # Where the detailed lines meet, and what each meeting point has. Stations
    # shared by two lines are listed once.
    transfers = {}
    for ln in fl.lines:
        for st in ln.stations:
            if st.transfer_to:
                transfers.setdefault(st.number, st)
    for label, has in (("Safe rooms", lambda s_: s_.safe_room),
                       ("Desperado Club", lambda s_: s_.desperado),
                       ("Club Vanquisher", lambda s_: s_.vanquisher)):
        nums = sorted(n for n, st in transfers.items() if has(st))
        if nums:
            names = {sr["number"]: sr["business"]["name"] for sr in fl.safe_rooms}
            where = ", ".join(f"{n} ({names[n]})" if label == "Safe rooms" and n in names
                              else str(n) for n in nums)
            o.append(f"- **{label} on the detailed lines:** "
                     f"station{'s' if len(nums) != 1 else ''} {where}")
    if fl.hubs:
        o.append("- **Hubs:** " + ", ".join(f"station {h['number']} ({h['n_lines']} lines)"
                                             for h in fl.hubs)
                 + ". See [Safe Rooms and Hubs](#safe-rooms-and-hubs).")
    o.append(f"- **Train mob levels:** {c['mob_band'][0]}–{c['mob_band'][1]}, rising with withdrawal stage")
    o.append(f"- **Janitor mob:** {fl.janitor.name} (Level {fl.janitor_level}). {fl.janitor.quirk}")
    o.append(f"  - *{fl.janitor.description}*")
    o.append(f"- **The tail (every line):** {c['mimic_station']} is a Station Mimic (city boss, "
             f"L{c['mimic_level']}), {c['employee_portal']} is the end of the line, and "
             f"{c['abyss']} is the Abyss. See [The Tail](#the-tail).")
    o.append(f"- **Station {c['depot']}:** the interdiction depot, {fl.depot['carts']} repair "
             f"carts. See [Station {c['depot']}](#station-{c['depot']}-the-interdiction-depot).")
    o.append(f"- **The drug:** the {c['drug']}, \"{c['drug_short']}\" to everyone aboard, "
             f"handed out by the {fl.supplier['name']} at every exit-only cavern.")
    o.append(f"- **Withdrawal:** three stages on a schedule of each line's own, and a last "
             f"day (day {fl.days}) worse than any of them. See [Withdrawal](#withdrawal).")
    o.append("- **Story notes:**")
    for st in fl.story:
        o.append(f"  - {st}")
    o.append("  - Every track tube has an inverted underside, also in service, with mirrored stations. Nobody tells the crawlers.")
    o.append(f"- **Seed:** {fl.seed}")
    o.append("")
    o.append("## Floor Rules")
    o.append("")
    for r in F4_RULES:
        o.append(f"- {r}")
    o.append("")
    o.extend(_getting_around4(fl))
    o.extend(_depot4(fl))
    sup = fl.supplier
    o.append("## Withdrawal")
    o.append("")
    o.append(f"Every mob and crew member on the floor is hooked on the {c['drug']}, "
             f"\"{c['drug_short']}\" to everyone aboard. Miss a shot and withdrawal sets in, "
             f"in three stages, and nobody comes back from it. Each line goes through the "
             f"stages on its own schedule, given under the line.")
    o.append("")
    o.append(f"**The supply:** every fifth station is an exit-only cavern, and at every one "
             f"of them the **{sup['name']}** (L{sup['level'][0]}–{sup['level'][1]}) hand "
             f"out the shots: {sup['does']}. One shot per mob, enough to ride the next five "
             f"stops. If attacked, {sup['if_attacked']}.")
    o.append("")
    o.append("| Stage | What it does | Who dies of it | What the dead come back as |")
    o.append("| --- | --- | --- | --- |")
    for n, st in enumerate(fl.withdrawal, start=1):
        r = st["risen"]
        lo, hi = r["level"]
        o.append(f"| {n} | {st['symptom'].capitalize()} | {st['toll'].capitalize()} | "
                 f"**{r['name']}** (L{lo}–{hi}): {r['does']} |")
    o.append("")
    o.append(f"**The last day (day {fl.days}):**")
    o.append("")
    for event in fl.last_day:
        o.append(f"- {event}")
    o.append("")
    o.append("## Ghoul Stations")
    o.append("")
    o.append("The five stairwell stations, the same five on every line. Each stairwell is "
             "sealed until six hours before collapse, and each station is where one kind of "
             "ghoul gathers while the floor dies around it. The stairs open into them.")
    o.append("")
    for gs in fl.ghoul_stations:
        g = gs["ghoul"]
        lo, hi = g["level"]
        level = f"L{lo}" if lo == hi else f"L{lo}–{hi}"
        o.append(f"### {gs['number']} — {gs['name']}")
        o.append("")
        o.append(f"- **Stairwell:** {gs['stair']}")
        o.append(f"- **Who gathers:** **{g['name']}** ({level}), {g['source']}: {g['does']}.")
        o.append(f"- **What adds to them:** {gs['feed']}")
        o.append(f"- **Through the countdown:** {gs['tide']}")
        o.append(f"- **When the stairwell opens:** {gs['opening']}")
        o.append(f"- **Sigil:** {gs['sigil']}")
        if gs["merged"]:
            m = gs["merged"]
            o.append(f"- **If enough of them gather:** they merge into **{m['name']}** "
                     f"({m['tier']}, L{m['level'][0]}–{m['level'][1]}): {m['does']}.")
        o.append("")
    o.extend(_safe_rooms_and_hubs4(fl))
    o.extend(_tail4(fl))
    o.extend(_yards4(fl))
    o.append("## Colored Lines")
    o.append("")
    for ln in fl.lines:
        o.append(f"### {ln.color} Line (from Trainyard {ln.yard})")
        o.append("")
        o.append(f"- **Engineer:** {ln.engineer}, {ln.engineer_species}. Holds the {ln.color} engineer key.")
        o.append(f"- **Crew and passengers:**")
        for r in ln.roster:
            o.append(f"  - {r}")
        o.append(f"  - {ln.line_mob.name}: {ln.line_mob.quirk}")
        o.append(f"    - *{ln.line_mob.description}*")
        o.append(f"- **Withdrawal:** stage 2 from day {ln.stage2_day}, stage 3 from day "
                 f"{ln.stage3_day}. {ln.withdrawal}")
        end, edge = c["employee_portal"], c["stairwell_numbers"][-1]
        cavern = min(st.number for st in ln.stations
                     if st.kind == "exit_cavern" and st.number > ln.spawn)
        ahead = cavern - ln.spawn
        o.append(f"- **Crawlers start:** aboard this line's train with their party, pulling "
                 f"into station {ln.spawn}.")
        o.append(f"- **Staying aboard:** the train reaches {end} in "
                 f"{duration_text(f4_ride_minutes(ln.spawn, end))}, and the cars go on to the pit.")
        o.append(f"- **Getting back:** the stairwells are behind them. Back to {edge} on foot is "
                 f"{ln.spawn - edge} station{'s' if ln.spawn - edge != 1 else ''}, "
                 f"{_miles_text(f4_walk_miles(edge, ln.spawn))}: "
                 f"{duration_text(f4_walk_minutes(edge, ln.spawn))} if the tunnel is empty. "
                 f"The exit cavern at {cavern} is {ahead} stop{'s' if ahead != 1 else ''} ahead "
                 f"({duration_text(f4_ride_minutes(ln.spawn, cavern))}); its coaster track runs "
                 f"back to the yard.")
        o.append("- **Stations of note** (all others are routine platforms):")
        o.append(f"  - **{' / '.join(map(str, c['stairwell_numbers']))}** — stairwells. "
                 f"See [Ghoul Stations](#ghoul-stations).")
        o.append(f"  - **{c['depot']}** — INTERDICTION DEPOT. See "
                 f"[Station {c['depot']}](#station-{c['depot']}-the-interdiction-depot).")
        detailed = {ln_.color for ln_ in fl.lines}
        for st in ln.stations:
            if st.kind == "stairwell":
                continue
            kind = {"spawn": "SPAWN", "transfer": "TRANSFER", "exit_cavern": "EXIT CAVERN"}[st.kind]
            extra = ""
            if st.transfer_to:
                here = sorted(set(st.transfer_to) & detailed)
                away = sorted(set(st.transfer_to) - detailed)
                parts = ([f"{', '.join(here)} Line" + ("s" if len(here) > 1 else "")] if here else [])
                parts += ([f"{', '.join(away)} Line" + ("s" if len(away) > 1 else "")
                           + ", not detailed here"] if away else [])
                extra = " ↔ " + "; ".join(parts)
            has = st.amenities()
            sr = f" ({', '.join(has)})" if has else ""
            o.append(f"  - **{st.number}** — {kind}{extra}{sr}. {st.note}")
        o.append(f"  - **{c['mimic_station']}** — STATION MIMIC. Not a station. See [The Tail](#the-tail).")
        o.append(f"  - **{c['employee_portal']}** — END OF THE LINE. Last stop for passengers; "
                 f"the crew portal home from here, and the cars go on to the pit.")
        o.append(f"  - **{c['abyss']}** — THE ABYSS. See [The Tail](#the-tail).")
        o.append("")
    o.append("## Named Trains")
    o.append("")
    for t in fl.named:
        o.append(f"### {t.name}")
        o.append("")
        o.append(f"- **Stock:** {t.stock}; {t.cars} cars; every {t.interval} minutes.")
        route = " → ".join(f"{col} {num}" if col != "Abyss" else "Abyss 436" for col, num in t.stops)
        o.append(f"- **Loop:** {route} → back to start.")
        o.append(f"- **Boarding:** {t.entry}")
        o.append(f"- **Gimmick:** {t.gimmick}")
        o.append(f"- **Crew:** {t.crew.name}. {t.crew.quirk}")
        o.append(f"  - *{t.crew.description}*")
        if t.quest:
            q = t.quest
            o.append(f"- **Quest on boarding — {q['title']}:** {q['objective']} "
                     f"Reward: {q['reward']}. Failure: {q['failure']}")
        o.append("")
    o.extend(crawler_section(fl))
    # Like floors 1 and 2, the achievements this floor is likeliest to hand out.
    o.append("## Achievements")
    o.append("")
    o.append("System-wide behaviors, not unique to this floor, but most commonly earned "
             "on the Iron Tangle:")
    o.append("")
    for name, trigger, reward in fl.achievements:
        o.append(f"- **{name}:** {trigger} → {reward}")
    o.append("")
    return "\n".join(o)


def render4_svg(fl: Floor4) -> str:
    c = FLOOR4_CFG
    # Ordinal x positions for every station number that appears anywhere, plus fixed ends.
    nums = {c["yard_ring"], c["depot"], c["mimic_station"], c["employee_portal"], c["abyss"]}
    for ln in fl.lines:
        nums.update(st.number for st in ln.stations)
    for t in fl.named:
        nums.update(n for _, n in t.stops)
    ordered = sorted(nums)
    SPACING = 74
    LEFT = 150
    xs = {n: LEFT + i * SPACING for i, n in enumerate(ordered)}
    ROW = 110
    TOP = 140                 # room above the first line for the ghoul stations' names
    W = LEFT + len(ordered) * SPACING + 60
    n_named = len(fl.named)
    legend_h = 60 + 20 * n_named + 20
    guilds = _key_block([(("hubs", k), f"Hub {h['number']}: " + "; ".join(h["guilds"]))
                         for k, h in enumerate(fl.hubs) if h.get("guilds")], W, 30, "Guilds, by hub")
    H = TOP + ROW * len(fl.lines) + legend_h + _key_height(guilds) + 40
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" font-family="Helvetica, Arial, sans-serif">',
         f'<rect width="{W}" height="{H}" fill="#f6f2ea"/>',
         _text(30, 36, f"Floor 4 — {fl.name}", size=22, weight="bold"),
         _text(30, 58, f"{fl.days} days  •  {len(fl.lines)} colored lines, {len(fl.named)} named "
                       f"train{'s' if len(fl.named) != 1 else ''}  •  "
                       f"janitor: {fl.janitor.name} L{fl.janitor_level}  •  seed {fl.seed}", size=12, fill="#555")]
    # Column labels for the constants
    for n, lab in ((c["yard_ring"], "Trainyard"), (c["depot"], f"DEPOT {c['depot']}"),
                   (c["mimic_station"], "MIMIC"),
                   (c["employee_portal"], "END OF LINE"), (c["abyss"], "ABYSS")):
        o.append(_text(xs[n], TOP - 30, lab, size=11, weight="bold", anchor="middle", fill="#333"))
    # What the fixed columns hold, by their names: the yards, the depot's carts,
    # what the Station Mimic belches up, and 435's staff.
    for n, part in ((c["yard_ring"], "yards"), (c["depot"], "depot"),
                    (c["mimic_station"], "mimic_spawn"), (c["employee_portal"], "hr")):
        if getattr(fl, part):
            _hit((part,), "rect", xs[n] - 36, TOP - 42, 72, 16)
    # Each ghoul station's name over its column, split over two lines so that
    # stairwell stations with nothing between them on the map still fit.
    for g, gs in enumerate(fl.ghoul_stations):
        words = gs["name"].split()
        half = (len(words) + 1) // 2
        for k, part in enumerate((" ".join(words[:half]), " ".join(words[half:]))):
            if part:
                o.append(_text(xs[gs["number"]], TOP - 66 + 11 * k, part, size=9,
                               weight="bold", anchor="middle", fill="#7a2e2e"))
        _hit(("ghoul_stations", g), "rect", xs[gs["number"]] - 34, TOP - 77, 68, 26)
    # Vertical guide lines for the shared tail, and for the depot every line passes
    for n in (c["depot"], c["mimic_station"], c["employee_portal"], c["abyss"]):
        o.append(f'<line x1="{xs[n]}" y1="{TOP - 18}" x2="{xs[n]}" y2="{TOP + ROW * (len(fl.lines) - 1) + 30}" '
                 f'stroke="#bbb" stroke-width="1" stroke-dasharray="4,4"/>')

    ys = {}
    for i, ln in enumerate(fl.lines):
        y = TOP + i * ROW
        ys[ln.color] = y
        x0, x1 = xs[c["yard_ring"]], xs[c["abyss"]]
        o.append(f'<line x1="{x0}" y1="{y}" x2="{x1}" y2="{y}" stroke="{ln.hex}" stroke-width="10" stroke-linecap="round"/>')
        o.append(_text(x0 - 12, y + 5, f"{ln.color}", size=13, weight="bold", anchor="end", fill=ln.hex))
        o.append(_text(x0 - 12, y + 20, f"Yard {ln.yard}", size=10, anchor="end", fill="#555"))
        _hit(("lines", i), "rect", 8, y - 10, x0 - 16, 34)          # its name
        _hit(("lines", i), "rect", x0, y - 7, x1 - x0, 14)          # the line itself
        # yard + tail markers
        o.append(f'<rect x="{x0-7}" y="{y-7}" width="14" height="14" fill="#333"/>')
        o.append(f'<circle cx="{xs[c["mimic_station"]]}" cy="{y}" r="5" fill="#f6f2ea" stroke="#333" stroke-width="2"/>')
        # 435, the end of the line: the last stop anyone gets off at, so it is a
        # station of its own on every line rather than a dot on the way to the pit.
        # The depot's sidings, unless the line has a station of its own at 75.
        if not any(st.number == c["depot"] for st in ln.stations):
            xd = xs[c["depot"]]
            o.append(f'<rect x="{xd-6}" y="{y-6}" width="12" height="12" fill="#888" '
                     f'stroke="#111" stroke-width="2"/>')
        x435 = xs[c["employee_portal"]]
        o.append(f'<circle cx="{x435}" cy="{y}" r="9" fill="#fff" stroke="#111" stroke-width="3"/>')
        o.append(f'<circle cx="{x435}" cy="{y}" r="3.5" fill="#111"/>')
        o.append(f'<circle cx="{x1}" cy="{y}" r="9" fill="#111" stroke="#c0392b" stroke-width="3"/>')
        for n in (c["mimic_station"], c["employee_portal"], c["abyss"]):
            o.append(_text(xs[n], y + 24, str(n), size=11, weight="bold", anchor="middle"))
    # Transfer connectors
    drawn = set()
    for ln in fl.lines:
        for st in ln.stations:
            # sorted(), not set(): a set of colour names iterates in per-process hash
            # order, which reordered these connectors in the SVG from run to run.
            away = sorted(c_ for c_ in set(st.transfer_to) if c_ not in ys)
            # A line the floor does not detail has no row: a stub in its color
            # above the station, outlined so a pale one still shows, and its name
            # in ink, since some line colors are too pale to read as text.
            for k, other in enumerate(away):
                x, y = xs[st.number], ys[ln.color]
                o.append(f'<line x1="{x}" y1="{y - 9}" x2="{x}" y2="{y - 25}" '
                         f'stroke="#111" stroke-width="8"/>')
                o.append(f'<line x1="{x}" y1="{y - 10}" x2="{x}" y2="{y - 24}" '
                         f'stroke="{LINE_COLORS[other]}" stroke-width="5"/>')
                o.append(_text(x, y - 29 - 10 * k, other, size=9, weight="bold",
                               anchor="middle", fill="#333"))
            for other in sorted(set(st.transfer_to) - set(away)):
                key = (min(ln.color, other), max(ln.color, other), st.number)
                if key in drawn:
                    continue
                drawn.add(key)
                x = xs[st.number]
                y1, y2 = ys[ln.color], ys[other]
                o.append(f'<line x1="{x}" y1="{y1}" x2="{x}" y2="{y2}" stroke="#111" stroke-width="3"/>')
                o.append(f'<line x1="{x}" y1="{y1}" x2="{x}" y2="{y2}" stroke="#fff" stroke-width="1"/>')
    for i, ln in enumerate(fl.lines):
        y = ys[ln.color]
        for j, st in enumerate(ln.stations):
            x = xs[st.number]
            if st.kind == "transfer":
                o.append(f'<circle cx="{x}" cy="{y}" r="9" fill="#fff" stroke="#111" stroke-width="3"/>')
            elif st.kind == "stairwell":
                o.append(f'<rect x="{x-8}" y="{y-8}" width="16" height="16" fill="#fff" stroke="#111" stroke-width="3" transform="rotate(45 {x} {y})"/>')
                o.append(_stair_icon(x - 7, y - 32))
            elif st.kind == "spawn":
                o.append(f'<circle cx="{x}" cy="{y}" r="9" fill="#c0392b" stroke="#111" stroke-width="2"/>')
                o.append(_text(x, y - 26, "SPAWN", size=10, weight="bold", anchor="middle", fill="#c0392b"))
            else:  # exit cavern
                o.append(f'<polygon points="{x},{y-10} {x+9},{y+6} {x-9},{y+6}" fill="#fff" stroke="#111" stroke-width="2.5"/>')
            o.append(_text(x, y + 24, str(st.number), size=11, weight="bold", anchor="middle"))
            for k, what in enumerate(st.amenities()):
                o.append(_text(x, y + 36 + 10 * k, what, size=9, anchor="middle", fill="#555"))
            here = ("lines", i, "stations", j)
            _hit(here, "rect", x - 18, y - 36, 36, 26)       # its stairwell, or its stubs
            _hit(here, "circle", x, y, 12)
            _hit(here, "rect", x - 35, y + 12, 70, 15 + 10 * len(st.amenities()))
    # Named trains as dashed loops
    dash_styles = ["8,5", "2,4", "12,4,2,4"]
    y_base = TOP + ROW * (len(fl.lines) - 1) + 60
    for k, t in enumerate(fl.named):
        pts = []
        prev_y = ys[fl.lines[0].color]
        for col, num in t.stops:
            y = ys.get(col, prev_y)      # Abyss stop rides the previous line's row
            prev_y = y
            pts.append((xs[num], y))
        if len(pts) >= 2:
            pts.append(pts[0])
            path = f'M {pts[0][0]},{pts[0][1]} '
            for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
                cx_ = (x0 + x1) / 2
                bow = -40 - 18 * k
                path += f'Q {cx_},{min(y0, y1) + bow} {x1},{y1} '
            o.append(f'<path d="{path}" fill="none" stroke="#222" stroke-width="2.5" stroke-dasharray="{dash_styles[k % 3]}"/>')
        for x, y in pts[:-1]:
            o.append(f'<circle cx="{x}" cy="{y}" r="4" fill="#222"/>')
    # Legend
    ly = y_base + 30
    lx = 30
    items = [
        (f'<circle cx="{lx+8}" cy="{ly}" r="8" fill="#fff" stroke="#111" stroke-width="3"/>', "Transfer"),
        (f'<rect x="{lx+152}" y="{ly-7}" width="14" height="14" fill="#fff" stroke="#111" stroke-width="3" transform="rotate(45 {lx+159} {ly})"/>', "Stairwell station"),
        (f'<circle cx="{lx+300}" cy="{ly}" r="8" fill="#c0392b" stroke="#111" stroke-width="2"/>', "Crawler spawn"),
        (f'<polygon points="{lx+430},{ly-9} {lx+439},{ly+6} {lx+421},{ly+6}" fill="#fff" stroke="#111" stroke-width="2.5"/>', "Exit-only cavern"),
        (f'<rect x="{lx+560}" y="{ly-7}" width="14" height="14" fill="#333"/>', "Trainyard"),
        (f'<circle cx="{lx+670}" cy="{ly}" r="8" fill="#111" stroke="#c0392b" stroke-width="3"/>', "Abyss 436"),
        (f'<circle cx="{lx+780}" cy="{ly}" r="8" fill="#fff" stroke="#111" stroke-width="3"/>'
         f'<circle cx="{lx+780}" cy="{ly}" r="3" fill="#111"/>', "End of the line 435"),
        (f'<rect x="{lx+914}" y="{ly-6}" width="12" height="12" fill="#888" stroke="#111" '
         f'stroke-width="2"/>', "Interdiction depot 75"),
        (f'<line x1="{lx+1090}" y1="{ly+8}" x2="{lx+1090}" y2="{ly-8}" stroke="#111" '
         f'stroke-width="8"/><line x1="{lx+1090}" y1="{ly+7}" x2="{lx+1090}" y2="{ly-7}" '
         f'stroke="#bbb" stroke-width="5"/>', "Transfer to a line not detailed here"),
    ]
    offs = [22, 170, 314, 446, 582, 686, 796, 932, 1102]
    for (glyph, label), off in zip(items, offs):
        o.append(glyph)
        o.append(_text(lx + off, ly + 4, label, size=11))
    ky = ly + 28
    for k, t in enumerate(fl.named):
        o.append(f'<line x1="{lx}" y1="{ky-4}" x2="{lx+40}" y2="{ky-4}" stroke="#222" stroke-width="2.5" stroke-dasharray="{dash_styles[k % 3]}"/>')
        route = " → ".join(f"{col} {num}" if col != "Abyss" else "Abyss" for col, num in t.stops)
        o.append(_text(lx + 50, ky, f"{t.name}: {route} (every {t.interval} min, {t.cars} cars)", size=11))
        _hit(("named", k), "rect", lx, ky - 13, W - 2 * lx, 17)
        ky += 20
    _draw_key(o, guilds, lx, ky + KEY_GAP, W)
    o.append("</svg>")
    return "\n".join(o)


# ===========================================================================
# FLOOR 5 — THE BUBBLES
# One bubble, four quadrants, four castles. Size = depth of castle detail.
# ===========================================================================

FLOOR5_CFG = {
    "days": 15,
    "mob_band": (25, 45),
    "crawlers": (130, 170),
    "bubbles": 1172,
    # The quadrant's boss is the castle's ruler: a borough boss this far above the
    # quadrant's top mob level, or a city boss in the castle meant to fall last,
    # as the books field borough bosses at L52-55 and a city boss at L82.
    "ruler_bump": {"Easy": 10, "Moderate": 15, "Hard": 20},
    "city_boss_level": (78, 84),
    # A quadrant can hold more bosses than its ruler: borough bosses on the way in,
    # more of them the harder the castle. Killing one does not take the castle.
    "guardians": {"Easy": (0, 0), "Moderate": (0, 1), "Hard": (1, 1), "Brutal": (1, 2)},
    "guardian_bump": (8, 12),
    # Quests each faction posts; a large bubble's nine match the books' count.
    "quests_per_faction": {"small": 1, "medium": 2, "large": 3},
    # Where crawlers start: the books' Air quadrant alone had four places. The
    # bubble's crawlers are split unevenly between the quadrants, then between
    # each quadrant's sites, by weights drawn from this range.
    "sites": {"small": 2, "medium": 3, "large": 4},
    # Kinds of hostile mob in a quadrant, the castle's garrison among them: the
    # books field three to five. Each quadrant also has one white-tagged mob.
    "mobs": {"small": 2, "medium": 3, "large": 4},
    "share_weight": (0.5, 1.5),
    "quadrant_min": 15,
    "site_min": 2,
}

QUADRANT_ORDER = ["Air", "Land", "Sea", "Subterranean"]
F5_RULES = [
    "Every crawler is locked inside their starting quadrant until that quadrant's castle is conquered.",
    "A castle is conquered when the throne room is occupied or the quadrant's boss, its ruler, is killed. Either counts. A quadrant can hold other bosses; killing them takes nothing.",
    "The stairwell is in the throne room. It will not open until all four castles in the bubble have fallen.",
    "Once your castle falls, you may cross into the other quadrants to help take theirs.",
    "When the fourth castle falls the bubble pops and its four stairwells open, with no time limit on them from then on. Crawlers may leave a popped bubble, but may not enter another until it has popped too.",
    "Fifteen days. If the bubble hasn't popped, the floor collapses around everyone in it.",
]


@dataclass
class Faction:
    name: str
    home: str            # quadrant name
    want: str


@dataclass
class Castle:
    name: str
    form: str
    ruler: str
    boss: Boss
    throne: str
    difficulty: str
    difficulty_note: str
    approach: Optional[str] = None
    obstacle: Optional[str] = None
    chambers: List[Tuple[str, str]] = field(default_factory=list)
    # Borough bosses elsewhere in the quadrant; each one's chamber says where.
    guardians: List[Boss] = field(default_factory=list)


@dataclass
class Site:
    """Somewhere in a quadrant that crawlers start."""
    name: str            # "Grayridge", "the Kite City of the Razorfoxes"
    kind: str            # settlement | mob | ruin
    note: str
    crawlers: int
    mob: str = ""        # whose ground it is, for a mob site


@dataclass
class QuadrantMob:
    """A hostile mob a quadrant has besides its castle's garrison."""
    mob: Mob
    level_range: Tuple[int, int]


@dataclass
class WhiteMob:
    """A white-tagged mob: it won't attack unless provoked. A hazard, not an enemy."""
    name: str
    level_range: Tuple[int, int]
    hazard: str


@dataclass
class Quadrant:
    name: str
    color: str
    biome: str
    faction: Optional[Faction]
    settlement: str
    mob: Mob
    level_range: Tuple[int, int]
    traversal: str
    castle: Castle
    crawlers: int = 0                     # how many start here, locked in
    sites: List[Site] = field(default_factory=list)
    other_mobs: List[QuadrantMob] = field(default_factory=list)
    white: Optional[WhiteMob] = None

    @property
    def hostile(self) -> List[Tuple[Mob, Tuple[int, int]]]:
        """Every hostile mob here, the castle's garrison first."""
        return [(self.mob, self.level_range)] + [(m.mob, m.level_range) for m in self.other_mobs]


@dataclass
class Floor5:
    size: str
    bubble: int
    days: int
    crawlers: int
    bubble_state: str
    rival: str
    factions: List[Faction]
    tension: str
    storyline: str
    quadrants: List[Quadrant]
    suggested_start: str
    seed: int
    number: int = 5
    other_crawlers: List[CrawlerTeam] = field(default_factory=list)
    crew_level: Optional[int] = None    # the crew's highest level it was built for, if one was given
    quests: List[Quest] = field(default_factory=list)           # by faction, in order
    achievements: List[list] = field(default_factory=list)      # the books' first


class Generator5:
    FLOOR = 5

    def __init__(self, size, seed, days):
        self.rng = random.Random(f"floor{self.FLOOR}|{seed}")
        self.seed = seed
        self.size = size
        self.cfg = FLOOR5_CFG
        self.days_override = days
        self.used = set()
        self.mech_decks = make_mechanic_decks(self.rng)
        self.mob_decks = mob_decks(self.rng)
        self.namer = BossNamer(self.rng, CASTLE_ADJ)

    def _unique(self, fn):
        for _ in range(100):
            v = fn()
            if v not in self.used:
                break
        self.used.add(v)
        return v

    def make_mob(self, noun) -> Mob:
        adj, _ = mob_words(self.rng, 5)       # the quadrant supplies the noun
        return describe_mob(self.rng, adj, noun, self.mob_decks)

    def _form(self, mob: Mob) -> str:
        return self.rng.choice(BOSS_FORMS).format(
            size=self.rng.randint(20, 60), a_size="a", noun_l=mob.noun.lower(),
            noun_sing=singular(mob.noun).lower())

    def make_castle(self, q: str, mob: Mob, top: int, diff) -> Castle:
        qd, c5 = QUADRANT_DATA[q], self.cfg
        # A ruler's first name is claimed with the namer, so no guardian on the
        # floor is "Vexnia the Auditor" beside "Vexnia the Mad".
        first = self.rng.choice([f for f in BOSS_FIRST if f not in self.namer.firsts]
                                or BOSS_FIRST)
        self.namer.firsts.add(first)
        name = self._unique(lambda: self.rng.choice(CASTLE_NAME).format(
            adj=self.rng.choice(CASTLE_ADJ), thing=self.rng.choice(CASTLE_THING),
            noun=self.rng.choice(CASTLE_NOUN), name=self.rng.choice(BOSS_FIRST)))
        ruler = f"{first} {self.rng.choice(RULER_TITLE)}"
        # The quadrant's boss: a borough boss, or a city boss in the castle meant to
        # fall last.
        if diff[0] in c5["ruler_bump"]:
            tier, lvl = "borough", top + c5["ruler_bump"][diff[0]] + self.rng.randint(-2, 2)
        else:
            tier, lvl = "city", self.rng.randint(*c5["city_boss_level"])
        boss = Boss(f"{ruler}, ruler of {name}", tier, lvl, self._form(mob),
                    boss_mechanics(self.mech_decks, tier), "the throne room", True)
        c = Castle(name=name, form=self.rng.choice(qd["castle_forms"]), ruler=ruler, boss=boss,
                   throne=self.rng.choice(THRONE_NOTE), difficulty=diff[0], difficulty_note=diff[1])
        # Borough bosses elsewhere in the quadrant, below the ruler, none of them
        # the quadrant's boss.
        posts = self.rng.sample(GUARDIAN_POSTS, len(GUARDIAN_POSTS))
        for post in posts[:self.rng.randint(*c5["guardians"][diff[0]])]:
            g_lvl = min(top + self.rng.randint(*c5["guardian_bump"]), lvl - 1)
            c.guardians.append(Boss(self.namer.name(mob.noun), "borough", g_lvl, self._form(mob),
                                    boss_mechanics(self.mech_decks, "borough"), post, False))
        if self.size in ("medium", "large"):
            c.approach = self.rng.choice(APPROACH)
            c.obstacle = self.rng.choice(OBSTACLE)
        if self.size == "large":
            for room in ("Gate", "Courtyard", "Keep"):
                c.chambers.append((room, self.rng.choice(CHAMBERS[room]).format(mob=mob.noun.lower())))
        return c

    def build(self) -> Floor5:
        lo, hi = self.cfg["mob_band"]
        # Three factions, three home quadrants; the fourth quadrant is factionless.
        homes = self.rng.sample(QUADRANT_ORDER, 3)
        factions = []
        for h in homes:
            nm = self._unique(lambda: f"{self.rng.choice(FACTION_ADJ)} {self.rng.choice(FACTION_NOUN)}")
            factions.append(Faction(nm, h, self.rng.choice(FACTION_WANT)))
        A, B, C = factions
        tension = self.rng.choice(TENSION).format(A=A.name, B=B.name, C=C.name, W=self.rng.choice(FACTION_WANT))

        diffs = DIFFICULTY[:]
        self.rng.shuffle(diffs)
        quadrants = []
        for q, diff in zip(QUADRANT_ORDER, diffs):
            qd = QUADRANT_DATA[q]
            mob = self.make_mob(self.rng.choice(qd["mobs"]))
            a = self.rng.randint(lo, hi - 8)
            lr = (a, a + self.rng.randint(5, 8))
            fac = next((f for f in factions if f.home == q), None)
            if fac:
                town = self._unique(lambda: self.rng.choice(SETTLEMENT_PREFIX) + self.rng.choice(SETTLEMENT_SUFFIX))
                settlement = f"{town}, a {fac.name} settlement with a safe-room inn"
            else:
                settlement = "No living settlement; one abandoned safe room near the entry point"
            quadrants.append(Quadrant(
                name=q, color=qd["color"], biome=self.rng.choice(qd["biomes"]), faction=fac,
                settlement=settlement, mob=mob, level_range=lr, traversal=self.rng.choice(qd["traversal"]),
                castle=self.make_castle(q, mob, lr[1], diff)))

        start = next(qq.name for qq in quadrants if qq.castle.difficulty == "Easy")
        fl = Floor5(
            size=self.size, bubble=self.rng.randint(1, self.cfg["bubbles"]),
            days=self.days_override or self.cfg["days"], crawlers=self.rng.randint(*self.cfg["crawlers"]),
            bubble_state=self.rng.choice(BUBBLE_STATE), rival=self.rng.choice(RIVALS),
            factions=factions, tension=tension, storyline=self.rng.choice(STORYLINE),
            quadrants=quadrants, suggested_start=start, seed=self.seed)
        # Last, so the bubble above is the one it was before quests existed.
        fl.quests = self._quests(factions, quadrants)
        fl.achievements = [list(a) for a in ACHIEVEMENTS5["books"] + ACHIEVEMENTS5["ours"]]
        # And after those, so the castles and quests stay what they were.
        self._more_mobs(fl)
        self._populate(fl)
        return fl

    def _band(self) -> Tuple[int, int]:
        lo, hi = self.cfg["mob_band"]
        a = self.rng.randint(lo, hi - 8)
        return a, a + self.rng.randint(5, 8)

    def _more_mobs(self, fl: Floor5) -> None:
        """The rest of each quadrant's mobs: more hostile kinds from its own bank,
        none sharing a noun, an adjective or a habit with another here, and one
        white-tagged mob that won't attack unless provoked."""
        for q in fl.quadrants:
            qd = QUADRANT_DATA[q.name]
            nouns = [x for x in qd["mobs"] if x != q.mob.noun]
            adjs, quirks = {q.mob.adj}, {q.mob.quirk}
            for noun in self.rng.sample(nouns, self.cfg["mobs"][fl.size] - 1):
                m = self.make_mob(noun)
                for _ in range(20):
                    if m.adj not in adjs and m.quirk not in quirks:
                        break
                    m = self.make_mob(noun)
                adjs.add(m.adj)
                quirks.add(m.quirk)
                q.other_mobs.append(QuadrantMob(m, self._band()))
            name, hazard = self.rng.choice(qd["white"])
            q.white = WhiteMob(name, self._band(), hazard)

    def _split(self, total: int, n: int, least: int) -> List[int]:
        """total shared unevenly between n, none under least, adding up exactly."""
        w = [self.rng.uniform(*self.cfg["share_weight"]) for _ in range(n)]
        counts = [max(least, int(total * x / sum(w))) for x in w]
        counts[counts.index(max(counts))] += total - sum(counts)
        return counts

    def _populate(self, fl: Floor5) -> None:
        """Where the bubble's crawlers start. Each quadrant gets an uneven share,
        and a few sites to start at: a faction's own settlement, the quadrant
        mob's ground, or a ruin with an abandoned safe room. A quadrant with no
        faction always has a ruin, so it still has a safe room."""
        c5, notes = self.cfg, SITE_NOTES5
        # Dealt across the bubble, so two ruins are seldom alike.
        deck = {k: Deck(self.rng, notes[k]) for k in ("mob", "ruin", "ruin_adj")}
        shares = self._split(fl.crawlers, len(fl.quadrants), c5["quadrant_min"])
        n = c5["sites"][fl.size]
        for q, share in zip(fl.quadrants, shares):
            q.crawlers = share
            places = self.rng.sample(QUADRANT_DATA[q.name]["sites"],
                                     len(QUADRANT_DATA[q.name]["sites"]))
            kinds = ["settlement" if q.faction else "ruin"]
            kinds += [self.rng.choice(["mob", "ruin"]) for _ in range(n - 1)]
            # Each mob ground is somebody different's while there are mobs to go
            # round, as each of the books' Air sites was a different race's home.
            holders = Deck(self.rng, [m for m, _ in q.hostile])
            for kind, count in zip(kinds, self._split(share, n, c5["site_min"])):
                holder = holders.draw() if kind == "mob" else None
                # A place that shares a word with its holder reads as a stutter:
                # "the Storm Shelf of the Storm Crows".
                clash = set(holder.noun.lower().split()) if holder else set()
                place = next(p for p in places if not set(p.lower().split()) & clash)
                places.remove(place)
                if kind == "settlement":
                    name, note = (q.settlement.split(",")[0],
                                  f"a {q.faction.name} settlement with a safe-room inn")
                elif kind == "mob":
                    name = f"the {place} of the {holder.noun}"
                    note = deck["mob"].draw().format(mob=holder.name,
                                                     mob_s=possessive(holder.name))
                else:
                    name = f"the {deck['ruin_adj'].draw()} {place}"
                    note = deck["ruin"].draw()
                q.sites.append(Site(name, kind, note, count, holder.name if holder else ""))

    def _quests(self, factions: List[Faction], quadrants: List[Quadrant]) -> List[Quest]:
        """What each faction asks of the crawlers. Templates are dealt from one deck
        for the whole bubble, so no two quests on it share one, and each fills in
        with what is really on the floor: its castles and rulers, the other
        factions and their settlements, the quadrants' mobs."""
        qb = QUESTS5
        deck = {k: Deck(self.rng, qb[k]) for k in
                ("templates", "npcs", "items", "places", "creatures", "rewards", "flavor")}
        home = {q.name: q for q in quadrants}
        out = []
        for f in factions:
            for _ in range(self.cfg["quests_per_faction"][self.size]):
                t = deck["templates"].draw()
                rival = self.rng.choice([r for r in factions if r is not f])
                q = self.rng.choice(quadrants)
                giver, npc = deck["npcs"].draw(), deck["npcs"].draw()
                item, (creature, what) = deck["items"].draw(), deck["creatures"].draw()
                vals = dict(giver=giver, npc=npc, faction=f.name, rival=rival.name,
                            giver_s=possessive(giver), faction_s=possessive(f.name),
                            rival_home=home[rival.home].settlement.split(",")[0],
                            castle=q.castle.name, ruler=q.castle.ruler, quadrant=q.name,
                            mob=q.mob.name, item=item,
                            Item=cap_words(re.sub(r"^(?:a|an|the)\s+", "", item)),
                            place=deck["places"].draw(), creature=creature, creature_what=what)
                out.append(Quest(t["title"].format(**vals), f"{giver}, of the {f.name}",
                                 t["objective"].format(**vals),
                                 deck["flavor"].draw().format(**vals),
                                 deck["rewards"].draw().format(**vals)))
        return out


def render5(fl: Floor5) -> str:
    lo, hi = FLOOR5_CFG["mob_band"]
    o = [f"# Floor 5 — Bubble {fl.bubble} ({fl.size})", "", "## Summary", ""]
    o.append(f"- **Countdown:** {fl.days} days")
    split = ", ".join(f"{q.name} {q.crawlers}" for q in fl.quadrants)
    o.append(f"- **Crawlers in the bubble:** about {fl.crawlers} ({split}). {fl.bubble_state} "
             f"Of note: {fl.rival}.")
    o.append("- **Quadrants:** Air, Land, Sea, Subterranean — one castle each, stairwell in every throne room.")
    o.append(f"- **Quadrant mob levels:** {lo}–{hi}. Each castle's ruler is the quadrant's "
             f"boss: a borough boss, or a city boss in the castle meant to fall last. Harder "
             f"castles have borough-boss guardians too.")
    o.append("- **Factions:**")
    for f in fl.factions:
        o.append(f"  - {f.name} ({f.home} quadrant) — want {f.want}.")
    o.append(f"- **Tension:** {fl.tension}")
    o.append(f"- **Storyline:** {fl.storyline}")
    o.append(f"- **Seed:** {fl.seed}")
    o.append("")
    o.append("## Floor Rules")
    o.append("")
    for r in F5_RULES:
        o.append(f"- {r}")
    o.append("")
    o.append("## Quadrants")
    o.append("")
    for q in fl.quadrants:
        c = q.castle
        o.append(f"### {q.name} Quadrant")
        o.append("")
        o.append(f"- **Biome:** {q.biome}.")
        o.append(f"- **Crawlers:** about {q.crawlers} start in this quadrant. None of them can "
                 f"leave it until its castle falls.")
        o.append("- **Starting sites:**")
        for s in q.sites:
            o.append(f"  - **{s.name[:1].upper() + s.name[1:]}** (about {s.crawlers} "
                     f"crawlers): {s.note}.")
        if q.faction:
            o.append(f"- **Faction:** {q.faction.name}; want {q.faction.want}.")
        o.append(f"- **Mob:** {q.mob.name}, Level {q.level_range[0]}–{q.level_range[1]}")
        o.append(f"  - {q.mob.quirk}")
        o.append(f"  - *{q.mob.description}*")
        if q.other_mobs:
            o.append("- **Also in the quadrant:**")
            for om in q.other_mobs:
                lo_, hi_ = om.level_range
                o.append(f"  - **{om.mob.name}**, Level {lo_}–{hi_}. {om.mob.quirk}")
                o.append(f"    - *{om.mob.description}*")
        if q.white:
            w = q.white
            o.append(f"- **White-tagged:** {w.name}, Level {w.level_range[0]}–"
                     f"{w.level_range[1]}. They won't attack unless provoked. {w.hazard}")
        o.append(f"- **Getting to the castle:** {q.traversal}")
        o.append(f"- **Castle:** {c.name} — {c.form}, ruled by {c.ruler}.")
        if c.approach:
            o.append(f"  - Approach: {c.approach}")
        if c.obstacle:
            o.append(f"  - Inside: {c.obstacle}")
        for room, desc in c.chambers:
            o.append(f"  - {room}: {desc}.")
        o.append(f"  - Throne room: {c.throne}")
        o.append(f"- **Quadrant Boss:** {c.boss.name} ({c.boss.tier} boss, Level {c.boss.level})")
        o.append(f"  - Form: {c.boss.form}.")
        o.append(f"  - Mechanic: {c.boss.mechanic}")
        o.append(f"  - Drops: a {boss_box(c.boss.tier, fl.number)}")
        for g in c.guardians:
            o.append(f"- **Guardian:** {g.name} ({g.tier} boss, Level {g.level}). {g.chamber} "
                     f"Killing it doesn't take the castle.")
            o.append(f"  - Form: {g.form}.")
            o.append(f"  - Mechanic: {g.mechanic}")
            o.append(f"  - Drops: a {boss_box(g.tier, fl.number)}")
        o.append("")
    if fl.quests:
        o.append("## Quests")
        o.append("")
        o.append("Suggested ideas, not a definitive list: the bubble's people will ask for "
                 "whatever the story needs. A quest in another quadrant can't be reached until "
                 "the crawler's own castle has fallen.")
        o.append("")
        for f in fl.factions:
            o.append(f"### {f.name} ({f.home} quadrant)")
            o.append("")
            for q in fl.quests:
                if q.giver.endswith(f", of the {f.name}"):
                    o += _quest_lines(q, q.giver.split(",")[0])
            o.append("")
    o.append("## DM Material")
    o.append("")
    o.append("Crawlers are meant to work this out on their own (or not).")
    o.append("")
    for q in fl.quadrants:
        o.append(f"- **{q.name}:** {q.castle.difficulty}. {q.castle.difficulty_note}")
    first = next(q for q in fl.quadrants if q.name == fl.suggested_start)
    gentle = next(s for s in first.sites if s.kind != "mob")
    o.append(f"- **Suggested starting quadrant:** {fl.suggested_start} (the easiest castle), "
             f"at {gentle.name}. Your call; the books dealt crawlers out at random.")
    o.extend(crawler_section(fl))
    if fl.achievements:
        books = len(ACHIEVEMENTS5["books"])
        o.append("## Achievements")
        o.append("")
        o.append(f"Suggested ideas, not a definitive list: the System hands achievements out for "
                 f"whatever amuses it. The first {books} are ones the books hand out on the "
                 f"Fifth Floor; the rest are built on how a bubble works.")
        o.append("")
        for name, trigger, reward in fl.achievements:
            o.append(f"- **{name}:** {trigger} → {reward}")
        o.append("")
    return "\n".join(o)


def render5_svg(fl: Floor5) -> str:
    import math
    W, H = 900, 900
    cx, cy, R = 450, 470, 330
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" font-family="Helvetica, Arial, sans-serif">',
         f'<rect width="{W}" height="{H}" fill="#f6f2ea"/>',
         _text(30, 36, f"Floor 5 — Bubble {fl.bubble}", size=22, weight="bold"),
         _text(30, 58, f"{fl.days} days  •  ~{fl.crawlers} crawlers  •  seed {fl.seed}", size=12, fill="#555")]
    # wedges: Air NW, Land NE, Sea SE, Subterranean SW (quadrant order rotates from top-left clockwise)
    angles = {"Air": (180, 270), "Land": (270, 360), "Sea": (0, 90), "Subterranean": (90, 180)}
    for qi, q in enumerate(fl.quadrants):
        a0, a1 = angles[q.name]
        x0 = cx + R * math.cos(math.radians(a0)); y0 = cy + R * math.sin(math.radians(a0))
        x1 = cx + R * math.cos(math.radians(a1)); y1 = cy + R * math.sin(math.radians(a1))
        o.append(f'<path d="M {cx},{cy} L {x0:.1f},{y0:.1f} A {R},{R} 0 0 1 {x1:.1f},{y1:.1f} Z" '
                 f'fill="{q.color}" stroke="#333" stroke-width="3"/>')
        _hit(("quadrants", qi), "sector", cx, cy, 34, R, a0, a1)
        mid = math.radians((a0 + a1) / 2)
        tx = _px(cx + 0.58 * R * math.cos(mid)); ty = _px(cy + 0.58 * R * math.sin(mid))
        lines = [
            (f"{q.name.upper()}", 16, "bold", "#111"),
            (_fit(q.biome, 34), 11, "normal", "#222"),
            (_fit(q.faction.name if q.faction else "no faction", 30), 11, "normal", "#222"),
            (f"{q.mob.name} L{q.level_range[0]}–{q.level_range[1]}", 11, "normal", "#222"),
            (f"~{q.crawlers} crawlers, {len(q.sites)} sites, {len(q.hostile)} mobs", 11,
             "normal", "#222"),
            (_fit(q.castle.name, 30), 12, "bold", "#111"),
            (f"{q.castle.boss.tier.capitalize()} boss L{q.castle.boss.level}"
             + (f" + {len(q.castle.guardians)} guardian{'s' if len(q.castle.guardians) != 1 else ''}"
                if q.castle.guardians else ""), 11, "normal", "#222"),
        ]
        # What each line is about: the quadrant, its faction, its mob, where its
        # crawlers start, its castle and the castle's ruler.
        about = [(), (), ("faction",) if q.faction else (), ("mob",),
                 ("sites",) if q.sites else (), ("castle",), ("castle", "boss")]
        for i, ((t, sz, wt, col), part) in enumerate(zip(lines, about)):
            o.append(_text(tx, ty - 34 + i * 16, t, size=sz, weight=wt, anchor="middle", fill=col))
            _hit(("quadrants", qi) + part, "rect", tx - 115, ty - 34 + i * 16 - 12, 230, 15)
        # castle marker
        off = mid + math.radians(28)
        kx = _px(cx + 0.80 * R * math.cos(off)); ky = _px(cy + 0.80 * R * math.sin(off))
        o.append(f'<rect x="{kx-9}" y="{ky-9}" width="18" height="18" fill="#222"/>')
        o.append(_stair_icon(kx - 7, ky - 32))
        _hit(("quadrants", qi, "castle"), "rect", kx - 11, ky - 34, 22, 45)
        if q.name == fl.suggested_start:
            o.append(_text(tx, ty - 34 + len(lines) * 16 + 2, "suggested start (DM)", size=10,
                           weight="bold", anchor="middle", fill="#c0392b"))
    o.append(f'<circle cx="{cx}" cy="{cy}" r="{R}" fill="none" stroke="#111" stroke-width="5"/>')
    o.append(f'<circle cx="{cx}" cy="{cy}" r="34" fill="#f6f2ea" stroke="#111" stroke-width="3"/>')
    o.append(_text(cx, cy + 5, str(fl.bubble), size=16, weight="bold", anchor="middle"))
    ly = cy + R + 40
    o.append(f'<rect x="30" y="{ly-9}" width="18" height="18" fill="#222"/>')
    o.append(_text(56, ly + 4, "Castle (throne room holds the stairwell)", size=11))
    o.append(_text(30, ly + 26, f"Factions: {'; '.join(f.name + ' (' + f.home + ')' for f in fl.factions)}", size=11))
    if fl.factions:
        _hit(("factions",), "rect", 30, ly + 13, W - 60, 17)
    o.append(_text(30, ly + 44, _fit(f"Tension: {fl.tension}", 130), size=11))
    o.append("</svg>")
    return "\n".join(o)


# ===========================================================================
# FLOOR 6 — THE HUNTING GROUNDS
# Floor 3's grid, jungle-flavored, plus Zockau, the river, hunter parties,
# the thorn wall, and the bounty board.
# ===========================================================================

FLOOR6_CFG = {
    "mob_band": (35, 60),
    "days": (17, 17),
    "boss_offset": {"neighborhood": 10, "borough": 25},
    "city_boss_level": 85,
    "janitor_level": (30, 40),
    "guard_level": {"tiny": 95, "small": 95, "medium": 95, "large": 95, "xl": 95},
    "hunter_level": 50,
    "hunters_total": 360,
    "grace_hours": 30,
}

SIZE6_CFG = {"small": {"hunters": 3, "hidden": 1}, "medium": {"hunters": 6, "hidden": 2}, "large": {"hunters": 10, "hidden": 3}}

F6_RULES = [
    "Subclass selection on entry. Permanent.",
    "Grace period: hunters are locked in Zockau for the first 30 hours, then released.",
    "Parties cap at 30. Larger groups are split automatically. Guilds are available.",
    "Stairwells have no timing restriction. One is unguarded in Zockau's park; others are hidden in the valley or sit near city-tier mobs.",
    "Hunters start at Level {hunter_level}, can die for real, and drop a Hunter Hand trophy. They earn a scalp for every crawler they kill.",
    "Hunters carry the same gear and spells crawlers do. Offworld tech is contraband: what a party has, it smuggled in.",
    "Settlement guards are Level {guard_level} Funeral Bells. Same law as Floor 3: don't touch the NPCs where a guard can see.",
    "A wall of thorns advances across the floor as the timer runs down. Nothing behind it survives.",
]


@dataclass
class Hunter:
    """One hunter in a party: statted like a crawler, from name, level and role,
    and carrying a crawler's gear."""
    name: str
    role: str
    level: int
    kind: str                       # the build their role gives: brute, caster, ...
    gear: List[str]
    smuggled: str = ""              # offworld tech, smuggled in; most carry none


@dataclass
class HunterParty:
    leader: str
    species: str
    size: int
    sponsor: str
    style: str
    camp_type: str
    camp_region: str
    patrol: List[str]
    members: List[Hunter] = field(default_factory=list)


@dataclass
class Floor6(Floor3):
    hunters: List[HunterParty] = field(default_factory=list)
    zockau_label: str = ""
    zockau_notes: List[str] = field(default_factory=list)
    thorn_side: str = ""
    thorn_schedule: str = ""
    bounty: list = field(default_factory=list)
    number: int = 6


class Generator6(Generator3):
    FLOOR = 6

    def __init__(self, size, scaling, seed, days):
        super().__init__(size, scaling, seed, days)
        self.cfg = FLOOR6_CFG

    def settlement_name(self):
        return self._unique(lambda: self.rng.choice(SETTLEMENT_PREFIX) + self.rng.choice(SETTLEMENT_SUFFIX))

    def region_name(self):
        return self._unique(lambda: f"The {self.rng.choice(JUNGLE_ADJ)} {self.rng.choice(JUNGLE_PLACE)}")

    def make_mob(self) -> Mob:
        adj, noun = self._unique(lambda: mob_words(self.rng, 6))
        return describe_mob(self.rng, adj, noun, self.mob_decks)

    def build(self) -> Floor6:
        base = super().build()
        n = base.grid
        grid = {(c.row, c.col): c for c in base.cells}

        # Jungle races and Funeral Bell guards.
        for c in base.cells:
            if isinstance(c, Settlement):
                c.race = self.rng.choice(JUNGLE_RACES)
                c.guard_level = FLOOR6_CFG["guard_level"]["xl"]

        def put(new):
            """Put a settlement in a cell, over whatever was there. A boss that
            lived there moves to a region with none, so the floor keeps all its
            bosses."""
            old = grid[(new.row, new.col)]
            grid[(new.row, new.col)] = new
            base.cells[old.idx] = new
            if isinstance(old, Region) and old.boss:
                free = [x for x in base.cells if isinstance(x, Region) and not x.boss]
                if free:
                    self.rng.choice(free).boss = old.boss
            return old

        # Zockau: pinned to the top row, centered.
        zpos = (0, n // 2)
        old = grid[zpos]
        z = Settlement(idx=old.idx, label=old.label, name="Zockau", size="xl", row=0, col=zpos[1],
                       race="Ursine", guard_level=FLOOR6_CFG["guard_level"]["xl"], tutorial_guild=False,
                       shops=["outfitter (hunters only)", "trophy broker", "pub strip"],
                       race_guilds=[], class_guilds=[], club=True, quests=[], distance=old.distance, hostile=True)
        put(z)

        # An XL town always sits on the southern edge, in the middle of the bottom
        # row as Zockau sits in the middle of the top. A town already there grows
        # to XL and keeps its name.
        spos = (n - 1, n // 2)
        old = grid[spos]
        south = self.make_settlement(old.idx, old.label, spos[0], spos[1], "xl", old.distance,
                                     name=old.name if isinstance(old, Settlement) else None)
        south.race = self.rng.choice(JUNGLE_RACES)
        south.guard_level = FLOOR6_CFG["guard_level"]["xl"]
        put(south)
        towns = [c for c in base.cells if isinstance(c, Settlement) and not c.hostile]
        region_names = [c.name for c in base.cells if isinstance(c, Region)]
        mob_names = [c.mob.name for c in base.cells if isinstance(c, Region)]
        while len(south.quests) < self.QUESTS["xl"]:
            south.quests.append(self.make_quest(south.name, region_names,
                                                [s.name for s in towns], mob_names))
        # The Elite lives in a town that is still there.
        if base.elite.settlement not in [s.name for s in towns]:
            base.elite.settlement = self.rng.choice(towns).name
        # Both crawler clubs open outside Zockau: the Desperado Club in every XL
        # town, the southern one included, and Club Vanquisher in one other town.
        self.rng.choice([s for s in towns if s is not south]).club_vanquisher = True

        # The river: west edge to east edge across the middle rows, avoiding Zockau.
        r = self.rng.randint(max(1, n // 2 - 1), min(n - 2, n // 2 + 1))
        path = []
        for col in range(n):
            path.append((r, col))
            step = self.rng.choice([-1, 0, 0, 1])
            nr = min(n - 2, max(1, r + step))
            if nr != r and col < n - 1:
                path.append((nr, col))      # keep the bend connected
            r = nr
        for pos in path:
            c = grid[pos]
            if isinstance(c, Region):
                c.river = self.rng.choice(RIVER_CROSSINGS)
            elif isinstance(c, Settlement) and not c.hostile:
                c.on_river = True

        regions = [c for c in base.cells if isinstance(c, Region)]
        settlements = [c for c in base.cells if isinstance(c, Settlement)]
        for reg in regions:
            reg.flora = self.rng.choice(FLORA_HAZARDS)

        # Entry: keep a random jungle cell, but never Zockau's row.
        for reg in regions:
            reg.is_entry = False
        entry = self.rng.choice([x for x in regions if x.row > 0])
        entry.is_entry = True

        # Stairwells: Zockau park (unguarded), hidden valley ones, one near each city/borough boss.
        # None is locked behind a quest, as Floor 3's are, so a town's quests here
        # unlock nothing.
        stairs = []
        for reg in regions:
            reg.stairwell = None
        for s in settlements:
            for q in s.quests:
                if q.unlocks:
                    q.reward = q.reward.replace(f"; unlocks stairwell {q.unlocks}", "")
                    q.unlocks = None
        stairs.append(Stairwell("S1", z.label, "unguarded, in Zockau's park; every hunter on the floor knows it"))
        k = 2
        pool = [x for x in regions if not x.boss]
        self.rng.shuffle(pool)
        for reg in pool[: SIZE6_CFG[self.size]["hidden"]]:
            sw = Stairwell(f"S{k}", reg.label, f"hidden in the valley: {self.rng.choice(HIDDEN_STAIR_SPOTS)}")
            reg.stairwell = sw
            stairs.append(sw)
            k += 1
        for reg in regions:
            if reg.boss and reg.boss.tier in ("city", "borough"):
                sw = Stairwell(f"S{k}", reg.label, f"near {reg.boss.name} ({reg.boss.tier} boss, L{reg.boss.level}); not locked, just guarded")
                reg.stairwell = sw
                stairs.append(sw)
                k += 1

        # Hunter parties with camps and patrols.
        hunters = []
        camp_pool = [x for x in regions if not x.is_entry]
        self.rng.shuffle(camp_pool)
        for i in range(SIZE6_CFG[self.size]["hunters"]):
            camp = camp_pool[i % len(camp_pool)]
            adj = [c.label for c in base.cells if abs(c.row - camp.row) + abs(c.col - camp.col) == 1]
            leader = self._unique(lambda: self.rng.choice(HUNTER_LEADER))
            species, size = self.rng.choice(HUNTER_SPECIES), self.rng.choice([2, 3, 4, 4, 5, 6, 8])
            # A party's loadout used to be drawn here, from offworld banks. Hunters
            # carry a crawler's gear now, dealt with their members on a stream of
            # their own; the draws stay so that nothing after them on the floor moves.
            self.rng.sample(HUNTER_WEAPONS, 2), self.rng.choice(HUNTER_ARMOR)
            self.rng.sample(HUNTER_TECH, 2)
            hp = HunterParty(
                leader=leader, species=species, size=size,
                sponsor=self.rng.choice(SPONSOR_PERKS),
                style=self.rng.choice(HUNT_STYLES), camp_type=self.rng.choice(CAMP_TYPES),
                camp_region=camp.label, patrol=self.rng.sample(adj, min(2, len(adj))))
            camp.camp = hp.leader
            hunters.append(hp)

        # Thorn wall.
        side = self.rng.choice(["north", "south", "east", "west"])
        days = self.days_override or self.cfg["days"][0]
        per = days / n
        sched = f"advances one {'row' if side in ('north', 'south') else 'column'} roughly every {per:.1f} days, reaching the far edge at collapse"

        jan = self.make_mob()
        jan.quirk = self.rng.choice(JANITOR_MECHANICS) + " Follow the thorn wall and clean what it leaves."
        jan.description = "Janitor mob. " + jan.description

        return Floor6(size=self.size, name=f"The {self.rng.choice(JUNGLE_ADJ)} Hunting Grounds", days=days,
                      janitor=jan, janitor_level=self.rng.randint(*self.cfg["janitor_level"]),
                      elite=base.elite, grid=n, cells=base.cells, stairs=stairs, scaling=self.scaling, seed=self.seed,
                      hunters=hunters, zockau_label=z.label, zockau_notes=list(ZOCKAU_NOTES),
                      thorn_side=side, thorn_schedule=sched, bounty=list(BOUNTY_BOARD))


# Gear for each of a hunter's slots: the loot banks a crawler's boxes draw from,
# at these qualities. A party's leader carries a better weapon or focus.
HUNTER_GEAR_QUALITY = {"member": "Gold", "leader": "Platinum", "worn": "Silver"}
_HEALING = re.compile(r"heal|mending|bandage|salve|regeneration")
# About half the parties have smuggled one piece of offworld tech in.
HUNTER_SMUGGLES = 0.5


def _hunter_gear(roller: "LootRoller", slot: str, leader: bool, minions: List[str]) -> str:
    q = HUNTER_GEAR_QUALITY["leader" if leader else "member"]
    worn = HUNTER_GEAR_QUALITY["worn"]
    consumables = [i for band in LOOT_BOXES["items"]["consumables"].values() for i in band]
    if slot == "weapon":
        return roller._make("weapons", q, False)
    if slot == "focus":
        return roller._make("magic", q, False)
    if slot == "armor":
        return roller._make("apparel", worn, False)
    if slot == "boots":
        return roller._make("footwear", worn, False)
    if slot == "spell":
        return roller._deck("spells", [i for i in consumables if "scroll of" in i]).draw()
    if slot == "healing":
        return roller._deck("healing", [i for i in consumables if _HEALING.search(i)]).draw()
    if slot == "tool":
        return roller._item("tools", q)
    if slot == "explosive":
        return roller._item("explosives", q)
    if slot == "minion":
        return f"a tamed {singular(roller.rng.choice(minions))}, kept as a minion"
    raise MapgenError(f"a hunter has no gear slot called {slot!r}")


def _hunter_name(rng, taken: set, starts: set) -> str:
    """A name nobody on the floor has, starting differently from everyone else's
    in the party: Nimyr and Nimuz in one camp read as the generator stuttering."""
    parts = HUNTER_NAME_PARTS
    for _ in range(200):
        start = rng.choice(parts["start"])
        name = start + rng.choice(parts["end"])
        if name.lower() not in taken and start not in starts:
            break
    taken.add(name.lower())
    starts.add(start)
    return name


def add_hunters(fl) -> None:
    """Fill every Floor 6 hunter party that has no members with its hunters.

    Each is named (the party's leader first), given a role from HUNTER_ROLES,
    and carries that role's gear from the loot banks a crawler's boxes draw from.
    About half the parties have one piece of offworld tech, smuggled in. Dealt
    on a stream of their own after the floor is built, so adding them moved
    nothing else; every party draws in turn, so a floor file from before hunters
    had members gets the ones a fresh build of its seed would."""
    parties = getattr(fl, "hunters", None) or []
    for p in parties:
        for old in ("weapons", "armor", "tech"):       # a party's loadout, before members
            if old in vars(p):
                delattr(p, old)
    if all(p.members for p in parties):
        return
    rng = random.Random(f"floor{fl.number}|{fl.seed}|hunters")
    roller = LootRoller(fl.seed, rng=rng)
    minions = [c.mob.name for c in fl.cells if isinstance(c, Region)]
    taken = {w.lower() for p in parties for w in p.leader.split()}
    level = FLOOR6_CFG["hunter_level"]
    for p in parties:
        roles, starts = Deck(rng, HUNTER_ROLES), set()
        members = []
        for k in range(p.size):
            role = roles.draw()
            name = p.leader if k == 0 else _hunter_name(rng, taken, starts)
            gear = [_hunter_gear(roller, slot, k == 0, minions) for slot in role["gear"]]
            members.append(Hunter(name=name, role=role["role"], level=level,
                                  kind=role["kind"], gear=gear))
        if rng.random() < HUNTER_SMUGGLES:
            rng.choice(members).smuggled = roller._item("offworld", "Bronze")
        if not p.members:
            p.members = members


def hunter_build(h: Hunter) -> MobBuild:
    return build_mob(h.name, h.level, "hunter", kind=h.kind, well_built=True,
                     per_level=CRAWLER_STATS["knobs"]["points_per_level"])


def hunters_note() -> List[str]:
    k = CRAWLER_STATS["knobs"]
    return [f"Each hunter is statted like a crawler, {MOB_BUILDS['base']} in every stat "
            f"plus {k['points_per_level']} points a level, spread by their role: HP is CON "
            f"x {k['hp_per_con']}, MP is INT, and melee adds 1 per {k['attack_per']} STR. "
            f"Their gear comes from the same banks a crawler's loot boxes do. Offworld "
            f"tech is contraband, so what a party has, it smuggled in.", ""]


def hunter_lines(party: HunterParty) -> List[str]:
    o = ["- **Hunters:**"]
    for h in party.members:
        b = hunter_build(h)
        stats = ", ".join(f"{s} {b.stats[s]}" for s in STAT_ORDER)
        lead = " (leader)" if h.name == party.leader else ""
        o.append(f"  - **{h.name}**{lead}, {article(h.role)} {h.role}, Level {h.level}. "
                 f"{stats}; HP {b.hp:,}, MP {b.mp}, melee +{b.melee}.")
        o.append(f"    - Gear: {'; '.join(h.gear)}.")
        if h.smuggled:
            o.append(f"    - Smuggled in: {h.smuggled}.")
    return o


def _party_levels(party: HunterParty) -> str:
    levels = sorted({h.level for h in party.members}) or [FLOOR6_CFG["hunter_level"]]
    return (f"Level {levels[0]}" if len(levels) == 1
            else f"Levels {levels[0]}–{levels[-1]}")


def render6(fl: Floor6) -> str:
    settlements = [c for c in fl.cells if isinstance(c, Settlement)]
    regions = [c for c in fl.cells if isinstance(c, Region)]
    entry = next(r for r in regions if r.is_entry)
    bosses = [r.boss for r in regions if r.boss]
    lo, hi = FLOOR6_CFG["mob_band"]
    c6 = FLOOR6_CFG
    o = [f"# Floor 6 — {fl.name} ({fl.size})", "", "## Summary", ""]
    o.append(f"- **Countdown:** {fl.days} days. Hunters released at hour {c6['grace_hours']}.")
    o.append(f"- **Hunters:** {c6['hunters_total']} on the floor, all Level {c6['hunter_level']}; {len(fl.hunters)} parties detailed below.")
    o.append(f"- **Zones:** Zockau plus {len(settlements) - 1} settlements, {len(regions)} jungle regions")
    o.append(f"- **Bosses:** {sum(b.tier=='neighborhood' for b in bosses)} neighborhood, "
             f"{sum(b.tier=='borough' for b in bosses)} borough, {sum(b.tier=='city' for b in bosses)} city (all roam)")
    o.append(f"- **Stairwells:** {len(fl.stairs)}")
    for sw in fl.stairs:
        cell = next(c for c in fl.cells if c.label == sw.region_label)
        o.append(f"  - {sw.label} in {cell.label} ({cell.name}): {sw.condition}")
    o.append(f"- **Jungle mob levels:** {lo}–{hi} ({fl.scaling} scaling from the main settlement)")
    o.append(f"- **Thorn wall:** starts from the {fl.thorn_side} edge; {fl.thorn_schedule}.")
    o.append(f"- **Janitor mob:** {fl.janitor.name} (Level {fl.janitor_level}). {fl.janitor.quirk}")
    o.append(f"  - *{fl.janitor.description}*")
    o.append(f"- **Elite:** {fl.elite.name} — star of *{fl.elite.show}*. {fl.elite.form[0].upper() + fl.elite.form[1:]}. "
             f"Based in {fl.elite.settlement}; storyline plays out in {fl.elite.region}. {fl.elite.plot_armor}")
    o.append(f"- **Entry point:** {entry.label} — {entry.name} ({compass(entry.row, entry.col, fl.grid)}); "
             f"Zockau is {abs(entry.row) + abs(entry.col - fl.grid // 2)} cells away.")
    o.append(f"- **Seed:** {fl.seed}")
    o.append("")
    o.append("## Floor Rules")
    o.append("")
    for r in F6_RULES:
        r = (r.replace("{hunter_level}", str(FLOOR6_CFG["hunter_level"]))
             .replace("{guard_level}", str(FLOOR6_CFG["guard_level"]["xl"])))
        o.append(f"- {r}")
    o.append("")
    o.append("## Layout")
    o.append("")
    o.append("North is at the top. Each cell is a settlement or a stretch of jungle, by its letter.")
    o.append("")

    def notes(c):
        if isinstance(c, Settlement):
            return ["Zockau" if c.hostile else "settlement"] + (["river"] if c.on_river else [])
        return [w for w, on in (("river", c.river), ("entry", c.is_entry),
                                ("stairwell", c.stairwell), ("boss", c.boss),
                                ("hunter camp", c.camp)) if on]

    o.extend(layout_table([[(c.label, notes(c)) for c in fl.cells[r * fl.grid:(r + 1) * fl.grid]]
                           for r in range(fl.grid)]))
    o.append("")
    o.extend(layout_where([
        ("Zockau", "Zockau", [c.label for c in settlements if c.hostile]),
        ("Settlement", "Settlements", [c.label for c in settlements if not c.hostile]),
        ("River", "River", [c.label for c in fl.cells
                            if (c.on_river if isinstance(c, Settlement) else c.river)]),
        ("Entry", "Entries", [c.label for c in regions if c.is_entry]),
        ("Stairwell", "Stairwells", [c.label for c in regions if c.stairwell]),
        ("Boss", "Bosses", [c.label for c in regions if c.boss]),
        ("Hunter camp", "Hunter camps", [c.label for c in regions if c.camp]),
    ]))
    o.append("")
    o.append("## Zockau")
    o.append("")
    for note in fl.zockau_notes:
        o.append(f"- {note}")
    for st in settlements:
        if st.hostile:
            o += mayor_lines(st)
            o += outskirts_lines(fl, st)
    o.append("")
    o.append("## Hunter Parties")
    o.append("")
    o += hunters_note()
    for h in fl.hunters:
        o.append(f"### {h.leader}'s party ({h.species}, {h.size} hunters, {_party_levels(h)})")
        o.append("")
        o.append(f"- **Camp:** {h.camp_type} in region {h.camp_region}. Patrols {', '.join(h.patrol)}.")
        o.append(f"- **Style:** {h.style}")
        o.append(f"- **Sponsor perk:** {h.sponsor}.")
        o += hunter_lines(h)
        o.append("")
    o.append("## Bounty Board")
    o.append("")
    for item, prize in fl.bounty:
        o.append(f"- **{item}:** {prize}.")
    o.append("")
    o.append("## Settlements")
    o.append("")
    o += mayors_note()
    for st in settlements:
        if st.hostile:
            continue
        o.append(f"### {st.label}. {st.name} ({st.size} {st.race.lower()} settlement{', on the river' if st.on_river else ''})")
        o.append("")
        o.append(f"- **Location:** {compass(st.row, st.col, fl.grid)}. Guards: Level {st.guard_level} Funeral Bells. "
                 f"Safe-room inn present{'; tutorial guild hall' if st.tutorial_guild else ''}"
                 f"{'; Desperado Club entrance' if st.club else ''}"
                 f"{'; Club Vanquisher entrance' if st.club_vanquisher else ''}.")
        o += mayor_lines(st)
        o.append(f"- **Shops:** {', '.join(st.shops)}")
        o.append(f"- **Race guildhalls:** {', '.join(st.race_guilds) if st.race_guilds else 'none'}")
        o.append(f"- **Class guildhalls:** {', '.join(st.class_guilds)}")
        o.append("- **Quests:**")
        for q in st.quests:
            o.append(f"  - **{q.title}** — from {q.giver}. {q.objective} Reward: {q.reward}.")
            o.append(f"    - *{q.flavor}*")
        o += outskirts_lines(fl, st)
        o.append("")
    o.append("## Jungle Regions")
    o.append("")
    for reg in regions:
        adj = [c.label for c in fl.cells if abs(c.row - reg.row) + abs(c.col - reg.col) == 1]
        o.append(f"### {reg.label}. {reg.name}")
        o.append("")
        o.append(f"- **Location:** {compass(reg.row, reg.col, fl.grid)}. Adjacent to {', '.join(adj)}. "
                 f"Distance from hub: {reg.distance}{' (ENTRY)' if reg.is_entry else ''}.")
        if reg.river:
            o.append(f"- **River:** runs through here; crossing is {reg.river}. Naiads in the water.")
        o.append(f"- **Flora:** {reg.flora}")
        o.append(f"- **Mob:** {reg.mob.name}, Level {reg.level_range[0]}–{reg.level_range[1]}")
        o.append(f"  - {reg.mob.quirk}")
        o.append(f"  - Night: {reg.night}")
        o.append(f"  - *{reg.mob.description}*")
        o += second_mob_lines(reg)
        if reg.boss:
            b = reg.boss
            o.append(f"- **{b.tier.title()} Boss:** {b.name} (Level {b.level})")
            o.append(f"  - Form: {b.form}.")
            o.append(roam_line(fl, reg))
            o.append(f"  - Mechanic: {b.mechanic}")
            o.append(f"  - Drops: a {boss_box(b.tier, fl.number)}")
        if reg.camp:
            o.append(f"- **Hunter camp:** {reg.camp}'s party (see Hunter Parties).")
        if reg.stairwell:
            o.append(f"- **Stairwell {reg.stairwell.label}:** {reg.stairwell.condition}.")
        o.append(f"- **Loot theme:** {reg.loot}")
        o.append(f"- **Notable feature:** {reg.feature}")
        o.append("")
    o.extend(crawler_section(fl))
    return "\n".join(o)


def render6_svg(fl: Floor6) -> str:
    n = fl.grid
    W = max(PAD * 2 + CELL * n, 800)
    key_lines = len(fl.stairs) + 2
    guilds = _key_block(settlement_guild_rows(fl), W, PAD, "Guildhalls, by settlement")
    H = HEADER + PAD + CELL * n + LEGEND + 18 * key_lines + _key_height(guilds) + PAD
    ox, oy = (W - CELL * n) // 2, HEADER + PAD
    lo, hi = FLOOR6_CFG["mob_band"]
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" font-family="Helvetica, Arial, sans-serif">',
         f'<rect width="{W}" height="{H}" fill="#f6f2ea"/>',
         _text(PAD, 32, f"Floor 6 — {fl.name}", size=22, weight="bold"),
         _text(PAD, 54, f"{fl.days} days  •  hunters released at hour {FLOOR6_CFG['grace_hours']}  •  jungle mobs L{lo}–{hi}  •  "
                        f"janitor: {fl.janitor.name} L{fl.janitor_level}  •  seed {fl.seed}", size=12, fill="#555")]
    by_pos = {(c.row, c.col): c for c in fl.cells}
    def _is_river(c):
        return (isinstance(c, Region) and bool(c.river)) or (isinstance(c, Settlement) and c.on_river)
    def _vert(c, x, y, out=None):
        below = by_pos.get((c.row + 1, c.col))
        if below and _is_river(c) and _is_river(below):
            (o if out is None else out).append(
                f'<rect x="{x + CELL//2 - 14}" y="{y + CELL//2}" width="28" height="{CELL}" fill="#7fb3d5" opacity="0.5"/>')
    for i, c in enumerate(fl.cells):
        x, y = ox + c.col * CELL, oy + c.row * CELL
        _hit(("cells", i), "rect", x, y, CELL, CELL)
        if isinstance(c, Settlement):
            # The river runs under the town, and out the other side.
            river = []
            if c.on_river:
                river.append(f'<rect x="{x}" y="{y + CELL//2 - 14}" width="{CELL}" height="28" fill="#7fb3d5" opacity="0.7"/>')
            _vert(c, x, y, river)
            _settlement_svg(o, c, x, y, "#cfd9b8", river)
            o.append(_text(x + 10, y + 26, c.label, size=24, weight="bold"))
            o.append(_text(x + 42, y + 24, _fit(c.name, 22), size=13, weight="bold"))
            if c.hostile:
                o.append(_text(x + 10, y + 48, "HUNTERS' CITY — guards hostile", size=12, weight="bold", fill="#8a1a1a"))
                o.append(_text(x + 10, y + 64, "Unguarded stairwell in the park", size=11, fill="#444"))
                o.append(_text(x + 10, y + 80, "Desperado Club  •  pub strip", size=11, fill="#444"))
                o += _mayor_svg(c, i, x, y + 96)
            else:
                o.append(_text(x + 10, y + 48, f"{c.size.upper()} settlement — {c.race}", size=12))
                o.append(_text(x + 10, y + 64, f"Funeral Bells L{c.guard_level}  •  inn" + ("  •  guild" if c.tutorial_guild else ""), size=11, fill="#444"))
                clubs = [n for n, on in (("Desperado", c.club), ("Vanquisher", c.club_vanquisher)) if on]
                if clubs:
                    o.append(_text(x + 10, y + 130, "Clubs: " + ", ".join(clubs), size=11, weight="bold", fill="#1f4a7a"))
                o += _mayor_svg(c, i, x, y + 80)
                o.append(_text(x + 10, y + 98, "Shops: " + _fit(", ".join(c.shops), 32), size=11, fill="#444"))
                o.append(_text(x + 10, y + 114, f"Quests: {len(c.quests)}", size=11, fill="#444"))
                if c.quests:
                    _hit(("cells", i, "quests"), "rect", x + 6, y + 102, CELL - 12, 16)
            _outskirts_svg(o, fl, c, i, x, y)
        else:
            o.append(f'<rect x="{x}" y="{y}" width="{CELL}" height="{CELL}" fill="#cfd9b8" stroke="#555" stroke-width="1.5"/>')
            if c.river:
                o.append(f'<rect x="{x}" y="{y + CELL//2 - 14}" width="{CELL}" height="28" fill="#7fb3d5" opacity="0.7"/>')
                o.append(_text(x + CELL // 2, y + CELL // 2 + 4, "river", size=10, anchor="middle", fill="#1a4a6a"))
            _vert(c, x, y)
            o.append(_text(x + 10, y + 26, c.label, size=24, weight="bold"))
            o.append(_text(x + 42, y + 24, _fit(c.name, 22), size=13, weight="bold"))
            o.append(_text(x + 10, y + 48, _fit(c.mob.name, 30), size=12))
            _hit(("cells", i, "mob"), "rect", x + 6, y + 36, CELL - 12, 16)
            o.append(_text(x + 10, y + 64, f"Level {c.level_range[0]}–{c.level_range[1]}", size=12))
            if c.boss:
                roam = _roam_svg(c)
                o.append(_text(x + 10, y + 84, f"{c.boss.tier.title()} boss: " + _fit(c.boss.name, 18), size=11, fill="#444"))
                o.append(_text(x + 10, y + 99, f"L{c.boss.level}, {roam}", size=11, fill="#444"))
                _hit(("cells", i, "boss"), "rect", x + 6, y + 72, CELL - 12, 32)
                o.extend(_boss_marker(x + CELL - 30, y + CELL - 30, c.boss.tier, ""))
                _hit(("cells", i, "boss"), "circle", x + CELL - 30, y + CELL - 30, BOSS_R[c.boss.tier] + 2)
            if c.camp:
                cx_, cy_ = x + CELL - 50, y + 40
                o.append(f'<circle cx="{cx_}" cy="{cy_}" r="12" fill="none" stroke="#8a1a1a" stroke-width="3"/>')
                o.append(f'<line x1="{cx_-16}" y1="{cy_}" x2="{cx_+16}" y2="{cy_}" stroke="#8a1a1a" stroke-width="3"/>')
                o.append(f'<line x1="{cx_}" y1="{cy_-16}" x2="{cx_}" y2="{cy_+16}" stroke="#8a1a1a" stroke-width="3"/>')
                o.append(_text(cx_, cy_ + 30, _fit(c.camp, 14), size=10, weight="bold", anchor="middle", fill="#8a1a1a"))
                # The camp is its hunter party's, by the region it sits in.
                party = next((k for k, h in enumerate(fl.hunters) if h.camp_region == c.label), None)
                if party is not None:
                    _hit(("hunters", party), "circle", cx_, cy_, 17)
                    _hit(("hunters", party), "rect", cx_ - 46, cy_ + 19, 92, 15)
            if c.stairwell:
                o.append(_stair_icon(x + 12, y + CELL - 26))
                o.append(_text(x + 32, y + CELL - 12, c.stairwell.label, size=11, weight="bold"))
                _hit(("cells", i, "stairwell"), "rect", x + 8, y + CELL - 30, 70, 24)
            if c.is_entry:
                o.append(f'<rect x="{x+3}" y="{y+3}" width="{CELL-6}" height="{CELL-6}" fill="none" stroke="#c0392b" stroke-width="4"/>')
                o.append(_text(x + CELL // 2, y + CELL - 12, "ENTRY", size=14, weight="bold", anchor="middle", fill="#c0392b"))
    # Thorn wall: hatched band on the starting edge
    gx0, gy0, gx1, gy1 = ox, oy, ox + CELL * n, oy + CELL * n
    T = 16
    band = {"north": (gx0, gy0 - T, CELL * n, T), "south": (gx0, gy1, CELL * n, T),
            "west": (gx0 - T, gy0, T, CELL * n), "east": (gx1, gy0, T, CELL * n)}[fl.thorn_side]
    o.append('<defs><pattern id="thorn" width="8" height="8" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">'
             '<rect width="8" height="8" fill="#3a5a2a"/><line x1="0" y1="0" x2="0" y2="8" stroke="#9fd07a" stroke-width="3"/></pattern></defs>')
    o.append(f'<rect x="{band[0]}" y="{band[1]}" width="{band[2]}" height="{band[3]}" fill="url(#thorn)" stroke="#1a2a10" stroke-width="2"/>')
    o.append(f'<rect x="{gx0}" y="{gy0}" width="{CELL*n}" height="{CELL*n}" fill="none" stroke="#111" stroke-width="3"/>')
    lx, ly = PAD, oy + CELL * n + 36
    o.extend(_boss_marker(lx + 13, ly, "neighborhood", "")); o.append(_text(lx + 32, ly + 4, "Nbhd boss", size=11))
    o.extend(_boss_marker(lx + 130, ly, "borough", "")); o.append(_text(lx + 158, ly + 4, "Borough boss", size=11))
    o.extend(_boss_marker(lx + 270, ly, "city", "")); o.append(_text(lx + 306, ly + 4, "City boss", size=11))
    o.append(_stair_icon(lx + 380, ly - 8)); o.append(_text(lx + 402, ly + 4, "Stairwell", size=11))
    o.append(f'<circle cx="{lx+490}" cy="{ly}" r="8" fill="none" stroke="#8a1a1a" stroke-width="3"/>')
    o.append(f'<line x1="{lx+479}" y1="{ly}" x2="{lx+501}" y2="{ly}" stroke="#8a1a1a" stroke-width="3"/>')
    o.append(_text(lx + 506, ly + 4, "Hunter camp", size=11))
    o.append(f'<rect x="{lx+600}" y="{ly-9}" width="18" height="18" fill="url(#thorn)"/>')
    o.append(_text(lx + 624, ly + 4, f"Thorn wall start ({fl.thorn_side})", size=11))
    ky = ly + 52
    for k, sw in enumerate(fl.stairs):
        o.append(_text(lx, ky, f"{sw.label} ({sw.region_label}): {_fit(sw.condition, 110)}", size=12))
        _hit(("stairs", k), "rect", lx, ky - 13, W - 2 * lx, 17)
        ky += 18
    o.append(_text(lx, ky, f"Elite: {fl.elite.name} — {fl.elite.show} (based in {fl.elite.settlement})", size=12, fill="#7a1f7a"))
    _hit(("elite",), "rect", lx, ky - 13, W - 2 * lx, 17)
    _draw_key(o, guilds, lx, ky + KEY_LINE + KEY_GAP, W)
    o.append("</svg>")
    return "\n".join(o)


# ===========================================================================
# FLOOR 7 — THE GREAT RACE
# A race through one-way glass tubes: hubs with pitstops, tubes labelled by
# threat, and the exit portals pulling the whole way.
# ===========================================================================

FLOOR7_CFG = {
    "mob_band": (45, 78),               # what the tubes' ordinary mobs run, the whole course
    # How that climbs: the band of a tube out of the chute, and of one out of
    # the last row, with the rows between in step. A party is expected at 65
    # to 73, so the first rows are under it and the last ones over.
    "mob_climb": ((45, 55), (66, 78)),
    "elite_bonus": 8,                   # an elite corridor's mobs, over the band
    # A boss corridor's boss, by its threat level: neighborhood up to the
    # floor's own.
    "boss_tier": {5: "neighborhood", 6: "borough", 7: "city", 8: "county", 9: "floor"},
    "boss_level": {"neighborhood": 66, "borough": 70, "city": 78, "county": 85, "floor": 99},
    # The boss corridors a row may hold, by its stage of the course: the chute
    # and the first rows neighborhood and borough, the middle borough to county,
    # the last rows city to the floor's own. See boss_stage.
    "boss_stages": [[5, 6], [6, 7, 8], [7, 8, 9]],
    "pace_kmh": 5,                      # walking pace: 5 km/h, 3 mph
    # How far a tube runs, as a share of the floor's walking distance (the
    # countdown at pace), by threat level: a zero tube about half the floor, a
    # hike about a third, a corridor a tenth. A puzzle tube is a short walk and
    # then however long the puzzle takes; a boss corridor a short one and then
    # the fight.
    "share": {0: (0.42, 0.55), 1: (0.01, 0.03), 2: (0.25, 0.35), 3: (0.08, 0.14),
              4: (0.08, 0.14), "boss": (0.005, 0.015)},
    # Parties a tube takes before it closes: the lower the threat, the fewer. A
    # boss corridor takes one at a time and opens again when the boss or the
    # party is dead.
    "uses": {0: 1, 1: 2, 2: 3, 3: 4, 4: 5},
    # Hours a tube stays shut behind a party, by threat level: the higher, the
    # longer. A boss corridor's run from the end of its fight.
    "hold": {0: 1, 1: 1, 2: 2, 3: 3, 4: 4, 5: 5, 6: 6, 7: 8, 8: 10, 9: 12},
    # How often a fight or a boss corridor is shut when the party reaches it,
    # by where they started in the pack: a party went in just ahead of them.
    "shut_chance": {"front": 0.0, "middle": 0.2, "back": 0.4},
    # The janitor mob, a swarm that fills every tube behind the race: the level
    # it starts at and the levels a day it grows on what the race leaves; the
    # hour it comes down the chute; its speed as a share of the pace; how many
    # hours off its front is noticed; the share of its health that breaks it
    # off a party, and the hours that buys; the levels a boss left dead or a
    # crawler eaten adds; and its stat points a level, a floor boss's, since
    # it is thousands of mobs and not one.
    "pursuer": {"level": 40, "per_day": 12, "head_start": 12, "pace": 0.5, "signs_at": 4,
                "break": 0.25, "rally": 3, "fed_boss": 2, "fed_crawler": 5, "points": 9},
    "zero_tube_chance": 0.75,           # a hub's slowest tube is a zero tube this often
    # What a pitstop has, each rolled on its own per hub.
    "pitstop": {"safe_room": 0.75, "shop": 0.6, "guild": 0.2, "desperado": 0.25, "vanquisher": 0.25},
}
# choices: tubes out of every hub; times: how many a crawler takes, start to
# exit; days: the countdown; hubs: hubs in each row between.
SIZE7_CFG = {"small": {"choices": 3, "times": 5, "days": 6, "hubs": 3},
             "medium": {"choices": 5, "times": 7, "days": 9, "hubs": 3},
             "large": {"choices": 7, "times": 9, "days": 12, "hubs": 4}}


@dataclass
class Tube:
    """One tube out of a hub: its threat level, where it comes out, how far it
    runs and how many parties it takes before it closes, and what is in it."""
    label: str
    threat: int
    to: str                        # the hub it comes out in, or "Exit"
    km: int                        # how far it runs; the hours come from the pace
    uses: int                      # 0 for a boss corridor: one party at a time, and it reopens
    note: str = ""                 # a zero tube's glass, or what makes an elite corridor's mobs elite
    puzzle: str = ""               # a puzzle gate's question
    puzzle_note: str = ""          # and what the DM should know about it
    mob: Optional[Mob] = None      # threat 2 to 4
    level_range: Tuple[int, int] = (0, 0)
    traps: List[str] = field(default_factory=list)      # threat 4
    boss: Optional[Boss] = None    # threat 5 to 9


@dataclass
class Hub:
    """A node of the maze: the starting chute, or a pitstop with whatever it
    rolled -- a safe room in most, a shop in some, a guild hall or a club
    entrance in a few -- and its tubes out."""
    leg: int                       # 0 is the start; the rows of hubs count up from 1
    label: str
    name: str
    safe_room: bool = False
    shop: str = ""                 # "" for none
    guild: str = ""
    desperado: bool = False        # a Desperado Club entrance
    vanquisher: bool = False       # a Club Vanquisher entrance
    tubes: List[Tube] = field(default_factory=list)


@dataclass
class Pursuer:
    """Floor 7's janitor mob: a swarm that comes down the chute behind the race
    and fills every tube, on a clock of its own (swarm_clock). Something to
    run from: a party can break out of it, never kill it, and it grows with
    everything it eats. See pursuer_section."""
    name: str
    form: str
    tell: str                      # what the party notices when it is close
    caught: str                    # what it does when it catches them
    shake: str                     # what buys hours on it
    level: int                     # when it starts; it grows by the day
    head_start: int                # the hour of the countdown it comes down the chute


@dataclass
class Floor7:
    size: str
    name: str
    days: int
    choices: int
    times: int
    position: str                  # where the party starts in the pack: front, middle or back
    hubs: List[Hub]
    achievements: list
    seed: int
    number: int = 7
    other_crawlers: List[CrawlerTeam] = field(default_factory=list)
    crew_level: Optional[int] = None    # the crew's highest level it was built for, if one was given
    pursuer: Optional[Pursuer] = None


class Generator7:
    FLOOR = 7

    def __init__(self, size, seed, days=None):
        self.rng = random.Random(f"floor{self.FLOOR}|{seed}")
        self.seed = seed
        self.size = size
        self.cfg = FLOOR7_CFG
        self.sc = SIZE7_CFG[size]
        self.days = days or self.sc["days"]
        self.km = self.days * 24 * self.cfg["pace_kmh"]      # the countdown, walked
        # The mobs and bosses are Floors 1 and 2's: the same pools, named the
        # same way, with the same guards against a repeat.
        self.mech_decks = make_mechanic_decks(self.rng)
        self.mob_decks = mob_decks(self.rng)
        self.namer = BossNamer(self.rng, NBHD_ADJ)
        self.used_mobs = set()
        self.used_forms = set()
        self.names = Deck(self.rng, HUB_NAMES)
        self.zero_notes = Deck(self.rng, ZERO_TUBE_NOTES)
        # Dealt, so a floor never asks the same question twice: the bank holds
        # more puzzles than a large floor has hubs, and a hub has one puzzle
        # tube at most.
        self.puzzles = Deck(self.rng, PUZZLES)
        self.corridors = Deck(self.rng, CORRIDOR_STYLE)
        self.elite_marks = Deck(self.rng, ELITE_MARKS)

    def make_mob(self, elite: bool = False) -> Mob:
        for _ in range(100):
            adj, noun = mob_words(self.rng, 1)
            if (adj, noun) not in self.used_mobs:
                break
        self.used_mobs.add((adj, noun))
        return describe_mob(self.rng, f"Elite {adj}" if elite else adj, noun, self.mob_decks)

    def make_boss(self, level: int) -> Boss:
        tier = self.cfg["boss_tier"][level]
        adj, noun = mob_words(self.rng, 1)
        name = self.namer.name(noun)
        lo, hi = {"neighborhood": (8, 15), "borough": (15, 30), "city": (30, 60)}.get(tier, (60, 100))
        for _ in range(200):
            sz = self.rng.randint(lo, hi)
            form = self.rng.choice(BOSS_FORMS).format(
                size=sz, a_size=("an" if sz in (8, 11, 18) or 80 <= sz < 90 else "a"),
                noun_l=noun.lower(), noun_sing=singular(noun).lower())
            if form not in self.used_forms:
                break
        self.used_forms.add(form)
        return Boss(name, tier, self.cfg["boss_level"][tier], form,
                    boss_mechanics(self.mech_decks, tier), self.corridors.draw(), False)

    def band(self, leg: int, elite: bool = False) -> Tuple[int, int]:
        """A tube's mob levels: a few levels out of its row's band (row_band)."""
        lo, hi = row_band(leg, self.sc["times"])
        a = self.rng.randint(lo, hi - 4)
        b = a + self.rng.randint(2, 4)
        bonus = self.cfg["elite_bonus"] if elite else 0
        return (a + bonus, b + bonus)

    def bosses_per_hub(self) -> int:
        return 1 if self.sc["choices"] < 7 else 2

    def deal_bosses(self, leg: int, hubs: int) -> List[List[int]]:
        """The boss corridors of one row, hub by hub, as threat levels: from the
        ones the row's stage of the course allows (boss_stage), dealt so the row
        repeats a tier only once it has used every one it can hold, and no hub
        offers the same tier twice."""
        allowed = boss_stage(leg, self.sc["times"])
        pile, out = [], []
        for _ in range(hubs):
            mine = []
            for _ in range(self.bosses_per_hub()):
                if not pile:
                    pile = list(allowed)
                    self.rng.shuffle(pile)
                pick = next((x for x in reversed(pile) if x not in mine), None)
                if pick is None:              # the rest of the deal is this hub's already
                    fresh = list(allowed)
                    self.rng.shuffle(fresh)
                    pile = fresh + pile
                    pick = next((x for x in reversed(pile) if x not in mine), pile[-1])
                pile.reverse()
                pile.remove(pick)             # the last of it, the one picked
                pile.reverse()
                mine.append(pick)
            out.append(mine)
        return out

    def levels(self, bosses: List[int]) -> List[int]:
        """The threat levels of one hub's tubes, slowest first: a slow tube, a
        fight and a boss corridor (dealt for its row) at the least, and more of
        each as the size allows, so every hub is the same choice -- the long
        way, the fight, or the boss. The slowest is usually a zero tube."""
        n = self.sc["choices"]
        fights = min(2, (n - len(bosses)) // 2)
        slow = n - len(bosses) - fights
        out = []
        pool = [0, 1, 2]
        first = 0 if self.rng.random() < self.cfg["zero_tube_chance"] else self.rng.choice([1, 2])
        out.append(first)
        pool.remove(first)
        for _ in range(slow - 1):
            pick = self.rng.choice(pool or [0, 1, 2])
            if pick in pool:
                pool.remove(pick)
            out.append(pick)
        pool = [3, 4]
        for _ in range(fights):
            pick = self.rng.choice(pool or [3, 4])
            if pick in pool:
                pool.remove(pick)
            out.append(pick)
        return sorted(out + list(bosses))

    def make_tube(self, level: int, to: str, leg: int = 0) -> Tube:
        lo, hi = self.cfg["share"][level if level < 5 else "boss"]
        km = max(1, int(round(self.rng.uniform(lo, hi) * self.km)))
        t = Tube(f"Lv {level} → {to}", level, to, km, self.cfg["uses"].get(level, 0))
        if level == 0:
            t.note = self.zero_notes.draw()
        elif level == 1:
            p = self.puzzles.draw()
            t.puzzle, t.puzzle_note = p["q"], p["note"]
        elif level in (2, 3, 4):
            t.mob = self.make_mob(elite=level == 3)
            t.level_range = self.band(leg, elite=level == 3)
            if level == 3:
                t.note = self.elite_marks.draw()
            if level == 4:
                t.traps = self.rng.sample(TUBE_TRAPS, self.rng.randint(2, 3))
        else:
            t.boss = self.make_boss(level)
        return t

    def build(self) -> Floor7:
        n, times, per_row = self.sc["choices"], self.sc["times"], self.sc["hubs"]
        rows = [[Hub(0, "Start", "the starting chute")]]
        odds = self.cfg["pitstop"]
        for leg in range(1, times):
            row = []
            for k in range(per_row):
                h = Hub(leg, f"{leg}{chr(ord('a') + k)}", self.names.draw())
                h.safe_room = self.rng.random() < odds["safe_room"]
                h.shop = self.rng.choice(SHOPS) if self.rng.random() < odds["shop"] else ""
                h.guild = self.rng.choice(CLASS_GUILDS) if self.rng.random() < odds["guild"] else ""
                h.desperado = self.rng.random() < odds["desperado"]
                h.vanquisher = self.rng.random() < odds["vanquisher"]
                row.append(h)
            rows.append(row)
        for leg, row in enumerate(rows):
            ahead = [h.label for h in rows[leg + 1]] if leg + 1 < len(rows) else ["Exit"]
            for hub, bosses in zip(row, self.deal_bosses(leg, len(row))):
                # Every tube out comes out in a different hub ahead while there
                # are hubs to spare, so every hub ahead is reachable from every
                # hub behind; then the tubes are dealt their threats, slowest
                # first.
                order = self.rng.sample(ahead, len(ahead))
                dests = [order[i % len(order)] for i in range(n)]
                hub.tubes = [self.make_tube(level, to, leg)
                             for level, to in zip(self.levels(bosses), dests)]
        position = self.rng.choices(["front", "middle", "back"], weights=[1, 2, 1])[0]
        return Floor7(size=self.size, name="The Great Race", days=self.days, choices=n, times=times,
                      position=position, hubs=[h for row in rows for h in row],
                      achievements=[list(a) for a in ACHIEVEMENTS7], seed=self.seed)


def boss_stage(leg: int, times: int) -> List[int]:
    """The boss corridors' threat levels a row of the course may hold. The
    course runs in thirds -- the first neighborhood and borough, the middle
    borough to county, the last city to the floor's own -- and the chute and
    row 1 are always in the first."""
    stages = FLOOR7_CFG["boss_stages"]
    stage = 0 if leg < 2 else min(len(stages) - 1, leg * len(stages) // max(1, times))
    return list(stages[stage])


def boss_stage_words(levels: List[int]) -> str:
    """ "Lv 6–8 (borough, city or county)" """
    tiers = [FLOOR7_CFG["boss_tier"][lv] for lv in levels]
    return (f"Lv {levels[0]}–{levels[-1]} ({', '.join(tiers[:-1])} or {tiers[-1]})"
            if len(levels) > 1 else f"Lv {levels[0]} ({tiers[0]})")


def boss_stages_text(times: int) -> str:
    """How the boss corridors climb along a course of so many rows."""
    spans = []
    for leg in range(times):
        levels = boss_stage(leg, times)
        if spans and spans[-1][0] == levels:
            spans[-1][2] = leg
        else:
            spans.append([levels, leg, leg])

    def rows(a, b):
        if a == 0:
            return "in the chute" if b == 0 else ("in the chute and row 1" if b == 1
                                                  else f"from the chute to row {b}")
        return f"in row {a}" if a == b else (f"in rows {a} and {b}" if b == a + 1
                                             else f"in rows {a} to {b}")
    said = "; ".join(f"{boss_stage_words(levels)} {rows(a, b)}" for levels, a, b in spans)
    return (f"Boss corridors climb with the course: {said}. A row's boss corridors repeat a tier "
            f"only once they've used every one the row can hold, and no hub offers the same tier "
            f"twice.")


def row_band(leg: int, times: int) -> Tuple[int, int]:
    """The levels a row's ordinary mobs run, the chute being row 0: FLOOR7_CFG's
    mob_climb from its first band to its last, in even steps. An elite
    corridor's run elite_bonus higher."""
    (a0, b0), (a1, b1) = FLOOR7_CFG["mob_climb"]
    f = leg / max(1, times - 1)
    s = _CREW["shift"]      # rounded as written, so a crew's level moves a row whole
    return (int(round(a0 - s + (a1 - a0) * f)) + s, int(round(b0 - s + (b1 - b0) * f)) + s)


def mob_climb_text(times: int) -> str:
    (a0, b0), (a1, b1) = row_band(0, times), row_band(times - 1, times)
    return (f"Mobs climb with the course too: Level {a0}–{b0} in the tubes out of the chute, "
            f"{a1}–{b1} in the ones out of the last row, and an elite corridor's run "
            f"{FLOOR7_CFG['elite_bonus']} higher.")


def tube_hold(t: Tube) -> int:
    """Hours a tube stays shut behind a party; a boss corridor's, after the fight."""
    hold = FLOOR7_CFG["hold"]
    return hold.get(t.threat, max(hold.values()))


def hour_day(hour: int) -> str:
    """ "day 2" for hour 30 of a countdown."""
    return f"day {hour // 24 + 1}"


def swarm_clock(fl: Floor7) -> dict:
    """The hour of the countdown the janitors' front reaches every hub, and the
    exit ("Exit"), by hub label. They come down the chute at their head start
    and go down every tube at once, as a crawler would but for the uses: a
    tube's mouth holds them for the hours it stays shut, and they walk it at
    their share of the pace. A hub is theirs by the shortest way into it, which
    is nearly always a boss corridor."""
    p = fl.pursuer
    clock = {fl.hubs[0].label: p.head_start if p else 0} if fl.hubs else {}
    for h in fl.hubs:                              # in row order: a tube only leads on
        for t in h.tubes:
            out = tube_swarm(fl, h, t, clock)[1]
            clock[t.to] = min(clock.get(t.to, out), out)
    return clock


def tube_swarm(fl: Floor7, hub: Hub, t: Tube, clock: Optional[dict] = None) -> Tuple[int, int]:
    """The hours the janitors' front goes into a tube and comes out of it."""
    clock = swarm_clock(fl) if clock is None else clock
    went_in = clock[hub.label] + tube_hold(t)
    return went_in, went_in + int(round(tube_hours(t) / FLOOR7_CFG["pursuer"]["pace"]))


def tube_shut(fl: Floor7, hub: Hub, t: Tube) -> int:
    """Hours until a fight or boss corridor opens, if a party went into it just
    ahead of this one; 0 if it is open (or closed for good: see tube_closed).
    Rolled per tube from the floor's seed, at the odds of the party's place in
    the pack, so a change of place changes what is shut and nothing else."""
    if t.threat < 3 or tube_closed(fl, hub, t):
        return 0
    k = next((i for i, x in enumerate(hub.tubes) if x is t), 0)
    rng = random.Random(f"floor{fl.number}|{fl.seed}|shut|{hub.label}|{k}")
    roll, hours = rng.random(), rng.randint(1, tube_hold(t))
    return hours if roll < FLOOR7_CFG["shut_chance"].get(fl.position, 0) else 0


def add_pursuer(fl) -> None:
    """Deal a Floor 7 its janitor mob. On a stream of its own after the floor
    is built, so nothing else moved, and a floor file from before it gets the
    one a fresh build of its seed would."""
    if not isinstance(fl, Floor7) or fl.pursuer is not None:
        return
    c = FLOOR7_CFG["pursuer"]
    rng = random.Random(f"floor{fl.number}|{fl.seed}|pursuer")
    p = rng.choice(PURSUERS)
    fl.pursuer = Pursuer(p["name"], p["form"], p["tell"], p["caught"], p["shake"],
                         c["level"], c["head_start"])


def pursuer_build(p: Pursuer) -> MobBuild:
    """The swarm's stat block at the level it starts: a mob, not a boss, but on
    a floor boss's points, being thousands of mobs."""
    return build_mob(p.name, p.level, "mob", where="every tube, behind the race",
                     kind_from=p.form, description=f"Janitor mob. {p.form}", default_kind="brute",
                     sentence=True, well_built=True, per_level=FLOOR7_CFG["pursuer"]["points"])


def pursuer_health(p: Pursuer, level: int) -> int:
    """Its health at a level: its build's Constitution, grown in step."""
    base, con = MOB_BUILDS["base"], pursuer_build(p).stats["CON"]
    grown = base + int(round((con - base) * level / max(1, p.level)))
    return grown * CRAWLER_STATS["knobs"]["hp_per_con"]


def pursuer_days(fl: Floor7) -> List[Tuple[int, int, int]]:
    """Day by day: the swarm's level on what the race leaves it, and the health
    it takes to break it off a party."""
    c, p = FLOOR7_CFG["pursuer"], fl.pursuer
    out = []
    for day in range(1, fl.days + 1):
        level = p.level + c["per_day"] * (day - 1)
        out.append((day, level, int(round(pursuer_health(p, level) * c["break"]))))
    return out


def pursuer_section(fl: Floor7) -> List[str]:
    """The janitors: their clock, what being in them is, and how they grow."""
    p = fl.pursuer
    if not p:
        return []
    c = FLOOR7_CFG
    k = c["pursuer"]
    speed = "half the pace" if k["pace"] == 0.5 else f"{k['pace']:.0%} of the pace"
    clock = swarm_clock(fl)
    last = max(h.leg for h in fl.hubs)
    reach = min(clock[h.label] for h in fl.hubs if h.leg == last)
    o = [
        "## The Janitors", "",
        "This floor's janitor mob is a swarm, and it doesn't wait for the race to end. It comes "
        "down the chute behind the pods and fills every tube, eating what the race leaves, and it "
        "grows on it.", "",
        f"- **What it is:** {p.name}: {p.form}. A janitor mob, Level {p.level} when it starts; one "
        f"mob with one health bar, however many tubes it's in. Nothing kills it.",
        f"- **Its clock:** it comes down the chute at hour {p.head_start} and goes down every tube "
        f"at once, by a crawler's rules but for one: a tube's mouth holds it for the hours that "
        f"tube stays shut, it goes one way, and it never uses a tube up. It moves at {speed} "
        f"({c['pace_kmh'] * k['pace']:g} km/h) and never stops. Each hub's line gives the hour "
        f"its front gets there, and each tube's the hours it goes in and comes out.",
        f"- **Behind the front:** everything the front has passed is the swarm. It takes the "
        f"shortest way into every hub, so it's in the last row by hour {reach} and at the exit "
        f"portals by hour {clock['Exit']}, and the far end of a long tube is mostly in it days "
        f"before anyone walking that tube is: the hub's hour says. Come out of a tube after the "
        f"hub's hour and you come out into it.",
        f"- **Signs:** {p.tell} The party notices when the front is {k['signs_at']} hours off or "
        f"less.",
        f"- **In it:** {p.caught}",
        f"- **Breaking out:** take a quarter of its health off it and it falls back from round "
        f"you for {k['rally']} hours, then closes in again. A break is a way out, not a wound: "
        f"the swarm loses nothing by it. The table has the health by day."
        if k["break"] == 0.25 else
        f"- **Breaking out:** take {k['break']:.0%} of its health off it and it falls back from "
        f"round you for {k['rally']} hours, then closes in again. A break is a way out, not a "
        f"wound: the swarm loses nothing by it. The table has the health by day.",
        "- **Getting ahead of it:** it's slower than you are. Its front is somewhere ahead; walk "
        "through to it, breaking out as you go, and past the front the glass is clear until it "
        "catches up.",
        "- **Safe rooms:** it can't come into a safe room, a club or a guild hall, and it doesn't "
        "leave the door.",
        f"- **It feeds:** it grows {k['per_day']} levels a day on what the race leaves behind. "
        f"What your party leaves is on top of that, for good: {k['fed_boss']} levels for every "
        f"boss left dead in its corridor, and {k['fed_crawler']} for every crawler it eats.",
        f"- **Shaking it:** {p.shake}",
        "- **The end of it:** it doesn't follow through the exit portals, and that's the only "
        "end it has.", "",
        "| Day | Level | Health to break out |",
        "|---:|---:|---:|"]
    o += [f"| {day} | {level} | {health:,} |" for day, level, health in pursuer_days(fl)]
    return o + [""]


def tube_closed(fl: Floor7, hub: Hub, t: Tube) -> bool:
    """Whether a tube is already closed when the party reaches its hub: the
    crawlers ahead of them in the pack have used it up. From the front of the
    pack nothing is; from the middle, the zero tubes of the first half of the
    course; from the back, every zero tube, and the puzzle tubes of the first
    half."""
    half = (fl.times + 1) // 2
    if fl.position == "front":
        return False
    if fl.position == "back":
        return t.threat == 0 or (t.threat == 1 and hub.leg < half)
    return t.threat == 0 and hub.leg < half


def position_text(fl: Floor7) -> str:
    half = (fl.times + 1) // 2
    where = fl.position if fl.position in ("front", "back") else "middle"
    if where == "front":
        return "the front of the pack. Every tube is open when you reach it."
    shut = (" Now and then a fight or a boss corridor is shut for a few hours when you get there: "
            "a party went in just ahead of you.")
    if where == "back":
        return (f"the back of the pack. Every zero tube is closed before you reach it, and so "
                f"are the puzzle tubes of the first {half} rows: the crawlers ahead of you used "
                f"them up.{shut}")
    return (f"the middle of the pack. By the time you reach a hub in the first {half} rows its "
            f"zero tube is closed: the crawlers ahead of you used it.{shut}")


def pitstop_parts(h: Hub, short: bool = False) -> List[str]:
    """What a hub has, in the order the write-up and the map list it."""
    return [p for p, on in (("safe room", h.safe_room),
                            (f"shop: {h.shop}", bool(h.shop)),
                            (f"guild{'' if short else ' hall'}: {h.guild}", bool(h.guild)),
                            ("Desperado Club" + ("" if short else " entrance"), h.desperado),
                            ("Club Vanquisher" + ("" if short else " entrance"), h.vanquisher)) if on]


def pitstop_text(h: Hub) -> str:
    return "; ".join(pitstop_parts(h)) or "nothing; a bare junction and its tubes"


KM_PER_MILE = 1.609


def tube_hours(t: Tube) -> int:
    """How long a tube takes to walk, at the floor's pace."""
    return max(1, round(t.km / FLOOR7_CFG["pace_kmh"]))


def tube_miles(t: Tube) -> int:
    return max(1, round(t.km / KM_PER_MILE))


def tube_length(t: Tube) -> str:
    return f"{t.km} km ({tube_miles(t)} mi), {tube_hours(t)} h at pace"


def tube_uses(t: Tube) -> str:
    if t.boss or t.uses <= 0:
        return (f"one party at a time; it stays shut {tube_hold(t)} h after the boss or the party "
                f"is dead, then the boss respawns and it opens")
    return f"{t.uses} use{'' if t.uses == 1 else 's'}, shut {tube_hold(t)} h behind each"


def tube_short(t: Tube) -> str:
    """What is in a tube, in a few words, for the map."""
    if t.boss:
        return f"{t.boss.tier} boss {t.boss.name}"
    if t.threat == 0:
        return "empty, long"
    if t.threat == 1:
        return "puzzle gate"
    what = t.mob.name if t.mob else "mobs"
    if t.threat == 3:
        return f"elites: {what}"
    return f"{what} + traps" if t.traps else what


def tube_lines(fl: Floor7, hub: Hub, t: Tube, indent: str = "  ") -> List[str]:
    """A tube in the write-up: its label, plainly, and what is in it."""
    head = f"{indent}- **Lv {t.threat} → {t.to}** — {tube_length(t)}"
    if t.threat == 1:
        head += " and then the puzzle"
    elif t.boss:
        head += " and then the fight"
    head += f", {tube_uses(t)}"
    if fl.pursuer:
        went_in, came_out = tube_swarm(fl, hub, t)
        head += f"; janitors in at hour {went_in}, out at hour {came_out}"
    head += "."
    wait = tube_shut(fl, hub, t)
    closed = (" **Closed when you arrive.**" if tube_closed(fl, hub, t) else
              f" **Shut when you arrive: a party went in ahead of you, and it opens in {wait} h.**"
              if wait else "")
    o = []
    if t.boss:
        b = t.boss
        o.append(f"{head} {b.tier.title()} boss: {b.name} (Level {b.level}).{closed}")
        o.append(f"{indent}  - Form: {b.form}.")
        o.append(f"{indent}  - Corridor: {b.chamber}.")
        o.append(f"{indent}  - Mechanic: {b.mechanic}")
        o.append(f"{indent}  - Drops: a {boss_box(b.tier, fl.number)}")
    elif t.threat == 0:
        o.append(f"{head} Nothing in it, and it's long. {t.note}{closed}")
    elif t.threat == 1:
        o.append(f"{head} A puzzle gate: “{t.puzzle}”{closed}")
        o.append(f"{indent}  - *{t.puzzle_note}*")
    else:
        lo, hi = t.level_range
        what = f"{t.mob.name}, Level {lo}–{hi}" if t.mob else "mobs"
        if t.threat == 3:
            o.append(f"{head} A corridor of elites: {what}. {t.note}{closed}")
        elif t.threat == 4:
            o.append(f"{head} {what}, and traps: {'; '.join(t.traps)}.{closed}")
        else:
            o.append(f"{head} {what}; a hike.{closed}")
        if t.mob:
            o.append(f"{indent}  - {t.mob.quirk}")
            o.append(f"{indent}  - *{t.mob.description}*")
    return o


def render7(fl: Floor7) -> str:
    c = FLOOR7_CFG
    hours = fl.days * 24
    rows = {}
    for h in fl.hubs:
        rows.setdefault(h.leg, []).append(h)
    legs = sorted(rows)
    tubes = [t for h in fl.hubs for t in h.tubes]
    bosses = [t for t in tubes if t.boss]
    zeros = [t for t in tubes if t.threat == 0]
    pace = c["pace_kmh"]
    per_row = max((len(rows[leg]) for leg in legs if leg), default=0)
    o = [f"# Floor 7 — {fl.name} ({fl.size})", "", "## Summary", ""]
    o.append(f"- **Countdown:** {fl.days} days ({hours} hours). The floor collapses on anyone still in the maze.")
    o.append(f"- **The course:** {fl.times} choices of {fl.choices} tubes: the starting chute, "
             f"{len(legs) - 1} rows of {per_row} hubs, then the exit portals. {len(fl.hubs)} hubs, "
             f"{len(tubes)} tubes, {len(bosses)} of them boss corridors.")
    o.append(f"- **Pace:** {pace} km/h ({round(pace / KM_PER_MILE)} mph). The countdown is "
             f"{hours * pace:,} km of walking; every tube's hours are at that pace, with its "
             f"fight or puzzle on top.")
    o.append(f"- **Your start:** {position_text(fl)}")
    clock = swarm_clock(fl) if fl.pursuer else {}
    if fl.pursuer:
        o.append(f"- **Janitor mob:** {fl.pursuer.name} (Level {fl.pursuer.level}, and growing): "
                 f"a swarm that comes down the chute at hour {fl.pursuer.head_start} and fills "
                 f"every tube. Its front is at the exit portals by hour {clock['Exit']}. See "
                 f"[The Janitors](#the-janitors).")
    if zeros:
        o.append(f"- **The zero tubes:** {min(t.km for t in zeros)}–{max(t.km for t in zeros)} km each "
                 f"({min(tube_hours(t) for t in zeros)}–{max(tube_hours(t) for t in zeros)} hours at "
                 f"pace), about half the floor, and each passes once. Two in a row and the countdown "
                 f"wins.")
    o.append(f"- **Seed:** {fl.seed}")
    o.append("")
    o.append("## Floor Rules")
    o.append("")
    for r in F7_RULES:
        o.append(f"- {r}")
    o.append("")
    o.append("## Threat Levels")
    o.append("")
    o.append("Every tube's label says which it is.")
    o.append("")
    o.append("| Lv | What's in it | How far | Shut behind a party | Uses |")
    o.append("|---:|---|---|---|---|")
    for level, what, how_long in THREAT_LEVELS:
        o.append(f"| {level} | {what} | {how_long} | {c['hold'][int(level)]} h | "
                 f"{c['uses'].get(int(level), 0)} |")
    tiers = ", ".join(f"{lv} {tier}" for lv, tier in c["boss_tier"].items())
    held = ", ".join(f"{c['hold'][lv]}" for lv in c["boss_tier"])
    o.append(f"| 5–9 | A boss, by tier: {tiers}. | short: the fight | {held} h by tier, from the "
             f"end of the fight | one party at a time; the boss respawns when it opens |")
    o.append("")
    o.append(boss_stages_text(fl.times))
    o.append("")
    o.append(mob_climb_text(fl.times))
    o.append("")
    o.extend(pursuer_section(fl))
    o.append("## The Course")
    o.append("")
    odds = c["pitstop"]
    o.append("From the chute every tube leads to a hub in the next row, and from the last row to "
             "the exit. A tube's line gives its threat level and where it comes out, how far it "
             "runs and how many parties it takes before it closes, and what is in it.")
    o.append("")
    o.append(f"Every hub is a pitstop, and each rolled what it has: a safe room "
             f"{odds['safe_room']:.0%} of the time, a shop {odds['shop']:.0%}, a guild hall "
             f"{odds['guild']:.0%}, a Desperado Club entrance {odds['desperado']:.0%} and a Club "
             f"Vanquisher entrance {odds['vanquisher']:.0%}. The hub's line says which it has.")
    o.append("")
    for leg in legs:
        if leg == 0:
            o.append("### The start")
            o.append("")
            for note in POD_NOTES:
                o.append(f"- {note}")
            if fl.pursuer:
                o.append(f"- **Janitors:** down the chute at hour {clock['Start']}.")
        else:
            o.append(f"### Row {leg}")
            o.append("")
            o.append(f"Boss corridors in this row: {boss_stage_words(boss_stage(leg, fl.times))}.")
            o.append("")
            lo, hi = row_band(leg, fl.times)
            bonus = c["elite_bonus"]
            o.append(f"Mobs in this row's tubes: Level {lo}–{hi}, and its elites "
                     f"{lo + bonus}–{hi + bonus}.")
            o.append("")
        for h in rows[leg]:
            if leg:
                o.append(f"#### {h.label}. {h.name}")
                o.append("")
                o.append(f"- **Pitstop:** {pitstop_text(h)}.")
                if fl.pursuer:
                    late = ", after the floor has ended" if clock[h.label] >= hours else ""
                    o.append(f"- **Janitors:** their front is here at hour {clock[h.label]} "
                             f"({hour_day(clock[h.label])}{late}).")
            o.append("- **Tubes out:**")
            for t in h.tubes:
                o += tube_lines(fl, h, t)
            o.append("")
    o.append("### The exit portals")
    o.append("")
    for note in PORTAL_NOTES:
        o.append(f"- {note}")
    o.append("")
    if fl.achievements:
        o.append("## Achievements")
        o.append("")
        o.append("The two the books hand out for this floor.")
        o.append("")
        for name, trigger, reward in fl.achievements:
            o.append(f"- **{name}:** {trigger} → {reward}")
        o.append("")
    o.extend(crawler_section(fl))
    return "\n".join(o)


TUBE_COLORS = {"slow": "#2e7d32", "fight": "#b36b00", "boss": "#8a1a1a", "closed": "#999999"}


def tube_band(t: Tube) -> str:
    return "boss" if t.threat >= 5 else "fight" if t.threat >= 3 else "slow"


def render7_svg(fl: Floor7) -> str:
    rows = {}
    for h in fl.hubs:
        rows.setdefault(h.leg, []).append(h)
    legs = sorted(rows)
    widest = max(len(r) for r in rows.values())
    n = max((len(h.tubes) for h in fl.hubs), default=fl.choices)
    CW, PITCH = 230, 250
    CH = 76 + 15 * n
    RP = CH + 34
    W = max(800, PAD * 2 + PITCH * widest - (PITCH - CW))
    H = HEADER + PAD + RP * (len(legs) + 1) + 88 + (18 if fl.pursuer else 0)
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" font-family="Helvetica, Arial, sans-serif">',
         f'<rect width="{W}" height="{H}" fill="#f6f2ea"/>',
         _text(PAD, 32, f"Floor 7 — {fl.name}", size=22, weight="bold"),
         _text(PAD, 54, f"{fl.days} days  •  {fl.times} choices of {fl.choices} tubes  •  pace "
                        f"{FLOOR7_CFG['pace_kmh']} km/h  •  start: the {fl.position} of the pack  •  "
                        f"seed {fl.seed}", size=12, fill="#555")]
    # Where every card is: the rows top to bottom, each centred.
    at = {}
    for leg in legs:
        row = rows[leg]
        x0 = (W - (PITCH * len(row) - (PITCH - CW))) / 2
        y = HEADER + PAD + leg * RP
        for k, h in enumerate(row):
            at[h.label] = (x0 + k * PITCH, y)
    at["Exit"] = ((W - CW) / 2, HEADER + PAD + len(legs) * RP)
    clock = swarm_clock(fl) if fl.pursuer else {}
    # The tubes, as lines under the cards: one to each hub a card's tubes reach.
    for h in fl.hubs:
        x, y = at[h.label]
        seen = []
        for t in h.tubes:
            if t.to in seen or t.to not in at:
                continue
            seen.append(t.to)
            tx, ty = at[t.to]
            o.append(f'<line x1="{x + CW / 2:.1f}" y1="{y + CH}" x2="{tx + CW / 2:.1f}" y2="{ty}" '
                     f'stroke="#bbb" stroke-width="2"/>')
    for i, h in enumerate(fl.hubs):
        x, y = at[h.label]
        fill, stroke = ("#e9e2d0", "#555") if h.leg else ("#d9d6cf", "#2e8b57")
        o.append(f'<rect x="{x:.1f}" y="{y}" width="{CW}" height="{CH}" fill="{fill}" stroke="{stroke}" stroke-width="2"/>')
        _hit(("hubs", i), "rect", x, y, CW, CH)
        o.append(_text(x + 10, y + 22, h.label, size=16, weight="bold"))
        if fl.pursuer:
            o.append(_text(x + CW - 4, y + CH + 12, f"janitors: hour {clock[h.label]}", size=10,
                           anchor="end", fill="#8a1a1a"))
        o.append(_text(x + 18 + 9 * len(h.label), y + 22, _fit(h.name, 24), size=12, weight="bold"))
        # What it has, on two lines at most.
        lines, line = [], ""
        for part in (pitstop_parts(h, short=True) or ["bare junction"]) if h.leg else ["the pods, then the chute"]:
            if line and len(line) + 5 + len(part) > 38:
                lines.append(line)
                line = ""
            line = f"{line}  •  {part}" if line else part
        lines.append(line)
        for k, text in enumerate(lines[:2]):
            o.append(_text(x + 10, y + 38 + 14 * k, _fit(text, 38), size=10, fill="#444"))
        ly = y + 70
        for j, t in enumerate(h.tubes):
            closed = tube_closed(fl, h, t)
            color = TUBE_COLORS["closed" if closed else tube_band(t)]
            uses = "reopens" if t.boss or t.uses <= 0 else f"×{t.uses}"
            wait = tube_shut(fl, h, t)
            if wait:
                uses = f"shut {wait}h"
            o.append(_text(x + 10, ly, _fit(f"Lv {t.threat} → {t.to}  {t.km} km  {uses}  {tube_short(t)}", 40),
                           size=10, fill=color, style="text-decoration:line-through" if closed else ""))
            _hit(("hubs", i, "tubes", j), "rect", x + 6, ly - 11, CW - 12, 14)
            ly += 15
    ex, ey = at["Exit"]
    o.append(f'<rect x="{ex:.1f}" y="{ey}" width="{CW}" height="54" fill="#222"/>')
    o.append(_text(ex + CW / 2, ey + 24, "EXIT PORTALS", size=14, weight="bold", anchor="middle", fill="#fff"))
    o.append(_text(ex + CW / 2, ey + 42, "no stairs, no doors; they pull", size=10, anchor="middle", fill="#ddd"))
    if fl.pursuer:
        o.append(_text(ex + CW - 4, ey + 54 + 12, f"janitors: hour {clock['Exit']}", size=10,
                       anchor="end", fill="#8a1a1a"))
    ky = ey + 54 + 28
    o.append(_text(PAD, ky, "Green: slow tubes (Lv 0–2).  Amber: fights (Lv 3–4).  Red: boss corridors "
                   "(Lv 5–9).  Struck through: closed when you arrive.", size=11))
    o.append(_text(PAD, ky + 18, f"Each line: level → where it comes out, km (at {FLOOR7_CFG['pace_kmh']} km/h), "
                   "parties it takes (×) or that it reopens, and what's in it. Rows run top to bottom.", size=11, fill="#555"))
    o.append(_text(PAD, ky + 36, "Shut 3h: a party went in just ahead of you, and it opens in 3 hours.",
                   size=11, fill="#555"))
    if fl.pursuer:
        p = fl.pursuer
        o.append(_text(PAD, ky + 54, f"Janitors: {p.name} (Level {p.level}, and growing), a swarm in "
                       f"every tube from hour {p.head_start}. Under a card: the hour its front gets there.",
                       size=11, fill="#8a1a1a"))
        _hit(("pursuer",), "rect", PAD, ky + 43, W - 2 * PAD, 15)
    o.append("</svg>")
    return "\n".join(o)


# ===========================================================================
# FLOOR 8 — THE GHOSTS OF EARTH
# One region: a polar map of three rings x N wedges around a starting
# structure, folklore mobs as T'Ghee totems, a Phase 2 deckmaster ladder.
# ===========================================================================

FLOOR8_CFG = {
    "days": 21,
    "phase1_days": 14,
    "radius_km": 99,
    "ring_bands": {1: (40, 50), 2: (50, 62), 3: (62, 75)},
    "deckmaster_levels": [40, 45, 50, 55, 60, 65, 70, 75, 80],
    "keymaster_level": 85,
    "unique_level": (90, 99),
    "legendary_levels": {3: (78, 90), 2: (66, 72)},     # a Legendary's, by its ring
    # What a creature is statted on in the Bestiary, by its card's rarity: its
    # stat points a level (an ordinary mob elsewhere has 1, a crawler 3) and the
    # COMBAT row it hits by. Every one hits as a mob does, one attack a round of
    # an ordinary mob's die or an elite's, and the floor's multiplier does the
    # rest: a rarer creature is stronger by its points. From Rare up none is
    # poorly built.
    "card_builds": {"Common": (2, "ordinary"), "Uncommon": (2, "elite"), "Rare": (3, "elite"),
                    "Very Rare": (3, "elite"), "Mythic": (4, "elite"),
                    "Legendary": (5, "elite"), "Unique": (9, "elite")},
    # A creature's rung on the XP ladder, by its card's rarity: a Legendary a
    # county boss's and a Unique a floor boss's, as their points are.
    "card_xp": {"Common": 1, "Uncommon": 1, "Rare": 2, "Very Rare": 3, "Mythic": 4,
                "Legendary": 5, "Unique": 8},
    "well_built_from": "Rare",
    # A totem deals this much more damage, in percent, to one of a bond its own
    # bond is strong against.
    "strong_bonus": 25,
    # Cards of this rarity and rarer have a personality.
    "personality_from": "Mythic",
    # The boss tier a Legendary and a Unique count as in the Bestiary, which
    # puts them in its table of bosses against a party. A Unique is a demigod in
    # the books, so it has the points of the strongest thing there is.
    "card_tiers": {"Legendary": "county", "Unique": "floor"},
    "key_km": (10, 15),
    "key_hours": 48,
    "squads_in_region": (60, 300),
    "pace_kmh": 5,                      # on foot, as Floor 7's tubes are walked
    # Phase 3, the race home, is the countdown's last four days. Fewer than half
    # the region's squads have their key by then; every other squad is placed at
    # a key-holder's door to block it. A rival squad without a key is at the
    # party's own door this often, and a blocking squad's crawlers start
    # somewhere in this band.
    "phase3_days": 4,
    "key_share": (0.25, 0.45),
    "rival_at_door": 1 / 3,
    "door_levels": (64, 78),
    # Where a squad goes. Phase 1's region is the squad's own pick, from all
    # over the Earth (293 regions in the books). Phase 2 offers it this many
    # other regions ("at least two", the announcement says), and a squad with no
    # key by Phase 3 is offered this many where key-holders are racing home. A
    # key-holder's crawlers got past a keymaster, so they start higher than a
    # blocker's.
    "phase2_choices": 3,
    "phase3_choices": (2, 3),
    "holder_levels": (70, 84),
    # A region's first safe room is this close to its starting structure, in km.
    "safe_room_near_km": (4, 9),
}
# How far out each ring runs, as a share of the region's radius. The map draws
# them there too.
RING_SHARE8 = {1: 0.42, 2: 0.72, 3: 1.0}

# holders: the key-holding squads written up in the region a squad without a
# key is sent to. safe_rooms: how many each region has.
SIZE8_CFG = {"small": {"wedges": 4, "rivals": 2, "holders": 2, "safe_rooms": 2},
             "medium": {"wedges": 6, "rivals": 4, "holders": 3, "safe_rooms": 4},
             "large": {"wedges": 8, "rivals": 6, "holders": 4, "safe_rooms": 8}}

F8_RULES = [
    "Squads are unbreakable, five crawlers at most. Each squad has six empty totem slots and must fill them before it can advance.",
    "The squad leader holds twenty flags. Drop any creature (ghosts included) to 5% health or below and plant a flag: it becomes a T'Ghee totem card.",
    "Cards come in seven rarities: Common, Uncommon, Rare, Very Rare, Mythic, Legendary and Unique. A region's Common and Uncommon creatures, and a couple of its Rares, are local animals with punny names; everything rarer is supernatural, and its one Unique is a local legend.",
    "Rarer creatures live farther out: Common and Uncommon in ring 1, Rare and Very Rare in ring 2, Very Rare and Mythic in ring 3. Legendaries roam the outer rings, and the Unique keeps to one outer zone.",
    "Totems summon for the duration printed on the card and are reusable even if the summoned monster dies.",
    "Utility cards target your own summoned totems. Snares only play while an enemy totem is out. Mystic cards act on squads, leaders, or decks.",
    "Consumable cards are gone the first time they're played, even in a practice arena. Cooldowns don't reset after practice.",
    "Totems can be stolen from other squads. At the start of Phase 2 every unplaced totem dissipates and a squad holds exactly six.",
    "Every squad picked its region before the floor began, from 293 of them all over the Earth. Each region has two stairwells, and a squad starts by one of them.",
    "Phase 1 (14 days): explore, capture, build. Difficulty rises with distance from the starting structure. No squad can leave its region.",
    f"Phase 2: the squad is offered {FLOOR8_CFG['phase2_choices']} other regions and is sent to the one it picks. Ten numbered deckmasters seed it, Level {{dm_lo}} to {{dm_hi}}. From #4 on they have bodyguards. The first nine drop tokens; feed all nine to the vending machine to open the keymaster fight. The key opens only the stairwell by your Phase 1 start, back in your own region.",
    f"Phase 3 starts at midnight on December 26th and runs the countdown's last {FLOOR8_CFG['phase3_days']} days. Key-holders are dropped at a random point in their own region and race home. Every squad without a key is offered {' or '.join(map(str, FLOOR8_CFG['phase3_choices']))} regions, and is placed at a key-holder's stairwell door in the one it picks: its only way down is to take that key.",
    "Every surviving squad keeps one T'Ghee card when the floor collapses.",
]


@dataclass
class TotemCard:
    name: str
    rarity: str
    duration: str
    ability: str
    bond: str = ""             # its bond, or its two ("Tide + Veil"): totems out together with the same, or paired ones, do more
    personality: str = ""      # a Mythic or rarer totem's, by name; how it behaves once it is out


@dataclass
class Zone8:
    ring: int
    wedge: int
    label: str
    environment: str
    level_range: Tuple[int, int]
    hazard: str
    # The zone's creatures, each as the totem card it flags into: two of them, of
    # the rarities its ring holds (RING_RARITIES).
    creatures: List[TotemCard] = field(default_factory=list)
    legendary: Optional[str] = None
    legendary_level: Optional[int] = None
    stairwell: Optional[str] = None      # "near" | "far"
    deckmasters: List[int] = field(default_factory=list)
    vending: bool = False
    key: bool = False
    key_km: Optional[int] = None
    unique: Optional[str] = None         # the region's local legend, in one outer zone
    unique_level: Optional[int] = None
    # The cards its Legendary and the Unique flag into, dealt after the build.
    legendary_card: Optional[TotemCard] = None
    unique_card: Optional[TotemCard] = None


@dataclass
class SafeRoom8:
    """A safe room in a Floor 8 region: what it is, and where, as a bearing
    (degrees clockwise from north) and a distance from the starting structure.
    The zone it is in follows from that."""
    what: str
    bearing: int
    km: int


@dataclass
class Deckmaster:
    number: int
    level: int
    zone: str
    bodyguards: int
    quirk: str
    token: bool


@dataclass
class RivalSquad:
    name: str
    logo: str
    size: int
    totems: List[str]
    behavior: str


@dataclass
class BlockerSquad:
    """A squad without a key, placed at the party's stairwell door when Phase 3
    begins, with the six totems a squad holds from Phase 2 on."""
    name: str
    logo: str
    crawlers: int                  # five at most
    levels: Tuple[int, int]        # its crawlers', lowest to highest
    totems: List[str]              # "Name [Rarity]", rarest first
    tactic: str
    rival: bool = False            # one of the rival squads written up with the floor


@dataclass
class RaceHome:
    """Floor 8's Phase 3, the countdown's last days. A squad with its key is
    dropped at a random point in the region and races home to the stairwell by
    its own start, which the key opens for that squad alone; every other squad
    is placed at a key-holder's door to block it."""
    days: int                      # how long it runs: the countdown's last days
    key_holders: int               # squads in the region with their key, under half
    drop_bearing: int              # where the party is dropped: degrees clockwise from north,
    drop_km: int                   # and km out from the starting structure
    rival_keys: List[str]          # the rival squads that have their key
    at_your_door: List[BlockerSquad] = field(default_factory=list)
    no_key_door: str = ""          # from before a squad without a key had a region to go to


@dataclass
class Region8:
    """A region of the floor other than the one the squad started in: where it
    is sent for Phase 2, or, without a key, for Phase 3. A map of its own, the
    same rings and wedges as the squad's own region, of another place's
    folklore."""
    archetype: str
    place: str
    structure: str
    coastal: bool
    wedges: int
    zones: List[Zone8]
    safe_rooms: List[SafeRoom8] = field(default_factory=list)


@dataclass
class Assault:
    """Phase 2: the regions the squad is offered, the one it picks, and that
    region. The deckmasters, the vending machine and the key are in its zones.
    Change the choice and the region is dealt again."""
    options: List[str]
    choice: str
    region: Optional[Region8] = None


@dataclass
class KeyHolder:
    """A squad with its key, in the region a squad without one is sent to."""
    name: str
    logo: str
    crawlers: int
    levels: Tuple[int, int]
    totems: List[str]              # "Name [Rarity]", rarest first
    stairwell: str                 # "near" | "far": the one by its start, which its key opens
    drop_bearing: int              # where it's dropped: degrees clockwise from north,
    drop_km: int                   # and km out from the starting structure
    blockers: int                  # squads placed at its door
    plan: str


@dataclass
class NoKey:
    """Phase 3 for a squad without a key: the regions it is offered, the one it
    picks, that region and the key-holders racing home in it, whose door the
    squad is placed at, and the squads placed there with it. Change the choice
    and all of it is dealt again."""
    options: List[str]
    choice: str
    region: Optional[Region8] = None
    squads: int = 0                # squads in that region,
    key_holders: int = 0           # and how many have their key
    holders: List[KeyHolder] = field(default_factory=list)
    door: str = ""                 # the key-holder whose door the squad is placed at
    with_you: List[BlockerSquad] = field(default_factory=list)


@dataclass
class Floor8:
    size: str
    archetype: str
    place: str
    structure: str
    coastal: bool
    days: int
    squads: int
    wedges: int
    zones: List[Zone8]
    deckmasters: List[Deckmaster]
    keymaster_level: int
    rivals: List[RivalSquad]
    loot_cards: list
    seed: int
    number: int = 8
    other_crawlers: List[CrawlerTeam] = field(default_factory=list)
    crew_level: Optional[int] = None    # the crew's highest level it was built for, if one was given
    race_home: Optional[RaceHome] = None     # Phase 3 with a key, dealt after the build
    phase2: Optional[Assault] = None         # where Phase 2 is, dealt after the build
    no_key: Optional[NoKey] = None           # Phase 3 without a key, dealt after the build
    safe_rooms: List[SafeRoom8] = field(default_factory=list)    # the squad's own region's, dealt after the build


class Generator8:
    FLOOR = 8

    def __init__(self, size, seed, days, region=None, place=None):
        self.rng = random.Random(f"floor{self.FLOOR}|{seed}")
        self.seed = seed
        self.size = size
        self.cfg = FLOOR8_CFG
        self.sc = SIZE8_CFG[size]
        self.days_override = days
        self.region = region
        # The squad's own pick of where to start: a place says which region.
        self.place = None
        if place:
            self.place = find_place8(place)
            if self.place is None:
                raise MapgenError(f"no Floor 8 place is called {place!r}; --list-places names them all")
            home = f8_places()[self.place]
            if region in FOLKLORE and region != home:
                raise MapgenError(f"{self.place} is in {home}, not {region}")
            self.region = home

    def build(self) -> Floor8:
        c = self.cfg
        archetypes = list(FOLKLORE)
        arch = self.region if self.region in FOLKLORE else self.rng.choice(archetypes)
        fk = FOLKLORE[arch]
        place = self.rng.choice(fk["places"])
        if self.place:
            place = self.place
        coastal = self.rng.random() < 0.5
        W = self.sc["wedges"]
        # The zones' creatures, the Unique and the rivals' totems are dealt after
        # the build, by add_creatures.
        zones = _deal_zones8(self.rng, W, fk)

        # The deckmasters, the vending machine and the key are dealt here as they
        # always were, so a seed's rivals and loot stay what they were; add_phase2
        # then lifts them out, into the region Phase 2 is fought in.
        # Deckmasters 1-9 rise outward; keymaster fight at the vending machine.
        dms = []
        for i, lvl in enumerate(c["deckmaster_levels"], start=1):
            ring = 1 if i <= 3 else (2 if i <= 6 else 3)
            z = self.rng.choice([zz for zz in zones if zz.ring == ring])
            z.deckmasters.append(i)
            dms.append(Deckmaster(i, lvl, z.label, 0 if i < 4 else self.rng.randint(2, 6), self.rng.choice(DECK_QUIRKS), True))
        vend = self.rng.choice([z for z in zones if z.ring == 2 and not z.deckmasters] or [z for z in zones if z.ring == 2])
        vend.vending = True
        keyz = self.rng.choice([z for z in zones if z.ring == 2 and z is not vend])
        keyz.key = True
        keyz.key_km = self.rng.randint(*c["key_km"])

        rivals = []
        names = self.rng.sample(SQUAD_NAMES, self.sc["rivals"])
        for nm in names:
            rivals.append(RivalSquad(nm, self.rng.choice(SQUAD_LOGOS), self.rng.randint(2, 5),
                                     [], self.rng.choice(SQUAD_BEHAVIOR)))

        loot = self.rng.sample(UTILITY_CARDS, 2) + self.rng.sample(SNARE_CARDS, 2) + self.rng.sample(MYSTIC_CARDS, 2)
        return Floor8(size=self.size, archetype=arch, place=place, structure=self.rng.choice(STRUCTURES), coastal=coastal,
                      days=self.days_override or c["days"], squads=self.rng.randint(*c["squads_in_region"]), wedges=W,
                      zones=zones, deckmasters=dms, keymaster_level=c["keymaster_level"], rivals=rivals,
                      loot_cards=loot, seed=self.seed)


def _deal_zones8(rng, W: int, fk: dict) -> List[Zone8]:
    """A region's zones: three rings of W wedges, each with its environment,
    levels and ghost hazard; Legendaries in about half the outer ring and one in
    the middle ring; and its two stairwells, near and far."""
    c = FLOOR8_CFG
    legends = fk["creatures"]["Legendary"][:]
    rng.shuffle(legends)
    zones = []
    for ring in (1, 2, 3):
        lo, hi = c["ring_bands"][ring]
        for w in range(W):
            a = rng.randint(lo, hi - 4)
            zones.append(Zone8(ring, w, f"R{ring}W{w + 1}", rng.choice(ENVIRONMENTS[str(ring)]),
                               (a, a + rng.randint(4, 6)), rng.choice(GHOST_HAZARDS)))
    # Legendary creatures in the outer ring (about half the wedges) and one in ring 2.
    outer = [z for z in zones if z.ring == 3]
    rng.shuffle(outer)
    for z, leg in zip(outer[: max(1, W // 2)], legends):
        z.legendary = leg
        z.legendary_level = rng.randint(*FLOOR8_CFG["legendary_levels"][3])
    mid = rng.choice([z for z in zones if z.ring == 2])
    mid.legendary = legends[-1]
    mid.legendary_level = rng.randint(*FLOOR8_CFG["legendary_levels"][2])

    # Stairwells: near (ring 1) and far (ring 3, opposite side).
    near_w = rng.randrange(W)
    far_w = (near_w + W // 2) % W
    next(z for z in zones if z.ring == 1 and z.wedge == near_w).stairwell = "near"
    next(z for z in zones if z.ring == 3 and z.wedge == far_w).stairwell = "far"
    return zones


def f8_places() -> Dict[str, str]:
    """Every place a Floor 8 region can be, and the folklore region it is in."""
    return {p: arch for arch, fk in FOLKLORE.items() for p in fk["places"]}


def find_place8(text) -> Optional[str]:
    """A place by its name as typed: "Havana, Cuba", "havana", or the start of
    one, if only one place starts so."""
    want = str(text or "").strip().casefold()
    if not want:
        return None
    places = list(f8_places())
    for test in (lambda p: p.casefold() == want,
                 lambda p: p.split(",")[0].strip().casefold() == want,
                 lambda p: p.casefold().startswith(want)):
        found = [p for p in places if test(p)]
        if len(found) == 1:
            return found[0]
    return None


def _wedge_dir(w, W):
    dirs = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    return dirs[int(round(w * 8 / W)) % 8]


def creature_name(text: str) -> str:
    """ "Monk Seals (seals that know martial arts)" is Monk Seals."""
    return re.sub(r"\s*\(.*\)$", "", text)


# A T'Ghee card's rarities, rarest last.
CARD_RARITIES = ("Common", "Uncommon", "Rare", "Very Rare", "Mythic", "Legendary", "Unique")
# The two rarities of a zone's creatures, by ring: rarer farther out. Legendaries
# and the Unique have places of their own.
RING_RARITIES = {1: ("Common", "Uncommon"), 2: ("Rare", "Very Rare"), 3: ("Very Rare", "Mythic")}
# What a rival squad has caught by the time the party meets it.
RIVAL_RARITIES = ("Common", "Uncommon", "Rare", "Very Rare")
TOTEM_DURATIONS = ["30 s", "45 s", "60 s", "90 s", "2 min", "3 min"]


def _totem(rng, creature: str, rarity: str) -> TotemCard:
    return TotemCard(creature, rarity, rng.choice(TOTEM_DURATIONS), rng.choice(TOTEM_ABILITIES))


def add_creatures(fl) -> None:
    """Deal a Floor 8's creatures from its region's bank, by card rarity: two in
    every zone, of the rarities its ring holds; the region's Unique, its local
    legend, in one outer zone, away from the Legendaries if it can be; and what
    each rival squad has caught.

    Dealt on a stream of their own after the floor is built, every zone in turn,
    so a floor file from before rarities -- one mob a zone -- gets the creatures
    a fresh build of its seed would. A rival squad keeps any totems it has."""
    zones = getattr(fl, "zones", None) or []
    for z in zones:
        for old in ("mob", "totem", "wildlife", "wildlife_totem"):     # before rarities
            if old in vars(z):
                delattr(z, old)
    tiers = FOLKLORE.get(fl.archetype, {}).get("creatures")
    if not tiers or (all(z.creatures for z in zones) and any(z.unique for z in zones)
                     and all(r.totems for r in fl.rivals)):
        return
    rng = random.Random(f"floor{fl.number}|{fl.seed}|creatures")
    decks = _zone_creatures8(rng, zones, tiers)
    for r in fl.rivals:
        known = [f"{creature_name(decks[x].draw())} [{x}]"
                 for x in rng.choices(RIVAL_RARITIES, k=rng.randint(1, 4))]
        if not r.totems:
            r.totems = known


def _zone_creatures8(rng, zones, tiers) -> dict:
    """Deal a region's zones their creatures, two apiece of the rarities each
    ring holds, and the region's Unique to one outer zone, away from the
    Legendaries if it can be. A zone keeps any it has. Gives back the decks."""
    decks = {r: Deck(rng, tiers[r]) for r in CARD_RARITIES[:5]}
    for z in zones:
        cards = [_totem(rng, decks[r].draw(), r) for r in RING_RARITIES[z.ring]]
        if not z.creatures:
            z.creatures = cards
    outer = [z for z in zones if z.ring == 3]
    home = rng.choice([z for z in outer if not z.legendary] or outer)
    level = rng.randint(*FLOOR8_CFG["unique_level"])
    if not any(z.unique for z in zones):
        home.unique, home.unique_level = tiers["Unique"][0], level
    return decks


def card_bond(name: str) -> str:
    """A creature's bond, or its two as "Tide + Veil": its own wherever it turns
    up, on any floor or seed, so a squad that has met Kelpies once knows what
    they go with. From the bank, by what the creature is; one the bank doesn't
    know gets a bond by its name."""
    who = creature_name(name).casefold()
    known = next((b for n, b in CREATURE_BONDS.items() if n.casefold() == who), None)
    if known:
        return " + ".join(known)
    names = [b["name"] for b in TOTEM_BONDS]
    return random.Random(f"bond|{who}").choice(names)


def card_bonds(card) -> List[str]:
    """A card's bonds, one or two, from its text: "Tide + Veil" or "Tide, Veil"."""
    text = card if isinstance(card, str) else (card.bond or "")
    return [b.strip() for b in re.split(r"[+,/&]", text) if b.strip()]


def _has_personality(rarity: str) -> bool:
    return (rarity in CARD_RARITIES
            and CARD_RARITIES.index(rarity) >= CARD_RARITIES.index(FLOOR8_CFG["personality_from"]))


def _totem_traits8(fl, reg) -> None:
    """Give a region's cards their bonds, its Mythic and rarer ones their
    personalities, and its Legendaries and its Unique the cards they flag
    into. A card keeps what it has.

    Dealt on a stream of their own, by the region's place, so nothing else on
    the floor moved and a region's cards are the same whenever it is dealt."""
    rng = random.Random(f"floor{fl.number}|{fl.seed}|traits|{reg.place}")
    moods = Deck(rng, [p["name"] for p in TOTEM_PERSONALITIES])
    for z in reg.zones:
        for card in z.creatures:
            mood = moods.draw() if _has_personality(card.rarity) else ""
            card.bond = card.bond or card_bond(card.name)
            card.personality = card.personality or mood
        for rarity, text, slot in (("Legendary", z.legendary, "legendary_card"),
                                   ("Unique", z.unique, "unique_card")):
            if not text:
                continue
            card = TotemCard(text, rarity, rng.choice(TOTEM_DURATIONS), rng.choice(TOTEM_ABILITIES),
                             card_bond(text), moods.draw())
            if getattr(z, slot, None) is None:
                setattr(z, slot, card)


def add_totem_traits(fl) -> None:
    """Deal a Floor 8's bonds, personalities and Legendary and Unique cards, in
    the squad's own region and each it goes to: a floor file from before cards
    had them gets what a fresh build of its seed would."""
    if not getattr(fl, "zones", None):
        return
    ph, nk = getattr(fl, "phase2", None), getattr(fl, "no_key", None)
    for reg in (fl, getattr(ph, "region", None), getattr(nk, "region", None)):
        if reg is not None:
            _totem_traits8(fl, reg)


def _personality_text(name: str) -> str:
    """ "Proud: won't ..." -- or just the name, if it is the DM's own."""
    found = next((p for p in TOTEM_PERSONALITIES if p["name"] == name), None)
    return f"{name}: {found['plays']}" if found else name


def _card_text8(card) -> str:
    """ "Totem: summon 60 s. Taunt: ... Bond: Ember. Personality: Proud: ..." """
    said = f"Totem: summon {card.duration}. {card.ability}"
    bonds = card_bonds(card)
    if bonds:
        said += f" {'Bonds' if len(bonds) > 1 else 'Bond'}: {' + '.join(bonds)}."
    if card.personality:
        text = _personality_text(card.personality)
        said += f" Personality: {text}" + ("" if text.endswith(".") else ".")
    return said


def totem_synergy_section(fl) -> List[str]:
    """What totems do together: the bonds and what each gives, the
    personalities on this floor, and each region's creatures by bond."""
    ph, nk = getattr(fl, "phase2", None), getattr(fl, "no_key", None)
    regions = [r for r in (fl, getattr(ph, "region", None), getattr(nk, "region", None)) if r is not None]

    def cards(reg):
        for z in reg.zones:
            yield from z.creatures
            for c in (getattr(z, "legendary_card", None), getattr(z, "unique_card", None)):
                if c is not None:
                    yield c
    if not any(c.bond for reg in regions for c in cards(reg)):
        return []
    o = ["## Totem Synergies", "",
         "Every totem card carries a bond, or two, out of "
         f"{len(TOTEM_BONDS)} marks printed in its corner, and a creature has the same wherever "
         "it's caught. A totem with two bonds counts for both.", "",
         "- **Together:** bonds count over a squad's totems that are out at the same time, whoever "
         "summoned them. Two of a bond out, or three, and each of them gets what the table says.",
         "- **Paired:** one totem of each bond out. A totem with both bonds doesn't pair with itself.",
         f"- **Strong against:** a totem deals {FLOOR8_CFG['strong_bonus']}% more damage to a totem or "
         f"creature of a bond its own is strong against. With two bonds it's strong against all four; "
         f"a target with two is hit harder once, not twice.",
         "- A rival squad's totems have bonds too: the lists under the table give every creature's.", "",
         "| Bond | Of | Two out | Three or more out | Paired | Strong against |",
         "| --- | --- | --- | --- | --- | --- |"]
    for b in TOTEM_BONDS:
        o.append(f"| **{b['name']}** | {b['of']} | {b['two']} | {b['three']} | With {b['with']}: "
                 f"{b['paired']} | {' and '.join(b['strong'])} |")
    moods = list(dict.fromkeys(c.personality for reg in regions for c in cards(reg) if c.personality))
    if moods:
        first = FLOOR8_CFG["personality_from"]
        o += ["", "### Personalities", "",
              f"A {first} or rarer totem has a mind of its own. Its personality is how it behaves "
              f"once it's out, and the squad leader can't order it otherwise. These are on this "
              f"floor:", ""]
        known = [p["name"] for p in TOTEM_PERSONALITIES]
        for name in sorted(moods, key=lambda m: (known.index(m) if m in known else len(known), m)):
            o.append(f"- **{_personality_text(name).replace(':', ':**', 1)}" if name in known
                     else f"- **{name}**")
    for reg in regions:
        o += ["", f"### Bonds in {reg.place}", ""]
        by = {}
        for c in cards(reg):
            mine = card_bonds(c)
            for bond in mine:
                also = [b for b in mine if b != bond]
                by.setdefault(bond, {}).setdefault(
                    creature_name(c.name), c.rarity + (f", also {also[0]}" if also else ""))
        order = [b["name"] for b in TOTEM_BONDS]
        for bond in sorted(by, key=lambda b: (order.index(b) if b in order else len(order), b)):
            o.append(f"- **{bond}:** " + ", ".join(
                f"{n} ({r})" for n, r in sorted(by[bond].items(), key=lambda x: (
                    CARD_RARITIES.index(x[1].split(",")[0]) if x[1].split(",")[0] in CARD_RARITIES else 0,
                    x[0]))))
    o.append("")
    return o


# What a blocking squad holds: its six totems, caught by the end of Phase 2. A
# squad that won its key holds rarer ones.
DOOR_RARITIES = ("Common", "Uncommon", "Rare", "Very Rare", "Mythic")
DOOR_WEIGHTS = (2, 3, 3, 2, 1)
HOLDER_WEIGHTS = (1, 2, 3, 3, 2)


def _six_totems(rng, decks, kinds, weights, known=()) -> List[str]:
    """A squad's six totems, rarest first: the ones it is known to have, and
    the rest dealt by rarity."""
    have = list(dict.fromkeys(known))[:6]
    for _ in range(40):
        if len(have) >= 6 or not kinds:
            break
        r = rng.choices(kinds, weights=weights)[0]
        card = f"{creature_name(decks[r].draw())} [{r}]"
        if card not in have:
            have.append(card)
    return sorted(have, key=_totem_rank)


def _totem_rank(totem: str) -> int:
    """ "Hodags [Rare]" sorts before "Jackrabbits [Uncommon]": rarest first."""
    rarity = totem.rsplit(" [", 1)[-1].rstrip("]")
    return -CARD_RARITIES.index(rarity) if rarity in CARD_RARITIES else 0


def add_race_home(fl) -> None:
    """Deal Floor 8's Phase 3: how many of the region's squads have their key
    (fewer than half), where the party is dropped, which rival squads have
    theirs, and the squads waiting at the party's own stairwell door.

    Dealt on a stream of its own after the floor and its creatures, so nothing
    else on the floor moved; a floor file from before Phase 3 gets what a fresh
    build of its seed would."""
    if getattr(fl, "race_home", None) is not None or not getattr(fl, "zones", None):
        return
    c = FLOOR8_CFG
    rng = random.Random(f"floor{fl.number}|{fl.seed}|phase3")
    share = rng.uniform(*c["key_share"])
    holders = min(max(1, fl.squads - 1), max(1, round(fl.squads * share)))
    bearing = rng.randrange(360)
    km = int(round(c["radius_km"] * math.sqrt(rng.random())))   # anywhere in the region, evenly
    keyed = [r.name for r in fl.rivals if rng.random() < share]
    per_door = max(0, fl.squads - holders) / holders
    at_door = max(1, int(per_door) + (rng.random() < per_door - int(per_door)))

    tiers = FOLKLORE.get(fl.archetype, {}).get("creatures") or {}
    decks = {r: Deck(rng, tiers[r]) for r in DOOR_RARITIES if tiers.get(r)}
    kinds = [r for r in DOOR_RARITIES if r in decks]
    weights = [DOOR_WEIGHTS[DOOR_RARITIES.index(r)] for r in kinds]
    tactics = Deck(rng, BLOCKER_TACTICS)

    def six(known):
        return _six_totems(rng, decks, kinds, weights, known)

    def levels():
        lo = rng.randint(*c["door_levels"])
        return lo, lo + rng.randint(2, 6)

    door = []
    for r in fl.rivals:
        if r.name not in keyed and len(door) < at_door and rng.random() < c["rival_at_door"]:
            door.append(BlockerSquad(r.name, r.logo, r.size, levels(), six(r.totems),
                                     tactics.draw(), rival=True))
    rivals = {r.name for r in fl.rivals}
    names = Deck(rng, [n for n in BLOCKER_SQUADS if n not in rivals])
    while len(door) < at_door:
        door.append(BlockerSquad(names.draw(), rng.choice(BLOCKER_LOGOS), rng.randint(2, 5),
                                 levels(), six([]), tactics.draw()))
    fl.race_home = RaceHome(c["phase3_days"], holders, bearing, km, keyed, door,
                            rng.choice(keyed) if keyed else "")


def _safe_rooms8(fl, reg) -> List[SafeRoom8]:
    """A region's safe rooms, two, four or eight by the floor's size. The first
    is a short walk from the starting structure. The rest go round the rings in
    turn, middle, outer, inner, each in a wedge no other has until every wedge
    has one, and off to one side of its zone, clear of the zone's name on the
    map.

    Dealt on a stream of their own, by the region's place, so nothing else on
    the floor moved and a region has the same safe rooms whenever it is dealt."""
    c, R, W = FLOOR8_CFG, FLOOR8_CFG["radius_km"], reg.wedges
    rng = random.Random(f"floor{fl.number}|{fl.seed}|saferooms|{reg.place}")
    what = {ring: Deck(rng, SAFE_ROOMS8[str(ring)]) for ring in (1, 2, 3)}
    wedges = Deck(rng, range(W))
    rooms = [SafeRoom8(what[1].draw(), rng.randrange(360), rng.randint(*c["safe_room_near_km"]))]
    for k in range(1, SIZE8_CFG.get(fl.size, SIZE8_CFG["medium"])["safe_rooms"]):
        ring = (2, 3, 1)[(k - 1) % 3]
        across = rng.choice((rng.uniform(0.12, 0.26), rng.uniform(0.74, 0.88)))
        outer = R * RING_SHARE8[ring]
        inner = R * RING_SHARE8[ring - 1] if ring > 1 else outer * 0.45
        rooms.append(SafeRoom8(what[ring].draw(), int(round((wedges.draw() + across) * 360 / W)) % 360,
                               int(round(inner + (outer - inner) * rng.uniform(0.2, 0.8)))))
    return rooms


def add_safe_rooms8(fl) -> None:
    """Deal a Floor 8's safe rooms, in the squad's own region and in each
    region it goes to, wherever there are none: a floor file from before the
    floor said where they were gets what a fresh build of its seed would."""
    if not getattr(fl, "zones", None):
        return
    ph, nk = getattr(fl, "phase2", None), getattr(fl, "no_key", None)
    for reg in (fl, getattr(ph, "region", None), getattr(nk, "region", None)):
        if reg is not None and not getattr(reg, "safe_rooms", None):
            reg.safe_rooms = _safe_rooms8(fl, reg)


def _safe_km8(room) -> int:
    return min(max(room.km, 0), FLOOR8_CFG["radius_km"])


def _compass8(bearing: float) -> str:
    return ["N", "NE", "E", "SE", "S", "SW", "W", "NW"][int((bearing % 360 + 22.5) // 45) % 8]


def safe_rooms_in8(reg, z=None) -> List[Tuple[int, "SafeRoom8", Optional[Zone8]]]:
    """A region's safe rooms as (number, room, the zone it is in), numbered as
    the map numbers them; those in one zone, if a zone is given."""
    found = [(k, r, f8_zone_at(reg, r.bearing, _safe_km8(r)))
             for k, r in enumerate(getattr(reg, "safe_rooms", None) or [], start=1)]
    return [f for f in found if z is None or f[2] is z]


def _safe_where8(room) -> str:
    return f"{_safe_km8(room)} km {_compass8(room.bearing)} of the starting structure"


def _safe_rooms_line8(reg) -> str:
    """ "2, numbered on the map, by distance and direction from the starting
    structure: 1 in R1W3 (6 km S) and 2 in R2W1 (55 km N)." What each is, is
    with its zone."""
    rooms = safe_rooms_in8(reg)
    if not rooms:
        return "none."
    return (f"{len(rooms)}, numbered on the map, by distance and direction from the starting structure: "
            + and_list(f"{k} in {z.label if z else 'the region'} ({_safe_km8(r)} km {_compass8(r.bearing)})"
                       for k, r, z in rooms) + ".")


def region8(fl, place: str) -> Region8:
    """Another region of a Floor 8, by its place: the same on a seed wherever
    the squad meets it, and whatever else it picks."""
    arch = f8_places()[place]
    fk = FOLKLORE[arch]
    rng = random.Random(f"floor{fl.number}|{fl.seed}|region|{place}")
    coastal = rng.random() < 0.5
    zones = _deal_zones8(rng, fl.wedges, fk)
    _zone_creatures8(rng, zones, fk["creatures"])
    reg = Region8(arch, place, rng.choice(STRUCTURES), coastal, fl.wedges, zones)
    reg.safe_rooms = _safe_rooms8(fl, reg)
    _totem_traits8(fl, reg)
    return reg


def _pick8(fl, options, want, what: str) -> str:
    """A pick among the regions offered: its number as offered, or its name. A
    place that wasn't offered will do, the DM's call, if it isn't where the
    squad started."""
    text = str(want).strip()
    if text.isdigit():
        if not 1 <= int(text) <= len(options):
            raise MapgenError(f"{what} offers {len(options)} regions on this seed "
                              f"({'; '.join(options)}): pick 1 to {len(options)}, or name one")
        return options[int(text) - 1]
    place = find_place8(text)
    if place is None:
        raise MapgenError(f"{what}: no Floor 8 place is called {text!r}. Offered: {'; '.join(options)}")
    if place == fl.place:
        raise MapgenError(f"{what} is somewhere other than where the squad started ({fl.place})")
    return place


def add_phase2(fl, pick=None) -> None:
    """Deal where Floor 8's Phase 2 is: the regions the squad is offered, each
    of another folklore than its own, and the one it picks -- the first, unless
    told. The deckmasters, the vending machine and the key go to that region's
    zones, out of the squad's own.

    Dealt on a stream of its own after the floor, so nothing else on the floor
    moved; a floor file from before Phase 2 had a region gets what a fresh
    build of its seed would."""
    if not getattr(fl, "zones", None) or not hasattr(fl, "deckmasters"):
        return
    if getattr(fl, "phase2", None) is None:
        rng = random.Random(f"floor{fl.number}|{fl.seed}|phase2")
        others = [a for a in FOLKLORE if a != fl.archetype]
        n = min(FLOOR8_CFG["phase2_choices"], len(others))
        options = [rng.choice(FOLKLORE[a]["places"]) for a in rng.sample(others, n)]
        fl.phase2 = Assault(options, options[0])
    if pick not in (None, ""):
        fl.phase2.choice = _pick8(fl, fl.phase2.options, pick, "Phase 2")
    settle_floor8(fl)


def add_no_key(fl, pick=None) -> None:
    """Deal Floor 8's Phase 3 for a squad without a key: the two or three
    regions it is offered, none of them its own or one Phase 2 offered, and the
    one it picks -- the first, unless told -- with the key-holders racing home
    there. Dealt on a stream of its own, after Phase 2."""
    if not getattr(fl, "zones", None) or getattr(fl, "phase2", None) is None:
        return
    if getattr(fl, "no_key", None) is None:
        rng = random.Random(f"floor{fl.number}|{fl.seed}|nokey")
        taken = {fl.place, *fl.phase2.options}
        free = [p for p in f8_places() if p not in taken]
        options = rng.sample(free, min(rng.randint(*FLOOR8_CFG["phase3_choices"]), len(free)))
        fl.no_key = NoKey(options, options[0])
    if pick not in (None, ""):
        fl.no_key.choice = _pick8(fl, fl.no_key.options, pick, "Phase 3")
    settle_floor8(fl)


@_at_crew_level
def settle_floor8(fl) -> None:
    """Deal again whatever a changed pick has left behind: Phase 2's region if
    it isn't the one picked, and the same for the region a squad without a key
    goes to. A pick may be a number as offered or a name; it is left as the
    place's name. A pick that names no place, typed over one that did, is put
    back as it was."""
    if not isinstance(fl, Floor8):
        return

    def pick(part, what):
        try:
            return _pick8(fl, part.options, part.choice, what)
        except MapgenError:
            if part.region is None:
                raise
            return part.region.place

    ph, nk = getattr(fl, "phase2", None), getattr(fl, "no_key", None)
    if ph is not None:
        ph.choice = pick(ph, "Phase 2")
        if ph.region is None or ph.region.place != ph.choice:
            ph.region = region8(fl, ph.choice)
            _seed_phase2(fl)
    if nk is not None:
        nk.choice = pick(nk, "Phase 3")
        if nk.region is None or nk.region.place != nk.choice:
            nk.region = region8(fl, nk.choice)
            _seed_no_key(fl)


def _seed_phase2(fl) -> None:
    """Put the deckmasters in Phase 2's region, rising outward by threes, with
    the vending machine and the key in its middle ring; the squad's own region
    has none of them."""
    reg = fl.phase2.region
    rng = random.Random(f"floor{fl.number}|{fl.seed}|phase2|{reg.place}")
    for z in fl.zones:
        z.deckmasters, z.vending, z.key, z.key_km = [], False, False, None
    for d in fl.deckmasters:
        ring = 1 if d.number <= 3 else (2 if d.number <= 6 else 3)
        z = rng.choice([zz for zz in reg.zones if zz.ring == ring])
        z.deckmasters.append(d.number)
        d.zone = z.label
    middle = [z for z in reg.zones if z.ring == 2]
    vend = rng.choice([z for z in middle if not z.deckmasters] or middle)
    vend.vending = True
    keyz = rng.choice([z for z in middle if z is not vend])
    keyz.key = True
    keyz.key_km = rng.randint(*FLOOR8_CFG["key_km"])


def _seed_no_key(fl) -> None:
    """Fill the region a squad without a key is sent to: how many squads are
    there and how many have a key, the key-holders written up, the one whose
    door the squad is placed at, and the squads placed there with it."""
    c, nk = FLOOR8_CFG, fl.no_key
    reg = nk.region
    rng = random.Random(f"floor{fl.number}|{fl.seed}|nokey|{reg.place}")
    nk.squads = rng.randint(*c["squads_in_region"])
    share = rng.uniform(*c["key_share"])
    nk.key_holders = min(max(1, nk.squads - 1), max(1, round(nk.squads * share)))
    per_door = max(0, nk.squads - nk.key_holders) / nk.key_holders
    tiers = FOLKLORE[reg.archetype]["creatures"]
    decks = {r: Deck(rng, tiers[r]) for r in DOOR_RARITIES if tiers.get(r)}
    kinds = [r for r in DOOR_RARITIES if r in decks]

    def weights(of):
        return [of[DOOR_RARITIES.index(r)] for r in kinds]

    rh = getattr(fl, "race_home", None)
    taken = {r.name for r in fl.rivals} | {b.name for b in (rh.at_your_door if rh else [])}
    names = Deck(rng, [n for n in SQUAD_NAMES + BLOCKER_SQUADS if n not in taken])
    plans = Deck(rng, HOLDER_PLANS)
    nk.holders = []
    for _ in range(SIZE8_CFG.get(fl.size, SIZE8_CFG["medium"])["holders"]):
        lo = rng.randint(*c["holder_levels"])
        at_door = max(1, int(per_door) + (rng.random() < per_door - int(per_door)))
        nk.holders.append(KeyHolder(
            names.draw(), rng.choice(SQUAD_LOGOS + BLOCKER_LOGOS), rng.randint(2, 5),
            (lo, lo + rng.randint(2, 6)), _six_totems(rng, decks, kinds, weights(HOLDER_WEIGHTS)),
            rng.choice(("near", "far")), rng.randrange(360),
            int(round(c["radius_km"] * math.sqrt(rng.random()))), at_door, plans.draw()))
    mine = rng.choice(nk.holders)
    nk.door = mine.name
    nk.with_you = []
    for _ in range(min(3, mine.blockers - 1)):
        lo = rng.randint(*c["door_levels"])
        nk.with_you.append(BlockerSquad(names.draw(), rng.choice(BLOCKER_LOGOS), rng.randint(2, 5),
                                        (lo, lo + rng.randint(2, 6)),
                                        _six_totems(rng, decks, kinds, weights(DOOR_WEIGHTS)), ""))


def floor8_phases(fl) -> Dict[int, Optional[Tuple[int, int]]]:
    """The days each phase runs, first to last: Phase 3 the countdown's last
    few, Phase 1 the first fourteen, Phase 2 the days between. A countdown set
    shorter than that squeezes Phase 1, then Phase 2."""
    days = max(1, fl.days)
    rh = getattr(fl, "race_home", None)
    p3 = max(1, days - max(1, rh.days if rh else FLOOR8_CFG["phase3_days"]) + 1)
    p1 = max(0, min(FLOOR8_CFG["phase1_days"], p3 - 2))
    return {1: (1, p1) if p1 >= 1 else None,
            2: (p1 + 1, p3 - 1) if p3 - 1 >= p1 + 1 else None,
            3: (p3, days)}


def _day_span(span: Tuple[int, int]) -> str:
    a, b = span
    return f"day {a}" if a == b else f"days {a}–{b}"


def floor8_phase_text(fl) -> str:
    """ "Phase 1 runs days 1–14, Phase 2 days 15–17 and Phase 3 days 18–21." """
    ph = floor8_phases(fl)
    spans = [(n, _day_span(ph[n])) for n in (1, 2, 3) if ph[n]]
    return and_list(f"Phase {n} {'runs ' if i == 0 else ''}{span}"
                    for i, (n, span) in enumerate(spans)) + "."


def _f8_point(bearing: float, km: float) -> Tuple[float, float]:
    """A point of the region, in km east and north of the starting structure."""
    a = math.radians(bearing)
    return km * math.sin(a), km * math.cos(a)


def f8_zone_at(fl, bearing: float, km: float) -> Optional[Zone8]:
    """The zone a point of the region is in, by its bearing (degrees clockwise
    from north) and how far out it is."""
    R = FLOOR8_CFG["radius_km"]
    ring = next((r for r in (1, 2, 3) if km <= R * RING_SHARE8[r]), 3)
    wedge = int((bearing % 360) // (360 / fl.wedges)) % fl.wedges
    return next((z for z in fl.zones if z.ring == ring and z.wedge == wedge), None)


def f8_zone_middle(fl, z: Zone8) -> Tuple[float, float]:
    """(bearing, km) of the middle of a zone, where the map writes its name:
    halfway across its ring, or for the inner ring a little past halfway out."""
    R = FLOOR8_CFG["radius_km"]
    outer = R * RING_SHARE8[z.ring]
    inner = R * RING_SHARE8[z.ring - 1] if z.ring > 1 else 0
    return (z.wedge + 0.5) * 360 / fl.wedges, (inner + outer) / 2 if z.ring > 1 else outer * 0.62


def _drop_km(rh: RaceHome) -> int:
    return min(max(rh.drop_km, 0), FLOOR8_CFG["radius_km"])


def way_home8(reg, bearing: float, km: float, stairwell: str = "near") -> Tuple[Optional[Zone8], int, List[str]]:
    """From a drop in a region (the floor's own, or another) to one of its
    stairwells: the zone the drop is in, how far the stairwell is in a straight
    line, in km, and the zones the line runs through, drop first."""
    km = min(max(km, 0), FLOOR8_CFG["radius_km"])
    home = next(z for z in reg.zones if z.stairwell == stairwell)
    x0, y0 = _f8_point(bearing, km)
    x1, y1 = _f8_point(*f8_zone_middle(reg, home))
    route, steps = [], 200
    for i in range(steps + 1):
        x, y = x0 + (x1 - x0) * i / steps, y0 + (y1 - y0) * i / steps
        z = f8_zone_at(reg, math.degrees(math.atan2(x, y)) % 360, math.hypot(x, y))
        if z is not None and (not route or route[-1] != z.label):
            route.append(z.label)
    return f8_zone_at(reg, bearing, km), max(1, round(math.hypot(x1 - x0, y1 - y0))), route


def race_home_way(fl) -> Tuple[Optional[Zone8], int, List[str]]:
    """Where Phase 3 drops the party, how far that is from their stairwell in a
    straight line, in km, and the zones the line runs through, drop first."""
    return way_home8(fl, fl.race_home.drop_bearing, fl.race_home.drop_km)


def _walk8(km: int) -> str:
    pace = FLOOR8_CFG["pace_kmh"]
    return (f"{km} km ({max(1, round(km / KM_PER_MILE))} mi) away in a straight line, about "
            f"{max(1, round(km / pace))} hours on foot at {pace} km/h")


def race_home_section(fl) -> List[str]:
    """Phase 3 in the write-up: when it runs, who has a key and who blocks,
    where the party lands and how far it is home, the rival squads, and who
    waits at the party's door."""
    rh = getattr(fl, "race_home", None)
    if rh is None:
        return []
    c = FLOOR8_CFG
    holders = max(1, rh.key_holders)
    blockers = max(0, fl.squads - holders)
    lo, hi = blockers // holders, -(-blockers // holders)
    near = next(z for z in fl.zones if z.stairwell == "near")
    drop, home, route = race_home_way(fl)
    o = ["## Phase 3 — The Race Home", ""]
    o.append(f"{_day_span(floor8_phases(fl)[3]).capitalize()}, from midnight on December 26th "
             f"until the floor collapses.")
    o.append("")
    o.append(f"- **Key-holders:** {holders} of the region's roughly {fl.squads} squads have their "
             f"key ({holders / max(1, fl.squads):.0%}). Each is dropped at a random point in the "
             f"region and races home to the stairwell by its own starting area, which the key "
             f"opens for that squad only.")
    each = f"{lo} to a door" if lo == hi else f"{lo} or {hi} to a door"
    o.append(f"- **Blockers:** the other {blockers} squads, {each}. A blocker is a squad without "
             f"a key. At midnight it's placed at a key-holder's stairwell door, with its six "
             f"totems and whatever cards it has left. The stairwell opens to that squad's key "
             f"and nothing else, so a blocker's only way down is to take the key off it before "
             f"the floor collapses.")
    where = f"{drop.label} ({_wedge_dir(drop.wedge, fl.wedges)})" if drop else "the region"
    walk = _walk8(home)
    if drop is near:
        o.append(f"- **Your drop:** {where}, {_drop_km(rh)} km out from the starting structure: "
                 f"the zone your stairwell is in, {walk}.")
    else:
        o.append(f"- **Your drop:** {where}, {_drop_km(rh)} km out from the starting structure. "
                 f"Your stairwell in {near.label} is {walk}, through {and_list(route)}.")
    keyed = [r.name for r in fl.rivals if r.name in rh.rival_keys]
    door = [b.name for b in rh.at_your_door if b.rival]
    others = [r.name for r in fl.rivals if r.name not in keyed and r.name not in door]
    said = []
    if keyed:
        said.append(and_list(keyed) + (" has its key and is racing home too." if len(keyed) == 1
                                        else " have their keys and are racing home too."))
    if door:
        said.append(and_list(door) + (" is at your door." if len(door) == 1 else " are at your door."))
    if others:
        said.append(and_list(others) + (" is blocking another key-holder's door." if len(others) == 1
                                         else " are blocking other key-holders' doors."))
    if said:
        o.append("- **The rival squads:** " + " ".join(said))
    if getattr(fl, "no_key", None) is not None:
        o.append(f"- **No key?** Then you're blockers yourselves, in another region: see Phase 3 — "
                 f"Without a Key.")
    else:
        o.append("- **No key?** Then you're blockers yourselves: at midnight you're placed at "
                 "another key-holder's door.")
    o += ["", "### At your door", ""]
    n = len(rh.at_your_door)
    if not n:
        o.append("Nobody. Your door is clear.")
    else:
        o.append(f"{n} squad{'s wait' if n != 1 else ' waits'} at your stairwell door in {near.label}:")
        o.append("")
    for b in rh.at_your_door:
        a, z = b.levels
        level = f"Level {a}" if a == z else f"Level {a}–{z}"
        o.append(f"- **{b.name}** ({'rival squad; ' if b.rival else ''}logo: {b.logo}; {b.crawlers} "
                 f"crawler{'' if b.crawlers == 1 else 's'}, {level}). Totems: {', '.join(b.totems)}. "
                 f"{b.tactic}")
    o.append("")
    return o


def _squad_line8(s, extra: str = "") -> str:
    a, z = s.levels
    level = f"Level {a}" if a == z else f"Level {a}–{z}"
    return (f"- **{s.name}** (logo: {s.logo}; {s.crawlers} crawler{'' if s.crawlers == 1 else 's'}, "
            f"{level}). Totems: {', '.join(s.totems)}.{extra}")


def _zone_lines8(z: Zone8, wedges: int, city: str = "", safe=()) -> List[str]:
    """A zone in the write-up, with the safe rooms in it. Another region's zones
    carry its city's name in their headings, so no two headings of a floor are
    the same."""
    tags = []
    if z.stairwell: tags.append(f"{z.stairwell.upper()} STAIRWELL")
    if safe: tags.append("SAFE ROOM" + (f" x{len(safe)}" if len(safe) > 1 else ""))
    if z.deckmasters: tags.append("deckmaster " + ", ".join(f"#{d}" for d in z.deckmasters))
    if z.vending: tags.append("VENDING MACHINE")
    if z.key: tags.append(f"KEY ({z.key_km} km)")
    tagtxt = f" — {'; '.join(tags)}" if tags else ""
    o = [f"#### {city + ' ' if city else ''}{z.label} ({_wedge_dir(z.wedge, wedges)}) — {z.environment}{tagtxt}", ""]
    o.append(f"- **Creatures** (Level {z.level_range[0]}–{z.level_range[1]}):")
    for card in z.creatures:
        o.append(f"  - **{card.rarity}:** {card.name}. {_card_text8(card)}")
    if z.legendary:
        o.append(f"- **Legendary:** {z.legendary} (Level {z.legendary_level}). Flaggable at 5% like anything else, if you can get it there. Stats are in the Bestiary.")
        if getattr(z, "legendary_card", None) is not None:
            o.append(f"  - {_card_text8(z.legendary_card)}")
    if z.unique:
        o.append(f"- **Unique:** {z.unique} (Level {z.unique_level}). The region's own legend; "
                 f"there is only one of its card. Stats are in the Bestiary.")
        if getattr(z, "unique_card", None) is not None:
            o.append(f"  - {_card_text8(z.unique_card)}")
    for k, room, _ in safe:
        o.append(f"- **Safe room {k}:** {room.what}, {_safe_where8(room)}.")
    o.append(f"- **Ghost hazard:** {z.hazard}")
    o.append("")
    return o


def _city8(place: str) -> str:
    return place.split(",")[0].strip()


def _region_line8(reg) -> str:
    return (f"{reg.place} ({reg.archetype} folklore). Starting structure: {reg.structure}. Explore up to "
            f"{FLOOR8_CFG['radius_km']} km{'; coastal, so no more than 6 km offshore' if reg.coastal else ''}.")


def _places8(places) -> str:
    """ "Havana, Cuba; Kyoto, Japan; or Bergen, Norway": the names have commas of
    their own."""
    places = list(places)
    return "; ".join(places[:-1] + [("or " if len(places) > 1 else "") + places[-1]])


def _offered8(options, choice: str) -> str:
    return (f"{_places8(options)}. This write-up takes **{choice}**"
            + ("" if choice in options else ", which wasn't offered: the DM's call")
            + ". Pick another, by its number as offered or by name, and only that region is dealt again.")


def _region_zones8(reg) -> List[str]:
    o = [f"### Zones of {reg.place}", "",
         "Wedge 1 is north; wedges run clockwise. Rings run outward from the starting structure.", ""]
    for z in reg.zones:
        o += _zone_lines8(z, reg.wedges, _city8(reg.place), safe_rooms_in8(reg, z))
    return o


def phase2_section(fl) -> List[str]:
    """Phase 2 in the write-up: the regions offered and the one taken, that
    region and its zones, and the deckmasters in them."""
    ph = getattr(fl, "phase2", None)
    reg = ph.region if ph is not None else None
    zones = reg.zones if reg is not None else fl.zones
    vend = next(z for z in zones if z.vending)
    o = []
    if reg is not None:
        c = FLOOR8_CFG
        keyz = next(z for z in zones if z.key)
        span = floor8_phases(fl)[2]
        o += ["## Phase 2 — The Assault", ""]
        o.append((f"{_day_span(span).capitalize()}. " if span else "")
                 + f"Your squad leaves {fl.place} for another region, to fight its way to an exit key "
                   f"there. It takes its six placed totems; every other totem it caught is gone.")
        o.append("")
        o.append(f"- **Offered:** {_offered8(ph.options, ph.choice)}")
        o.append(f"- **The region:** {_region_line8(reg)}")
        near = next(z for z in zones if z.stairwell == "near")
        far = next(z for z in zones if z.stairwell == "far")
        o.append(f"- **Stairwells:** this region's two, in {near.label} and {far.label}, open to the keys "
                 f"of squads that started here. Yours is back in {fl.place}.")
        o.append(f"- **Landmarks:** token vending machine in {vend.label} ({vend.environment}); the key is "
                 f"marked in {keyz.label}, {keyz.key_km} km out, {c['key_hours']} hours to reach it once "
                 f"it appears.")
        o.append(f"- **Safe rooms:** {_safe_rooms_line8(reg)}")
        o.append("")
        o += _region_zones8(reg)
    o.append("## Phase 2 — Deckmasters")
    o.append("")
    o.append("| # | Level | Zone | Bodyguards | Deck | Token |")
    o.append("|---|-------|------|-----------|------|-------|")
    for d in fl.deckmasters:
        o.append(f"| {d.number} | {d.level} | {d.zone} | {d.bodyguards or '—'} | {d.quirk} | yes |")
    o.append(f"| KM | {fl.keymaster_level} | {vend.label} (vending machine) | 6 | "
             f"Opens when all nine tokens are fed in. Drops the key and a Champion Pack. | — |")
    o.append("")
    return o


def no_key_section(fl) -> List[str]:
    """Phase 3 for a squad without a key: the regions offered and the one
    taken, the key-holders racing home in it, whose door the squad is placed
    at and who with, and the region's zones."""
    nk = getattr(fl, "no_key", None)
    reg = nk.region if nk is not None else None
    if reg is None:
        return []
    o = ["## Phase 3 — Without a Key", ""]
    o.append(f"No key by midnight on December 26th, and your squad is offered {len(nk.options)} regions "
             f"where key-holders are racing home. It's placed at a key-holder's stairwell door in the "
             f"one it picks.")
    o.append("")
    o.append(f"- **Offered:** {_offered8(nk.options, nk.choice)}")
    o.append(f"- **The region:** {_region_line8(reg)}")
    holders = max(1, nk.key_holders)
    blockers = max(0, nk.squads - holders)
    lo, hi = blockers // holders, -(-blockers // holders)
    each = f"{lo} to a door" if lo == hi else f"{lo} or {hi} to a door"
    o.append(f"- **Squads there:** roughly {nk.squads} started in this region, and {holders} have their "
             f"key ({holders / max(1, nk.squads):.0%}). Squads without one come in from all over, "
             f"about {each}. {len(nk.holders)} key-holders are written up below.")
    mine = next((h for h in nk.holders if h.name == nk.door), None)
    if mine is not None:
        door = next(z for z in reg.zones if z.stairwell == mine.stairwell)
        others = max(0, mine.blockers - 1)
        o.append(f"- **Your door:** {possessive(mine.name)}, the {mine.stairwell} stairwell in {door.label} "
                 f"({_wedge_dir(door.wedge, reg.wedges)}, {door.environment}). "
                 + (f"{others} other squad{'s are' if others != 1 else ' is'} placed there with you."
                    if others else "Yours is the only squad placed there."))
    o.append(f"- **Safe rooms:** {_safe_rooms_line8(reg)}")
    o.append("- **Taking a key:** a stairwell opens to its squad's key and nothing else. Take the key off "
             "that squad, alive or dead, before it's through the door, and the stairwell opens for "
             "whoever holds it. One key takes one squad down: every other squad at the door wants "
             "the same key you do.")
    o += ["", "### Key-holders", ""]
    for k, h in enumerate(nk.holders, start=1):
        drop, home, route = way_home8(reg, h.drop_bearing, h.drop_km, h.stairwell)
        door = next(z for z in reg.zones if z.stairwell == h.stairwell)
        where = f"{drop.label} ({_wedge_dir(drop.wedge, reg.wedges)})" if drop else "the region"
        km = min(max(h.drop_km, 0), FLOOR8_CFG["radius_km"])
        if drop is door:
            way = f"the zone its {h.stairwell} stairwell is in, {_walk8(home)}"
        else:
            way = (f"its {h.stairwell} stairwell in {door.label} is {_walk8(home)}, through "
                   f"{and_list(route)}")
        at = (f"{h.blockers} squad{'s' if h.blockers != 1 else ''} at its door"
              + (", yours among them" if h.name == nk.door else ""))
        o.append(_squad_line8(h, f" Dropped in {where}, {km} km out from the starting structure; {way}. "
                                 f"{at}. {h.plan}").replace("- **", f"- **{k}. ", 1))
    o += ["", "### With you at the door", ""]
    if not nk.with_you:
        o.append("Nobody. Yours is the only squad there.")
    else:
        more = (mine.blockers - 1 - len(nk.with_you)) if mine is not None else 0
        o.append(f"Placed at {possessive(nk.door)} door with you, and after the same key"
                 + (f" ({more} more besides these)" if more > 0 else "") + ":")
        o.append("")
        for b in nk.with_you:
            o.append(_squad_line8(b))
    o.append("")
    o += _region_zones8(reg)
    return o


def render8(fl: Floor8) -> str:
    c = FLOOR8_CFG
    ph, nk = getattr(fl, "phase2", None), getattr(fl, "no_key", None)
    o = [f"# Floor 8 — {fl.place} ({fl.size})", "", "## Summary", ""]
    o.append(f"- **Countdown:** {fl.days} days. {floor8_phase_text(fl)}")
    o.append(f"- **Region:** {fl.place} ({fl.archetype} folklore). Starting structure: {fl.structure}. "
             f"Explore up to {c['radius_km']} km{'; coastal, so no more than 6 km offshore' if fl.coastal else ''}.")
    o.append(f"- **Squads in the region:** roughly {fl.squads}. {len(fl.rivals)} rival squads detailed below.")
    o.append(f"- **Map:** 3 rings x {fl.wedges} wedges. Ring 1 mobs L{c['ring_bands'][1][0]}–{c['ring_bands'][1][1]}, "
             f"ring 2 L{c['ring_bands'][2][0]}–{c['ring_bands'][2][1]}, ring 3 L{c['ring_bands'][3][0]}–{c['ring_bands'][3][1]}.")
    near = next(z for z in fl.zones if z.stairwell == "near")
    far = next(z for z in fl.zones if z.stairwell == "far")
    o.append(f"- **Stairwells:** near — {near.label} ({_wedge_dir(near.wedge, fl.wedges)}, {near.environment}); "
             f"far — {far.label} ({_wedge_dir(far.wedge, fl.wedges)}, {far.environment}). Your key opens the near one only.")
    o.append(f"- **Safe rooms:** {_safe_rooms_line8(fl)}")
    p2 = ph.region.zones if ph is not None and ph.region is not None else fl.zones
    vend = next(z for z in p2 if z.vending)
    keyz = next(z for z in p2 if z.key)
    if ph is not None and ph.region is not None:
        o.append(f"- **Phase 2 region:** {ph.choice} ({ph.region.archetype} folklore), a map of its "
                 f"own. Offered: {_places8(ph.options)}.")
    o.append(f"- **Phase 2 landmarks:** token vending machine in {vend.label} ({vend.environment}); "
             f"the key is marked in {keyz.label}, {keyz.key_km} km out, {c['key_hours']} hours to reach it once it appears.")
    if nk is not None and nk.region is not None:
        o.append(f"- **Phase 3:** with your key, back to {fl.place} and the race home, on the first map. "
                 f"Without one, to {nk.choice} ({nk.region.archetype} folklore) to take a key, on a "
                 f"third map. Offered: {_places8(nk.options)}.")
    o.append(f"- **Seed:** {fl.seed}")
    o.append("")
    o.append("## Floor Rules")
    o.append("")
    for r in F8_RULES:
        r = (r.replace("{dm_lo}", str(FLOOR8_CFG["deckmaster_levels"][0]))
             .replace("{dm_hi}", str(FLOOR8_CFG["deckmaster_levels"][-1])))
        o.append(f"- {r}")
    o.append("")
    o.extend(totem_synergy_section(fl))
    o.append("## Phase 1 — Zones")
    o.append("")
    o.append("Wedge 1 is north; wedges run clockwise. Rings run outward from the starting structure.")
    o.append("")
    for ring in (1, 2, 3):
        o.append(f"### Ring {ring}")
        o.append("")
        for z in [zz for zz in fl.zones if zz.ring == ring]:
            o += _zone_lines8(z, fl.wedges, safe=safe_rooms_in8(fl, z))
    o.extend(phase2_section(fl))
    o.extend(race_home_section(fl))
    o.extend(no_key_section(fl))
    o.append("## Rival Squads")
    o.append("")
    for r in fl.rivals:
        o.append(f"- **{r.name}** (logo: {r.logo}; {r.size} crawlers). Known totems: {', '.join(r.totems)}. {r.behavior}")
    o.append("")
    o.append("## Card Loot (found in the region)")
    o.append("")
    for name, kind, effect in fl.loot_cards:
        o.append(f"- **{name}** [{kind}] — {effect}")
    o.extend(crawler_section(fl))
    return "\n".join(o)


def _wedge_chars(cx, cy, r0, r1, a0, a1, x, y, size=9) -> int:
    """How many characters of a centred label at (x, y) fit inside a ring's wedge:
    the width of the wedge along that line, measured out from x both ways, at
    about half the font size a character. A lower line in a diagonal wedge
    has less room than the one above it."""
    import math

    def inside(px):
        r = math.hypot(px - cx, y - cy)
        turn = (math.atan2(y - cy, px - cx) - a0) % (2 * math.pi)
        return r0 <= r <= r1 and turn <= a1 - a0

    reach = []
    for way in (-1, 1):
        d = 0
        while d < 300 and inside(x + way * (d + 1)):
            d += 1
        reach.append(d)
    return max(6, int((2 * min(reach) - 4) / (size * 0.5)))


def render8_svg(fl: Floor8, phase: int = 1) -> str:
    """A Floor 8 region's map: the squad's own (Phase 1, and the race home),
    the one Phase 2 is fought in, or the one a squad without a key is sent to
    for Phase 3."""
    import math
    ph, nk = getattr(fl, "phase2", None), getattr(fl, "no_key", None)
    reg = fl if phase == 1 else (ph.region if phase == 2 else nk.region)
    base = () if phase == 1 else (("phase2", "region") if phase == 2 else ("no_key", "region"))
    W, H = 1000, 1060
    cx, cy, R = 500, 500, 400
    rings = {1: R * RING_SHARE8[1], 2: R * RING_SHARE8[2], 3: R}
    title = {1: f"Floor 8 — {reg.place}", 2: f"Floor 8, Phase 2 — {reg.place}",
             3: f"Floor 8, Phase 3 without a key — {reg.place}"}[phase]
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" font-family="Helvetica, Arial, sans-serif">',
         f'<rect width="{W}" height="{H}" fill="#f6f2ea"/>',
         _text(30, 36, title, size=22, weight="bold"),
         _text(30, 58, f"{fl.days} days  •  {reg.archetype} folklore  •  start: {reg.structure}  •  seed {fl.seed}", size=12, fill="#555")]
    ring_fill = {1: "#e9e2d0", 2: "#d9cfb8", 3: "#c8b99c"}
    n = reg.wedges
    shapes = []
    for zi, z in enumerate(reg.zones):
        r0 = 0 if z.ring == 1 else rings[z.ring - 1]
        r1 = rings[z.ring]
        a0 = math.radians(-90 + z.wedge * 360 / n)
        a1 = math.radians(-90 + (z.wedge + 1) * 360 / n)
        big = 1 if (a1 - a0) > math.pi else 0
        p = (f'M {cx + r0*math.cos(a0):.1f},{cy + r0*math.sin(a0):.1f} '
             f'L {cx + r1*math.cos(a0):.1f},{cy + r1*math.sin(a0):.1f} '
             f'A {r1},{r1} 0 {big} 1 {cx + r1*math.cos(a1):.1f},{cy + r1*math.sin(a1):.1f} '
             f'L {cx + r0*math.cos(a1):.1f},{cy + r0*math.sin(a1):.1f} '
             f'A {r0},{r0} 0 {big} 0 {cx + r0*math.cos(a0):.1f},{cy + r0*math.sin(a0):.1f} Z')
        o.append(f'<path d="{p}" fill="{ring_fill[z.ring]}" stroke="#444" stroke-width="1.5"/>')
        # The inner ring stops short of the start in the middle.
        _hit(base + ("zones", zi), "sector", cx, cy, r0 or 23, r1, math.degrees(a0), math.degrees(a1))
        shapes.append((z, r0, r1, a0, a1))
    for rr in rings.values():
        o.append(f'<circle cx="{cx}" cy="{cy}" r="{rr}" fill="none" stroke="#222" stroke-width="2"/>')
    o.append(f'<rect x="{cx-16}" y="{cy-16}" width="32" height="32" fill="#222"/>')
    scale = R / FLOOR8_CFG["radius_km"]

    def spot(bearing, km):
        x, y = _f8_point(bearing, km)
        return _px(cx + x * scale), _px(cy - y * scale)

    def stair(which):
        return spot(*f8_zone_middle(reg, next(z for z in reg.zones if z.stairwell == which)))

    # Phase 3's drops, each with its straight line home under the labels: the
    # party's on its own map, the key-holders' on the map of the region a squad
    # without a key goes to.
    rh = getattr(fl, "race_home", None) if phase == 1 else None
    drops = []
    if rh is not None:
        drops.append((spot(rh.drop_bearing, _drop_km(rh)), stair("near"), "#b0281e"))
    if phase == 3:
        for h in nk.holders:
            mine = h.name == nk.door
            drops.append((spot(h.drop_bearing, min(max(h.drop_km, 0), FLOOR8_CFG["radius_km"])),
                          stair(h.stairwell), "#b0281e" if mine else "#1f4a7a"))
    for (dx, dy), (sx, sy), ink in drops:
        o.append(f'<line x1="{dx}" y1="{dy}" x2="{sx}" y2="{sy}" stroke="{ink}" '
                 f'stroke-width="2" stroke-dasharray="6 4"/>')
    # The labels go on once every zone is filled, so a line that runs past its
    # wedge's edge isn't painted over by the zone next door.
    for z, r0, r1, a0, a1 in shapes:
        mid = (a0 + a1) / 2
        rm = (r0 + r1) / 2 if z.ring > 1 else r1 * 0.62
        tx, ty = _px(cx + rm * math.cos(mid)), _px(cy + rm * math.sin(mid))
        o.append(_text(tx, ty - 8, z.label, size=11, weight="bold", anchor="middle"))
        top = z.creatures[-1].name if z.creatures else ""
        o.append(_text(tx, ty + 5, _fit(creature_name(top), 22), size=10, anchor="middle"))
        o.append(_text(tx, ty + 17, f"L{z.level_range[0]}–{z.level_range[1]}", size=9, anchor="middle", fill="#444"))
        yy = ty + 29
        if len(z.creatures) > 1:
            room = min(22, _wedge_chars(cx, cy, r0, r1, a0, a1, tx, yy - 3) - 2)
            o.append(_text(tx, yy, "+ " + _fit(creature_name(z.creatures[0].name), room), size=9, anchor="middle", fill="#2f5a1f")); yy += 12
        if z.legendary:
            o.append(_text(tx, yy, "LEGEND: " + _fit(z.legendary, 20), size=9, weight="bold", anchor="middle", fill="#7a1f1f")); yy += 12
        if z.unique:
            o.append(_text(tx, yy, "UNIQUE: " + _fit(creature_name(z.unique), 20), size=9, weight="bold", anchor="middle", fill="#5a1f7a")); yy += 12
        if z.deckmasters:
            o.append(_text(tx, yy, "DM " + ",".join(f"#{d}" for d in z.deckmasters), size=9, weight="bold", anchor="middle", fill="#1f4a7a"))
            dm = next((k for k, d in enumerate(fl.deckmasters) if d.number == z.deckmasters[0]), None)
            if dm is not None:
                _hit(("deckmasters", dm), "rect", tx - 36, yy - 10, 72, 13)
            yy += 12
        if z.vending:
            o.append(_text(tx, yy, "VENDING", size=9, weight="bold", anchor="middle", fill="#1f4a7a")); yy += 12
        if z.key:
            o.append(_text(tx, yy, f"KEY {z.key_km} km", size=9, weight="bold", anchor="middle", fill="#8a5a1a")); yy += 12
        if z.stairwell:
            o.append(_text(tx, yy, f"{z.stairwell.upper()} STAIRWELL", size=9, weight="bold", anchor="middle", fill="#111"))
            o.append(_stair_icon(tx - 7, yy + 4))
    o.append(_text(cx, cy + 34, "START", size=10, weight="bold", anchor="middle"))
    # Safe rooms, each a numbered square where it is.
    for k, room, _ in safe_rooms_in8(reg):
        sx, sy = spot(room.bearing, _safe_km8(room))
        o.append(f'<rect x="{_px(sx - 8)}" y="{_px(sy - 8)}" width="16" height="16" rx="2" '
                 f'fill="#3a6ea5" stroke="#fff" stroke-width="2"/>')
        o.append(_text(sx, sy + 4, str(k), size=11, weight="bold", anchor="middle", fill="#fff"))
        _hit(base + ("safe_rooms", k - 1), "rect", sx - 10, sy - 10, 20, 20)
    if getattr(reg, "safe_rooms", None):
        o.append(f'<rect x="{W - 122}" y="46" width="14" height="14" rx="2" fill="#3a6ea5" '
                 f'stroke="#fff" stroke-width="2"/>')
        o.append(_text(W - 102, 58, "safe room", size=12, fill="#555"))
    if rh is not None:
        (dx, dy), _, ink = drops[0]
        o.append(f'<circle cx="{dx}" cy="{dy}" r="7" fill="{ink}" stroke="#fff" stroke-width="2"/>')
        o.append(_text(dx, dy - 11, "DROP", size=10, weight="bold", anchor="middle", fill=ink))
        _hit(("race_home",), "rect", dx - 18, dy - 24, 36, 33)
    if phase == 3:
        for k, (h, ((dx, dy), _, ink)) in enumerate(zip(nk.holders, drops)):
            o.append(f'<circle cx="{dx}" cy="{dy}" r="9" fill="{ink}" stroke="#fff" stroke-width="2"/>')
            o.append(_text(dx, dy + 4, str(k + 1), size=11, weight="bold", anchor="middle", fill="#fff"))
            name = _fit(h.name, 18)
            wide = len(name) * 6 + 6          # a plate under the name, over the zone's own lines
            o.append(f'<rect x="{_px(dx - wide / 2)}" y="{_px(dy - 23)}" width="{wide}" height="13" '
                     f'rx="3" fill="#f6f2ea" opacity="0.9"/>')
            o.append(_text(dx, dy - 13, name, size=10, weight="bold", anchor="middle", fill=ink))
            _hit(("no_key", "holders", k), "rect", dx - 45, dy - 24, 90, 35)
    ly = cy + R + 40
    bands = FLOOR8_CFG["ring_bands"]
    o.append(_text(30, ly, f"Rings: 1 = L{bands[1][0]}–{bands[1][1]}, "
                            f"2 = L{bands[2][0]}–{bands[2][1]}, "
                            f"3 = L{bands[3][0]}–{bands[3][1]}   •   LEGEND = legendary creature   •   UNIQUE = the region's local legend"
                            + ("   •   DM = deckmaster" if phase == 2 else ""), size=11))
    last = {1: "Your key opens the near stairwell only.",
            2: f"These stairwells aren't yours: your key opens the one in {fl.place}.",
            3: "A stairwell opens to its squad's key only."}[phase]
    o.append(_text(30, ly + 20, "Each zone shows its rarer creature, then + its commoner one. Wedge 1 is north, clockwise. "
                                f"Radius is roughly 99 km. {last}", size=11, fill="#555"))
    if rh is not None:
        _, home, _ = race_home_way(fl)
        n = len(rh.at_your_door)
        o.append(_text(30, ly + 40, f"Phase 3: DROP is where you land; the dashed line runs {home} km to "
                                    f"your stairwell, where {n} squad{'s wait' if n != 1 else ' waits'} "
                                    f"to block it.", size=11, fill="#b0281e"))
        _hit(("race_home",), "rect", 30, ly + 27, W - 60, 17)
    if phase == 3:
        mine = next((k for k, h in enumerate(nk.holders) if h.name == nk.door), None)
        said = "A number is where a key-holder is dropped; its dashed line runs to its stairwell."
        if mine is not None:
            h = nk.holders[mine]
            said += (f" You're placed at {possessive(h.name)} door ({mine + 1}, in red), the "
                     f"{h.stairwell} stairwell, with {max(0, h.blockers - 1)} other "
                     f"squad{'s' if h.blockers - 1 != 1 else ''}.")
        o.append(_text(30, ly + 40, said, size=11, fill="#b0281e"))
        _hit(("no_key",), "rect", 30, ly + 27, W - 60, 17)
    o.append("</svg>")
    return "\n".join(o)


# ===========================================================================
# FLOOR 9 — FACTION WARS
# Fixed pie of nine attacking slices around Larracos. The generator fills in
# warlords, politics, a projected outcome (DM), events, offers, and stances.
# ===========================================================================

FLOOR9_CFG = {
    "days": 30,
    "ceasefire_h": 60,
    "rampup_h": 180,
    "stairwells_total": 293,
    "forest_band": (60, 85),      # mob levels in the outer forest
}

SIZE9_CFG = {"small": {"events": 1, "mobs": 3, "stairs": 4}, "medium": {"events": 2, "mobs": 5, "stairs": 8}, "large": {"events": 3, "mobs": 8, "stairs": 12}}

F9_RULES = [
    "Nine attacking teams around Larracos like slices of a pie; the NPC defenders hold the city. Capture the castle at the center.",
    "Ceasefire: 60 hours from floor open. Ramp-Up: the next 180 hours. Then Open Hostilities. The Peeling of Larracos begins when four attackers remain; the city stays sealed until then.",
    "A team is eliminated when its warlord(s) die or its primary throne room is held for six hours. Its soldiers may join the victor or be slaughtered.",
    "Crawlers not sworn onto a team are subject to Conscription. Recruits are sworn in by an officer; officers are made by touch. Truces are formal declarations.",
    "Warlords can't use the crawler marketplace; they outfit armies in Larracos before it seals.",
    "293 stairwell chambers are seeded across the floor. They open when the war is won or 30 hours before collapse, whichever is first.",
    "A televised Warlord Council convenes a couple of days in.",
]


@dataclass
class Team:
    name: str
    sponsor: str
    color: str
    doctrine: str
    army: str
    reputation: List[str]
    warlord: str
    fortress: str
    slot: int
    wrinkle: str
    kings_point: bool = False
    is_party_team: bool = False
    wildcard: bool = False


@dataclass
class Offer:
    team: str
    terms: str
    hook: str


@dataclass
class Floor9:
    size: str
    days: int
    teams: List[Team]
    winner: str
    runner_up: str
    elimination: List[str]
    blocs: List[Tuple[str, List[str]]]
    events: dict
    forest_mobs: List[Tuple[str, Tuple[int, int]]]
    stairs: List[Tuple[int, str]]       # (slot, spot)
    offers: List[Offer]
    stances: dict
    criteria: List[str]
    warlord_mode: str
    seed: int
    number: int = 9
    other_crawlers: List[CrawlerTeam] = field(default_factory=list)
    crew_level: Optional[int] = None    # the crew's highest level it was built for, if one was given


class Generator9:
    FLOOR = 9

    def __init__(self, size, seed, days, warlords="canon", wildcard=False, winner=None, runner_up=None):
        self.rng = random.Random(f"floor{self.FLOOR}|{seed}")
        self.seed = seed
        self.size = size
        self.sc = SIZE9_CFG[size]
        self.cfg = FLOOR9_CFG
        self.days_override = days
        self.warlord_mode = warlords
        self.wildcard = wildcard
        self.winner_arg = winner
        self.runner_arg = runner_up

    def gen_warlord(self):
        if not hasattr(self, "_used_wl"):
            self._used_wl = set()
        for _ in range(100):
            nm = f"{self.rng.choice(WARLORD_FIRST)} {self.rng.choice(WARLORD_NAME)}"
            if nm.split()[-1] not in self._used_wl:
                break
        self._used_wl.add(nm.split()[-1])
        return nm

    def build(self) -> Floor9:
        base = [dict(t) for t in TEAMS]
        slots = list(range(1, 10))
        self.rng.shuffle(slots)
        forts = FORTRESS[:]
        self.rng.shuffle(forts)
        teams = []
        for t, slot, fort in zip(base, slots, forts):
            is_carl = t.get("carl", False)
            if is_carl and self.wildcard:
                name = f"The {self.rng.choice(WILDCARD_ADJ)} {self.rng.choice(WILDCARD_NOUN)}"
                teams.append(Team(name, self.rng.choice(WILDCARD_SPONSOR), t["color"], self.rng.choice(WILDCARD_DOCTRINE),
                                  "whatever the sponsor could ship in time", ["No history. No reputation. No allies yet."],
                                  self.gen_warlord(), fort, slot, "", is_party_team=True, wildcard=True))
                continue
            if self.warlord_mode == "canon" and t.get("canon_warlord"):
                wl = t["canon_warlord"]
            else:
                wl = self.gen_warlord() + ("" if not t.get("canon_note") or self.warlord_mode != "canon" else f" ({t['canon_note']})")
            teams.append(Team(t["name"], t["sponsor"], t["color"], t["doctrine"], t["army"], list(t["reputation"]),
                              wl, fort, slot, "", kings_point=(t["name"] == "Bone Clan"), is_party_team=is_carl))
        wrinkles = ["Sponsor is behind on payments; the mercenaries know.", "Warlord is a figurehead; the adjutant runs the war.",
                    "Brought a Sixth-Floor artifact and has told nobody.", "Half its army is conscripted crawlers, and they talk.",
                    "Has already bought two truces it intends to break.", "Its superweapon is real and its supply line is not.",
                    "Running a side bet on its own elimination date.", "The warlord's heir is on the field and wants the job.",
                    "Its adjutant is the previous season's runner-up warlord."]
        self.rng.shuffle(wrinkles)
        for t, w in zip(teams, wrinkles):
            t.wrinkle = w
        names = [t.name for t in teams]
        party_team = next(t.name for t in teams if t.is_party_team)

        # Outcome: winner and runner-up fixed; elimination order from reputation.
        winner = self.winner_arg if self.winner_arg in names else party_team
        pool = [n for n in names if n != winner]
        if self.runner_arg in pool:
            runner = self.runner_arg
        else:
            strong = [n for n in ("Bone Clan", "The Reavers", "Prism Kingdom") if n in pool]
            runner = self.rng.choice(strong or pool)
        rest = [n for n in pool if n != runner]
        weight = {"Blood Sultanate": 0, "The Madness": 1, "Operatic Collective": 2, "Lemig Sortion": 2, "The Dream": 3,
                  "Prism Kingdom": 4, "The Reavers": 5, "Bone Clan": 5}
        rest.sort(key=lambda n: (weight.get(n, 2) + self.rng.random() * 1.5))
        elimination = rest + [runner, winner]

        # Blocs: one big bloc against the winner, one counter-bloc.
        others = [n for n in names if n != winner]
        self.rng.shuffle(others)
        k = self.rng.randint(4, 6)
        blocs = [(f"The Bloc (against {winner})", others[:k]), ("The Understanding", others[k:k + 2] or others[:2])]

        # Events by phase.
        ev = {}
        for phase, keyname in (("Ceasefire (0–60 h)", "ceasefire"), ("Ramp-Up (60–240 h)", "rampup"),
                               ("Open Hostilities (day 10 on)", "hostilities"), ("The Peeling (four teams left)", "peeling")):
            lines = []
            picks = self.rng.sample(PHASE_EVENTS[keyname], self.sc["events"])
            for tmpl in picks:
                a, b = self.rng.sample(names, 2)
                if keyname == "hostilities" and "primary base falls" in tmpl:
                    a = elimination[0]
                if keyname == "peeling" and "castle falls" in tmpl:
                    a, b = winner, runner
                lines.append(tmpl.format(A=a, B=b))
            ev[phase] = lines

        lo, hi = self.cfg["forest_band"]
        mobs = []
        for m in self.rng.sample(FOREST_MOBS, self.sc["mobs"]):
            a = self.rng.randint(lo, hi - 6)
            mobs.append((m, (a, a + self.rng.randint(4, 8))))
        stairs = [(self.rng.randint(1, 9), sp) for sp in self.rng.sample(STAIR_SPOTS, self.sc["stairs"])]

        # Competing offers: winner, runner-up, and one more.
        offer_teams = [winner, runner, self.rng.choice([n for n in names if n not in (winner, runner)])]
        offers = [Offer(tn, self.rng.choice(OFFER_TERMS), self.rng.choice(OFFER_HOOKS)) for tn in offer_teams]

        stances = {
            f"Help {winner}": self.rng.sample(HELP_MISSIONS, 3),
            f"Hinder {winner} (for {runner})": self.rng.sample(HINDER_MISSIONS, 3),
            "Stay out of it": self.rng.sample(NEUTRAL_ADVICE, 3),
        }
        return Floor9(size=self.size, days=self.days_override or self.cfg["days"], teams=sorted(teams, key=lambda t: t.slot),
                      winner=winner, runner_up=runner, elimination=elimination, blocs=blocs, events=ev,
                      forest_mobs=mobs, stairs=stairs, offers=offers, stances=stances, criteria=list(OUTCOME_CRITERIA),
                      warlord_mode=self.warlord_mode, seed=self.seed)


def render9(fl: Floor9) -> str:
    c = FLOOR9_CFG
    o = [f"# Floor 9 — Faction Wars ({fl.size})", "", "## Summary", ""]
    o.append(f"- **Countdown:** {fl.days} days. Ceasefire ends at hour {c['ceasefire_h']}; Ramp-Up ends at hour {c['ceasefire_h'] + c['rampup_h']} (day 10).")
    o.append(f"- **Teams:** nine attackers in slots 1–9 clockwise from north; {RETRIBUTION['name']} defends Larracos. {RETRIBUTION['note']}")
    kp = next(t for t in fl.teams if t.kings_point)
    o.append(f"- **King's Point:** slot {kp.slot} ({kp.name}), previous winner.")
    party = next(t for t in fl.teams if t.is_party_team)
    o.append(f"- **Crawler-friendly team:** {party.name} (slot {party.slot}){' — wildcard, replacing the canon team' if party.wildcard else ''}.")
    o.append(f"- **Warlords:** {fl.warlord_mode}.")
    o.append(f"- **Forest band mobs:** L{c['forest_band'][0]}–{c['forest_band'][1]}; {len(fl.stairs)} of {c['stairwells_total']} stairwell chambers placed below.")
    o.append(f"- **Seed:** {fl.seed}")
    o.append("")
    o.append("## Floor Rules")
    o.append("")
    for r in F9_RULES:
        o.append(f"- {r}")
    o.append("")
    o.append("## Teams")
    o.append("")
    for t in fl.teams:
        kp_tag = " (King's Point)" if t.kings_point else ""
        o.append(f"### Slot {t.slot}. {t.name}{kp_tag}")
        o.append("")
        o.append(f"- **Sponsor:** {t.sponsor}")
        o.append(f"- **Warlord:** {t.warlord}")
        o.append(f"- **Base:** {t.fortress}")
        o.append(f"- **Doctrine:** {t.doctrine}")
        o.append(f"- **Army:** {t.army}")
        o.append(f"- **Reputation:** {' '.join(t.reputation)}")
        o.append(f"- **This season:** {t.wrinkle}")
        o.append("")
    o.append("## Blocs")
    o.append("")
    for name, members in fl.blocs:
        o.append(f"- **{name}:** {', '.join(members)}")
    o.append("")
    o.append("## Timeline & Events")
    o.append("")
    for phase, lines in fl.events.items():
        o.append(f"### {phase}")
        o.append("")
        for ln in lines:
            o.append(f"- {ln}")
        o.append("")
    o.append("## Forest Band")
    o.append("")
    for m, (a, b) in fl.forest_mobs:
        o.append(f"- **{m}**, Level {a}–{b}")
    o.append("")
    o.append("## Stairwell Chambers")
    o.append("")
    for slot, sp in sorted(fl.stairs):
        tn = next(t.name for t in fl.teams if t.slot == slot)
        o.append(f"- Slot {slot} ({tn}'s slice): {sp}")
    o.append("")
    o.append("## Recruitment Offers (for the party)")
    o.append("")
    for of in fl.offers:
        o.append(f"- **{of.team}:** {of.terms} *{of.hook}*")
    o.append("")
    o.append("## Three Paths")
    o.append("")
    for name, lines in fl.stances.items():
        o.append(f"### {name}")
        o.append("")
        for ln in lines:
            o.append(f"- {ln}")
        o.append("")
    o.append("## DM Material")
    o.append("")
    o.append(f"- **Projected winner:** {fl.winner}. **Runner-up:** {fl.runner_up}.")
    o.append(f"- **Projected elimination order:** {' → '.join(fl.elimination)}")
    o.append("- **How the party can change it:**")
    for cr in fl.criteria:
        o.append(f"  - {cr}")
    o.extend(crawler_section(fl))
    return "\n".join(o)


def render9_svg(fl: Floor9) -> str:
    import math
    W, H = 1000, 1120
    cx, cy, R = 500, 520, 420
    r_city, r_forest = R * 0.22, R * 0.82
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" font-family="Helvetica, Arial, sans-serif">',
         f'<rect width="{W}" height="{H}" fill="#f6f2ea"/>',
         _text(30, 36, "Floor 9 — Faction Wars", size=22, weight="bold"),
         _text(30, 58, f"{fl.days} days  •  nine attackers around Larracos  •  warlords: {fl.warlord_mode}  •  seed {fl.seed}", size=12, fill="#555")]
    n = 9
    for ti, t in enumerate(fl.teams):
        i = t.slot - 1
        a0 = math.radians(-90 + i * 360 / n); a1 = math.radians(-90 + (i + 1) * 360 / n)
        p = (f'M {cx + r_city*math.cos(a0):.1f},{cy + r_city*math.sin(a0):.1f} L {cx + R*math.cos(a0):.1f},{cy + R*math.sin(a0):.1f} '
             f'A {R},{R} 0 0 1 {cx + R*math.cos(a1):.1f},{cy + R*math.sin(a1):.1f} L {cx + r_city*math.cos(a1):.1f},{cy + r_city*math.sin(a1):.1f} '
             f'A {r_city},{r_city} 0 0 0 {cx + r_city*math.cos(a0):.1f},{cy + r_city*math.sin(a0):.1f} Z')
        o.append(f'<path d="{p}" fill="{t.color}" fill-opacity="0.55" stroke="#333" stroke-width="2"/>')
        _hit(("teams", ti), "sector", cx, cy, r_city, R, math.degrees(a0), math.degrees(a1))
        mid = (a0 + a1) / 2
        tx, ty = _px(cx + 0.62 * R * math.cos(mid)), _px(cy + 0.62 * R * math.sin(mid))
        o.append(_text(tx, ty - 10, f"{t.slot}. {t.name}", size=12, weight="bold", anchor="middle"))
        o.append(_text(tx, ty + 4, _fit(t.warlord.split(" (")[0], 26), size=10, anchor="middle", fill="#333"))
        o.append(_text(tx, ty + 17, _fit(t.fortress, 24), size=9, anchor="middle", fill="#444"))
        if t.kings_point:
            o.append(_text(tx, ty + 30, "KING'S POINT", size=9, weight="bold", anchor="middle", fill="#8a5a1a"))
        if t.is_party_team:
            o.append(_text(tx, ty + 43, "CRAWLER TEAM", size=9, weight="bold", anchor="middle", fill="#7a1f7a"))
        fx, fy = _px(cx + 0.40 * R * math.cos(mid)), _px(cy + 0.40 * R * math.sin(mid))
        o.append(f'<rect x="{fx-8}" y="{fy-8}" width="16" height="16" fill="#222"/>')
    # forest band ring
    o.append(f'<circle cx="{cx}" cy="{cy}" r="{r_forest}" fill="none" stroke="#2f5a2f" stroke-width="2" stroke-dasharray="6,4"/>')
    o.append(_text(cx, cy - r_forest - 6 + 0, "", size=1))
    # stair chambers in the forest band
    for si, (slot, sp) in enumerate(fl.stairs):
        i = slot - 1
        # crc32, not hash(): string hashing is salted per process, so hash() moved these
        # stair icons to new angles on every run of the same seed.
        ang = math.radians(-90 + (i + 0.2 + 0.6 * ((zlib.crc32(sp.encode("utf-8")) % 100) / 100)) * 360 / n)
        rr = r_forest + (R - r_forest) * 0.5
        sx, sy = _px(cx + rr * math.cos(ang)), _px(cy + rr * math.sin(ang))
        o.append(_stair_icon(sx - 7, sy - 7))
        _hit(("stairs", si), "rect", sx - 10, sy - 10, 20, 20)
    # Larracos
    for rr in (r_city, r_city * 0.7, r_city * 0.4):
        o.append(f'<circle cx="{cx}" cy="{cy}" r="{rr:.1f}" fill="#e8dcc0" stroke="#111" stroke-width="2"/>')
    o.append(f'<rect x="{cx-10}" y="{cy-10}" width="20" height="20" fill="#111"/>')
    o.append(_text(cx, cy + 4, "", size=1))
    o.append(_text(cx, cy - r_city - 8, "LARRACOS", size=10, weight="bold", anchor="middle"))
    o.append(f'<circle cx="{cx}" cy="{cy}" r="{R}" fill="none" stroke="#111" stroke-width="4"/>')
    ly = cy + R + 40
    o.append(f'<rect x="30" y="{ly-8}" width="16" height="16" fill="#222"/>'); o.append(_text(52, ly + 4, "Team base (throne room)", size=11))
    o.append(_stair_icon(220, ly - 8)); o.append(_text(242, ly + 4, "Stairwell chamber (forest band)", size=11))
    o.append(f'<line x1="470" y1="{ly}" x2="500" y2="{ly}" stroke="#2f5a2f" stroke-width="2" stroke-dasharray="6,4"/>')
    o.append(_text(508, ly + 4, f"Forest band, mobs L{FLOOR9_CFG['forest_band'][0]}–{FLOOR9_CFG['forest_band'][1]}", size=11))
    o.append(_text(30, ly + 26, "Slots run clockwise from north. Larracos is sealed until four attackers remain. Projected outcome is in the Markdown's DM section, not on this map.", size=11, fill="#555"))
    o.append("</svg>")
    return "\n".join(o)


# ===========================================================================
# FLOOR 10 — DON'T COME IN LAST
# Seven AI-designed heats, a garage, a vehicle, an upgrade catalog with
# mechanical track requirements, rival fields, and a DM projection.
# ===========================================================================

SIZE10_CFG = {"small": {"rivals": 3}, "medium": {"rivals": 5}, "large": {"rivals": 8}}
TIER_RANK = {"none": 0, "Bronze": 1, "Silver": 2, "Gold": 3}


@dataclass
class Segment:
    number: int
    hazard: str
    note: str


@dataclass
class Rival:
    name: str
    vehicle: str
    style: str
    style_note: str
    threat: int
    targets_party: bool
    recurring: bool = False


@dataclass
class Heat:
    number: int
    environment: str
    req_tag: str
    req_tier: str
    danger: int
    env_note: str
    hint: str
    length_km: int
    segments: List[Segment]
    twist: str
    rivals: List[Rival]
    golden: bool = False
    projected_last: str = ""
    projected_party: int = 0
    offers: dict = field(default_factory=dict)


@dataclass
class Floor10:
    size: str
    party: int
    vehicle_kind: str
    chassis: str
    stats: dict
    quirk: str
    attendants: List[Tuple[str, str, str, str]]
    drivers: List[str]
    mercs: List[list]
    heats: List[Heat]
    catalog: dict
    audience: List[str]
    seed: int
    number: int = 10
    other_crawlers: List[CrawlerTeam] = field(default_factory=list)
    crew_level: Optional[int] = None    # the crew's highest level it was built for, if one was given


class Generator10:
    FLOOR = 10

    def __init__(self, size, seed, vehicle=None, party=2):
        self.rng = random.Random(f"floor{self.FLOOR}|{seed}")
        self.seed = seed
        self.size = size
        self.sc = SIZE10_CFG[size]
        self.vehicle = vehicle
        self.party = max(2, min(4, party))

    def make_rival(self, name, recurring=False) -> Rival:
        style, note, threat = self.rng.choice(RIVAL_STYLES)
        kind = self.rng.choice(CHASSIS_MECH + CHASSIS_BIO)[0]
        return Rival(name, kind, style, note, threat, self.rng.random() < 0.4, recurring)

    def build(self) -> Floor10:
        kind = self.vehicle or self.rng.choice(["mechanical", "biological"])
        chassis, stats, quirk = self.rng.choice(CHASSIS_MECH if kind == "mechanical" else CHASSIS_BIO)
        att = []
        for role in ("mechanic", "medic/vet" if kind == "biological" else "assistant mechanic"):
            att.append((self.rng.choice(ATTENDANT_NAMES), self.rng.choice(ATTENDANT_SPECIES), role, self.rng.choice(ATTENDANT_QUIRKS)))
        drivers = [f"Member {(i % self.party) + 1}" for i in range(7)]
        mercs = self.rng.sample(MERCS, 3)

        envs = self.rng.sample(TRACK_ENVS, 7)
        envs.sort(key=lambda e: e[3] + self.rng.random() * 0.8)      # escalate, loosely
        recurring = [self.make_rival(n, True) for n in self.rng.sample(RIVAL_NAMES, 3)]
        rec_alive = recurring[:]
        used_names = {r.name for r in recurring}
        heats = []
        for i, (env, tag, tier, danger, note) in enumerate(envs, start=1):
            n_seg = self.rng.randint(3, 5)
            segs = []
            for k, hz in enumerate(self.rng.sample(HAZARDS, n_seg), start=1):
                segs.append(Segment(k, hz, f"{env} hazard: {hz}."))
            n_riv = self.sc["rivals"]
            field_ = rec_alive[:n_riv]
            while len(field_) < n_riv:
                nm = self.rng.choice([x for x in RIVAL_NAMES if x not in used_names] or RIVAL_NAMES)
                used_names.add(nm)
                field_.append(self.make_rival(nm))
            # projection: weakest by threat is last (never the party); party lands mid-pack shaded by danger
            weakest = min(field_, key=lambda r: r.threat + self.rng.random())
            if weakest in rec_alive:
                rec_alive.remove(weakest)
            party_pos = max(2, min(7, 3 + danger // 2 + self.rng.randint(-1, 1)))
            next_tag = envs[i][1] if i < len(envs) else None
            hint = HINTS[next_tag] if next_tag else "No hint. That was the last one."
            heats.append(Heat(i, env, tag, tier, danger, note, hint, self.rng.randint(12, 90), segs,
                              self.rng.choice(TWISTS), field_, golden=(i == 4), projected_last=weakest.name,
                              projected_party=party_pos))
        # Per-heat offers by finishing position.
        lanes = list(UPGRADES)
        for h in heats:
            offers = {}
            for pos, (n, top) in (("1st", (3, "Gold")), ("2nd–4th", (2, "Silver")), ("5th–7th", (1, "Bronze"))):
                picks = []
                pool = [(lane, u) for lane in lanes for u in UPGRADES[lane] if TIER_RANK[u[1]] <= TIER_RANK[top]]
                for lane, u in self.rng.sample(pool, min(n + 1, len(pool))):
                    picks.append(f"{u[0]} [{u[1]}, {lane}]")
                offers[pos] = picks
            offers["8th"] = ["audience vote (roll on the table)"]
            h.offers = offers
        return Floor10(size=self.size, party=self.party, vehicle_kind=kind, chassis=chassis, stats=stats, quirk=quirk,
                       attendants=att, drivers=drivers, mercs=mercs, heats=heats, catalog=UPGRADES,
                       audience=list(AUDIENCE_VOTES), seed=self.seed)


def render10(fl: Floor10) -> str:
    o = [f"# Floor 10 — Don't Come In Last ({fl.size})", "", "## Summary", ""]
    o.append("- **Format:** seven heats, nine teams per heat, level timer suspended.")
    o.append(f"- **Party:** {fl.party} crawlers. Driver rotation: " + ", ".join(f"H{i+1}: {d}" for i, d in enumerate(fl.drivers)) + ".")
    o.append(f"- **Vehicle:** {fl.chassis} ({fl.vehicle_kind}). Speed {fl.stats['speed']}, Toughness {fl.stats['toughness']}, "
             f"Handling {fl.stats['handling']}, Capacity {fl.stats['capacity']}. {fl.quirk}")
    o.append("- **Garage attendants:**")
    for nm, sp, role, q in fl.attendants:
        o.append(f"  - {nm}, {sp}, {role}. {q}")
    o.append("- **Mercenary board:**")
    for nm, role, does, catch in fl.mercs:
        o.append(f"  - {nm} ({role}): {does} *{catch}*")
    o.append(f"- **Pre-floor hint (heat 1):** \"{HINTS[fl.heats[0].req_tag]}\"")
    o.append(f"- **Seed:** {fl.seed}")
    o.append("")
    o.append("## Floor Rules")
    o.append("")
    for r in RACE_RULES:
        o.append(f"- {r}")
    o.append("")
    o.append("## Heats")
    o.append("")
    for h in fl.heats:
        o.append(f"### Heat {h.number} — {h.environment} (danger {h.danger}/5){'  •  GOLDEN UPGRADE AFTER THIS HEAT' if h.golden else ''}")
        o.append("")
        req = "none" if h.req_tier == "none" else f"{h.req_tag} at {h.req_tier}+"
        o.append(f"- **Requirement:** {req}. {h.env_note}")
        o.append(f"- **Length:** {h.length_km} km in {len(h.segments)} segments.")
        for sg in h.segments:
            o.append(f"  - Segment {sg.number}: {sg.hazard}")
        o.append(f"- **Twist:** {h.twist}")
        o.append(f"- **Hint for the next heat:** \"{h.hint}\"")
        o.append("- **Field:**")
        for r in h.rivals:
            o.append(f"  - {r.name}{' (recurring)' if r.recurring else ''} — {r.vehicle}; {r.style}, threat {r.threat}/5. {r.style_note}"
                     + (" They'll come for you." if r.targets_party else ""))
        o.append("- **Upgrade offers after this heat:**")
        for pos, picks in h.offers.items():
            o.append(f"  - {pos}: {'; '.join(picks)}")
        o.append("")
    o.append("## Upgrade Catalog")
    o.append("")
    o.append("| Lane | Upgrade | Tier | Tags | Effect |")
    o.append("|------|---------|------|------|--------|")
    for lane, ups in fl.catalog.items():
        for nm, tier, tags, eff in ups:
            o.append(f"| {lane} | {nm} | {tier} | {', '.join(tags)} | {eff} |")
    o.append("")
    o.append("Requirements are checked by tag and tier: any owned upgrade carrying the heat's tag at the listed tier or better satisfies it.")
    o.append("")
    o.append("## Audience Vote (second-to-last finish, roll d6)")
    o.append("")
    for i, a in enumerate(fl.audience, start=1):
        o.append(f"{i}. {a}")
    o.append("")
    o.append("## DM Projection")
    o.append("")
    o.append("Assumes the party races average and takes the offered upgrades. Ignore freely.")
    o.append("")
    o.append("| Heat | Party finishes | Eliminated (last) | Requirement met by |")
    o.append("|------|----------------|-------------------|--------------------|")
    for h in fl.heats:
        o.append(f"| {h.number} | {h.projected_party}{'st' if h.projected_party == 1 else 'nd' if h.projected_party == 2 else 'rd' if h.projected_party == 3 else 'th'} "
                 f"| {h.projected_last} | {h.req_tag} @ {h.req_tier} |")
    o.extend(crawler_section(fl))
    return "\n".join(o)


def render10_heat_svg(fl: Floor10, h: Heat) -> str:
    import math
    W, H = 1000, 620
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" font-family="Helvetica, Arial, sans-serif">',
         f'<rect width="{W}" height="{H}" fill="#f6f2ea"/>',
         _text(30, 36, f"Heat {h.number} — {h.environment}", size=22, weight="bold"),
         _text(30, 58, f"danger {h.danger}/5  •  {h.length_km} km  •  {len(h.segments)} segments  •  requirement: {h.req_tag} @ {h.req_tier}  •  seed {fl.seed}", size=12, fill="#555"),
         _text(30, 78, f"Hint for the next heat: \"{h.hint}\"", size=12, fill="#8a5a1a")]
    at = next((("heats", k) for k, x in enumerate(fl.heats) if x is h), None)

    def hit(rest, shape, *box):
        if at is not None:
            _hit(at + rest, shape, *box)

    hit((), "rect", 30, 14, W - 60, 70)                     # its name and what it asks
    # winding path through segment points
    n = len(h.segments)
    pts = [(80, 320)]
    for k in range(1, n + 1):
        x = 80 + k * (860 / (n + 1))
        y = 320 + (-110 if k % 2 else 110) * (0.6 + 0.4 * ((h.number * 7 + k * 13) % 5) / 4)
        pts.append((x, y))
    pts.append((940, 320))
    d = f"M {pts[0][0]},{pts[0][1]} "
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        cx_ = (x0 + x1) / 2
        d += f"C {cx_},{y0} {cx_},{y1} {x1},{y1} "
    o.append(f'<path d="{d}" fill="none" stroke="#333" stroke-width="22" stroke-linecap="round"/>')
    o.append(f'<path d="{d}" fill="none" stroke="#f6f2ea" stroke-width="3" stroke-dasharray="14,10"/>')
    o.append(f'<rect x="{pts[0][0]-14}" y="{pts[0][1]-30}" width="28" height="60" fill="#2e8b57"/>')
    o.append(_text(pts[0][0], pts[0][1] - 40, "START", size=11, weight="bold", anchor="middle"))
    o.append(f'<rect x="{pts[-1][0]-14}" y="{pts[-1][1]-30}" width="28" height="60" fill="#111"/>')
    o.append(_text(pts[-1][0], pts[-1][1] - 40, "FINISH", size=11, weight="bold", anchor="middle"))
    for k, sg in enumerate(h.segments, start=1):
        x, y = pts[k]
        o.append(f'<circle cx="{x}" cy="{y}" r="16" fill="#c0392b" stroke="#111" stroke-width="2"/>')
        o.append(_text(x, y + 5, str(k), size=13, weight="bold", anchor="middle", fill="#fff"))
        ly = y - 30 if k % 2 else y + 34
        o.append(_text(x, ly, _fit(sg.hazard, 26), size=11, weight="bold", anchor="middle"))
        hit(("segments", k - 1), "circle", x, y, 18)
        hit(("segments", k - 1), "rect", x - 85, ly - 12, 170, 15)
    o.append(_text(30, 500, "Twist: " + _fit(h.twist, 120), size=12, fill="#7a1f7a"))
    o.append(_text(30, 522, "Requirement: " + _fit(h.env_note, 130), size=11, fill="#333"))
    hit((), "rect", 30, 486, W - 60, 40)                    # its twist and requirement
    o.append(_text(30, 550, "Field: " + _fit(", ".join(r.name for r in h.rivals), 130), size=11, fill="#333"))
    if h.rivals:
        hit(("rivals",), "rect", 30, 537, W - 60, 17)
    if h.golden:
        o.append(_text(30, 578, "GOLDEN UPGRADE for everyone after this heat.", size=12, weight="bold", fill="#b8860b"))
    o.append("</svg>")
    return "\n".join(o)



# ===========================================================================
# FLOOR 11 — A PARADE OF HORRIBLES
# Build (90 min) → 3 km route → Judging Stands → arena → boss → stairwell.
# ===========================================================================

FLOOR11_CFG = {"build_min": 90, "route_km": 3, "judging_km": 2.0, "total": "3 h 15 min", "boss_level": (120, 150), "former_level": (60, 85)}
SIZE11_CFG = {"small": {"former": 2}, "medium": {"former": 4}, "large": {"former": 6}}


@dataclass
class FormerCrawler:
    name: str
    cls: str
    level: int
    how: str
    signature: str
    substitute: Optional[str] = None


@dataclass
class Floor11:
    size: str
    theme: str
    other_themes: List[str]
    ideas: List[str]
    grandmaster: str
    judges: List[str]
    criteria: List[str]
    route_events: List[Tuple[float, str]]
    boss: Boss
    formers: List[FormerCrawler]
    arena_mobs: List[str]
    seed: int
    number: int = 11
    other_crawlers: List[CrawlerTeam] = field(default_factory=list)
    crew_level: Optional[int] = None    # the crew's highest level it was built for, if one was given


class Generator11:
    FLOOR = 11

    def __init__(self, size, seed):
        self.rng = random.Random(f"floor{self.FLOOR}|{seed}")
        self.seed = seed
        self.size = size

    def build(self) -> Floor11:
        themes = self.rng.sample(THEMES, 5)
        theme, others = themes[0], themes[1:]
        c = FLOOR11_CFG
        events = sorted((round(self.rng.uniform(0.2, 2.9), 1), ev) for ev in self.rng.sample(ROUTE_EVENTS, 4))
        lo, hi = c["boss_level"]
        # One boss, one name shape, eighteen themes: floor 11 had eighteen possible
        # boss names in total. The shapes give the Marshal somebody to be.
        first, second = self.rng.sample(BOSS_FIRST, 2)
        boss_name = self.rng.choice(PARADE_BOSS_NAME).format(
            theme=theme, first=first, second=second,
            surname=self.rng.choice(BOSS_SURNAME), nick=self.rng.choice(BOSS_NICKNAME))
        boss = Boss(boss_name, "floor", self.rng.randint(lo, hi), self.rng.choice(PARADE_BOSS_FORM),
                    " ".join(self.rng.sample(PARADE_BOSS_MECHANICS, 2)), "the arena", True)
        formers = []
        flo, fhi = c["former_level"]
        for nm in self.rng.sample(FORMER_FIRST, SIZE11_CFG[self.size]["former"]):
            sub = self.rng.choice(SUBSTITUTES) if self.rng.random() < 0.25 else None
            formers.append(FormerCrawler(nm, self.rng.choice(FORMER_CLASS), self.rng.randint(flo, fhi),
                                         self.rng.choice(FORMER_HOW), self.rng.choice(FORMER_SIG), sub))
        return Floor11(size=self.size, theme=theme, other_themes=others, ideas=list(FLOAT_IDEAS[theme]),
                       grandmaster=self.rng.choice(GRANDMASTER), judges=self.rng.sample(JUDGES, 3), criteria=list(CRITERIA),
                       route_events=events, boss=boss, formers=formers, arena_mobs=self.rng.sample(ARENA_MOBS, 2), seed=self.seed)


def render11(fl: Floor11) -> str:
    c = FLOOR11_CFG
    o = [f"# Floor 11 — A Parade of Horribles ({fl.size})", "", "## Summary", ""]
    o.append(f"- **Your group's theme:** **{fl.theme}**. Other groups: {', '.join(fl.other_themes)}.")
    o.append(f"- **Clock:** {c['build_min']} minutes to build, then a {c['route_km']} km route, judging at ~{c['judging_km']} km, arena at the end. Floor total {c['total']}.")
    o.append(f"- **Grand Master:** {fl.grandmaster}.")
    o.append(f"- **Arena:** {len(fl.formers)} former crawlers (or substitutes), tenth-floor mobs, and the floor boss. Stairwell opens on the boss's death.")
    o.append(f"- **Seed:** {fl.seed}")
    o.append("")
    o.append("## Floor Rules")
    o.append("")
    for r in PARADE_RULES:
        o.append(f"- {r}")
    o.append("")
    o.append(f"## Build Phase — theme: {fl.theme}")
    o.append("")
    o.append("Three starting points, in case the table stalls:")
    for i in fl.ideas:
        o.append(f"- {i}")
    o.append("")
    o.append("## Judging")
    o.append("")
    o.append("- **Judges:**")
    for j in fl.judges:
        o.append(f"  - {j}")
    o.append("- **Criteria:**")
    for cr in fl.criteria:
        o.append(f"  - {cr}")
    o.append("- Scores are cosmetic to the stairwell but not to the crowd: a group that scores highest enters the arena with the spectators' favor (one free re-roll, DM's call), lowest enters booed (the arena mobs target them first).")
    o.append("")
    o.append("## The Route")
    o.append("")
    for km, ev in fl.route_events:
        o.append(f"- **{km} km:** {ev}")
    o.append(f"- **{c['judging_km']} km:** the Judging Stands. Perform.")
    o.append(f"- **{c['route_km']} km:** the arena gates. They close behind the last float.")
    o.append("")
    o.append("## The Arena")
    o.append("")
    o.append(f"- **Floor Boss:** {fl.boss.name} (Level {fl.boss.level})")
    o.append(f"  - Form: {fl.boss.form}.")
    o.append(f"  - Mechanic: {fl.boss.mechanic}")
    o.append(f"  - Drops: a {boss_box(fl.boss.tier, fl.number)}")
    o.append("- **Former crawlers:**")
    for f_ in fl.formers:
        if f_.substitute:
            o.append(f"  - Substitute for {f_.name}: {f_.substitute} (Level {f_.level}). {f_.signature[0].upper() + f_.signature[1:]}.")
        else:
            o.append(f"  - {f_.name}, {f_.cls} (Level {f_.level}); {f_.how}. {f_.signature[0].upper() + f_.signature[1:]}.")
    o.append("- **Tenth-floor mobs:**")
    for m in fl.arena_mobs:
        o.append(f"  - {m}")
    o.append("- **Order of battle (suggested):** mobs first as the gates close; former crawlers when the boss is engaged; the boss's own waves per its mechanic.")
    o.extend(crawler_section(fl))
    return "\n".join(o)


def render11_svg(fl: Floor11) -> str:
    W, H = 1000, 560
    c = FLOOR11_CFG
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" font-family="Helvetica, Arial, sans-serif">',
         f'<rect width="{W}" height="{H}" fill="#f6f2ea"/>',
         _text(30, 36, f"Floor 11 — A Parade of Horribles: {fl.theme}", size=22, weight="bold"),
         _text(30, 58, f"90 min build  •  3 km route  •  judging at ~2 km  •  arena  •  seed {fl.seed}", size=12, fill="#555")]
    x0, x1, y = 140, 820, 320
    o.append(f'<rect x="{x0}" y="{y-16}" width="{x1-x0}" height="32" fill="#e6c200" stroke="#8a5a1a" stroke-width="2"/>')
    for k in range(int((x1 - x0) / 24)):
        xx = x0 + k * 24
        o.append(f'<line x1="{xx}" y1="{y-16}" x2="{xx}" y2="{y+16}" stroke="#8a5a1a" stroke-width="1" opacity="0.5"/>')
    o.append(f'<rect x="{x0}" y="{y+16}" width="{x1-x0}" height="24" fill="#cfcfcf" opacity="0.6"/>')
    o.append(_text((x0 + x1) / 2, y + 110, "knee-high fog; spectators both sides; they cannot attack", size=10, anchor="middle", fill="#555"))
    # staging
    o.append(f'<rect x="{x0-105}" y="{y-40}" width="80" height="80" fill="#2e8b57" stroke="#111" stroke-width="2"/>')
    o.append(_text(x0 - 65, y - 50, "STAGING", size=11, weight="bold", anchor="middle"))
    o.append(_text(x0 - 65, y + 5, "safe room", size=10, anchor="middle", fill="#fff"))
    # km ticks
    for km in range(0, 4):
        xx = x0 + (x1 - x0) * km / 3
        o.append(f'<line x1="{xx}" y1="{y-24}" x2="{xx}" y2="{y-16}" stroke="#111" stroke-width="2"/>')
        o.append(_text(xx, y - 30, f"{km} km", size=10, anchor="middle"))
    # events
    for i, (km, ev) in enumerate(fl.route_events):
        xx = x0 + (x1 - x0) * km / 3
        yy = y - 60 - i * 34
        o.append(f'<circle cx="{xx}" cy="{y}" r="7" fill="#7a1f7a"/>')
        o.append(f'<line x1="{xx}" y1="{y-8}" x2="{xx}" y2="{yy+6}" stroke="#7a1f7a" stroke-width="1.5"/>')
        o.append(_text(xx, yy, _fit(ev, 44), size=10, anchor="middle", fill="#7a1f7a"))
        _hit(("route_events", i), "circle", xx, y, 9)
        _hit(("route_events", i), "rect", xx - 120, yy - 11, 240, 14)
    # judging stands
    jx = x0 + (x1 - x0) * c["judging_km"] / 3
    o.append(f'<rect x="{jx-40}" y="{y+45}" width="80" height="34" fill="#f2dfa8" stroke="#8a5a1a" stroke-width="2"/>')
    o.append(_text(jx, y + 67, "JUDGING STANDS", size=10, weight="bold", anchor="middle"))
    # arena
    o.append(f'<circle cx="{x1+80}" cy="{y}" r="70" fill="#d9d6cf" stroke="#111" stroke-width="3"/>')
    _hit(("boss",), "circle", x1 + 80, y, 70)
    o.append(f'<circle cx="{x1+80}" cy="{y}" r="44" fill="#c0392b" opacity="0.35"/>')
    o.append(_text(x1 + 80, y - 6, "ARENA", size=12, weight="bold", anchor="middle"))
    o.append(_text(x1 + 80, y + 10, _fit(fl.boss.name, 20), size=10, anchor="middle"))
    o.append(_text(x1 + 80, y + 24, f"L{fl.boss.level}", size=10, anchor="middle", fill="#444"))
    o.append(_stair_icon(x1 + 73, y + 34))
    o.append(_text(30, 456, f"Floor boss: {fl.boss.name} (L{fl.boss.level}) — {_fit(fl.boss.form, 90)}", size=11))
    _hit(("boss",), "rect", 30, 443, W - 60, 17)
    o.append(_text(30, 476, "Arena roster: " + _fit(", ".join((f.substitute or f"{f.name} ({f.cls})") for f in fl.formers), 130), size=11))
    if fl.formers:
        _hit(("formers",), "rect", 30, 463, W - 60, 17)
    o.append(_text(30, 496, f"Grand Master: {fl.grandmaster}", size=11, fill="#555"))
    o.append(_text(30, 516, "Other groups' themes: " + ", ".join(fl.other_themes), size=11, fill="#555"))
    o.append("</svg>")
    return "\n".join(o)


# ---------------------------------------------------------------------------
# Room detail for a pre-existing neighborhood (parsed from a text file)
# ---------------------------------------------------------------------------

def _extract_neighborhood_block(text: str, label: Optional[str]) -> str:
    """Isolate one '### X. Name' neighborhood section from a larger pasted file,
    so field regexes never accidentally read into a different neighborhood."""
    heads = list(re.finditer(r"^#{2,4}\s*([A-Za-z]+)\.\s*.+$", text, re.M))
    if not heads:
        raise SystemExit("--rooms-for: couldn't find any '### X. Name' neighborhood heading in the input file")
    if label:
        label = label.upper()
        chosen = next((h for h in heads if h.group(1).upper() == label), None)
        if chosen is None:
            raise SystemExit(f"--rooms-for: no neighborhood heading for label '{label}' found in the input file")
    else:
        chosen = heads[0]
    start = chosen.start()
    end = heads[heads.index(chosen) + 1].start() if chosen is not heads[-1] else len(text)
    return text[start:end]

def parse_neighborhood_block(block: str) -> Neighborhood:
    """Rebuild a Neighborhood from one pasted '### X. Name' section, as produced by this
    script (with or without the Rooms section) — enough to (re)generate room-level detail
    for pre-existing data without regenerating the whole floor."""
    heading = re.search(r"^#{2,4}\s*([A-Za-z]+)\.\s*(.+?)\s*$", block, re.M)
    if not heading:
        raise SystemExit("--rooms-for: couldn't find a '### X. Name' neighborhood heading in the input file")
    label, name = heading.group(1).upper(), heading.group(2)

    mob_m = re.search(
        r"\*\*Mob:\*\*\s*(?P<name>.+?),\s*Level\s*(?P<lo>\d+)[\u2013-](?P<hi>\d+)\s*\n"
        r"\s*-\s*(?P<quirk>.+?)\s*\n"
        r"\s*-\s*\*(?P<desc>.+?)\*", block)
    if not mob_m:
        raise SystemExit("--rooms-for: couldn't find a '- **Mob:** Name, Level X\u2013Y' block "
                          "(with its quirk and italic description lines) in the input file")
    mob_name = mob_m.group("name").strip()
    adj, _, noun = mob_name.partition(" ")
    mob = Mob(adj=adj, noun=noun or mob_name, quirk=mob_m.group("quirk").strip(),
              danger_mod=0, description=mob_m.group("desc").strip())
    level_range = (int(mob_m.group("lo")), int(mob_m.group("hi")))

    boss_m = re.search(
        r"\*\*(?:Neighborhood )?Boss:\*\*\s*(?P<name>.+?)\s*\(Level\s*(?P<level>\d+)\)\s*\n"
        r"\s*-\s*Form:\s*(?P<form>.+?)\s*\n"
        r"\s*-\s*Chamber:\s*(?P<chamber>.+?)\s*\n"
        r"\s*-\s*Mechanic:\s*(?P<mechanic>.+?)\s*\n"
        # Lines a later version put in between, such as what it drops: a write-up
        # with them is still one this script wrote.
        r"(?:[ \t]*-[ \t]*(?!Stairwell)[^\n]*\n)*"
        r"\s*-\s*Stairwell in chamber:\s*(?P<stair>yes|no)", block)
    if not boss_m:
        raise SystemExit("--rooms-for: couldn't find a '- **Neighborhood Boss:** ... (Level N)' block "
                          "(with Form/Chamber/Mechanic/Stairwell lines) in the input file")
    boss = Boss(name=boss_m.group("name").strip(), tier="neighborhood", level=int(boss_m.group("level")),
                form=boss_m.group("form").strip(), mechanic=boss_m.group("mechanic").strip(),
                chamber=boss_m.group("chamber").strip(), has_stairwell=boss_m.group("stair") == "yes")

    safe_m = re.search(r"\*\*Safe rooms:\*\*\s*(\d+)(.*)$", block, re.M)
    safe_rooms = int(safe_m.group(1)) if safe_m else 1
    tutorial_guild = bool(safe_m and "guild" in safe_m.group(2).lower())

    feature_m = re.search(r"\*\*Notable feature:\*\*\s*(.+)$", block, re.M)
    feature = feature_m.group(1).strip() if feature_m else ""

    hidden_stairs = [m.rstrip(".").strip() for m in re.findall(r"\*\*Hidden stairwell:\*\*\s*(.+)$", block, re.M)]

    loot_m = re.search(r"\*\*Loot theme:\*\*\s*(.+)$", block, re.M)
    loot = loot_m.group(1).strip() if loot_m else ""

    return Neighborhood(
        idx=0, label=label, name=name, row=0, col=0, borough=None, city=None, mob=mob,
        level_range=level_range, boss=boss, loot=loot, safe_rooms=safe_rooms,
        tutorial_guild=tutorial_guild, feature=feature, hidden_stairs=hidden_stairs,
    )

def render_rooms_only(nb: Neighborhood, fl=None, moved=()) -> str:
    """One neighborhood's rooms, re-rolled: each room's line as the floor's
    write-up gives it, its crossings and chamber ways included, and which of
    those ways had to move to another room."""
    owner = {r.id: n for n in getattr(fl, "neighborhoods", ()) for r in n.rooms}
    o = [f"### {nb.label}. {nb.name} \u2014 Room Detail", "", f"- **Rooms:** ({len(nb.rooms)})"]
    for r in nb.rooms:
        conn = ", ".join(r.connects_to) if r.connects_to else "none"
        o.append(f"  - **{r.id} {r.kind}:** {r.description} \u2192 connects to {conn}"
                 + room_ways(fl, nb, r.id, owner))
    if nb.corridor_encounters:
        o.append("- **Corridor encounters:**")
        for a_id, b_id, text in nb.corridor_encounters:
            o.append(f"  - **{a_id} \u2194 {b_id}:** {text}")
    if moved:
        o.append("- **Ways out that moved** (the rest of the floor's write-up still names the rooms "
                 "they were in):")
        o.extend(f"  - {m}" for m in moved)
    return "\n".join(o)


_WAY_SIDE = re.compile(r"(north|south|east|west) into ([A-Za-z]+\d+) \(([A-Za-z]+)\. (.+?)\)"
                       r"(?=, (?:north|south|east|west) into |$)")


def parse_room_ways(block: str):
    """The ways out of a neighborhood that its write-up gives in its rooms'
    lines: crossings, as (room, its kind, side, the room next door, that
    neighborhood's label, its name), and chamber ways, as (room, the chamber's
    tier as written, corner, its boss's name)."""
    crossings, chambers = [], []
    for m in re.finditer(r"^\s*- \*\*([A-Za-z]+\d+) ([^:*]+):\*\* .*\u2192 connects to (.*)$", block, re.M):
        rid, kind = m.group(1), m.group(2)
        for part in m.group(3).split("; ")[1:]:
            if part.startswith("crossing "):
                crossings += [(rid, kind) + c.groups() for c in _WAY_SIDE.finditer(part[len("crossing "):])]
            else:
                w = re.fullmatch(r"way (\w+) into the (.+?) boss chamber \((.+)\)", part)
                if w:
                    chambers.append((rid, w.group(2), w.group(1), w.group(3)))
    return crossings, chambers


def keep_ways(nb: Neighborhood, crossings, chambers, rng):
    """Give re-rolled rooms the ways out the old ones had, and a floor to draw
    them on: the neighborhoods next door and the bosses' chambers, as much of
    them as the write-up gives. The Entrance is still the way in; any other way
    stays in the room it was in while that room is still one it can be in, so
    the rest of the floor's write-up is still right. Returns the stand-in floor
    and what moved."""
    import types
    plain = [r.id for r in nb.rooms if r.kind not in NO_CROSSING and r.kind != "Entrance"]
    # A way keeps its room whenever that room is still one it can be in, so
    # those rooms are reserved before any way that has to move picks a fresh
    # one: a mover may not take a room another way was keeping.
    kept = {old for old, kind, *_ in crossings if kind != "Entrance" and old in plain}
    kept |= {old for old, *_ in chambers if old in plain}
    taken, moved = set(kept), []

    def place(old, entrance):
        if entrance:
            rid = nb.rooms[0].id
        elif old in kept:
            rid = old
        else:
            fresh = [r for r in plain if r not in taken]
            rid = rng.choice(fresh or plain) if plain else nb.rooms[0].id
        taken.add(rid)
        return rid

    nb.row = nb.col = 1
    step = {side: rc for rc, side in COMPASS4.items()}
    beside = []
    nb.crossings = []
    # North, south, west, east, as the floor gives them.
    for old, kind, side, there, label, name in sorted(crossings, key=lambda c: list(step).index(c[2])):
        here = place(old, kind == "Entrance")
        dr, dc = step[side]
        beside.append(types.SimpleNamespace(label=label, name=name, row=1 + dr, col=1 + dc,
                                            rooms=[types.SimpleNamespace(id=there)]))
        nb.crossings.append((here, there))
        if here != old:
            moved.append(f"The crossing {side} into {there} ({label}. {name}) is from {here} now, not {old}.")
    fl = types.SimpleNamespace(neighborhoods=[nb] + beside, borough_bosses={}, city_bosses={},
                               top_boss=None, top_tier_name="")
    nb.borough, nb.city = "here", "here"
    nb.chamber_ways = []
    # Borough, city, top, as the floor gives them.
    rank = {"borough": 0, "city": 1}
    for old, word, corner, boss in sorted(chambers, key=lambda c: rank.get(c[1], 2)):
        tier = word if word in ("borough", "city") else "top"
        stand_in = types.SimpleNamespace(name=boss)
        if tier == "top":
            fl.top_boss, fl.top_tier_name = stand_in, word.capitalize()
        else:
            getattr(fl, f"{tier}_bosses")["here"] = stand_in
        here = place(old, False)
        nb.chamber_ways.append((here, tier, corner))
        if here != old:
            moved.append(f"The way {corner} into the {word} boss chamber is from {here} now, not {old}.")
    return fl, moved


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

# ===========================================================================
# GENERATION API
# The CLI and the GUI both go through generate(); it validates options, builds the
# floor, and returns the Markdown and map SVGs in memory without writing anything
# or printing. Callers decide what to do with the result.
# ===========================================================================

FLOORS = (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11)

# For the front ends, the desktop app and the web page.
#
# Which optional controls apply to which floor. Everything not listed here is
# either universal (floor/size/seed) or unused by that floor's generator, and
# passing it anyway would just be ignored -- but hiding it keeps a panel honest
# about what actually affects the map in front of you.
FLOOR_OPTIONS = {
    1:  {"scaling", "days", "stairs", "crew"},
    2:  {"scaling", "days", "stairs", "crew"},
    3:  {"scaling", "days", "crew"},
    4:  {"days", "crew"},
    5:  {"days", "crew"},
    6:  {"scaling", "days", "crew"},
    7:  {"days", "crew"},
    8:  {"days", "region", "crew"},
    9:  {"days", "floor9", "crew"},
    10: {"floor10"},
    11: {"crew"},
}

# Floors 3-11 are named as this module's docstring names them; keep them in step
# with it. Floors 1 and 2 have no name there -- they title themselves per seed
# ("The Gilded Neighborhood") -- so these two are the setting's names for them
# rather than anything the generator emits.
FLOOR_LABELS = {
    1: "1 - The Collapse",
    2: "2 - The Crawl",
    3: "3 - The Over City",
    4: "4 - The Iron Tangle",
    5: "5 - The Bubbles",
    6: "6 - The Hunting Grounds",
    7: "7 - The Great Race",
    8: "8 - Ghosts of Earth",
    9: "9 - Faction Wars",
    10: "10 - Don't Come In Last",
    11: "11 - A Parade of Horribles",
}


# Floor 8's other maps: what each is called, and the section that tells it.
MAP_TITLES8 = {"_phase2": ("Phase 2 region", "Phase 2 — The Assault"),
               "_phase3": ("Phase 3 region, without a key", "Phase 3 — Without a Key")}


def map_title(suffix: str) -> str:
    """Turn a filename suffix from floor_svgs() into something worth reading."""
    if not suffix:
        return "Main map"
    if suffix.startswith("_room_"):
        return f"Rooms - neighborhood {suffix[len('_room_'):]}"
    if suffix.startswith("_heat"):
        return f"Heat {suffix[len('_heat'):]}"
    if suffix in MAP_TITLES8:
        return MAP_TITLES8[suffix][0]
    return suffix.lstrip("_").replace("_", " ").capitalize()


# The section of each floor's write-up that tells in words what its main map
# shows, for anyone who can't see the map.
MAP_SECTIONS = {1: "Layout", 2: "Layout", 3: "Layout", 4: "Colored Lines",
                5: "Quadrants", 6: "Layout", 7: "The Course", 8: "Phase 1 — Zones", 9: "Teams",
                10: "Heats", 11: "The Route"}


def map_section(markdown: str, floor: int, suffix: str) -> str:
    """The heading, as the write-up has it, of the section that describes a map
    in words: a neighborhood's own section for its room map, a heat's for its
    heat. The web page links each map to it."""
    heads = re.findall(r"^#{2,3} (.+)$", markdown, re.M)
    if suffix.startswith("_room_"):
        label = suffix[len("_room_"):]
        found = [h for h in heads if h.startswith(f"{label}. ")]
    elif suffix.startswith("_heat"):
        found = [h for h in heads if re.match(rf"Heat {suffix[len('_heat'):]}\b", h)]
    elif floor == 8 and suffix in MAP_TITLES8:
        found = [h for h in heads if h == MAP_TITLES8[suffix][1]]
    else:
        found = [h for h in heads if h == MAP_SECTIONS.get(floor)]
    return found[0] if found else ""


# How many other teams a floor starts a campaign with, at its size.
TEAM_COUNT = {"small": 1, "medium": 2, "large": 3, "huge": 4,
              "giant": 5, "massive": 6, "continent": 7}

# How many groups the party newly runs into on each later floor. 8.1 million
# crawlers enter floor 1 and no party can know a fraction of them, so there are
# always new people to meet -- a roster is topped up every floor, not only when
# it has been thinned by deaths.
TEAM_NEW_PER_FLOOR = {"small": 1, "medium": 1, "large": 2, "huge": 2,
                      "giant": 3, "massive": 3, "continent": 4}

# Surviving a floor is evidence a team is good at surviving floors, so fatalities
# are weighted towards the least experienced rather than dealt blind. Weighting,
# not sorting: sorting funnelled every death onto the one or two newest teams,
# killing 59% of groups on the floor the party met them and leaving anyone four
# floors in effectively immortal at 1.6%. At this slope a veteran is around three
# times safer than a newcomer, which is a bias rather than a guarantee.
VETERAN_CAP = 4          # floors of experience past which no further credit accrues
VETERAN_SLOPE = 0.6      # how sharply that credit lowers the odds of drawing a death

# Floor 3 is where the System makes every surviving crawler choose a race and a
# class. The race is a permanent transformation and is never rerolled; the class
# has a documented upgrade for some picks, which lands at level 6 -- floor 6 in
# this generator, which is where the reference material puts the crawlers who
# take one. Groups the party meets on a later floor have already chosen, so they
# arrive with a party built and, past floor 6, already upgraded.
CLASS_FLOOR = 3
CLASS_UPGRADE_FLOOR = 6
_UPGRADED_CLASSES = frozenset(CRAWLER_CLASS_UPGRADE.values())

# How many crawlers are in a group the party runs into. Weighted towards three
# and four: a six-strong party that has held together this deep is a rarity, and
# should read as one.
PARTY_SIZES = (2, 3, 4, 5, 6)
PARTY_SIZE_WEIGHTS = (3, 5, 5, 3, 1)
PARTY_MAX = 8            # even a merged roster stops reading as a party past this

# What a report does to a group's numbers when it does not say otherwise. A team
# that had a costly floor lost someone; the other three outcomes leave the roster
# where it was. A status in the bank can override this by being written as
# [text, delta] -- or [text, delta, "upgrade"] for one that claims a class
# upgrade. A delta larger than any party just means "down to the last one",
# since a group is never thinned below its final survivor.
PARTY_DELTA = {"costly": -1}

_COUNT_WORD = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six",
               7: "seven", 8: "eight"}


@_at_crew_level
def _render_floor(fl, floor: int) -> str:
    """Markdown for a built floor. Kept beside the build dispatch so the two lists
    of floors cannot drift apart."""
    renderers = {3: render3, 4: render4, 5: render5, 6: render6, 7: render7, 8: render8,
                 9: render9, 10: render10, 11: render11}
    text = renderers.get(floor, render)(fl)
    crew = crew_line(fl)
    if crew:
        head = "## Summary\n\n"
        text = text.replace(head, head + crew + "\n", 1)
    # What's switched on, and the loot boxes, exist on every floor, so their
    # sections are added here for all of them rather than taught to nine
    # renderers one at a time. The box section reads the floor's own body, so
    # it is worked out before the systems go on.
    body = floor_body(text)
    beasts = bestiary_section(fl)
    if beasts:
        text = text.rstrip("\n") + "\n\n" + "\n".join(beasts)
    text = text.rstrip("\n") + "\n\n" + "\n".join(systems_section(floor))
    shops = shops_section(floor)
    if shops:
        text = text.rstrip("\n") + "\n\n" + "\n".join(shops)
    text = text.rstrip("\n") + "\n\n" + "\n".join(loot_box_section(fl, body))
    # The stat rules go on here rather than inside crawler_section, so that they
    # land at the end of every floor instead of wherever that floor happens to
    # print its roster -- on floors 1 and 2 that is halfway up, ahead of the loot
    # boxes and the achievements, which is no place for a reference table.
    # The combat house rules, which the Bestiary's hits are worked out by, go
    # with them: reference text, ahead of the stat rules that close every floor.
    text = text.rstrip("\n") + "\n\n" + "\n".join(combat_section())
    if getattr(fl, "other_crawlers", None):
        text = text.rstrip("\n") + "\n\n" + "\n".join(stat_rules_section())
    return text


def _team_rng(seed: int, floor: int) -> random.Random:
    """A stream of its own, so the roster is reproducible from the floor seed
    without team changes shifting every later roll on the floor itself."""
    return random.Random(f"crawlers|{seed}|{floor}")


def _weighted_sample(rng, weights: List[float], k: int) -> List[int]:
    """k distinct indices, each drawn with probability proportional to its weight."""
    pool = list(range(len(weights)))
    chosen = []
    for _ in range(min(k, len(pool))):
        cut = rng.random() * sum(weights[i] for i in pool)
        running = 0.0
        pick = pool[-1]
        for i in pool:
            running += weights[i]
            if running >= cut:
                pick = i
                break
        chosen.append(pick)
        pool.remove(pick)
    return chosen


def _pick_distinct(rng, bank, k: int) -> list:
    """k picks with no repeats, topping up with repeats only if the bank is short."""
    if k <= 0:
        return []
    if k <= len(bank):
        return rng.sample(bank, k)
    return rng.sample(bank, len(bank)) + [rng.choice(bank) for _ in range(k - len(bank))]


def _where_phrases(rng, fl, count: int) -> List[str]:
    """A place phrase per team, in whatever terms the floor has to offer.

    Floors 1-2 can name a neighborhood; the rest have no comparable grid yet, so
    they get deliberately vague phrasing until each floor learns to name its own
    ground."""
    nbhds = getattr(fl, "neighborhoods", None)
    if nbhds:
        return [f"in neighborhood {nb.label}" for nb in _pick_distinct(rng, nbhds, count)]
    # Floor 7: a hub, by its label and its name. (Floor 4 has hubs too: its
    # rail hubs, which are not places a team is reported at.)
    hubs = [h for h in fl.hubs if h.leg] if isinstance(fl, Floor7) else []
    if hubs:
        return [f"at hub {h.label}, {h.name}" for h in _pick_distinct(rng, hubs, count)]
    # Floor 5: a quadrant and a starting site, where the crawlers are locked in
    # until their castle falls. A group lands at a site as often as crawlers
    # start there, and no two groups share one while there are sites to spare.
    sites = [(q, s) for q in getattr(fl, "quadrants", None) or [] for s in q.sites]
    if sites:
        out = []
        while len(out) < count:
            pool = list(sites)
            while pool and len(out) < count:
                q, s = rng.choices(pool, weights=[s_.crawlers for _, s_ in pool])[0]
                pool.remove((q, s))
                out.append(f"in the {q.name} quadrant, near {s.name}")
        return out
    return _pick_distinct(rng, TEAM_PLACE_GENERIC, count)


def _fresh_teams(rng, count: int, floor: int, taken_surnames, taken_origins) -> List[CrawlerTeam]:
    """New groups met on this floor, avoiding any name already on the roster."""
    origins = [o for o in TEAM_ORIGIN if o not in taken_origins] or list(TEAM_ORIGIN)
    # Surnames are excluded by the bare place name rather than the rendered one, or
    # "The Dry Gulch Holdouts" dying on floor 4 leaves "The Dry Gulch Crew" free to
    # turn up on floor 6 looking like the same people.
    free = [n for n in TEAM_SURNAME if n not in taken_surnames] or list(TEAM_SURNAME)
    out = []
    for surname, origin in zip(_pick_distinct(rng, free, count),
                              _pick_distinct(rng, origins, count)):
        # The form is chosen later, once outcomes are known, so that a diminished
        # name lands only on a team that lost something.
        out.append(CrawlerTeam(name=f"Team {surname}", surname=surname, origin=origin,
                               first_seen=floor, floor=floor))
        taken_surnames.add(surname)
    return out


def upgraded_class(name: str) -> str:
    """The level 6 form of a class, or the class itself if it has no documented one.

    Idempotent, so running a team through it again on floors 7+ is a no-op rather
    than a second promotion."""
    return CRAWLER_CLASS_UPGRADE.get(name, name)


def status_text(entry) -> str:
    """The report itself, whether the bank wrote it bare or with a party change."""
    return entry[0] if isinstance(entry, (list, tuple)) else entry


def status_change(entry, outcome: str) -> Tuple[int, Optional[str]]:
    """How many crawlers a report costs or gains the group, and any class upgrade
    it claims. Bare strings fall back to whatever the outcome usually does, so a
    bank edited by hand needs no new syntax."""
    if isinstance(entry, (list, tuple)):
        return entry[1], (entry[2] if len(entry) > 2 else None)
    return PARTY_DELTA.get(outcome, 0), None


def _new_members(rng, n: int, existing: List[dict]) -> List[dict]:
    """n crawlers who share neither a race nor a class with anyone already there.
    Duplicates are possible in life but read as a generator slip, and both banks
    are far larger than any party."""
    if n <= 0:
        return []
    taken = {m["race"] for m in existing}
    races = [r for r in CRAWLER_RACE if r not in taken]
    # A class is off the table if the party already has it *or* already has what it
    # upgrades into: a Rogue joining a group that has a Rogue Trapmaster becomes a
    # second Rogue Trapmaster the moment the floor deals an upgrade.
    taken = {m["class"] for m in existing}
    classes = [c for c in CRAWLER_CLASS
               if c not in taken and upgraded_class(c) not in taken]
    return [{"race": race, "class": klass} for race, klass
            in zip(_pick_distinct(rng, races, n), _pick_distinct(rng, classes, n))]


def _deal_party(rng, team: CrawlerTeam, floor: int,
                change: Tuple[int, Optional[str]] = (0, None)) -> None:
    """Bring a team's crawlers up to date for the floor they are reported on.

    In order: a group that has not chosen yet picks races and classes, the floor's
    report adds or takes away crawlers, and anyone owed a class upgrade takes it.
    Upgrades come last so that crawlers who joined a merged roster this floor are
    promoted alongside the ones who were already there."""
    delta, effect = change
    if floor < CLASS_FLOOR:
        # Nobody has chosen yet on floors 1-2, so a group only has a number if the
        # DM gave it one -- and then the report moves the number the way it would
        # move a party, or "lost one of their own" would leave the count where it was.
        if team.headcount:
            team.headcount = max(1, team.headcount
                                 + min(delta, max(0, PARTY_MAX - team.headcount)))
        return
    if not team.members:
        # A group the DM sized on floor 1 or 2 is dealt that many; anyone else gets
        # the usual roll.
        n = team.headcount or rng.choices(PARTY_SIZES, weights=PARTY_SIZE_WEIGHTS)[0]
        team.members = _new_members(rng, n, [])
        team.headcount = None
    if delta > 0:
        team.members += _new_members(rng, min(delta, PARTY_MAX - len(team.members)),
                                     team.members)
    elif delta < 0:
        # Never thinned below the last survivor: a group with nobody left is a
        # fatality, which is a separate outcome with its own bookkeeping.
        for _ in range(min(-delta, len(team.members) - 1)):
            team.members.pop(rng.randrange(len(team.members)))
    # Below floor 6 only a group whose report says it outlevelled the floor takes
    # its upgrade early; from floor 6 everyone owed one has it.
    if floor >= CLASS_UPGRADE_FLOOR or effect == "upgrade":
        for m in team.members:
            m["class"] = upgraded_class(m["class"])
    if effect == "upgrade" and not any(m["class"] in _UPGRADED_CLASSES
                                       for m in team.members):
        # A sixth of the classes in the bank have a documented upgrade, so about
        # half of all parties draw this report with nobody able to show it.
        # Rather than print a line with nothing under it, one crawler is re-dealt
        # a class that does have a path, and takes it.
        taken = {m["class"] for m in team.members}
        paths = [upgraded_class(c) for c in CRAWLER_CLASS_UPGRADE
                 if upgraded_class(c) not in taken]
        team.members[rng.randrange(len(team.members))]["class"] = rng.choice(paths)


def _article(word: str) -> str:
    return "an" if word[:1].upper() in "AEIOU" else "a"


def party_line(team: CrawlerTeam) -> str:
    """One line naming what the group is made of, for the Other Crawlers section.

    Before floor 3 nobody has a race or a class, so a group the DM gave a number
    to is only that number."""
    if not team.members:
        n = team.headcount or 0
        word = _COUNT_WORD.get(n, str(n))
        if not team.alive:
            return "There was one of them." if n == 1 else f"There were {word} of them."
        return "Down to one crawler." if n == 1 else f"{word.capitalize()} crawlers."
    who = ", ".join(f"{_article(m['race'])} {m['race']} {m['class']}"
                    for m in team.members)
    n = len(team.members)
    if not team.alive:
        # Past tense for a group that is already on the death feed, and kept rather
        # than dropped: floor 11 parades crawlers who died floors ago.
        return f"Who they were: {who}."
    if n == 1:
        return f"Down to one crawler: {who}."
    return f"{_COUNT_WORD.get(n, str(n)).capitalize()} crawlers: {who}."


def build_crawler_teams(fl, size: str, seed: int, floor: int,
                        roster: Optional[CampaignRoster] = None) -> CampaignRoster:
    """Deal this floor's roster of other survivors and return the updated campaign.

    Every team still alive carries over with its name, origin and standing intact;
    the floor tops the roster up to its size's target with groups newly met. Each
    active team then gets a fresh outcome, status, place and day -- a team that was
    thriving on floor 1 is dealt again on floor 2.
    """
    rng = _team_rng(seed, floor)
    roster = roster or CampaignRoster()
    days = getattr(fl, "days", None)

    # The players' own group comes along to every floor and is dealt nothing:
    # no report, no fate, no crawlers. What happens to the party is the table's.
    # Nor does it take one of the floor's places, so a campaign that starts with
    # only the party in it meets as many groups as one that starts empty.
    for t in roster.active():
        t.floor = floor
    active = [t for t in roster.active() if not is_us(t)]
    taken_surnames = {t.surname for t in roster.teams if t.surname}
    taken_origins = {t.origin for t in roster.teams}
    # A campaign meets new groups on every floor, not just when deaths have left
    # room: the party's roster grows and turns over rather than dwindling to
    # nobody by floor 5. An empty roster is a campaign's first floor, which starts
    # at the size's full count.
    need = TEAM_COUNT[size] if not active else TEAM_NEW_PER_FLOOR[size]
    fresh = _fresh_teams(rng, need, floor, taken_surnames, taken_origins)
    roster.teams.extend(fresh)
    active = active + fresh
    n = len(active)
    if not n:
        return roster

    # Deal outcomes by walking the kinds from a random start so a floor gets a
    # spread of fates rather than however many deaths independent rolls produce.
    kinds = list(TEAM_STATUS)
    start = rng.randrange(len(kinds))
    outcomes = [kinds[(start + i) % len(kinds)] for i in range(n)]
    rng.shuffle(outcomes)
    # Same mix of fates; who draws the fatal ones is weighted by experience.
    fatalities = outcomes.count("fatal")
    if fatalities and fatalities < n:
        risk = [1.0 / (1.0 + min(len(t.history), VETERAN_CAP) * VETERAN_SLOPE)
                for t in active]
        doomed = set(_weighted_sample(rng, risk, fatalities))
        spare = [o for o in outcomes if o != "fatal"]
        outcomes = ["fatal" if i in doomed else spare.pop() for i in range(n)]
    # Walk `kinds`, not set(outcomes): this draws from the rng, and a set of
    # strings iterates in per-process hash order.
    pools = {k: iter(_pick_distinct(rng, TEAM_STATUS[k], outcomes.count(k)))
             for k in kinds if k in outcomes}
    wheres = _where_phrases(rng, fl, n)

    # Standings are only dealt to teams that do not have one yet: a carried team
    # keeps where it stands with the party, including wherever the party moved it.
    # A team the DM added by hand is never a newcomer here, even on the floor it
    # was met: renaming it, or dealing it a standing, would overwrite what the DM
    # wrote down.
    newcomers = [i for i, t in enumerate(active) if t.first_seen == floor and not t.added]
    spread = _pick_distinct(rng, TEAM_DISPOSITION, len(newcomers))
    for i, disp in zip(newcomers, spread):
        active[i].disposition = disp["label"]

    # A name that says the team was cut down goes only to one that was, and only
    # to a team meeting the party for the first time -- renaming a group the party
    # already knows would lose the thread.
    hurt = [i for i in newcomers if outcomes[i] in ("costly", "fatal")]
    diminished = set(rng.sample(hurt, len(hurt) // 2)) if hurt else set()
    dim_forms = iter(_pick_distinct(rng, TEAM_NAME_FORM_DIMINISHED, len(diminished)))
    neutral = iter(_pick_distinct(rng, TEAM_NAME_FORM,
                                  len(newcomers) - len(diminished)))

    for i, team in enumerate(active):
        team.outcome = outcomes[i]
        entry = next(pools[outcomes[i]])
        team.status = status_text(entry).format(where=wheres[i])
        if days:
            # One team per slice of the countdown, jittered inside its slice:
            # rolling each freely piles half the roster onto the same day.
            lo = 1 + (i * days) // n
            team.day = rng.randint(lo, max(lo, ((i + 1) * days) // n))
        else:
            team.day = None                 # floors 10 and 11 have no day count
        if i in newcomers:
            form = next(dim_forms) if i in diminished else next(neutral)
            team.name = form.format(name=team.surname)
        # After the report is drawn, so that a status claiming the group lost half
        # its number, merged with another team or took a class upgrade is the same
        # thing the party line underneath it says.
        _deal_party(rng, team, floor, status_change(entry, team.outcome))
        if team.outcome == "fatal":
            team.died_on = floor
        entry = {"floor": floor, "day": team.day,
                 "outcome": team.outcome, "status": team.status}
        if team.crawler_count:
            entry["crawlers"] = team.crawler_count
        team.history.append(entry)

    return roster


def find_team(roster: CampaignRoster, name: str) -> CrawlerTeam:
    """A team on the roster by name, case-insensitively, allowing a unique partial
    so a DM does not have to retype "What's Left of Juniper Flats" exactly.
    Raises MapgenError if nothing matches or more than one team does."""
    if roster is None or not roster.teams:
        raise MapgenError(f"no teams on the roster yet, so {name!r} cannot be found")
    wanted = name.strip().lower()
    exact = [t for t in roster.teams if t.name.lower() == wanted]
    matches = exact or [t for t in roster.teams if wanted in t.name.lower()]
    if not matches:
        known = ", ".join(t.name for t in roster.teams)
        raise MapgenError(f"no team named {name!r} on the roster. Known: {known}")
    if len(matches) > 1:
        raise MapgenError(f"{name!r} matches more than one team: "
                          + ", ".join(t.name for t in matches))
    return matches[0]


def set_standing(roster: CampaignRoster, name: str, standing: str) -> CrawlerTeam:
    """Move a team's standing with the party. See find_team for the matching."""
    team = find_team(roster, name)
    team.disposition = standing
    return team


def team_outcomes() -> List[str]:
    """The fates a team's report can carry, mildest first: steady, thriving,
    costly, fatal. Fatal is the one that kills them."""
    return list(TEAM_STATUS)


def _check_outcome(outcome: str) -> None:
    if outcome not in TEAM_STATUS:
        raise MapgenError(f"a team's outcome is one of {', '.join(team_outcomes())} "
                          f"(got {outcome!r})")


def _check_crawlers(crawlers: Optional[int]) -> None:
    if crawlers is not None and (not isinstance(crawlers, int) or crawlers < 1):
        raise MapgenError(f"a group has at least one crawler (got {crawlers!r}); "
                          "one with nobody left is dead, which is its fate")


def _resize_party(team: CrawlerTeam, crawlers: int) -> None:
    """Make a group the size the DM says.

    Before floor 3 that is only a number, kept until floor 3 deals that many
    crawlers. From floor 3 the group has chosen, so the count is its members:
    raising it deals newcomers who share no race or class with anyone already
    there, as a merge on a generated floor does; lowering it removes the most
    recent to join. A group past floor 6 arrives with its upgrades taken."""
    if not team.members and (team.floor < CLASS_FLOOR or is_us(team)):
        # The players pick their own races and classes, so their group's count
        # stays a number at any depth.
        team.headcount = crawlers
        return
    if crawlers > len(team.members):
        # Seeded from the group and its size, so the same edit deals the same
        # crawlers, and the floor's own stream is never touched.
        rng = random.Random(f"joined|{team.name}|{team.floor}|{len(team.members)}")
        team.members += _new_members(rng, crawlers - len(team.members), team.members)
    else:
        del team.members[crawlers:]
    if team.floor >= CLASS_UPGRADE_FLOOR:
        for m in team.members:
            m["class"] = upgraded_class(m["class"])
    team.headcount = None


def add_team(roster: CampaignRoster, name: str, *, origin: str = "",
             standing: str = "wary", floor: int = 1, status: str = "",
             outcome: str = "steady", crawlers: Optional[int] = None) -> CrawlerTeam:
    """Add a team the party met at the table rather than one the generator dealt.

    From the next floor generated on, it is carried like any other team: it is
    dealt a fresh report, picks races and classes on floor 3, can thrive or die.
    What the generator never does is rename it or re-deal its standing, both of
    which it does to a team it has just met itself.

    `crawlers` is how many are in it. Met on floor 3 or deeper, they have already
    chosen, so that many are dealt races and classes at once; met earlier, the
    number is kept and floor 3 deals that many. Left as None, the generator sizes
    the group when it deals the party, as it does any other. Raises MapgenError
    for an empty or duplicate name, an outcome that is not one of team_outcomes(),
    or fewer than one crawler."""
    clean = name.strip()
    if not clean:
        raise MapgenError("a team needs a name")
    if roster is None:
        raise MapgenError("there is no campaign to add a team to")
    taken = [t.name for t in roster.teams if t.name.lower() == clean.lower()]
    if taken:
        raise MapgenError(f"there is already a team called {taken[0]!r} on the roster")
    _check_outcome(outcome)
    _check_crawlers(crawlers)
    if floor < 1:
        raise MapgenError(f"a team is met on floor 1 or deeper (got {floor})")
    team = CrawlerTeam(
        name=clean, origin=origin.strip() or "an unrecorded group",
        # The full name stands in for the place name the generator reserves, so
        # it never deals a second team under the same name.
        surname=clean, disposition=standing.strip() or "wary",
        status=status.strip(), outcome=outcome, floor=floor, first_seen=floor,
        died_on=floor if outcome == "fatal" else None, added=True)
    if crawlers is not None:
        _resize_party(team, crawlers)
    entry = {"floor": floor, "day": None, "outcome": outcome,
             "status": team.status, "by_dm": True}
    if team.crawler_count:
        entry["crawlers"] = team.crawler_count
    team.history.append(entry)
    roster.teams.append(team)
    return team


def set_status(roster: CampaignRoster, name: str, *, status: Optional[str] = None,
               outcome: Optional[str] = None,
               crawlers: Optional[int] = None) -> CrawlerTeam:
    """Rewrite a team's latest report, its fate, how many crawlers it has, or any
    of them.

    A fatal outcome kills the team on the floor it was last seen, and it stops
    carrying to later floors; any other outcome brings a dead team back, which
    is how a DM undoes a mistake (or runs a resurrection). A new count is
    handled as add_team describes. The latest entry in the team's history is
    corrected to match rather than a second one added for the same floor, and is
    marked as the DM's. Nothing changes if any of the three is refused."""
    team = find_team(roster, name)
    if outcome is not None:
        _check_outcome(outcome)
    _check_crawlers(crawlers)
    if outcome is not None:
        team.outcome = outcome
        if outcome == "fatal":
            team.died_on = team.died_on or team.floor
        else:
            team.died_on = None
    if status is not None:
        team.status = status.strip()
    if crawlers is not None and crawlers != team.crawler_count:
        _resize_party(team, crawlers)
    fix = {"outcome": team.outcome, "status": team.status, "by_dm": True}
    if team.crawler_count:
        fix["crawlers"] = team.crawler_count
    if team.history and team.history[-1].get("floor") == team.floor:
        team.history[-1].update(fix)
    else:
        team.history.append({"floor": team.floor, "day": team.day, **fix})
    # A group killed, or cut down to fewer crawlers, may have taken someone off
    # the leaderboard with it.
    _settle_board(roster, team.floor, by_dm=True)
    return team


# -- the leaderboard ------------------------------------------------------------
#
# The Top Ten by ratings, from the first episode on Floor 4. Dealt once, on the
# first floor of a campaign deep enough to have one; after that it carries, and
# what changes it is the DM. A generated floor only adds one to everyone's
# multiplier, takes off whoever died with their group, and fills the empty places
# at the bottom with newcomers.

BOARD_SIZE = 10


def board(roster: Optional[CampaignRoster]) -> List[RankedCrawler]:
    """The Top Ten as it stands, rank 1 first."""
    if roster is None:
        return []
    return sorted((c for c in roster.leaderboard if c.rank), key=lambda c: c.rank)


def board_floor(roster: Optional[CampaignRoster]) -> Optional[int]:
    """The floor the leaderboard was last dealt on, which is the floor the DM's
    changes to it are recorded against. None before there is a leaderboard."""
    floors = [f for c in (roster.leaderboard if roster else []) for f in c.floors]
    return max(floors) if floors else None


def _log(c: RankedCrawler, floor: int, event: str, by_dm: bool = False) -> None:
    """Record a crawler coming onto the list or going off it, with the rank and
    multiplier they had at the time."""
    entry = {"floor": floor, "event": event, "rank": c.rank, "multiplier": c.multiplier}
    if by_dm:
        entry["by_dm"] = True
    c.history.append(entry)


def _on_floor(c: RankedCrawler, floor: int) -> None:
    """Count a floor towards the multiplier, once however often it is dealt."""
    if floor not in c.floors:
        c.floors.append(floor)
        c.floors.sort()


def _rerank(order: List[RankedCrawler], floor: int, by_dm: bool = False) -> None:
    """Hand out ranks 1-10 in this order; anyone past tenth falls off the list."""
    for i, c in enumerate(order):
        if i < BOARD_SIZE:
            c.rank = i + 1
        elif c.rank is not None:
            _log(c, floor, "fell off", by_dm)
            c.rank = None


def _taken_names(roster: CampaignRoster) -> set:
    # Group names too: a crawler called the same as a group is one lookup away
    # from editing the wrong thing.
    return ({c.name.lower() for c in roster.leaderboard}
            | {t.name.lower() for t in roster.teams})


def _crawler_name(rng, taken: set) -> str:
    """A name nobody in `taken` has, sharing no first name or surname with them
    either: two Wilhelminas on one Top Ten reads as the generator repeating
    itself, not as two people."""
    forms, weights = zip(*LEADERBOARD["name_forms"])
    # Only words from the name banks count: a handle such as "Fast Eddie Nwosu"
    # carries a surname, but two handles may both start with "The".
    bank = {w.lower() for w in CRAWLER_FIRST + CRAWLER_SURNAME}
    used = {w for n in taken for w in n.split() if w in bank}
    for _ in range(200):
        name = rng.choices(forms, weights=weights)[0].format(
            first=rng.choice(CRAWLER_FIRST), surname=rng.choice(CRAWLER_SURNAME),
            handle=rng.choice(CRAWLER_HANDLE))
        if name.lower() in taken or any(w in used for w in name.lower().split()):
            continue
        taken.add(name.lower())
        return name
    n = 2                                    # a bank long since spent; never in practice
    while f"{name} {n}".lower() in taken:
        n += 1
    taken.add(f"{name} {n}".lower())
    return f"{name} {n}"


def _stranger(rng, floor: int, taken: set) -> RankedCrawler:
    """A ranked crawler the party has never met: most of the Top Ten, in a
    dungeon this size, are people the party only ever sees on the feed."""
    klass = rng.choice(CRAWLER_CLASS)
    if floor >= CLASS_UPGRADE_FLOOR:
        klass = upgraded_class(klass)
    return RankedCrawler(name=_crawler_name(rng, taken), race=rng.choice(CRAWLER_RACE),
                         klass=klass)


def _group(roster: CampaignRoster, name: str) -> Optional[CrawlerTeam]:
    return next((t for t in roster.teams if t.name == name), None) if name else None


def _ranked_member(roster: CampaignRoster, c: RankedCrawler) -> Optional[dict]:
    """The crawler in their group that a ranked crawler is, or None if the group
    has lost them -- wiped out, or no longer counting anyone of their race. A race
    is permanent and no party holds two of one, so it is what identifies them."""
    team = _group(roster, c.team)
    if team is None or not team.alive:
        return None
    member = next((m for m in team.members if m["race"] == c.race), None)
    if member is None and is_us(team):
        # The party's crawlers are the players' to keep track of: one ranked from
        # it stays theirs while the party lives, whatever the roster counts.
        return {"race": c.race, "class": c.klass}
    return member


def _recruit(rng, roster: CampaignRoster, floor: int, taken: set,
             k: int) -> List[RankedCrawler]:
    """Up to k crawlers from groups reported on this floor, one per group, a group
    having a good floor likelier. Nobody who has been ranked before is picked
    again under a new name: coming back is the DM's call."""
    known = {(c.team, c.race) for c in roster.leaderboard if c.team}
    ranked_groups = {c.team for c in board(roster) if c.team}
    pool = []
    for t in roster.teams:
        if t.alive and t.floor == floor and t.name not in ranked_groups and not is_us(t):
            free = [m for m in t.members if (t.name, m["race"]) not in known]
            if free:
                pool.append((t, free))
    weights = [LEADERBOARD["outcome_weight"].get(t.outcome, 1) for t, _ in pool]
    picked = []
    for i in _weighted_sample(rng, weights, k):
        team, free = pool[i]
        m = rng.choice(free)
        picked.append(RankedCrawler(name=_crawler_name(rng, taken), race=m["race"],
                                    klass=m["class"], team=team.name))
    return picked


def _settle_board(roster: Optional[CampaignRoster], floor: int,
                  by_dm: bool = False) -> List[RankedCrawler]:
    """Take off the list, dead, anyone whose group has lost them, and close up the
    ranks behind them. Returns who died."""
    if roster is None:
        return []
    lost = [c for c in board(roster) if c.team and _ranked_member(roster, c) is None]
    for c in lost:
        _log(c, floor, "died", by_dm)
        c.died_on, c.rank = floor, None
    if lost:
        _rerank(board(roster), floor, by_dm)
    return lost


def _fill(rng, roster: CampaignRoster, floor: int) -> None:
    """Fill the empty places at the bottom of the list with crawlers new to it."""
    ranked = board(roster)
    empty = BOARD_SIZE - len(ranked)
    if empty <= 0:
        return
    taken = _taken_names(roster)
    share = LEADERBOARD["from_roster"] / BOARD_SIZE
    new = _recruit(rng, roster, floor, taken, sum(rng.random() < share for _ in range(empty)))
    new += [_stranger(rng, floor, taken) for _ in range(empty - len(new))]
    for c in new:
        c.floors = [floor]
    roster.leaderboard.extend(new)
    _rerank(ranked + new, floor)
    for c in new:
        _log(c, floor, "entered")


def build_leaderboard(roster: CampaignRoster, seed: int, floor: int) -> None:
    """Deal the leaderboard, or carry it onto this floor.

    The first floor of a campaign from Floor 4 down deals a fresh Top Ten: a few
    crawlers from groups the party has met, the rest strangers. A list first dealt
    deeper than Floor 4 has been running since then, so its crawlers arrive with
    multipliers to match. On every later floor, each crawler still ranked has
    reached it, so their multiplier goes up by one -- and then anyone whose group
    the floor's report wiped out, or who is no longer in their group, dies with
    their bounty claimed. Empty places at the bottom go to newcomers. Ranks are
    otherwise left as they were: moving people up and down is the DM's."""
    if floor < LEADERBOARD["first_floor"]:
        return
    rng = random.Random(f"leaderboard|{seed}|{floor}")
    if roster.leaderboard:
        for c in board(roster):
            _on_floor(c, floor)
            member = _ranked_member(roster, c)
            if member:
                c.klass = member["class"]
            elif not c.team and floor >= CLASS_UPGRADE_FLOOR:
                c.klass = upgraded_class(c.klass)
        _settle_board(roster, floor)
        _fill(rng, roster, floor)
        return
    taken = _taken_names(roster)
    order = _recruit(rng, roster, floor, taken, LEADERBOARD["from_roster"])
    order += [_stranger(rng, floor, taken) for _ in range(BOARD_SIZE - len(order))]
    rng.shuffle(order)
    longest = floor - LEADERBOARD["first_floor"] + 1
    for c in order:
        c.floors = [floor]
        c.bonus = rng.randint(1, longest) - 1
    roster.leaderboard.extend(order)
    _rerank(order, floor)
    for c in order:
        _log(c, floor, "entered")


def floor_board(roster: CampaignRoster) -> List[RankedCrawler]:
    """The list as it stands, as copies: a result handed back for one floor should
    not change when the campaign moves on."""
    return [replace(c, floors=list(c.floors), history=[dict(e) for e in c.history])
            for c in board(roster)]


def board_news(roster: CampaignRoster, floor: int) -> List[Tuple[RankedCrawler, dict]]:
    """What changed on the list since the last floor's write-up: this floor's
    comings and goings, and whatever the DM changed after the last floor was
    generated. Nothing for the floor a list is first dealt on -- everyone on it
    is new."""
    floors = sorted({f for c in roster.leaderboard for f in c.floors})
    if not floors or floors[0] >= floor:
        return []
    before = max(f for f in floors if f < floor)
    order = {"died": 0, "fell off": 1, "revived": 2, "returned": 3, "entered": 4}
    news = [(c, e) for c in roster.leaderboard for e in c.history
            if e["floor"] == floor or (e.get("by_dm") and e["floor"] == before)]
    news.sort(key=lambda ce: (order.get(ce[1]["event"], 9), ce[1].get("rank") or 99))
    return news


def find_ranked(roster: CampaignRoster, name: str) -> RankedCrawler:
    """Anyone ever on the leaderboard, by name, matched as find_team matches."""
    if roster is None or not roster.leaderboard:
        raise MapgenError("nobody has been on the leaderboard yet")
    wanted = name.strip().lower()
    exact = [c for c in roster.leaderboard if c.name.lower() == wanted]
    matches = exact or [c for c in roster.leaderboard if wanted in c.name.lower()]
    if not matches:
        raise MapgenError(f"nobody called {name!r} has been on the leaderboard")
    if len(matches) > 1:
        raise MapgenError(f"{name!r} matches more than one crawler: "
                          + ", ".join(c.name for c in matches))
    return matches[0]


def _edit_floor(roster: CampaignRoster) -> int:
    floor = board_floor(roster)
    if floor is None:
        raise MapgenError(f"there is no leaderboard yet: it starts on Floor "
                          f"{LEADERBOARD['first_floor']}, so generate that floor or "
                          f"deeper in this campaign first")
    return floor


def _check_multiplier(multiplier) -> None:
    if not isinstance(multiplier, int) or isinstance(multiplier, bool) or multiplier < 1:
        raise MapgenError(f"a multiplier is a whole number, 1 or more (got {multiplier!r})")


def place_on_board(roster: CampaignRoster, name: str, rank: int, *, race: str = "",
                   klass: str = "", team: str = "",
                   multiplier: Optional[int] = None) -> RankedCrawler:
    """Put a crawler on the list at a rank.

    One already on it moves there. One who fell off comes back, keeping their
    multiplier, and this floor counts towards it. A name the leaderboard has
    never had is added -- the party's own crawlers included. Everyone from that
    rank down moves one place, and whoever is pushed past tenth falls off.

    A crawler from a group on the roster needs their race, and it has to be the
    race of someone in that group: that is how the generator tells, later, that
    the group has lost them. Their class is then taken from the group."""
    floor = _edit_floor(roster)
    if isinstance(rank, bool) or not isinstance(rank, int) or not 1 <= rank <= BOARD_SIZE:
        raise MapgenError(f"a rank is 1 to {BOARD_SIZE} (got {rank!r})")
    if multiplier is not None:
        _check_multiplier(multiplier)
    clean = name.strip()
    if not clean:
        raise MapgenError("a crawler needs a name")
    c = next((x for x in roster.leaderboard if x.name.lower() == clean.lower()), None)
    if c is not None and not c.alive:
        raise MapgenError(f"{c.name} died on floor {c.died_on}; bring them back first")
    event = None
    if c is None:
        if clean.lower() in {t.name.lower() for t in roster.teams}:
            raise MapgenError(f"{clean!r} is a group's name; a ranked crawler is one person")
        group = None
        if team.strip():
            group = next((t for t in roster.teams
                          if t.name.lower() == team.strip().lower()), None)
            if group is None:
                raise MapgenError(f"no group called {team!r} on the roster")
            if not group.alive:
                raise MapgenError(f"{group.name} died on floor {group.died_on}")
            member = next((m for m in group.members
                           if m["race"].lower() == race.strip().lower()), None)
            if member is None and is_us(group):
                member = {"race": race.strip(), "class": klass.strip()}
            if member is None:
                there = ", ".join(f"{m['race']} {m['class']}" for m in group.members)
                raise MapgenError(f"{group.name} has nobody of the race {race!r}"
                                  + (f"; it has {there}" if there else
                                     "; it has no crawlers dealt yet"))
            race, klass = member["race"], member["class"]
        c = RankedCrawler(name=clean, race=race.strip(), klass=klass.strip(),
                          team=group.name if group else "", added=True)
        roster.leaderboard.append(c)
        event = "entered"
    elif c.rank is None:
        event = "returned"
    order = [x for x in board(roster) if x is not c]
    order.insert(rank - 1, c)
    _rerank(order, floor, by_dm=True)
    _on_floor(c, floor)
    if multiplier is not None:
        c.bonus = multiplier - len(c.floors)
    if event:
        _log(c, floor, event, by_dm=True)
    return c


def drop_from_board(roster: CampaignRoster, name: str, *,
                    died: bool = False) -> RankedCrawler:
    """Take a crawler off the list, and close up the ranks behind them.

    With died, they were killed -- the bounty is claimed -- and their group loses
    them too, dying with them if they were its last crawler."""
    floor = _edit_floor(roster)
    c = find_ranked(roster, name)
    if not c.alive:
        raise MapgenError(f"{c.name} already died, on floor {c.died_on}")
    if c.rank is None and not died:
        raise MapgenError(f"{c.name} is not on the list")
    _log(c, floor, "died" if died else "fell off", by_dm=True)
    c.rank = None
    if died:
        c.died_on = floor
        team, member = _group(roster, c.team), _ranked_member(roster, c)
        # The party's losses are the table's to record, as its fate is.
        if member is not None and not is_us(team):
            if len(team.members) > 1:
                team.members.remove(member)
                set_status(roster, team.name)
            else:
                set_status(roster, team.name, outcome="fatal")
    _rerank(board(roster), floor, by_dm=True)
    return c


def revive_ranked(roster: CampaignRoster, name: str) -> RankedCrawler:
    """Undo a death. They come back off the list -- put them back on with
    place_on_board -- and a living group that lost them has them again."""
    floor = _edit_floor(roster)
    c = find_ranked(roster, name)
    if c.alive:
        raise MapgenError(f"{c.name} is not dead")
    c.died_on = None
    _log(c, floor, "revived", by_dm=True)
    team = _group(roster, c.team)
    if team is not None and team.alive and _ranked_member(roster, c) is None:
        team.members.append({"race": c.race, "class": c.klass})
        set_status(roster, team.name)
    return c


def set_multiplier(roster: CampaignRoster, name: str, multiplier: int) -> RankedCrawler:
    """Set a crawler's multiplier. It still goes up by one for each later floor
    they spend on the list, and is kept if they are off it."""
    _check_multiplier(multiplier)
    c = find_ranked(roster, name)
    c.bonus = multiplier - len(c.floors)
    return c


def ranked_label(c: RankedCrawler) -> str:
    """Who a ranked crawler is, after their name: "a Gnome Necromancer, with
    Team Thistle"."""
    what = " ".join(x for x in (c.race, c.klass) if x)
    who = f"{_article(what)} {what}" if what else ""
    if c.team:
        who = f"{who}, with {c.team}" if who else f"with {c.team}"
    return who


_EVENT_WORDS = {"entered": "came onto the list", "fell off": "fell off",
                "returned": "came back", "died": "died", "revived": "was brought back"}


def ranked_story(c: RankedCrawler) -> str:
    """Their time on the list in a line: "came onto the list on floor 4 at rank 3;
    fell off on floor 6; came back on floor 7 at rank 9 (x3)"."""
    parts = []
    for e in c.history:
        bit = f"{_EVENT_WORDS.get(e['event'], e['event'])} on floor {e['floor']}"
        if e["event"] in ("entered", "returned") and e.get("rank"):
            bit += f" at rank {e['rank']}"
        if e["event"] in ("returned", "died") or (e["event"] == "entered"
                                                  and e.get("multiplier", 1) > 1):
            bit += f" (x{e.get('multiplier', 1)})"
        parts.append(bit)
    return "; ".join(parts)


def leaderboard_section(fl) -> List[str]:
    """The Top Ten for a floor from 4 down, with what changed since the last one."""
    ranked = getattr(fl, "leaderboard", None)
    if not ranked:
        return []
    o = ["### The Leaderboard", "",
         "The Top Ten by ratings, as this floor's first episode has them. A crawler's "
         "bounty is the figure for their rank times their multiplier, which goes up by "
         "one for every floor they spend on the list and is remembered if they drop "
         "off and come back.", "",
         "| Rank | Crawler | Multiplier | Bounty |", "| --- | --- | --- | --- |"]
    for c in ranked:
        who = ranked_label(c)
        o.append(f"| {c.rank} | **{c.name}**{' — ' + who if who else ''} | "
                 f"x{c.multiplier} | {c.bounty:,} gold |")
    o.append("")
    news = getattr(fl, "board_news", None)
    if news:
        o += ["Since the last floor:", ""]
        for c, e in news:
            if e["event"] == "died":
                gold = bounty_for(e["rank"], e["multiplier"]) if e.get("rank") else 0
                line = (f"**{c.name}** died" + (f" at rank {e['rank']}; a bounty of "
                                                f"{gold:,} gold was claimed" if gold else ""))
            elif e["event"] == "fell off":
                line = f"**{c.name}** fell off the list"
            elif e["event"] == "returned":
                line = (f"**{c.name}** is back, at rank {e['rank']}, keeping their "
                        f"multiplier (x{e['multiplier']})")
            elif e["event"] == "revived":
                line = f"**{c.name}** is alive after all"
            else:
                line = f"**{c.name}** is new to the list, at rank {e['rank']}"
            o.append(f"- {line}.")
        o.append("")
    o += [f"- {rule}" for rule in LEADERBOARD["rules"]]
    o.append("")
    return o


def _set_standing(roster: CampaignRoster, name: str, standing: str) -> str:
    team = set_standing(roster, name, standing)
    return standing_note(team)


def standing_note(team: CrawlerTeam) -> str:
    """What a change of standing did, in a sentence."""
    if is_us(team):
        return (f"{team.name} is the players' own group: it comes to every floor, and "
                f"the generator deals it no report and no fate")
    note = ("" if team.disposition in disposition_labels()
            else " (no reaction text for that one)")
    return f"{team.name} now stands {team.disposition} with the party{note}"


def floor_teams(roster: CampaignRoster, floor: int) -> List[CrawlerTeam]:
    """The teams reported on one floor, in the order they should be read.

    Snapshots, not the roster's own objects: the roster goes on being dealt on
    later floors, and a result handed back for floor 1 should still describe floor
    1 after floor 2 has been generated from the same campaign."""
    teams = [t for t in roster.teams if t.floor == floor and t.history and not is_us(t)]
    teams.sort(key=lambda t: (t.day is None, t.day or 0, t.name))
    # The member dicts are copied too, not just the list: floor 6 upgrades classes
    # in place, and a floor 3 result should still show the floor 3 classes.
    return [replace(t, history=list(t.history),
                    members=[dict(m) for m in t.members]) for t in teams]


@dataclass
class GenResult:
    floor: object                   # the FloorN dataclass for the floor generated
    number: int                     # which floor was asked for
    size: str
    seed: int
    markdown: str
    svgs: List[Tuple[str, str]]     # (filename suffix, SVG source); "" is the main map
    roster: Optional["CampaignRoster"] = None   # the campaign, updated by this floor
    boss_stairs: bool = True        # floors 1-2: whether the map marks boss-chamber stairwells

    def basename(self) -> str:
        """The stem the CLI names saved files with."""
        return f"floor{self.number}_{self.size}_seed{self.seed}"


def generate(floor: int = 1, size: str = "medium", seed: Optional[int] = None, *,
             scaling: str = "distance", days: Optional[int] = None,
             boss_stairs: bool = True, stair_chance: float = 1.0,
             borough_boss_rate: float = 1.0, region: Optional[str] = None,
             place: Optional[str] = None, phase2: Optional[str] = None,
             phase3: Optional[str] = None, crew: Optional[int] = None,
             warlords: str = "canon", wildcard: bool = False,
             winner: Optional[str] = None, runner_up: Optional[str] = None,
             vehicle: Optional[str] = None, party: int = 2,
             images: bool = True,
             roster: Optional[CampaignRoster] = None) -> GenResult:
    """Build one floor and render it. Raises MapgenError on a bad option combination.

    Pass images=False to skip SVG rendering when only the Markdown is wanted -- on the
    biggest floor 1-2 sizes that is hundreds of room maps and by far the slow part.

    Pass a roster to continue a campaign: teams still alive carry onto this floor with
    their name, origin and standing intact, and are dealt a fresh fate here. The roster
    that comes back on the result has been updated and is the one to save.

    Pass crew, the level of the crew's highest crawler as they arrive, to move
    every level on the floor by its difference from the level the floor is
    written for (crew_base). Nothing else about the floor changes."""
    if floor not in FLOORS:
        raise MapgenError(f"floor must be one of {', '.join(map(str, FLOORS))} (got {floor})")
    if size not in SIZE_CFG:
        raise MapgenError(f"size must be one of {', '.join(SIZE_CFG)} (got {size!r})")
    if size in BIG_SIZES and floor not in (1, 2):
        raise MapgenError(f"size {size} is floor 1-2 only (got floor {floor})")
    if not 0.0 <= stair_chance <= 1.0:
        raise MapgenError("stair chance must be between 0 and 1")
    if not 0.0 <= borough_boss_rate <= 1.0:
        raise MapgenError("borough boss rate must be between 0 and 1")

    if crew is not None:
        if crew_base(floor) is None:
            raise MapgenError(f"floor {floor} has no mob levels for a crew's level to move")
        if not 1 <= crew <= 999:
            raise MapgenError(f"crew level must be from 1 to 999 (got {crew})")

    if seed is None:
        seed = random.randrange(1_000_000)

    with crew_levels(floor, crew) as moved:
        if floor == 11:
            fl = Generator11(size, seed).build()
        elif floor == 10:
            fl = Generator10(size, seed, vehicle, party).build()
        elif floor == 9:
            fl = Generator9(size, seed, days, warlords, wildcard, winner, runner_up).build()
        elif floor == 8:
            fl = Generator8(size, seed, days, region, place).build()
        elif floor == 7:
            fl = Generator7(size, seed, days).build()
        elif floor == 6:
            fl = Generator6(size, scaling, seed, days).build()
        elif floor == 5:
            fl = Generator5(size, seed, days).build()
        elif floor == 4:
            fl = Generator4(size, seed, days).build()
        elif floor == 3:
            fl = Generator3(size, scaling, seed, days).build()
        else:
            fl = Generator(floor, size, scaling, seed, days, boss_stairs,
                           stair_chance, borough_boss_rate).build()
        if crew is not None:
            if floor == 4 and moved:
                # Its ghouls and suppliers are rows of the bank: the floor keeps
                # its own, at the levels they were dealt.
                fl = copy.deepcopy(fl)
            fl.crew_level = crew
        if floor in (3, 6):
            add_mayors(fl)
            add_outskirts(fl)
            add_roaming(fl)
        if floor == 6:
            add_hunters(fl)
        if floor == 8:
            add_creatures(fl)
            add_race_home(fl)
            add_phase2(fl, phase2)
            add_no_key(fl, phase3)
            add_safe_rooms8(fl)
            add_totem_traits(fl)
        if floor == 7:
            add_pursuer(fl)

        # Other crawlers are dealt on their own rng stream, after the floor is
        # built, so every floor can carry a campaign roster through one code path
        # and changing how teams are dealt cannot shift the floor's own rolls.
        roster = build_crawler_teams(fl, size, seed, floor, roster)
        # After the teams, which it reads: a ranked crawler whose group this floor
        # wiped out dies with it.
        build_leaderboard(roster, seed, floor)
        fl.other_crawlers = floor_teams(roster, floor)
        fl.leaderboard = floor_board(roster)
        fl.board_news = [(replace(c, history=[]), dict(e)) for c, e in board_news(roster, floor)]
        text = _render_floor(fl, floor)

        svgs = floor_svgs(fl, boss_stairs) if images else []
    return GenResult(floor=fl, number=floor, size=size, seed=seed, markdown=text,
                     svgs=svgs, roster=roster, boss_stairs=boss_stairs)


def regenerate_rooms(path: str, label: Optional[str] = None, floor: int = 1, *,
                     size: str = "medium", scaling: str = "distance",
                     seed: Optional[int] = None, days: Optional[int] = None,
                     boss_stairs: bool = True) -> Tuple[Neighborhood, GenResult]:
    """Re-roll just the room detail of one already-generated floor 1-2 neighborhood,
    parsed back out of a Markdown file this script wrote. Returns the neighborhood
    alongside a GenResult carrying its room text and map."""
    if floor not in (1, 2):
        raise MapgenError("room regeneration only supports floor 1 or 2 neighborhoods")
    if seed is None:
        seed = random.randrange(1_000_000)
    try:
        with open(path, encoding="utf-8") as f:
            raw = f.read()
    except OSError as e:
        raise MapgenError(f"could not read {path}: {e}")

    block = _extract_neighborhood_block(raw, label)
    nb = parse_neighborhood_block(block)
    crossings, chambers = parse_room_ways(block)
    gen = Generator(floor, size, scaling, seed, days, boss_stairs)
    nb.rooms, nb.corridor_encounters = gen.make_rooms(nb, MORDECAI_FORMS.get(str(floor), "a local guildmaster"))
    # The ways out the old rooms had, kept: placed from a stream of their own.
    fake_fl, moved = keep_ways(nb, crossings, chambers,
                               random.Random(f"floor{floor}|{seed}|ways|{nb.label}"))
    fake_fl.number, fake_fl.seed = floor, seed
    result = GenResult(floor=fake_fl, number=floor, size=size, seed=seed,
                       markdown=render_rooms_only(nb, fake_fl, moved),
                       svgs=[(f"_room_{nb.label}", render_room_svg(nb, fake_fl))])
    return nb, result


# ===========================================================================
# FLOOR FILES
# A generated floor saved as data, so it can be edited and drawn again. The
# Markdown and the maps are both drawn from the floor's dataclasses, so a floor
# written out as JSON and read back draws exactly the same write-up and maps --
# and an edited one draws its edits into both. This is the file to change, not
# the Markdown: there is no reading a write-up back into a floor.
# ===========================================================================

FLOOR_FILE_FORMAT = "dcc-mapgen-floor"
FLOOR_FILE_VERSION = 1
FLOOR_FILE_SUFFIX = ".floor.json"
# What a floor that cannot be drawn fails with: a hand edit that left a value of
# the wrong kind, or took away something a renderer looks for (StopIteration).
_DRAW_ERRORS = (TypeError, ValueError, KeyError, AttributeError, IndexError, StopIteration,
                ZeroDivisionError)

_HINTS: Dict[type, dict] = {}


def _hints(cls: type) -> dict:
    """A dataclass's field types, resolved once. A class whose annotations will
    not resolve is read without them: its tuples are tagged, and nothing is
    type-checked, but it still saves and loads."""
    if cls not in _HINTS:
        try:
            _HINTS[cls] = get_type_hints(cls)
        except (NameError, TypeError):
            _HINTS[cls] = {}
    return _HINTS[cls]


def _bare(tp):
    """Optional[X] is X."""
    if get_origin(tp) is Union:
        inner = [a for a in get_args(tp) if a is not type(None)]
        if len(inner) == 1:
            return inner[0]
    return tp


def _inner(tp, i: int = 0):
    """The type of an element of a typed list, tuple or dict, where it says."""
    tp = _bare(tp)
    origin, args = get_origin(tp), get_args(tp)
    if origin is list and args:
        return args[0]
    if origin is tuple and args:
        if len(args) == 2 and args[1] is Ellipsis:
            return args[0]
        return args[i] if i < len(args) else None
    if origin is dict and len(args) == 2:
        return args[1]
    return None


def _says_tuple(tp) -> bool:
    return get_origin(_bare(tp)) is tuple


def _to_data(v, tp=None):
    """A floor as plain JSON. Every object is tagged with its class, so a list
    that mixes settlements and regions comes back as both. A tuple the class
    declares as one is a plain list -- [25, 31], not {"__tuple__": [25, 31]} --
    which keeps a hand-edited file readable; any other tuple says so."""
    if is_dataclass(v) and not isinstance(v, type):
        hints = _hints(type(v))
        out = {"__type__": type(v).__name__}
        for k, x in vars(v).items():     # fields, and anything set on it after
            out[k] = _to_data(x, hints.get(k))
        return out
    if isinstance(v, tuple):
        items = [_to_data(x, _inner(tp, i)) for i, x in enumerate(v)]
        return items if _says_tuple(tp) else {"__tuple__": items}
    if isinstance(v, list):
        return [_to_data(x, _inner(tp)) for x in v]
    if isinstance(v, dict):
        if all(isinstance(k, str) and not k.startswith("__") for k in v):
            return {k: _to_data(x, _inner(tp)) for k, x in v.items()}
        return {"__dict__": [[_to_data(k), _to_data(x, _inner(tp))] for k, x in v.items()]}
    if isinstance(v, (set, frozenset)):
        return {"__set__": sorted((_to_data(x) for x in v), key=repr)}
    if v is None or isinstance(v, (str, int, float, bool)):
        return v
    raise MapgenError(f"a floor holds a {type(v).__name__}, which a floor file cannot keep")


_PLAIN = {int: "a whole number", float: "a number", str: "text", bool: "true or false"}


def _from_data(v, tp=None, where: str = "data"):
    """Read _to_data's JSON back. Only this module's dataclasses can be named, so
    a file passed around online can build a floor and nothing else. A hand edit
    that puts the wrong kind of value in a field says which field."""
    want = _bare(tp)
    if want in _PLAIN and v is not None:
        ok = (isinstance(v, bool) if want is bool else
              isinstance(v, (int, float)) and not isinstance(v, bool) if want is float else
              isinstance(v, want) and not isinstance(v, bool))
        if not ok:
            raise MapgenError(f"{where} should be {_PLAIN[want]}, not {json.dumps(v)}")
    if isinstance(v, list):
        items = [_from_data(x, _inner(tp, i), f"{where}[{i}]") for i, x in enumerate(v)]
        return tuple(items) if _says_tuple(tp) else items
    if not isinstance(v, dict):
        return v
    if "__tuple__" in v:
        return tuple(_from_data(x, None, f"{where}[{i}]") for i, x in enumerate(v["__tuple__"]))
    if "__set__" in v:
        return {_from_data(x, None, where) for x in v["__set__"]}
    if "__dict__" in v:
        return {_from_data(k, None, where): _from_data(x, _inner(tp), f"{where}[{k!r}]")
                for k, x in v["__dict__"]}
    if "__type__" not in v:
        return {k: _from_data(x, _inner(tp), f"{where}.{k}") for k, x in v.items()}
    name = v["__type__"]
    cls = globals().get(name)
    if not (isinstance(cls, type) and is_dataclass(cls) and cls.__module__ == __name__):
        raise MapgenError(f"{where} is a {name!r}, which is not part of a floor")
    hints, init = _hints(cls), {f.name for f in fields(cls) if f.init}
    needed = [f.name for f in fields(cls) if f.init and f.default is MISSING
              and f.default_factory is MISSING and f.name not in v]
    if needed:
        raise MapgenError(f"{where} (a {name}) needs " +
                          ", ".join(json.dumps(n) for n in needed))
    values = {k: _from_data(x, hints.get(k), f"{where}.{k}")
              for k, x in v.items() if k != "__type__"}
    obj = cls(**{k: x for k, x in values.items() if k in init})
    for k, x in values.items():
        if k not in init:
            setattr(obj, k, x)
    return obj


def floor_file_data(res: GenResult) -> dict:
    """A generated floor as a floor file's contents."""
    return {
        "format": FLOOR_FILE_FORMAT,
        "version": FLOOR_FILE_VERSION,
        "about": ("A DCC Mapgen floor. Change any value -- a name, a level, a "
                  "description -- then open this file in the app, or run "
                  "dcc_mapgen.py --from on it, to draw the write-up and maps again "
                  "with your changes."),
        "floor": res.number, "size": res.size, "seed": res.seed,
        "boss_stairs": res.boss_stairs,
        "data": _to_data(res.floor),
    }


def _floor_json(v, depth: int = 0) -> str:
    """JSON laid out for editing by hand: one value a line, except that a short
    list of plain values -- a level range, a pair of room ids -- stays on one."""
    pad, inner = " " * depth, " " * (depth + 1)
    if isinstance(v, dict):
        if not v:
            return "{}"
        rows = [f"{inner}{json.dumps(k, ensure_ascii=False)}: {_floor_json(x, depth + 1)}"
                for k, x in v.items()]
        return "{\n" + ",\n".join(rows) + f"\n{pad}}}"
    if isinstance(v, list):
        if not v:
            return "[]"
        flat = json.dumps(v, ensure_ascii=False)
        if not any(isinstance(x, (dict, list)) for x in v) and len(flat) <= 80:
            return flat
        return "[\n" + ",\n".join(f"{inner}{_floor_json(x, depth + 1)}" for x in v) + f"\n{pad}]"
    return json.dumps(v, ensure_ascii=False)


def save_floor_file(res: GenResult, path: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        f.write(_floor_json(floor_file_data(res)) + "\n")


def render_floor_data(data: dict, where: str = "the floor file") -> GenResult:
    """Draw a floor file's contents: the write-up and every map, from the floor
    as it stands in the file, edits and all."""
    if not isinstance(data, dict) or data.get("format") != FLOOR_FILE_FORMAT:
        raise MapgenError(f"{where} is not a DCC Mapgen floor file")
    version = data.get("version")
    if not isinstance(version, int) or version > FLOOR_FILE_VERSION:
        raise MapgenError(f"{where} was made by a newer DCC Mapgen (floor file version "
                          f"{version}); this one reads up to {FLOOR_FILE_VERSION}")
    try:
        number, size, seed = int(data["floor"]), str(data["size"]), int(data["seed"])
        tree = data["data"]
    except (KeyError, TypeError, ValueError) as e:
        raise MapgenError(f"{where} is missing its floor, size, seed or data ({e})")
    if number not in FLOORS:
        raise MapgenError(f"{where} says floor {number}, which this generator does not make")
    try:
        fl = _from_data(tree)
    except MapgenError as e:
        raise MapgenError(f"{where}: {e}")
    with crew_levels(number, getattr(fl, "crew_level", None)):
        if number in (3, 6) and isinstance(getattr(fl, "cells", None), list):
            add_mayors(fl)              # a file saved before settlements had mayors,
            add_outskirts(fl)           # outskirts,
            add_roaming(fl)             # or bosses a range to roam
        if number == 6 and isinstance(getattr(fl, "hunters", None), list):
            add_hunters(fl)             # or before hunter parties had members
        if number == 8 and isinstance(getattr(fl, "zones", None), list):
            add_creatures(fl)           # or before Floor 8's cards had rarities,
            add_race_home(fl)           # or before Phase 3,
            add_phase2(fl)              # or before Phase 2 had a region of its own,
            add_no_key(fl)              # a squad without a key had one to go to,
            add_safe_rooms8(fl)         # the floor said where its safe rooms are,
            add_totem_traits(fl)        # or its cards had bonds and personalities
        if number == 7 and isinstance(getattr(fl, "hubs", None), list):
            add_pursuer(fl)             # or before Floor 7 had a pursuer
    boss_stairs = bool(data.get("boss_stairs", True))
    try:
        text = _render_floor(fl, number)
        svgs = floor_svgs(fl, boss_stairs)
    except _DRAW_ERRORS as e:
        raise MapgenError(f"{where} has a value the generator cannot draw ({type(e).__name__}: "
                          f"{e}). Check anything you changed by hand.")
    return GenResult(floor=fl, number=number, size=size, seed=seed, markdown=text,
                     svgs=svgs, roster=None, boss_stairs=boss_stairs)


def redraw_floor(res: GenResult) -> GenResult:
    """Draw a floor again after it has been changed in place: the same result,
    with the write-up and maps drawn from the floor as it stands now."""
    settle_floor8(res.floor)        # a changed pick of region deals that region again
    try:
        text = _render_floor(res.floor, res.number)
        svgs = floor_svgs(res.floor, res.boss_stairs)
    except _DRAW_ERRORS as e:
        raise MapgenError(f"the generator cannot draw that ({type(e).__name__}: {e})")
    return replace(res, markdown=text, svgs=svgs)


# ===========================================================================
# EDITING A FLOOR
# What the desktop app's edit panel shows and changes, for every floor alike.
# A part (a dataclass, or a dict of values) has fields -- its text, numbers,
# switches and short lists -- and children: the parts and lists of parts it
# holds. A list of plain rows (a quest's three columns, a corridor's two rooms)
# is a group whose rows edit by position. Everything is reached by its path
# from the floor, the same keys a floor file uses.
# ===========================================================================

# The campaign's record on this floor: edited in the Campaign and Leaderboard
# tabs, where a change carries to the next floor.
EDIT_HIDDEN = {"other_crawlers", "leaderboard", "board_news", "history"}
# Shown but not editable: what ties a floor's parts together or lays out its map.
# A neighborhood's letter is in every one of its rooms' ids; a station's number,
# a line's colour and a quadrant's name are how the rest of the floor finds them.
EDIT_LOCKED = {"idx", "row", "col", "label", "id", "connects_to", "number", "transfer_to",
               "kind", "wedge", "ring", "slot", "seed", "size", "spawn", "distance",
               "is_entry", "color", "hex", "region_label", "home", "tier", "grid",
               "wedges", "deckmasters", "floor", "first_seen", "suggested_start",
               "borough", "city", "zone", "crew_level"}
EDIT_LOCKED_IN = {("Quadrant", "name"),
                  # A line's yard letter is how it finds its yard; the thorn wall's
                  # side, its schedule; a Floor 8 zone's stairwell, key and vending
                  # machine are markers the floor looks for, one of each.
                  ("RailLine", "yard"), ("Floor6", "thorn_side"),
                  ("Zone8", "stairwell"), ("Zone8", "key"), ("Zone8", "vending"),
                  # What a Floor 8 squad is offered is dealt; its choice is the DM's.
                  # A region's place and folklore are what its zones were dealt from.
                  ("Assault", "options"), ("NoKey", "options"), ("NoKey", "door"),
                  ("Region8", "place"), ("Region8", "archetype"),
                  ("KeyHolder", "stairwell"),
                  # One team on Floor 9 is the party's, and one holds King's Point.
                  ("Team", "is_party_team"), ("Team", "kings_point"),
                  # A Floor 7 tube's threat and where it comes out, and the course's shape.
                  ("Tube", "threat"), ("Tube", "to"), ("Hub", "leg"),
                  ("Floor7", "choices"), ("Floor7", "times")}
# Rows whose leading cells are links, by the group they are in: a corridor runs
# between two rooms, a named train stops at a line and a station, a Floor 9
# stairwell sits in a team's slot, a crossing joins a room to one next door, and
# a chamber way leads from a room to a boss's chamber at one of its corners.
EDIT_LOCKED_CELLS = {"corridor_encounters": {0, 1}, "stops": {0, 1}, "stairs": {0},
                     "crossings": {0, 1}, "chamber_ways": {0, 1, 2}}


@dataclass
class EditField:
    """One editable value of a part, as the edit panel shows it."""
    key: object              # the attribute, dict key or position it is under
    label: str
    kind: str                # text | long | int | float | bool | lines | list
    value: object
    locked: bool = False
    optional: bool = False   # blank means none


def _scalar(v) -> bool:
    return v is None or isinstance(v, (str, int, float, bool))


def _row(v) -> bool:
    return isinstance(v, (list, tuple)) and all(_scalar(x) for x in v)


def _part(v) -> bool:
    return (is_dataclass(v) and not isinstance(v, type)) or isinstance(v, dict)


def _edit_items(v):
    if is_dataclass(v) and not isinstance(v, type):
        return list(vars(v).items())
    if isinstance(v, dict):
        return list(v.items())
    return list(enumerate(v))


def _human(key) -> str:
    if isinstance(key, int):
        return str(key + 1)
    return str(key).replace("_", " ").strip().capitalize()


def _kind_name(v) -> str:
    """ "RailLine" is "Rail line"; "Zone8" is "Zone"."""
    words = re.findall(r"[A-Z][a-z]*", type(v).__name__)
    return " ".join([words[0]] + [w.lower() for w in words[1:]]) if words else type(v).__name__


def edit_label(v, key=None) -> str:
    """What the edit panel calls a part, a group or a row."""
    if is_dataclass(v) and not isinstance(v, type):
        ids = [str(getattr(v, k)) for k in ("label", "id", "number", "slot")
               if _scalar(getattr(v, k, None)) and getattr(v, k, None) is not None]
        if isinstance(getattr(v, "adj", None), str) and isinstance(getattr(v, "noun", None), str):
            name = f"{v.adj} {v.noun}"
        else:
            name = next((getattr(v, k) for k in ("name", "title", "leader", "theme", "color")
                         if isinstance(getattr(v, k, None), str) and getattr(v, k)), "")
        head = " ".join([_kind_name(v)] + ids[:1])
        return f"{head} — {name[:48]}" if name else head
    if isinstance(v, dict):
        name = next((str(v[k]) for k in ("name", "title", "label") if _scalar(v.get(k))
                     and v.get(k)), "")
        num = v.get("number")
        head = _human(key) if isinstance(key, str) else "Item"
        if _scalar(num) and num is not None:
            head = f"{head} {num}" if isinstance(key, str) else f"No. {num}"
        return f"{head} — {name[:48]}" if name else head
    if _row(v):
        bits = [str(x)[:28] for x in v if x not in (None, "")][:2]
        return f"{_human(key)}. " + " · ".join(bits) if isinstance(key, int) else _human(key)
    return f"{_human(key)} ({len(v)})"


def edit_children(v) -> list:
    """(key, label) for what a part or group holds that is a node of its own."""
    out = []
    for key, x in _edit_items(v):
        if key in EDIT_HIDDEN:
            continue
        if _part(x):
            out.append((key, edit_label(x, key)))
        elif isinstance(x, (list, tuple)) and x and not _row(x):
            out.append((key, edit_label(x, key)))
        elif not _part(v) and _row(x):               # a row in a group
            out.append((key, edit_label(x, key)))
    return out


def _holds_parts(hint) -> bool:
    """Whether a field's type says it holds a part, or parts: an empty one of
    those is a part missing, not a blank to type into."""
    hint = _bare(hint)
    if isinstance(hint, type) and is_dataclass(hint):
        return True
    return get_origin(hint) in (list, tuple, dict) and not all(
        a in (str, int, float, bool, type(None), Ellipsis) for a in get_args(hint))


def edit_fields(v, group=None) -> List[EditField]:
    """The values of a part, or the cells of a row, that the panel edits. For a
    row, group is the key of the list it is in, which says which cells link."""
    cls = type(v).__name__
    hints = _hints(type(v)) if is_dataclass(v) else {}
    out = []
    for key, x in _edit_items(v):
        if key in EDIT_HIDDEN:
            continue
        if not (_scalar(x) or (_part(v) and _row(x))):
            continue
        if isinstance(key, str) and _holds_parts(hints.get(key)):
            continue
        hint = _bare(hints.get(key)) if isinstance(key, str) else None
        optional = x is None or (key in hints and get_origin(hints[key]) is Union)
        locked = ((isinstance(key, str) and key in EDIT_LOCKED)
                  or (cls, key) in EDIT_LOCKED_IN
                  or (not _part(v) and key in EDIT_LOCKED_CELLS.get(group, ()))
                  # A dict says nothing of what an empty value would hold: a Floor 4
                  # ghoul station's "merged" is empty at four stations and a boss
                  # at the fifth.
                  or (isinstance(v, dict) and x is None))
        label = str(key) if isinstance(v, dict) and isinstance(key, int) else _human(key)
        if isinstance(x, bool) or hint is bool:
            kind = "bool"
        elif isinstance(x, int) or hint is int:
            kind = "int"
        elif isinstance(x, float) or hint is float:
            kind = "float"
        elif isinstance(x, str) or x is None:
            kind = "long" if x and (len(x) > 70 or "\n" in x) else "text"
        elif x and all(isinstance(i, str) for i in x):
            kind = "lines"
        else:
            # Numbers ("3, 5"), or an empty list -- adding to it would add a part
            # of the floor, which is layout, not content.
            kind, locked = "list", locked or not x
        out.append(EditField(key, label, kind, x, locked, optional))
    return out


def edit_get(root, path):
    """What a path leads to from a floor."""
    v = root
    for k in path:
        v = getattr(v, k) if is_dataclass(v) and not isinstance(v, type) else v[k]
    return v


def edit_set(root, path, value) -> None:
    """Change what a path leads to. A tuple is rebuilt and put back."""
    *head, last = path
    parent = edit_get(root, head)
    if isinstance(parent, tuple):
        edit_set(root, head, parent[:last] + (value,) + parent[last + 1:])
    elif is_dataclass(parent) and not isinstance(parent, type):
        setattr(parent, last, value)
    else:
        parent[last] = value


def parse_edit(f: EditField, raw):
    """A value typed into the panel, as the floor holds it. Raises MapgenError,
    naming the field, for one that can't be."""
    if f.locked:
        raise MapgenError(f"{f.label} can't be changed here: it holds the floor together")
    if f.kind == "bool":
        return bool(raw)
    text = str(raw).strip()
    if f.kind in ("text", "long"):
        return None if (f.optional and f.value is None and not text) else text
    if f.kind in ("int", "float"):
        if not text and f.optional:
            return None
        try:
            return int(text) if f.kind == "int" else float(text)
        except ValueError:
            word = "a whole number" if f.kind == "int" else "a number"
            raise MapgenError(f"{f.label} should be {word}, not {text!r}")
    if f.kind == "lines":
        items = [line.strip() for line in str(raw).splitlines() if line.strip()]
        return tuple(items) if isinstance(f.value, tuple) else items
    # "list": the same number of values, each the kind it was.
    parts = [p.strip() for p in text.split(",")] if text else []
    if len(parts) != len(f.value):
        raise MapgenError(f"{f.label} needs {len(f.value)} values, separated by commas")
    values = []
    for p, old in zip(parts, f.value):
        try:
            values.append(type(old)(p) if isinstance(old, (int, float)) and not
                          isinstance(old, bool) else p)
        except ValueError:
            raise MapgenError(f"{f.label}: {p!r} should be a number")
    if (len(values) == 2 and all(isinstance(x, (int, float)) for x in values)
            and values[0] > values[1]):
        raise MapgenError(f"{f.label}: the first value can't be above the second")
    return tuple(values) if isinstance(f.value, tuple) else values


def find_text(root, text: str, skip=None) -> list:
    """Every place a piece of text is written in a floor, as paths: what
    renaming something everywhere would change. Dict keys are left alone."""
    hits = []
    skip = list(skip) if skip is not None else None

    def walk(v, path):
        if isinstance(v, str):
            if text in v and path != skip:
                hits.append(path)
        elif _part(v) or isinstance(v, (list, tuple)):
            for k, x in _edit_items(v):
                walk(x, path + [k])

    if text:
        walk(root, [])
    return hits


def replace_text(root, old: str, new: str, paths) -> int:
    """Write new for old at each of the paths find_text gave."""
    for p in paths:
        edit_set(root, p, edit_get(root, p).replace(old, new))
    return len(paths)


def describe_path(root, path) -> str:
    """Where a path leads, in the panel's own words: "Neighborhood A — The
    Rusting Undercroft › Boss — Bernadette Peasgood › Name"."""
    names, v = [], root
    for k in path:
        nxt = getattr(v, k) if is_dataclass(v) and not isinstance(v, type) else v[k]
        names.append(edit_label(nxt, k) if not _scalar(nxt) else _human(k))
        v = nxt
    return " › ".join(names)


def edit_mentions(fl, path, changes) -> list:
    """For a part's changed values, (field, new value) pairs: where else on the
    floor each old text is written, as (old, new, paths) -- what renaming it
    everywhere would change. Only texts long enough to look for (three letters
    or more), and never the values being changed, which stay as typed."""
    typed = [list(path) + [f.key] for f, _ in changes]
    out = []
    for f, new in changes:
        if (f.kind in ("text", "long") and isinstance(f.value, str) and len(f.value) >= 3
                and isinstance(new, str)):
            where = [w for w in find_text(fl, f.value) if w not in typed]
            if where:
                out.append((f.value, new, where))
    return out


def snapshot_floor(fl) -> dict:
    """A floor as data, to put back with restore_floor: what undo keeps."""
    return _to_data(fl)


def restore_floor(data: dict):
    return _from_data(data)


def open_floor_file(path: str) -> GenResult:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except OSError as e:
        raise MapgenError(f"could not read {path}: {e}")
    except ValueError as e:
        raise MapgenError(f"{path} is not valid JSON ({e}). A hand edit may have left a "
                          f"comma or a quote out.")
    return render_floor_data(data, path)


def main(argv=None):
    # Some Windows consoles default to a legacy codepage (cp1252 etc.) that can't encode
    # the arrows/en-dashes used in the output; force UTF-8 on stdout/stderr so printing to
    # the console can't crash a run that would otherwise succeed fine when redirected to a file.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    p = argparse.ArgumentParser(description="Dungeon Crawler Carl floor generator (floors 1-2).")
    p.add_argument("--floor", type=int, choices=[1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11], default=1)
    p.add_argument("--size", choices=list(SIZE_CFG), default="medium",
                   help="huge/giant/massive/continent are floors 1-2 only: multiple Cities "
                        "(County/State/Country/Continent), each its own large-sized City with "
                        "a City Boss, plus one top-tier boss over all of them")
    p.add_argument("--scaling", choices=["distance", "random"], default="distance",
                   help="distance: mob levels rise with distance from entry; random: independent per zone")
    p.add_argument("--seed", type=int, default=None, help="RNG seed for reproducible maps")
    p.add_argument("--days", type=int, default=None, help="override the random countdown length")
    p.add_argument("--no-boss-stairs", action="store_true",
                   help="omit stairwells from borough/city boss chambers (neighborhood chambers always have one)")
    p.add_argument("--stair-chance", type=float, default=1.0, metavar="0-1",
                   help="floors 1-2: probability each neighborhood boss chamber gets a stairwell "
                        "(default 1.0 = always, matching the books' 'every boss chamber' rule)")
    p.add_argument("--borough-boss-rate", type=float, default=1.0, metavar="0-1",
                   help="floors 1-2: probability each borough (2x2 block of neighborhoods) gets a "
                        "borough boss at all (default 1.0 = every borough; e.g. 0.5 for roughly "
                        "every other one)")
    p.add_argument("--crew", type=int, default=None, metavar="LEVEL",
                   help="your crew's highest level as it arrives: every level on the floor moves by "
                        "its difference from the level the floor is written for (--list-crew-levels)")
    p.add_argument("--list-crew-levels", action="store_true",
                   help="print the level each floor is written for and exit")
    p.add_argument("--region", type=str, default=None,
                   help="floor 8 only: folklore archetype (e.g. 'East Asia', 'Caribbean'); random if omitted")
    p.add_argument("--place", type=str, default=None,
                   help="floor 8: where the squad starts (e.g. 'Havana' or 'Kyoto, Japan'), which says "
                        "its region too; random if omitted. --list-places names them all")
    p.add_argument("--phase2", type=str, default=None, metavar="PICK",
                   help="floor 8: which region the squad takes for Phase 2, by its number as offered "
                        "(1-3) or by name; the first offered if omitted")
    p.add_argument("--phase3", type=str, default=None, metavar="PICK",
                   help="floor 8: which region a squad without a key takes for Phase 3, by its number "
                        "as offered or by name; the first offered if omitted")
    p.add_argument("--list-places", action="store_true",
                   help="floor 8: list every place a squad can start, by folklore region, and exit")
    p.add_argument("--warlords", choices=["canon", "generated"], default="canon",
                   help="floor 9: use canon warlord names where recorded, or generate all of them")
    p.add_argument("--wildcard", action="store_true", help="floor 9: replace the crawler team with a generated wildcard faction")
    p.add_argument("--winner", type=str, default=None, help="floor 9: projected winner (default: the crawler team)")
    p.add_argument("--runner-up", type=str, default=None, help="floor 9: projected runner-up")
    p.add_argument("--vehicle", choices=["mechanical", "biological"], default=None, help="floor 10: vehicle type (random if omitted)")
    p.add_argument("--party", type=int, default=2, help="floor 10: party size 2–4 (drives the driver rotation)")
    p.add_argument("--out", type=str, default=None, help="write Markdown to this file instead of stdout")
    p.add_argument("--image", type=str, default=None,
                   help="also write a map image to this path (.svg needs nothing; .png needs resvg-py)")
    p.add_argument("--save", nargs="?", const=".", default=None, metavar="DIR",
                   help="write floorN_size_seedS.md, its maps as .png (falls back to .svg "
                        "without resvg-py) and its editable .floor.json into DIR (default: "
                        "current directory)")
    p.add_argument("--floor-file", type=str, default=None, metavar="PATH",
                   help="also write the floor as an editable data file (.floor.json): change "
                        "names, levels, descriptions and the rest, then draw it again with --from")
    p.add_argument("--from", dest="from_file", type=str, default=None, metavar="FILE",
                   help="skip generating and draw a floor file instead -- one written by "
                        "--save or --floor-file, edited or not. The write-up and maps come "
                        "out with every change in the file; --out, --image and --save work "
                        "as usual")
    p.add_argument("--campaign", type=str, default=None, metavar="FILE",
                   help="carry other crawler teams between floors: teams still alive in FILE "
                        "come onto this floor with their name and standing intact and are dealt "
                        "a fresh fate, then FILE is rewritten. Created if it does not exist, so "
                        "the same flag starts a campaign and continues one")
    p.add_argument("--standing", action="append", default=None, metavar='"NAME=STANDING"',
                   help="set where a team stands with the party before generating, e.g. "
                        '--standing "Team Thistle=allied" (repeatable). Needs --campaign. '
                        "Any wording is accepted; " + "/".join(disposition_labels()) +
                        " come with reaction text, and " + US + " marks the players' own "
                        "group, which the generator carries and deals nothing")
    p.add_argument("--rooms-for", type=str, default=None, metavar="FILE",
                   help="skip normal generation; parse one '### X. Name' neighborhood block from FILE "
                        "(as produced by this script, floor 1/2 only) and (re)generate just its room "
                        "detail -- useful for adding rooms to a floor you already generated and are playing")
    p.add_argument("--rooms-for-label", type=str, default=None, metavar="LABEL",
                   help="--rooms-for: which neighborhood letter to use if FILE has more than one (default: the first found)")
    p.add_argument("--open-box", action="append", default=None, metavar='"TIER TYPE"',
                   help='skip floor generation and open loot boxes instead, e.g. "Silver Boss" '
                        'or "a Gold Weapon Box" -- a Drops line pasted straight off a write-up '
                        'works. Repeatable. Unknown types are achievement boxes and open from '
                        'the Adventurer pools. --floor sets the gold in them (none on '
                        'Floor 1); --seed makes the rolls repeatable')
    p.add_argument("--count", type=int, default=1, metavar="N",
                   help="--open-box: how many of each box to open (default 1). Boxes opened "
                        "together work through each bank before repeating an item")
    p.add_argument("--for", dest="threat", default=None, metavar="THREAT",
                   help="--open-box: prepare Benefactor boxes for what the sponsor can see "
                        "coming -- fire, cold, poison, undead, water, darkness, falls, traps, "
                        "swarms, giants, flyers or casters. Other box types ignore it")
    p.add_argument("--liked", type=float, default=None, metavar="PERCENT",
                   help="--open-box: how much the audience liked whatever earned a Fan box, "
                        "0-100 (default 50). Sets the odds of a good, neutral or bad box. "
                        "Other box types ignore it")
    a = p.parse_args(argv)

    try:
        _run(a)
    except MapgenError as e:
        sys.exit(str(e))


def _open_boxes(a) -> None:
    """--open-box: roll boxes with no floor at all. One roller for the whole run,
    so asking for ten Gold Weapon boxes gets ten different weapons."""
    if a.count < 1:
        raise MapgenError("--count must be at least 1")
    if a.threat:
        find_threat(a.threat)                  # refuse a typo before rolling anything
    if a.liked is not None:
        fan_odds(a.liked)
    roller = LootRoller(a.seed)
    lines = [roller.open_text(spec, a.floor, threat=a.threat, liked=a.liked).markdown()
             for spec in a.open_box for _ in range(a.count)]
    text = "\n".join(lines)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(text + "\n")
        print(f"wrote {a.out}", file=sys.stderr)
    else:
        print(text)
    gold_from = LOOT_BOXES["gold"]["from_floor"]
    floor_note = (f"Floor {a.floor}" if a.floor >= gold_from else
                  f"Floor {a.floor}, so no gold -- add --floor N for a box earned deeper")
    print(f"opened {len(lines)} box(es) for {floor_note}; seed {roller.seed}, and "
          f"--seed {roller.seed} opens the same ones again", file=sys.stderr)


def _run(a) -> None:
    """The CLI body, split out so every MapgenError lands in one place."""
    import os

    if a.open_box:
        _open_boxes(a)
        return

    if a.list_places:
        for arch, fk in FOLKLORE.items():
            print(f"{arch}: {'; '.join(fk['places'])}")
        return

    if a.list_crew_levels:
        for n in FLOORS:
            base = crew_base(n)
            print(f"Floor {n}: " + ("no mob levels to move" if base is None else f"Level {base}"))
        return

    if a.rooms_for:
        seed = a.seed if a.seed is not None else random.randrange(1_000_000)
        nb, res = regenerate_rooms(a.rooms_for, a.rooms_for_label, a.floor, size=a.size,
                                   scaling=a.scaling, seed=seed, days=a.days,
                                   boss_stairs=not a.no_boss_stairs)
        print(f"parsed {nb.label}. {nb.name} -- mob {nb.mob.name} L{nb.level_range[0]}-{nb.level_range[1]}, "
              f"boss {nb.boss.name} L{nb.boss.level}, safe_rooms={nb.safe_rooms}, "
              f"hidden_stairwells={len(nb.hidden_stairs)}, tutorial_guild={nb.tutorial_guild}", file=sys.stderr)

        if a.out:
            with open(a.out, "w", encoding="utf-8") as f:
                f.write(res.markdown + "\n")
            print(f"wrote {a.out} (seed {res.seed})", file=sys.stderr)
        else:
            print(res.markdown)

        if a.image:
            _write_svg(res.svgs[0][1], a.image)
            print(f"wrote {a.image}", file=sys.stderr)
        return

    if a.standing and not a.campaign:
        raise MapgenError("--standing needs --campaign: there is nowhere to record a "
                          "standing without a campaign roster")

    if a.from_file:
        # A floor file is drawn as it stands. A campaign would deal its teams a
        # fresh fate, which is generating, not drawing.
        if a.campaign:
            raise MapgenError("--from draws a floor file as it stands, so it cannot "
                              "continue a campaign; leave --campaign off")
        res = open_floor_file(a.from_file)
        print(f"drew {a.from_file}: floor {res.number}, {res.size}, seed {res.seed}",
              file=sys.stderr)
    else:
        roster = load_roster(a.campaign) if a.campaign else None
        for change in a.standing or []:
            name, _, standing = change.partition("=")
            if not standing:
                raise MapgenError(f'--standing wants "NAME=STANDING", got {change!r}')
            print(_set_standing(roster, name.strip(), standing.strip()), file=sys.stderr)

        res = generate(a.floor, a.size, a.seed, scaling=a.scaling, days=a.days,
                       boss_stairs=not a.no_boss_stairs, stair_chance=a.stair_chance,
                       borough_boss_rate=a.borough_boss_rate, region=a.region,
                       place=a.place, phase2=a.phase2, phase3=a.phase3, crew=a.crew,
                       warlords=a.warlords, wildcard=a.wildcard, winner=a.winner,
                       runner_up=a.runner_up, vehicle=a.vehicle, party=a.party,
                       images=bool(a.image or a.save is not None), roster=roster)

        if a.campaign:
            save_roster(res.roster, a.campaign)
            alive = len(res.roster.active())
            carried = sum(1 for t in res.floor.other_crawlers if t.first_seen != t.floor)
            print(f"campaign {a.campaign}: {carried} team(s) carried in, "
                  f"{alive} alive of {len(res.roster.teams)} met so far", file=sys.stderr)

    out, image, floor_file = a.out, a.image, a.floor_file
    if a.save is not None:
        os.makedirs(a.save, exist_ok=True)
        base = os.path.join(a.save, res.basename())
        try:
            import resvg_py  # type: ignore  # noqa: F401
            ext = ".png"
        except ImportError:
            ext = ".svg"
        out = out or base + ".md"
        image = image or base + ext
        floor_file = floor_file or base + FLOOR_FILE_SUFFIX

    if image:
        for pth in save_svgs(res.svgs, image):
            print(f"wrote {pth}", file=sys.stderr)

    if floor_file:
        save_floor_file(res, floor_file)
        print(f"wrote {floor_file} (edit it, then draw it again with --from)", file=sys.stderr)

    if out:
        with open(out, "w", encoding="utf-8") as f:
            f.write(res.markdown)
        print(f"wrote {out} (seed {res.seed})", file=sys.stderr)
    else:
        print(res.markdown)

def interactive_mode() -> None:
    """Friendly prompt-driven flow for the standalone .exe: double-clicking it from
    Explorer gives no chance to pass CLI flags and the console closes the instant the
    script ends, so ask a few quick questions, always save files, and pause at the end."""
    print("=" * 60)
    print("  DCC Mapgen -- Dungeon Crawler Carl floor generator")
    print("=" * 60)
    print("No command-line options were given, so here's the quick version.")
    print("Just press Enter to accept the default shown in [brackets].\n")

    floor_choices = [1, 2, 3, 4, 5, 6, 8, 9, 10, 11]
    raw = input("Floor number (1,2,3,4,5,6,8,9,10,11) [1]: ").strip()
    try:
        floor = int(raw) if raw else 1
    except ValueError:
        floor = 1
    if floor not in floor_choices:
        print(f"'{raw}' isn't a valid floor -- using 1 instead.")
        floor = 1

    size_prompt = ("Size (small/medium/large/huge/giant/massive/continent) [medium]: " if floor in (1, 2)
                   else "Size (small/medium/large) [medium]: ")
    raw = input(size_prompt).strip().lower()
    if floor not in (1, 2) and raw in BIG_SIZES:
        print(f"'{raw}' is floor 1-2 only -- using medium instead.")
        raw = "medium"
    size = raw if raw in SIZE_CFG else "medium"

    seed = input("Seed number (blank = random) []: ").strip()

    out_dir = input("Folder to save into [current folder]: ").strip() or "."

    argv = ["--floor", str(floor), "--size", size, "--save", out_dir]
    if seed:
        argv += ["--seed", seed]

    print("\nGenerating...\n")
    try:
        main(argv)
    except SystemExit as e:
        if e.code not in (0, None):
            print(f"\nSomething went wrong: {e}")
    except Exception as e:
        print(f"\nUnexpected error: {e}")
    input("\nDone. Press Enter to close this window...")

if __name__ == "__main__":
    if len(sys.argv) == 1 and getattr(sys, "frozen", False):
        interactive_mode()
    else:
        main()
