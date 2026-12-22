#!/usr/bin/env python3
"""Regression tests for generator output.

Written on unittest so they run with no install at all:

    python -m unittest discover -s tests -v

pytest discovers them too, if you prefer it.

Two things are checked. The golden test pins a hash of every case's Markdown and
maps, so any change to generated output has to be an intentional one that comes
with a golden update. The determinism test re-runs the whole corpus in a second
interpreter under a different PYTHONHASHSEED, which is what catches output that
depends on the iteration order of a set or dict keyed by strings -- three such
bugs have shipped in this project, and none of them were visible from a single
run, because within one process that order is perfectly stable.
"""

import collections
import contextlib
import dataclasses
import glob
import html
import io
import json
import math
import os
import random
import re
import string
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import corpus  # noqa: E402
import dcc_mapgen as mg  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

FIELDS = ("seed", "markdown", "map_count", "maps")


def _compare(left: dict, right: dict, left_name: str, right_name: str) -> list:
    """Human-readable differences between two fingerprint sets."""
    problems = []
    for case in sorted(set(left) | set(right)):
        if case not in left:
            problems.append(f"{case}: missing from {left_name}")
            continue
        if case not in right:
            problems.append(f"{case}: missing from {right_name}")
            continue
        for field in FIELDS:
            a, b = left[case].get(field), right[case].get(field)
            if a != b:
                problems.append(f"{case}: {field} {left_name}={a} {right_name}={b}")
    return problems


class GoldenOutputTest(unittest.TestCase):
    def test_output_matches_golden(self):
        """Generated output is unchanged from the pinned hashes.

        A failure here is not automatically a bug -- if the change was intended,
        run `python tests/update_golden.py` and commit the new hashes alongside
        whatever produced them."""
        problems = _compare(corpus.fingerprint_all(), corpus.load_golden(),
                            "now", "golden")
        if problems:
            self.fail(
                f"{len(problems)} difference(s) from the golden output:\n  "
                + "\n  ".join(problems)
                + "\n\nIf this change was intended, refresh the hashes with:"
                  "\n    python tests/update_golden.py")

    def test_golden_covers_every_floor(self):
        """Adding a floor should mean adding it to the corpus."""
        covered = {c["floor"] for c in corpus.CASES}
        self.assertEqual(covered, set(mg.FLOORS),
                         "tests/corpus.py CASES does not cover every floor in mg.FLOORS")

    def test_case_ids_are_unique(self):
        ids = [corpus.case_id(c) for c in corpus.CASES]
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        self.assertEqual(dupes, [], f"duplicate case ids would mask each other: {dupes}")


class FloorFileTest(unittest.TestCase):
    """A floor saved as data, edited, and drawn again. A user asked to change what
    was generated and make the floor their own; the write-up and the maps are both
    drawn from the floor's data, so that data is what gets saved and edited."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _path(self, name="f"):
        return os.path.join(self.tmp.name, name + mg.FLOOR_FILE_SUFFIX)

    def _edit(self, path, change):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        change(data)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)

    def test_every_golden_floor_comes_back_exactly(self):
        """Saved and opened, every pinned floor draws the same write-up and maps,
        byte for byte, and keeps its floor, size, seed and stairwell setting."""
        for case in corpus.CASES:
            res = mg.generate(**case)
            path = self._path()
            mg.save_floor_file(res, path)
            back = mg.open_floor_file(path)
            where = corpus.case_id(case)
            self.assertEqual(back.markdown, res.markdown, where)
            self.assertEqual(back.svgs, res.svgs, where)
            self.assertEqual((back.number, back.size, back.seed, back.boss_stairs),
                             (res.number, res.size, res.seed, res.boss_stairs), where)

    def test_the_file_reads_like_the_floor(self):
        """For editing by hand: each part says what it is, and a level range is
        a plain pair on one line, not a tagged tuple."""
        for case in corpus.CASES:
            path = self._path()
            mg.save_floor_file(mg.generate(**case), path)
            with open(path, encoding="utf-8") as f:
                text = f.read()
            self.assertNotIn("__tuple__", text, corpus.case_id(case))
        mg.save_floor_file(mg.generate(1, "small", 4242), path)
        with open(path, encoding="utf-8") as f:
            text = f.read()
        self.assertRegex(text, r'"level_range": \[\d+, \d+\]')
        self.assertIn('"__type__": "Boss"', text)

    def test_an_edit_is_drawn_into_the_write_up_and_the_map(self):
        res = mg.generate(1, "small", 4242)
        path = self._path()
        mg.save_floor_file(res, path)
        old = res.floor.neighborhoods[0].boss.name

        def change(data):
            boss = data["data"]["neighborhoods"][0]["boss"]
            boss["name"], boss["level"] = "Mumbles the Unedited", 30
        self._edit(path, change)
        back = mg.open_floor_file(path)
        self.assertIn("Mumbles the Unedited (Level 30)", back.markdown)
        self.assertNotIn(old, back.markdown)
        self.assertIn("Mumbles the Unedited", back.svgs[0][1])
        # What is worked out from the floor follows the edit: the Bestiary stats
        # the boss at its new level.
        beast = next(b for b in mg.floor_bestiary(back.floor) if b.name == "Mumbles the Unedited")
        self.assertEqual(beast.level, 30)

    def test_a_note_of_your_own_is_kept(self):
        path = self._path()
        mg.save_floor_file(mg.generate(5, "small", 1), path)
        self._edit(path, lambda d: d["data"].__setitem__("my_note", "the party owes Wennick"))
        again = self._path("again")
        mg.save_floor_file(mg.open_floor_file(path), again)
        with open(again, encoding="utf-8") as f:
            self.assertEqual(json.load(f)["data"]["my_note"], "the party owes Wennick")

    def test_only_a_floor_can_be_built_from_a_file(self):
        """A floor file passed around online names classes to build. Only this
        module's dataclasses can be named: not its functions, which can read and
        write files, and not anything it imported."""
        path = self._path()
        mg.save_floor_file(mg.generate(3, "small", 2), path)
        for name in ("generate", "save_roster", "open_floor_file", "MapgenError", "os",
                     "open", "LootRoller", "json"):
            self._edit(path, lambda d: d["data"].__setitem__("janitor", {"__type__": name}))
            with self.assertRaises(mg.MapgenError, msg=name) as cm:
                mg.open_floor_file(path)
            self.assertIn("not part of a floor", str(cm.exception), name)

    def test_a_hand_edit_mistake_says_where(self):
        path = self._path()
        mg.save_floor_file(mg.generate(3, "small", 2), path)
        with open(path, encoding="utf-8") as f:
            good = f.read()

        def attempt(change):
            with open(path, "w", encoding="utf-8") as f:
                f.write(good)
            self._edit(path, change)
            with self.assertRaises(mg.MapgenError) as cm:
                mg.open_floor_file(path)
            return str(cm.exception)

        region = next(i for i, c in enumerate(json.loads(good)["data"]["cells"])
                      if c["__type__"] == "Region")
        msg = attempt(lambda d: d["data"]["cells"][region].__setitem__("level_range", ["ten", 12]))
        self.assertIn(f"data.cells[{region}].level_range[0] should be a whole number", msg)
        msg = attempt(lambda d: d["data"].__setitem__("janitor_level", "high"))
        self.assertIn("data.janitor_level should be a whole number", msg)
        msg = attempt(lambda d: d["data"]["janitor"].pop("noun"))
        self.assertIn('data.janitor (a Mob) needs "noun"', msg)
        self.assertIn("newer DCC Mapgen", attempt(lambda d: d.__setitem__("version", 99)))
        self.assertIn("not a DCC Mapgen floor file", attempt(lambda d: d.pop("format")))
        self.assertIn("does not make", attempt(lambda d: d.__setitem__("floor", 12)))
        with open(path, "w", encoding="utf-8") as f:
            f.write(good[:-40])
        with self.assertRaises(mg.MapgenError) as cm:
            mg.open_floor_file(path)
        self.assertIn("not valid JSON", str(cm.exception))
        # Something the floor looks for, taken away: Floor 8's near stairwell.
        mg.save_floor_file(mg.generate(8, "small", 2), path)
        self._edit(path, lambda d: [z.__setitem__("stairwell", None)
                                    for z in d["data"]["zones"] if z["stairwell"] == "near"])
        with self.assertRaises(mg.MapgenError) as cm:
            mg.open_floor_file(path)
        self.assertIn("a value the generator cannot draw", str(cm.exception))

    def _cli(self, *args):
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        return subprocess.run([sys.executable, os.path.join(ROOT, "dcc_mapgen.py"), *args],
                              capture_output=True, text=True, env=env, encoding="utf-8")

    def test_the_command_line_saves_and_draws_floor_files(self):
        d = self.tmp.name
        r = self._cli("--floor", "3", "--size", "small", "--seed", "77", "--save", d)
        self.assertEqual(r.returncode, 0, r.stderr)
        saved = os.path.join(d, "floor3_small_seed77" + mg.FLOOR_FILE_SUFFIX)
        self.assertTrue(os.path.exists(saved), "--save wrote no floor file")
        with open(os.path.join(d, "floor3_small_seed77.md"), encoding="utf-8") as f:
            written = f.read()
        r = self._cli("--from", saved)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.rstrip("\n"), written.rstrip("\n"))
        extra = self._path("extra")
        r = self._cli("--floor", "8", "--seed", "3", "--floor-file", extra, "--out",
                      os.path.join(d, "f8.md"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(mg.open_floor_file(extra).seed, 3)
        r = self._cli("--from", saved, "--campaign", os.path.join(d, "c.json"))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("cannot continue a campaign", r.stderr)
        self.assertFalse(os.path.exists(os.path.join(d, "c.json")))


class FloorEditTest(unittest.TestCase):
    """What the desktop app's edit panel shows and changes, tested without it:
    a floor's parts and their values, read from the floor's data so every floor
    is covered alike, with the values that lay out the map locked."""

    # One of each floor at medium, and the cases whose options reach code the
    # plain sizes do not.
    CASES = [c for c in corpus.CASES if c["size"] == "medium" or len(c) > 3]

    @staticmethod
    def _nodes(root):
        """Every (path, node) the panel's tree can reach."""
        out, stack = [], [((), root)]
        while stack:
            path, v = stack.pop()
            out.append((path, v))
            for key, _ in mg.edit_children(v):
                stack.append((path + (key,), mg.edit_get(v, [key])))
        return out

    @staticmethod
    def _group(path):
        return path[-2] if len(path) >= 2 and isinstance(path[-1], int) else None

    def test_every_part_and_value_is_where_its_path_says(self):
        for case in self.CASES:
            fl = mg.generate(**case).floor
            where = corpus.case_id(case)
            for path, node in self._nodes(fl):
                self.assertIs(mg.edit_get(fl, list(path)), node, f"{where} {path}")
                for key, label in mg.edit_children(node):
                    self.assertTrue(label.strip(), f"{where} {path + (key,)}")
                for f in mg.edit_fields(node, self._group(path)):
                    self.assertEqual(mg.edit_get(fl, list(path) + [f.key]), f.value)
            self.assertFalse(any(p and p[0] in mg.EDIT_HIDDEN for p, _ in self._nodes(fl)),
                             f"{where}: the campaign's record is edited in its own tabs")

    def test_every_value_the_panel_offers_still_draws(self):
        """Each kind of editable value on each floor, changed -- text rewritten,
        numbers to zero and up one, switches both ways, lines added to -- and the
        floor drawn again. A value that can't be changed without breaking the
        floor has to be locked."""
        def edits(f):
            if f.kind == "bool":
                return [not f.value]
            if f.kind in ("text", "long"):
                return ["Rewritten at the table"]
            if f.kind in ("int", "float"):
                return ["0", str((f.value or 0) + 1)]
            if f.kind == "lines":
                return ["\n".join(list(f.value) + ["one more"])]
            return [", ".join(map(str, f.value))]

        drawn = 0
        for case in self.CASES:
            res = mg.generate(**case)
            seen = set()
            for path, node in self._nodes(res.floor):
                group = self._group(path)
                for f in mg.edit_fields(node, group):
                    sig = (type(node).__name__, group, f.key, f.kind,
                           f.value if f.kind == "bool" else None)
                    if f.locked or sig in seen:
                        continue
                    seen.add(sig)
                    for raw in edits(f):
                        work = mg.replace(res, floor=mg.restore_floor(mg.snapshot_floor(res.floor)))
                        mg.edit_set(work.floor, list(path) + [f.key], mg.parse_edit(f, raw))
                        try:
                            mg.redraw_floor(work)
                        except mg.MapgenError as e:
                            self.fail(f"{corpus.case_id(case)} {path + (f.key,)} = {raw!r}: {e}")
                        drawn += 1
        self.assertGreater(drawn, 700)

    def _field(self, node, key, group=None):
        return next(f for f in mg.edit_fields(node, group) if f.key == key)

    def test_what_lays_out_the_map_is_locked(self):
        fl1 = mg.generate(1, "medium", 4242).floor
        nb = fl1.neighborhoods[0]
        for key in ("idx", "label", "row", "col", "is_entry"):
            self.assertTrue(self._field(nb, key).locked, key)
        for key in ("name", "loot", "feature", "level_range", "safe_rooms"):
            self.assertFalse(self._field(nb, key).locked, key)
        room = nb.rooms[0]
        self.assertTrue(self._field(room, "id").locked and self._field(room, "connects_to").locked)
        row = nb.corridor_encounters[0]
        cells = mg.edit_fields(row, "corridor_encounters")
        self.assertEqual([c.locked for c in cells], [True, True, False],
                         "a corridor's two rooms are links; what happens in it is not")
        cells = mg.edit_fields(nb.crossings[0], "crossings")
        self.assertEqual([c.locked for c in cells], [True, True], "a crossing is two rooms' link")
        cells = mg.edit_fields(nb.chamber_ways[0], "chamber_ways")
        self.assertEqual([c.locked for c in cells], [True, True, True], "so is a way into a chamber")
        fl4 = mg.generate(4, "medium", 4242).floor
        line = fl4.lines[0]
        self.assertTrue(self._field(line, "color").locked and self._field(line, "yard").locked)
        self.assertTrue(self._field(line.stations[0], "number").locked)
        fl5 = mg.generate(5, "medium", 4242).floor
        self.assertTrue(self._field(fl5.quadrants[0], "name").locked)
        factionless = next(q for q in fl5.quadrants if q.faction is None)
        self.assertNotIn("faction", [f.key for f in mg.edit_fields(factionless)],
                         "an empty faction slot is a part missing, not a blank to type in")
        fl8 = mg.generate(8, "medium", 4242).floor
        self.assertTrue(self._field(fl8.zones[0], "stairwell").locked)

    def test_what_is_typed_in(self):
        fl = mg.generate(1, "small", 4242).floor
        nb, boss = fl.neighborhoods[0], fl.neighborhoods[0].boss
        level = self._field(boss, "level")
        self.assertEqual(mg.parse_edit(level, " 12 "), 12)
        with self.assertRaisesRegex(mg.MapgenError, "Level should be a whole number"):
            mg.parse_edit(level, "lots")
        band = self._field(nb, "level_range")
        self.assertEqual(mg.parse_edit(band, "4, 9"), (4, 9))
        with self.assertRaisesRegex(mg.MapgenError, "first value can't be above"):
            mg.parse_edit(band, "9, 4")
        with self.assertRaisesRegex(mg.MapgenError, "needs 2 values"):
            mg.parse_edit(band, "9")
        self.assertEqual(mg.parse_edit(self._field(boss, "name"), "  Mumbles  "), "Mumbles")
        with self.assertRaisesRegex(mg.MapgenError, "can't be changed here"):
            mg.parse_edit(self._field(nb, "label"), "Z")
        stairs = self._field(nb, "hidden_stairs")
        self.assertEqual(mg.parse_edit(stairs, "one\n\n  two  \n"), ["one", "two"])

    def test_renaming_everywhere(self):
        """A castle renamed on Floor 5 is also written in its ruler's name; changed
        in both, the old name is gone from the write-up and the map has the new."""
        res = mg.generate(5, "medium", 4242)
        fl = res.floor
        path = ["quadrants", 0, "castle", "name"]
        old = mg.edit_get(fl, path)
        where = mg.find_text(fl, old, skip=path)
        self.assertIn(["quadrants", 0, "castle", "boss", "name"], where)
        self.assertNotIn(path, where)
        self.assertIn("Boss — ", mg.describe_path(fl, where[0]))
        mg.edit_set(fl, path, "Castle Mumbles")
        mg.replace_text(fl, old, "Castle Mumbles", where)
        drawn = mg.redraw_floor(res)
        self.assertNotIn(old, drawn.markdown)
        self.assertIn("Castle Mumbles", drawn.svgs[0][1])
        # In a tuple too: a corridor encounter's description.
        fl1 = mg.generate(1, "medium", 4242).floor
        row = ["neighborhoods", 0, "corridor_encounters", 0, 2]
        text = mg.edit_get(fl1, row)
        word = text.split()[1]
        hits = [h for h in mg.find_text(fl1, word) if h == row]
        mg.replace_text(fl1, word, "WORD", hits)
        self.assertIn("WORD", mg.edit_get(fl1, row))
        self.assertIsInstance(mg.edit_get(fl1, row[:-1]), tuple)

    def test_undo_puts_a_floor_back_exactly(self):
        for case in self.CASES:
            res = mg.generate(**case)
            snap = mg.snapshot_floor(res.floor)
            for path, node in self._nodes(res.floor):
                text = next((f for f in mg.edit_fields(node, self._group(path))
                             if not f.locked and f.kind == "text"), None)
                if text:
                    mg.edit_set(res.floor, list(path) + [text.key], "Scribbled over")
                    break
            back = mg.redraw_floor(mg.replace(res, floor=mg.restore_floor(snap)))
            self.assertEqual(back.markdown, res.markdown, corpus.case_id(case))

    def test_an_edit_is_kept_in_the_floor_file(self):
        res = mg.generate(3, "small", 2)
        region = next(i for i, c in enumerate(res.floor.cells) if isinstance(c, mg.Region))
        mg.edit_set(res.floor, ["cells", region, "level_range"], (40, 44))
        edited = mg.redraw_floor(res)
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "f" + mg.FLOOR_FILE_SUFFIX)
            mg.save_floor_file(edited, path)
            self.assertEqual(mg.open_floor_file(path).markdown, edited.markdown)
        self.assertIn("40–44", edited.markdown)


class WebPageTest(unittest.TestCase):
    """The mobile web page's Python side, run here on the desktop: web_api is what
    the page calls inside Pyodide, and build_site assembles what GitHub Pages
    serves. web/check_pyodide.mjs and web/smoke_test.mjs cover the browser half
    in CI. The page has to give the same floor as generate() for a seed."""

    WEB = os.path.join(ROOT, "web")

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, cls.WEB)
        import web_api
        cls.api = web_api

    def _call(self, fn, payload):
        return json.loads(getattr(self.api, fn)(json.dumps(payload)))

    def test_the_controls_match_the_generator(self):
        meta = json.loads(self.api.meta())
        self.assertEqual([f["number"] for f in meta["floors"]], list(mg.FLOORS))
        for f in meta["floors"]:
            n = f["number"]
            self.assertEqual(f["label"], mg.FLOOR_LABELS[n])
            big = [s for s in f["sizes"] if s in mg.BIG_SIZES]
            self.assertEqual(bool(big), n in (1, 2), f"floor {n}: {f['sizes']}")
            self.assertEqual(set(f["options"]), mg.FLOOR_OPTIONS[n], f"floor {n}: every option the app has")
            self.assertEqual(f["crew_base"], mg.crew_base(n), f"floor {n}: the level it is written for")
        self.assertEqual(meta["regions"], list(mg.FOLKLORE))
        self.assertEqual(meta["places"], {r: fk["places"] for r, fk in mg.FOLKLORE.items()})
        self.assertEqual(meta["tiers"], list(mg.LOOT_BOX_TIERS))
        self.assertEqual((meta["standings"], meta["outcomes"]), (mg.standing_labels(), mg.team_outcomes()))
        self.assertEqual((meta["races"], meta["classes"], meta["board_size"]),
                         (list(mg.CRAWLER_RACE), list(mg.CRAWLER_CLASS), mg.BOARD_SIZE))
        # Floor 9's winner and runner-up are picked from the factions, the only
        # names the generator takes.
        self.assertEqual(len(meta["factions9"]), 8)
        for name in meta["factions9"]:
            md = mg.generate(9, "small", 5, winner=name).markdown
            self.assertIn(f"**Projected winner:** {name}.", md)

    def test_a_seed_gives_the_same_floor_as_the_generator(self):
        for case in ({"floor": 1, "size": "medium", "seed": 4242},
                     {"floor": 4, "size": "large", "seed": 31},
                     {"floor": 8, "size": "medium", "seed": 11, "region": "East Asia"},
                     {"floor": 8, "size": "small", "seed": 3, "place": "Havana, Cuba",
                      "phase2": "3", "phase3": "2"},
                     {"floor": 6, "size": "small", "seed": 7, "days": 12, "scaling": "random"},
                     {"floor": 7, "size": "small", "seed": 7, "crew": 80}):
            page = self._call("generate", {k: str(v) for k, v in case.items()})
            want = mg.generate(**case)
            self.assertEqual(page["markdown"], want.markdown, case)
            self.assertEqual([(m["suffix"], m["svg"]) for m in page["maps"]], want.svgs, case)
            self.assertEqual([m["title"] for m in page["maps"]],
                             [mg.map_title(s) for s, _ in want.svgs])
            self.assertEqual([m["section"] for m in page["maps"]],
                             [mg.map_section(want.markdown, want.number, s) for s, _ in want.svgs])
            self.assertEqual(page["basename"], want.basename())
            self.assertEqual((page["floor"], page["size"]), (want.number, want.size))
            boxes = {s["text"] for s in page["suggestions"] if s["kind"] == "box"}
            self.assertEqual(boxes, {sg.label for sg in mg.floor_box_suggestions(want.floor)})

    def test_a_floor_file_saved_on_the_page_opens_as_the_same_floor(self):
        """The page's Save floor file writes the file the desktop app does, and
        its Open draws it the same; a reload brings a floor back this way."""
        for case in ({"floor": 1, "size": "large", "seed": 4242}, {"floor": 9, "size": "medium", "seed": 11}):
            page = self._call("generate", {k: str(v) for k, v in case.items()})
            saved = json.loads(self.api.save_floor(""))
            want = mg.generate(**case)
            self.assertEqual(saved["name"], want.basename() + mg.FLOOR_FILE_SUFFIX)
            with tempfile.TemporaryDirectory() as d:
                path = os.path.join(d, saved["name"])
                mg.save_floor_file(want, path)
                with open(path, encoding="utf-8") as f:
                    self.assertEqual(saved["text"], f.read(), "the same file the desktop app saves")
            back = json.loads(self.api.open_floor(saved["text"]))
            for key in ("kind", "floor", "size", "seed", "basename", "markdown", "maps", "suggestions"):
                self.assertEqual(back[key], page[key], f"{case} {key}")

    def test_a_bad_floor_file_is_reported(self):
        self.assertIn("isn't valid JSON", json.loads(self.api.open_floor("{nope"))["error"])
        self.assertIn("not a DCC Mapgen floor file", json.loads(self.api.open_floor('{"a": 1}'))["error"])
        newer = json.dumps({"format": mg.FLOOR_FILE_FORMAT, "version": mg.FLOOR_FILE_VERSION + 1})
        self.assertIn("newer DCC Mapgen", json.loads(self.api.open_floor(newer))["error"])

    def test_rooms_re_roll_on_the_page_as_in_the_app(self):
        page = self._call("generate", {"floor": "2", "size": "large", "seed": "4242"})
        got = self._call("reroll", {"text": page["markdown"], "label": "f", "seed": "9"})
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "floor.md")
            with open(path, "w", encoding="utf-8") as f:
                f.write(page["markdown"])
            nb, want = mg.regenerate_rooms(path, "F", 2, size="large", seed=9)
        self.assertEqual((got["kind"], got["floor"], got["size"], got["label"], got["seed"]),
                         ("rooms", 2, "large", "F", 9), "floor and size from the write-up's title")
        self.assertEqual(got["markdown"], want.markdown)
        self.assertEqual([m["svg"] for m in got["maps"]], [s for _, s in want.svgs])
        self.assertEqual(got["maps"][0]["section"], f"F. {nb.name} — Room Detail")
        self.assertEqual(got["ways"], len(nb.crossings) + len(nb.chamber_ways))
        self.assertEqual(got["moved"], want.markdown.count("\n  - The "))
        self.assertIn("error", json.loads(self.api.save_floor("")), "re-rolled rooms are no floor to save")

    def test_a_write_up_that_cant_be_re_rolled_says_why(self):
        f3 = self._call("generate", {"floor": "3", "size": "small", "seed": "1"})
        f1 = self._call("generate", {"floor": "1", "size": "medium", "seed": "1"})
        for payload, words in (({"text": f3["markdown"]}, "Floors 1 and 2"),
                               ({"text": f1["markdown"], "label": "Q"}, "no neighborhood heading for label 'Q'"),
                               ({"text": "Just some notes."}, "neighborhood heading"),
                               ({"text": f1["markdown"], "seed": "abc"}, "Seed must be a whole number")):
            err = self._call("reroll", payload).get("error", "")
            self.assertIn(words, err)
            self.assertNotIn("--rooms-for", err)

    # -- the Edit tab: the desktop app's edit panel, on the page ----------------

    def _part(self, path):
        return json.loads(self.api.edit_part(json.dumps(path)))

    def _apply(self, path, values, rename=None):
        return self._call("edit_apply", {"path": path, "values": values, "rename": rename})

    def test_the_edit_tab_walks_the_floor_as_the_desktop_panel_does(self):
        for case in ({"floor": 1, "size": "medium", "seed": 4242}, {"floor": 4, "size": "small", "seed": 4242},
                     {"floor": 10, "size": "small", "seed": 4242}):
            page = self._call("generate", {k: str(v) for k, v in case.items()})
            fl = mg.generate(**case).floor
            root = self._part([])
            self.assertEqual(root["trail"], [{"path": [], "label": page["markdown"].splitlines()[0][2:]}])
            self.assertEqual([c["label"] for c in root["children"]], [l for _, l in mg.edit_children(fl)])
            self.assertEqual([f["key"] for f in root["fields"]], [f.key for f in mg.edit_fields(fl)])
            # Down to the first part with no parts of its own, the way a tap would go.
            path = []
            while True:
                part = self._part(path)
                self.assertEqual(part["path"], path)
                self.assertEqual(len(part["trail"]), len(path) + 1, case)
                node = mg.edit_get(fl, path)
                group = path[-2] if len(path) >= 2 and isinstance(path[-1], int) else None
                want = mg.edit_fields(node, group)
                self.assertEqual([(f["key"], f["kind"], f["locked"]) for f in part["fields"]],
                                 [(f.key, f.kind, f.locked) for f in want], f"{case} {path}")
                if not part["children"]:
                    break
                path = part["children"][0]["path"]
            self.assertEqual(self._part(["no such part"])["path"], [], "a part that's gone: the floor")
        self._call("reroll", {"text": mg.generate(1, "medium", 4242).markdown, "label": "A"})
        self.assertIn("Re-rolled rooms aren't a whole floor", self._part([])["error"])

    def test_an_edit_on_the_page_is_drawn_kept_and_undone(self):
        page = self._call("generate", {"floor": "5", "size": "medium", "seed": "4242"})
        castle = ["quadrants", 0, "castle"]
        old = mg.generate(5, "medium", 4242).floor.quadrants[0].castle.name
        ask = self._apply(castle, [["name", "Castle Mumbles"]])
        self.assertEqual(len(ask["ask"]), 1, "renaming asks first, and changes nothing yet")
        self.assertIn("Boss —", ask["ask"][0]["where"][0])
        self.assertEqual(json.loads(self.api.save_floor(""))["text"],
                         mg._floor_json(mg.floor_file_data(mg.generate(5, "medium", 4242))) + "\n")
        done = self._apply(castle, [["name", "Castle Mumbles"]], rename=[True])
        others = len(mg.find_text(mg.generate(5, "medium", 4242).floor, old)) - 1
        self.assertGreater(others, 0)
        self.assertEqual(done["status"], f"Changed Name, and {others} other mention{'' if others == 1 else 's'}.")
        self.assertNotIn(old, done["markdown"])
        self.assertIn("Castle Mumbles", done["maps"][0]["svg"])
        self.assertEqual(done["undo"], 1)
        self.assertEqual(self._part(castle)["trail"][-1]["label"], "Castle — Castle Mumbles")
        # Kept in the floor file, and so for a reload.
        saved = json.loads(self.api.save_floor(""))["text"]
        self.assertEqual(json.loads(self.api.open_floor(saved))["markdown"], done["markdown"])
        self.assertIn("Nothing to undo", self._call("edit_undo", "")["error"], "a floor opened starts afresh")
        # Two changes, then Undo twice: back to the floor as it was opened, exactly.
        floor_file = lambda: json.loads(self.api.save_floor(""))["text"]
        self.assertEqual(self._apply(castle + ["boss"], [["level", "99"]])["undo"], 1)
        after_one = floor_file()
        self.assertEqual(self._apply(castle, [["name", "The Second Keep"]], rename=[True])["undo"], 2)
        self.assertNotEqual(floor_file(), after_one)
        back = self._call("edit_undo", "")
        self.assertEqual((back["status"], back["undo"]), ("Undone.", 1))
        self.assertEqual(floor_file(), after_one)
        self.assertEqual(self._call("edit_undo", "")["undo"], 0)
        self.assertEqual(floor_file(), saved)

    def test_an_edit_can_change_just_the_one_place(self):
        self._call("generate", {"floor": "5", "size": "medium", "seed": "4242"})
        castle = ["quadrants", 0, "castle"]
        old = mg.generate(5, "medium", 4242).floor.quadrants[0].castle.name
        done = self._apply(castle, [["name", "Castle Mumbles"]], rename=[False])
        self.assertEqual(done["status"], "Changed Name.")
        self.assertIn(old, done["markdown"], "the boss's name still has the old one in it")

    def test_a_value_that_doesnt_fit_is_refused_and_changes_nothing(self):
        page = self._call("generate", {"floor": "1", "size": "small", "seed": "4242"})
        boss = ["neighborhoods", 0, "boss"]
        bad = self._apply(boss, [["level", "lots"]])
        self.assertEqual(bad["error"], "Level should be a whole number, not 'lots'")
        self.assertEqual(self._apply(["neighborhoods", 0], [["label", "Z"]]), {"nothing": True},
                         "a locked value isn't taken")
        self.assertEqual(self._apply(boss, [["has_stairwell", True]]), {"nothing": True}, "nor one unchanged")
        self.assertEqual(json.loads(self.api.save_floor(""))["text"],
                         mg._floor_json(mg.floor_file_data(mg.generate(1, "small", 4242))) + "\n")
        self.assertIn("isn't there any more", self._apply(["gone", 3], [["name", "x"]])["error"])
        self.assertTrue(page["markdown"])

    def test_a_tap_on_the_map_finds_what_a_click_in_the_app_does(self):
        """The page's map taps use the same areas as the desktop app's clicks,
        in the same order, each named as the editor names it, with the map that
        shows it up close."""
        for case in ({"floor": 1, "size": "medium", "seed": 4242}, {"floor": 5, "size": "medium", "seed": 4242},
                     {"floor": 10, "size": "small", "seed": 4242}):
            page = self._call("generate", {k: str(v) for k, v in case.items()})
            res = mg.generate(**case)
            for m in page["maps"]:
                parts = json.loads(self.api.map_parts(m["suffix"]))
                hits = mg.map_hits(res.floor, m["suffix"], res.boss_stairs)
                self.assertEqual([(tuple(p["path"]), p["shape"], tuple(p["box"])) for p in parts],
                                 [(h.path, h.shape, h.box) for h in hits], f"{case} {m['suffix']}")
                for p in parts:
                    self.assertEqual(p["closer"], mg.part_map(res.floor, p["path"]))
                    self.assertTrue(p["name"].strip())
            if case["floor"] == 1:
                rooms = json.loads(self.api.map_parts("_room_A"))
                self.assertIn("Room A1", [p["name"] for p in rooms])
                self.assertIn("Corridor encounters (2) › 1. ", "".join(p["name"] for p in rooms),
                              "a row says what it is a row of")
        # An edit renames what the map's parts are called.
        self._call("generate", {"floor": "1", "size": "small", "seed": "4242"})
        self._apply(["neighborhoods", 0, "boss"], [["name", "Mumbles the Unbroken"]], rename=[True])
        self.assertIn("Boss — Mumbles the Unbroken", [p["name"] for p in json.loads(self.api.map_parts(""))])
        self._call("reroll", {"text": mg.generate(1, "medium", 4242).markdown, "label": "A"})
        self.assertEqual(json.loads(self.api.map_parts("_room_A")), [], "re-rolled rooms aren't a floor to edit")

    def test_options_a_floor_does_not_take_are_left_out(self):
        page = self._call("generate", {"floor": "11", "size": "medium", "seed": "5", "days": "9"})
        self.assertEqual(page["markdown"], mg.generate(11, "medium", 5).markdown)

    def test_bad_input_comes_back_as_an_error(self):
        for payload, words in (({"floor": "3", "size": "huge"}, "floor 1-2 only"),
                               ({"floor": "3", "seed": "abc"}, "whole number"),
                               ({"floor": "5", "days": "soon"}, "whole number")):
            self.assertIn(words, self._call("generate", payload).get("error", ""), payload)
        self.assertIn("type", self._call("open_boxes", {"type": " "})["error"])
        self.assertIn("error", json.loads(self.api.fan_odds("lots")))

    def test_boxes_open(self):
        res = self._call("open_boxes", {"tier": "Gold", "type": "Benefactor", "floor": "6",
                                        "count": "3", "threat": "fire", "liked": "50"})
        self.assertEqual((res["label"], res["count"], res["floor"]), ("Gold Benefactor Box", 3, 6))
        self.assertEqual(res["markdown"].count("**Gold Benefactor Box**"), 3)
        self.assertIn("prepared for fire", res["markdown"])
        odds = json.loads(self.api.fan_odds("70"))
        self.assertEqual(odds, {k: v for k, v in mg.fan_odds(70).items() if k in odds})

    # -- every option, and the campaign: the desktop app's, on the page ----------

    def setUp(self):
        self.api.campaign_close("")          # each test starts with none open

    def test_every_option_reaches_the_generator(self):
        """The page passes each option as the desktop app's panel does: the
        sliders as whole percents, the Floor 9 and 10 controls as they are."""
        for page, want in (
                ({"floor": "1", "size": "small", "seed": "5", "boss_stairs": False,
                  "stair_chance": "40", "borough_rate": "0"},
                 {"floor": 1, "size": "small", "seed": 5, "boss_stairs": False,
                  "stair_chance": 0.4, "borough_boss_rate": 0.0}),
                ({"floor": "2", "size": "medium", "seed": "8", "stair_chance": "75"},
                 {"floor": 2, "size": "medium", "seed": 8, "stair_chance": 0.75}),
                ({"floor": "9", "size": "small", "seed": "5", "warlords": "generated",
                  "wildcard": True, "winner": " Bone Clan ", "runner_up": "The Dream"},
                 {"floor": 9, "size": "small", "seed": 5, "warlords": "generated",
                  "wildcard": True, "winner": "Bone Clan", "runner_up": "The Dream"}),
                ({"floor": "10", "size": "small", "seed": "5", "vehicle": "biological", "party": "3"},
                 {"floor": 10, "size": "small", "seed": 5, "vehicle": "biological", "party": 3})):
            got = self._call("generate", page)
            res = mg.generate(**want)
            self.assertEqual(got["markdown"], res.markdown, page)
            self.assertEqual([(m["suffix"], m["svg"]) for m in got["maps"]], res.svgs, page)
            self.assertNotEqual(got["markdown"], mg.generate(want["floor"], want["size"], want["seed"]).markdown,
                                f"{page}: the options made no difference")
        # A floor that doesn't take an option leaves it out.
        page = self._call("generate", {"floor": "3", "size": "small", "seed": "5", "party": "4",
                                       "wildcard": True, "stair_chance": "0"})
        self.assertEqual(page["markdown"], mg.generate(3, "small", 5).markdown)
        for payload, words in (({"floor": "1", "stair_chance": "150"}, "from 0 to 100"),
                               ({"floor": "2", "borough_rate": "half"}, "whole number"),
                               ({"floor": "10", "party": "7"}, "from 2 to 4")):
            self.assertIn(words, self._call("generate", payload).get("error", ""), payload)

    def test_a_campaign_on_the_page_is_the_desktop_apps(self):
        """Floors generated in a campaign carry it as the desktop app's do, and
        its file is the one the desktop app writes."""
        self.assertFalse(json.loads(self.api.campaign_state(""))["open"])
        started = json.loads(self.api.campaign_new(""))
        self.assertEqual((started["open"], started["name"], started["met"]), (True, "campaign.json", 0))
        roster = mg.CampaignRoster()
        for floor, seed in ((1, 1), (2, 4), (4, 2)):
            page = self._call("generate", {"floor": str(floor), "size": "small", "seed": str(seed)})
            res = mg.generate(floor, "small", seed, roster=roster)
            roster = res.roster
            self.assertEqual(page["markdown"], res.markdown, f"floor {floor}")
            self.assertEqual(page["carried"], sum(1 for t in res.floor.other_crawlers if t.first_seen != t.floor))
            with tempfile.TemporaryDirectory() as d:
                path = os.path.join(d, "campaign.json")
                mg.save_roster(roster, path)
                with open(path, encoding="utf-8") as f:
                    self.assertEqual(page["campaign"]["text"], f.read(), f"floor {floor}: the desktop app's file")
        c = page["campaign"]
        self.assertEqual([t["name"] for t in c["teams"]], [t.name for t in roster.teams])
        self.assertEqual((c["alive"], c["met"]), (len(roster.active()), len(roster.teams)))
        self.assertEqual(c["board_floor"], 4)
        self.assertEqual([r["name"] for r in c["board"] if r["rank"]], [r.name for r in mg.board(roster)])
        self.assertEqual(c["met_floor"], 4)
        # Opened again from its file, here or after a reload, it is the same campaign.
        again = self._call("campaign_open", {"text": c["text"], "name": "ours.json"})
        self.assertEqual((again["name"], again["text"], again["teams"]), ("ours.json", c["text"], c["teams"]))
        # Floor files don't touch it.
        self.api.open_floor(json.loads(self.api.save_floor(""))["text"])
        self.assertEqual(json.loads(self.api.campaign_state(""))["text"], c["text"])
        # A floor that can't be made leaves it as it was.
        self.assertIn("error", self._call("generate", {"floor": "3", "size": "huge"}))
        self.assertEqual(json.loads(self.api.campaign_state(""))["text"], c["text"])
        # Closed, floors are standalone again.
        self.assertIn("closed", json.loads(self.api.campaign_close(""))["status"])
        page = self._call("generate", {"floor": "2", "size": "small", "seed": "4"})
        self.assertEqual(page["markdown"], mg.generate(2, "small", 4).markdown)
        self.assertNotIn("campaign", page)
        for text, words in (("{nope", "isn't valid JSON"), ("[1, 2]", "isn't a DCC Mapgen campaign"),
                            ('{"version": 99}', "version 99")):
            self.assertIn(words, self._call("campaign_open", {"text": text, "name": "x.json"})["error"])
        self.assertIn("Open or start a campaign", self._call("team_save", {"name": "x"})["error"])

    def test_the_campaign_tabs_change_what_the_desktop_tabs_do(self):
        """Each change goes through the call the desktop app's tab makes, with
        the same checks and the same words for what it did."""
        self.api.campaign_new("")
        for floor, seed in ((1, 1), (4, 2)):
            self._call("generate", {"floor": str(floor), "size": "small", "seed": str(seed)})
        roster = mg.CampaignRoster.from_dict(json.loads(json.loads(self.api.campaign_state(""))["text"]))
        name = roster.teams[0].name
        done = self._call("team_save", {"name": name, "standing": "us", "crawlers": "3",
                                        "outcome": "steady", "report": "with us now"})
        mg.set_status(roster, name, status="with us now", outcome="steady", crawlers=3)
        team = mg.find_team(roster, name)
        team.disposition = "us"
        self.assertEqual(done["text"], json.dumps(roster.to_dict(), indent=2, ensure_ascii=False) + "\n")
        self.assertTrue(done["status"].startswith(name))
        self.assertEqual(done["selected"], name)
        row = next(t for t in done["teams"] if t["name"] == name)
        self.assertEqual((row["standing"], row["crawlers"], row["report"], row["alive"]), ("us", 3, "with us now", True))
        for payload, words in (({"name": name, "standing": " "}, "standing"),
                               ({"name": name, "standing": "wary", "crawlers": "lots"}, "whole number"),
                               ({"name": name, "standing": "wary", "outcome": "exploded"}, "exploded"),
                               ({"name": "Nobody", "standing": "wary"}, "isn't in the campaign")):
            self.assertIn(words, self._call("team_save", payload)["error"], payload)
        added = self._call("team_add", {"name": "The Late Arrivals", "origin": "a bus tour",
                                        "crawlers": "2", "standing": "friendly"})
        self.assertEqual(added["status"], "Added The Late Arrivals; it carries onto the next floor you generate.")
        late = next(t for t in added["teams"] if t["name"] == "The Late Arrivals")
        self.assertEqual((late["shown"], late["standing"], late["met"], late["crawlers"]),
                         ("The Late Arrivals (added)", "friendly", 4, 2), "met on the deepest floor seen")
        self.assertIn("already", self._call("team_add", {"name": "the late arrivals"})["error"])
        # The leaderboard.
        first = added["board"][0]
        moved = self._call("board_save", {"name": first["name"], "rank": "3", "multiplier": "5"})
        self.assertEqual(moved["status"], f"{first['name']}: rank 3, x5, bounty "
                                          f"{next(r for r in moved['board'] if r['name'] == first['name'])['bounty']} gold.")
        self.assertEqual(next(r for r in moved["board"] if r["rank"] == 3)["name"], first["name"])
        off = self._call("board_save", {"name": first["name"], "rank": "", "multiplier": ""})
        self.assertEqual(off["status"], f"{first['name']}: off the list, x5 remembered.")
        self.assertIn("Kill ", next(r for r in off["board"] if r["name"] == first["name"])["kill"])
        dead = json.loads(self.api.board_kill(first["name"]))
        self.assertEqual(dead["status"], f"{first['name']} is dead, on floor 4.")
        self.assertFalse(next(r for r in dead["board"] if r["name"] == first["name"])["alive"])
        back = json.loads(self.api.board_revive(first["name"]))
        self.assertIn("is alive again", back["status"])
        new = self._call("board_add", {"name": "Zev Mudd", "team": "", "race": "Human", "class": "Bard",
                                       "rank": "1", "multiplier": "2"})
        self.assertTrue(new["status"].startswith("Zev Mudd is on the list at rank 1, bounty "))
        self.assertEqual(new["board"][0]["name"], "Zev Mudd")
        self.assertIn("whole numbers", self._call("board_add", {"name": "X", "rank": "top"})["error"])
        us = next(g for g in new["groups"] if g["name"] == name)
        self.assertTrue(us["us"], "the players' own group is offered, to take any race and class")

    def test_no_leaderboard_until_its_floor(self):
        self.api.campaign_new("")
        c = self._call("generate", {"floor": "1", "size": "small", "seed": "1"})["campaign"]
        self.assertIsNone(c["board_floor"])
        self.assertIn("No leaderboard yet", c["board_info"])
        self.assertIn("no leaderboard yet", self._call("board_add", {"name": "X"})["error"])
        self.assertIn("Open or start a campaign", json.loads(self.api.campaign_close(""))["board_info"])

    def test_the_site_holds_everything_it_serves(self):
        sys.path.insert(0, self.WEB)
        import build_site
        with tempfile.TemporaryDirectory() as out:
            with contextlib.redirect_stdout(io.StringIO()):
                build_site.build(out)
            files = json.load(open(os.path.join(out, "files.json"), encoding="utf-8"))
            data = sorted(n for n in os.listdir(os.path.join(ROOT, "data")) if n.endswith(".json"))
            self.assertEqual(files["data"], [f"data/{n}" for n in data])
            pins = json.load(open(os.path.join(self.WEB, "versions.json"), encoding="utf-8"))
            self.assertEqual(files["pyodide"], pins["pyodide"])
            for rel in files["python"] + files["data"]:
                self.assertTrue(os.path.exists(os.path.join(out, rel)), rel)
            sw = open(os.path.join(out, "sw.js"), encoding="utf-8").read()
            self.assertNotIn("__BUILD__", sw)
            self.assertNotIn("__SHELL__", sw)
            shell = json.loads(re.search(r"const SHELL = (\[.*?\]);", sw).group(1))
            for rel in shell:
                self.assertTrue(rel == "./" or os.path.exists(os.path.join(out, rel)), rel)
            self.assertTrue(set(files["python"] + files["data"]) <= set(shell),
                            "a file the page loads would not be there offline")
            html = open(os.path.join(out, "index.html"), encoding="utf-8").read()
            for ref in re.findall(r'(?:href|src)="([^":]+)"', html):
                self.assertTrue(os.path.exists(os.path.join(out, ref)), f"index.html links {ref}")
            manifest = json.load(open(os.path.join(out, "manifest.webmanifest"), encoding="utf-8"))
            for icon in manifest["icons"]:
                self.assertTrue(os.path.exists(os.path.join(out, icon["src"])), icon["src"])


class MapClickTest(unittest.TestCase):
    """Where each map draws the floor's parts, for the desktop app to find the
    part under a click. Checked against the drawing itself: a click on a label
    the map writes picks the part the label belongs to."""

    TEXT = re.compile(r'<text x="([\d.\-]+)" y="([\d.\-]+)" font-size="([\d.]+)" '
                      r'font-weight="\w+" text-anchor="(\w+)"[^>]*>(.*?)</text>')

    @classmethod
    def _labels(cls, svg):
        """(x, y, text) for every label, with x, y a point inside its letters."""
        import html
        nudge = {"start": 3, "middle": 0, "end": -3}
        return [(float(x) + nudge[anchor], float(y) - float(size) / 3, html.unescape(text))
                for x, y, size, anchor, text in cls.TEXT.findall(svg)]

    def _picks(self, res, suffix, wanted, where):
        """wanted: (does a label match, the path a click on it should pick). The
        first label that matches, clicked, picks the path."""
        hits = mg.map_hits(res.floor, suffix, res.boss_stairs)
        labels = self._labels(dict(res.svgs)[suffix])
        for match, path in wanted:
            spots = [(x, y) for x, y, t in labels if match(t, x, y)]
            self.assertTrue(spots, f"{where}: no label on the map for {path}")
            got = mg.hit_at(hits, *spots[0])
            self.assertEqual(got.path if got else None, tuple(path), f"{where}: the label for {path}")
        return hits

    def _in_tree(self, fl, path):
        node = fl
        for key in path:
            self.assertIn(key, [k for k, _ in mg.edit_children(node)], path)
            node = mg.edit_get(node, [key])

    def test_drawing_the_areas_changes_no_map(self):
        for case in corpus.CASES:
            res = mg.generate(**case)
            for suffix, _ in res.svgs:
                mg.map_hits(res.floor, suffix, res.boss_stairs)
            self.assertEqual(mg.floor_svgs(res.floor, res.boss_stairs), res.svgs, corpus.case_id(case))
            self.assertIsNone(getattr(mg._HITS, "found", None), "noting is switched off again")
            # Drawn while noting, a map is the map the app shows.
            mg._HITS.found = []
            try:
                noted = mg.floor_svgs(res.floor, res.boss_stairs)
            finally:
                mg._HITS.found = None
            self.assertEqual(noted, res.svgs, corpus.case_id(case))

    def test_every_area_is_a_part_the_panel_lists_and_on_its_map(self):
        for case in corpus.CASES:
            res = mg.generate(**case)
            for suffix, svg in res.svgs:
                w, h = map(float, re.search(r'width="([\d.]+)" height="([\d.]+)"', svg).groups())
                for a in mg.map_hits(res.floor, suffix, res.boss_stairs):
                    where = f"{corpus.case_id(case)} {suffix} {a.path}"
                    self._in_tree(res.floor, a.path)
                    box = a.bounds()
                    self.assertTrue(0 <= box[0] and 0 <= box[1] and box[2] <= w and box[3] <= h, where)
                    self.assertTrue(a.contains(*a.middle()), f"{where}: its middle is on it")

    def test_every_map_marks_its_parts(self):
        """Every map of every pinned floor can be clicked: none is left out."""
        for case in corpus.CASES:
            res = mg.generate(**case)
            for suffix, _ in res.svgs:
                self.assertTrue(mg.map_hits(res.floor, suffix, res.boss_stairs),
                                f"{corpus.case_id(case)} {mg.map_title(suffix)}")

    def test_floors_1_and_2_overview(self):
        for case in corpus.CASES:
            if case["floor"] not in (1, 2):
                continue
            res = mg.generate(**case)
            fl, where = res.floor, corpus.case_id(case)
            hits = mg.map_hits(fl, "", res.boss_stairs)
            pick = lambda x, y: (mg.hit_at(hits, x, y) or mg.HitArea((), "rect", ())).path
            labels = self._labels(res.svgs[0][1])
            for i, nb in enumerate(fl.neighborhoods):
                # Its name, not its letter: a borough boss's marker sits on the
                # corner four neighborhoods share, over one of their letters.
                cell = next(a for a in hits if a.path == ("neighborhoods", i))
                x, y = next((x, y) for x, y, t in labels
                            if t == mg._fit(nb.name, 22) and cell.contains(x, y))
                self.assertEqual(pick(x, y), ("neighborhoods", i), f"{where}: {nb.label}'s name")
                x, y = next((x, y) for x, y, t in labels if t.startswith("Boss: ")
                            and nb.boss.name.startswith(t[6:].rstrip("…")))
                self.assertEqual(pick(x, y), ("neighborhoods", i, "boss"), f"{where}: {nb.label}'s boss")
            bosses = ([(("top_boss",), fl.top_boss)] if fl.top_boss else []) + \
                [(("city_bosses", k), b) for k, b in fl.city_bosses.items()] + \
                [(("borough_bosses", k), b) for k, b in fl.borough_bosses.items()]
            for path, b in bosses:
                marker = next(a for a in hits if a.path == path and a.shape == "circle")
                self.assertEqual(pick(*marker.box[:2]), path, f"{where}: {path} marker")
                x, y = next((x, y) for x, y, t in labels if t.endswith(f"boss: {b.name} (L{b.level})"))
                self.assertEqual(pick(x, y), path, f"{where}: {path} in the key")

    def test_floors_1_and_2_room_maps(self):
        for case in corpus.CASES:
            if case["floor"] not in (1, 2):
                continue
            res = mg.generate(**case)
            fl, where = res.floor, corpus.case_id(case)
            for i, nb in enumerate(fl.neighborhoods):
                suffix = f"_room_{nb.label}"
                hits = mg.map_hits(fl, suffix)
                pick = lambda x, y: (mg.hit_at(hits, x, y) or mg.HitArea((), "rect", ())).path
                labels = self._labels(dict(res.svgs)[suffix])
                for j, room in enumerate(nb.rooms):
                    want = ("neighborhoods", i, "rooms", j)
                    marker = next(a for a in hits if a.path == want and a.shape == "circle")
                    self.assertEqual(pick(*marker.box[:2]), want, f"{where}: {room.id}'s marker")
                    x, y = next((x, y) for x, y, t in labels if t == room.id)
                    self.assertEqual(pick(x, y), want, f"{where}: {room.id}'s label")
                    x, y = next((x, y) for x, y, t in labels if t.startswith(f"{room.id} {room.kind}:"))
                    self.assertEqual(pick(x, y), want, f"{where}: {room.id} in the list")
                for k, (a_id, b_id, _) in enumerate(nb.corridor_encounters):
                    want = ("neighborhoods", i, "corridor_encounters", k)
                    x, y = next((x, y) for x, y, t in labels if t.startswith(f"{a_id} ↔ {b_id}:"))
                    self.assertEqual(pick(x, y), want, f"{where}: {a_id}–{b_id} in the list")
                    self.assertTrue(any(a.path == want and a.shape == "circle" for a in hits), where)
                x, y = next((x, y) for x, y, t in labels if t.startswith(f"Floor {fl.number} — {nb.label}."))
                self.assertEqual(pick(x, y), ("neighborhoods", i), f"{where}: the map's title")

    def _cases(self, floor):
        for case in corpus.CASES:
            if case["floor"] == floor:
                yield corpus.case_id(case), mg.generate(**case)

    def test_floors_3_and_6(self):
        for floor in (3, 6):
            for where, res in self._cases(floor):
                fl, wanted = res.floor, []
                for i, c in enumerate(fl.cells):
                    # Its square, drawn first: the guild key under the map picks
                    # the settlement too.
                    cell = next((a for a in mg.map_hits(fl, "") if a.path == ("cells", i)),
                                mg.HitArea((), "rect", (0, 0, 0, 0)))
                    inside = lambda x, y, cell=cell: cell.contains(x, y)
                    name = mg._fit(c.name, 22)
                    wanted.append((lambda t, x, y, n=name, f=inside: t == n and f(x, y), ("cells", i)))
                    if isinstance(c, mg.Settlement):
                        if c.quests and not getattr(c, "hostile", False):
                            wanted.append((lambda t, x, y, f=inside: t.startswith("Quests: ") and f(x, y),
                                           ("cells", i, "quests")))
                        wanted.append((lambda t, x, y, f=inside: t.startswith("Mayor L") and f(x, y),
                                       ("cells", i, "mayor")))
                        # Around the town: its mob, and the first boss that may wander in.
                        wanted.append((lambda t, x, y, m=mg._fit(c.mob.name, 30), f=inside: t == m and f(x, y),
                                       ("cells", i, "mob")))
                        w = mg.wanderers(fl, c)
                        if w:
                            wanted.append((lambda t, x, y, f=inside: t.startswith("Wanders in: ") and f(x, y),
                                           ("cells", w[0][0], "boss")))
                        continue
                    mob = mg._fit(c.mob.name, 30)
                    wanted.append((lambda t, x, y, m=mob, f=inside: t == m and f(x, y), ("cells", i, "mob")))
                    if c.boss:
                        wanted.append((lambda t, x, y, f=inside: " boss: " in t and f(x, y), ("cells", i, "boss")))
                    if c.stairwell:
                        wanted.append((lambda t, x, y, s=c.stairwell.label, f=inside: t.split(" (")[0] == s and f(x, y),
                                       ("cells", i, "stairwell")))
                    if c.camp:
                        party = next(k for k, h in enumerate(fl.hunters) if h.camp_region == c.label)
                        wanted.append((lambda t, x, y, n=mg._fit(c.camp, 14), f=inside: t == n and f(x, y),
                                       ("hunters", party)))
                for k, sw in enumerate(fl.stairs):
                    wanted.append((lambda t, x, y, s=sw: t.startswith(f"{s.label} ({s.region_label}): "), ("stairs", k)))
                wanted.append((lambda t, x, y: t == "ELITE", ("elite",)))
                wanted.append((lambda t, x, y: t.startswith("Elite: "), ("elite",)))
                hits = self._picks(res, "", wanted, where)
                for a in hits:
                    if a.shape == "circle" and a.path[-1] == "boss":
                        self.assertEqual(mg.hit_at(hits, *a.middle()).path, a.path, f"{where}: a boss's marker")

    def test_floor_4(self):
        for where, res in self._cases(4):
            fl, wanted = res.floor, []
            hits = mg.map_hits(fl, "")
            for i, ln in enumerate(fl.lines):
                wanted.append((lambda t, x, y, c=ln.color: t == c, ("lines", i)))
                for j, st in enumerate(ln.stations):
                    here = ("lines", i, "stations", j)
                    dot = next(a for a in hits if a.path == here and a.shape == "circle")
                    self.assertEqual(mg.hit_at(hits, *dot.middle()).path, here, f"{where}: {here}'s marker")
                    # Its number, under its marker: the same number is on other lines.
                    wanted.append((lambda t, x, y, n=st.number, d=dot: t == str(n) and abs(x - d.box[0]) < 1
                                   and 0 < y - d.box[1] < 30, here))
            for g, gs in enumerate(fl.ghoul_stations):
                first = " ".join(gs["name"].split()[:(len(gs["name"].split()) + 1) // 2])
                # Over its own column: two names can start with the same word.
                column = next(a.box[0] for a in hits if a.shape == "circle" and a.path[-2:-1] == ("stations",)
                              and mg.edit_get(fl, list(a.path)).number == gs["number"])
                wanted.append((lambda t, x, y, w=first, cx=column: t == w and abs(x - cx) < 1 and y < 100,
                               ("ghoul_stations", g)))
            c4 = mg.FLOOR4_CFG
            for label, part in (("Trainyard", "yards"), (f"DEPOT {c4['depot']}", "depot"),
                                ("MIMIC", "mimic_spawn"), ("END OF LINE", "hr")):
                wanted.append((lambda t, x, y, w=label: t == w, (part,)))
            for k, t_ in enumerate(fl.named):
                wanted.append((lambda t, x, y, n=t_.name: t.startswith(f"{n}: "), ("named", k)))
            self._picks(res, "", wanted, where)

    def test_floor_5(self):
        for where, res in self._cases(5):
            fl, wanted = res.floor, []
            for qi, q in enumerate(fl.quadrants):
                at = ("quadrants", qi)
                wanted += [(lambda t, x, y, n=q.name.upper(): t == n, at),
                           (lambda t, x, y, n=q.mob.name: t.startswith(f"{n} L"), at + ("mob",)),
                           (lambda t, x, y, n=mg._fit(q.castle.name, 30): t == n, at + ("castle",)),
                           (lambda t, x, y, lv=q.castle.boss.level: f" boss L{lv}" in t, at + ("castle", "boss"))]
                if q.faction:
                    wanted.append((lambda t, x, y, n=mg._fit(q.faction.name, 30): t == n, at + ("faction",)))
            wanted.append((lambda t, x, y: t.startswith("Factions: "), ("factions",)))
            hits = self._picks(res, "", wanted, where)
            for qi, _ in enumerate(fl.quadrants):
                wedge = next(a for a in hits if a.path == ("quadrants", qi) and a.shape == "sector")
                cx, cy, r0, r1, a0, a1 = wedge.box
                # Out near the rim, between the words and the castle.
                a = math.radians(a0 + (a1 - a0) * 0.25)
                spot = (cx + 0.93 * r1 * math.cos(a), cy + 0.93 * r1 * math.sin(a))
                self.assertEqual(mg.hit_at(hits, *spot).path, ("quadrants", qi), where)

    def test_floor_8(self):
        for where, res in self._cases(8):
            fl, wanted = res.floor, []
            hits = mg.map_hits(fl, "")
            for zi, z in enumerate(fl.zones):
                wanted.append((lambda t, x, y, n=z.label: t == n, ("zones", zi)))
                wedge = next(a for a in hits if a.path == ("zones", zi))
                cx, cy, r0, r1, a0, a1 = wedge.box
                a = math.radians(a0 + (a1 - a0) * 0.15)
                spot = (cx + (r0 + 0.9 * (r1 - r0)) * math.cos(a), cy + (r0 + 0.9 * (r1 - r0)) * math.sin(a))
                self.assertEqual(mg.hit_at(hits, *spot).path, ("zones", zi), f"{where}: zone {z.label}")
                self.assertFalse(z.deckmasters, f"{where}: a deckmaster in the squad's own region")
            if fl.race_home:
                wanted.append((lambda t, x, y: t == "DROP", ("race_home",)))
                wanted.append((lambda t, x, y: t.startswith("Phase 3: DROP is where you land"),
                               ("race_home",)))
            self._picks(res, "", wanted, where)
            self.assertIsNone(mg.hit_at(hits, 500, 500), "the start in the middle is no zone")
            # Phase 2's region: its zones, and the deckmasters in them.
            base, wanted = ("phase2", "region", "zones"), []
            hits = mg.map_hits(fl, "_phase2")
            for zi, z in enumerate(fl.phase2.region.zones):
                wanted.append((lambda t, x, y, n=z.label: t == n, base + (zi,)))
                wedge = next(a for a in hits if a.path == base + (zi,))
                if z.deckmasters:
                    dm = next(k for k, d in enumerate(fl.deckmasters) if d.number == z.deckmasters[0])
                    wanted.append((lambda t, x, y, w=z.deckmasters, c=wedge: t == "DM " + ",".join(f"#{d}" for d in w)
                                   and c.contains(x, y), ("deckmasters", dm)))
            self._picks(res, "_phase2", wanted, where)
            # The region a squad without a key goes to: its key-holders, by name.
            wanted = [(lambda t, x, y, n=mg._fit(h.name, 18): t == n, ("no_key", "holders", k))
                      for k, h in enumerate(fl.no_key.holders)]
            wanted.append((lambda t, x, y: t.startswith("A number is where a key-holder is dropped"),
                           ("no_key",)))
            self._picks(res, "_phase3", wanted, where)
            for suffix in ("_phase2", "_phase3"):
                for a in mg.map_hits(fl, suffix):
                    mg.edit_get(fl, a.path)         # every part a map names is there

    def test_floor_9(self):
        for where, res in self._cases(9):
            fl, wanted = res.floor, []
            for ti, t_ in enumerate(fl.teams):
                wanted.append((lambda t, x, y, n=f"{t_.slot}. {t_.name}": t == n, ("teams", ti)))
            hits = self._picks(res, "", wanted, where)
            for si, _ in enumerate(fl.stairs):
                icon = next(a for a in hits if a.path == ("stairs", si))
                self.assertEqual(mg.hit_at(hits, *icon.middle()).path, ("stairs", si), where)
            self.assertIsNone(mg.hit_at(hits, 500, 520), "Larracos in the middle is no team's")

    def test_floor_10(self):
        for where, res in self._cases(10):
            fl = res.floor
            for hi, h in enumerate(fl.heats):
                at = ("heats", hi)
                wanted = [(lambda t, x, y, n=h.number: t.startswith(f"Heat {n} — "), at),
                          (lambda t, x, y: t.startswith("Twist: "), at)]
                if h.rivals:
                    wanted.append((lambda t, x, y: t.startswith("Field: "), at + ("rivals",)))
                for k, sg in enumerate(h.segments):
                    wanted += [(lambda t, x, y, n=k + 1: t == str(n), at + ("segments", k)),
                               (lambda t, x, y, w=mg._fit(sg.hazard, 26): t == w, at + ("segments", k))]
                self._picks(res, f"_heat{h.number}", wanted, f"{where} heat {h.number}")

    def test_floor_11(self):
        for where, res in self._cases(11):
            fl = res.floor
            wanted = [(lambda t, x, y: t == "ARENA", ("boss",)),
                      (lambda t, x, y: t.startswith("Floor boss: "), ("boss",)),
                      (lambda t, x, y: t.startswith("Arena roster: "), ("formers",))]
            for i, (_, ev) in enumerate(fl.route_events):
                wanted.append((lambda t, x, y, w=mg._fit(ev, 44): t == w, ("route_events", i)))
            self._picks(res, "", wanted, where)

    def test_floor_7(self):
        for where, res in self._cases(7):
            fl, wanted = res.floor, []
            hits = mg.map_hits(fl, "")
            for i, h in enumerate(fl.hubs):
                card = next(a for a in hits if a.path == ("hubs", i))
                inside = lambda x, y, c=card: c.contains(x, y)
                wanted.append((lambda t, x, y, n=mg._fit(h.name, 24), f=inside: t == n and f(x, y), ("hubs", i)))
                for j, tube in enumerate(h.tubes):
                    wanted.append((lambda t, x, y, s=f"Lv {tube.threat} \u2192 {tube.to} ", f=inside:
                                   t.startswith(s) and f(x, y), ("hubs", i, "tubes", j)))
            wanted.append((lambda t, x, y, s=f"Janitors: {fl.pursuer.name} ": t.startswith(s),
                           ("pursuer",)))
            self._picks(res, "", wanted, where)

    def test_a_part_names_the_map_that_shows_it_up_close(self):
        """What a double-click on the map goes to: a neighborhood's room map
        for the neighborhood or anything in it, a heat's map for the heat."""
        for case in corpus.CASES:
            res = mg.generate(**case)
            fl, where = res.floor, corpus.case_id(case)
            maps = [s for s, _ in res.svgs]
            if isinstance(fl, mg.Floor):
                for i, nb in enumerate(fl.neighborhoods):
                    for path in (("neighborhoods", i), ("neighborhoods", i, "boss"),
                                 ("neighborhoods", i, "rooms", len(nb.rooms) - 1)):
                        self.assertEqual(mg.part_map(fl, path), f"_room_{nb.label}", f"{where} {path}")
                    self.assertIn(f"_room_{nb.label}", maps, where)
                for name in fl.borough_bosses:
                    self.assertIsNone(mg.part_map(fl, ("borough_bosses", name)), where)
                self.assertIsNone(mg.part_map(fl, ("neighborhoods",)), where)
            elif isinstance(fl, mg.Floor10):
                for k, heat in enumerate(fl.heats):
                    suffix = mg.part_map(fl, ("heats", k))
                    self.assertIn(suffix, maps, where)
                    self.assertEqual(mg.map_title(suffix), f"Heat {heat.number}", where)
            else:
                self.assertIsNone(mg.part_map(fl, next(iter(mg.edit_children(fl)))[:1]), where)

    def test_a_click_finds_what_is_on_top(self):
        under = mg.HitArea(("neighborhoods", 0), "rect", (0, 0, 100, 100))
        over = mg.HitArea(("neighborhoods", 0, "boss"), "circle", (50, 50, 10))
        self.assertEqual(mg.hit_at([under, over], 52, 52), over)
        self.assertEqual(mg.hit_at([under, over], 5, 5), under)
        self.assertIsNone(mg.hit_at([under, over], 150, 5))
        self.assertTrue(over.contains(60, 50) and not over.contains(60.5, 51))
        self.assertFalse(over.contains(58, 58), "a marker is round: its box's corner is not on it")

    def test_noting_in_one_thread_takes_nothing_from_another(self):
        """The desktop app draws floors in a worker thread while it asks where a
        map's parts are on its own: neither sees the other's."""
        fl = mg.generate(1, "medium", 4242).floor
        alone = len(mg.map_hits(fl, ""))
        stop, other = threading.Event(), mg.generate(1, "large", 4242).floor

        def draw():
            while not stop.is_set():
                mg.floor_svgs(other)

        # Threads take turns far more often than usual, so the two are drawing
        # at the same time.
        switch = sys.getswitchinterval()
        sys.setswitchinterval(1e-6)
        t = threading.Thread(target=draw)
        t.start()
        try:
            counts = {len(mg.map_hits(fl, "")) for _ in range(40)}
        finally:
            stop.set()
            t.join()
            sys.setswitchinterval(switch)
        self.assertEqual(counts, {alone})


class CrossingTest(unittest.TestCase):
    """Where Floors 1 and 2's neighborhoods cross into the ones beside them: a
    room on each side of every edge two of them share, said in the write-up and
    drawn on both room maps."""

    @staticmethod
    def _floors():
        for case in corpus.CASES:
            if case["floor"] in (1, 2):
                yield corpus.case_id(case), mg.generate(**case)

    def test_every_shared_edge_has_one_crossing_each_way(self):
        for where, res in self._floors():
            fl = res.floor
            owner = {r.id: nb for nb in fl.neighborhoods for r in nb.rooms}
            for nb in fl.neighborhoods:
                beside = {o.label for o in fl.neighborhoods
                          if abs(o.row - nb.row) + abs(o.col - nb.col) == 1}
                into = [owner[t].label for _, t in nb.crossings]
                self.assertEqual(sorted(into), sorted(beside), f"{where} {nb.label}: one into each neighbor")
                kinds = {r.id: r.kind for r in nb.rooms}
                for here, there in nb.crossings:
                    self.assertIn(here, kinds, where)
                    self.assertIn((there, here), owner[there].crossings, f"{where}: {here} and {there} both ways")
                    self.assertNotIn(kinds[here], mg.NO_CROSSING, f"{where}: {here} is a {kinds[here]}")
                # The Entrance is the way in from a neighbor nearer the floor's entry,
                # and the entry neighborhood's Entrance is where the floor starts.
                at_entrance = [owner[t] for h, t in nb.crossings if h == nb.rooms[0].id]
                if nb.is_entry:
                    self.assertEqual(at_entrance, [], where)
                else:
                    self.assertEqual(len(at_entrance), 1, f"{where} {nb.label}")
                    self.assertLess(at_entrance[0].distance, nb.distance, where)
                # A different room for each neighbor, while there are enough of them.
                plain = [r for r in nb.rooms if r.kind not in mg.NO_CROSSING and r.kind != "Entrance"]
                others = [h for h, _ in nb.crossings if h != nb.rooms[0].id]
                if len(plain) >= len(others):
                    self.assertEqual(len(set(others)), len(others), f"{where} {nb.label}")

    def test_crossings_change_nothing_else_on_the_floor(self):
        """Drawn from a stream of their own: the floor is the one generated
        before crossings were kept, with its crossings added."""
        for case in ({"floor": 1, "size": "large", "seed": 4242}, {"floor": 2, "size": "huge", "seed": 77}):
            with mock.patch.object(mg.Generator, "make_crossings", lambda self, nbhds: None), \
                 mock.patch.object(mg.Generator, "make_chamber_ways", lambda self, *a: None):
                without = mg.generate(**case).floor
            fl = mg.generate(**case).floor
            self.assertTrue(any(nb.crossings for nb in fl.neighborhoods))
            self.assertTrue(any(nb.chamber_ways for nb in fl.neighborhoods))
            for nb in fl.neighborhoods:
                nb.crossings, nb.chamber_ways = [], []
            self.assertEqual(mg.snapshot_floor(fl), mg.snapshot_floor(without), case)
            # And chamber ways, drawn after, leave the crossings as they were.
            with mock.patch.object(mg.Generator, "make_chamber_ways", lambda self, *a: None):
                crossed = mg.generate(**case).floor
            self.assertEqual([nb.crossings for nb in crossed.neighborhoods],
                             [nb.crossings for nb in mg.generate(**case).floor.neighborhoods], case)

    def test_the_write_up_says_where_each_room_crosses(self):
        for where, res in self._floors():
            fl = res.floor
            owner = {r.id: nb for nb in fl.neighborhoods for r in nb.rooms}
            lines = {l.split("**")[1].split()[0]: l for l in res.markdown.splitlines()
                     if re.match(r"  - \*\*[A-Z]+\d+ ", l) and "→ connects to" in l}
            for nb in fl.neighborhoods:
                for here, there in nb.crossings:
                    o = owner[there]
                    side = {(-1, 0): "north", (1, 0): "south", (0, -1): "west", (0, 1): "east"}[
                        (o.row - nb.row, o.col - nb.col)]
                    self.assertIn(f"{side} into {there} ({o.label}. {o.name})", lines[here], where)

    def test_room_maps_draw_each_crossing_at_its_edge(self):
        for where, res in self._floors():
            fl = res.floor
            for i, nb in enumerate(fl.neighborhoods):
                suffix = f"_room_{nb.label}"
                svg = dict(res.svgs)[suffix]
                hits = mg.map_hits(fl, suffix)
                rooms = {a.path[3]: a.box for a in hits if a.shape == "circle" and a.path[:3] == ("neighborhoods", i, "rooms")}
                xs = [b[0] for b in rooms.values()]
                ys = [b[1] for b in rooms.values()]
                tags = [a for a in hits if a.path[0] == "neighborhoods" and a.path[1] != i]
                self.assertEqual(len(tags), len(nb.crossings), f"{where} {nb.label}")
                owner = {r.id: (j, k, o) for j, o in enumerate(fl.neighborhoods) for k, r in enumerate(o.rooms)}
                for here, there in nb.crossings:
                    j, k, o = owner[there]
                    tag = next(a for a in tags if a.path == ("neighborhoods", j, "rooms", k))
                    x, y, w, h = tag.box
                    side = (o.row - nb.row, o.col - nb.col)
                    edge = {(-1, 0): y + h < min(ys), (1, 0): y > max(ys),
                            (0, -1): x + w < min(xs), (0, 1): x > max(xs)}[side]
                    self.assertTrue(edge, f"{where} {nb.label}: the tag for {there} on its own side")
                    self.assertEqual(mg.hit_at(hits, *tag.middle()).path, tag.path, where)
                    # A double-click on it goes to the room map it comes out in.
                    self.assertEqual(mg.part_map(fl, tag.path), f"_room_{o.label}", where)
                    self.assertIn(f"({there})</text>", svg, where)
                # No way runs through a room but its own: the crossings' and the
                # chamber ways' alike.
                ways = re.findall(r'<polyline points="([^"]+)" fill="none" stroke="#[0-9a-f]+"', svg)
                self.assertEqual(len(ways), len(nb.crossings) + len(nb.chamber_ways), where)
                # No two tags sit on each other, and none is on the room list.
                boxes = [a.bounds() for a in hits if a.path[0] != "neighborhoods" or a.path[1] != i]
                for k, b1 in enumerate(boxes):
                    for b2 in boxes[k + 1:]:
                        self.assertFalse(b1[0] < b2[2] and b2[0] < b1[2] and b1[1] < b2[3] and b2[1] < b1[3],
                                         f"{where} {nb.label}: two tags overlap")
                # The list of rooms starts below every tag.
                listed = float(re.search(r'<text x="30" y="([\d.]+)"[^>]*>Rooms:</text>', svg).group(1))
                for a in hits:
                    if a.path[0] != "neighborhoods" or a.path[1] != i:       # every tag, corners too
                        self.assertLess(a.bounds()[3], listed - 14, f"{where} {nb.label}: a tag on the room list")
                # No two ways run up or down together.
                runs = []
                for way in ways:
                    pts = [tuple(map(float, p.split(","))) for p in way.split()]
                    runs += [(ax, min(ay, by), max(ay, by)) for (ax, ay), (bx, by) in zip(pts, pts[1:]) if ax == bx]
                for k, (x1, lo1, hi1) in enumerate(runs):
                    for x2, lo2, hi2 in runs[k + 1:]:
                        if lo1 < hi2 and lo2 < hi1:
                            self.assertGreaterEqual(abs(x1 - x2), 6, f"{where} {nb.label}: two ways run together")
                centres = [(b[0], b[1]) for b in rooms.values()]
                for way in ways:
                    pts = [tuple(map(float, p.split(","))) for p in way.split()]
                    start = pts[0]
                    for (ax, ay), (bx, by) in zip(pts, pts[1:]):
                        for cx, cy in centres:
                            if (cx, cy) == start:
                                continue
                            t = max(0.0, min(1.0, ((cx - ax) * (bx - ax) + (cy - ay) * (by - ay))
                                             / max((bx - ax) ** 2 + (by - ay) ** 2, 1e-9)))
                            near = math.hypot(ax + t * (bx - ax) - cx, ay + t * (by - ay) - cy)
                            self.assertGreater(near, 12, f"{where} {nb.label}: a way through the room at {cx, cy}")

    def test_a_floor_without_crossings_still_opens(self):
        """A floor file saved before crossings and chamber ways were kept has
        none, and draws."""
        res = mg.generate(1, "medium", 4242)
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "old" + mg.FLOOR_FILE_SUFFIX)
            mg.save_floor_file(res, path)
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            for nb in data["data"]["neighborhoods"]:
                del nb["crossings"], nb["chamber_ways"]
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f)
            old = mg.open_floor_file(path)
        self.assertTrue(all(not nb.crossings and not nb.chamber_ways for nb in old.floor.neighborhoods))
        self.assertNotIn("; crossing ", old.markdown)      # a room can be "a tunnel crossing"
        self.assertNotIn("boss chamber (", old.markdown)
        self.assertNotIn("Reached from", old.markdown)
        self.assertNotIn("<polyline", dict(old.svgs)["_room_A"])

    # -- the boss chambers at the corners ---------------------------------------

    def test_each_chamber_has_a_way_in_from_each_neighborhood_around_it(self):
        """A borough's chamber from its four neighborhoods, at the corner they
        share; a city's from the four around its middle; the top boss's from the
        four at the floor's middle. None into a borough with no boss."""
        for where, res in self._floors():
            fl, n = res.floor, res.floor.grid
            for nb in fl.neighborhoods:
                want = {}
                if nb.borough in fl.borough_bosses:
                    mates = [o for o in fl.neighborhoods if o.borough == nb.borough]
                    want["borough"] = self._toward(nb, mates)
                if n >= 4:
                    mates = [o for o in fl.neighborhoods if o.city == nb.city]
                    rows = sorted({o.row for o in mates})
                    cols = sorted({o.col for o in mates})
                    middle = [o for o in mates if o.row in rows[1:3] and o.col in cols[1:3]]
                    if nb in middle:
                        want["city"] = self._toward(nb, middle)
                if fl.top_boss is not None and nb.row in (n // 2 - 1, n // 2) and nb.col in (n // 2 - 1, n // 2):
                    want["top"] = self._toward(nb, [o for o in fl.neighborhoods if o.row in (n // 2 - 1, n // 2)
                                                    and o.col in (n // 2 - 1, n // 2)])
                got = {tier: corner for _, tier, corner in nb.chamber_ways}
                self.assertEqual(got, want, f"{where} {nb.label}")
                kinds = {r.id: r.kind for r in nb.rooms}
                for here, _, _ in nb.chamber_ways:
                    self.assertNotIn(kinds[here], mg.NO_CROSSING | {"Entrance"}, f"{where} {here}")
                plain = [r for r in nb.rooms if r.kind not in mg.NO_CROSSING and r.kind != "Entrance"]
                used = [h for h, _ in nb.crossings if h != nb.rooms[0].id] + [h for h, _, _ in nb.chamber_ways]
                if len(plain) >= len(used):
                    self.assertEqual(len(set(used)), len(used), f"{where} {nb.label}: a room each")

    @staticmethod
    def _toward(nb, around):
        """Which corner of a neighborhood the middle of a group of them is at."""
        r = sum(o.row for o in around) / len(around)
        c = sum(o.col for o in around) / len(around)
        return ("south" if r > nb.row else "north") + ("east" if c > nb.col else "west")

    def test_the_write_up_says_which_rooms_lead_into_each_chamber(self):
        for where, res in self._floors():
            fl = res.floor
            for nb in fl.neighborhoods:
                for here, tier, corner in nb.chamber_ways:
                    boss = mg.chamber_boss(fl, nb, tier)[0]
                    line = next(l for l in res.markdown.splitlines() if l.startswith(f"  - **{here} "))
                    self.assertIn(f"way {corner} into the {mg.chamber_word(fl, tier)} boss chamber ({boss.name})",
                                  line, where)
            # Each boss's section lists the rooms with a way in.
            for bname, b in fl.borough_bosses.items():
                rooms = [h for nb in fl.neighborhoods if nb.borough == bname
                         for h, t, _ in nb.chamber_ways if t == "borough"]
                self.assertEqual(len(rooms), 4, where)
                self.assertIn(f"- **Reached from:** {', '.join(rooms)}", res.markdown, where)

    def test_room_maps_put_each_chamber_in_its_corner(self):
        for where, res in self._floors():
            fl = res.floor
            for i, nb in enumerate(fl.neighborhoods):
                suffix = f"_room_{nb.label}"
                hits = mg.map_hits(fl, suffix)
                rooms = [a.box for a in hits if a.shape == "circle" and a.path[:3] == ("neighborhoods", i, "rooms")]
                for here, tier, corner in nb.chamber_ways:
                    path = mg.chamber_boss(fl, nb, tier)[1]
                    tag = next(a for a in hits if a.path == path)
                    x0, y0, x1, y1 = tag.bounds()
                    north = y1 < min(r[1] for r in rooms)
                    south = y0 > max(r[1] for r in rooms)
                    west = x1 < min(r[0] for r in rooms) + 160
                    east = x0 > max(r[0] for r in rooms) - 160
                    self.assertTrue((north if corner.startswith("north") else south)
                                    and (east if corner.endswith("east") else west),
                                    f"{where} {nb.label}: the {tier} chamber in its {corner} corner")
                    self.assertEqual(mg.hit_at(hits, *tag.middle()).path, path, where)
                    self.assertIn(mg.chamber_boss(fl, nb, tier)[0].name[:12], dict(res.svgs)[suffix])


class ReRollTest(unittest.TestCase):
    """File → Re-roll rooms (--rooms-for): new rooms for one neighborhood of a
    write-up this script saved, keeping the ways out its old rooms had."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.res = mg.generate(1, "large", 4242)
        self.path = os.path.join(self.tmp.name, "floor.md")
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(self.res.markdown)

    def tearDown(self):
        self.tmp.cleanup()

    def test_it_reads_a_write_up_this_version_saves(self):
        for nb in self.res.floor.neighborhoods:
            new, rr = mg.regenerate_rooms(self.path, nb.label, 1, size="large", seed=99)
            self.assertEqual((new.name, new.boss.name, new.boss.has_stairwell),
                             (nb.name, nb.boss.name, nb.boss.has_stairwell), nb.label)
            self.assertTrue(rr.markdown.startswith(f"### {nb.label}. {nb.name}"))

    def test_the_ways_out_are_kept(self):
        for old in self.res.floor.neighborhoods:
            new, rr = mg.regenerate_rooms(self.path, old.label, 1, size="large", seed=99)
            ids = {r.id for r in new.rooms}
            plain = {r.id for r in new.rooms if r.kind not in mg.NO_CROSSING and r.kind != "Entrance"}
            # The same rooms next door, each the same way round, in the same order.
            self.assertEqual([t for _, t in new.crossings], [t for _, t in old.crossings], old.label)
            moved = []
            for (h0, t), (h1, _) in zip(old.crossings, new.crossings):
                self.assertIn(h1, ids)
                if h0 == old.rooms[0].id:
                    self.assertEqual(h1, new.rooms[0].id, f"{old.label}: the Entrance is still the way in")
                elif h0 in plain:
                    self.assertEqual(h1, h0, f"{old.label}: {t} still comes out in {h0}")
                else:
                    self.assertIn(h1, plain)
                    moved.append(f"is from {h1} now, not {h0}.")
            self.assertEqual([(tier, c) for _, tier, c in new.chamber_ways],
                             [(tier, c) for _, tier, c in old.chamber_ways], old.label)
            for (h0, _, _), (h1, _, _) in zip(old.chamber_ways, new.chamber_ways):
                if h1 != h0:
                    moved.append(f"is from {h1} now, not {h0}.")
            # What moved is said; nothing else is.
            listed = [l for l in rr.markdown.splitlines() if l.startswith("  - The ")]
            self.assertEqual(len(listed), len(moved), old.label)
            for m in moved:
                self.assertTrue(any(l.endswith(m) for l in listed), f"{old.label}: {m}")
            # The rooms' lines and the room map say where each goes.
            fl = rr.floor
            owner = {r.id: n for n in fl.neighborhoods for r in n.rooms}
            for r in new.rooms:
                self.assertIn(mg.room_ways(fl, new, r.id, owner), rr.markdown)
            svg = rr.svgs[0][1]
            for _, t in new.crossings:
                self.assertIn(f"({t})</text>", svg, old.label)
            for _, tier, _ in old.chamber_ways:
                boss = mg.chamber_boss(self.res.floor, old, tier)[0]
                self.assertIn(mg._fit(boss.name, 21).replace("&", "&amp;").replace('"', "&quot;")[:12], svg)

    def test_a_write_up_from_before_ways_out_still_re_rolls(self):
        with open(self.path, encoding="utf-8") as f:
            text = f.read()
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(re.sub(r"; (crossing|way) [^\n]*", "", text))
        new, rr = mg.regenerate_rooms(self.path, "F", 1, size="large", seed=99)
        self.assertEqual((new.crossings, new.chamber_ways), ([], []))
        self.assertNotIn("<polyline", rr.svgs[0][1])

    def test_the_command_line_re_rolls_too(self):
        r = subprocess.run([sys.executable, os.path.join(ROOT, "dcc_mapgen.py"), "--rooms-for", self.path,
                            "--rooms-for-label", "F", "--seed", "99"],
                           capture_output=True, text=True, encoding="utf-8",
                           env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        self.assertEqual(r.returncode, 0, r.stderr)
        f_nb = next(nb for nb in self.res.floor.neighborhoods if nb.label == "F")
        self.assertTrue(f_nb.crossings)
        for _, there in f_nb.crossings:
            self.assertIn(f"into {there} (", r.stdout)


class ScreenReaderTest(unittest.TestCase):
    """What a write-up gives someone who can't see its maps. A grid drawn in
    characters is read out as brackets and symbols, so each floor's layout is a
    table, its rows and columns named, what is in each cell in words; and every
    map names the section of the write-up that tells what it shows."""

    GRID_FLOORS = (1, 2, 3, 6)

    @staticmethod
    def _layout(md):
        return md.split("\n## Layout\n", 1)[1].split("\n## ", 1)[0]

    @staticmethod
    def _zones(fl):
        """(label, row, col, what is there) for each cell of a grid floor."""
        if hasattr(fl, "neighborhoods"):
            return [(nb.label, nb.row, nb.col,
                     {"entry": nb.is_entry, "hidden stairwell": bool(nb.hidden_stairs)})
                    for nb in fl.neighborhoods]
        out = []
        for i, c in enumerate(fl.cells):
            town = isinstance(c, mg.Settlement)
            out.append((c.label, i // fl.grid, i % fl.grid, {
                "settlement": town and not getattr(c, "hostile", False),
                "Zockau": town and getattr(c, "hostile", False),
                "river": getattr(c, "on_river" if town else "river", False),
                "entry": not town and c.is_entry,
                "stairwell": not town and bool(c.stairwell),
                "boss": not town and bool(c.boss),
                "hunter camp": not town and bool(getattr(c, "camp", False)),
            }))
        return out

    def test_every_grid_is_a_table_of_words(self):
        for case in corpus.CASES:
            if case["floor"] not in self.GRID_FLOORS:
                continue
            res = mg.generate(**case)
            where = corpus.case_id(case)
            part = self._layout(res.markdown)
            self.assertNotIn("```", part, where)
            n = res.floor.grid
            rows = [line for line in part.splitlines() if line.startswith("|")]
            if n == 1:
                self.assertEqual(rows, [], f"{where}: one cell needs no table")
            else:
                self.assertEqual(len(rows), n + 2, where)
                self.assertEqual(len({len(r) for r in rows}), 1, f"{where}: columns line up in the file")
                cells = [[c.strip() for c in r.strip("|").split("|")] for r in rows]
                head = cells[0]
                self.assertEqual((head[1], head[-1]), ("1 west", f"{n} east"), where)
                self.assertEqual((cells[2][0], cells[-1][0]), ("1 north", f"{n} south"), where)
                body = cells[2:]
                for label, r, c, there in self._zones(res.floor):
                    text = body[r][c + 1]
                    self.assertTrue(text == label or text.startswith(label + ": "),
                                    f"{where}: {label} belongs at row {r + 1}, column {c + 1}, not {text!r}")
                    words = set(text.split(": ", 1)[1].split(", ")) if ": " in text else set()
                    words = {w.split(" ", 1)[1] if w[0].isdigit() else w for w in words}
                    self.assertEqual(words, {w for w, on in there.items() if on}, f"{where}: {label}")
            # The list under it says the same, kind by kind.
            listed = dict(re.findall(r"^- \*\*(.+?):\*\* (.+)$", part, re.M))
            for word in {w for *_, there in self._zones(res.floor) for w in there}:
                labels = [z[0] for z in self._zones(res.floor) if z[3][word]]
                key = next((k for k in listed if k.lower().rstrip("s").startswith(word.lower())
                            or k.lower().startswith(word.lower())), None)
                if not labels:
                    self.assertIsNone(key, f"{where}: {word} listed with nowhere to be")
                    continue
                self.assertIsNotNone(key, f"{where}: {word} not listed")
                self.assertEqual([x.split(" (")[0] for x in listed[key].split(", ")], labels, where)

    def test_two_hidden_stairwells_are_counted(self):
        fl = mg.generate(1, "medium", 4242).floor
        nb = next(n for n in fl.neighborhoods if not n.hidden_stairs and not n.is_entry)
        nb.hidden_stairs = ["behind the vending machine", "under the stage"]
        part = "\n".join(mg.render_layout(fl))
        self.assertIn(f"| {nb.label}: 2 hidden stairwells", part)
        self.assertRegex(part, rf"\*\*Hidden stairwells:\*\* .*\b{nb.label} \(2\)")

    def test_the_threat_scan_reads_past_the_layout(self):
        """The layout says where a river runs, cell by cell; it isn't six signs
        of deep water. Suggestions come out as if it weren't there."""
        for case in corpus.CASES:
            if case["floor"] not in self.GRID_FLOORS:
                continue
            body = mg.floor_body(mg.generate(**case).markdown)
            cut = re.sub(r"\n## Layout\n.*?(?=\n## )", "", body, flags=re.S)
            self.assertNotEqual(cut, body)
            self.assertEqual(mg.threat_suggestions(body), mg.threat_suggestions(cut),
                             corpus.case_id(case))

    def test_every_map_names_where_it_is_told_in_words(self):
        for case in corpus.CASES:
            res = mg.generate(**case)
            heads = re.findall(r"^#{2,3} (.+)$", res.markdown, re.M)
            for suffix, _ in res.svgs:
                section = mg.map_section(res.markdown, res.number, suffix)
                where = f"{corpus.case_id(case)} {mg.map_title(suffix)}"
                self.assertIn(section, heads, where)
                if suffix.startswith("_room_"):
                    self.assertTrue(section.startswith(suffix[len("_room_"):] + ". "), where)
                elif suffix.startswith("_heat"):
                    self.assertTrue(section.startswith(f"Heat {suffix[len('_heat'):]} "), where)
                elif suffix in mg.MAP_TITLES8:
                    self.assertEqual(section, mg.MAP_TITLES8[suffix][1], where)
                else:
                    self.assertEqual(section, mg.MAP_SECTIONS[res.number], where)


class CrossPlatformMapTest(unittest.TestCase):
    """Maps come out the same on every platform. Python's sin and cos come from the
    platform's C library, and Linux's and Windows' disagree in the last bit for
    some angles: CI once found Floor 8 and Floor 9 maps hashing differently on
    Ubuntu for exactly that, from label positions written at full precision. Here
    every sin and cos is nudged one bit up, then one bit down, as another
    platform's library might return it, and no map may move."""

    @staticmethod
    def _maps(case, nudge=None):
        if nudge is None:
            return mg.generate(**case).svgs
        sin, cos = math.sin, math.cos
        with mock.patch("math.sin", lambda x: math.nextafter(sin(x), nudge)), \
                mock.patch("math.cos", lambda x: math.nextafter(cos(x), nudge)):
            return mg.generate(**case).svgs

    def test_a_last_bit_of_trig_moves_no_map(self):
        """Every case the golden file pins, so a renderer that takes up trig later
        is covered without anyone remembering to add it here."""
        for case in corpus.CASES:
            plain = self._maps(case)
            for nudge in (math.inf, -math.inf):
                self.assertEqual(self._maps(case, nudge), plain,
                                 f"{corpus.case_id(case)}: a map moved when sin and cos "
                                 f"were one bit {'up' if nudge > 0 else 'down'}")


class DeterminismTest(unittest.TestCase):
    """The same seed must produce the same bytes, in any interpreter."""

    # Several, not two: a set of n strings has only n! orders, so a small one can
    # easily hash the same way under two given seeds. Floor 4's transfer
    # connectors iterate a two-element set, and seeds 1 and 2 agree on it -- that
    # bug shipped past a two-seed version of this test. Eight costs about two
    # seconds and catches every case this project has produced so far.
    HASH_SEEDS = ("1", "2", "3", "4", "5", "6", "7", "8")

    @staticmethod
    def _fingerprints_with_hashseed(seed: str) -> dict:
        env = dict(os.environ, PYTHONHASHSEED=seed)
        proc = subprocess.run(
            [sys.executable, corpus.__file__],
            capture_output=True, text=True, env=env, check=False)
        if proc.returncode != 0:
            raise AssertionError(
                f"corpus.py failed under PYTHONHASHSEED={seed}:\n{proc.stderr}")
        return json.loads(proc.stdout)

    def test_output_survives_hash_randomization(self):
        """Output must not depend on string hash order.

        Python salts string hashes per process, so a set or dict keyed by strings
        iterates in a different order each run and a bug here is a coin flip to
        reproduce. Pinning PYTHONHASHSEED to a fixed spread of values makes that
        difference repeatable, so a failure is a failure every time rather than
        one run in n.
        """
        baseline_seed = self.HASH_SEEDS[0]
        baseline = self._fingerprints_with_hashseed(baseline_seed)
        problems = []
        for seed in self.HASH_SEEDS[1:]:
            problems += _compare(baseline, self._fingerprints_with_hashseed(seed),
                                 f"hashseed={baseline_seed}", f"hashseed={seed}")
        if problems:
            self.fail(
                f"{len(problems)} difference(s) caused by string hash order:\n  "
                + "\n  ".join(problems[:20])
                + (f"\n  ... and {len(problems) - 20} more" if len(problems) > 20 else "")
                + "\n\nSomething iterates a set or dict keyed by strings and lets"
                  " that order reach the output. Sort it before use.")

    def test_same_seed_repeats_in_process(self):
        for case in (corpus.CASES[0], {"floor": 9, "size": "large", "seed": 5}):
            with self.subTest(case=corpus.case_id(case)):
                self.assertEqual(corpus.fingerprint(case), corpus.fingerprint(case))

    def test_different_seeds_differ(self):
        """Guards against a seed that is accepted and then ignored."""
        one = corpus.fingerprint({"floor": 1, "size": "medium", "seed": 1})
        two = corpus.fingerprint({"floor": 1, "size": "medium", "seed": 2})
        self.assertNotEqual(one["markdown"], two["markdown"])
        self.assertNotEqual(one["maps"], two["maps"])

    def test_omitted_seed_is_random_and_reported(self):
        seeds = {mg.generate(floor=1, size="small", images=False).seed for _ in range(5)}
        self.assertGreater(len(seeds), 1, "an omitted seed should be rolled per run")


class CrawlerTeamTest(unittest.TestCase):
    """The floor 1-2 roster is dealt rather than rolled, so that a floor gets a
    spread of fates and dispositions instead of whatever independent rolls produce.
    These are the properties that spread is for; they regress silently otherwise."""

    # Seeds per size, tapering as floors get dearer to build: a continent is 400
    # neighborhoods of rooms at ~70ms, against ~0.1ms for a small one, and all
    # that matters here is how many teams the size fields. Built once in
    # setUpClass and shared -- rebuilding them per test method took 100 seconds.
    SIZES = {"small": 60, "medium": 60, "large": 60, "huge": 30,
             "giant": 20, "massive": 15, "continent": 15}

    @classmethod
    def setUpClass(cls):
        # Through generate(), not Generator(...).build(): teams are dealt after the
        # floor is built, on their own stream, so a raw build has no roster on it.
        cls.rosters = {
            size: [mg.generate(1, size, seed, images=False).floor
                   for seed in range(count)]
            for size, count in cls.SIZES.items()}

    @staticmethod
    def _diminished(name: str) -> bool:
        return name.startswith(("What's Left of ", "The Last of ")) or name.endswith(" Remnant")

    def _rosters(self, size):
        return self.rosters[size]

    def test_roster_entries_are_distinct(self):
        """No floor fields two groups under one name, origin or status."""
        for size in self.SIZES:
            with self.subTest(size=size):
                for fl in self._rosters(size):
                    teams = fl.other_crawlers
                    for field in ("name", "origin", "status"):
                        values = [getattr(t, field) for t in teams]
                        self.assertEqual(len(set(values)), len(values),
                                         f"seed {fl.seed}: repeated {field} in {values}")

    def test_not_every_team_dies(self):
        """A roster of more than one must not be all fatalities."""
        for size in list(self.SIZES)[1:]:   # a one-team floor can legitimately be a death
            with self.subTest(size=size):
                for fl in self._rosters(size):
                    fates = [t.outcome for t in fl.other_crawlers]
                    self.assertNotEqual(set(fates), {"fatal"},
                                        f"seed {fl.seed}: every team on the floor dies")

    def test_dispositions_span_the_scale(self):
        """Enough teams to cover the scale should cover it, not cluster."""
        scale = {d["label"] for d in mg.TEAM_DISPOSITION}
        for fl in self._rosters("continent"):  # 7 teams against a 5-point scale
            self.assertEqual({t.disposition for t in fl.other_crawlers}, scale,
                             f"seed {fl.seed}: dispositions did not span the scale")

    def test_diminished_names_only_where_earned(self):
        """"What's Left of X" must not land on a team that lost nothing."""
        for size in self.SIZES:
            with self.subTest(size=size):
                for fl in self._rosters(size):
                    for t in fl.other_crawlers:
                        if self._diminished(t.name):
                            self.assertIn(t.outcome, ("costly", "fatal"),
                                          f"seed {fl.seed}: {t.name!r} is {t.outcome}")

    def test_reports_land_inside_the_countdown(self):
        for size in self.SIZES:
            with self.subTest(size=size):
                for fl in self._rosters(size):
                    for t in fl.other_crawlers:
                        self.assertTrue(1 <= t.day <= fl.days,
                                        f"seed {fl.seed}: day {t.day} outside 1..{fl.days}")

    def test_reports_are_chronological(self):
        for fl in self._rosters("continent"):
            days = [t.day for t in fl.other_crawlers]
            self.assertEqual(days, sorted(days), f"seed {fl.seed}: out of order")

    def test_no_status_leaves_an_unfilled_placeholder(self):
        for size in self.SIZES:
            with self.subTest(size=size):
                for fl in self._rosters(size):
                    for t in fl.other_crawlers:
                        self.assertNotIn("{", t.status, f"seed {fl.seed}: {t.status!r}")


class CampaignTest(unittest.TestCase):
    """Teams are followed across the floors of one run.

    A team that lives keeps who it is and where it stands with the party; only its
    fate is dealt again. A team that dies leaves the floor but stays on the record."""

    @staticmethod
    def _run_campaign(size="medium", floors=mg.FLOORS, base_seed=1000):
        roster = None
        per_floor = {}
        for f in floors:
            res = mg.generate(f, size, base_seed + f, images=False, roster=roster)
            roster, per_floor[f] = res.roster, res.floor.other_crawlers
        return roster, per_floor

    def test_survivors_carry_and_the_dead_do_not(self):
        roster, per_floor = self._run_campaign()
        floors = list(per_floor)
        for prev, nxt in zip(floors, floors[1:]):
            alive = {t.name for t in per_floor[prev] if t.outcome != "fatal"}
            present = {t.name for t in per_floor[nxt]}
            dead = {t.name for t in per_floor[prev] if t.outcome == "fatal"}
            self.assertTrue(alive <= present,
                            f"floor {prev} survivors missing from {nxt}: {alive - present}")
            self.assertFalse(dead & present,
                             f"floor {nxt} fields teams that died on {prev}: {dead & present}")

    def test_identity_survives_but_the_fate_is_redealt(self):
        roster, per_floor = self._run_campaign()
        redealt = 0
        for team in roster.teams:
            if len(team.history) < 2:
                continue
            statuses = [h["status"] for h in team.history]
            self.assertEqual(len(set(statuses)), len(statuses),
                             f"{team.name} repeated a status across floors")
            redealt += 1
        self.assertGreater(redealt, 0, "no team lived long enough to be redealt")

    def test_a_dead_team_stays_on_the_record(self):
        roster, _ = self._run_campaign()
        dead = [t for t in roster.teams if not t.alive]
        self.assertTrue(dead, "a full campaign should have lost somebody")
        for t in dead:
            self.assertIsNotNone(t.died_on)
            self.assertIn(t, roster.teams)
            self.assertNotIn(t, roster.active())

    def test_a_name_is_never_reused(self):
        """Including by a later team taking a dead one's place name."""
        roster, _ = self._run_campaign(size="large")
        names = [t.name for t in roster.teams]
        surnames = [t.surname for t in roster.teams if t.surname]
        self.assertEqual(len(set(names)), len(names), f"repeated name in {names}")
        self.assertEqual(len(set(surnames)), len(surnames),
                         f"a place name came back under a new form: {surnames}")

    def test_standing_persists_and_drives_the_reaction(self):
        roster, _ = self._run_campaign(floors=(1, 2))
        team = roster.active()[0]
        mg.set_standing(roster, team.name, "allied")
        res = mg.generate(3, "medium", 7, images=False, roster=roster)
        carried = next(t for t in res.floor.other_crawlers if t.name == team.name)
        self.assertEqual(carried.disposition, "allied")
        self.assertIn("fight alongside", carried.reaction)

    def test_standing_accepts_a_partial_name_but_not_an_ambiguous_one(self):
        roster, _ = self._run_campaign(floors=(1,), size="large")
        team = roster.teams[0]
        word = team.surname.split()[0]
        mg.set_standing(roster, word, "owed a favour")
        self.assertEqual(team.disposition, "owed a favour")
        # An invented standing is kept as written, with its own fallback reaction.
        self.assertIn("owed a favour", team.reaction)
        with self.assertRaises(mg.MapgenError):
            mg.set_standing(roster, "no such team", "allied")

    def test_roster_survives_a_round_trip_through_disk(self):
        roster, _ = self._run_campaign(floors=(1, 2, 3))
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "camp.json")
            mg.save_roster(roster, path)
            again = mg.load_roster(path)
        self.assertEqual([_t(t) for t in again.teams], [_t(t) for t in roster.teams])
        # and it keeps working as a campaign afterwards
        res = mg.generate(4, "medium", 9, images=False, roster=again)
        self.assertTrue(res.floor.other_crawlers)

    def test_missing_roster_file_starts_an_empty_campaign(self):
        with tempfile.TemporaryDirectory() as d:
            roster = mg.load_roster(os.path.join(d, "not-here.json"))
        self.assertEqual(roster.teams, [])

    def test_unreadable_roster_is_reported_not_crashed_on(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "bad.json")
            with open(path, "w", encoding="utf-8") as f:
                f.write("{not json")
            with self.assertRaises(mg.MapgenError):
                mg.load_roster(path)
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"version": 99, "teams": []}, f)
            with self.assertRaises(mg.MapgenError):
                mg.load_roster(path)

    def test_every_floor_reports_a_roster(self):
        """Teams reach all eleven floors, not just the two that always had them."""
        for f in mg.FLOORS:
            with self.subTest(floor=f):
                res = mg.generate(f, "medium", 21, images=False)
                self.assertTrue(res.floor.other_crawlers, f"floor {f} fielded no teams")
                self.assertIn("## Other Crawlers", res.markdown)

    def test_floors_without_a_countdown_leave_reports_undated(self):
        for f, dated in ((1, True), (9, True), (10, False), (11, False)):
            with self.subTest(floor=f):
                res = mg.generate(f, "medium", 22, images=False)
                days = [t.day for t in res.floor.other_crawlers]
                if dated:
                    self.assertTrue(all(d is not None for d in days))
                else:
                    self.assertTrue(all(d is None for d in days),
                                    f"floor {f} has no day count to date against")

    def test_new_teams_arrive_on_every_floor(self):
        """8.1 million crawlers enter floor 1, so there are always people the party
        has not met. A roster tops up every floor, not only after a death."""
        for size in ("small", "medium", "large"):
            with self.subTest(size=size):
                roster, per_floor = self._run_campaign(size=size, base_seed=300)
                for floor, teams in list(per_floor.items())[1:]:
                    newcomers = [t for t in teams if t.first_seen == floor]
                    self.assertTrue(newcomers, f"floor {floor} introduced nobody new")

    def test_the_roster_neither_dwindles_nor_runs_away(self):
        """The point of topping up is that a campaign cannot be emptied out; the
        point of a death rate is that it cannot grow without bound either."""
        sizes = {"small": 12, "medium": 12, "large": 20}
        for size, ceiling in sizes.items():
            with self.subTest(size=size):
                for run in range(6):
                    _, per_floor = self._run_campaign(size=size, base_seed=400 + run * 50)
                    counts = [len(t) for t in per_floor.values()]
                    self.assertTrue(all(counts), "a floor reported no teams at all")
                    self.assertLessEqual(max(counts), ceiling,
                                         f"{size} roster reached {max(counts)}")

    def test_experience_makes_a_team_harder_to_kill(self):
        """Veterans are meant to be safer than newcomers, but not safe.

        Measured over enough campaigns to be stable: the gap was around 2.8x when
        this was tuned, so 1.4x is a floor that a real regression breaks and noise
        does not. Both bounds matter -- an earlier version sorted deaths onto the
        newest team, which killed 59% of groups on sight and made anyone four
        floors in practically immortal."""
        dealt, died = collections.Counter(), collections.Counter()
        for c in range(60):
            roster = None
            for f in mg.FLOORS:
                before = ({t.name: len(t.history) for t in roster.active()}
                          if roster else {})
                res = mg.generate(f, "medium", c * 37 + f, images=False, roster=roster)
                roster = res.roster
                for t in res.floor.other_crawlers:
                    veteran = before.get(t.name, 0) >= 2
                    dealt[veteran] += 1
                    died[veteran] += t.outcome == "fatal"
        rookie = died[False] / dealt[False]
        veteran = died[True] / dealt[True]
        self.assertGreater(rookie, veteran * 1.4,
                           f"experience barely helped: {rookie:.0%} vs {veteran:.0%}")
        self.assertGreater(veteran, 0.04,
                           f"veterans are practically immortal at {veteran:.0%}")
        self.assertLess(rookie, 0.55,
                        f"newcomers are dying on sight at {rookie:.0%}")

    def test_the_mix_of_fates_is_unchanged_by_the_bias(self):
        """Weighting decides who draws a death, not how many are dealt."""
        outcomes = collections.Counter()
        for c in range(40):
            roster = None
            for f in mg.FLOORS:
                res = mg.generate(f, "medium", c * 13 + f, images=False, roster=roster)
                roster = res.roster
                outcomes.update(t.outcome for t in res.floor.other_crawlers)
        total = sum(outcomes.values())
        for kind in mg.TEAM_STATUS:
            share = outcomes[kind] / total
            self.assertTrue(0.18 < share < 0.32,
                            f"{kind} is {share:.0%} of fates, expected about a quarter")

    def test_a_campaign_cannot_change_the_floor_itself(self):
        """Teams are dealt on their own rng stream, so carrying a roster in gives
        the same map and the same everything-else as generating standalone. Without
        that, every change to the team logic would shift unrelated rolls."""
        roster, _ = self._run_campaign(size="large", floors=(1, 2, 3), base_seed=900)
        plain = mg.generate(4, "large", 555)
        in_campaign = mg.generate(4, "large", 555, roster=roster)
        self.assertEqual([s for _, s in plain.svgs], [s for _, s in in_campaign.svgs],
                         "carrying a campaign changed the floor's maps")
        names = {t.name for t in plain.floor.other_crawlers}
        carried = {t.name for t in in_campaign.floor.other_crawlers}
        self.assertNotEqual(names, carried, "the campaign brought no teams of its own")

    def test_generating_without_a_campaign_still_works(self):
        res = mg.generate(1, "medium", 4242, images=False)
        self.assertTrue(res.floor.other_crawlers)
        self.assertIsNotNone(res.roster)


def _t(team):
    """A team reduced to comparable data, for round-trip checks."""
    return {f: getattr(team, f) for f in mg._TEAM_FIELDS}


class CampaignEditTest(unittest.TestCase):
    """Groups the party meets at the table, and reports a DM rewrites.

    An added group carries from floor to floor like any other -- a fresh report
    each floor, a party from floor 3 -- but the generator never renames it or
    re-deals its standing, which it does to every group it has just met itself."""

    @staticmethod
    def _campaign(floors=(1, 2, 3), seed=4242):
        roster = None
        for f in floors:
            roster = mg.generate(f, "small", seed, images=False, roster=roster).roster
        return roster

    def test_an_added_group_carries_like_any_other(self):
        roster = self._campaign()
        mg.add_team(roster, "The Sky Pirates", origin="a hen party on a zeppelin tour",
                    standing="friendly", floor=3, status="arguing over a map")
        roster = mg.generate(4, "small", 4242, images=False, roster=roster).roster
        team = next(t for t in mg.floor_teams(roster, 4) if t.name == "The Sky Pirates")
        self.assertEqual(team.origin, "a hen party on a zeppelin tour")
        self.assertEqual(team.disposition, "friendly")
        self.assertTrue(team.members, "an added group picks races and classes like any other")
        self.assertEqual(len(team.history), 2)
        self.assertNotEqual(team.status, "arguing over a map", "a new floor deals a new report")

    def test_an_added_group_is_never_renamed_or_redealt(self):
        """The case that matters: added on the very floor about to be generated,
        which is when the generator treats a group as newly met -- and newly met
        groups get a name form ("Team X", "The X Crew") and a dealt standing."""
        for seed in range(1, 13):
            roster = self._campaign(floors=(1, 2), seed=seed)
            mg.add_team(roster, "The Sky Pirates", standing="owed a favour", floor=3)
            roster = mg.generate(3, "small", seed, images=False, roster=roster).roster
            team = mg.find_team(roster, "Sky Pirates")
            self.assertEqual(team.name, "The Sky Pirates", f"seed {seed}: renamed")
            self.assertEqual(team.disposition, "owed a favour", f"seed {seed}: re-dealt")
            self.assertTrue(team.added)

    def test_a_bad_group_is_refused(self):
        roster = self._campaign()
        existing = roster.teams[0].name
        for name in (existing, existing.upper(), "  ", ""):
            with self.assertRaises(mg.MapgenError, msg=repr(name)):
                mg.add_team(roster, name)
        with self.assertRaises(mg.MapgenError):
            mg.add_team(roster, "The Sky Pirates", outcome="exploded")
        with self.assertRaises(mg.MapgenError):
            mg.add_team(roster, "The Sky Pirates", floor=0)
        with self.assertRaises(mg.MapgenError):
            mg.add_team(None, "The Sky Pirates")

    def test_an_added_group_can_arrive_dead(self):
        roster = self._campaign()
        team = mg.add_team(roster, "The Late Arrivals", floor=3, outcome="fatal",
                           status="found in pieces by the stairwell")
        self.assertFalse(team.alive)
        self.assertEqual(team.died_on, 3)
        roster = mg.generate(4, "small", 4242, images=False, roster=roster).roster
        self.assertNotIn("The Late Arrivals", [t.name for t in mg.floor_teams(roster, 4)])

    def test_fatal_kills_and_anything_else_brings_back(self):
        roster = self._campaign()
        alive = roster.active()[0]
        mg.set_status(roster, alive.name, outcome="fatal", status="killed by the party")
        self.assertFalse(alive.alive)
        self.assertEqual(alive.died_on, alive.floor)
        roster = mg.generate(4, "small", 4242, images=False, roster=roster).roster
        self.assertNotIn(alive.name, [t.name for t in mg.floor_teams(roster, 4)])
        mg.set_status(roster, alive.name, outcome="costly", status="dragged back somehow")
        self.assertTrue(alive.alive)
        roster = mg.generate(5, "small", 4242, images=False, roster=roster).roster
        self.assertIn(alive.name, [t.name for t in mg.floor_teams(roster, 5)],
                      "a team brought back carries onto the next floor")

    def test_editing_corrects_the_latest_entry_rather_than_adding_one(self):
        roster = self._campaign()
        team = roster.active()[0]
        before = len(team.history)
        mg.set_status(roster, team.name, status="holed up in a launderette")
        self.assertEqual(len(team.history), before, "a second entry for the same floor")
        self.assertEqual(team.history[-1]["status"], "holed up in a launderette")
        self.assertTrue(team.history[-1]["by_dm"])
        self.assertEqual(team.status, "holed up in a launderette")
        mg.set_status(roster, team.name, outcome="thriving")
        self.assertEqual(team.status, "holed up in a launderette", "the report survived")

    def test_a_status_edit_finds_teams_the_way_standing_does(self):
        roster = self._campaign()
        mg.add_team(roster, "The Sky Pirates", floor=3)
        self.assertEqual(mg.set_status(roster, "sky pir", status="x").name, "The Sky Pirates")
        with self.assertRaises(mg.MapgenError):
            mg.set_status(roster, "nobody at all", status="x")
        with self.assertRaises(mg.MapgenError):
            mg.set_status(roster, "The Sky Pirates", outcome="exploded")

    def test_added_survives_a_save_and_load_and_old_rosters_still_load(self):
        roster = self._campaign()
        mg.add_team(roster, "The Sky Pirates", floor=3)
        mg.add_team(roster, "The Early Birds", floor=2, crawlers=5)
        back = mg.CampaignRoster.from_dict(roster.to_dict())
        self.assertTrue(mg.find_team(back, "Sky Pirates").added)
        self.assertEqual(mg.find_team(back, "Early Birds").headcount, 5)
        old = roster.to_dict()
        for t in old["teams"]:
            t.pop("added", None)
            t.pop("headcount", None)
        loaded = mg.CampaignRoster.from_dict(old).teams
        self.assertFalse(any(t.added for t in loaded))
        self.assertTrue(all(t.headcount is None for t in loaded))

    # -- how many crawlers ----------------------------------------------------

    def test_a_count_before_floor_3_is_only_a_number(self):
        roster = self._campaign(floors=(1, 2))
        team = mg.add_team(roster, "The Early Birds", floor=2, crawlers=5)
        self.assertEqual((team.members, team.headcount, team.crawler_count), ([], 5, 5),
                         "nobody has a race or class before floor 3")
        self.assertEqual(team.history[-1]["crawlers"], 5)
        self.assertEqual(mg.party_line(team), "Five crawlers.")
        generated = roster.active()[0]
        mg.set_status(roster, generated.name, crawlers=1)
        self.assertEqual((generated.members, generated.crawler_count), ([], 1))
        self.assertEqual(mg.party_line(generated), "Down to one crawler.")
        mg.set_status(roster, generated.name, outcome="fatal")
        self.assertEqual(mg.party_line(generated), "There was one of them.")
        mg.set_status(roster, team.name, outcome="fatal")
        self.assertEqual(mg.party_line(team), "There were five of them.")

    def test_a_counted_group_shows_its_number_on_floors_1_and_2(self):
        roster = self._campaign(floors=(1,))
        mg.add_team(roster, "The Early Birds", floor=1, crawlers=5)
        lines = mg.generate(2, "small", 4242, images=False, roster=roster).markdown.splitlines()
        at = next(i for i, ln in enumerate(lines) if "The Early Birds" in ln)
        self.assertRegex(lines[at + 1], r"^  - (\w+ crawlers|Down to one crawler|"
                                        r"There (was|were) \w+ of them)\.$")
        uncounted = [i for i, ln in enumerate(lines)
                     if ln.startswith("- **") and "formed from" in ln and i != at]
        self.assertTrue(uncounted)
        for i in uncounted:
            self.assertFalse(lines[i + 1].startswith("  - "),
                             "a group nobody counted was given a number before floor 3")

    def test_the_report_moves_the_number_the_way_it_moves_a_party(self):
        # floor, the DM's number, the report's change -> number after, crawlers dealt
        cases = [(2, 5, (0, None), 5, 0), (2, 5, (-1, None), 4, 0), (2, 5, (-9, None), 1, 0),
                 (2, 5, (2, None), 7, 0), (1, 7, (3, None), mg.PARTY_MAX, 0),
                 (2, 10, (1, None), 10, 0),
                 (3, 5, (0, None), None, 5), (3, 5, (-1, None), None, 4)]
        for floor, start, change, headcount, members in cases:
            with self.subTest(floor=floor, start=start, change=change):
                team = mg.CrawlerTeam(name="Team Probe", origin="a probe", headcount=start)
                mg._deal_party(random.Random(1), team, floor, change)
                self.assertEqual(len(team.members), members)
                self.assertEqual(team.headcount, headcount)

    def test_floor_3_deals_the_number_the_dm_gave(self):
        """Seven, because the roll tops out at six: a group dealt seven was dealt
        the DM's number, not a roll that happened to agree with it."""
        self.assertLess(max(mg.PARTY_SIZES), 7)
        sevens = 0
        for seed in range(1, 13):
            roster = self._campaign(floors=(1, 2), seed=seed)
            mg.add_team(roster, "The Early Birds", floor=2, crawlers=7)
            roster = mg.generate(3, "small", seed, images=False, roster=roster).roster
            team = mg.find_team(roster, "Early Birds")
            self.assertIsNone(team.headcount, f"seed {seed}: the number outlived the party")
            self.assertEqual(team.history[-1]["crawlers"], len(team.members))
            sevens += len(team.members) == 7
        self.assertGreaterEqual(sevens, 4, "floor 3 ignored the DM's count")

    def test_a_count_from_floor_3_is_dealt_at_once(self):
        roster = self._campaign()
        upgradable = 0
        for i in range(20):
            for floor in (4, 7):
                team = mg.add_team(roster, f"Probe {floor}-{i}", floor=floor, crawlers=5)
                self.assertEqual(len(team.members), 5)
                self.assertIsNone(team.headcount)
                races = [m["race"] for m in team.members]
                classes = [m["class"] for m in team.members]
                self.assertEqual(len(set(races)), 5, races)
                self.assertEqual(len(set(classes)), 5, classes)
                held = [c for c in classes if c in mg.CRAWLER_CLASS_UPGRADE]
                if floor == 4:
                    upgradable += bool(held)
                else:
                    self.assertEqual(held, [], "met past floor 6 without the upgrade")
        self.assertTrue(upgradable, "nothing upgradable was dealt, so the floor 7 check "
                                    "proves nothing")
        uncounted = mg.add_team(roster, "The Unknowns", floor=4)
        self.assertEqual((uncounted.members, uncounted.crawler_count), ([], None),
                         "a group nobody counted is left for the generator to size")

    def test_editing_the_count_deals_or_drops_crawlers(self):
        roster = self._campaign()
        team = next(t for t in roster.active() if t.members)
        before = [dict(m) for m in team.members]
        entries = len(team.history)
        mg.set_status(roster, team.name, crawlers=len(before) + 2)
        self.assertEqual(team.members[:len(before)], before, "the crawlers already there")
        self.assertEqual(len({m["race"] for m in team.members}), len(before) + 2)
        self.assertEqual(len({m["class"] for m in team.members}), len(before) + 2)
        self.assertEqual(team.history[-1]["crawlers"], len(before) + 2)
        mg.set_status(roster, team.name, crawlers=1)
        self.assertEqual(team.members, before[:1], "the most recent to join leave first")
        self.assertEqual(team.history[-1]["crawlers"], 1)
        self.assertEqual(len(team.history), entries, "a second entry for the same floor")

    def test_crawlers_the_dm_adds_never_double_up(self):
        """At volume, and grown well past a party: two newcomers of 46 races
        colliding with each other or the group is rare at +2 and certain here."""
        grown = 0
        for seed in range(1, 9):
            roster = self._campaign(seed=seed)
            for team in [t for t in roster.teams if t.members]:
                mg.set_status(roster, team.name, crawlers=12)
                grown += 1
                races = [m["race"] for m in team.members]
                classes = [m["class"] for m in team.members]
                self.assertEqual(len(set(races)), 12, f"{team.name}: {races}")
                self.assertEqual(len(set(classes)), 12, f"{team.name}: {classes}")
        self.assertGreaterEqual(grown, 20)

    def test_a_bad_count_is_refused_and_changes_nothing(self):
        roster = self._campaign()
        team = roster.active()[0]
        status, members = team.status, [dict(m) for m in team.members]
        for bad in (0, -2, "3", 2.5):
            with self.assertRaises(mg.MapgenError, msg=repr(bad)):
                mg.add_team(roster, f"The Bad Count {bad}", crawlers=bad)
            with self.assertRaises(mg.MapgenError, msg=repr(bad)):
                mg.set_status(roster, team.name, status="rewritten", crawlers=bad)
        self.assertEqual((team.status, team.members), (status, members))
        self.assertFalse([t for t in roster.teams if t.name.startswith("The Bad Count")])


class PlayersGroupTest(unittest.TestCase):
    """The standing "us" marks the players' own group on the campaign roster. It
    comes to every floor and the generator deals it nothing -- no report, no fate,
    no crawlers -- writes it up nowhere as another crawler group, and never puts
    it on the leaderboard. What happens to the party is the table's."""

    FLOORS = (1, 2, 3, 4, 5, 6)

    def _with_us(self, floor=1, crawlers=4):
        roster = mg.CampaignRoster()
        mg.add_team(roster, "The Table", origin="a game night that ran long",
                    standing="us", floor=floor, crawlers=crawlers)
        return roster

    def test_offered_but_never_dealt(self):
        self.assertIn("us", mg.standing_labels())
        self.assertNotIn("us", mg.disposition_labels())
        for seed in (1, 2, 3):
            roster = None
            for f in self.FLOORS:
                roster = mg.generate(f, "large", seed, images=False, roster=roster).roster
            self.assertFalse([t.name for t in roster.teams if mg.is_us(t)], f"seed {seed}")

    def test_carried_and_dealt_nothing(self):
        roster = self._with_us()
        ours = mg.find_team(roster, "The Table")
        record = [dict(e) for e in ours.history]
        for f in self.FLOORS:
            res = mg.generate(f, "medium", 4242, images=False, roster=roster)
            roster = res.roster
            where = f"floor {f}"
            self.assertTrue(ours.alive, where)
            self.assertEqual(ours.floor, f, where)
            self.assertEqual((ours.status, ours.outcome, ours.day), ("", "steady", None), where)
            self.assertEqual(ours.history, record, where)
            self.assertEqual((ours.members, ours.crawler_count), ([], 4), where)
            self.assertNotIn("The Table", [t.name for t in res.floor.other_crawlers], where)
            self.assertNotIn("The Table", res.markdown, where)
            self.assertTrue(res.floor.other_crawlers, f"{where} still has other groups")

    def test_its_count_is_a_number_at_any_depth(self):
        """The players pick their own races and classes."""
        roster = self._with_us(floor=4, crawlers=3)
        ours = mg.find_team(roster, "The Table")
        self.assertEqual((ours.members, ours.crawler_count), ([], 3))
        mg.set_status(roster, "The Table", crawlers=5)
        self.assertEqual((ours.members, ours.crawler_count), ([], 5))

    def test_a_group_made_us_is_never_dealt_onto_the_board(self):
        """Even one the generator dealt crawlers to before it became the party."""
        for seed in range(1, 9):
            roster = None
            for f in (1, 2, 3):
                roster = mg.generate(f, "large", seed, images=False, roster=roster).roster
            for t in roster.active():
                if t.members:
                    t.disposition = "us"
            roster = mg.generate(4, "large", seed, images=False, roster=roster).roster
            ours = {t.name for t in roster.teams if mg.is_us(t)}
            self.assertFalse([c.name for c in mg.board(roster) if c.team in ours], f"seed {seed}")

    def test_takes_no_place_on_the_floor(self):
        """A campaign that starts with only the party in it meets the same groups,
        and the same leaderboard, as one that starts empty."""
        for f in (1, 4):
            plain = mg.generate(f, "medium", 77, images=False, roster=mg.CampaignRoster())
            ours = mg.generate(f, "medium", 77, images=False, roster=self._with_us(f))
            self.assertEqual(ours.markdown, plain.markdown, f"floor {f}")
            self.assertEqual([t.name for t in ours.roster.teams if not mg.is_us(t)],
                             [t.name for t in plain.roster.teams], f"floor {f}")

    def test_a_party_crawler_on_the_board_stays_the_tables(self):
        roster = mg.generate(4, "medium", 4242, images=False, roster=self._with_us(4)).roster
        self.assertFalse([c for c in mg.board(roster) if c.team == "The Table"],
                         "the generator never deals the party onto the list")
        carl = mg.place_on_board(roster, "Carl", 1, race="Human", klass="Bard",
                                 team="The Table")
        self.assertEqual((carl.race, carl.klass, carl.team), ("Human", "Bard", "The Table"))
        for f in (5, 6):
            roster = mg.generate(f, "medium", 4242, images=False, roster=roster).roster
            self.assertTrue(carl.alive and carl.rank == 1, f"floor {f}")
            self.assertEqual(carl.klass, "Bard", f"floor {f}: the players' class is theirs")
        mg.drop_from_board(roster, "Carl", died=True)
        ours = mg.find_team(roster, "The Table")
        self.assertTrue(ours.alive and ours.crawler_count == 4,
                        "a party crawler's death is the table's to record")
        # The party dying takes its ranked crawlers with it, as for any group.
        dee = mg.place_on_board(roster, "Donut", 2, race="Cat", team="The Table")
        mg.set_status(roster, "The Table", outcome="fatal")
        roster = mg.generate(8, "medium", 4242, images=False, roster=roster).roster
        self.assertFalse(dee.alive)

    def test_a_group_moved_off_us_is_dealt_again(self):
        roster = self._with_us()
        roster = mg.generate(1, "medium", 4242, images=False, roster=roster).roster
        mg.set_standing(roster, "The Table", "allied")
        res = mg.generate(2, "medium", 4242, images=False, roster=roster)
        ours = mg.find_team(res.roster, "The Table")
        self.assertIn("The Table", [t.name for t in res.floor.other_crawlers])
        self.assertEqual(len(ours.history), 2)
        self.assertTrue(ours.status)

    def test_what_setting_it_says(self):
        roster = self._with_us()
        self.assertIn("the players' own group", mg._set_standing(roster, "The Table", "us"))
        self.assertIn("the players' own group", mg._set_standing(roster, "The Table", " US "))
        self.assertEqual(mg._set_standing(roster, "The Table", "allied"),
                         "The Table now stands allied with the party")


class Floor4LayoutTest(unittest.TestCase):
    """The Iron Tangle's stations, as the books lay them out, and its withdrawal.

    Stairwells are at 12, 24, 36, 48 and 72 on every line. A transfer has a safe
    room only if its number is prime, a Desperado Club if it ends in 1, a Club
    Vanquisher if it ends in 9. The rules are written out here, not read from the
    generator's config."""

    STAIRS = [12, 24, 36, 48, 72]
    PRIMES = {n for n in range(2, 500) if all(n % d for d in range(2, n))}
    # The books' own withdrawal and last-day plot: the bank is ours instead. Full
    # names, since "Blister" on its own is a word the mob bank uses for anything.
    CANON = ("krakaren", "festering ghoul", "wrath ghoul", "blister ghoul",
             "crotch dumpling", "ghoul generator")

    # Generated once and shared: these tests only read a floor, and two dozen of
    # them each building the same 36 floors cost the suite ten seconds.
    _built = {}

    @classmethod
    def _floors(cls, seeds=range(1, 13), sizes=("small", "medium", "large")):
        for size in sizes:
            for seed in seeds:
                if (size, seed) not in cls._built:
                    cls._built[size, seed] = mg.generate(4, size, seed, images=False)
                yield size, seed, cls._built[size, seed]

    def test_every_line_has_all_five_stairwells_and_no_others(self):
        for size, seed, res in self._floors():
            for ln in res.floor.lines:
                stairs = sorted(st.number for st in ln.stations if st.has_stairwell)
                self.assertEqual(stairs, self.STAIRS, f"{size} seed {seed}: {ln.color}")

    def test_no_transfer_hides_in_a_stairwell_station(self):
        """The write-up gives the five stairwell stations one line between them,
        so a transfer dealt onto one would vanish from every line's list."""
        transfers = 0
        for size, seed, res in self._floors(seeds=range(1, 41)):
            for ln in res.floor.lines:
                for st in ln.stations:
                    if st.transfer_to:
                        transfers += 1
                        self.assertNotIn(st.number, self.STAIRS,
                                         f"{size} seed {seed}: {ln.color} {st.number}")
        self.assertGreater(transfers, 500)

    def test_safe_rooms_and_clubs_follow_the_station_number(self):
        clubs = collections.Counter()
        for size, seed, res in self._floors():
            for ln in res.floor.lines:
                for st in ln.stations:
                    where = f"{size} seed {seed}: {ln.color} {st.number}"
                    transfer = bool(st.transfer_to)
                    self.assertEqual(st.safe_room, transfer and st.number in self.PRIMES, where)
                    self.assertEqual(st.desperado, transfer and st.number % 10 == 1, where)
                    self.assertEqual(st.vanquisher, transfer and st.number % 10 == 9, where)
                    clubs["safe room"] += st.safe_room
                    clubs["desperado"] += st.desperado
                    clubs["vanquisher"] += st.vanquisher
        self.assertTrue(all(clubs[k] for k in ("safe room", "desperado", "vanquisher")),
                        f"something never came up, so its rule went untested: {clubs}")

    def test_every_floor_has_a_safe_room_on_its_lines(self):
        for size, seed, res in self._floors(seeds=range(1, 41), sizes=("small",)):
            self.assertTrue(any(st.safe_room for ln in res.floor.lines for st in ln.stations),
                            f"seed {seed}")

    def test_every_line_has_a_safe_room_in_each_stretch(self):
        """Most stations on the Iron Tangle are transfers, so a line meets lines the
        floor does not detail too, and has a safe room in each stretch a party
        uses: 11 to 71, 73 to the station before its spawn, and the forty
        stations after it -- wherever the stretch has a prime at all."""
        for size, seed, res in self._floors():
            for ln in res.floor.lines:
                where = f"{size} seed {seed}: {ln.color} (spawn {ln.spawn})"
                safe = {st.number for st in ln.stations if st.safe_room}
                for first, last in ((11, 71), (73, ln.spawn - 1), (ln.spawn + 1, ln.spawn + 40)):
                    stretch = set(range(first, last + 1))
                    if stretch & self.PRIMES:
                        self.assertTrue(safe & stretch, f"{where}: nothing in {first}–{last}")
        counts = {size: [len(res.floor.safe_rooms) for _, _, res in self._floors(sizes=(size,))]
                  for size in ("small", "medium", "large")}
        self.assertGreaterEqual(min(counts["large"]), 10, counts)
        self.assertGreaterEqual(min(counts["small"]), 4, counts)

    def test_a_line_not_detailed_here_says_so(self):
        """A transfer to a line the floor doesn't detail names a real line color,
        says it is not detailed on the line's list and the safe room's heading,
        and is drawn as a stub on the map. Its number is no other detailed line's
        own platform: two lines at one number read as one station."""
        seen = 0
        for seed in range(1, 7):
            res = mg.generate(4, "medium", seed)
            fl, md, svg = res.floor, res.markdown, res.svgs[0][1]
            detailed = {ln.color for ln in fl.lines}
            for ln in fl.lines:
                for st in ln.stations:
                    away = sorted(set(st.transfer_to) - detailed)
                    if not away:
                        continue
                    seen += 1
                    where = f"seed {seed}: {ln.color} {st.number}"
                    for col in away:
                        self.assertIn(col, mg.LINE_COLORS, where)
                        self.assertIn(f">{col}</text>", svg, where)
                    self.assertIn(f"  - **{st.number}** — ", md)
                    self.assertIn(f"{', '.join(away)} Line, not detailed here", md, where)
                    for other in fl.lines:
                        if other is not ln:
                            for s in other.stations:
                                if s.number == st.number:
                                    self.assertTrue(s.transfer_to, where)
            for sr in fl.safe_rooms:
                if sr["others"]:
                    self.assertIn(f"; change for the {mg._lines_text(sr['others'])})", md)
                    self.assertFalse(set(sr["others"]) & detailed)
        self.assertGreater(seen, 30)

    def test_the_write_up_marks_what_each_transfer_has(self):
        row = re.compile(r"^  - \*\*(\d+)\*\* — (\w[\w ]*?)(?: ↔ [^(.]+)?(?: \(([^)]*)\))?\. ")
        checked = 0
        for size, seed, res in self._floors(seeds=range(1, 5)):
            md = res.markdown
            self.assertNotIn("Every transfer station has a safe room", md)
            for ln in md.splitlines():
                m = row.match(ln)
                if not m or "TRANSFER" not in ln and "↔" not in ln:
                    continue
                checked += 1
                n, has = int(m.group(1)), m.group(3) or ""
                self.assertEqual("safe room" in has, n in self.PRIMES, ln)
                self.assertEqual("Desperado Club" in has, n % 10 == 1, ln)
                self.assertEqual("Club Vanquisher" in has, n % 10 == 9, ln)
        self.assertGreater(checked, 20)

    def test_a_shared_transfer_reads_the_same_from_either_line(self):
        for size, seed, res in self._floors(seeds=range(1, 7)):
            notes = collections.defaultdict(set)
            for ln in res.floor.lines:
                for st in ln.stations:
                    if st.kind == "transfer":
                        notes[st.number].add(st.note)
            for n, seen in notes.items():
                self.assertEqual(len(seen), 1, f"{size} seed {seed}: station {n} {seen}")

    def test_withdrawal_stays_inside_the_countdown(self):
        for days in (3, 4, 6, 10, 15):
            for seed in range(1, 9):
                fl = mg.generate(4, "large", seed, days=days, images=False).floor
                for ln in fl.lines:
                    self.assertTrue(2 <= ln.stage2_day < ln.stage3_day <= days or
                                    (days < 3 and ln.stage3_day <= days),
                                    f"{days} days, seed {seed}: {ln.color} stage 2 day "
                                    f"{ln.stage2_day}, stage 3 day {ln.stage3_day}")

    def test_withdrawal_is_three_stages_and_a_last_day(self):
        for size, seed, res in self._floors(seeds=range(1, 5)):
            fl, md = res.floor, res.markdown
            self.assertEqual(len(fl.withdrawal), 3)
            self.assertEqual(len(set(fl.last_day)), 2)
            section = md[md.index("## Withdrawal"):md.index("## Ghoul Stations")]
            for n, st in enumerate(fl.withdrawal, start=1):
                self.assertIn(f"| {n} | ", section)
                self.assertIn(st["risen"]["name"], section)
            for event in fl.last_day:
                self.assertIn(event, section)
            self.assertNotIn("WITHDRAWAL_PROFILE", md)

    def test_none_of_the_books_floor_4_plot(self):
        for size, seed, res in self._floors():
            body = mg.floor_body(res.markdown).lower()
            for word in self.CANON:
                self.assertNotIn(word, body, f"{size} seed {seed}")

    def test_the_stairwell_stations_each_get_their_own_note(self):
        for size, seed, res in self._floors(seeds=range(1, 7)):
            notes = res.floor.stair_notes
            self.assertEqual(sorted(notes), self.STAIRS)
            self.assertEqual(len(set(notes.values())), 5, f"{size} seed {seed}")

    # -- the ghoul stations ---------------------------------------------------

    def test_each_stairwell_station_is_a_ghoul_station(self):
        """One kind of ghoul each, nothing repeated: twelve is the janitors',
        since they already board there; three hold what each withdrawal stage
        raises; one holds a ghoul of its own. One of the last four can merge."""
        for size, seed, res in self._floors():
            fl, where = res.floor, f"{size} seed {seed}"
            stations = fl.ghoul_stations
            self.assertEqual([gs["number"] for gs in stations], self.STAIRS, where)
            self.assertEqual(stations[0]["ghoul"]["name"], fl.janitor.name, where)
            names = [gs["ghoul"]["name"] for gs in stations]
            self.assertEqual(len(set(names)), 5, f"{where}: {names}")
            risen = {w["risen"]["name"] for w in fl.withdrawal}
            self.assertTrue(risen <= set(names[1:]),
                            f"{where}: withdrawal's dead {risen} not all at a station")
            for key in ("name", "feed", "tide", "opening", "stair"):
                self.assertEqual(len({gs[key] for gs in stations}), 5, f"{where}: {key}")
            merged = [gs["number"] for gs in stations if gs["merged"]]
            self.assertEqual(len(merged), 1, where)
            self.assertNotEqual(merged[0], 12, f"{where}: the janitors merged")

    def test_a_ghoul_stations_days_are_inside_the_countdown(self):
        for days in (3, 5, 10, 15):
            for seed in range(1, 13):
                fl = mg.generate(4, "small", seed, days=days, images=False).floor
                for gs in fl.ghoul_stations:
                    self.assertNotIn("{", gs["tide"])
                    for day in map(int, re.findall(r"day (\d+)", gs["tide"])):
                        self.assertTrue(1 <= day <= days, f"{days} days: {gs['tide']}")

    def test_the_write_up_gives_each_ghoul_station_its_own_entry(self):
        for size, seed, res in self._floors(seeds=range(1, 5)):
            md = res.markdown
            section = md[md.index("## Ghoul Stations"):md.index("## Colored Lines")]
            for gs in res.floor.ghoul_stations:
                self.assertIn(f"### {gs['number']} — {gs['name']}", section)
                self.assertIn(gs["ghoul"]["name"], section)
                self.assertIn(gs["opening"], section)
            self.assertEqual(section.count("**If enough of them gather:**"), 1)
            self.assertNotIn("[Stairwell Stations]", md)

    def test_the_map_names_the_ghoul_stations(self):
        for size in ("small", "large"):
            res = mg.generate(4, size, 4242)
            svg = res.svgs[0][1]
            for gs in res.floor.ghoul_stations:
                for word in gs["name"].split():
                    self.assertIn(word, svg, f"{size}: {gs['name']}")

    # -- getting around ---------------------------------------------------------

    def test_travel_times_meet_the_books_anchors(self):
        """A stop every 2 to 20 minutes; about three days from 11 to 435; a block
        or two apart up to 72; 40 or 50 miles apart out at 300."""
        for n in range(11, 435):
            self.assertTrue(2 <= mg.f4_gap_minutes(n) <= 20, f"gap {n}")
            self.assertLessEqual(mg.f4_gap_miles(n), 50, f"gap {n}")
        days = mg.f4_ride_minutes(11, 435) / 60 / 24
        self.assertTrue(2.5 <= days <= 3.5, f"11 to 435 is {days:.2f} days")
        for n in range(11, 72):
            self.assertTrue(0.05 <= mg.f4_gap_miles(n) <= 0.3, f"gap {n}")
        self.assertTrue(40 <= mg.f4_gap_miles(300) <= 50)
        hours = mg.f4_walk_minutes(11, 72) / 60
        self.assertTrue(1 <= hours <= 12, f"11 to 72 on foot is {hours:.1f} hours")

    def test_further_out_is_a_longer_walk_and_a_shorter_ride(self):
        walks = [mg.f4_walk_minutes(72, s) for s in range(73, 141)]
        rides = [mg.f4_ride_minutes(s, 435) for s in range(73, 141)]
        self.assertEqual(walks, sorted(walks))
        self.assertEqual(rides, sorted(rides, reverse=True))
        for s in (73, 100, 140):          # a tunnel is as long walked either way
            self.assertEqual(mg.f4_walk_miles(s, 72), mg.f4_walk_miles(72, s))
            self.assertGreater(mg.f4_walk_miles(s, 72), 0)

    def test_durations_read_as_a_person_would_say_them(self):
        cases = [(3, "about 5 minutes"), (25, "about 25 minutes"), (61, "about 1 hour"),
                 (7 * 60, "about 7 hours"), (24 * 60, "about 1 day"),
                 (64 * 60, "about 2 days and 16 hours")]
        for minutes, text in cases:
            self.assertEqual(mg.duration_text(minutes), text)

    def test_the_cars_are_laid_out(self):
        for size, seed, res in self._floors(seeds=range(1, 4)):
            md = res.markdown
            section = md[md.index("## Getting Around"):md.index("## Withdrawal")]
            for car in ("| 1 |", "| 5 |", "| 10 |", "| 15 |"):
                self.assertIn(car, section)
            self.assertIn(f"| 15 | The janitors: {res.floor.janitor.name}.", section)
            self.assertIn("No mob ever comes in", section)

    def test_each_line_says_how_long_its_crawlers_have(self):
        for size, seed, res in self._floors(seeds=range(1, 5)):
            md = res.markdown
            self.assertNotIn("**Crawler spawn:**", md)
            for ln in res.floor.lines:
                block = md[md.index(f"### {ln.color} Line"):]
                block = block[:block.index("- **Stations of note")]
                where = f"{size} seed {seed}: {ln.color}"
                self.assertIn(f"pulling into station {ln.spawn}.", block, where)
                ride = mg.duration_text(mg.f4_ride_minutes(ln.spawn, 435))
                self.assertIn(f"the train reaches 435 in {ride}", block, where)
                self.assertIn(f"Back to 72 on foot is {ln.spawn - 72} station", block, where)
                walk = mg.duration_text(mg.f4_walk_minutes(72, ln.spawn))
                self.assertIn(f"{walk} if the tunnel is empty", block, where)
                m = re.search(r"The exit cavern at (\d+) is (\d+) stops? ahead", block)
                self.assertTrue(m, where)
                cavern, ahead = int(m.group(1)), int(m.group(2))
                self.assertEqual(cavern - ln.spawn, ahead, where)
                self.assertTrue(1 <= ahead <= 5, where)
                self.assertIn(cavern, [st.number for st in ln.stations
                                       if st.kind == "exit_cavern"], where)

    # -- safe rooms, hubs, quests and achievements ---------------------------------

    HUBS = {"small": 1, "medium": 1, "large": 2}

    def test_every_safe_room_is_somebodys_business(self):
        for size, seed, res in self._floors():
            fl, where = res.floor, f"{size} seed {seed}"
            primes = sorted({st.number for ln in fl.lines for st in ln.stations
                             if st.transfer_to and st.number in self.PRIMES})
            self.assertEqual([sr["number"] for sr in fl.safe_rooms], primes, where)
            names = [sr["business"]["name"] for sr in fl.safe_rooms]
            self.assertEqual(len(set(names)), len(names), f"{where}: {names}")
            owners = [sr["proprietor"].split(",")[0] for sr in fl.safe_rooms]
            self.assertEqual(len(set(owners)), len(owners), f"{where}: {owners}")
            for sr in fl.safe_rooms:
                b = sr["business"]
                # Every line the transfer is on says so. The same number on a third
                # line is that line's own platform, and none of this.
                through = [ln.color for ln in fl.lines for st in ln.stations
                           if st.number == sr["number"] and st.transfer_to]
                self.assertEqual(sorted(sr["lines"]), sorted(through), where)
                for ln in fl.lines:
                    for st in ln.stations:
                        if st.number == sr["number"] and st.transfer_to:
                            self.assertEqual(st.note, f"Safe room: {b['name']}, {b['what']}.",
                                             where)
                        elif st.number == sr["number"]:
                            self.assertFalse(st.safe_room, where)
                self.assertIn(f"### {sr['number']} — {b['name']} (", res.markdown, where)

    def test_hubs_are_where_many_lines_meet(self):
        for size, seed, res in self._floors():
            fl, where = res.floor, f"{size} seed {seed}"
            transfers = {st.number for ln in fl.lines for st in ln.stations if st.transfer_to}
            plain = transfers - self.PRIMES
            self.assertEqual(len(fl.hubs), min(self.HUBS[size], len(plain) or 1), where)
            for h in fl.hubs:
                self.assertIn(h["number"], transfers, where)
                if plain:
                    self.assertNotIn(h["number"], self.PRIMES,
                                     f"{where}: a hub on a safe room with others free")
                self.assertTrue(max(8, len(h["lines"])) <= h["n_lines"] <= 30, where)
                self.assertEqual(len(set(h["shops"])), 2, where)
                self.assertTrue(1 <= len(set(h["guilds"])) <= 2, where)
                for ln in fl.lines:
                    for st in ln.stations:
                        if st.number == h["number"]:
                            self.assertEqual(st.hub_lines,
                                             h["n_lines"] if st.transfer_to else 0, where)
                self.assertIn(f"### {h['number']} — Hub, {h['n_lines']} lines", res.markdown)
                self.assertIn(f"station {h['number']} ({h['n_lines']} lines)", res.markdown)

    def test_a_station_number_shared_by_chance_is_still_two_stations(self):
        """At volume, the two coincidences a few dozen floors rarely produce: a
        safe-room transfer dealt onto one of its own lines' spawn platforms, which
        must then name the business; and a hub whose number is also a third line's
        plain platform, which is not part of the hub."""
        merged = elsewhere = 0
        for seed in range(1, 301):
            fl = mg.generate(4, "large", seed, images=False).floor
            hubs = {h["number"] for h in fl.hubs}
            names = {sr["number"]: sr["business"]["name"] for sr in fl.safe_rooms}
            for ln in fl.lines:
                for st in ln.stations:
                    if st.kind == "spawn" and st.safe_room:
                        merged += 1
                        self.assertTrue(st.note.startswith(f"Safe room: {names[st.number]},"),
                                        f"seed {seed}: {ln.color} {st.number}: {st.note}")
                    if st.number in hubs and not st.transfer_to:
                        elsewhere += 1
                        self.assertEqual(st.hub_lines, 0, f"seed {seed}: {ln.color} {st.number}")
        self.assertTrue(merged and elsewhere,
                        f"never met: spawn safe rooms {merged}, other platforms {elsewhere}")

    def test_floor_4_lists_its_achievements(self):
        res = mg.generate(4, "medium", 4242, images=False)
        md = res.markdown
        section = md[md.index("## Achievements"):md.index("## Loot Boxes")]
        boxed = {s.source for s in mg.floor_box_suggestions(res.floor) if s.kind == "achievement"}
        self.assertGreaterEqual(len(mg.ACHIEVEMENTS4), 12)
        for name, trigger, reward in mg.ACHIEVEMENTS4:
            self.assertIn(f"- **{name}:** {trigger} → {reward}", section)
            if reward != "flavor only":
                self.assertRegex(reward, r"^(Bronze|Silver|Gold|Platinum|Legendary|Celestial) ")
                self.assertIn(name, boxed)

    def test_each_safe_room_and_hub_posts_a_quest(self):
        items = [re.sub(r"^(?:a|an|the)\s+", "", i).lower()
                 for i in mg.STATION_QUESTS4["items"]]
        for size, seed, res in self._floors():
            fl, where = res.floor, f"{size} seed {seed}"
            posted = [sr["quest"] for sr in fl.safe_rooms] + [h["quest"] for h in fl.hubs]
            self.assertEqual(fl.quests, posted, where)
            titles = [q.title for q in posted]
            self.assertEqual(len(set(titles)), len(titles), f"{where}: {titles}")
            suggested = {s.source for s in mg.floor_box_suggestions(fl) if s.kind == "quest"}
            for q in posted:
                text = f"{q.title} {q.objective} {q.reward}"
                self.assertNotIn("{", text, where)
                self.assertNotIn("The The", q.title, where)
                self.assertIn("Quest Box", q.reward, where)
                self.assertIn(q.flavor, mg.STATION_QUESTS4["flavor"],
                              f"{where}: borrowed another floor's flavor: {q.flavor}")
                self.assertIn(q.title, suggested, where)
                if q.title.endswith(" Job"):
                    named = q.title[4:-4].lower()
                    self.assertIn(named, items, where)
                    self.assertIn(named, q.objective.lower(),
                                  f"{where}: {q.title!r} names something the quest doesn't")
            for h in fl.hubs:
                self.assertNotIn("noticeboard", h["quest"].title, where)

    def test_quest_titles_never_repeat_even_past_the_deck(self):
        """A title skipped for one quest -- it names an item the quest has none
        of -- is still in the deck when it reshuffles, behind titles already used.
        On a bank of two plain titles and one that names the item, with every
        quest fetching a different item, eight quests have eight titles to give:
        the deck alone would deal Alpha or Beta again on its second pass."""
        gen = mg.Generator4("medium", 5, None)
        fl = gen.build()
        hub = fl.hubs[0]["number"]
        bank = {"titles": ["Alpha", "Beta", "The {Item} Affair"],
                "objectives": ["Fetch {item} from {station}."]}
        with mock.patch.dict(mg.STATION_QUESTS4, bank):
            decks = gen._quest_decks()
            titles = [gen._station_quest(hub, "the station noticeboard", fl.lines,
                                         fl.ghoul_stations, decks).title for _ in range(8)]
        self.assertEqual(len(set(titles)), len(titles), titles)
        self.assertEqual(sum(t in ("Alpha", "Beta") for t in titles), 2, titles)

    def test_every_named_train_starts_a_quest_when_boarded(self):
        self.assertFalse([g for g in mg.NAMED_GIMMICK if "quest" in g.lower()],
                         "a gimmick still promises the quest every train now has")
        lo, hi = mg.TRAIN_QUESTS4["minutes"]
        for size, seed, res in self._floors():
            fl, where = res.floor, f"{size} seed {seed}"
            titles = [t.quest["title"] for t in fl.named]
            self.assertEqual(len(set(titles)), len(titles), f"{where}: {titles}")
            suggested = {s.source for s in mg.floor_box_suggestions(fl) if s.kind == "quest"}
            for t in fl.named:
                q = t.quest
                self.assertTrue(lo <= q["minutes"] <= hi, where)
                self.assertIn(f"{q['minutes']} minutes", q["objective"], where)
                self.assertIn(t.crew.name, f"{q['objective']} {q['failure']}",
                              f"{where}: the train's own crew play no part")
                for part in ("objective", "failure", "title"):
                    self.assertNotIn("{", q[part], where)
                self.assertIn("Quest Box", q["reward"], where)
                self.assertIn(f"- **Quest on boarding — {q['title']}:**", res.markdown, where)
                self.assertIn(f"{q['title']}, {t.name}", suggested, where)

    # -- the floor's systems ----------------------------------------------------

    @staticmethod
    def _section(md, head):
        start = md.index(head)
        nxt = md.find("\n## ", start + 1)
        return md[start:nxt if nxt != -1 else len(md)]

    def test_the_drug_has_a_name_and_a_supplier_every_five_stops(self):
        for size, seed, res in self._floors(seeds=range(1, 4)):
            fl, md = res.floor, res.markdown
            self.assertIn(fl.supplier, mg.SUPPLIERS4)
            self.assertIn("Rev-Up Amazing Cure-All Vitamin Immunity Shot", md)
            self.assertIn(f"handed out by the {fl.supplier['name']} at every exit-only cavern", md)
            supply = self._section(md, "## Withdrawal")
            self.assertIn("**The supply:** every fifth station is an exit-only cavern", supply)
            self.assertIn(f"**{fl.supplier['name']}** (L{fl.supplier['level'][0]}", supply)
            self.assertIn(fl.supplier["if_attacked"], supply)

    def test_435_has_its_non_combatants(self):
        for size, seed, res in self._floors(seeds=range(1, 4)):
            fl = res.floor
            self.assertIn(fl.hr, mg.HR4)
            tail = self._section(res.markdown, "## The Tail")
            entry = tail[tail.index("### 435"):tail.index("### 436")]
            self.assertIn(f"the **{fl.hr['name']}**", entry)
            self.assertIn("Non-combatants: they do not fight.", entry)

    def test_station_75_is_the_depot(self):
        """Carts at five times a train's speed, in the book's own figure, so their
        times are the travel model's divided by five."""
        for size, seed, res in self._floors(seeds=range(1, 4)):
            fl, md = res.floor, res.markdown
            lo, hi = mg.DEPOT4["carts"]
            self.assertTrue(lo <= fl.depot["carts"] <= hi)
            for key, bank in (("repair", "repair_crews"), ("security", "security"),
                              ("controls", "controls"), ("state", "states")):
                self.assertIn(fl.depot[key], mg.DEPOT4[bank])
            depot = self._section(md, "## Station 75: the Interdiction Depot")
            out = mg.duration_text(mg.f4_ride_minutes(75, 435) / 5)
            back = mg.duration_text(mg.f4_ride_minutes(11, 75) / 5)
            self.assertIn(f"from 75 out to 435 in {out}, or back to the yard in {back}", depot)
            self.assertIn(fl.depot["controls"], depot)
            self.assertIn("**The scoop:**", depot)
            self.assertEqual(md.count("**75** — INTERDICTION DEPOT"), len(fl.lines))
            self.assertIn(f"the interdiction depot, {fl.depot['carts']} repair carts", md)
        svg = mg.generate(4, "small", 7).svgs[0][1]
        self.assertIn("DEPOT 75", svg)
        self.assertIn("Interdiction depot 75", svg)

    def test_derailments_and_blowouts_are_possible(self):
        rules = self._section(mg.generate(4, "small", 1, images=False).markdown, "## Floor Rules")
        self.assertIn("A train can be derailed", rules)
        self.assertIn("builds pressure until it blows", rules)

    def test_the_tail_says_how_to_fight_the_mimic_and_fall_in_the_abyss(self):
        for size, seed, res in self._floors(seeds=range(1, 4)):
            fl = res.floor
            self.assertIn(fl.mimic_spawn, mg.MIMIC_MINIONS4)
            tail = self._section(res.markdown, "## The Tail")
            mimic = tail[tail.index("### 433"):tail.index("### 435")]
            self.assertIn("blunt weapons and spells do nothing", mimic)
            self.assertIn("more than half of it has been cut away", mimic)
            self.assertIn(fl.mimic_spawn["name"], mimic)
            self.assertIn(fl.mimic_tell, mimic)
            abyss = tail[tail.index("### 436"):]
            self.assertIn("stray too far from the catwalk and the pit pulls you down", abyss)

    def test_every_yard_a_line_runs_from_is_described(self):
        for size, seed, res in self._floors():
            fl, where = res.floor, f"{size} seed {seed}"
            letters = sorted({ln.yard for ln in fl.lines})
            self.assertEqual(sorted(fl.yards["features"]), letters, where)
            features = list(fl.yards["features"].values())
            self.assertEqual(len(set(features)), len(features), where)
            self.assertIn(fl.yards["supervisor"], mg.YARDS4["supervisors"])
            yards = self._section(res.markdown, "## The Train Yards")
            for letter in letters:
                users = [ln.color for ln in fl.lines if ln.yard == letter]
                self.assertIn(f"- **Yard {letter}** (", yards, where)
                for color in users:
                    line = next(ln for ln in yards.splitlines()
                                if ln.startswith(f"- **Yard {letter}** ("))
                    self.assertIn(color, line, where)

    def test_the_special_lines_and_a_sigil_at_every_ghoul_station(self):
        for size, seed, res in self._floors():
            fl, where = res.floor, f"{size} seed {seed}"
            around = self._section(res.markdown, "## Getting Around")
            for key in ("backward", "staff", "backward_how", "staff_how"):
                self.assertIn(fl.special_lines[key], mg.SPECIAL_LINES4[key])
            self.assertIn("the only train that runs the other way", around, where)
            self.assertIn("is for the staff only", around, where)
            # Compared as templates: the same sentence with five different ghouls
            # in it still reads as the same sigil five times.
            forms = {gs["sigil"].replace(gs["ghoul"]["name"], "{ghoul}")
                     for gs in fl.ghoul_stations}
            self.assertEqual(len(forms), 5, f"{where}: {forms}")
            self.assertTrue(forms <= set(mg.SIGILS4), where)
            for gs in fl.ghoul_stations:
                self.assertNotIn("{", gs["sigil"], where)
                self.assertIn(f"- **Sigil:** {gs['sigil']}", res.markdown, where)
            self.assertIn("Control sigils are glowing circles", res.markdown, where)

    # -- the tail ---------------------------------------------------------------

    def test_station_435_is_on_the_map_and_in_the_text(self):
        for size in ("small", "medium", "large"):
            res = mg.generate(4, size, 4242)
            md, svg = res.markdown, res.svgs[0][1]
            self.assertIn("### 435 — End of the Line", md)
            self.assertEqual(md.count("**435** — END OF THE LINE"), len(res.floor.lines),
                             f"{size}: 435 missing from a line's stations")
            self.assertIn("END OF LINE", svg)
            self.assertIn("End of the line 435", svg)
            self.assertEqual(svg.count(">435<"), len(res.floor.lines),
                             f"{size}: 435 not numbered on every line")

    def test_the_keys_and_the_hat_are_left_out(self):
        """Both spoil the books. Neither the rule nor the Abyss summary says what
        opens the portals there."""
        for size, seed, res in self._floors(seeds=range(1, 5)):
            md = mg.floor_body(res.markdown)
            for phrase in ("conductor's hat", "souvenir hat", "Engineer keys open"):
                self.assertNotIn(phrase, md, f"{size} seed {seed}")


class Floor5BossTest(unittest.TestCase):
    """Floor 5's bosses on the books' tiers. A quadrant's boss is its castle's
    ruler: a borough boss (the books field them at L52-55), or a city boss (L82) in
    the castle meant to fall last, so one to a bubble. Harder castles keep borough
    bosses besides, and killing one of those takes nothing. The rules say what a
    popped bubble opens: the way out, not the way into another."""

    GUARDIANS = {"Easy": (0, 0), "Moderate": (0, 1), "Hard": (1, 1), "Brutal": (1, 2)}

    @classmethod
    def setUpClass(cls):
        cls.floors = [mg.generate(5, size, seed, images=False)
                      for size in ("small", "medium", "large") for seed in range(1, 13)]

    def test_each_ruler_is_a_borough_or_a_city_boss(self):
        for res in self.floors:
            fl = res.floor
            tiers = []
            for q in fl.quadrants:
                c, where = q.castle, f"{fl.size} seed {fl.seed}: {q.name}"
                tiers.append(c.boss.tier)
                if c.difficulty == "Brutal":
                    self.assertEqual(c.boss.tier, "city", where)
                    self.assertTrue(78 <= c.boss.level <= 84, where)
                else:
                    self.assertEqual(c.boss.tier, "borough", where)
                    self.assertGreater(c.boss.level, q.level_range[1], where)
                self.assertIn(f"({c.boss.tier} boss, Level {c.boss.level})", res.markdown)
            self.assertEqual(tiers.count("city"), 1, f"{fl.size} seed {fl.seed}")
            self.assertNotIn("castle", {b.tier for b in mg.floor_bosses(fl)})
        self.assertNotIn("castle", mg.MOB_BUILDS["tier_points"])

    def test_harder_castles_keep_guardians(self):
        counts = collections.Counter()
        for res in self.floors:
            fl, md = res.floor, res.markdown
            where = f"{fl.size} seed {fl.seed}"
            rulers = {q.castle.ruler.split()[0] for q in fl.quadrants}
            names = []
            beasts = {b.name for b in mg.floor_bestiary(fl)}
            bosses = mg.floor_bosses(fl)
            for q in fl.quadrants:
                c = q.castle
                lo, hi = self.GUARDIANS[c.difficulty]
                self.assertTrue(lo <= len(c.guardians) <= hi, f"{where}: {c.difficulty}")
                counts[c.difficulty] += len(c.guardians)
                for g in c.guardians:
                    self.assertEqual(g.tier, "borough", where)
                    self.assertTrue(q.level_range[1] < g.level < c.boss.level, where)
                    self.assertIn(g.chamber, mg.GUARDIAN_POSTS)
                    self.assertIn(f"- **Guardian:** {g.name} (borough boss, Level {g.level}). "
                                  f"{g.chamber} Killing it doesn't take the castle.", md)
                    self.assertFalse(rulers & set(g.name.replace(",", "").split()),
                                     f"{where}: {g.name} shares a ruler's first name")
                    self.assertIn(g.name, beasts, where)
                    self.assertIn(g, bosses, where)
                names += [c.boss.name] + [g.name for g in c.guardians]
            self.assertEqual(len(set(names)), len(names), where)
        self.assertEqual(counts["Easy"], 0)
        self.assertTrue(counts["Moderate"] and counts["Hard"] and counts["Brutal"], counts)

    def test_a_popped_bubble_lets_crawlers_out_not_in(self):
        for res in self.floors[:3]:
            md = res.markdown
            rules = md[md.index("## Floor Rules"):md.index("## Quadrants")]
            self.assertIn("may not enter another until it has popped too", rules)
            self.assertIn("no time limit on them", rules)
            self.assertIn("killing them takes nothing", rules)
            self.assertNotIn("lacuna", md)


class Floor5QuestTest(unittest.TestCase):
    """What a bubble's factions ask of the crawlers, and the achievements a bubble
    invites. Both are labelled suggested ideas, not a definitive list. A large
    bubble posts nine quests, the books' count for the Fifth Floor, and every
    name a quest fills in is something really on that floor."""

    PER_FACTION = {"small": 1, "medium": 2, "large": 3}
    NOTE = "Suggested ideas, not a definitive list"
    # Achievements the books hand out on the Fifth Floor, with their rewards.
    BOOKS = {"Quarry Sees Another Spring": "Gold Venison Box",
             "Cannonball!": "Silver Skydiver's Box",
             "Milquetoast": "Silver Pacifist's Box",
             "I was in the Pool!": "Bronze I'm Wet Box",
             "Rock Bottom": "Gold I'm Wet Box",
             "Soft Vore": "Platinum Spicy Box",
             "Disarming Personality": "Silver Savage Box"}

    @classmethod
    def setUpClass(cls):
        cls.floors = [mg.generate(5, size, seed, images=False)
                      for size in ("small", "medium", "large") for seed in range(1, 9)]

    @staticmethod
    def _pattern(template):
        """A template as a regex: each {slot} a named group, repeats back-referenced."""
        seen, out = set(), []
        for literal, slot, _, _ in string.Formatter().parse(template):
            out.append(re.escape(literal))
            if slot:
                out.append(f"(?P={slot})" if slot in seen else f"(?P<{slot}>.+?)")
                seen.add(slot)
        return re.compile("^" + "".join(out) + "$")

    def _filled(self, q):
        """The template a quest came from, and what filled its slots."""
        for t in mg.QUESTS5["templates"]:
            mt = self._pattern(t["title"]).match(q.title)
            mo = self._pattern(t["objective"]).match(q.objective)
            if mt and mo:
                return t, {**mt.groupdict(), **mo.groupdict()}
        self.fail(f"no template makes {q.title!r}: {q.objective}")

    def test_each_faction_posts_its_quests(self):
        for res in self.floors:
            fl, md = res.floor, res.markdown
            where = f"{fl.size} seed {fl.seed}"
            for f in fl.factions:
                mine = [q for q in fl.quests if q.giver.endswith(f", of the {f.name}")]
                self.assertEqual(len(mine), self.PER_FACTION[fl.size], f"{where}: {f.name}")
            self.assertEqual(len(fl.quests), 3 * self.PER_FACTION[fl.size])
            titles = [q.title for q in fl.quests]
            self.assertEqual(len(set(titles)), len(titles), f"{where}: {titles}")
            section = md[md.index("## Quests"):md.index("## DM Material")]
            self.assertIn(self.NOTE, section)
            boxed = {s.source for s in mg.floor_box_suggestions(fl) if s.kind == "quest"}
            for q in fl.quests:
                text = f"{q.title} {q.objective} {q.reward} {q.flavor}"
                self.assertNotIn("{", text, where)
                for f in fl.factions:                    # "the Brine Knights' lands"
                    if f.name.endswith("s"):
                        self.assertNotIn(f"{f.name}'s", text, f"{where}: {text}")
                self.assertIn("Quest Box", q.reward, where)
                self.assertIn(f"- **{q.giver.split(',')[0]} — {q.title}.** {q.objective} "
                              f"Reward: {q.reward}.", section)
                self.assertIn(q.title, boxed, where)
        self.assertEqual(len(self.floors[-1].floor.quests), 9, "a large bubble posts the books' nine")

    def test_a_quest_names_what_is_really_on_the_floor(self):
        seen = set()
        for res in self.floors:
            fl = res.floor
            where = f"{fl.size} seed {fl.seed}"
            castles = {q.castle.name: q for q in fl.quadrants}
            factions = {f.name: f for f in fl.factions}
            homes = {q.name: q.settlement.split(",")[0] for q in fl.quadrants}
            for q in fl.quests:
                t, slots = self._filled(q)
                seen.add(t["title"])
                own = q.giver.split(", of the ")[1]
                giver = q.giver.split(",")[0]
                if "giver" in slots:
                    self.assertEqual(slots["giver"], giver, where)
                if "faction" in slots:
                    self.assertEqual(slots["faction"], own, where)
                if "rival" in slots:
                    self.assertIn(slots["rival"], factions, where)
                    self.assertNotEqual(slots["rival"], own, f"{where}: a faction is its own rival")
                if "rival_home" in slots:
                    self.assertEqual(slots["rival_home"],
                                     homes[factions[slots["rival"]].home], where)
                if "npc" in slots:
                    self.assertNotEqual(slots["npc"], giver, where)
                if "castle" in slots:
                    quad = castles[slots["castle"]]
                    if "ruler" in slots:
                        self.assertEqual(slots["ruler"], quad.castle.ruler, where)
                    if "quadrant" in slots:
                        self.assertEqual(slots["quadrant"], quad.name, where)
                if "mob" in slots:
                    self.assertEqual(slots["mob"],
                                     next(x.mob.name for x in fl.quadrants
                                          if x.name == slots["quadrant"]), where)
        self.assertEqual(seen, {t["title"] for t in mg.QUESTS5["templates"]},
                         "a quest template never came up, so its slots went unchecked")

    def test_the_achievements_a_bubble_invites(self):
        for res in self.floors[:3]:
            fl, md = res.floor, res.markdown
            section = md[md.index("## Achievements"):md.index("## Bestiary")]
            self.assertIn(self.NOTE, section)
            names = [a[0] for a in fl.achievements]
            self.assertEqual(len(set(names)), len(names))
            for name, reward in self.BOOKS.items():
                self.assertIn([name, reward], [[a[0], a[2]] for a in fl.achievements])
            boxed = {s.source for s in mg.floor_box_suggestions(fl) if s.kind == "achievement"}
            for name, trigger, reward in fl.achievements:
                self.assertIn(f"- **{name}:** {trigger} → {reward}", section)
                if reward.startswith("flavor only"):
                    self.assertNotIn(name, boxed)
                else:
                    self.assertRegex(reward, r"^(Bronze|Silver|Gold|Platinum|Legendary|Celestial) ")
                    self.assertIn(name, boxed)
            books = len(mg.ACHIEVEMENTS5["books"])
            self.assertIn(f"The first {books} are ones the books hand out", section)
            self.assertEqual(names[:books], [a[0] for a in mg.ACHIEVEMENTS5["books"]])


class Floor5SiteTest(unittest.TestCase):
    """Where a bubble's crawlers start. The books share them out at random, about
    150 to a bubble, and nobody leaves their quadrant until its castle falls, so
    each quadrant says how many it holds; the Air quadrant alone had four places
    a crawler could start, each somebody's home. Other Crawlers says which
    quadrant, and which site, each group is in."""

    SITES = {"small": 2, "medium": 3, "large": 4}

    @classmethod
    def setUpClass(cls):
        cls.floors = [mg.generate(5, size, seed, images=False)
                      for size in ("small", "medium", "large") for seed in range(1, 13)]

    def test_the_crawlers_are_shared_out_between_the_quadrants(self):
        spreads = []
        for res in self.floors:
            fl, md = res.floor, res.markdown
            where = f"{fl.size} seed {fl.seed}"
            counts = [q.crawlers for q in fl.quadrants]
            self.assertEqual(sum(counts), fl.crawlers, where)
            self.assertGreaterEqual(min(counts), 15, where)
            spreads.append(max(counts) - min(counts))
            split = ", ".join(f"{q.name} {q.crawlers}" for q in fl.quadrants)
            self.assertIn(f"about {fl.crawlers} ({split})", md)
            for q in fl.quadrants:
                self.assertIn(f"- **Crawlers:** about {q.crawlers} start in this quadrant. "
                              f"None of them can leave it until its castle falls.", md)
        self.assertGreater(max(spreads), 15, "every bubble shared out evenly")

    def test_no_quadrant_or_site_is_left_nearly_empty(self):
        """Fifteen crawlers at least to a quadrant and two to a site, however
        unevenly the shares fall: forced here with weights far wider than the
        bubble's own, which seldom push a share that low by themselves."""
        gen = mg.Generator5("large", 1, None)
        gen.cfg = dict(gen.cfg, share_weight=(0.05, 3.0))
        for total in (130, 150, 170):
            for _ in range(200):
                shares = gen._split(total, 4, gen.cfg["quadrant_min"])
                self.assertEqual(sum(shares), total)
                self.assertGreaterEqual(min(shares), 15, shares)
                sites = gen._split(min(shares), 4, gen.cfg["site_min"])
                self.assertEqual(sum(sites), min(shares))
                self.assertGreaterEqual(min(sites), 2, sites)

    def test_each_quadrant_has_its_starting_sites(self):
        for res in self.floors:
            fl, md = res.floor, res.markdown
            where = f"{fl.size} seed {fl.seed}"
            names = []
            for q in fl.quadrants:
                self.assertEqual(len(q.sites), self.SITES[fl.size], f"{where}: {q.name}")
                self.assertEqual(sum(s.crawlers for s in q.sites), q.crawlers, where)
                self.assertTrue(all(s.crawlers >= 2 for s in q.sites), where)
                kinds = [s.kind for s in q.sites]
                if q.faction:
                    home = next(s for s in q.sites if s.kind == "settlement")
                    self.assertEqual(kinds.count("settlement"), 1, where)
                    self.assertEqual(home.name, q.settlement.split(",")[0], where)
                    self.assertIn(f"{q.faction.name} settlement with a safe-room inn", home.note)
                else:
                    self.assertNotIn("settlement", kinds, where)
                    self.assertIn("ruin", kinds, f"{where}: a factionless quadrant with no safe room")
                for s in q.sites:
                    if s.kind == "mob":
                        holder = next(m for m, _ in q.hostile if m.name == s.mob)
                        self.assertTrue(s.name.endswith(f" of the {holder.noun}"), s.name)
                        self.assertIn(holder.name, s.note.replace("'", ""), where)
                    if s.kind == "ruin":
                        self.assertIn("safe room", s.note, where)
                    self.assertIn(f"  - **{s.name[:1].upper() + s.name[1:]}** (about "
                                  f"{s.crawlers} crawlers): {s.note}.", md)
                names += [s.name for s in q.sites]
            self.assertEqual(len(set(names)), len(names), where)
            start = next(q for q in fl.quadrants if q.name == fl.suggested_start)
            gentle = next(s for s in start.sites if s.kind != "mob")
            self.assertIn(f"(the easiest castle), at {gentle.name}.", md)
        kinds = collections.Counter(s.kind for res in self.floors
                                    for q in res.floor.quadrants for s in q.sites)
        self.assertTrue(kinds["mob"] and kinds["ruin"] and kinds["settlement"], kinds)

    def test_other_crawlers_say_where_each_group_is(self):
        placed = 0
        for res in self.floors:
            fl = res.floor
            places = {f"in the {q.name} quadrant, near {s.name}"
                      for q in fl.quadrants for s in q.sites}
            used = []
            for t in fl.other_crawlers:
                hits = [p for p in places if p in t.status]
                self.assertEqual(len(hits), 1, f"{fl.size} seed {fl.seed}: {t.status}")
                used += hits
                placed += 1
            if len(used) <= len(places):
                self.assertEqual(len(set(used)), len(used),
                                 f"{fl.size} seed {fl.seed}: two groups at one site")
        self.assertGreater(placed, 30)


class Floor5MobTest(unittest.TestCase):
    """A quadrant holds several kinds of mob -- the books field three to five, at
    L34-41 -- and one white-tagged mob that won't attack unless provoked, like the
    books' Big Boy Blues: a hazard, not an enemy. The castle's garrison stays the
    quadrant's first mob, and each mob ground belongs to somebody different while
    there are mobs to go round."""

    MOBS = {"small": 2, "medium": 3, "large": 4}

    @classmethod
    def setUpClass(cls):
        cls.floors = [mg.generate(5, size, seed, images=False)
                      for size in ("small", "medium", "large") for seed in range(1, 13)]

    def test_each_quadrant_has_several_mobs(self):
        lo, hi = mg.FLOOR5_CFG["mob_band"]
        for res in self.floors:
            fl, md = res.floor, res.markdown
            where = f"{fl.size} seed {fl.seed}"
            beasts = {(b.name, b.band) for b in mg.floor_bestiary(fl)}
            for q in fl.quadrants:
                mobs = q.hostile
                self.assertEqual(len(mobs), self.MOBS[fl.size], f"{where}: {q.name}")
                self.assertIs(mobs[0][0], q.mob, "the garrison is no longer the first mob")
                bank = mg.QUADRANT_DATA[q.name]["mobs"]
                for attr in ("noun", "adj", "quirk"):
                    values = [getattr(m, attr) for m, _ in mobs]
                    self.assertEqual(len(set(values)), len(values), f"{where}: {attr}s {values}")
                for m, (a, b) in mobs:
                    self.assertIn(m.noun, bank, where)
                    self.assertTrue(lo <= a < b <= hi, f"{where}: {m.name} {a}-{b}")
                    self.assertIn((m.name, (a, b)), beasts, where)
                for om in q.other_mobs:
                    a, b = om.level_range
                    self.assertIn(f"  - **{om.mob.name}**, Level {a}–{b}. {om.mob.quirk}", md)

    def test_each_quadrant_has_a_white_tagged_mob(self):
        lo, hi = mg.FLOOR5_CFG["mob_band"]
        seen = set()
        for res in self.floors:
            fl, md = res.floor, res.markdown
            where = f"{fl.size} seed {fl.seed}"
            beasts = {(b.name, b.where) for b in mg.floor_bestiary(fl)}
            for q in fl.quadrants:
                w = q.white
                self.assertIn([w.name, w.hazard], mg.QUADRANT_DATA[q.name]["white"], where)
                a, b = w.level_range
                self.assertTrue(lo <= a < b <= hi, where)
                self.assertIn(f"- **White-tagged:** {w.name}, Level {a}–{b}. They won't attack "
                              f"unless provoked. {w.hazard}", md)
                self.assertIn((w.name, f"the {q.name} quadrant, white-tagged"), beasts, where)
                self.assertNotIn(w.name, [m.name for m, _ in q.hostile], where)
                seen.add(w.name)
        self.assertGreater(len(seen), 8, "the white-tagged banks hardly come up")

    def test_mob_grounds_belong_to_different_mobs(self):
        shared = 0
        for res in self.floors:
            fl = res.floor
            for q in fl.quadrants:
                holders = [s.mob for s in q.sites if s.kind == "mob"]
                names = {m.name for m, _ in q.hostile}
                self.assertTrue(set(holders) <= names, f"{fl.size} seed {fl.seed}: {holders}")
                if len(holders) <= len(names):
                    self.assertEqual(len(set(holders)), len(holders),
                                     f"{fl.size} seed {fl.seed}: one mob holds two grounds")
                shared += len(set(holders) - {q.mob.name})
        self.assertGreater(shared, 10, "mob grounds never go to the quadrant's other mobs")


class SystemsTest(unittest.TestCase):
    """What's switched on: the dungeon's systems by the floor they arrive on.

    The floors are the DCC Database's, written out here rather than read back
    from the bank, so a bank edited to put guilds on Floor 2 fails."""

    ARRIVES = {"gold": 2, "ratings and the shows": 2, "safe rooms close early": 2,
               "races and classes": 3, "stat points": 3, "marketplaces": 3,
               "Desperado Club": 3, "Club Vanquisher": 3,
               "sponsors": 4, "the leaderboard": 4, "personal spaces": 4,
               "a second sponsor": 5, "a third sponsor": 6, "guilds": 6,
               "parties capped at thirty": 6, "Desperado Club, second level": 6,
               "class specialization": 6, "Desperado Club, third level": 9,
               "a second specialization": 9}
    LAST = {"free beds": 2, "Game Guides": 3}
    # Things that happen on their floor rather than staying on.
    ONCE = {"races and classes", "sponsor bidding", "a second sponsor", "a third sponsor",
            "Desperado Club, second level", "class specialization",
            "Desperado Club, third level", "a second specialization"}

    @classmethod
    def setUpClass(cls):
        cls.md = {f: mg.generate(f, "small", 4242, images=False).markdown for f in mg.FLOORS}

    def _section(self, f):
        md = self.md[f]
        return md[md.index("## What's Switched On"):md.index("## Loot Boxes")]

    @staticmethod
    def _head(name):
        return name[0].upper() + name[1:]

    def test_each_system_arrives_on_its_books_floor(self):
        by_name = {s["name"]: s for s in mg.SYSTEMS}
        for name, floor in self.ARRIVES.items():
            self.assertIn(name, by_name)
            self.assertEqual(by_name[name]["from"], floor, name)
        for name, floor in self.LAST.items():
            self.assertEqual(by_name[name].get("until"), floor, name)
        self.assertEqual({s["name"] for s in mg.SYSTEMS if s.get("once")}, self.ONCE)

    def test_every_floor_says_what_is_new_off_and_still_on(self):
        for f in mg.FLOORS:
            sec = self._section(f)
            new = [s for s in mg.SYSTEMS if s["from"] == f]
            for s in mg.SYSTEMS:
                bullet = f"- **{self._head(s['name'])}:** {s['text']}."
                self.assertEqual(bullet in sec, s in new, f"floor {f}: {s['name']}")
                off = f"- **{self._head(s['name'])}:** {s.get('off')}."
                self.assertEqual(off in sec, s.get("until") == f - 1, f"floor {f}: {s['name']}")
            still = sec[sec.index("**Still on"):] if "**Still on" in sec else ""
            for s in mg.SYSTEMS:
                ongoing = (s["from"] < f and f <= self.LAST.get(s["name"], 99)
                           and s["name"] not in self.ONCE)
                listed = re.search(rf"- Floor {s['from']}: .*\b{re.escape(s['name'])}[,.]", still)
                self.assertEqual(bool(listed), ongoing, f"floor {f}: {s['name']}")

    def test_the_next_floor_is_previewed_when_there_is_one(self):
        for f in mg.FLOORS:
            sec = self._section(f)
            coming = [s["name"] for s in mg.SYSTEMS if s["from"] == f + 1]
            if coming and f + 1 in mg.FLOORS:
                self.assertIn(f"**Next floor:** {', '.join(coming)}.", sec)
            else:
                self.assertNotIn("**Next floor:**", sec, f"floor {f}")

    def test_the_section_is_the_floors_not_the_seeds(self):
        for f in (1, 4, 9):
            other = mg.generate(f, "medium", 77, images=False).markdown
            here = other[other.index("## What's Switched On"):other.index("## Loot Boxes")]
            self.assertEqual(here, self._section(f))

    def test_it_is_shared_matter_not_the_floors_own(self):
        """Every floor's Other Crawlers section comes first and would cut the body
        off before this one anyway, so it is taken out: the systems section has to
        stop the body on its own."""
        for f in mg.FLOORS:
            md = self.md[f].replace("## Other Crawlers", "## Elsewhere")
            md = md.replace("## Achievements", "## Elsewhere Too")
            self.assertNotIn("What's Switched On", mg.floor_body(md), f"floor {f}")

    def test_there_is_no_blood_bar(self):
        """An earlier session gave Floors 6 and 8 a blood bar that drained in safe
        rooms. Nothing in the DCC Database has one and the Floor 6 story does not
        mention it, so it is gone: from every write-up and every word bank."""
        bar = re.compile(r"blood[- ]?bar", re.IGNORECASE)
        for f, md in self.md.items():
            self.assertFalse(bar.search(md), f"floor {f}")
        data = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
        for path in glob.glob(os.path.join(data, "*.json")):
            with open(path, encoding="utf-8") as fh:
                self.assertFalse(bar.search(fh.read()), os.path.basename(path))


class BestiaryTest(unittest.TestCase):
    """Mobs statted from their level. The point budgets are the table's own
    decisions, written out here: a crawler gains 3 points a level, an ordinary
    mob 1, a neighborhood boss 2, a borough boss 3, a city boss 4."""

    CRAWLER = 3
    TIERS = {"mob": 1, "neighborhood": 2, "borough": 3, "city": 4}
    NAMES = ["Feral Goblins", "Tunnel Trolls", "Goblin Shamankas", "Fire Ants",
             "Freight Ghouls", "Ticket Inspectors", "Stilt Clowns", "Llamas"]

    @classmethod
    def setUpClass(cls):
        cls.res = {f: mg.generate(f, "small", 4242, images=False) for f in mg.FLOORS}

    def test_crawlers_gain_three_points_a_level(self):
        self.assertEqual(mg.CRAWLER_STATS["knobs"]["points_per_level"], self.CRAWLER)
        stats = self.res[3].markdown[self.res[3].markdown.index("## Crawler Stats"):]
        self.assertIn("**3 stat points per level**", stats)
        self.assertIn("then 3 points per level", stats)

    def test_points_by_tier(self):
        for tier, per in self.TIERS.items():
            for level in (1, 7, 20, 55):
                for name in self.NAMES:
                    b = mg.build_mob(name, level, tier)
                    self.assertEqual(sum(b.stats.values()), 5 * 4 + per * level,
                                     f"{name} {tier} L{level}")
                    self.assertTrue(all(v >= 1 for v in b.stats.values()))
                    if not b.poor:
                        self.assertTrue(all(v >= 4 for v in b.stats.values()), b.stats)

    def test_what_follows_from_the_stats(self):
        for name in self.NAMES:
            for tier, per in self.TIERS.items():
                b = mg.build_mob(name, 30, tier)
                self.assertEqual(b.hp, b.stats["CON"] * 15)
                self.assertEqual(b.mp, b.stats["INT"])
                self.assertEqual(b.melee, b.stats["STR"] // 3)
                self.assertEqual(b.tricks, b.stats["INT"] // mg.MOB_BUILDS["trick_cost"])
                self.assertEqual(b.even_for, max(1, round(per * 30 / self.CRAWLER)))

    def _average(self, name, stat, description="", n=60):
        """A stat's average share of the build over n levels, leaving out the
        poorly built: they ignore type and description by design."""
        shares = []
        for level in range(20, 20 + n):
            b = mg.build_mob(name, level, description=description)
            if not b.poor:
                shares.append(b.stats[stat] / sum(b.stats.values()))
        return sum(shares) / len(shares)

    def test_the_type_weights_the_build(self):
        """On average, over sixty levels: a brute leads with Strength and
        Constitution, a caster with Intelligence, a swarm and a skirmisher with
        Dexterity, a charmer with Charisma."""
        leads = {"Tunnel Trolls": ("STR", "CON"), "Goblin Shamankas": ("INT",),
                 "Fire Ants": ("DEX",), "Feral Goblins": ("DEX",), "Stilt Clowns": ("CHA",)}
        for name, top in leads.items():
            shares = {s: self._average(name, s) for s in mg.STAT_ORDER}
            best = sorted(shares, key=shares.get, reverse=True)[:len(top)]
            self.assertEqual(set(best), set(top), f"{name}: {shares}")

    def test_the_description_leans_it(self):
        plain = self._average("Llamas", "CON")
        fat = self._average("Llamas", "CON", "Corpulent")
        self.assertGreater(fat, plain * 1.2, "a corpulent mob is no sturdier")
        plain = self._average("Llamas", "INT")
        sly = self._average("Llamas", "INT", "Bureaucratic. Set crude tripwire traps.")
        self.assertGreater(sly, plain * 1.2, "a trap-setting bureaucrat is no cleverer")

    def test_some_mobs_are_poorly_built(self):
        poor = 0
        builds = [mg.build_mob(f"Probe {i}", 25) for i in range(2000)]
        for b in builds:
            if not b.poor:
                continue
            poor += 1
            pattern = next(p for p in mg.MOB_BUILDS["poor_builds"] if p["name"] == b.poor)
            for s in pattern["dump"]:
                self.assertEqual(b.stats[s], 1, f"{b.poor}: {b.stats}")
        self.assertTrue(0.07 <= poor / len(builds) <= 0.19, poor)

    def test_a_floor_deals_its_descriptions_and_quirks(self):
        """The System's write-up of a mob comes from a bank five times the size
        it was, 120 descriptions, dealt so that a floor repeats none until the
        bank runs out; the quirks the same, from theirs. The outskirts of a
        Floor 3 or 6 settlement, dealt on their own stream, leave out what the
        floor's own mobs have."""
        self.assertGreaterEqual(len(mg.SYSTEM_DESC), 120)
        self.assertEqual(len(set(mg.SYSTEM_DESC)), len(mg.SYSTEM_DESC))
        self.assertGreaterEqual(len(mg.MOB_QUIRKS), 100)
        self.assertEqual(len({q for q, _ in mg.MOB_QUIRKS}), len(mg.MOB_QUIRKS))
        self.assertTrue(all(mod in (-1, 0, 1) for _, mod in mg.MOB_QUIRKS))
        fields = dict(a="a", b="feral goblin", noun="Goblins", noun_l="goblins", adj_l="feral",
                      noun_sing="goblin")
        for t in mg.SYSTEM_DESC:
            t.format(**fields)

        def mobs(v, out):
            if isinstance(v, mg.Mob):
                out.append(v)
            elif dataclasses.is_dataclass(v) and not isinstance(v, type):
                for x in vars(v).values():
                    mobs(x, out)
            elif isinstance(v, dict):
                for x in v.values():
                    mobs(x, out)
            elif isinstance(v, (list, tuple)):
                for x in v:
                    mobs(x, out)
            return out
        for floor, size in ((1, "large"), (2, "huge"), (3, "large"), (4, "large"), (5, "large"),
                            (6, "large"), (7, "large")):
            fl = mg.generate(floor, size, 4242, images=False).floor
            found = mobs(fl, [])
            self.assertGreater(len(found), 10, f"floor {floor}")
            self.assertNotIn(None, [mg.description_template(m) for m in found],
                             f"floor {floor}: a description from nowhere")
            # The land around a settlement is dealt from a deck of its own, after
            # the floor's: what the floor's mobs haven't got comes first.
            out = [c.mob for c in getattr(fl, "cells", None) or []
                   if isinstance(c, mg.Settlement) and c.mob]
            own = [m for m in found if not any(m is o for o in out)]
            for bank, key in ((mg.SYSTEM_DESC, mg.description_template),
                              ([q for q, _ in mg.MOB_QUIRKS], lambda m: m.quirk)):
                for group in (own, out):
                    keys = [key(m) for m in group]
                    most = -(-len(group) // len(bank))      # ceil
                    for k in set(keys):
                        self.assertLessEqual(keys.count(k), most, f"floor {floor}: {str(k)[:40]}")
                spare = len(bank) - len({key(m) for m in own})
                if out and spare >= len(out):
                    self.assertFalse({key(m) for m in out} & {key(m) for m in own},
                                     f"floor {floor}: the outskirts repeat the floor")
        # Without a floor's decks, a description is rolled, and still one of the bank's.
        m = mg.describe_mob(random.Random(3), "Feral", "Goblins")
        self.assertIsNotNone(mg.description_template(m))

    def test_the_head_noun_decides_the_type(self):
        cases = {"Goblin Shamankas": "caster", "Tunnel Trolls": "brute", "Mole Rats": "swarm",
                 "Ratcatchers": "worker", "Sleeper-Car Wraiths": "undead",
                 "Goblin Bomb Bards": "charmer", "Llamas": "beast"}
        for name, kind in cases.items():
            self.assertEqual(mg.mob_kind(name)[0], kind, name)
        effigy = "an 18-foot stone effigy animated by the collective spite of the librarians"
        self.assertEqual(mg.mob_kind(effigy, "brute", sentence=True)[0], "brute")

    def test_a_build_is_the_mobs_own(self):
        a = mg.build_mob("Feral Goblins", 12)
        self.assertEqual(a, mg.build_mob("Feral Goblins", 12))
        roller = random.getstate()
        mg.build_mob("Feral Goblins", 13)
        self.assertEqual(random.getstate(), roller, "statting touched the global random")

    def test_every_floor_with_mobs_has_a_bestiary(self):
        for f, res in self.res.items():
            beasts = mg.floor_bestiary(res.floor)
            md = res.markdown
            self.assertEqual("## Bestiary" in md, bool(beasts), f"floor {f}")
            if not beasts:
                continue
            sec = md[md.index("## Bestiary"):md.index("## What's Switched On")]
            main = sec.split("\n### ")[0]
            rows = [ln for ln in main.splitlines() if ln.startswith("| ") and "---" not in ln][1:]
            self.assertEqual(len(rows), len(beasts), f"floor {f}")
            for row, b in zip(rows, beasts):
                cells = [c.strip() for c in row.strip("|").split("|")]
                self.assertEqual(cells[0], b.name)
                self.assertEqual([int(c) for c in cells[4:9]], [b.stats[s] for s in mg.STAT_ORDER])
                self.assertEqual(int(cells[9].replace(",", "")), b.hp)
                self.assertEqual(int(cells[12]), b.even_for)
            for b in beasts:
                if b.poor:
                    self.assertIn(f"- **{b.name}:** {b.poor}.", sec)
        self.assertNotIn("## Bestiary", self.res[10].markdown, "the race has no mobs")

    def test_the_bestiary_has_every_mob_the_floor_names(self):
        fl = self.res[1].floor
        names = {b.name for b in mg.floor_bestiary(fl)}
        for nb in fl.neighborhoods:
            self.assertIn(nb.mob.name, names)
            self.assertIn(nb.boss.name, names)
        self.assertIn(fl.janitor.name, names)
        fl4 = self.res[4].floor
        beasts4 = {b.name: b for b in mg.floor_bestiary(fl4)}
        for ln in fl4.lines:
            self.assertIn(ln.line_mob.name, beasts4)
        self.assertEqual((beasts4["Station Mimic"].tier, beasts4["Station Mimic"].level), ("city", 80))
        self.assertIn(fl4.supplier["name"], beasts4)
        for c in self.res[3].floor.cells:
            if getattr(c, "mob", None):
                self.assertIn(c.mob.name, {b.name for b in mg.floor_bestiary(self.res[3].floor)})

    def test_it_is_shared_matter_not_the_floors_own(self):
        for f, res in self.res.items():
            md = res.markdown
            for head in ("## Other Crawlers", "## Achievements"):
                md = md.replace(head, "## Elsewhere")
            self.assertNotIn("## Bestiary", mg.floor_body(md), f"floor {f}")

    # -- bosses against a party -----------------------------------------------

    def _boss_rows(self, md):
        start = md.index("### Bosses against a party")
        sec = md[start:md.index("### You're going to die")]
        head = next(ln for ln in sec.splitlines() if ln.startswith("| Boss |"))
        levels = [int(x) for x in re.findall(r"Crawlers at L(\d+)", head)]
        rows = [ln for ln in sec.splitlines()
                if ln.startswith("| ") and "---" not in ln and not ln.startswith("| Boss |")]
        return sec, levels, rows

    def test_every_boss_is_measured_against_a_party(self):
        """Points over a crawler's points -- 20, plus 3 a level -- at an ordinary
        crawler's level, a leaderboard crawler's, and the boss's own; or one round,
        where a round of its hardest hits drops that crawler and no number will do."""
        for f, res in self.res.items():
            beasts = mg.floor_bestiary(res.floor)
            bosses = [b for b in beasts if b.tier != "mob"]
            md = res.markdown
            self.assertEqual("### Bosses against a party" in md, bool(bosses), f"floor {f}")
            if not bosses:
                continue
            sec, levels, rows = self._boss_rows(md)
            self.assertEqual(len(rows), len(bosses), f"floor {f}")
            for row, b in zip(rows, bosses):
                cells = [c.strip() for c in row.strip("|").split("|")]
                self.assertEqual(cells[0], b.name)
                self.assertEqual(int(cells[2].replace(",", "")), sum(b.stats.values()))
                for cell, level in zip(cells[3:6], levels + [b.level]):
                    want = sum(b.stats.values()) / (20 + self.CRAWLER * level)
                    if self._round(b) >= self._hp(level):
                        want = "one round"
                    else:
                        want = f"{want:.1f}"
                    self.assertEqual(cell, want, f"floor {f} {b.name} at L{level}")
            self.assertIn("leaves out is gear and class", sec)
            self.assertIn("a caster's Intelligence counts the same as a brawler's Strength", sec)

    def test_the_ordinary_crawler_is_where_the_floors_mobs_top_out(self):
        """The median band top, so one outlier -- Floor 4's mimic spawn at the end
        of the line -- does not set the level for the whole floor."""
        for f, res in self.res.items():
            beasts = mg.floor_bestiary(res.floor)
            if not any(b.tier != "mob" for b in beasts):
                continue
            ordinary, leader, read = mg.party_levels(f, beasts)
            tops = sorted(b.band[1] for b in beasts if b.tier == "mob")
            if tops:
                self.assertTrue(read)
                self.assertEqual(ordinary, tops[len(tops) // 2], f"floor {f}")
                self.assertLess(ordinary, max(tops) + 1)
            else:
                self.assertFalse(read)
                self.assertIn("a typical crawler this deep", res.markdown)
            self.assertGreater(leader, ordinary, f"floor {f}")
        four = mg.floor_bestiary(self.res[4].floor)
        spawn_top = max(b.band[1] for b in four if b.tier == "mob")
        self.assertLess(mg.party_levels(4, four)[0], spawn_top,
                        "the mimic's spawn set Floor 4's ordinary crawler")

    def test_the_leaderboard_crawler_is_carl_at_the_end_of_the_floors_book(self):
        """Book 1 is Floors 1 and 2, and Book N is Floor N+1 from there. Carl, on
        the leaderboard, ends Book 1 at level 13, Book 2 at 27, Book 3 at 41, Book 4
        at 47, Book 5 at 63 and Book 7 at 81 (the DCC Database's Carl page)."""
        carl = {2: 13, 3: 27, 4: 41, 5: 47, 6: 63, 8: 81}
        for floor, level in carl.items():
            self.assertEqual(mg.MOB_BUILDS["party_levels"][str(floor)][1], level,
                             f"floor {floor}")
        self.assertIn("41 to 47 across the Fifth", mg.CRAWLER_STATS["npc_note"])
        self.assertNotIn("twice", mg.CRAWLER_STATS["npc_note"])

    # -- you're going to die --------------------------------------------------
    # The table's house rules. A mob's hit is one die at level 1 and one more
    # every five levels -- d6 for an ordinary mob, d8 for an elite (and a mayor
    # and a hunter) -- plus a third of its STR, or of its INT for a trick that
    # hits harder (3 MP for one use). A boss's hit is the same count of dice of
    # its tier's die -- d6 neighborhood, d8 borough, d10 city, d12 county, d20
    # state, d100 country and up -- plus a third of its main stat, INT for a
    # caster and STR for the rest, with two attacks a round from borough, three
    # from county and four from continent. A
    # crawler's CON is 4 plus a fifth of their points (spread evenly) or half of
    # them (a veteran's build). Every hit is then multiplied by half the
    # floor's number, plus one, and rounded down.

    MOB_DICE = {"ordinary": (6, 1), "elite": (8, 1)}
    BOSS_DICE = {"neighborhood": (6, 1), "borough": (8, 2), "city": (10, 2), "county": (12, 3),
                 "state": (20, 3), "country": (100, 3), "continent": (100, 4), "floor": (100, 4)}

    def _numbers(self, b):
        """(dice, sides, attacks, biggest hit before the floor's multiplier,
        what is behind it), by the rules above."""
        tier = b.hit_tier or {"top": "county", "province": "county"}.get(b.tier, b.tier)
        if tier in self.BOSS_DICE:
            die, attacks = self.BOSS_DICE[tier]
            n = 1 + b.level // 5
            main = "INT" if b.kind == "caster" else "STR"
            return n, die, attacks, n * die + b.stats[main] // 3, main
        elite = b.tier in ("mayor", "hunter") or b.name.startswith("Elite ") or b.hit_tier == "elite"
        die, attacks = self.MOB_DICE["elite" if elite else "ordinary"]
        n = 1 + b.level // 5
        trick = b.stats["INT"] if b.stats["INT"] >= 3 else 0
        stat, behind = (trick, "trick") if trick > b.stats["STR"] else (b.stats["STR"], "STR")
        return n, die, attacks, n * die + stat // 3, behind

    def _hit(self, b):
        hit, behind = self._numbers(b)[3:5]
        return int(hit * b.mult), behind

    def _round(self, b):
        n, die, attacks, hit, _ = self._numbers(b)
        return int(hit * b.mult) * attacks

    def test_every_hit_is_multiplied_by_half_the_floor_plus_one(self):
        want = {1: 1.5, 2: 2, 3: 2.5, 4: 3, 5: 3.5, 6: 4, 7: 4.5, 8: 5, 9: 5.5, 10: 6, 11: 6.5}
        self.assertEqual({f: mg.floor_mult(f) for f in mg.FLOORS}, want)
        for f, res in self.res.items():
            beasts = mg.floor_bestiary(res.floor)
            self.assertTrue(all(b.mult == f / 2 + 1 for b in beasts), f"floor {f}")
            for b in beasts[:20]:
                n, die = b.dice
                self.assertEqual(b.hit[0], int((n * die + b.flat) * (f / 2 + 1)), f"floor {f} {b.name}")
                self.assertEqual(b.hit_avg, (n * (die + 1) / 2 + b.flat) * (f / 2 + 1), f"floor {f} {b.name}")
            if beasts:
                self.assertIn(f"On this floor every hit is then multiplied by ×{f / 2 + 1:g}: half the "
                              f"floor's number, plus one.", res.markdown, f"floor {f}")
            self.assertIn("| Damage | ×1.5 | ×2 | ×2.5 | ×3 | ×3.5 | ×4 | ×4.5 | ×5 | ×5.5 | ×6 | ×6.5 |",
                          res.markdown, f"floor {f}")
        # A build made on its own, off any floor, hits as written.
        self.assertEqual(mg.build_mob("Kelpies", 60).mult, 1.0)

    @staticmethod
    def _hp(level, half=False):
        spent = 3 * level
        return (4 + (spent // 2 if half else spent // 5)) * 15

    def _lives_from(self, hit, half=False):
        return next(lv for lv in range(1, 100000) if self._hp(lv, half) > hit)

    def test_a_mobs_hit_is_its_tiers_dice(self):
        for name in self.NAMES:
            for tier in self.TIERS:
                for level in (1, 9, 40, 130):
                    b = mg.build_mob(name, level, tier)
                    n, die, attacks, hit, behind = self._numbers(b)
                    where = f"{name} {tier} L{level}"
                    self.assertEqual(b.dice, (n, die), where)
                    self.assertEqual(b.attacks, attacks, where)
                    self.assertEqual(b.to_hit, level // 5, where)
                    self.assertEqual(b.hit, (hit, behind), where)
                    self.assertEqual(b.round_max, hit * attacks, where)
                    self.assertAlmostEqual(b.hit_avg, n * (die + 1) / 2 + hit - n * die, msg=where)
        # An elite rolls d8s by the mob rule, a plain mob d6s; a boss the same
        # count of its tier's dice, with its INT behind it if it's a caster and
        # its STR if not.
        self.assertEqual(mg.build_mob("Elite Feral Goblins", 50, "mob").dice, (11, 8))
        self.assertEqual(mg.build_mob("Feral Goblins", 50, "mob").dice, (11, 6))
        for tier, die in (("neighborhood", 6), ("borough", 8), ("city", 10)):
            caster = mg.build_mob("Goblin Shamankas", 60, tier)
            brute = mg.build_mob("Tunnel Trolls", 60, tier)
            self.assertEqual((caster.kind, brute.kind), ("caster", "brute"))
            self.assertEqual((caster.dice, brute.dice), ((13, die), (13, die)), tier)
            self.assertEqual(caster.hit, (13 * die + caster.stats["INT"] // 3, "INT"), tier)
            self.assertEqual(brute.hit, (13 * die + brute.stats["STR"] // 3, "STR"), tier)
        top = mg.build_mob("Tunnel Trolls", 120, "top", hit_tier="country")
        self.assertEqual((top.dice[1], top.attacks), (100, 3))
        for level in (1, 4, 5, 25, 105, 300):
            for half in (False, True):
                self.assertEqual(mg.crawler_hp(level, half), self._hp(level, half))
        for hit in (0, 59, 60, 61, 200, 2710):
            for half in (False, True):
                self.assertEqual(mg.lives_through(hit, half), self._lives_from(hit, half))
        # One d6 at its most, 6, plus STR 162 // 3, 54: 60, exactly a level-1
        # crawler's HP. A round equal to their HP drops them.
        exact = mg.MobBuild("Probe", "here", 1, (1, 1), "mob", "brute",
                            {"STR": 162, "DEX": 4, "CON": 4, "INT": 4, "CHA": 4})
        self.assertEqual(exact.hit, (self._hp(1), "STR"))
        self.assertTrue(exact.drops_in_a_round(1), "a round equal to their HP left them alive")
        self.assertFalse(exact.drops_in_a_round(2))
        self.assertEqual(exact.rounds_to_drop(1), 2)          # 3.5 + 54 a round, on average

    def test_every_floor_says_where_youre_going_to_die(self):
        """Every mob and boss, hardest round first, with its dice, its biggest
        hit, its attacks and its to-hit, the rounds that drop an ordinary and a
        leaderboard crawler, and the level that lives through a round; and the
        floor's own cutoff, from its ordinary mobs."""
        for f, res in self.res.items():
            beasts = mg.floor_bestiary(res.floor)
            md = res.markdown
            self.assertEqual("### You're going to die" in md, bool(beasts), f"floor {f}")
            if not beasts:
                continue
            sec = md[md.index("### You're going to die"):md.index("## What's Switched On")]
            rows = [ln for ln in sec.splitlines()
                    if ln.startswith("| ") and "---" not in ln][1:]
            self.assertEqual(len(rows), len(beasts), f"floor {f}")
            ordinary, leader, _ = mg.party_levels(f, beasts)
            self.assertIn(f"(level {ordinary}, {self._hp(ordinary):,} HP", sec)
            # hardest round first; a tie keeps the Bestiary's order
            hardest = sorted(beasts, key=lambda b: -self._round(b))
            for row, b in zip(rows, hardest):
                cells = [c.strip() for c in row.strip("|").split("|")]
                n, die, attacks, hit, behind = self._numbers(b)
                self.assertEqual(cells[:3], [b.name, str(b.level), f"+{b.level // 5}"], cells[0])
                self.assertEqual(cells[3], f"({n}d{die}+{hit - n * die}) ×{f / 2 + 1:g}"
                                 + {"trick": " (trick)", "INT": " (INT)"}.get(behind, ""),
                                 cells[0])
                avg = (n * (die + 1) / 2 + hit - n * die) * (f / 2 + 1) * attacks
                hit = int(hit * (f / 2 + 1))
                self.assertEqual((cells[4], cells[5]), (f"{hit:,}", str(attacks)), cells[0])
                for cell, lv in ((cells[6], ordinary), (cells[7], leader)):
                    self.assertEqual(int(cell), max(1, math.ceil(self._hp(lv) / avg)), cells[0])
                for cell, half in ((cells[8], False), (cells[9], True)):
                    lv = self._lives_from(hit * attacks, half)
                    self.assertEqual(cell, "—" if lv == 1 else f"below L{lv}", cells[0])
            mobs = [b for b in beasts if b.tier == "mob"]
            if not mobs:
                self.assertNotIn("This floor's cutoff", sec)
                continue
            top = max(self._round(b) for b in mobs)
            cutoff = self._lives_from(top)
            if cutoff == 1:
                self.assertIn("**Nothing ordinary on this floor drops a crawler in one round**", sec)
            else:
                self.assertIn(f"**This floor's cutoff is level {cutoff}.**", sec, f"floor {f}")
                self.assertIn(f"from level {self._lives_from(top, True)}.", sec)

    def test_the_shape_of_it(self):
        """An ordinary crawler lives through a full round of every ordinary mob on
        their floor, even at the dice's most and with the floor's multiplier --
        mobs gain a point a level to their three and hit with one die -- and the
        Floor 11 boss, meant to be deadly, drops an ordinary crawler there in one
        round. Floor 8 is the exception: its creatures are statted by their
        cards, and only its Commons are sure to leave an ordinary crawler
        standing."""
        for f, res in self.res.items():
            beasts = mg.floor_bestiary(res.floor)
            mobs = [b for b in beasts if b.tier == "mob"]
            if not mobs:
                continue
            ordinary = mg.party_levels(f, beasts)[0]
            for b in mobs:
                if f == 8 and b.title != "Common":
                    continue
                self.assertLess(self._round(b), self._hp(ordinary), f"floor {f}: {b.name}")
            if f == 8:
                self.assertTrue(any(self._round(b) >= self._hp(ordinary) for b in mobs))
        eleven = mg.floor_bestiary(self.res[11].floor)
        boss = next(b for b in eleven if b.tier != "mob")
        self.assertGreaterEqual(boss.round_max, self._hp(mg.party_levels(11, eleven)[0]))


class CombatTest(unittest.TestCase):
    """The table's house rules for a hit (Floor 6, Day 10), written out here as
    formulas and checked against the generator's. Every division rounds down."""

    MULT = {0: 1, 4: 1, 5: 2, 9: 2, 10: 3, 14: 3, 15: 4, 16: 6, 17: 7, 18: 8, 19: 9, 20: 12, 25: 12}

    def test_the_milestone_multiplier(self):
        for level, m in self.MULT.items():
            self.assertEqual(mg.combat_mult(level), m, level)

    def test_weapons(self):
        # 1d8 at skill 10 (x3) with a +2 item and Strength 12: 4.5 x 3 + 2 + 10 + 4
        self.assertEqual(mg.weapon_damage([(1, 8)], 2, 10, 12), 29.5)
        self.assertEqual(mg.weapon_damage([(1, 8)], 2, 10, 12, uses_str=False), 25.5)
        self.assertEqual(mg.weapon_damage([(1, 8)], 2, 10, 12, bonus_dice=[(1, 4)]), 32.0)
        self.assertEqual(mg.weapon_damage([(2, 6)], 0, 0, 5), 7 + 1)
        rng = random.Random(1)
        for _ in range(20):
            self.assertTrue(3 + 16 <= mg.weapon_damage([(1, 8)], 2, 10, 12, rng=rng) <= 24 + 16)
        self.assertEqual(mg.secondary_strike([(1, 4)], 1, 12), 2.5 + 1 + 4)

    def test_spells_cells_and_banks(self):
        self.assertEqual(mg.spell_damage(10, 30), 7 * 3 + 10 + 10)
        self.assertEqual(mg.spell_damage(1, 5, dice=[(3, 4)]), 7.5 + 1 + 1)
        self.assertEqual(mg.stored_cell(70), 50)
        self.assertEqual(mg.stored_cell(12), 12)
        self.assertEqual(mg.bank_discharge([50, 30]), 80)
        self.assertEqual(mg.bank_discharge([50, 30], overclock=True, wet=True), 240)
        self.assertEqual(mg.bank_discharge([50, 30], stunned=True), 120)

    def test_healing(self):
        self.assertEqual(mg.hot_tick(10, 600), int(0.03 * 3 * 600))
        self.assertEqual(mg.hot_tick(1, 600), 18)
        for grade, share in (("healing", 0.2), ("good", 0.35), ("great", 0.5), ("superb", 0.75),
                             ("cosmic", 1.0)):
            self.assertEqual(mg.potion_heal(grade, 600), int(share * 600), grade)

    def test_pets(self):
        self.assertEqual(mg.pet_attack(12, 6, gear_flat=2, gear_pct=0.5), (3 * 3.5 + 2) * 1.5)
        self.assertEqual(mg.pet_attack(4, 8), 4.5)

    def test_mobs_and_bosses(self):
        self.assertEqual(mg.mob_hit(50, 54), 11 * 3.5 + 18)
        self.assertEqual(mg.mob_max_hit(50, 54, "elite"), 11 * 8 + 18)
        self.assertEqual(mg.mob_hit(50, 54, trick_int=90), 11 * 3.5 + 30)
        self.assertEqual(mg.mob_to_hit_bonus(50), 10)
        self.assertEqual(mg.mob_dice(3, "elite"), (1, 8))
        self.assertEqual({t: tuple(v) for t, v in mg.COMBAT["tiers"].items()},
                         {"ordinary": (6, 1), "elite": (8, 1)})
        # A boss: 1 + level // 5 dice of its tier's die, plus its main stat // 3.
        # The dice climb with the tiers: d6, d8, d10, d12, d20, d100.
        self.assertEqual(mg.boss_dice(30, "borough"), (7, 8))
        self.assertEqual(mg.boss_hit(30, 30, "borough"), 7 * 4.5 + 10)
        self.assertEqual(mg.boss_max_hit(30, 30, "borough"), 7 * 8 + 10)
        self.assertEqual(mg.boss_max_hit(134, 541, "floor"), 27 * 100 + 180)
        self.assertEqual(mg.boss_dice(4, "neighborhood"), (1, 6), "one die at level 1 to 4")
        rng = random.Random(3)
        for _ in range(20):
            self.assertTrue(7 + 10 <= mg.boss_hit(30, 30, "borough", rng=rng) <= 56 + 10)
        ladder = [tuple(mg.COMBAT["boss_dice"][t]) for t in
                  ("neighborhood", "borough", "city", "county", "state", "country", "continent", "floor")]
        self.assertEqual([die for die, _ in ladder], [6, 8, 10, 12, 20, 100, 100, 100])
        self.assertEqual([att for _, att in ladder], [1, 2, 2, 3, 3, 3, 4, 4])
        for tier, as_ in (("mob", "ordinary"), ("neighborhood", "neighborhood"), ("borough", "borough"),
                          ("city", "city"), ("mayor", "elite"), ("hunter", "elite"),
                          ("top", "county"), ("province", "county"), ("floor", "floor")):
            self.assertEqual(mg.hit_tier(tier), as_, tier)
        self.assertEqual(mg.hit_tier("mob", "Elite Feral Goblins"), "elite")
        self.assertFalse(mg.is_boss_row("elite"))
        self.assertTrue(mg.is_boss_row("neighborhood"))

    def test_the_countdown_boss_gains_a_phase_every_six_hours(self):
        grand = [m for bank in mg.BOSS_MECHANICS.values() if isinstance(bank, list) for m in bank]
        self.assertIn("Feeds on the floor countdown: it gains a phase every six hours.", grand)
        self.assertFalse([m for m in grand if "every hour" in m])

    def test_to_hit(self):
        self.assertEqual(mg.dex_edge(30, 20), 10 - 5)
        self.assertEqual(mg.dex_edge(60, 0), 10)
        self.assertEqual(mg.dex_edge(0, 60), -10)
        self.assertEqual(mg.dex_edge(30, 20, defender_sees_it=False), 10)
        self.assertTrue(mg.hits(20, 0, 0, 0, 0, 99))
        self.assertFalse(mg.hits(1, 50, 50, 99, 0, 0))
        self.assertFalse(mg.hits(10, 5, 1, 12, 12, 10))       # 10 + 5 + 1 + (4 - 3) is 17, under 20
        self.assertTrue(mg.hits(10, 5, 1, 12, 12, 6))         # and 16 is enough
        self.assertEqual(mg.hit_chance(5, 0, 12, 12, 5), 0.6)

    def test_experience(self):
        """A mob's XP is 100 ^ ((1 + level / 1000) x (1 + tier / 10)), rounded
        down, the tier its rung on the ladder; a crawler's level is
        min(250, floor(ln(XP / 25,000 + 1) / ln 1.02) + 1)."""
        ladder = {"ordinary": 1, "neighborhood": 2, "elite": 3, "borough": 3, "city": 4,
                  "county": 5, "state": 6, "country": 7, "floor": 8}
        for row, rung in ladder.items():
            self.assertEqual(mg.xp_tier(row), rung, row)
        for level, tier in ((1, 1), (50, 1), (70, 3), (95, 8), (138, 8), (30, 4)):
            self.assertEqual(mg.mob_xp(level, tier),
                             int(100 ** ((1 + level / 1000) * (1 + tier / 10))), (level, tier))
        self.assertEqual((mg.mob_xp(1, 1), mg.mob_xp(50, 1), mg.mob_xp(100, 8)), (159, 204, 9120))
        for xp in (0, 1, 499, 500, 505, 1009, 1010, 73028, 73029, 152565, 10 ** 6, 10 ** 9):
            self.assertEqual(mg.level_for_xp(xp),
                             min(250, math.floor(math.log(xp / 25000 + 1) / math.log(1.02)) + 1), xp)
        self.assertEqual([mg.level_for_xp(x) for x in (0, 499, 500, 73028, 73029, 10 ** 9)],
                         [1, 1, 2, 69, 70, 250])
        for level in range(2, 251):
            need = mg.xp_for_level(level)
            self.assertEqual((mg.level_for_xp(need - 1), mg.level_for_xp(need)), (level - 1, level), level)
        self.assertEqual(mg.xp_for_level(1), 0)

    def test_every_mob_and_boss_has_its_xp(self):
        rung = {"mob": 1, "neighborhood": 2, "mayor": 3, "hunter": 3, "borough": 3, "city": 4,
                "county": 5, "top": 5, "province": 5, "state": 6, "country": 7, "continent": 8, "floor": 8}
        card = {"Common": 1, "Uncommon": 1, "Rare": 2, "Very Rare": 3, "Mythic": 4, "Legendary": 5, "Unique": 8}
        seen = set()
        for f in mg.FLOORS:
            res = mg.generate(f, "small", 4242, images=False)
            beasts = mg.floor_bestiary(res.floor)
            sec = res.markdown[res.markdown.index("## Combat"):]
            self.assertIn("### Experience", sec, f"floor {f}")
            self.assertIn("| 1 | ordinary mobs | 159 | 166 |", sec)
            self.assertIn("| 3 | elites, mayors, hunters and borough bosses | 400 |", sec)
            self.assertIn("| XP in all | 500 | 2,061 | 4,878 |", sec)
            for b in beasts:
                if f == 8:
                    want = card[b.title]
                elif b.tier == "mob" and b.name.startswith("Elite "):
                    want = 3
                else:
                    want = max(rung[b.tier], rung.get(b.hit_tier, 0))
                self.assertEqual(b.xp_tier, want, f"floor {f} {b.name} ({b.tier})")
                self.assertEqual(b.xp, int(100 ** ((1 + b.level / 1000) * (1 + want / 10))), b.name)
                seen.add(want)
            rows = [ln for ln in res.markdown.split("\n") if ln.startswith("| ") and ln.count("|") == 15]
            for b in beasts:
                self.assertTrue(any(ln.startswith(f"| {b.name} | {b.where} | ") and ln.endswith(f"| {b.xp:,} |")
                                    for ln in rows), f"floor {f} {b.name}")
        self.assertTrue({1, 2, 3, 4, 8} <= seen, seen)

    def test_the_section_is_on_every_floor_and_shared(self):
        self.assertIn("## Combat", mg._SHARED_SECTIONS)
        for f in mg.FLOORS:
            md = mg.generate(f, "small", 4242, images=False).markdown
            sec = md[md.index("## Combat"):]
            for line in ("| 0–4 | ×1 |", "| 15 | ×4 |", "| 20 and up | ×12 |",
                         "| elite | d8 | 1 |", "| city | d10 | 2 |", "| country | d100 | 3 |",
                         "hits for 7d8+10, 41.5 on average and 66 at most, before the floor's multiplier.",
                         "A mob that rolls 20 on the Eighth Floor does 100.",
                         "averages 29.5.", "a hit 60% of the time."):
                self.assertIn(line, sec, f"floor {f}: {line}")
            self.assertNotIn("## Combat", mg.floor_body(md), f"floor {f}")


class GuildMapTest(unittest.TestCase):
    """The picture maps list every guild on the floor, under the map: Floors 3
    and 6 by settlement (the tutorial guild hall, race and class guildhalls),
    Floor 4 by hub. A line clicked picks its place. Floor 7's hub cards carry
    their guild already."""

    TEXT = re.compile(r'<text x="([\d.]+)" y="([\d.]+)"[^>]*>(.*?)</text>')

    def _key(self, svg, heading):
        """The key's lines, in order, after its heading: (x, y, text)."""
        import html
        texts = [(float(x), float(y), html.unescape(t)) for x, y, t in self.TEXT.findall(svg)]
        at = next(k for k, (_, _, t) in enumerate(texts) if t == heading)
        return texts[at + 1:]

    def _check(self, res, heading, rows):
        svg = res.svgs[0][1]
        if not rows:
            self.assertNotIn(heading, svg)
            return
        lines = self._key(svg, heading)
        said = " ".join(t for _, _, t in lines)
        hits = mg.map_hits(res.floor, res.svgs[0][0], res.boss_stairs)
        for path, start, guilds in rows:
            for g in guilds:
                self.assertIn(g, said, f"{start}: {g}")
            x, y = next((x, y) for x, y, t in lines if t.startswith(start))
            got = mg.hit_at(hits, x + 3, y - 4)
            self.assertEqual(got.path if got else None, path, start)

    def test_settlements(self):
        for f in (3, 6):
            for size, seed in (("small", 4242), ("medium", 4242), ("large", 4242), ("large", 9)):
                res = mg.generate(f, size, seed)
                rows = []
                for i, c in enumerate(res.floor.cells):
                    if isinstance(c, mg.Settlement):
                        guilds = (["tutorial guild hall"] if c.tutorial_guild else []) + c.race_guilds + c.class_guilds
                        if guilds:
                            rows.append((("cells", i), f"{c.label} {c.name}:", guilds))
                with self.subTest(floor=f, size=size, seed=seed):
                    self.assertTrue(rows or size == "small")
                    self._check(res, "Guildhalls, by settlement", rows)

    def test_hubs(self):
        for size, seed in (("small", 4242), ("medium", 4242), ("large", 4242), ("large", 9)):
            res = mg.generate(4, size, seed)
            rows = [(("hubs", k), f"Hub {h['number']}:", h["guilds"])
                    for k, h in enumerate(res.floor.hubs) if h["guilds"]]
            with self.subTest(size=size, seed=seed):
                self.assertTrue(rows)
                self._check(res, "Guilds, by hub", rows)

    def test_no_guilds_no_key(self):
        """Every settlement has a class guildhall at least, so a floor without
        guilds is one edited to have none."""
        for f, heading in ((3, "Guildhalls, by settlement"), (6, "Guildhalls, by settlement"),
                           (4, "Guilds, by hub")):
            fl = mg.generate(f, "medium", 4242).floor
            self.assertIn(heading, mg.floor_svgs(fl, False)[0][1])
            if f == 4:
                for h in fl.hubs:
                    h["guilds"] = []
            else:
                for c in fl.cells:
                    if isinstance(c, mg.Settlement):
                        c.tutorial_guild, c.race_guilds, c.class_guilds = False, [], []
            self.assertNotIn(heading, mg.floor_svgs(fl, False)[0][1], f"floor {f}")

    def test_floor_7s_cards_carry_their_guilds(self):
        for size, seed in (("medium", 4242), ("large", 4242), ("large", 9)):
            res = mg.generate(7, size, seed)
            svg = res.svgs[0][1]
            for h in res.floor.hubs:
                if h.guild:
                    self.assertIn(f"guild: {h.guild}", svg, h.label)


class MayorTest(unittest.TestCase):
    """Every settlement on Floors 3 and 6 names a mayor: an NPC, not a boss. The
    rules, written out here: a mayor is 25 to 30 levels below their town's guards,
    since taking a settlement is part of the dungeon, and is statted like a mob at
    points a level by the settlement's size, 1 for a tiny one up to 5 for an XL
    one, and never poorly built."""

    UNDER_GUARDS = range(25, 31)
    PER_LEVEL = {"tiny": 1, "small": 2, "medium": 3, "large": 4, "xl": 5}

    @classmethod
    def setUpClass(cls):
        cls.floors = {(f, s): mg.generate(f, s, 4242, images=False)
                      for f in (3, 6) for s in ("small", "medium", "large")}

    @staticmethod
    def _settlements(fl):
        return [(i, c) for i, c in enumerate(fl.cells) if isinstance(c, mg.Settlement)]

    def test_every_settlement_has_one(self):
        for (floor, size), res in self.floors.items():
            where = f"floor {floor} {size}"
            mayors = [c.mayor for _, c in self._settlements(res.floor)]
            self.assertTrue(mayors, where)
            for (_, c), m in zip(self._settlements(res.floor), mayors):
                self.assertIsInstance(m, mg.Mayor, f"{where} {c.label}")
                self.assertIn(c.guard_level - m.level, self.UNDER_GUARDS, f"{where} {c.label}")
                self.assertIn(m.kind, [t["type"] for t in mg.MOB_BUILDS["types"]], where)
            if floor == 6:
                self.assertTrue(any(c.hostile and c.mayor for _, c in self._settlements(res.floor)),
                                f"{where}: Zockau has one too")
            # No two alike, and no first name that is already someone else's.
            for attr in ("name", "background"):
                values = [getattr(m, attr) for m in mayors]
                self.assertEqual(len(set(values)), len(values), f"{where}: {attr}s")
            epithets = [m.name.split(" ", 1)[1] for m in mayors]
            self.assertEqual(len(set(epithets)), len(epithets), where)
            for _, c in self._settlements(res.floor):
                c.mayor = None
            others = mg._floor_words(res.floor, set())
            for (_, c), m in zip(self._settlements(res.floor), mayors):
                c.mayor = m
                self.assertNotIn(m.name.split()[0], others, f"{where}: {m.name}")

    def test_stats_follow_the_level(self):
        for (floor, size), res in self.floors.items():
            for _, c in self._settlements(res.floor):
                b = mg.mayor_build(c)
                where = f"floor {floor} {size} {c.mayor.name}"
                self.assertEqual(b.points, 5 * 4 + self.PER_LEVEL[c.size] * c.mayor.level, where)
                self.assertEqual(b.poor, "", where)
                self.assertTrue(all(v >= 4 for v in b.stats.values()), where)
                self.assertEqual(b.kind, c.mayor.kind, where)
                # Seeded by the mayor: the same mayor is always the same build.
                self.assertEqual(mg.mayor_build(c).stats, b.stats, where)
        sizes = {c.size for res in self.floors.values() for _, c in self._settlements(res.floor)}
        self.assertEqual(sizes, set(self.PER_LEVEL), "every size of settlement is checked")
        # Never poorly built, though one mob in eight is.
        names = [f"Mayor {n}" for n in mg.BOSS_FIRST]
        town = self._settlements(self.floors[(3, "small")].floor)[0][1]
        self.assertTrue(any(mg.build_mob(n, 70, "mayor").poor for n in names))
        self.assertFalse(any(mg.mayor_build(dataclasses.replace(town, mayor=mg.Mayor(n, 70, "a test", "brute"))).poor
                             for n in names))

    def test_the_write_up_gives_them(self):
        for (floor, size), res in self.floors.items():
            md = res.markdown
            settlements = md[md.index("## Settlements"):]
            self.assertIn("(tiny 1, small 2, medium 3, large 4, XL 5)", settlements)
            for _, c in self._settlements(res.floor):
                m, b = c.mayor, mg.mayor_build(c)
                where = f"floor {floor} {size} {c.label}"
                head = f"- **Mayor:** {m.name}, a level {m.level} {mg.person_of(c.race)}, once {m.background}."
                self.assertIn(head, md, where)
                stats = ", ".join(f"{s} {b.stats[s]}" for s in mg.STAT_ORDER)
                per = self.PER_LEVEL[c.size]
                self.assertIn(f"  - {stats}; HP {b.hp:,}, MP {b.mp}, melee +{b.melee}. A {b.kind}'s "
                              f"build at {per} point{'s' if per > 1 else ''} a level, ", md, where)
                # Under its own town's heading, or Zockau's.
                section = "## Zockau" if c.hostile else f"### {c.label}. {c.name} ("
                self.assertLess(md.index(section), md.index(head), where)
                self.assertEqual(md.count(head), 1, where)

    def test_they_change_nothing_else_on_the_floor(self):
        """Drawn from a stream of their own: the floor is the one built before
        settlements had mayors, with its mayors added."""
        for floor in (3, 6):
            with mock.patch.object(mg, "add_mayors", lambda fl: None):
                without = mg.generate(floor, "large", 4242, images=False).floor
            fl = self.floors[(floor, "large")].floor
            for _, c in self._settlements(fl):
                self.assertIsNotNone(c.mayor)
            data = mg._to_data(fl)
            for cell in data["cells"]:
                cell.pop("mayor", None)
            theirs = mg._to_data(without)
            for cell in theirs["cells"]:
                cell.pop("mayor", None)
            self.assertEqual(data, theirs, f"floor {floor}")

    def test_an_older_floor_file_gets_the_same_mayors(self):
        with tempfile.TemporaryDirectory() as tmp:
            for floor in (3, 6):
                res = self.floors[(floor, "medium")]
                path = os.path.join(tmp, f"f{floor}" + mg.FLOOR_FILE_SUFFIX)
                mg.save_floor_file(res, path)
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
                for cell in data["data"]["cells"]:
                    self.assertEqual(cell.pop("mayor", None) is None, cell["__type__"] == "Region")
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(data, f)
                back = mg.open_floor_file(path)
                self.assertEqual(back.markdown, res.markdown, f"floor {floor}")

    def test_an_edit_restats_them(self):
        res = mg.generate(3, "medium", 4242)
        i, c = self._settlements(res.floor)[0]
        mg.edit_set(res.floor, ["cells", i, "mayor", "level"], c.mayor.level + 10)
        mg.edit_set(res.floor, ["cells", i, "mayor", "name"], "Hortensia the Recounted")
        again = mg.redraw_floor(res)
        b = mg.mayor_build(c)
        self.assertEqual(b.points, 5 * 4 + self.PER_LEVEL[c.size] * c.mayor.level)
        stats = ", ".join(f"{s} {b.stats[s]}" for s in mg.STAT_ORDER)
        self.assertIn(f"- **Mayor:** Hortensia the Recounted, a level {c.mayor.level} ", again.markdown)
        self.assertIn(f"  - {stats}; HP {b.hp:,}", again.markdown)
        self.assertIn(f"Mayor L{c.mayor.level}: Hortensia the Recounted", dict(again.svgs)[""])
        # The panel shows the build, and keeps it: it goes with the background.
        fields = {f.key: f for f in mg.edit_fields(c.mayor)}
        self.assertEqual(set(fields), {"name", "level", "background", "kind"})
        self.assertTrue(fields["kind"].locked)
        self.assertFalse(any(fields[k].locked for k in ("name", "level", "background")))

    def test_a_mayors_past_is_no_threat(self):
        """The sponsor's threat scan reads what a floor throws at a party; who
        runs a town once turned back a flood, which is no sign of deep water."""
        line = "once a hedge wizard who turned back the last flood in the river."
        mayors = "".join(f"- **Mayor:** Someone {k}, a level 90 dwarf, {line}\n"
                         f"  - STR 20, DEX 20, CON 20, INT 90, CHA 30; HP 300.\n" for k in range(4))
        self.assertEqual(mg.threat_suggestions(mayors), [])
        others = "".join(f"- **Feature:** {line}\n" for _ in range(4))
        self.assertIn("water", [t.threat for t in mg.threat_suggestions(others)])

    def test_one_of_a_people(self):
        for race, one in (("Dwarves", "dwarf"), ("City Elves", "city elf"), ("High Elves", "high elf"),
                          ("Lizardmen", "lizardman"), ("Goblins (civilized)", "goblin"),
                          ("Kobolds (civilized)", "kobold"), ("Frog-folk", "frog-folk"),
                          ("Ursine", "ursine"), ("Bopca", "bopca"), ("Changelings", "changeling")):
            self.assertEqual(mg.person_of(race), one)


class HunterTest(unittest.TestCase):
    """Floor 6's hunter parties, hunter by hunter. The rules, written out here:
    hunters carry the same gear and spells crawlers do, and offworld tech only
    gets in smuggled. Every hunter is statted like a crawler, 3 points a level,
    and starts at level 50, as the books' hunters did this season."""

    LEVEL = 50
    PER_LEVEL = 3
    # What a camp or a hunting style can't be built on: offworld tech.
    OFFWORLD_WORDS = ("turret", "drone", "hover", "sensor", "portal generator", "stasis",
                      "beacon", "railgun", "pulse rifle", "exoskeleton")

    @classmethod
    def setUpClass(cls):
        cls.floors = {s: mg.generate(6, s, 4242, images=False) for s in ("small", "medium", "large")}
        items = mg.LOOT_BOXES["items"]
        cls.bank = {pool: set(v if isinstance(v, list) else [i for band in v.values() for i in band])
                    for pool, v in items.items()}

    def _hunters(self):
        for size, res in self.floors.items():
            for p in res.floor.hunters:
                yield size, res, p

    @staticmethod
    def _base(item):
        """An item without its enchantments."""
        return re.sub(r" \([^()]*\)$", "", item)

    def test_every_party_is_its_hunters(self):
        roles = {r["role"]: r for r in mg.HUNTER_ROLES}
        for size, res, p in self._hunters():
            where = f"{size} {p.leader}"
            self.assertEqual(len(p.members), p.size, where)
            self.assertEqual(p.members[0].name, p.leader, f"{where}: the leader first")
            starts = [next(s for s in mg.HUNTER_NAME_PARTS["start"] if h.name.startswith(s))
                      for h in p.members[1:]]
            self.assertEqual(len(set(starts)), len(starts), f"{where}: names start alike")
            for h in p.members:
                self.assertEqual(h.level, self.LEVEL, where)
                self.assertIn(h.role, roles, where)
                self.assertEqual(h.kind, roles[h.role]["kind"], where)
                self.assertEqual(len(h.gear), len(roles[h.role]["gear"]), where)
        for size, res in self.floors.items():
            names = [h.name for p in res.floor.hunters for h in p.members]
            self.assertEqual(len(set(names)), len(names), f"{size}: a name used twice")

    def test_statted_like_a_crawler(self):
        for size, res, p in self._hunters():
            for h in p.members:
                b = mg.hunter_build(h)
                self.assertEqual(b.points, 5 * 4 + self.PER_LEVEL * h.level, h.name)
                self.assertEqual((b.poor, b.kind), ("", h.kind), h.name)
        self.assertEqual(mg.CRAWLER_STATS["knobs"]["points_per_level"], self.PER_LEVEL)

    def test_gear_is_a_crawlers_and_offworld_tech_is_smuggled(self):
        offworld = (self.bank["offworld"] | set(mg.HUNTER_WEAPONS) | set(mg.HUNTER_ARMOR)
                    | set(mg.HUNTER_TECH))
        crawler = set().union(*(v for k, v in self.bank.items() if k != "offworld"))
        smuggling, parties = 0, 0
        for size, res, p in self._hunters():
            mobs = {mg.singular(c.mob.name) for c in res.floor.cells if isinstance(c, mg.Region)}
            for h in p.members:
                for item in h.gear:
                    base = self._base(item)
                    tamed = re.fullmatch(r"a tamed (.+), kept as a minion", item)
                    self.assertTrue(base in crawler or (tamed and tamed.group(1) in mobs),
                                    f"{h.name}: {item}")
                    self.assertNotIn(base, offworld, f"{h.name}: {item}")
            smuggled = [h.smuggled for h in p.members if h.smuggled]
            self.assertLessEqual(len(smuggled), 1, p.leader)
            for item in smuggled:
                self.assertIn(item, self.bank["offworld"], p.leader)
        for seed in range(1, 41):
            for p in mg.generate(6, "large", seed, images=False).floor.hunters:
                parties += 1
                smuggling += any(h.smuggled for h in p.members)
        self.assertTrue(0.35 < smuggling / parties < 0.65, f"{smuggling} of {parties}")
        for text in mg.CAMP_TYPES + mg.HUNT_STYLES + [prize for _, prize in mg.BOUNTY_BOARD]:
            self.assertFalse([w for w in self.OFFWORLD_WORDS if w in text.lower()], text)

    def test_no_ransom_for_a_hunter(self):
        """Not in the books: nobody pays to get a hunter back."""
        for f in mg.FLOORS:
            md = mg.generate(f, "large", 4242, images=False).markdown
            self.assertNotIn("ransom", md.lower(), f"floor {f}")

    def test_a_leader_carries_better(self):
        """A weapon or focus: Gold, one enchantment; a leader's Platinum, two."""
        effects = {q: {e for e, _ in mg.LOOT_BOXES["effects"][q]} for q in ("Gold", "Platinum")}
        for size, res, p in self._hunters():
            for h in p.members:
                quality = "Platinum" if h.name == p.leader else "Gold"
                for item in h.gear:
                    if self._base(item) in self.bank["weapons"] | self.bank["magic"]:
                        fx = re.search(r"\(([^()]*)\)$", item).group(1).split("; ")
                        self.assertEqual(len(fx), mg.LOOT_BOXES["effects_per_item"][quality], item)
                        self.assertTrue(set(fx) <= effects[quality], item)

    def test_the_write_up_gives_them(self):
        for size, res, p in self._hunters():
            md = res.markdown
            self.assertIn(f"### {p.leader}'s party ({p.species}, {p.size} hunters, Level 50)", md)
            for h in p.members:
                b = mg.hunter_build(h)
                stats = ", ".join(f"{s} {b.stats[s]}" for s in mg.STAT_ORDER)
                lead = " (leader)" if h.name == p.leader else ""
                self.assertIn(f"  - **{h.name}**{lead}, {mg.article(h.role)} {h.role}, Level "
                              f"{h.level}. {stats}; HP {b.hp:,}, MP {b.mp}, melee +{b.melee}.", md)
                self.assertIn(f"    - Gear: {'; '.join(h.gear)}.", md)
                if h.smuggled:
                    self.assertIn(f"    - Smuggled in: {h.smuggled}.", md)
            self.assertNotIn("Loadout", md)

    def test_they_change_nothing_else_on_the_floor(self):
        with mock.patch.object(mg, "add_hunters", lambda fl: None):
            without = mg.generate(6, "large", 4242, images=False).floor
        data, theirs = mg._to_data(self.floors["large"].floor), mg._to_data(without)
        for d in (data, theirs):
            for p in d["hunters"]:
                p.pop("members")
        self.assertEqual(data, theirs)

    def test_an_older_floor_file_gets_the_same_hunters(self):
        res = self.floors["medium"]
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "f6" + mg.FLOOR_FILE_SUFFIX)
            mg.save_floor_file(res, path)
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            for p in data["data"]["hunters"]:     # as a party was saved before members
                del p["members"]
                p.update(weapons=["pulse rifle", "sonic lance"], armor="ceramic plate armor",
                         tech=["thermal goggles", "a hover-skiff"])
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f)
            back = mg.open_floor_file(path)
        self.assertEqual(back.markdown, res.markdown)
        for p in back.floor.hunters:
            self.assertFalse({"weapons", "armor", "tech"} & set(vars(p)))

    def test_an_edit_restats_them(self):
        res = mg.generate(6, "small", 4242)
        p = res.floor.hunters[0]
        h = p.members[1]
        mg.edit_set(res.floor, ["hunters", 0, "members", 1, "level"], 62)
        again = mg.redraw_floor(res)
        b = mg.hunter_build(h)
        self.assertEqual(b.points, 5 * 4 + self.PER_LEVEL * 62)
        self.assertIn(f"{p.size} hunters, Levels 50–62)", again.markdown)
        self.assertIn(f"  - **{h.name}**, {mg.article(h.role)} {h.role}, Level 62. STR {b.stats['STR']},",
                      again.markdown)
        fields = {f.key: f for f in mg.edit_fields(h)}
        self.assertTrue(fields["kind"].locked)
        self.assertFalse(any(fields[k].locked for k in ("name", "role", "level", "gear", "smuggled")))

    def test_a_hunters_gear_is_no_threat_sign(self):
        """An enchantment names what it is good against, not what the floor holds."""
        gear = "".join(f"    - Gear: a spear (deals extra damage to undead); a scroll of fireball.\n"
                       f"    - Smuggled in: a sonic lance.\n" for _ in range(4))
        self.assertEqual(mg.threat_suggestions(gear), [])
        self.assertTrue(mg.threat_suggestions(gear.replace("- Gear: ", "- ")))


class CardRarityTest(unittest.TestCase):
    """Floor 8's T'Ghee cards come in seven rarities: Common, Uncommon, Rare, Very
    Rare, Mythic, Legendary and Unique. A region's Common and Uncommon creatures
    are local animals whose names are the pun ("Monk Seals (seals that know
    martial arts)" in the Caribbean), as are two of its Rares; everything rarer
    is supernatural; its one Unique is a local legend. Rarer creatures live
    farther out."""

    RARITIES = ["Common", "Uncommon", "Rare", "Very Rare", "Mythic", "Legendary", "Unique"]
    RINGS = {1: ["Common", "Uncommon"], 2: ["Rare", "Very Rare"], 3: ["Very Rare", "Mythic"]}
    # Animals, by count, in each rarity; the rest of a rarity is supernatural.
    ANIMALS = {"Common": 3, "Uncommon": 3, "Rare": 2}
    PUN = re.compile(r"^[A-Z][^()]+ \([^()]+\)$")
    # The one local legend each region's Unique is.
    UNIQUE = {"Northern Europe": "the Kraken", "Mediterranean": "Scylla",
              "Eastern Europe": "Baba Yaga", "British Isles": "the Loch Ness Monster",
              "East Asia": "Bulgasari (the iron-eater)", "South Asia": "the Yeti",
              "Middle East": "the Simurgh", "West Africa": "Anansi", "Latin America": "La Llorona",
              "Caribbean": "the Lusca (half shark, half octopus)", "North America": "Bigfoot",
              "Oceania": "Kurangaituku (the bird-woman)"}

    def _floors(self):
        for region in mg.FOLKLORE:
            for size in ("small", "medium", "large"):
                yield region, size, mg.generate(8, size, 4242, region=region, images=False)

    def test_every_region_fills_every_rarity(self):
        self.assertEqual(list(mg.CARD_RARITIES), self.RARITIES)
        for region, fk in mg.FOLKLORE.items():
            tiers = fk["creatures"]
            self.assertEqual(list(tiers), self.RARITIES, region)
            for rarity in self.RARITIES[:5]:
                self.assertGreaterEqual(len(tiers[rarity]), 3, f"{region} {rarity}")
            self.assertGreaterEqual(len(tiers["Legendary"]), 5, region)
            self.assertEqual(tiers["Unique"], [self.UNIQUE[region]], region)
            everyone = sum(tiers.values(), [])
            self.assertEqual(len(set(everyone)), len(everyone), f"{region}: a creature twice")
            # Animals first, every one written up as its pun; supernatural after.
            for rarity, n in self.ANIMALS.items():
                for animal in tiers[rarity][:n]:
                    self.assertRegex(animal, self.PUN, f"{region} {rarity}")
            for rarity in ("Rare", "Very Rare", "Mythic", "Legendary", "Unique"):
                animals = set(sum((tiers[r][:n] for r, n in self.ANIMALS.items()), []))
                self.assertFalse(animals & set(tiers[rarity][self.ANIMALS.get(rarity, 0):]),
                                 f"{region} {rarity}")
        self.assertIn("Monk Seals (seals that know martial arts)",
                      mg.FOLKLORE["Caribbean"]["creatures"]["Uncommon"])

    def test_rarer_farther_out(self):
        for region, size, res in self._floors():
            fl, where = res.floor, f"{region} {size}"
            tiers = mg.FOLKLORE[region]["creatures"]
            for z in fl.zones:
                self.assertEqual([c.rarity for c in z.creatures], self.RINGS[z.ring], f"{where} {z.label}")
                for card in z.creatures:
                    self.assertIn(card.name, tiers[card.rarity], where)
                    self.assertIn(card.ability, mg.TOTEM_ABILITIES, where)
            for z in fl.zones:
                if z.legendary:
                    self.assertIn(z.legendary, tiers["Legendary"], where)
            # One Unique a floor, in the outer ring, the region's own legend.
            uniques = [z for z in fl.zones if z.unique]
            self.assertEqual(len(uniques), 1, where)
            z = uniques[0]
            self.assertEqual((z.ring, z.unique), (3, self.UNIQUE[region]), where)
            self.assertIn(z.unique_level, range(90, 100), where)
            self.assertFalse(z.legendary and [o for o in fl.zones if o.ring == 3 and not o.legendary],
                             f"{where}: the Unique shares a zone with a Legendary it needn't")
            # Each rarity dealt from a deck: none comes round again before the rest.
            for rarity in self.RARITIES[:5]:
                dealt = [c.name for z in fl.zones for c in z.creatures if c.rarity == rarity]
                first = dealt[:len(tiers[rarity])]
                self.assertEqual(len(set(first)), len(first), f"{where} {rarity}")
            for r in fl.rivals:
                self.assertTrue(1 <= len(r.totems) <= 4, where)
                for known in r.totems:
                    name, rarity = re.fullmatch(r"(.+) \[(.+)\]", known).groups()
                    self.assertIn(rarity, ("Common", "Uncommon", "Rare", "Very Rare"), where)
                    self.assertIn(name, [mg.creature_name(c) for c in tiers[rarity]], where)

    def test_the_write_up_and_the_map_give_them(self):
        for region, size, res in self._floors():
            md, svg = res.markdown, dict(mg.floor_svgs(res.floor))[""]
            self.assertIn("Cards come in seven rarities: Common, Uncommon, Rare, Very Rare, Mythic, "
                          "Legendary and Unique.", md)
            self.assertNotIn("Epic", md)
            for z in res.floor.zones:
                head = md.index(f"#### {z.label} (")
                lo, hi = z.level_range
                self.assertLess(head, md.index(f"- **Creatures** (Level {lo}–{hi}):", head))
                for card in z.creatures:
                    self.assertIn(f"  - **{card.rarity}:** {card.name}. Totem: summon {card.duration}. "
                                  f"{card.ability}", md[head:])
                if z.unique:
                    self.assertIn(f"- **Unique:** {z.unique} (Level {z.unique_level}).", md[head:])
            # The map: each zone's rarer creature under its label, the other after a "+",
            # trimmed to fit its wedge where it has to be, and the Unique marked.
            tops = [html.unescape(t) for t in re.findall(r'font-size="10"[^>]*>([^<]+)<', svg)]
            for z in res.floor.zones:
                self.assertIn(mg._fit(mg.creature_name(z.creatures[-1].name), 22), tops, region)
            labels = [html.unescape(t) for t in re.findall(r'>\+ ([^<]+)<', svg)]
            self.assertEqual(len(labels), len(res.floor.zones), f"{region} {size}")
            for label, z in zip(labels, res.floor.zones):
                self.assertTrue(mg.creature_name(z.creatures[0].name).startswith(label.rstrip("…")), label)
            self.assertIn("UNIQUE: " + mg._fit(mg.creature_name(self.UNIQUE[region]), 20), html.unescape(svg))

    def test_an_older_floor_file_gets_the_same_creatures(self):
        res = mg.generate(8, "medium", 4242, region="Caribbean", images=False)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "f8" + mg.FLOOR_FILE_SUFFIX)
            mg.save_floor_file(res, path)
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            for z in data["data"]["zones"]:      # one mob a zone, as before rarities
                card = z.pop("creatures")[0]
                z.pop("unique"), z.pop("unique_level")
                z["mob"], z["totem"] = card["name"], dict(card, rarity="Common")
            keep = [r["totems"] for r in data["data"]["rivals"]]
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f)
            back = mg.open_floor_file(path)
        self.assertEqual(back.markdown, res.markdown)
        self.assertEqual([r.totems for r in back.floor.rivals], keep, "a rival keeps its totems")
        for z in back.floor.zones:
            self.assertFalse({"mob", "totem"} & set(vars(z)))


class RaceHomeTest(unittest.TestCase):
    """Floor 8's Phase 3, the race home, with its rules written out here: the
    countdown's last four days, from midnight on December 26th. Fewer than half
    the region's squads have their key; each is dropped at a random point in the
    region and races home to the stairwell by its own start, which the key opens
    for it alone. Every other squad is a blocker, placed at a key-holder's door:
    as many to a door as there are blockers to key-holders. A blocking squad
    holds six totems, Common to Mythic, and a rival squad with a key races home
    rather than blocking."""

    RARITIES = ["Common", "Uncommon", "Rare", "Very Rare", "Mythic", "Legendary", "Unique"]

    @classmethod
    def setUpClass(cls):
        cls.floors = {(size, seed): mg.generate(8, size, seed, images=False)
                      for size in ("small", "medium", "large") for seed in range(1, 9)}

    @staticmethod
    def _split(totem):
        name, rarity = totem.rsplit(" [", 1)
        return name, rarity.rstrip("]")

    def test_the_last_four_days(self):
        for res in self.floors.values():
            fl, md = res.floor, res.markdown
            self.assertEqual(fl.race_home.days, 4)
            self.assertEqual(mg.floor8_phases(fl), {1: (1, 14), 2: (15, 17), 3: (18, 21)})
            self.assertIn("- **Countdown:** 21 days. Phase 1 runs days 1\u201314, Phase 2 days "
                          "15\u201317 and Phase 3 days 18\u201321.", md)
            self.assertIn("## Phase 3 \u2014 The Race Home\n\nDays 18\u201321, from midnight on "
                          "December 26th until the floor collapses.", md)
            self.assertIn("Phase 3 starts at midnight on December 26th and runs the countdown's "
                          "last 4 days.", md)
            # After Phase 2, before the rival squads it talks about.
            self.assertLess(md.index("## Phase 2"), md.index("## Phase 3"))
            self.assertLess(md.index("## Phase 3"), md.index("## Rival Squads"))
        # A countdown set shorter squeezes the first two phases, never the last.
        short = mg.generate(8, "small", 1, days=10, images=False)
        self.assertEqual(mg.floor8_phases(short.floor), {1: (1, 5), 2: (6, 6), 3: (7, 10)})
        self.assertIn("Phase 1 runs days 1\u20135, Phase 2 day 6 and Phase 3 days 7\u201310.",
                      short.markdown)

    def test_fewer_than_half_have_a_key(self):
        for (size, seed), res in self.floors.items():
            fl, rh, md, where = res.floor, res.floor.race_home, res.markdown, f"{size} seed {seed}"
            self.assertTrue(1 <= rh.key_holders < fl.squads / 2, where)
            self.assertTrue(0.24 <= rh.key_holders / fl.squads <= 0.46, where)
            blockers = fl.squads - rh.key_holders
            lo, hi = blockers // rh.key_holders, math.ceil(blockers / rh.key_holders)
            self.assertIn(len(rh.at_your_door), {max(1, lo), hi}, where)
            each = f"{lo} to a door" if lo == hi else f"{lo} or {hi} to a door"
            self.assertIn(f"- **Key-holders:** {rh.key_holders} of the region's roughly {fl.squads} "
                          f"squads have their key", md)
            self.assertIn(f"- **Blockers:** the other {blockers} squads, {each}. A blocker is a squad "
                          f"without a key.", md)

    def test_the_drop_and_the_way_home(self):
        R = 99
        for (size, seed), res in self.floors.items():
            fl, rh, md, where = res.floor, res.floor.race_home, res.markdown, f"{size} seed {seed}"
            self.assertTrue(0 <= rh.drop_bearing < 360 and 0 <= rh.drop_km <= R, where)
            drop, home, route = mg.race_home_way(fl)
            near = next(z for z in fl.zones if z.stairwell == "near")
            # The drop's zone is the one its point is in: the ring by how far
            # out, the wedge by its bearing, wedge 1 north and clockwise.
            ring = 1 if rh.drop_km <= 0.42 * R else 2 if rh.drop_km <= 0.72 * R else 3
            self.assertEqual((drop.ring, drop.wedge), (ring, int(rh.drop_bearing // (360 / fl.wedges))), where)
            # Home is a straight line to the middle of the stairwell's zone.
            b = math.radians((near.wedge + 0.5) * 360 / fl.wedges)
            sx, sy = 0.62 * 0.42 * R * math.sin(b), 0.62 * 0.42 * R * math.cos(b)
            a = math.radians(rh.drop_bearing)
            dx, dy = rh.drop_km * math.sin(a), rh.drop_km * math.cos(a)
            self.assertEqual(home, max(1, round(math.hypot(sx - dx, sy - dy))), where)
            self.assertEqual((route[0], route[-1]), (drop.label, near.label), where)
            self.assertTrue(all(x != y for x, y in zip(route, route[1:])), where)
            self.assertIn(f"- **Your drop:** {drop.label} (", md)
            if drop is near:
                self.assertIn(f"the zone your stairwell is in, {home} km ", md)
            else:
                self.assertIn(f"Your stairwell in {near.label} is {home} km "
                              f"({max(1, round(home / 1.609))} mi) away in a straight line, about "
                              f"{max(1, round(home / 5))} hours on foot at 5 km/h, through ", md)
            svg = dict(mg.floor_svgs(fl))[""]
            self.assertIn('stroke-dasharray="6 4"', svg, where)
            self.assertIn(f"Phase 3: DROP is where you land; the dashed line runs {home} km", html.unescape(svg))

    def test_the_rivals_and_who_is_at_your_door(self):
        rivals_at_doors = rivals_with_keys = 0
        for (size, seed), res in self.floors.items():
            fl, rh, md, where = res.floor, res.floor.race_home, res.markdown, f"{size} seed {seed}"
            names = {r.name for r in fl.rivals}
            self.assertTrue(set(rh.rival_keys) <= names, where)
            at_door = [b.name for b in rh.at_your_door]
            self.assertEqual(len(at_door), len(set(at_door)), where)
            self.assertFalse(set(at_door) & set(rh.rival_keys), f"{where}: a key-holder blocking")
            self.assertEqual(len({b.tactic for b in rh.at_your_door}), len(at_door), where)
            for b in rh.at_your_door:
                self.assertEqual(len(set(b.totems)), 6, f"{where} {b.name}")
                ranks = [self.RARITIES.index(self._split(t)[1]) for t in b.totems]
                self.assertEqual(ranks, sorted(ranks, reverse=True), f"{where} {b.name}: rarest first")
                self.assertLessEqual(max(ranks), self.RARITIES.index("Mythic"), where)
                tiers = mg.FOLKLORE[fl.archetype]["creatures"]
                for t in b.totems:
                    name, rarity = self._split(t)
                    self.assertIn(name, [mg.creature_name(c) for c in tiers[rarity]], where)
                lo, hi = b.levels
                self.assertTrue(64 <= lo <= hi <= 84, where)
                self.assertIn(b.tactic, mg.BLOCKER_TACTICS, where)
                if b.rival:
                    rival = next(r for r in fl.rivals if r.name == b.name)
                    self.assertEqual((b.logo, b.crawlers), (rival.logo, rival.size), where)
                    self.assertTrue(set(rival.totems) <= set(b.totems), f"{where}: it keeps what it caught")
                    rivals_at_doors += 1
                else:
                    self.assertTrue(2 <= b.crawlers <= 5, where)
                    self.assertIn(b.name, mg.BLOCKER_SQUADS, where)
                    self.assertNotIn(b.name, names, where)
                    self.assertIn(b.logo, mg.BLOCKER_LOGOS, where)
                self.assertIn(f"- **{b.name}** ({'rival squad; ' if b.rival else ''}logo: {b.logo}; "
                              f"{b.crawlers} crawlers, Level {lo}\u2013{hi}). Totems: "
                              f"{', '.join(b.totems)}. {b.tactic}", md)
            rivals_with_keys += len(rh.rival_keys)
            n = len(at_door)
            self.assertIn(f"### At your door\n\n{n} squad{'s wait' if n != 1 else ' waits'} at your "
                          f"stairwell door in ", md)
            self.assertIn("- **No key?** Then you're blockers yourselves, in another region: see "
                          "Phase 3 — Without a Key.", md)
            self.assertIn("so a blocker's only way down is to take the key off it before the floor "
                          "collapses.", md)
        self.assertTrue(rivals_at_doors and rivals_with_keys)

    def test_dealt_on_its_own(self):
        """Nothing else on the floor moved, and a floor file from before Phase 3
        gets the one a fresh build of its seed would."""
        res = mg.generate(8, "medium", 4242, images=False)
        base = mg.Generator8("medium", 4242, None).build()
        mg.add_creatures(base)
        mg.add_phase2(base)
        mg.add_safe_rooms8(base)
        mg.add_totem_traits(base)
        bare = dataclasses.replace(res.floor, race_home=None, no_key=None, other_crawlers=[])
        self.assertEqual(mg._to_data(bare), mg._to_data(base))
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "f8" + mg.FLOOR_FILE_SUFFIX)
            mg.save_floor_file(res, path)
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            del data["data"]["race_home"]
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f)
            back = mg.open_floor_file(path)
        self.assertEqual(back.markdown, res.markdown)

    def test_its_words_are_no_threat_sign(self):
        """A blocking squad's name, logo and tactic say how it fights, not what
        the floor holds."""
        owners, _ = mg._sign_index()
        for text in mg.BLOCKER_SQUADS + mg.BLOCKER_LOGOS + mg.BLOCKER_TACTICS:
            self.assertFalse(set(re.findall(r"[a-z]+", text.lower())) & set(owners), text)


class Floor8RegionsTest(unittest.TestCase):
    """Where a Floor 8 squad goes, with the books' counts written out here. It
    picks its own region, from all over the Earth. Phase 2 offers it three other
    regions ("at least two", the announcement says) and is fought in the one it
    picks, on a map of its own, where the deckmasters, the vending machine and
    the key are. A squad with its key goes back to its own region for Phase 3;
    one without is offered two or three regions where key-holders are racing
    home, and is placed at a key-holder's door in the one it picks, on a third
    map. A pick is the first offered unless told, and another pick deals that
    region again and nothing else."""

    RARITIES = ["Common", "Uncommon", "Rare", "Very Rare", "Mythic", "Legendary", "Unique"]

    @classmethod
    def setUpClass(cls):
        cls.places = mg.f8_places()
        cls.floors = {(size, seed): mg.generate(8, size, seed)
                      for size in ("small", "medium", "large") for seed in range(1, 7)}

    def test_the_squad_picks_where_it_starts(self):
        self.assertEqual(len(self.places), sum(len(fk["places"]) for fk in mg.FOLKLORE.values()))
        for text, place in (("Havana, Cuba", "Havana, Cuba"), ("havana", "Havana, Cuba"),
                            ("  KYOTO ", "Kyoto, Japan"), ("Port-au", "Port-au-Prince, Haiti")):
            fl = mg.generate(8, "small", 3, place=text, images=False).floor
            self.assertEqual((fl.place, fl.archetype), (place, self.places[place]), text)
        # A place says its region: the same zones as naming the region.
        here = mg.generate(8, "small", 3, place="Havana", images=False).floor
        there = mg.generate(8, "small", 3, region="Caribbean", images=False).floor
        self.assertEqual(mg._to_data(here.zones), mg._to_data(there.zones))
        for kw, said in (({"place": "Atlantis"}, "no Floor 8 place is called 'Atlantis'"),
                         ({"place": "Sa"}, "no Floor 8 place is called 'Sa'"),
                         ({"place": "Havana", "region": "East Asia"}, "Havana, Cuba is in Caribbean, not East Asia")):
            with self.assertRaises(mg.MapgenError) as cm:
                mg.generate(8, "small", 3, images=False, **kw)
            self.assertIn(said, str(cm.exception))

    def test_phase_2_offers_three_other_regions(self):
        for (size, seed), res in self.floors.items():
            fl, ph, md, where = res.floor, res.floor.phase2, res.markdown, f"{size} seed {seed}"
            self.assertEqual(len(ph.options), 3, where)
            regions = [self.places[p] for p in ph.options]
            self.assertEqual(len(set(regions)), 3, f"{where}: two offers of one folklore")
            self.assertNotIn(fl.archetype, regions, where)
            self.assertEqual((ph.choice, ph.region.place), (ph.options[0], ph.options[0]), where)
            self.assertEqual(ph.region.archetype, self.places[ph.choice], where)
            self.assertEqual((ph.region.wedges, len(ph.region.zones)), (fl.wedges, 3 * fl.wedges), where)
            self.assertIn(f"## Phase 2 — The Assault\n\nDays 15–17. Your squad leaves {fl.place} "
                          f"for another region,", md)
            self.assertIn(f"- **Offered:** {ph.options[0]}; {ph.options[1]}; or {ph.options[2]}. "
                          f"This write-up takes **{ph.choice}**.", md)
            self.assertIn(f"- **Phase 2 region:** {ph.choice} ({ph.region.archetype} folklore)", md)
            self.assertIn("is offered 3 other regions and is sent to the one it picks.", md)

    def test_the_deckmasters_are_in_phase_2s_region(self):
        for (size, seed), res in self.floors.items():
            fl, reg, md, where = res.floor, res.floor.phase2.region, res.markdown, f"{size} seed {seed}"
            self.assertFalse(any(z.deckmasters or z.vending or z.key for z in fl.zones), where)
            self.assertEqual(sorted(d for z in reg.zones for d in z.deckmasters), list(range(1, 10)), where)
            for d in fl.deckmasters:
                z = next(z for z in reg.zones if z.label == d.zone)
                self.assertIn(d.number, z.deckmasters, where)
                self.assertEqual(z.ring, 1 if d.number <= 3 else 2 if d.number <= 6 else 3, where)
                self.assertIn(f"| {d.number} | {d.level} | {d.zone} |", md)
            vend, key = [z for z in reg.zones if z.vending], [z for z in reg.zones if z.key]
            self.assertEqual((len(vend), len(key)), (1, 1), where)
            self.assertEqual((vend[0].ring, key[0].ring), (2, 2), where)
            self.assertIsNot(vend[0], key[0], where)
            self.assertTrue(10 <= key[0].key_km <= 15, where)
            self.assertEqual(sorted(z.stairwell for z in reg.zones if z.stairwell), ["far", "near"], where)
            # Its zones are written up under its city's name, with its own folklore.
            tiers = mg.FOLKLORE[reg.archetype]["creatures"]
            city = reg.place.split(",")[0]
            for z in reg.zones:
                head = md.index(f"#### {city} {z.label} (")
                self.assertGreater(head, md.index("## Phase 2 — The Assault"), where)
                for card in z.creatures:
                    self.assertIn(card.name, tiers[card.rarity], where)
                    self.assertIn(f"  - **{card.rarity}:** {card.name}. Totem: summon {card.duration}. "
                                  f"{card.ability}", md[head:])
                if z.deckmasters:
                    self.assertIn("deckmaster " + ", ".join(f"#{d}" for d in z.deckmasters),
                                  md[head:md.index("\n", head)], where)
            maps = dict(res.svgs)
            self.assertNotIn(">DM #", maps[""], where)
            self.assertNotIn(">VENDING<", maps[""], where)
            self.assertEqual(maps["_phase2"].count(">VENDING<"), 1, where)
            self.assertIn(f"These stairwells aren't yours: your key opens the one in {fl.place}.",
                          html.unescape(maps["_phase2"]))

    def test_another_pick_deals_only_that_region(self):
        base = self.floors[("medium", 2)]
        opts, strip = base.floor.phase2.options, lambda fl, **kw: mg._to_data(dataclasses.replace(fl, **kw))
        ladder = lambda fl: [(d.number, d.level, d.bodyguards, d.quirk) for d in fl.deckmasters]
        for pick in ("2", opts[1], opts[1].split(",")[0].lower()):
            other = mg.generate(8, "medium", 2, phase2=pick, images=False).floor
            self.assertEqual((other.phase2.choice, other.phase2.region.place), (opts[1], opts[1]), pick)
            self.assertEqual(other.phase2.options, opts)
            self.assertEqual(strip(other, phase2=None, deckmasters=[]),
                             strip(base.floor, phase2=None, deckmasters=[]), "something else moved")
            self.assertEqual(ladder(other), ladder(base.floor))
        nk = base.floor.no_key
        other = mg.generate(8, "medium", 2, phase3="2", images=False).floor
        self.assertEqual((other.no_key.choice, other.no_key.region.place), (nk.options[1], nk.options[1]))
        self.assertEqual(strip(other, no_key=None), strip(base.floor, no_key=None))
        # A place that wasn't offered will do, and the write-up says whose call it was.
        free = next(p for p in self.places if p != base.floor.place and p not in opts)
        res = mg.generate(8, "medium", 2, phase2=free, images=False)
        self.assertEqual(res.floor.phase2.region.place, free)
        self.assertIn(f"This write-up takes **{free}**, which wasn't offered: the DM's call.", res.markdown)
        for kw, said in (({"phase2": "4"}, "Phase 2 offers 3 regions on this seed"),
                         ({"phase3": "9"}, f"Phase 3 offers {len(nk.options)} regions on this seed"),
                         ({"phase2": base.floor.place}, "somewhere other than where the squad started"),
                         ({"phase3": "Atlantis"}, "Phase 3: no Floor 8 place is called 'Atlantis'")):
            with self.assertRaises(mg.MapgenError) as cm:
                mg.generate(8, "medium", 2, images=False, **kw)
            self.assertIn(said, str(cm.exception))

    def test_without_a_key(self):
        counts = set()
        for (size, seed), res in self.floors.items():
            fl, nk, md, where = res.floor, res.floor.no_key, res.markdown, f"{size} seed {seed}"
            reg = nk.region
            counts.add(len(nk.options))
            self.assertEqual(len(set(nk.options)), len(nk.options), where)
            self.assertFalse({fl.place, *fl.phase2.options} & set(nk.options), where)
            self.assertEqual((nk.choice, reg.place), (nk.options[0], nk.options[0]), where)
            self.assertTrue(1 <= nk.key_holders < nk.squads / 2, where)
            self.assertEqual(len(nk.holders), {"small": 2, "medium": 3, "large": 4}[size], where)
            names = [h.name for h in nk.holders] + [b.name for b in nk.with_you]
            self.assertEqual(len(set(names)), len(names), where)
            self.assertFalse(set(names) & ({r.name for r in fl.rivals}
                                           | {b.name for b in fl.race_home.at_your_door}), where)
            tiers = mg.FOLKLORE[reg.archetype]["creatures"]
            for squad in nk.holders + nk.with_you:
                self.assertEqual(len(set(squad.totems)), 6, f"{where} {squad.name}")
                ranks = []
                for totem in squad.totems:
                    name, rarity = totem.rsplit(" [", 1)
                    self.assertIn(name, [mg.creature_name(c) for c in tiers[rarity.rstrip("]")]], where)
                    ranks.append(self.RARITIES.index(rarity.rstrip("]")))
                self.assertEqual(ranks, sorted(ranks, reverse=True), f"{where} {squad.name}: rarest first")
                self.assertTrue(2 <= squad.crawlers <= 5, where)
            for k, h in enumerate(nk.holders, start=1):
                lo, hi = h.levels
                self.assertTrue(70 <= lo <= hi <= 90, where)
                self.assertIn(h.stairwell, ("near", "far"), where)
                self.assertTrue(0 <= h.drop_bearing < 360 and 0 <= h.drop_km <= 99 and h.blockers >= 1, where)
                self.assertIn(h.plan, mg.HOLDER_PLANS, where)
                drop, home, route = mg.way_home8(reg, h.drop_bearing, h.drop_km, h.stairwell)
                door = next(z for z in reg.zones if z.stairwell == h.stairwell)
                self.assertEqual((route[0], route[-1]), (drop.label, door.label), where)
                line = next(x for x in md.splitlines() if x.startswith(f"- **{k}. {h.name}** (logo: {h.logo}; "))
                self.assertIn(f"Level {lo}–{hi}). Totems: {', '.join(h.totems)}. Dropped in {drop.label} (", line)
                self.assertIn(f"{home} km ({max(1, round(home / 1.609))} mi) away in a straight line", line)
                self.assertIn(f"{h.blockers} squad{'s' if h.blockers != 1 else ''} at its door"
                              + (", yours among them. " if h.name == nk.door else ". ") + h.plan, line)
            self.assertEqual(len({h.plan for h in nk.holders}), len(nk.holders), where)
            mine = next(h for h in nk.holders if h.name == nk.door)
            self.assertEqual(len(nk.with_you), min(3, mine.blockers - 1), where)
            for b in nk.with_you:
                self.assertTrue(64 <= b.levels[0] <= b.levels[1] <= 84, where)
            door = next(z for z in reg.zones if z.stairwell == mine.stairwell)
            self.assertIn(f"- **Your door:** {mg.possessive(nk.door)}, the {mine.stairwell} stairwell in "
                          f"{door.label} (", md)
            self.assertIn(f"## Phase 3 — Without a Key\n\nNo key by midnight on December 26th, and your "
                          f"squad is offered {len(nk.options)} regions where key-holders are racing home.", md)
            self.assertIn("One key takes one squad down", md)
            self.assertLess(md.index("## Phase 3 — The Race Home"), md.index("## Phase 3 — Without a Key"))
            self.assertLess(md.index("## Phase 3 — Without a Key"), md.index("## Rival Squads"))
            city = reg.place.split(",")[0]
            for z in reg.zones:
                self.assertIn(f"#### {city} {z.label} (", md, where)
        self.assertEqual(counts, {2, 3}, "a squad without a key is offered two or three regions")

    def test_three_maps(self):
        for (size, seed), res in self.floors.items():
            fl, where = res.floor, f"{size} seed {seed}"
            self.assertEqual([s for s, _ in res.svgs], ["", "_phase2", "_phase3"], where)
            self.assertEqual([mg.map_title(s) for s, _ in res.svgs],
                             ["Main map", "Phase 2 region", "Phase 3 region, without a key"])
            self.assertEqual([mg.map_section(res.markdown, 8, s) for s, _ in res.svgs],
                             ["Phase 1 — Zones", "Phase 2 — The Assault", "Phase 3 — Without a Key"])
            maps = {s: html.unescape(svg) for s, svg in res.svgs}
            self.assertIn(f">Floor 8 — {fl.place}<", maps[""])
            self.assertIn(f">Floor 8, Phase 2 — {fl.phase2.choice}<", maps["_phase2"])
            self.assertIn(f">Floor 8, Phase 3 without a key — {fl.no_key.choice}<", maps["_phase3"])
            # The key-holders' drops, each with its line home; none on Phase 2's map.
            self.assertEqual(maps["_phase3"].count('stroke-dasharray="6 4"'), len(fl.no_key.holders), where)
            self.assertNotIn("stroke-dasharray", maps["_phase2"], where)
            for h in fl.no_key.holders:
                self.assertIn(f">{mg._fit(h.name, 18)}<", maps["_phase3"], where)
            self.assertIn(f"You're placed at {mg.possessive(fl.no_key.door)} door (", maps["_phase3"])
            self.assertEqual([mg.part_map(fl, p) for p in (("zones", 0), ("deckmasters", 0),
                                                           ("phase2", "region", "zones", 0),
                                                           ("no_key", "holders", 0), ("race_home",))],
                             [None, "_phase2", "_phase2", "_phase3", None])
            # Every region's creatures are statted, each under its own city.
            for reg in (fl.phase2.region, fl.no_key.region):
                self.assertIn(f"{reg.place.split(',')[0]}, zone R1W1", res.markdown, where)

    def test_changing_a_choice_in_the_panel(self):
        res = mg.generate(8, "small", 5)
        fl, opts = res.floor, res.floor.phase2.options
        fields = {f.key: f for f in mg.edit_fields(fl.phase2)}
        self.assertTrue(fields["options"].locked and not fields["choice"].locked)
        mg.edit_set(fl, ["phase2", "choice"], "3")
        back = mg.redraw_floor(res)
        self.assertEqual((fl.phase2.choice, fl.phase2.region.place), (opts[2], opts[2]))
        fresh = mg.generate(8, "small", 5, phase2="3")
        self.assertEqual((back.markdown, back.svgs), (fresh.markdown, fresh.svgs))
        # A pick that names no place is put back as it was.
        mg.edit_set(fl, ["phase2", "choice"], "Rewritten at the table")
        again = mg.redraw_floor(back)
        self.assertEqual(fl.phase2.choice, opts[2])
        self.assertEqual(again.markdown, back.markdown)
        # The same for a squad without a key, by name.
        last = fl.no_key.options[-1]
        mg.edit_set(fl, ["no_key", "choice"], last.split(",")[0])
        third = mg.redraw_floor(again)
        self.assertEqual((fl.no_key.choice, fl.no_key.region.place), (last, last))
        self.assertIn(f"Floor 8, Phase 3 without a key — {last}", html.unescape(dict(third.svgs)["_phase3"]))

    def test_an_older_floor_file_gets_them(self):
        """A floor file from before Phase 2 had a region of its own has the
        deckmasters in the squad's own zones: they are lifted out, and the file
        draws as a fresh build of its seed does."""
        res = mg.generate(8, "medium", 4242)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "f8" + mg.FLOOR_FILE_SUFFIX)
            mg.save_floor_file(res, path)
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            del data["data"]["phase2"], data["data"]["no_key"]
            zones = data["data"]["zones"]
            zones[0]["deckmasters"] = [1, 2]
            middle = [z for z in zones if z["ring"] == 2]
            middle[0]["vending"], middle[1]["key"], middle[1]["key_km"] = True, True, 12
            for d in data["data"]["deckmasters"]:
                d["zone"] = "R1W1"
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f)
            back = mg.open_floor_file(path)
        self.assertEqual((back.markdown, back.svgs), (res.markdown, res.svgs))

    def test_their_words_are_no_threat_sign(self):
        owners, _ = mg._sign_index()
        for text in mg.HOLDER_PLANS:
            self.assertFalse(set(re.findall(r"[a-z]+", text.lower())) & set(owners), text)


class Floor8LegendStatsTest(unittest.TestCase):
    """Floor 8's Legendaries and Uniques are in the Bestiary with stats, in
    every region: a Legendary on a county boss's points, and a Unique, a
    demigod in the books, on a floor boss's, the most there is; neither poorly
    built. Each hits as a mob does, one attack a round of an elite's die, and
    the floor's multiplier does the rest."""

    TIER = {"Legendary": "county", "Unique": "floor"}

    def test_every_legendary_and_unique_is_statted(self):
        for size in ("small", "medium", "large"):
            for seed in (1, 2, 3):
                res = mg.generate(8, size, seed, images=False)
                fl, where = res.floor, f"{size} seed {seed}"
                beasts = mg.floor_bestiary(fl)
                want = []
                for city, reg in (("", fl), (fl.phase2.region.place.split(",")[0] + ", ", fl.phase2.region),
                                  (fl.no_key.region.place.split(",")[0] + ", ", fl.no_key.region)):
                    for z in reg.zones:
                        for rarity, text, level in (("Legendary", z.legendary, z.legendary_level),
                                                    ("Unique", z.unique, z.unique_level)):
                            if text:
                                name = mg.creature_name(text)
                                want.append((rarity, name[0].upper() + name[1:], f"{city}zone {z.label}", level))
                got = [(b.title, b.name, b.where, b.level) for b in beasts if b.tier != "mob"]
                self.assertEqual(got, want, where)
                self.assertEqual(sum(r == "Unique" for r, *_ in want), 3, where)
                points = mg.MOB_BUILDS["tier_points"]
                for b in (b for b in beasts if b.tier != "mob"):
                    self.assertEqual(b.tier, self.TIER[b.title], where)
                    self.assertEqual(b.points, 5 * mg.MOB_BUILDS["base"] + points[b.tier] * b.level, where)
                    self.assertEqual(b.poor, "", where)
                    self.assertEqual((b.is_boss, b.attacks, b.dice), (False, 1, (1 + b.level // 5, 8)), where)
                    self.assertEqual(b.hit[0], int((b.dice[0] * 8 + b.flat) * 5), where)
                    s = b.stats
                    self.assertIn(f"| {b.name} | {b.where} | {b.level} | {b.title}, "
                                  f"{b.kind} | {s['STR']} | {s['DEX']} | {s['CON']} | {s['INT']} | "
                                  f"{s['CHA']} | {b.hp:,} |", res.markdown, where)
                # The zones' own creatures are still mobs, two a zone.
                self.assertEqual(sum(b.tier == "mob" for b in beasts), 3 * 2 * 3 * fl.wedges, where)
                self.assertIn("### Bosses against a party", res.markdown)
                self.assertEqual(self.TIER["Unique"], max(points, key=points.get), where)
                self.assertEqual(res.markdown.count("Stats are in the Bestiary."), len(want), where)

    def test_a_crew_level_moves_them(self):
        def rows(res):
            with mg.crew_levels(8, res.floor.crew_level):
                return [b for b in mg.floor_bestiary(res.floor) if b.tier != "mob"]
        was, now = rows(mg.generate(8, "medium", 42, images=False)), rows(mg.generate(8, "medium", 42, crew=100, images=False))
        self.assertEqual([(b.name, b.kind, b.level + 30) for b in was], [(b.name, b.kind, b.level) for b in now])


class Floor8TotemTest(unittest.TestCase):
    """Floor 8's totems are worth catching, and worth catching together. A
    zone's creature is statted by its card's rarity, on more points than an
    ordinary mob and harder dice the rarer it is. Every card has a bond or two
    out of eighteen, the creature's own wherever it is caught and given by what
    the creature is; bonds out together do more, each pairs with another, and
    each is strong against two. A Mythic, Legendary or Unique card has a
    personality."""

    BUILD = {"Common": (2, 6, 1), "Uncommon": (2, 8, 1), "Rare": (3, 8, 1),
             "Very Rare": (3, 8, 1), "Mythic": (4, 8, 1)}        # points a level, die, attacks
    MINDED = ("Mythic", "Legendary", "Unique")

    @classmethod
    def setUpClass(cls):
        cls.floors = {(size, seed): mg.generate(8, size, seed, images=False)
                      for size in ("small", "medium", "large") for seed in (1, 2, 3)}

    @staticmethod
    def _regions(fl):
        return (fl, fl.phase2.region, fl.no_key.region)

    @staticmethod
    def _cards(reg):
        return [c for z in reg.zones for c in z.creatures + [x for x in (z.legendary_card, z.unique_card) if x]]

    def test_a_creature_is_statted_by_its_cards_rarity(self):
        for (size, seed), res in self.floors.items():
            fl, where = res.floor, f"{size} seed {seed}"
            beasts = [b for b in mg.floor_bestiary(fl) if b.tier == "mob"]
            cards = [c for reg in self._regions(fl) for z in reg.zones for c in z.creatures]
            self.assertEqual([b.title for b in beasts], [c.rarity for c in cards], where)
            for b in beasts:
                points, die, attacks = self.BUILD[b.title]
                self.assertEqual(b.points, 5 * mg.MOB_BUILDS["base"] + points * b.level, f"{where} {b.name}")
                self.assertEqual((b.dice[1], b.attacks), (die, attacks), f"{where} {b.name}")
                if b.title not in ("Common", "Uncommon"):
                    self.assertEqual(b.poor, "", f"{where} {b.name}")
                self.assertIn(f"| {b.name} | {b.where} | {b.level} ({b.band[0]}–{b.band[1]}) | {b.title}, "
                              f"{b.kind}", res.markdown, where)
            self.assertIn("Common 2, Uncommon 2, Rare 3, Very Rare 3, Mythic 4, Legendary 5, Unique 9 a level.",
                          res.markdown)
            self.assertIn("Every one hits as a mob does, one attack a round, a Legendary and a Unique included.",
                          res.markdown)
            # Nothing on the floor has more than one attack a round.
            self.assertEqual({b.attacks for b in mg.floor_bestiary(fl)}, {1}, where)
            # An ordinary crawler is still read from the zones' own creatures.
            self.assertTrue(mg.party_levels(8, mg.floor_bestiary(fl))[2], where)

    def test_rarer_is_stronger(self):
        """At one level, each rarity's hardest round is no softer than the one below's."""
        was = 0
        for rarity, (points, hits) in mg.FLOOR8_CFG["card_builds"].items():
            b = mg.build_mob("Kelpies", 60, per_level=points, hit_tier=hits, well_built=True)
            self.assertGreaterEqual(b.round_max, was, rarity)
            was = b.round_max
        plain = mg.build_mob("Kelpies", 60, well_built=True)
        common = mg.build_mob("Kelpies", 60, per_level=2, hit_tier="ordinary", well_built=True)
        self.assertGreater(common.hp, plain.hp)

    def test_every_card_has_a_bond(self):
        bonds = [b["name"] for b in mg.TOTEM_BONDS]
        self.assertEqual((len(bonds), len(set(bonds))), (18, 18))
        # Each pairs with another, round in one ring of all eighteen.
        nxt = {b["name"]: b["with"] for b in mg.TOTEM_BONDS}
        ring, at = [], bonds[0]
        while at not in ring:
            ring.append(at)
            at = nxt[at]
        self.assertEqual(sorted(ring), sorted(bonds))
        # Each is strong against two others, and two others are strong against it.
        beaten = collections.Counter()
        for b in mg.TOTEM_BONDS:
            self.assertEqual(len(set(b["strong"])), 2, b["name"])
            self.assertTrue(set(b["strong"]) <= set(bonds) - {b["name"]}, b["name"])
            beaten.update(b["strong"])
        self.assertEqual(dict(beaten), {b: 2 for b in bonds})
        self.assertFalse([(a["name"], x) for a in mg.TOTEM_BONDS for x in a["strong"]
                          if a["name"] in next(b for b in mg.TOTEM_BONDS if b["name"] == x)["strong"]],
                         "two bonds each strong against the other")
        # Every creature in the bank has its own bond or two, by what it is.
        used = collections.Counter()
        for fk in mg.FOLKLORE.values():
            for tier in fk["creatures"].values():
                for text in tier:
                    mine = mg.CREATURE_BONDS.get(mg.creature_name(text))
                    self.assertTrue(mine and 1 <= len(mine) <= 2 and len(set(mine)) == len(mine), text)
                    self.assertTrue(set(mine) <= set(bonds), text)
                    self.assertEqual(mg.card_bond(text), " + ".join(mine), text)
                    used.update(mine)
        self.assertEqual(set(used), set(bonds))
        for who, want in (("Killer Whales", "Tide + Hollow"), ("Fire Salamanders", "Ember"),
                          ("the Yeti", "Rime + Brawl"), ("Wolf Spiders", "Hive + Hollow"),
                          ("a Thunderbird", "Spark + Gale")):
            self.assertEqual(mg.card_bond(who), want)
        self.assertEqual(mg.card_bond("Kelpies (water horses)"), mg.card_bond("kelpies"))
        # One the bank doesn't know still gets a bond, the same each time.
        self.assertIn(mg.card_bond("Table Lamps"), bonds)
        self.assertEqual(mg.card_bond("Table Lamps"), mg.card_bond("table lamps (very bright)"))
        self.assertEqual(mg.card_bonds("Tide + Veil"), ["Tide", "Veil"])
        self.assertEqual(mg.card_bonds("Tide, Veil"), ["Tide", "Veil"])
        two = 0
        for (size, seed), res in self.floors.items():
            for reg in self._regions(res.floor):
                for card in self._cards(reg):
                    self.assertEqual(card.bond, mg.card_bond(card.name), card.name)
                    two += len(mg.card_bonds(card)) == 2
        self.assertTrue(two)

    def test_a_high_card_has_a_personality(self):
        known = [p["name"] for p in mg.TOTEM_PERSONALITIES]
        for (size, seed), res in self.floors.items():
            for reg in self._regions(res.floor):
                where = f"{size} seed {seed}, {reg.place}"
                for card in self._cards(reg):
                    self.assertEqual(bool(card.personality), card.rarity in self.MINDED, f"{where} {card.name}")
                    if card.personality:
                        self.assertIn(card.personality, known, where)
                for z in reg.zones:
                    self.assertEqual((z.legendary_card is not None, z.unique_card is not None),
                                     (bool(z.legendary), bool(z.unique)), f"{where} {z.label}")
                    for card, rarity in ((z.legendary_card, "Legendary"), (z.unique_card, "Unique")):
                        if card is not None:
                            self.assertEqual(card.rarity, rarity, where)
                            self.assertIn(card.ability, mg.TOTEM_ABILITIES, where)

    def test_they_are_in_the_write_up(self):
        for (size, seed), res in self.floors.items():
            fl, md, where = res.floor, res.markdown, f"{size} seed {seed}"
            self.assertLess(md.index("## Floor Rules"), md.index("## Totem Synergies"))
            self.assertLess(md.index("## Totem Synergies"), md.index("## Phase 1 — Zones"))
            for b in mg.TOTEM_BONDS:
                self.assertIn(f"| **{b['name']}** | {b['of']} | {b['two']} | {b['three']} | With {b['with']}: "
                              f"{b['paired']} | {b['strong'][0]} and {b['strong'][1]} |", md)
            self.assertIn("deals 25% more damage to a totem or creature of a bond its own is strong against", md)
            for reg in self._regions(fl):
                self.assertIn(f"### Bonds in {reg.place}", md, where)
                for card in self._cards(reg):
                    line = next(ln for ln in md.split("\n")
                                if f"Totem: summon {card.duration}. {card.ability} "
                                   f"{'Bonds' if '+' in card.bond else 'Bond'}: {card.bond}." in ln
                                and (card.rarity in self.MINDED) == ("Personality:" in ln))
                    if card.personality:
                        plays = next(p["plays"] for p in mg.TOTEM_PERSONALITIES if p["name"] == card.personality)
                        self.assertIn(f"Personality: {card.personality}: {plays}", md, where)
                        self.assertIn(f"- **{card.personality}:** {plays}", md, where)
                    mine = mg.card_bonds(card)
                    for bond in mine:
                        also = [b for b in mine if b != bond]
                        row = next(ln for ln in md[md.index(f"### Bonds in {reg.place}"):].split("\n")
                                   if ln.startswith(f"- **{bond}:** "))
                        self.assertIn(f"{mg.creature_name(card.name)} ({card.rarity}"
                                      + (f", also {also[0]})" if also else ")"), row, where)

    def test_dealt_on_their_own_and_kept(self):
        res = mg.generate(8, "medium", 4242)
        data = json.loads(json.dumps(mg.floor_file_data(res)))
        regions = (data["data"], data["data"]["phase2"]["region"], data["data"]["no_key"]["region"])
        for reg in regions:
            for z in reg["zones"]:
                del z["legendary_card"], z["unique_card"]
                for card in z["creatures"]:
                    del card["bond"], card["personality"]
        back = mg.render_floor_data(data)
        self.assertEqual((back.markdown, back.svgs), (res.markdown, res.svgs))
        # A region has the same cards however the squad reaches it.
        other = mg.generate(8, "medium", 4242, phase3="2", images=False).floor
        self.assertEqual(mg._to_data(other.phase2.region.zones), mg._to_data(res.floor.phase2.region.zones))
        # The DM's own bond and personality are kept and written out.
        fl = res.floor
        zi = next(i for i, z in enumerate(fl.zones) if z.unique)
        mg.edit_set(fl, ["zones", zi, "unique_card", "personality"], "Homesick")
        mg.edit_set(fl, ["zones", zi, "unique_card", "bond"], "Moon, Rime")
        md = mg.redraw_floor(res).markdown
        self.assertIn("Bonds: Moon + Rime. Personality: Homesick.", md)
        self.assertIn("- **Homesick**", md)
        self.assertIn(f"- **Moon:** {mg.creature_name(fl.zones[zi].unique)} (Unique, also Rime)", md)


class Floor8SafeRoomsTest(unittest.TestCase):
    """Where Floor 8's safe rooms are. A region has two, four or eight by the
    floor's size, the squad's own and each one it goes to alike. The first is
    a short walk from the starting structure; the rest are spread over the
    rings and wedges. Each is in its zone's write-up and numbered on its
    region's map."""

    COUNT = {"small": 2, "medium": 4, "large": 8}
    SQUARE = 'fill="#3a6ea5"'

    @classmethod
    def setUpClass(cls):
        cls.floors = {(size, seed): mg.generate(8, size, seed)
                      for size in ("small", "medium", "large") for seed in range(1, 7)}

    @staticmethod
    def _regions(fl):
        return (((), fl), (("phase2", "region"), fl.phase2.region), (("no_key", "region"), fl.no_key.region))

    def test_two_four_or_eight_in_every_region(self):
        for (size, seed), res in self.floors.items():
            for _, reg in self._regions(res.floor):
                where = f"{size} seed {seed}, {reg.place}"
                rooms = reg.safe_rooms
                self.assertEqual(len(rooms), self.COUNT[size], where)
                for r in rooms:
                    self.assertTrue(0 <= r.bearing < 360 and 0 < r.km <= mg.FLOOR8_CFG["radius_km"], where)
                    self.assertIn(r.what, [w for ws in mg.SAFE_ROOMS8.values() for w in ws], where)
                self.assertEqual(len({r.what for r in rooms}), len(rooms), f"{where}: one place twice")

    def test_the_first_is_by_the_start_and_the_rest_are_spread_out(self):
        for (size, seed), res in self.floors.items():
            for _, reg in self._regions(res.floor):
                where = f"{size} seed {seed}, {reg.place}"
                found = mg.safe_rooms_in8(reg)
                self.assertEqual([k for k, _, _ in found], list(range(1, len(found) + 1)), where)
                self.assertTrue(4 <= found[0][1].km <= 9, where)
                # Round the rings in turn: the first by the start, then middle, outer, inner.
                self.assertEqual([z.ring for _, _, z in found], [1, 2, 3, 1, 2, 3, 1, 2][:len(found)], where)
                # No wedge has a second until every wedge has one.
                wedges = [z.wedge for _, _, z in found[1:]]
                self.assertEqual(len(set(wedges)), len(wedges), where)
                # What it is suits its ring: a village pub is not downtown.
                for _, r, z in found:
                    self.assertIn(r.what, mg.SAFE_ROOMS8[str(z.ring)], where)

    def test_they_are_in_the_write_up(self):
        for (size, seed), res in self.floors.items():
            fl, md = res.floor, res.markdown
            for base, reg in self._regions(fl):
                where = f"{size} seed {seed}, {reg.place}"
                n = self.COUNT[size]
                first = mg.safe_rooms_in8(reg)[0]
                self.assertIn(f"- **Safe rooms:** {n}, numbered on the map, by distance and direction "
                              f"from the starting structure: 1 in {first[2].label} ({first[1].km} km ", md, where)
                city = "" if reg is fl else reg.place.split(",")[0] + " "
                for z in reg.zones:
                    mine = mg.safe_rooms_in8(reg, z)
                    head = next(ln for ln in md.split("\n") if ln.startswith(f"#### {city}{z.label} ("))
                    self.assertEqual("SAFE ROOM" in head, bool(mine), f"{where} {z.label}")
                    self.assertEqual(f"SAFE ROOM x{len(mine)}" in head, len(mine) > 1, f"{where} {z.label}")
                for k, r, z in mg.safe_rooms_in8(reg):
                    self.assertIn(f"- **Safe room {k}:** {r.what}, {r.km} km {mg._compass8(r.bearing)} "
                                  f"of the starting structure.", md, where)
            self.assertEqual(md.count("- **Safe rooms:** "), 3, f"{size} seed {seed}")
            self.assertEqual(md.count("- **Safe room "), 3 * self.COUNT[size], f"{size} seed {seed}")

    def test_they_are_numbered_on_each_map(self):
        for (size, seed), res in self.floors.items():
            fl, where = res.floor, f"{size} seed {seed}"
            for (base, reg), (suffix, svg) in zip(self._regions(fl), res.svgs):
                # One square each, and one for the key.
                self.assertEqual(svg.count(self.SQUARE), self.COUNT[size] + 1, f"{where} {suffix}")
                self.assertIn(">safe room<", svg, f"{where} {suffix}")
                hits = [h for h in mg.map_hits(fl, suffix) if "safe_rooms" in h.path]
                self.assertEqual([h.path for h in hits],
                                 [base + ("safe_rooms", k) for k in range(self.COUNT[size])], f"{where} {suffix}")
                # A square is in the slice of the zone it is said to be in.
                zones = [h for h in mg.map_hits(fl, suffix) if len(h.path) > 1 and h.path[-2] == "zones"]
                for h, (k, r, z) in zip(hits, mg.safe_rooms_in8(reg)):
                    x, y = h.box[0] + h.box[2] / 2, h.box[1] + h.box[3] / 2
                    under = next((zh for zh in zones if zh.contains(x, y)), None)
                    if under is None:       # the first can be right by the start, inside every slice
                        self.assertEqual(k, 1, f"{where} {suffix}")
                    else:
                        self.assertIs(reg.zones[under.path[-1]], z, f"{where} {suffix}")
            self.assertEqual(mg.part_map(fl, ("phase2", "region", "safe_rooms", 0)), "_phase2")
            self.assertEqual(mg.part_map(fl, ("no_key", "region", "safe_rooms", 0)), "_phase3")

    def test_nothing_else_on_the_floor_moved(self):
        """They are dealt on a stream of their own: a floor with its safe rooms
        taken away is what it was before it had any, but for their lines."""
        res = mg.generate(8, "medium", 42)
        bare = mg.render_floor_data(json.loads(json.dumps(mg.floor_file_data(res))))
        for _, reg in self._regions(bare.floor):
            reg.safe_rooms = []
        without = mg.redraw_floor(bare).markdown
        self.assertIn("- **Safe rooms:** none.", without)

        def rest(md):
            lines = [ln for ln in md.split("\n") if not ln.startswith("- **Safe room")]
            return [re.sub(r" — $", "", re.sub(r"SAFE ROOM( x\d)?(; )?", "", ln)).rstrip("; ") if ln.startswith("#### ") else ln for ln in lines]
        self.assertEqual(rest(res.markdown), rest(without))
        self.assertNotEqual(res.markdown, without)

    def test_a_region_keeps_its_safe_rooms_however_it_is_reached(self):
        a = mg.generate(8, "large", 9, images=False).floor
        b = mg.generate(8, "large", 9, phase2="2", images=False).floor
        b2 = mg.generate(8, "large", 9, phase2="2", crew=100, images=False).floor
        self.assertEqual(mg._to_data(a.safe_rooms), mg._to_data(b.safe_rooms))
        self.assertNotEqual(mg._to_data(a.phase2.region.safe_rooms), mg._to_data(b.phase2.region.safe_rooms))
        self.assertEqual(mg._to_data(b.phase2.region.safe_rooms), mg._to_data(b2.phase2.region.safe_rooms))
        # A region dealt again on a changed pick has its own.
        res = mg.generate(8, "large", 9)
        mg.edit_set(res.floor, ["phase2", "choice"], "2")
        mg.redraw_floor(res)
        self.assertEqual(mg._to_data(res.floor.phase2.region.safe_rooms),
                         mg._to_data(b.phase2.region.safe_rooms))

    def test_an_older_floor_file_gets_them(self):
        res = mg.generate(8, "medium", 4242)
        data = json.loads(json.dumps(mg.floor_file_data(res)))
        for part in (data["data"], data["data"]["phase2"]["region"], data["data"]["no_key"]["region"]):
            del part["safe_rooms"]
        back = mg.render_floor_data(data)
        self.assertEqual((back.markdown, back.svgs), (res.markdown, res.svgs))

    def test_a_safe_room_moved_in_the_panel_moves_zone(self):
        res = mg.generate(8, "small", 5)
        fl = res.floor
        fields = {f.key: f for f in mg.edit_fields(fl.safe_rooms[1])}
        self.assertEqual(set(fields), {"what", "bearing", "km"})
        self.assertFalse(any(f.locked for f in fields.values()))
        mg.edit_set(fl, ["safe_rooms", 1, "what"], "a karaoke bar")
        mg.edit_set(fl, ["safe_rooms", 1, "bearing"], 100)
        mg.edit_set(fl, ["safe_rooms", 1, "km"], 90)
        md = mg.redraw_floor(res).markdown
        self.assertIn("2 in R3W2 (90 km E)", md)
        head = next(ln for ln in md.split("\n") if ln.startswith("#### R3W2 ("))
        self.assertIn("SAFE ROOM", head)
        self.assertIn("- **Safe room 2:** a karaoke bar, 90 km E of the starting structure.", md)


class CrewLevelTest(unittest.TestCase):
    """A floor is written for the books' crawlers, and a DM's crew may be ahead
    of them or behind. Given the crew's highest level as it arrives, every
    level on the floor moves by its difference from the level the floor is
    written for, written out here; nothing else about the floor changes. Carl
    and Donut reach Floor 8 at about Level 70. Floor 10 is a race, with no mob
    levels to move."""

    BASE = {1: 1, 2: 10, 3: 13, 4: 27, 5: 41, 6: 47, 7: 63, 8: 70, 9: 81, 11: 100}

    @staticmethod
    def _beasts(res):
        with mg.crew_levels(res.number, res.floor.crew_level):
            return mg.floor_bestiary(res.floor)

    @staticmethod
    def _line(res):
        return [ln for ln in res.markdown.split("\n") if ln.startswith("- **Crew level:**")]

    @staticmethod
    def _shape(res):
        """The write-up down to its Bestiary, every number struck out."""
        text = "\n".join(ln for ln in res.markdown.split("\n")
                         if not ln.startswith("- **Crew level:**"))
        return re.sub(r"[\d,.]+", "#", text.split("## Bestiary")[0])

    def test_every_floor_says_what_it_is_written_for(self):
        for n in mg.FLOORS:
            self.assertEqual(mg.crew_base(n), self.BASE.get(n), f"floor {n}")
            self.assertEqual("crew" in mg.FLOOR_OPTIONS[n], n in self.BASE, f"floor {n}")

    def test_every_level_moves_by_the_difference(self):
        for n, base in self.BASE.items():
            for by in (12, -5):
                if base + by < 1:
                    continue
                where = f"floor {n}, {by:+d}"
                plain = mg.generate(n, "small", 7)
                moved = mg.generate(n, "small", 7, crew=base + by)
                self.assertEqual(plain.floor.crew_level, None, where)
                self.assertEqual(moved.floor.crew_level, base + by, where)
                self.assertEqual(self._line(plain), [], where)
                line, = self._line(moved)
                self.assertIn(f"arrives at Level {base + by}. The floor is written for Level "
                              f"{base}", line, where)
                was, now = self._beasts(plain), self._beasts(moved)
                self.assertTrue(was, where)
                self.assertEqual([(b.name, b.where, b.tier, b.kind) for b in was],
                                 [(b.name, b.where, b.tier, b.kind) for b in now], where)
                # Floor 2's lowest mobs are Level 2: one level down is all it has.
                shift = -1 if (n, by) == (2, -5) else by
                if shift == by:
                    self.assertIn(f"every level on it is {abs(by)} {'higher' if by > 0 else 'lower'}.",
                                  line, where)
                for a, b in zip(was, now):
                    # What a dead mob leaves behind on Floor 4 is newly hatched,
                    # whoever is on the train.
                    want = 0 if n == 4 and a.band[0] <= 2 else shift
                    self.assertEqual((b.level - a.level, b.band[0] - a.band[0], b.band[1] - a.band[1]),
                                     (want, want, want), f"{where}: {a.name}")
                # The same floor: its text but for the numbers, and its maps.
                self.assertEqual(self._shape(plain), self._shape(moved), where)
                self.assertEqual([s for s, _ in plain.svgs], [s for s, _ in moved.svgs], where)

    def test_a_crew_at_the_floors_own_level_changes_nothing(self):
        for n, base in self.BASE.items():
            plain, same = mg.generate(n, "small", 5), mg.generate(n, "small", 5, crew=base)
            line, = self._line(same)
            self.assertIn("its levels are as written", line, f"floor {n}")
            self.assertEqual(same.markdown.replace(line + "\n", ""), plain.markdown, f"floor {n}")
            self.assertEqual(same.svgs, plain.svgs, f"floor {n}")

    def test_floor_8_for_a_crew_at_100(self):
        plain = mg.generate(8, "medium", 42, images=False).floor
        res = mg.generate(8, "medium", 42, crew=100, images=False)
        fl, md = res.floor, res.markdown

        def levels(f):
            regions = [f.zones, f.phase2.region.zones, f.no_key.region.zones]
            return ([z.level_range for zs in regions for z in zs],
                    [x for zs in regions for z in zs for x in (z.legendary_level, z.unique_level) if x],
                    [d.level for d in f.deckmasters], f.keymaster_level,
                    [b.levels for b in f.race_home.at_your_door],
                    [h.levels for h in f.no_key.holders], [b.levels for b in f.no_key.with_you])
        was, now = levels(plain), levels(fl)
        self.assertEqual(now, mg._moved(was, 30))
        self.assertEqual((was[2], was[3]), ([40, 45, 50, 55, 60, 65, 70, 75, 80][:len(was[2])], 85))
        self.assertTrue(all(was[i] for i in (0, 1, 2, 4, 5)))
        for said in ("every level on it is 30 higher.", "Ring 1 mobs L70–80, ring 2 L80–92, ring 3 L92–105.",
                     "Ten numbered deckmasters seed it, Level 70 to 110.", "| KM | 115 |",
                     "one on the leaderboard (level 111, "):
            self.assertIn(said, md)
        lo, hi = mg.shopkeeper_levels(8)
        self.assertIn(f"**Shopkeepers** here are level {lo + 30}–{hi + 30}.", md)

    def test_levels_stop_at_1(self):
        # Floor 3 is written for Level 13 and its lowest mobs are Level 8.
        res = mg.generate(3, "small", 7, crew=2)
        line, = self._line(res)
        self.assertIn("every level on it is 7 lower. That's as far down as it goes: its lowest "
                      "mobs are Level 1.", line)
        self.assertEqual(min(b.band[0] for b in self._beasts(res)), 1)
        self.assertIn("- **Wilderness mob levels:** 1–13 ", res.markdown)
        # Floor 1's are Level 1 as written.
        res = mg.generate(1, "small", 7, crew=1)
        self.assertEqual(res.markdown.replace(self._line(res)[0] + "\n", ""),
                         mg.generate(1, "small", 7).markdown)

    def test_the_floors_own_settings_are_put_back(self):
        def settings():
            return mg._to_data([mg.FLOOR_CFG, mg.FLOOR3_CFG, mg.FLOOR4_CFG, mg.FLOOR6_CFG, mg.FLOOR7_CFG,
                                mg.FLOOR8_CFG, mg.WITHDRAWAL, mg.GHOUL_STATIONS, mg.SUPPLIERS4])
        before = settings()
        for n in (3, 4, 7, 8):
            mg.generate(n, "small", 3, crew=self.BASE[n] + 25, images=False)
            self.assertEqual(settings(), before, f"floor {n}")
        with self.assertRaises(mg.MapgenError):     # a build that fails part-way
            mg.generate(8, "small", 3, crew=100, place="Atlantis")
        self.assertEqual(settings(), before)
        self.assertEqual(mg._CREW, {"floor": None, "shift": 0, "depth": 0})
        # And the next floor built is its own self.
        self.assertEqual(mg.generate(8, "small", 3).markdown, mg.generate(8, "small", 3).markdown)

    def test_a_floor_file_and_a_redraw_keep_the_crews_level(self):
        for n in (1, 4, 6, 7, 8, 11):
            res = mg.generate(n, "small", 9, crew=self.BASE[n] + 17)
            again = mg.render_floor_data(json.loads(json.dumps(mg.floor_file_data(res))))
            self.assertEqual(again.floor.crew_level, self.BASE[n] + 17, f"floor {n}")
            self.assertEqual((again.markdown, again.svgs), (res.markdown, res.svgs), f"floor {n}")
            drawn = mg.redraw_floor(res)
            self.assertEqual((drawn.markdown, drawn.svgs), (res.markdown, res.svgs), f"floor {n}")
        # A region dealt again on a changed pick is dealt at the crew's level.
        res = mg.generate(8, "medium", 42, crew=100)
        res.floor.phase2.choice = "2"
        want = mg.generate(8, "medium", 42, crew=100, phase2="2")
        self.assertEqual(mg.redraw_floor(res).markdown, want.markdown)
        # The level a floor was built for is shown in the edit panel, not changed there.
        names = {f.key: f for f in mg.edit_fields(res.floor)}
        self.assertTrue(names["crew_level"].locked)

    def test_what_is_refused(self):
        for kw, said in (({"floor": 10, "crew": 90}, "floor 10 has no mob levels"),
                         ({"floor": 8, "crew": 0}, "crew level must be from 1 to 999"),
                         ({"floor": 8, "crew": 1000}, "crew level must be from 1 to 999")):
            with self.assertRaises(mg.MapgenError) as e:
                mg.generate(size="small", seed=1, **kw)
            self.assertIn(said, str(e.exception))


class SettlementAreaTest(unittest.TestCase):
    """On Floors 3 and 6 a settlement takes up part of its cell, and the rest is
    wilderness: a mob of its own, levelled by its distance from the hub as a
    region is, and no boss -- though one may wander in. A roaming boss wanders
    every cell within its range, one cell up to a cap set by the map's size."""

    CAP = {3: 1, 4: 2, 5: 3}            # a small, medium and large map's grid

    @classmethod
    def setUpClass(cls):
        cls.floors = {(f, s): mg.generate(f, s, 4242, images=False)
                      for f in (3, 6) for s in ("small", "medium", "large")}

    def _cells(self, cls_):
        for (floor, size), res in self.floors.items():
            for i, c in enumerate(res.floor.cells):
                if isinstance(c, cls_):
                    yield f"floor {floor} {size} {c.label}", res, i, c

    def test_the_land_around_a_settlement(self):
        for (floor, size), res in self.floors.items():
            fl = res.floor
            names = [c.mob.name for c in fl.cells] + [c.second_mob.name for c in fl.cells
                                                      if getattr(c, "second_mob", None)]
            self.assertEqual(len(set(names)), len(names), f"floor {floor} {size}: a mob twice")
            hub = fl.grid // 2
            far = max(abs(c.row - hub) + abs(c.col - hub) for c in fl.cells)
            band = (mg.FLOOR6_CFG if floor == 6 else mg.FLOOR3_CFG)["mob_band"]
            bank = mg.JUNGLE_OUTSKIRTS if floor == 6 else mg.SETTLEMENT_OUTSKIRTS
            towns = [c for c in fl.cells if isinstance(c, mg.Settlement)]
            self.assertEqual(len({c.outskirts for c in towns}), len(towns), f"floor {floor} {size}")
            for c in towns:
                where = f"floor {floor} {size} {c.label}"
                self.assertIn(c.outskirts, bank, where)
                self.assertIsInstance(c.mob, mg.Mob, where)
                self.assertFalse(hasattr(c, "boss"), f"{where}: no boss lives here")
                # Distance scaling: the same levels a region this far out would have.
                self.assertEqual(c.level_range, mg.grid_level_range(None, band, "distance", c.distance, far),
                                 where)

    def test_roaming_range_by_map_size(self):
        for where, res, i, c in self._cells(mg.Region):
            if c.boss:
                self.assertIn(c.roam_range, range(1, self.CAP[res.floor.grid] + 1), where)
            else:
                self.assertIsNone(c.roam_range, where)
        for grid, cap in self.CAP.items():
            self.assertEqual(mg.roam_cap(grid), cap)
        # Not always the same reach: a large map's bosses go one, two or three.
        seen = {c.roam_range for seed in range(1, 11)
                for c in mg.generate(3, "large", seed, images=False).floor.cells
                if getattr(c, "boss", None)}
        self.assertEqual(seen, {1, 2, 3})

    def test_who_wanders_where(self):
        for where, res, i, c in self._cells(mg.Region):
            if not c.boss:
                continue
            fl, reach = res.floor, c.roam_range
            cells = [x for x in fl.cells if x is not c
                     and abs(x.row - c.row) + abs(x.col - c.col) <= reach]
            self.assertEqual([x.label for x in mg.roam_cells(fl, c)], [x.label for x in cells], where)
            names = [x.label if isinstance(x, mg.Region) else f"{x.label} (around {x.name})" for x in cells]
            self.assertIn(f"  - Roams up to {reach} cell{'' if reach == 1 else 's'} from here: "
                          f"{', '.join(names)}.", res.markdown, where)
        for where, res, i, c in self._cells(mg.Settlement):
            w = mg.wanderers(res.floor, c)
            came = [r.label for r in res.floor.cells if isinstance(r, mg.Region) and r.boss
                    and abs(r.row - c.row) + abs(r.col - c.col) <= r.roam_range]
            self.assertEqual([r.label for _, r in w], came, where)
            if w:
                self.assertIn("- **Bosses that may wander in:** " + "; ".join(
                    f"{r.boss.name} ({r.boss.tier} boss, Level {r.boss.level}) from {r.label}"
                    for _, r in w) + ".", res.markdown, where)

    def test_the_write_up_and_the_bestiary_give_the_mob(self):
        for where, res, i, c in self._cells(mg.Settlement):
            lo, hi = c.level_range
            md = res.markdown
            head = md.index("## Zockau") if c.hostile else md.index(f"### {c.label}. {c.name} (")
            for line in (f"- **Around it:** {c.outskirts}.", f"- **Mob:** {c.mob.name}, Level {lo}–{hi}",
                         f"  - *{c.mob.description}*"):
                self.assertLess(head, md.index(line), where)
            self.assertIn(f"| {c.mob.name} | around settlement {c.label} |", md, where)

    def test_the_town_takes_part_of_its_cell(self):
        for (floor, size), res in self.floors.items():
            svg = dict(mg.floor_svgs(res.floor))[""]
            towns = [c for c in res.floor.cells if isinstance(c, mg.Settlement)]
            boxes = re.findall(rf'<rect x="[\d.]+" y="[\d.]+" width="{mg.CELL - 12}" height="{mg.TOWN_H}"', svg)
            self.assertEqual(len(boxes), len(towns), f"floor {floor} {size}")
            self.assertLess(mg.TOWN_H, mg.CELL * 2 // 3)

    def test_they_change_nothing_else_on_the_floor(self):
        for floor in (3, 6):
            with mock.patch.object(mg, "add_outskirts", lambda fl: None), \
                 mock.patch.object(mg, "add_roaming", lambda fl: None):
                without = mg.generate(floor, "large", 4242, images=False).floor
            data, theirs = mg._to_data(self.floors[(floor, "large")].floor), mg._to_data(without)
            for d in (data, theirs):
                for c in d["cells"]:
                    for k in ("outskirts", "mob", "level_range", "roam_range"):
                        if c["__type__"] == "Settlement" or k == "roam_range":
                            c.pop(k, None)
            self.assertEqual(data, theirs, f"floor {floor}")

    def test_an_older_floor_file_gets_the_same(self):
        for floor in (3, 6):
            res = self.floors[(floor, "medium")]
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, f"f{floor}" + mg.FLOOR_FILE_SUFFIX)
                mg.save_floor_file(res, path)
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
                for c in data["data"]["cells"]:
                    if c["__type__"] == "Settlement":
                        del c["outskirts"], c["mob"], c["level_range"]
                    else:                  # as a boss roamed before ranges: to one neighbor
                        c.pop("roam_range")
                        if c.get("boss"):
                            c["roams_to"] = "A"
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(data, f)
                back = mg.open_floor_file(path)
            self.assertEqual(back.markdown, res.markdown, f"floor {floor}")
            self.assertFalse([c for c in back.floor.cells if "roams_to" in vars(c)])

    def test_an_edited_range_moves_the_boss(self):
        res = mg.generate(3, "large", 4242)
        k, reg = next((k, c) for k, c in enumerate(res.floor.cells) if getattr(c, "boss", None))
        mg.edit_set(res.floor, ["cells", k, "roam_range"], 0)
        again = mg.redraw_floor(res)
        part = again.markdown[again.markdown.index(f"### {reg.label}. {reg.name}"):]
        self.assertIn("  - Stays in this region.", part[:part.index("\n### ")])
        self.assertFalse([s for s in res.floor.cells if isinstance(s, mg.Settlement)
                          and any(r is reg for _, r in mg.wanderers(res.floor, s))])
        mg.edit_set(res.floor, ["cells", k, "roam_range"], 9)
        self.assertEqual(len(mg.roam_cells(res.floor, reg)), len(res.floor.cells) - 1)
        self.assertIn("L%d, roams 9 cells" % reg.boss.level, dict(mg.redraw_floor(res).svgs)[""])


class Floor6TownTest(unittest.TestCase):
    """Floor 6's towns, written out here: Zockau, the hunters' city, sits in the
    middle of the top row, and an XL town always sits in the middle of the
    southern edge. Outside Zockau there is always at least one Desperado Club
    entrance and one Club Vanquisher entrance."""

    BOSSES = {"small": {"neighborhood": 1}, "medium": {"neighborhood": 3, "borough": 1},
              "large": {"neighborhood": 6, "borough": 2, "city": 1}}

    @classmethod
    def setUpClass(cls):
        cls.floors = [(size, seed, mg.generate(6, size, seed, images=False))
                      for size in ("small", "medium", "large") for seed in range(1, 31)]

    def test_zockau_north_and_an_xl_town_south(self):
        for size, seed, res in self.floors:
            fl, where = res.floor, f"{size} seed {seed}"
            n = fl.grid
            at = {(c.row, c.col): c for c in fl.cells}
            zockau, south = at[(0, n // 2)], at[(n - 1, n // 2)]
            self.assertEqual((zockau.name, zockau.hostile), ("Zockau", True), where)
            self.assertIsInstance(south, mg.Settlement, where)
            self.assertEqual((south.size, south.hostile, south.guard_level), ("xl", False, 95), where)
            self.assertIn(south.race, mg.JUNGLE_RACES, where)
            self.assertEqual(len(south.quests), 9, where)
            self.assertTrue(south.mayor and south.mob, where)

    def test_both_clubs_outside_zockau(self):
        for size, seed, res in self.floors:
            towns = [c for c in res.floor.cells if isinstance(c, mg.Settlement) and not c.hostile]
            where = f"{size} seed {seed}"
            self.assertTrue([t for t in towns if t.club], f"{where}: a Desperado Club entrance")
            self.assertTrue([t for t in towns if t.club_vanquisher], f"{where}: a Club Vanquisher entrance")
            md, svg = res.markdown, dict(mg.floor_svgs(res.floor))[""]
            towns_md = md[md.index("## Settlements"):md.index("## Jungle Regions")]
            self.assertIn("; Desperado Club entrance", towns_md, where)
            self.assertIn("; Club Vanquisher entrance", towns_md, where)
            for t in towns:
                clubs = [n for n, on in (("Desperado", t.club), ("Vanquisher", t.club_vanquisher)) if on]
                if clubs:
                    self.assertIn("Clubs: " + ", ".join(clubs), svg, where)

    def test_placing_towns_loses_nothing(self):
        for size, seed, res in self.floors:
            fl, where = res.floor, f"{size} seed {seed}"
            tiers = collections.Counter(c.boss.tier for c in fl.cells if getattr(c, "boss", None))
            self.assertEqual(dict(tiers), self.BOSSES[size], f"{where}: a boss went missing")
            towns = [c.name for c in fl.cells if isinstance(c, mg.Settlement) and not c.hostile]
            self.assertIn(fl.elite.settlement, towns, f"{where}: the Elite's town is on the floor")

    def test_no_quest_unlocks_a_stairwell(self):
        """Floor 6's stairwells are Zockau's park, the valley's hidden ones and
        the ones near its big bosses. None is locked behind a quest, so a quest
        written for Floor 3's grid unlocks nothing here."""
        for size, seed, res in self.floors:
            for c in res.floor.cells:
                if isinstance(c, mg.Settlement):
                    self.assertFalse([q for q in c.quests if q.unlocks], f"{size} seed {seed}")
            self.assertNotIn("unlocks stairwell", res.markdown, f"{size} seed {seed}")
        # Floor 3's still do.
        md = mg.generate(3, "large", 4242, images=False).markdown
        self.assertIn("unlocks stairwell", md)


class Floor7Test(unittest.TestCase):
    """The Great Race, with its rules written out here. A small floor is 3
    choices, 5 times, 6 days; a medium 5, 7, 9; a large 7, 9, 12. Tubes are
    measured by distance, walked at 5 km/h (3 mph). Threat 0 is an empty tube
    that runs about half the floor, 1 a puzzle gate, 2 ordinary mobs on a hike,
    3 a corridor of elites, 4 mobs and a lot of traps, 5 to 9 a boss from
    neighborhood up to the floor's own, whose corridor reopens a while after
    the boss or the party is dead. Bosses climb row by row: the chute and the
    first rows neighborhood or borough, the middle borough to county, the last
    city to the floor's own; a row repeats a tier only once it has used every
    one it can. Mobs climb too: Level 45 to 55 out of the chute, 66 to 78 out
    of the last row, elites 8 higher. Tubes are one way and their labels plain;
    the lower the threat, the fewer parties a tube takes. Every tube stays shut
    behind a party, an hour for a zero tube up to 12 for the floor's own boss,
    and from the middle or the back of the pack a fight or a boss corridor is
    sometimes shut on arrival. The janitor mob is a swarm: it comes down the
    chute at hour 12 and goes down every tube at once at half the pace, each
    tube's mouth holding it for the hours the tube stays shut, so its front is
    at a hub by the shortest way in. It starts at Level 40 and grows 12 levels
    a day, 2 for a boss left dead and 5 for a crawler eaten; a quarter of its
    health breaks it off a party for 3 hours, and nothing kills it. Mobs and bosses are Floors
    1 and 2's."""

    SIZES = {"small": (3, 5, 6), "medium": (5, 7, 9), "large": (7, 9, 12)}
    USES = {0: 1, 1: 2, 2: 3, 3: 4, 4: 5}
    TIERS = {5: "neighborhood", 6: "borough", 7: "city", 8: "county", 9: "floor"}
    # The boss corridors a row may hold, by its stage of the course: the chute
    # and row 1 always the first, then the course in thirds.
    STAGES = ([5, 6], [6, 7, 8], [7, 8, 9])
    HOLD = {0: 1, 1: 1, 2: 2, 3: 3, 4: 4, 5: 5, 6: 6, 7: 8, 8: 10, 9: 12}
    CLIMB = ((45, 55), (66, 78))
    SHUT = {"front": 0.0, "middle": 0.2, "back": 0.4}

    def test_mobs_climb_row_by_row(self):
        """A tube's mobs are in its row's band, which runs from under the party
        (65 to 73) out of the chute to over it out of the last row."""
        self.assertEqual(mg.FLOOR7_CFG["mob_climb"], self.CLIMB)
        bonus = mg.FLOOR7_CFG["elite_bonus"]
        for (size, seed), res in self.floors.items():
            fl, md, where = res.floor, res.markdown, f"{size} seed {seed}"
            self.assertEqual(mg.row_band(0, fl.times), self.CLIMB[0], where)
            self.assertEqual(mg.row_band(fl.times - 1, fl.times), self.CLIMB[1], where)
            bands = [mg.row_band(leg, fl.times) for leg in range(fl.times)]
            self.assertEqual(bands, sorted(bands), where)
            self.assertEqual(len(set(bands)), len(bands), f"{where}: every row a step up")
            for h in fl.hubs:
                lo, hi = bands[h.leg]
                for t in h.tubes:
                    if t.mob:
                        up = bonus if t.threat == 3 else 0
                        a, b = t.level_range
                        self.assertTrue(lo + up <= a < b <= hi + up, f"{where} {h.label}: {a}-{b}")
                if h.leg:
                    self.assertIn(f"Mobs in this row's tubes: Level {lo}–{hi}, and its elites "
                                  f"{lo + bonus}–{hi + bonus}.", md, where)
            self.assertIn("Mobs climb with the course too: Level 45–55 in the tubes out of the "
                          "chute, 66–78 in the ones out of the last row, and an elite "
                          "corridor's run 8 higher.", md, where)
        ordinary, leader = mg.MOB_BUILDS["party_levels"]["7"]
        self.assertLess(self.CLIMB[0][1], ordinary)
        self.assertGreater(self.CLIMB[1][1], leader)

    def test_every_tube_shuts_behind_a_party(self):
        """The higher the threat, the longer."""
        self.assertEqual(mg.FLOOR7_CFG["hold"], self.HOLD)
        self.assertEqual(list(self.HOLD.values()), sorted(self.HOLD.values()))
        for (size, seed), res in self.floors.items():
            md = res.markdown
            for h in res.floor.hubs:
                part = self._section(md, h)
                for t in h.tubes:
                    where = f"{size} seed {seed} {h.label} Lv {t.threat}"
                    self.assertEqual(mg.tube_hold(t), self.HOLD[t.threat], where)
                    said = (f"it stays shut {self.HOLD[t.threat]} h after the boss or the party is "
                            f"dead, then the boss respawns and it opens" if t.boss else
                            f"{t.uses} use{'' if t.uses == 1 else 's'}, shut {self.HOLD[t.threat]} h "
                            f"behind each")
                    self.assertIn(f"{said}; janitors in at hour ", part, where)
            for level, hold in self.HOLD.items():
                if level < 5:
                    self.assertTrue(re.search(rf"^[|] {level} [|] .+ [|] {hold} h [|] [0-9] [|]$", md, re.M), level)
            self.assertIn("| 5, 6, 8, 10, 12 h by tier, from the end of the fight |", md)

    def test_the_janitors_clock(self):
        """Down the chute at hour 12, then every tube at once: into a tube when
        its mouth has held them its shut hours, out after twice its hours at
        pace, and at a hub by the first tube to get them there."""
        for (size, seed), res in self.floors.items():
            fl, md, where = res.floor, res.markdown, f"{size} seed {seed}"
            clock = mg.swarm_clock(fl)
            self.assertEqual(clock["Start"], 12, where)
            best = {}
            for h in fl.hubs:
                part = self._section(md, h)
                for t in h.tubes:
                    went_in = clock[h.label] + self.HOLD[t.threat]
                    came_out = went_in + 2 * mg.tube_hours(t)
                    self.assertEqual(mg.tube_swarm(fl, h, t), (went_in, came_out), where)
                    self.assertIn(f"; janitors in at hour {went_in}, out at hour {came_out}.", part, where)
                    best[t.to] = min(best.get(t.to, came_out), came_out)
                if h.leg:
                    late = ", after the floor has ended" if clock[h.label] >= fl.days * 24 else ""
                    self.assertIn(f"- **Janitors:** their front is here at hour {clock[h.label]} "
                                  f"(day {clock[h.label] // 24 + 1}{late}).", part, where)
                else:
                    self.assertIn("- **Janitors:** down the chute at hour 12.", part, where)
            for label, hour in best.items():
                self.assertEqual(clock[label], hour, f"{where} {label}")
            rows = self._rows(fl)
            first = [min(clock[h.label] for h in row) for row in rows] + [clock["Exit"]]
            self.assertEqual(first, sorted(set(first)), f"{where}: row by row")
            self.assertLess(clock["Exit"], fl.days * 24, f"{where}: there before the floor ends")
            svg = dict(mg.floor_svgs(fl))[""]
            for label, hour in clock.items():
                self.assertIn(f">janitors: hour {hour}<", svg, f"{where} {label}")
            self.assertEqual(svg.count(">janitors: hour "), len(clock), where)

    def test_a_corridor_can_be_shut_on_arrival(self):
        """From the front of the pack nothing is; from the middle or the back a
        fight or a boss corridor sometimes has a party in it, and opens in no
        more hours than it stays shut. A slow tube never is."""
        self.assertEqual(mg.FLOOR7_CFG["shut_chance"], self.SHUT)
        share = {}
        for position, odds in self.SHUT.items():
            shut = fights = 0
            for seed in range(1, 31):
                res = mg.generate(7, "medium", seed, images=False)
                fl = res.floor
                fl.position = position
                waits = {}
                for h in fl.hubs:
                    for k, t in enumerate(h.tubes):
                        wait = mg.tube_shut(fl, h, t)
                        waits[h.label, k] = wait
                        self.assertTrue(0 <= wait <= self.HOLD[t.threat], f"{position} seed {seed}")
                        if t.threat < 3:
                            self.assertEqual(wait, 0, f"{position} seed {seed}: a slow tube shut")
                        else:
                            fights += 1
                            shut += wait > 0
                        self.assertFalse(wait and mg.tube_closed(fl, h, t))
                if seed < 4:
                    again = mg.redraw_floor(res)
                    count = sum(1 for w in waits.values() if w)
                    self.assertEqual(again.markdown.count("**Shut when you arrive: a party went in "
                                                          "ahead of you, and it opens in "), count)
                    self.assertEqual(len(re.findall(r"  shut \d+h  ", dict(again.svgs)[""])), count)
                    for h in fl.hubs:
                        for k, t in enumerate(h.tubes):
                            if waits[h.label, k]:
                                self.assertIn(f"it opens in {waits[h.label, k]} h.**",
                                              self._section(again.markdown, h))
                    self.assertEqual("Now and then a fight or a boss corridor is shut" in again.markdown,
                                     odds > 0, position)
            share[position] = shut / fights
            self.assertAlmostEqual(share[position], odds, delta=0.05, msg=position)
        self.assertEqual(share["front"], 0)

    def test_a_zero_tubes_far_end_is_usually_the_janitors_first(self):
        """Walk a zero tube and the hub it comes out in has mostly been theirs
        for a long time; but not always, where no faster tube leads there."""
        theirs = clear = 0
        for res in self.floors.values():
            fl = res.floor
            clock = mg.swarm_clock(fl)
            for t in fl.hubs[0].tubes:
                if t.threat == 0:
                    theirs += clock[t.to] < mg.tube_hours(t)
                    clear += clock[t.to] >= mg.tube_hours(t)
        self.assertTrue(theirs and clear, (theirs, clear))

    def test_the_janitor_mob(self):
        """One a floor, from the bank: a swarm, Level 40 and growing 12 a day, in
        the summary, in its own section before the course with its health by
        day, in the Bestiary as a mob, and on the map."""
        cfg = mg.FLOOR7_CFG["pursuer"]
        self.assertEqual(cfg, {"level": 40, "per_day": 12, "head_start": 12, "pace": 0.5,
                               "signs_at": 4, "break": 0.25, "rally": 3, "fed_boss": 2,
                               "fed_crawler": 5, "points": 9})
        names = [p["name"] for p in mg.PURSUERS]
        self.assertEqual(len(set(names)), len(names))
        self.assertGreaterEqual(len(names), 8)
        for p in mg.PURSUERS:
            self.assertEqual(set(p), {"name", "form", "tell", "caught", "shake"}, p["name"])
            self.assertTrue(all(v.strip() for v in p.values()), p["name"])
            self.assertFalse(p["form"].endswith("."), p["name"])
            for key in ("tell", "caught", "shake"):
                self.assertTrue(p[key].endswith("."), f"{p['name']}: {key}")
        for (size, seed), res in self.floors.items():
            fl, md, where = res.floor, res.markdown, f"{size} seed {seed}"
            p = fl.pursuer
            bank = next(x for x in mg.PURSUERS if x["name"] == p.name)
            self.assertEqual((p.form, p.tell, p.caught, p.shake),
                             (bank["form"], bank["tell"], bank["caught"], bank["shake"]), where)
            self.assertEqual((p.level, p.head_start), (40, 12), where)
            clock = mg.swarm_clock(fl)
            self.assertIn(f"- **Janitor mob:** {p.name} (Level 40, and growing): a swarm that comes "
                          f"down the chute at hour 12 and fills every tube. Its front is at the exit "
                          f"portals by hour {clock['Exit']}. See [The Janitors](#the-janitors).", md, where)
            self.assertLess(md.index("## The Janitors"), md.index("## The Course"), where)
            part = md[md.index("## The Janitors"):md.index("## The Course")]
            for line in (f"- **What it is:** {p.name}: {p.form}. A janitor mob, Level 40 when it "
                         f"starts; one mob with one health bar, however many tubes it's in. Nothing "
                         f"kills it.",
                         "- **Its clock:** it comes down the chute at hour 12 and goes down every "
                         "tube at once,",
                         "It moves at half the pace (2.5 km/h) and never stops.",
                         "- **Behind the front:** everything the front has passed is the swarm.",
                         f"and at the exit portals by hour {clock['Exit']},",
                         f"- **Signs:** {p.tell} The party notices when the front is 4 hours off or "
                         f"less.",
                         f"- **In it:** {p.caught}",
                         "- **Breaking out:** take a quarter of its health off it and it falls back "
                         "from round you for 3 hours, then closes in again.",
                         "- **Safe rooms:** it can't come into a safe room, a club or a guild hall,",
                         "- **It feeds:** it grows 12 levels a day on what the race leaves behind.",
                         "2 levels for every boss left dead in its corridor, and 5 for every crawler "
                         "it eats.",
                         f"- **Shaking it:** {p.shake}",
                         "it doesn't follow through the exit portals, and that's the only end it has."):
                self.assertIn(line, part, where)
            days = mg.pursuer_days(fl)
            self.assertEqual([(d, lv) for d, lv, _ in days],
                             [(d, 40 + 12 * (d - 1)) for d in range(1, fl.days + 1)], where)
            healths = [hp for _, _, hp in days]
            self.assertEqual(healths, sorted(set(healths)), f"{where}: harder to break every day")
            for d, lv, hp in days:
                self.assertIn(f"| {d} | {lv} | {hp:,} |", part, where)
                self.assertEqual(hp, round(mg.pursuer_health(p, lv) / 4), where)
            beast = next(b for b in mg.floor_bestiary(fl) if b.name == p.name)
            self.assertEqual((beast.level, beast.tier, beast.where, beast.poor),
                             (40, "mob", "every tube, behind the race", ""), where)
            self.assertEqual(beast.hp, mg.pursuer_health(p, 40), where)
            self.assertEqual(sum(beast.stats.values()), 5 * mg.MOB_BUILDS["base"] + 9 * 40, where)
            self.assertIn(f"Janitors: {p.name} (Level 40, and growing), a swarm in every tube from "
                          f"hour 12.", dict(mg.floor_svgs(fl))[""])
        seen = {mg.generate(7, "small", seed, images=False).floor.pursuer.name for seed in range(1, 60)}
        self.assertEqual(seen, set(names), "every swarm comes up")

    def test_the_janitor_mob_is_dealt_on_its_own(self):
        """Nothing else on the floor moved, and a floor file from before it gets
        the one a fresh build of its seed would."""
        res = mg.generate(7, "medium", 4242, images=False)
        base = mg.Generator7("medium", 4242, None).build()
        bare = dataclasses.replace(res.floor, pursuer=None, other_crawlers=[])
        self.assertEqual(mg._to_data(bare), mg._to_data(base))
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "f7" + mg.FLOOR_FILE_SUFFIX)
            mg.save_floor_file(res, path)
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            del data["data"]["pursuer"]
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f)
            back = mg.open_floor_file(path)
            self.assertEqual(back.markdown, res.markdown)
            # One a DM has rewritten is kept, and its clock goes by its own start.
            data["data"]["pursuer"] = dict(mg._to_data(res.floor.pursuer), name="The Long Walk",
                                           level=60, head_start=30)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f)
            mine = mg.open_floor_file(path)
        self.assertIn("- **Janitor mob:** The Long Walk (Level 60, and growing): a swarm that comes "
                      "down the chute at hour 30", mine.markdown)
        self.assertEqual(mg.swarm_clock(mine.floor)["Exit"], mg.swarm_clock(res.floor)["Exit"] + 18)
        self.assertIn("| 2 | 72 | ", mine.markdown)

    def _stage(self, leg, times):
        return self.STAGES[0 if leg < 2 else min(2, leg * 3 // times)]

    def _stage_words(self, levels):
        names = [self.TIERS[lv] for lv in levels]
        return f"Lv {levels[0]}\u2013{levels[-1]} ({', '.join(names[:-1])} or {names[-1]})"

    def test_bosses_climb_row_by_row(self):
        """No city boss or above in the chute or row 1, and no neighborhood boss
        past the first third. A row repeats a tier only once it has used every
        one it can hold, and no hub offers the same tier twice."""
        seen = set()
        for (size, seed), res in self.floors.items():
            fl, md, where = res.floor, res.markdown, f"{size} seed {seed}"
            for row in self._rows(fl):
                leg = row[0].leg
                allowed = self._stage(leg, fl.times)
                self.assertEqual(mg.boss_stage(leg, fl.times), allowed, f"{where} row {leg}")
                levels = []
                for h in row:
                    mine = [t.threat for t in h.tubes if t.boss]
                    self.assertEqual(len(mine), len(set(mine)), f"{where} {h.label}: a tier twice")
                    levels += mine
                tiers = {self.TIERS[lv] for lv in levels}
                self.assertTrue(set(levels) <= set(allowed), f"{where} row {leg}: {levels}")
                if leg < 2:
                    self.assertFalse(tiers & {"city", "county", "floor"}, f"{where} row {leg}")
                if allowed != self.STAGES[0]:
                    self.assertNotIn("neighborhood", tiers, f"{where} row {leg}")
                counts = collections.Counter(levels)
                self.assertLessEqual(max(counts.values()) - min(counts[lv] for lv in allowed), 1,
                                     f"{where} row {leg}: a tier came round again too soon: {levels}")
                if leg:
                    self.assertIn(f"### Row {leg}\n\nBoss corridors in this row: "
                                  f"{self._stage_words(allowed)}.", md, where)
                seen |= tiers
            self.assertIn("Boss corridors climb with the course: Lv 5\u20136 (neighborhood or borough) ",
                          md, where)
        self.assertEqual(seen, set(self.TIERS.values()), "every tier comes up")
        self.assertEqual(mg.boss_stages_text(9).split(": ", 1)[1].split(". ")[0],
                         "Lv 5\u20136 (neighborhood or borough) from the chute to row 2; Lv 6\u20138 "
                         "(borough, city or county) in rows 3 to 5; Lv 7\u20139 (city, county or "
                         "floor) in rows 6 to 8")

    @classmethod
    def setUpClass(cls):
        cls.floors = {(size, seed): mg.generate(7, size, seed, images=False)
                      for size in cls.SIZES for seed in (1, 2, 4242)}

    @staticmethod
    def _rows(fl):
        rows = {}
        for h in fl.hubs:
            rows.setdefault(h.leg, []).append(h)
        return [rows[k] for k in sorted(rows)]

    @staticmethod
    def _section(md, h):
        """A hub's part of the write-up."""
        head = md.index(f"#### {h.label}. {h.name}" if h.leg else "### The start")
        end = min(x for x in (md.find("\n### ", head + 1), md.find("\n#### ", head + 1)) if x > 0)
        return md[head:end]

    def test_the_sizes(self):
        for (size, seed), res in self.floors.items():
            fl, where = res.floor, f"{size} seed {seed}"
            choices, times, days = self.SIZES[size]
            self.assertEqual((fl.choices, fl.times, fl.days), (choices, times, days), where)
            rows = self._rows(fl)
            self.assertEqual(len(rows), times, f"{where}: a row of hubs for every choice but the last")
            self.assertEqual([h.label for h in rows[0]], ["Start"], where)
            for k, row in enumerate(rows):
                ahead = {h.label for h in rows[k + 1]} if k + 1 < len(rows) else {"Exit"}
                for h in row:
                    self.assertEqual(len(h.tubes), choices, f"{where} {h.label}")
                    self.assertEqual([t.threat for t in h.tubes], sorted(t.threat for t in h.tubes), where)
                    self.assertTrue({t.to for t in h.tubes} <= ahead, f"{where} {h.label}: a tube goes back")
                    if len(ahead) <= choices:
                        self.assertEqual({t.to for t in h.tubes}, ahead, f"{where} {h.label}: every hub ahead")
                    for t in h.tubes:
                        self.assertEqual(t.label, f"Lv {t.threat} \u2192 {t.to}", where)
            self.assertIn(f"- **Countdown:** {days} days ({days * 24} hours).", res.markdown)
            self.assertIn(f"{times} choices of {choices} tubes", res.markdown)
            self.assertIn("## The Course", res.markdown)

    def test_what_each_threat_level_is(self):
        band = mg.FLOOR7_CFG["mob_band"]
        self.assertEqual(mg.FLOOR7_CFG["pace_kmh"], 5)
        for (size, seed), res in self.floors.items():
            fl = res.floor
            hours = fl.days * 24 * 5                      # the countdown, in km walked
            for h in fl.hubs:
                where = f"{size} seed {seed} {h.label}"
                levels = [t.threat for t in h.tubes]
                self.assertTrue(any(lv <= 2 for lv in levels) and any(lv in (3, 4) for lv in levels)
                                and any(lv >= 5 for lv in levels), f"{where}: a slow tube, a fight and a boss")
                self.assertEqual(len(set(levels)), len(levels), f"{where}: a level twice")
                for t in h.tubes:
                    w = f"{where} Lv {t.threat}"
                    self.assertEqual(mg.tube_hours(t), max(1, round(t.km / 5)), w)
                    self.assertEqual(mg.tube_miles(t), max(1, round(t.km / 1.609)), w)
                    if t.threat == 0:
                        self.assertTrue(t.note and not t.mob and not t.boss and not t.puzzle, w)
                        self.assertGreaterEqual(t.km, 0.4 * hours, f"{w}: half the floor")
                    elif t.threat == 1:
                        self.assertIn(t.puzzle, [q["q"] for q in mg.PUZZLES], w)
                        self.assertTrue(t.puzzle_note and not t.mob and not t.boss, w)
                        self.assertLess(t.km, 0.05 * hours, f"{w}: a short walk")
                    elif t.threat == 2:
                        self.assertTrue(t.mob and not t.traps and not t.boss, w)
                        self.assertFalse(t.mob.adj.startswith("Elite"), w)
                        self.assertTrue(band[0] <= t.level_range[0] <= t.level_range[1] <= band[1], w)
                        self.assertTrue(0.2 * hours <= t.km <= 0.4 * hours, f"{w}: a hike, under a zero tube")
                    elif t.threat == 3:
                        self.assertTrue(t.mob and t.mob.adj.startswith("Elite ") and not t.traps, w)
                        self.assertGreaterEqual(t.level_range[0], band[0] + mg.FLOOR7_CFG["elite_bonus"], w)
                        self.assertIn(t.note, mg.ELITE_MARKS, w)
                        self.assertTrue(0.05 * hours <= t.km <= 0.2 * hours, w)
                    elif t.threat == 4:
                        self.assertTrue(t.mob and 2 <= len(t.traps) <= 3 and not t.boss, w)
                        self.assertTrue(set(t.traps) <= set(mg.TUBE_TRAPS), w)
                        self.assertTrue(0.05 * hours <= t.km <= 0.2 * hours, w)
                    else:
                        self.assertIn(t.threat, self.TIERS, w)
                        self.assertEqual(t.boss.tier, self.TIERS[t.threat], w)
                        self.assertEqual(t.boss.level, mg.FLOOR7_CFG["boss_level"][t.boss.tier], w)
                        self.assertEqual(t.uses, 0, f"{w}: reopens")
                        self.assertLess(t.km, 0.02 * hours, f"{w}: a short corridor, then the fight")
                        self.assertIn(t.boss.chamber, mg.CORRIDOR_STYLE, w)
        # A hub's slowest tube is usually a zero tube, but not always.
        hubs = [h for res in self.floors.values() for h in res.floor.hubs]
        slowest = [min(t.threat for t in h.tubes) for h in hubs]
        self.assertGreater(slowest.count(0) / len(slowest), 0.5)
        self.assertTrue(1 in slowest and 2 in slowest)

    def test_a_puzzle_gate_is_no_threat_sign(self):
        """A gate's question is a joke about the galaxy, not what the floor holds:
        one about a poison cloud is no sign of poison on the floor."""
        md = mg.generate(7, "large", 4242, images=False).markdown
        body = mg.floor_body(md)
        kept, skip = [], False
        for line in body.splitlines():
            if "A puzzle gate:" in line:
                skip = True
                continue
            if skip and line.startswith("    "):
                continue
            skip = False
            kept.append(line)
        cut = chr(10).join(kept)
        self.assertNotEqual(cut, body)
        self.assertEqual(mg.threat_suggestions(body), mg.threat_suggestions(cut))
        gate = "  - **Lv 1 to 2a** -- 9 km (6 mi), 2 h at pace and then the puzzle, 2 uses. A puzzle gate: "
        lines = chr(10).join(gate + "“What was in Scolopendra's poison cloud?”" + chr(10)
                             + "    - *Poison, fire and cold, nine ways; a sponsor knows them.*" for _ in range(4))
        self.assertEqual(mg.threat_suggestions(lines), [])

    def test_no_floor_asks_a_puzzle_twice(self):
        """A large floor has a puzzle tube at every hub, so the bank has to hold
        more puzzles than a large floor has hubs, and they are dealt."""
        qs = [p["q"] for p in mg.PUZZLES]
        self.assertEqual(len(set(qs)), len(qs), "a question twice in the bank")
        self.assertTrue(all(p["q"].strip() and p["note"].strip() for p in mg.PUZZLES))
        large = mg.SIZE7_CFG["large"]
        hubs = 1 + (large["times"] - 1) * large["hubs"]
        self.assertGreaterEqual(len(qs), hubs + 5, "the bank is short for a large floor")
        for size in ("small", "medium", "large"):
            for seed in range(1, 13):
                asked = [t.puzzle for h in mg.generate(7, size, seed, images=False).floor.hubs
                         for t in h.tubes if t.threat == 1]
                self.assertEqual(len(set(asked)), len(asked), f"{size} seed {seed} asks one twice")
                if size == "large":
                    self.assertEqual(len(asked), hubs, f"{size} seed {seed}: a puzzle tube at every hub")

    def test_uses_fall_with_the_threat(self):
        self.assertEqual(mg.FLOOR7_CFG["uses"], self.USES)
        self.assertEqual(list(self.USES.values()), sorted(set(self.USES.values())))
        for (size, seed), res in self.floors.items():
            for h in res.floor.hubs:
                for t in h.tubes:
                    if t.threat < 5:
                        self.assertEqual(t.uses, self.USES[t.threat], f"{size} seed {seed} {h.label}")
            self.assertIn("| one party at a time; the boss respawns when it opens |", res.markdown)

    def test_mobs_and_bosses_are_floors_1_and_2s(self):
        tags = list(mg.FLOOR_MOB_TAGS["1"])

        def pool(bank):
            use = [x for x in tags if bank.get(x)] or list(bank)
            return {w for x in use for w in bank[x]}
        adjs, nouns = pool(mg.MOB_ADJ), pool(mg.MOB_NOUN)
        for (size, seed), res in self.floors.items():
            where, names, bosses = f"{size} seed {seed}", set(), []
            for h in res.floor.hubs:
                for t in h.tubes:
                    if t.mob:
                        adj = t.mob.adj[len("Elite "):] if t.mob.adj.startswith("Elite ") else t.mob.adj
                        self.assertIn(adj, adjs, f"{where}: {t.mob.name}")
                        self.assertIn(t.mob.noun, nouns, f"{where}: {t.mob.name}")
                        self.assertNotIn(t.mob.name, names, f"{where}: {t.mob.name} twice")
                        names.add(t.mob.name)
                    if t.boss:
                        bosses.append(t.boss)
            self.assertEqual(len({b.name for b in bosses}), len(bosses), f"{where}: a boss named twice")
            self.assertEqual(len({b.form for b in bosses}), len(bosses), f"{where}: a form twice")
            for b in bosses:
                self.assertIn(b.mechanic.split(" ")[0], {m.split(" ")[0] for m in
                              mg.BOSS_MECHANICS["any"] + mg.BOSS_MECHANICS["grand"]}, where)

    def test_the_write_up_labels_every_tube_plainly(self):
        for (size, seed), res in self.floors.items():
            fl, md = res.floor, res.markdown
            for h in fl.hubs:
                part = self._section(md, h)
                for t in h.tubes:
                    line = (f"- **Lv {t.threat} \u2192 {t.to}** \u2014 {t.km} km ({mg.tube_miles(t)} mi), "
                            f"{mg.tube_hours(t)} h at pace")
                    self.assertIn(line, part, f"{size} seed {seed} {h.label}")
                    at = part.index(line)
                    rest = part[at:part.index("\n", at)]
                    if t.boss:
                        self.assertIn(f"{t.boss.tier.title()} boss: {t.boss.name} (Level {t.boss.level})", rest)
                        self.assertIn(f"- Drops: a {mg.boss_box(t.boss.tier, 7)}", part)
                    elif t.mob:
                        self.assertIn(f"{t.mob.name}, Level {t.level_range[0]}\u2013{t.level_range[1]}", rest)
                    elif t.threat == 1:
                        self.assertIn(t.puzzle, rest)
                    for trap in t.traps:
                        self.assertIn(trap, rest)
                    self.assertIn(mg.tube_uses(t), rest)
                    self.assertEqual("Closed when you arrive" in rest, mg.tube_closed(fl, h, t), rest)
                if h.leg:
                    self.assertIn(f"- **Pitstop:** {mg.pitstop_text(h)}.", part)
            for name, trigger, reward in fl.achievements:
                self.assertIn(f"- **{name}:** {trigger} \u2192 {reward}", md)

    def test_what_a_pitstop_has(self):
        """Rolled per hub: a safe room three times in four, a shop three in five, a
        guild hall one in five, and each club's entrance one in four."""
        odds = mg.FLOOR7_CFG["pitstop"]
        self.assertEqual(odds, {"safe_room": 0.75, "shop": 0.6, "guild": 0.2, "desperado": 0.25,
                                "vanquisher": 0.25})
        floors = [mg.generate(7, "medium", seed, images=False) for seed in range(1, 41)]
        hubs = [h for res in floors for h in res.floor.hubs if h.leg]
        has = {"safe_room": lambda h: h.safe_room, "shop": lambda h: bool(h.shop),
               "guild": lambda h: bool(h.guild), "desperado": lambda h: h.desperado,
               "vanquisher": lambda h: h.vanquisher}
        for key, test in has.items():
            self.assertAlmostEqual(sum(test(h) for h in hubs) / len(hubs), odds[key], delta=0.08, msg=key)
        for res in floors:
            start = res.floor.hubs[0]
            self.assertFalse(start.safe_room or start.shop or start.guild or start.desperado
                             or start.vanquisher, "the chute is no pitstop")
            for h in res.floor.hubs[1:]:
                self.assertTrue(not h.shop or h.shop in mg.SHOPS, h.shop)
                self.assertTrue(not h.guild or h.guild in mg.CLASS_GUILDS, h.guild)
                parts = mg.pitstop_text(h).split("; ")
                for word, on in (("safe room", h.safe_room), (f"shop: {h.shop}", bool(h.shop)),
                                 (f"guild hall: {h.guild}", bool(h.guild)),
                                 ("Desperado Club entrance", h.desperado),
                                 ("Club Vanquisher entrance", h.vanquisher)):
                    self.assertEqual(word in parts, on, f"{h.label}: {word}")
                if not any(has[k](h) for k in has):
                    self.assertEqual(mg.pitstop_text(h), "nothing; a bare junction and its tubes")
            self.assertIn("a safe room 75% of the time, a shop 60%, a guild hall 20%, a Desperado "
                          "Club entrance 25% and a Club Vanquisher entrance 25%", res.markdown)
        bare = [h for h in hubs if not any(t(h) for t in has.values())]
        self.assertTrue(bare, "a bare junction turns up now and then")

    def test_where_you_start_closes_tubes(self):
        res = mg.generate(7, "medium", 4242, images=False)
        fl = res.floor
        half = (fl.times + 1) // 2
        for position in ("front", "middle", "back"):
            fl.position = position
            for h in fl.hubs:
                for t in h.tubes:
                    want = {"front": False,
                            "middle": t.threat == 0 and h.leg < half,
                            "back": t.threat == 0 or (t.threat == 1 and h.leg < half)}[position]
                    self.assertEqual(mg.tube_closed(fl, h, t), want, f"{position} {h.label} Lv {t.threat}")
            again = mg.redraw_floor(res)
            self.assertIn(f"- **Your start:** the {position} of the pack.", again.markdown)
            closed = sum(mg.tube_closed(fl, h, t) for h in fl.hubs for t in h.tubes)
            self.assertEqual(again.markdown.count("Closed when you arrive"), closed, position)
            self.assertEqual(dict(again.svgs)[""].count("line-through"), closed, position)
        positions = {mg.generate(7, "small", seed, images=False).floor.position for seed in range(1, 25)}
        self.assertEqual(positions, {"front", "middle", "back"})

    def test_the_bestiary_has_every_tube(self):
        for (size, seed), res in self.floors.items():
            fl = res.floor
            names = {b.name for b in mg.floor_bestiary(fl)}
            tubes = [t for h in fl.hubs for t in h.tubes]
            for t in tubes:
                if t.mob:
                    self.assertIn(t.mob.name, names, f"{size} seed {seed}")
                if t.boss:
                    self.assertIn(t.boss.name, names, f"{size} seed {seed}")
            self.assertEqual(len(mg.floor_bosses(fl)), sum(1 for t in tubes if t.boss), f"{size} seed {seed}")
            self.assertEqual(mg.MOB_BUILDS["party_levels"]["7"], [65, 73])

    def test_days_can_be_set(self):
        res = mg.generate(7, "small", 4242, days=10, images=False)
        self.assertEqual(res.floor.days, 10)
        zeros = [t.km for h in res.floor.hubs for t in h.tubes if t.threat == 0]
        self.assertTrue(zeros and all(0.4 * 1200 <= z <= 0.56 * 1200 for z in zeros), zeros)
        md = res.markdown
        self.assertIn("- **Pace:** 5 km/h (3 mph). The countdown is 1,200 km of walking;", md)
        self.assertIn("## Threat Levels", md)
        for level, uses in self.USES.items():
            self.assertTrue(re.search(rf"^\| {level} \| .+ \| {uses} \|$", md, re.M), level)
        self.assertIn("| 5\u20139 | A boss, by tier: 5 neighborhood, 6 borough, 7 city, 8 county, "
                      "9 floor.", md)


class ShopsTest(unittest.TestCase):
    """Shops and prices. The books' rules are written out here: marketplaces
    from the Third Floor; a general store charges three times a specialist's
    price; a personal space is 50,000 gold; Desperado Club security is 300 a
    crawler. The prices themselves are ours, and are checked for their shape:
    a box's worth of gold for an item of its tier, rising with the floor."""

    @classmethod
    def setUpClass(cls):
        cls.md = {f: mg.generate(f, "small", 4242, images=False).markdown for f in mg.FLOORS}

    def _section(self, f):
        md = self.md[f]
        return md[md.index("## Shops and Prices"):md.index("## Loot Boxes")]

    def test_shops_open_on_the_third_floor(self):
        for f in mg.FLOORS:
            self.assertEqual("## Shops and Prices" in self.md[f], f >= 3, f"floor {f}")

    def test_the_books_rules_are_stated(self):
        for f in (3, 6, 11):
            sec = self._section(f)
            self.assertIn("sell at three times a specialist's price", sec)
            self.assertIn("will buy anything", sec)
            self.assertIn("do not buy from crawlers", sec)
            self.assertIn("higher than the shopkeeper's level hears it straight", sec)
            self.assertIn("300 gold a crawler per visit, or 400 for a pair", sec)
        self.assertNotIn("A personal space", self._section(3), "not on sale until Floor 4")
        for f in (4, 9):
            self.assertIn("A personal space: 50,000 gold", self._section(f))

    def test_an_item_is_worth_about_a_box_of_its_tier(self):
        """List price is within a factor of the kind's multiplier of the average
        gold in a box of the same tier on the same floor."""
        lb = mg.LOOT_BOXES["gold"]
        lo, hi = lb["roll"]
        for f in (3, 4, 6, 9, 11):
            for tier, power in lb["tier_power"].items():
                box = (lo + hi) / 2 * f ** power
                for k in mg.SHOP_RULES["kinds"]:
                    price = mg.list_price(tier, k["pool"], f)
                    self.assertTrue(0.25 * box <= price <= 2.5 * box,
                                    f"floor {f} {tier} {k['pool']}: {price} vs a box's {box}")

    def test_prices_rise_with_tier_and_floor(self):
        tiers = mg.LOOT_BOX_TIERS
        for k in mg.SHOP_RULES["kinds"]:
            for f in (3, 6, 11):
                row = [mg.list_price(t, k["pool"], f) for t in tiers]
                self.assertEqual(row, sorted(row), f"{k['pool']} floor {f}")
                self.assertLess(row[0], row[-1])
            for t in tiers:
                col = [mg.list_price(t, k["pool"], f) for f in range(3, 12)]
                self.assertEqual(col, sorted(col), f"{k['pool']} {t}")

    def test_every_kind_of_loot_has_a_price_and_a_shop(self):
        self.assertEqual({k["pool"] for k in mg.SHOP_RULES["kinds"]},
                         set(mg.LOOT_BOXES["items"]))
        sec = self._section(4)
        for k in mg.SHOP_RULES["kinds"]:
            row = next(ln for ln in sec.splitlines() if ln.startswith(f"| {k['name']} |"))
            cells = [c.strip() for c in row.strip("|").split("|")]
            self.assertEqual(cells[1], k["shop"])
            self.assertEqual([int(c.replace(",", "")) for c in cells[2:]],
                             [mg.list_price(t, k["pool"], 4) for t in mg.LOOT_BOX_TIERS])

    def test_charisma_matches_the_stat_rules(self):
        knobs = mg.CRAWLER_STATS["knobs"]
        sec = self._section(5)
        self.assertIn(f"each point takes {knobs['discount_per']}% off", sec)
        self.assertIn(f"up to {knobs['discount_cap']}%", sec)

    def test_a_box_says_what_a_general_store_would_pay(self):
        roller = mg.LootRoller(seed=11)
        for text in ("Gold Weapon Box", "Silver Boss Box", "Platinum Benefactor Box",
                     "Legendary Adventurer Box"):
            for floor in (1, 2, 3, 6):
                box = roller.open_text(text, floor)
                self.assertEqual(len(box.item_pools), len(box.items))
                worth = box.sale_value()
                if floor < 3:
                    self.assertEqual(worth, 0)
                    self.assertNotIn("general store", box.markdown())
                    continue
                parts = sum(mg.store_pays(t, p, floor)
                            for t, p in zip(box.item_tiers, box.item_pools) if p)
                self.assertTrue(0.9 * parts <= worth <= 1.1 * parts, (worth, parts))
                self.assertIn(f"A general store would pay about {worth:,} gold for the lot.",
                              box.markdown())
                if box.sponsor_note:
                    self.assertTrue(box.markdown().endswith(box.sponsor_note))
        bounty = roller.open_text("Legendary Bounty Box", 6)
        self.assertEqual(bounty.sale_value(), 0)

    def test_a_fan_boxs_joke_is_worth_nothing(self):
        roller = mg.LootRoller(seed=11)
        for _ in range(40):
            box = roller.open_text("Gold Fan Box", 5, liked=50)
            if box.outcome == "good":
                self.assertGreater(box.sale_value(), 0)
            else:
                self.assertEqual(box.sale_value(), 0, box.outcome)

    def test_it_is_shared_matter_not_the_floors_own(self):
        for f in range(3, 12):
            if f not in mg.FLOORS:
                continue
            md = self.md[f]
            for head in ("## Other Crawlers", "## Achievements", "## What's Switched On"):
                md = md.replace(head, "## Elsewhere")
            self.assertNotIn("Shops and Prices", mg.floor_body(md), f"floor {f}")


class LeaderboardTest(unittest.TestCase):
    """The Top Ten by ratings, from Floor 4, each with a bounty on their head.

    The figures are the canon ones, written out here rather than read from the
    bank: a test that reads its expectations from the thing it tests passes
    whatever the bank says."""

    BOUNTIES = [1_000_000, 500_000, 400_000, 300_000, 200_000,
                100_000, 100_000, 100_000, 100_000, 100_000]
    ROW = re.compile(r"^\| (\d+) \| \*\*(.+?)\*\*.* \| x(\d+) \| ([\d,]+) gold \|$")

    @staticmethod
    def _campaign(floors, seed=4242, size="medium"):
        roster, results = None, {}
        for f in floors:
            res = mg.generate(f, size, seed, images=False, roster=roster)
            roster, results[f] = res.roster, res
        return roster, results

    def _assert_full(self, roster, where):
        ranks = [c.rank for c in mg.board(roster)]
        self.assertEqual(ranks, list(range(1, 11)), f"{where}: ranks {ranks}")

    def test_nothing_before_floor_4(self):
        roster, res = self._campaign((1, 2, 3))
        self.assertEqual(roster.leaderboard, [])
        for f in (1, 2, 3):
            self.assertNotIn("Leaderboard", res[f].markdown)
        with self.assertRaises(mg.MapgenError):
            mg.place_on_board(roster, "Anyone", 1)

    def test_floor_4_deals_a_top_ten_at_the_canon_bounties(self):
        for seed in (4242, 11, 77):
            roster, res = self._campaign((3, 4), seed=seed)
            self._assert_full(roster, f"seed {seed}")
            rows = [self.ROW.match(ln) for ln in res[4].markdown.splitlines()]
            rows = [m.groups() for m in rows if m]
            self.assertEqual(len(rows), 10, f"seed {seed}: {len(rows)} rows")
            for (rank, name, mult, gold), want in zip(rows, self.BOUNTIES):
                self.assertEqual(mult, "1", f"seed {seed}: {name} new on Floor 4 at x{mult}")
                self.assertEqual(int(gold.replace(",", "")), want, f"seed {seed}: rank {rank}")
            self.assertEqual(len({r[1] for r in rows}), 10)

    def test_some_of_the_top_ten_are_groups_the_party_has_met(self):
        """And each of those is one of that group's crawlers, race and class."""
        met = 0
        for seed in range(1, 9):
            # Through floor 6, where the group's classes upgrade under them.
            roster, _ = self._campaign((3, 4, 5, 6), seed=seed)
            for c in mg.board(roster):
                if not c.team:
                    continue
                met += 1
                team = mg.find_team(roster, c.team)
                self.assertIn({"race": c.race, "class": c.klass}, team.members,
                              f"seed {seed}: {c.name} is not in {team.name}")
        self.assertGreater(met, 8, "the list almost never draws on the roster")

    def test_names_on_the_list_never_share_a_first_name_or_surname(self):
        bank = {w.lower() for w in mg.CRAWLER_FIRST + mg.CRAWLER_SURNAME}
        stub = type("StubFloor", (), {"days": 8, "neighborhoods": None})
        for seed in range(200):
            roster = mg.build_crawler_teams(stub(), "large", seed, 4)
            mg.build_leaderboard(roster, seed, 4)
            words = [w.lower() for c in roster.leaderboard for w in c.name.split()
                     if w.lower() in bank]
            self.assertEqual(len(words), len(set(words)),
                             f"seed {seed}: {[c.name for c in roster.leaderboard]}")

    def test_the_multiplier_goes_up_one_for_each_floor_on_the_list(self):
        roster, res = self._campaign((3, 4, 5, 6, 8))
        seen = {}
        for f in (4, 5, 6, 8):
            for c in res[f].floor.leaderboard:
                if c.name in seen:
                    self.assertEqual(c.multiplier, seen[c.name] + 1,
                                     f"{c.name} on floor {f}")
                else:
                    self.assertEqual(c.multiplier, 1, f"{c.name} new on floor {f}")
                seen[c.name] = c.multiplier
        self.assertTrue(any(m == 4 for m in seen.values()), "nobody lasted four floors")

    def test_a_bounty_is_the_ranks_figure_times_the_multiplier(self):
        _, res = self._campaign((3, 4, 5, 6))
        rows = [self.ROW.match(ln) for ln in res[6].markdown.splitlines()]
        rows = [m.groups() for m in rows if m]
        self.assertEqual(len(rows), 10)
        for rank, name, mult, gold in rows:
            self.assertEqual(int(gold.replace(",", "")),
                             self.BOUNTIES[int(rank) - 1] * int(mult), name)
        self.assertTrue(any(m != "1" for _, _, m, _ in rows))

    def test_the_multiplier_is_remembered_off_the_list(self):
        roster, _ = self._campaign((3, 4, 5))
        c = mg.board(roster)[4]
        self.assertEqual(c.multiplier, 2)
        mg.drop_from_board(roster, c.name)
        self.assertIsNone(c.rank)
        roster = mg.generate(6, "medium", 4242, images=False, roster=roster).roster
        self.assertEqual(c.multiplier, 2, "a floor off the list does not count")
        mg.place_on_board(roster, c.name, 3)
        self.assertEqual((c.rank, c.multiplier), (3, 3), "back on: floors 4, 5 and 6")
        roster = mg.generate(8, "medium", 4242, images=False, roster=roster).roster
        self.assertEqual(c.multiplier, 4)
        self.assertEqual([(e["floor"], e["event"]) for e in c.history],
                         [(4, "entered"), (5, "fell off"), (6, "returned")])

    def test_a_set_multiplier_keeps_climbing(self):
        roster, _ = self._campaign((3, 4))
        c = mg.board(roster)[0]
        mg.set_multiplier(roster, c.name, 5)
        self.assertEqual(c.multiplier, 5)
        roster = mg.generate(5, "medium", 4242, images=False, roster=roster).roster
        self.assertEqual(c.multiplier, 6)

    def test_placing_someone_moves_everyone_below_down_one(self):
        roster, _ = self._campaign((3, 4))
        before = [c.name for c in mg.board(roster)]
        new = mg.place_on_board(roster, "Hero of the Party", 3, race="Human", klass="Bard")
        self.assertTrue(new.added)
        after = [c.name for c in mg.board(roster)]
        self.assertEqual(after, before[:2] + ["Hero of the Party"] + before[2:9])
        tenth = mg.find_ranked(roster, before[9])
        self.assertIsNone(tenth.rank)
        self.assertEqual(tenth.history[-1]["event"], "fell off")
        mg.place_on_board(roster, before[0], 5)          # moving, not adding
        self.assertEqual([c.name for c in mg.board(roster)][4], before[0])
        self._assert_full(roster, "after moves")

    def test_dropping_someone_closes_the_ranks_and_a_floor_fills_them(self):
        roster, _ = self._campaign((3, 4))
        mg.drop_from_board(roster, mg.board(roster)[2].name)
        self.assertEqual([c.rank for c in mg.board(roster)], list(range(1, 10)))
        roster = mg.generate(5, "medium", 4242, images=False, roster=roster).roster
        self._assert_full(roster, "the next floor")

    def test_a_ranked_crawler_dies_with_their_group(self):
        roster, _ = self._campaign((3, 4))
        c = next(c for c in mg.board(roster) if c.team)
        mg.set_status(roster, c.team, outcome="fatal")
        self.assertFalse(c.alive)
        self.assertIsNone(c.rank)
        self.assertEqual(c.history[-1]["event"], "died")
        self.assertEqual([x.rank for x in mg.board(roster)], list(range(1, 10)))
        roster = mg.generate(5, "medium", 4242, images=False, roster=roster).roster
        self.assertIsNone(c.rank, "the dead are never dealt back on")
        self._assert_full(roster, "the next floor")

    def test_a_generated_floor_buries_whoever_their_group_lost(self):
        died = 0
        for seed in range(1, 25):
            roster, _ = self._campaign((3, 4, 5, 6), seed=seed, size="small")
            for c in roster.leaderboard:
                if not c.team:
                    continue
                team = mg.find_team(roster, c.team)
                there = team.alive and any(m["race"] == c.race for m in team.members)
                if c.alive:
                    self.assertTrue(there, f"seed {seed}: {c.name} outlived {team.name}")
                else:
                    died += 1
            self._assert_full(roster, f"seed {seed}")
        self.assertTrue(died, "no ranked crawler died with their group, so nothing was checked")

    def test_killing_a_ranked_crawler_costs_their_group_them(self):
        roster, _ = self._campaign((3, 4))
        c = next(c for c in mg.board(roster) if c.team)
        team = mg.find_team(roster, c.team)
        before = len(team.members)
        mg.drop_from_board(roster, c.name, died=True)
        self.assertEqual(c.died_on, 4)
        if before > 1:
            self.assertEqual(len(team.members), before - 1)
            self.assertNotIn(c.race, [m["race"] for m in team.members])
        else:
            self.assertFalse(team.alive)
        with self.assertRaises(mg.MapgenError):
            mg.place_on_board(roster, c.name, 1)
        mg.revive_ranked(roster, c.name)
        self.assertTrue(c.alive)
        self.assertIn(c.race, [m["race"] for m in team.members], "the group has them back")

    def test_a_bad_edit_is_refused_and_changes_nothing(self):
        roster, _ = self._campaign((3, 4))
        before = roster.to_dict()
        group = next(t for t in roster.active() if t.members)
        name = mg.board(roster)[0].name
        bad = [lambda: mg.place_on_board(roster, "Someone", 0),
               lambda: mg.place_on_board(roster, "Someone", 11),
               lambda: mg.place_on_board(roster, "Someone", "3"),
               lambda: mg.place_on_board(roster, "  ", 3),
               lambda: mg.place_on_board(roster, "Someone", 3, multiplier=0),
               lambda: mg.place_on_board(roster, group.name, 3),
               lambda: mg.place_on_board(roster, "Someone", 3, team="No Such Group"),
               lambda: mg.place_on_board(roster, "Someone", 3, team=group.name,
                                         race="Nobody"),
               lambda: mg.set_multiplier(roster, name, 0),
               lambda: mg.drop_from_board(roster, "nobody at all"),
               lambda: mg.revive_ranked(roster, name)]
        for i, edit in enumerate(bad):
            with self.assertRaises(mg.MapgenError, msg=f"edit {i}"):
                edit()
        self.assertEqual(roster.to_dict(), before)

    def test_the_write_up_says_what_changed(self):
        roster, res = self._campaign((3, 4))
        self.assertNotIn("Since the last floor", res[4].markdown,
                         "everyone is new on the floor the list is dealt")
        gone = mg.board(roster)[3].name
        mg.drop_from_board(roster, gone)
        mg.place_on_board(roster, "Hero of the Party", 1)
        md = mg.generate(5, "medium", 4242, images=False, roster=roster).markdown
        news = md[md.index("Since the last floor"):]
        self.assertIn(f"**{gone}** fell off the list", news)
        self.assertIn("**Hero of the Party** is new to the list, at rank 1", news)

    def test_a_list_first_dealt_deeper_has_been_running_since_floor_4(self):
        deep = []
        for seed in range(1, 6):
            board = mg.generate(8, "small", seed, images=False).floor.leaderboard
            self.assertEqual(len(board), 10)
            mults = [c.multiplier for c in board]
            self.assertTrue(all(1 <= m <= 5 for m in mults), mults)   # floors 4-8
            deep += mults
        self.assertGreater(max(deep), 1)

    def test_strangers_take_their_upgrade_from_floor_6(self):
        for f, board in ((6, mg.generate(6, "small", 7, images=False).floor.leaderboard),
                         (9, mg.generate(9, "small", 7, images=False).floor.leaderboard)):
            for c in board:
                self.assertNotIn(c.klass, mg.CRAWLER_CLASS_UPGRADE,
                                 f"floor {f}: {c.name} is still a {c.klass}")
        # And one dealt on Floor 4 takes it on reaching 6, not only one dealt there.
        carried = 0
        for seed in range(1, 9):
            _, res = self._campaign((3, 4, 5, 6), seed=seed, size="small")
            due = {c.name for c in res[5].floor.leaderboard
                   if not c.team and c.klass in mg.CRAWLER_CLASS_UPGRADE}
            for c in res[6].floor.leaderboard:
                if c.name in due:
                    carried += 1
                    self.assertNotIn(c.klass, mg.CRAWLER_CLASS_UPGRADE, f"seed {seed}: {c.name}")
        self.assertTrue(carried, "no stranger reached floor 6 owed an upgrade")

    def test_nobody_is_ranked_twice_under_two_names(self):
        """A group's crawler who falls off is still that crawler: a later floor
        dealing a newcomer from the same group must not pick them again."""
        checked = 0
        for seed in range(1, 21):
            roster, _ = self._campaign((3, 4), seed=seed, size="small")
            # Everyone off, so the next floors deal ten newcomers each and the
            # groups of the crawlers who fell off are in the running.
            for c in mg.board(roster):
                mg.drop_from_board(roster, c.name)
            for f in (5, 6):
                for c in mg.board(roster):
                    mg.drop_from_board(roster, c.name)
                roster = mg.generate(f, "small", seed, images=False, roster=roster).roster
            alive = [(c.team, c.race) for c in roster.leaderboard if c.team and c.alive]
            checked += len(alive)
            self.assertEqual(len(alive), len(set(alive)), f"seed {seed}: {alive}")
        self.assertGreater(checked, 30)

    def test_the_leaderboard_survives_a_save_and_load(self):
        roster, _ = self._campaign((3, 4, 5))
        mg.place_on_board(roster, "Hero of the Party", 2, race="Human", klass="Bard")
        back = mg.CampaignRoster.from_dict(json.loads(json.dumps(roster.to_dict())))
        self.assertEqual(back.to_dict(), roster.to_dict())
        self.assertEqual([c.multiplier for c in mg.board(back)],
                         [c.multiplier for c in mg.board(roster)])
        old = roster.to_dict()
        old.pop("leaderboard")
        self.assertEqual(mg.CampaignRoster.from_dict(old).leaderboard, [])


class CrawlerPartyTest(unittest.TestCase):
    """Floor 3 is where every surviving crawler picks a race and a class.

    The race is a permanent transformation and must never be rerolled. The class
    can move, but only the way the System moves it: the documented level 6 upgrade,
    and only forwards. The party itself grows and shrinks with what the floor's
    report says happened to the group, which is the part that has to stay honest --
    a group reported as reduced to one survivor cannot be listed four strong."""

    PARTY_RE = re.compile(
        r"^  - (?:\w+ crawlers|Down to one crawler|Who they were): (.+)\.$")

    @classmethod
    def setUpClass(cls):
        # One campaign, shared: every floor of it is generated map-free, but that is
        # still ten builds and each test would otherwise pay for its own.
        cls.per_floor = {}
        roster = None
        for f in mg.FLOORS:
            res = mg.generate(f, "large", 700 + f, images=False, roster=roster)
            roster, cls.per_floor[f] = res.roster, res.floor.other_crawlers
        cls.roster = roster
        cls.md = {2: mg.generate(2, "medium", 808, images=False).markdown}

    def _teams(self, floors=mg.FLOORS):
        for f in floors:
            for team in self.per_floor[f]:
                yield f, team

    @staticmethod
    def _bulk(seeds, size="large"):
        """Campaigns dealt straight through build_crawler_teams against a stub floor.

        Some of what a party has to get right -- never doubling up on a class, say --
        goes wrong about twice in four thousand team reports, which is far more
        volume than generating real floors can afford. This skips the maps, the
        rooms and the rendering and deals nothing but rosters."""
        stub = type("StubFloor", (), {"days": 8, "neighborhoods": None})
        for seed in seeds:
            roster = mg.CampaignRoster()
            for f in mg.FLOORS:
                roster = mg.build_crawler_teams(stub(), size, seed, f, roster)
                for team in roster.teams:
                    if team.floor == f and team.history:
                        yield f, team

    # -- when a party exists at all -----------------------------------------

    def test_nobody_has_picked_before_floor_3(self):
        for f, team in self._teams(floors=(1, 2)):
            self.assertEqual(team.members, [],
                             f"{team.name} has a race and class on floor {f}, "
                             "before the System offers them")
        self.assertNotIn("crawlers:", self.md[2],
                         "floor 2 printed a party line")

    def test_every_team_has_a_party_from_floor_3_down(self):
        for f, team in self._teams(floors=(3, 4, 5, 6, 8, 9, 10, 11)):
            self.assertTrue(team.members,
                            f"{team.name} is reported on floor {f} with no crawlers")
            self.assertLessEqual(len(team.members), mg.PARTY_MAX)
            for m in team.members:
                self.assertIn(m["race"], mg.CRAWLER_RACE)

    def test_a_party_never_doubles_up_on_a_race_or_a_class(self):
        """Run at volume: the way this breaks is a Rogue joining a merged party that
        already holds the Rogue Trapmaster they are about to upgrade into, which
        needs a merge, a floor 6 and the wrong draw all at once."""
        reports = 0
        for f, team in self._bulk(range(200)):
            reports += 1
            races = [m["race"] for m in team.members]
            classes = [m["class"] for m in team.members]
            self.assertEqual(len(set(races)), len(races),
                             f"{team.name} on floor {f} has two of the same race")
            self.assertEqual(len(set(classes)), len(classes),
                             f"{team.name} on floor {f} has two of the same class: "
                             f"{classes}")
        self.assertGreater(reports, 3000, "not enough reports to find a rare clash")

    # -- what persists and what moves ---------------------------------------

    def test_a_race_is_permanent(self):
        """A party that did not grow can only have lost people, so its races this
        floor have to be a subset of last floor's. Rerolling shows up here."""
        seen = {}
        for f, team in self._teams():
            races = {m["race"] for m in team.members}
            was = seen.get(team.surname)
            if was is not None and len(races) <= len(was):
                self.assertTrue(races <= was,
                                f"{team.name} arrived on floor {f} with races nobody "
                                f"had before: {races - was}")
            seen[team.surname] = races

    def test_the_level_6_upgrade_is_taken_and_only_forwards(self):
        for f, team in self._teams(floors=(6, 8, 9, 10, 11)):
            for m in team.members:
                self.assertNotIn(m["class"], mg.CRAWLER_CLASS_UPGRADE,
                                 f"{team.name} on floor {f} still has a "
                                 f"{m['class']}, which upgrades at level 6")
        below = {m["class"] for f, t in self._teams(floors=(3, 4, 5)) for m in t.members}
        self.assertTrue(below & set(mg.CRAWLER_CLASS_UPGRADE),
                        "no team above floor 6 has an upgradable class, so the "
                        "upgrade check above proves nothing")

    def test_an_earlier_floors_result_keeps_its_own_classes(self):
        """Upgrading rewrites the member dicts in place, so a result handed back for
        floor 3 has to hold copies of them or floor 6 promotes it retroactively.

        Several seeds, and the assertion at the end: on any one seed the floor 3
        teams can all die before floor 6, or all hold classes with no upgrade path,
        and the comparison passes without having tested anything."""
        proved = 0
        for seed in (4242, 11, 77, 900, 1234):
            roster, three, snapshot = None, None, None
            for f in (3, 4, 5, 6):
                res = mg.generate(f, "medium", seed, images=False, roster=roster)
                roster = res.roster
                if f == 3:
                    three = res.floor.other_crawlers
                    snapshot = [[dict(m) for m in t.members] for t in three]
            self.assertEqual([[dict(m) for m in t.members] for t in three], snapshot,
                             f"seed {seed}: later floors rewrote the floor 3 result")
            live = {t.surname: t for t in roster.teams}
            proved += sum([dict(m) for m in live[t.surname].members] != snap
                          for t, snap in zip(three, snapshot))
        self.assertTrue(proved, "no floor 3 team was changed by a later floor, so "
                                "sharing the member dicts would have gone unnoticed")

    # -- the report and the roster agree ------------------------------------

    def test_the_party_line_names_exactly_the_roster(self):
        for f in (3, 6):
            res = mg.generate(f, "medium", 808, images=False)
            lines = [self.PARTY_RE.match(ln) for ln in res.markdown.splitlines()]
            found = [m.group(1) for m in lines if m]
            teams = [t for t in res.floor.other_crawlers if t.members]
            self.assertEqual(len(found), len(teams),
                             f"floor {f} printed {len(found)} party lines for "
                             f"{len(teams)} teams")
            for who, team in zip(found, teams):
                people = who.split(", ")
                self.assertEqual(len(people), len(team.members),
                                 f"{team.name} lists {len(people)} of "
                                 f"{len(team.members)} crawlers")
                self.assertTrue(all(p.startswith(("a ", "an ")) for p in people), who)
                self.assertEqual(len(set(people)), len(people),
                                 f"floor {f} listed the same crawler twice: {who}")
                for m in team.members:
                    self.assertIn(f"{m['race']} {m['class']}", who)

    def test_a_wiped_team_is_written_up_in_the_past_tense(self):
        dead = [t for _, t in self._teams() if not t.alive and t.members]
        self.assertTrue(dead, "no team died holding a party, so nothing was checked")
        for team in dead:
            self.assertTrue(mg.party_line(team).startswith("Who they were:"),
                            f"{team.name} died on floor {team.died_on} but is still "
                            f"described in the present: {mg.party_line(team)}")
        for _, team in self._teams():
            if team.alive:
                self.assertNotIn("Who they were", mg.party_line(team))

    def test_a_report_that_claims_an_upgrade_can_show_one(self):
        claims = 0
        for seed in range(40):
            roster = None
            for f in (3, 4, 5):
                res = mg.generate(f, "medium", 300 + seed * 7 + f, images=False,
                                  roster=roster)
                roster = res.roster
                for team in res.floor.other_crawlers:
                    if "class upgrade" not in team.status:
                        continue
                    claims += 1
                    self.assertTrue(
                        any(m["class"] in mg._UPGRADED_CLASSES for m in team.members),
                        f"{team.name} on floor {f} reports a class upgrade but "
                        f"nobody in it has one: {team.members}")
        self.assertGreater(claims, 5, "too few upgrade reports to prove anything")

    def test_an_untagged_report_falls_back_to_what_its_outcome_costs(self):
        """Most of the bank is still plain strings, and has to keep working: a
        costly floor takes someone whether or not the line spells it out, and the
        other three outcomes leave the headcount alone."""
        plain = collections.Counter()
        for kind, entries in mg.TEAM_STATUS.items():
            for entry in entries:
                if isinstance(entry, list):
                    self.assertEqual(mg.status_change(entry, kind),
                                     (entry[1], entry[2] if len(entry) > 2 else None))
                    continue
                plain[kind] += 1
                expected = -1 if kind == "costly" else 0
                self.assertEqual(mg.status_change(entry, kind), (expected, None),
                                 f"a plain {kind} report should be worth {expected}")
        self.assertTrue(plain["costly"], "no plain costly report left to check")

    def test_the_numbers_a_report_names_are_the_numbers_listed(self):
        """The bank tags the reports that say out loud what happened to the group's
        headcount. Those are the ones a party line can contradict."""
        cases = [(-1, 4, 3), (-2, 4, 2), (-6, 5, 1), (-6, 1, 1), (2, 3, 5),
                 (2, mg.PARTY_MAX, mg.PARTY_MAX), (0, 4, 4)]
        for delta, before, after in cases:
            with self.subTest(delta=delta, before=before):
                rng = random.Random(7)
                team = mg.CrawlerTeam(name="Team Probe", origin="a probe", outcome="costly")
                team.members = mg._new_members(rng, before, [])
                self.assertEqual(len(team.members), before)
                mg._deal_party(rng, team, 4, (delta, None))
                self.assertEqual(len(team.members), after)

    def test_a_merge_reads_as_a_merge(self):
        """Every report tagged as a merge should leave the group bigger, and the
        other outcomes should never quietly grow."""
        grew = 0
        for seed in range(30):
            roster = None
            prev = {}
            for f in (3, 4, 5, 6, 8):
                res = mg.generate(f, "medium", 500 + seed * 11 + f, images=False,
                                  roster=roster)
                roster = res.roster
                for team in res.floor.other_crawlers:
                    was = prev.get(team.surname)
                    now = len(team.members)
                    if was is not None and now > was:
                        grew += 1
                        self.assertIn("throws in with another team", team.status,
                                      f"{team.name} grew from {was} to {now} on floor "
                                      f"{f} with no report that says so: {team.status}")
                    prev[team.surname] = now
        self.assertGreater(grew, 5, "no team ever merged, so nothing was checked")

    # -- storage -------------------------------------------------------------

    def test_a_roster_written_before_parties_existed_still_loads(self):
        """`members` was added without bumping ROSTER_VERSION, on the grounds that
        an older file is readable and fills in on its next floor. That only holds
        while this passes."""
        roster = None
        for f in (1, 2, 3, 4, 5):
            roster = mg.generate(f, "medium", 4242, images=False, roster=roster).roster
        old = roster.to_dict()
        for team in old["teams"]:
            team.pop("members")                 # what the previous build would write
        back = mg.CampaignRoster.from_dict(old)
        self.assertTrue(back.active())
        self.assertTrue(all(t.members == [] for t in back.teams))
        res = mg.generate(6, "medium", 4242, images=False, roster=back)
        for team in res.floor.other_crawlers:
            self.assertTrue(team.members,
                            f"{team.name} carried in from an older roster and never "
                            "picked a race or class")

    def test_a_party_survives_a_save_and_load(self):
        round_tripped = mg.CampaignRoster.from_dict(self.roster.to_dict())
        self.assertEqual([_t(t) for t in round_tripped.teams],
                         [_t(t) for t in self.roster.teams])


class MobVocabularyTest(unittest.TestCase):
    """Mob words live in one tagged pool that every floor draws from.

    Floors used to keep private lists, which left a rail map picking from 16
    adjectives and 20 nouns. Sharing the pool is only safe while the tags keep each
    floor to words that make sense on it, and while the weighting keeps a floor's
    own habitat present rather than drowned by the much larger common pool."""

    MOB_FLOORS = (1, 2, 3, 4, 5, 6)

    def test_every_mob_floor_declares_its_tags(self):
        for floor in self.MOB_FLOORS:
            self.assertIn(str(floor), mg.FLOOR_MOB_TAGS,
                          f"floor {floor} makes mobs but declares no tags")

    def test_declared_tags_exist_in_both_banks(self):
        for floor, weights in mg.FLOOR_MOB_TAGS.items():
            for tag, weight in weights.items():
                with self.subTest(floor=floor, tag=tag):
                    self.assertIn(tag, mg.MOB_NOUN, "no nouns carry this tag")
                    self.assertIn(tag, mg.MOB_ADJ, "no adjectives carry this tag")
                    self.assertGreater(weight, 0)

    def test_tags_do_not_overlap(self):
        """A word in two tags would be drawn more often than its weight implies."""
        for name, bank in (("MOB_NOUN", mg.MOB_NOUN), ("MOB_ADJ", mg.MOB_ADJ)):
            seen = collections.Counter(w for words in bank.values() for w in words)
            dupes = sorted(w for w, n in seen.items() if n > 1)
            self.assertEqual(dupes, [], f"{name} lists these under several tags: {dupes}")

    def test_a_floor_only_draws_words_it_can_host(self):
        for floor in self.MOB_FLOORS:
            allowed = set(mg.FLOOR_MOB_TAGS[str(floor)])
            ok_nouns = {w for t in allowed for w in mg.MOB_NOUN[t]}
            ok_adj = {w for t in allowed for w in mg.MOB_ADJ[t]}
            rng = random.Random(floor)
            for _ in range(400):
                adj, noun = mg.mob_words(rng, floor)
                self.assertIn(noun, ok_nouns, f"floor {floor} drew an off-limits noun")
                self.assertIn(adj, ok_adj, f"floor {floor} drew an off-limits adjective")

    def test_every_floor_has_a_deep_pool(self):
        """The whole point of pooling. Floors 3, 4 and 6 had 216-320 combinations."""
        for floor in self.MOB_FLOORS:
            if floor == 5:
                continue                      # floor 5's quadrants supply the nouns
            tags = mg.FLOOR_MOB_TAGS[str(floor)]
            combos = (sum(len(mg.MOB_ADJ[t]) for t in tags)
                      * sum(len(mg.MOB_NOUN[t]) for t in tags))
            self.assertGreater(combos, 5000, f"floor {floor} can only make {combos} mobs")

    def test_a_floor_keeps_its_own_flavour(self):
        """The common pool dwarfs each habitat, so without weighting a rail floor
        would almost never field anything rail. These floors are meant to lead with
        their own habitat; floors 1-2 only season with theirs."""
        for floor, tag, low, high in ((3, "urban", 0.40, 0.80), (4, "rail", 0.40, 0.80),
                                      (6, "jungle", 0.40, 0.80), (1, "urban", 0.05, 0.40)):
            with self.subTest(floor=floor):
                rng = random.Random(99)
                habitat = sum(1 for _ in range(2000)
                              if mg.mob_words(rng, floor)[1] in mg.MOB_NOUN[tag])
                share = habitat / 2000
                self.assertTrue(low <= share <= high,
                                f"floor {floor} drew {share:.0%} {tag} nouns, "
                                f"wanted {low:.0%}-{high:.0%}")

    def test_unknown_floors_still_get_words(self):
        """A floor with no entry falls back rather than failing to build."""
        adj, noun = mg.mob_words(random.Random(1), 99)
        self.assertIn(noun, mg.MOB_NOUN["anywhere"])
        self.assertIn(adj, mg.MOB_ADJ["anywhere"])


class BossNameTest(unittest.TestCase):
    """A boss run should not keep introducing the same boss.

    Two name shapes used to split the whole game on a coin flip, drawing from 24
    first names and 44 titles, so a montage of 718 bosses fielded only 396 distinct
    names and heard "{first} the {title}" half the time. Worse, floors 1 and 2 share
    a generator and shared a seed with it, so the same seed handed back the same
    dungeon twice -- the same neighborhoods and the same 21 bosses, name for name."""

    @staticmethod
    def _bosses(fl):
        """Every boss on a floor, including the single floor 11 Marshal that hangs
        off the floor itself rather than off a cell."""
        out = []
        for attr in ("neighborhoods", "cells"):
            for item in getattr(fl, attr, []) or []:
                if getattr(item, "boss", None):
                    out.append(item.boss)
        for group in (getattr(fl, "borough_bosses", {}) or {},
                      getattr(fl, "city_bosses", {}) or {}):
            out += list(group.values())
        for attr in ("top_boss", "boss"):
            if getattr(fl, attr, None):
                out.append(getattr(fl, attr))
        return out

    @classmethod
    def setUpClass(cls):
        # A montage: every floor at a shared size, over several seeds. Markdown
        # only -- the maps are the slow part and no boss name is in them.
        cls.per_case = {}
        for seed in range(1, 9):
            for floor in mg.FLOORS:
                fl = mg.generate(floor, "large", seed, images=False).floor
                cls.per_case[(floor, seed)] = [b.name for b in cls._bosses(fl)]
        cls.all_names = [n for v in cls.per_case.values() for n in v]

    # -- within one floor ----------------------------------------------------

    def test_a_floor_never_repeats_a_boss_name(self):
        for (floor, seed), names in self.per_case.items():
            self.assertEqual(len(set(names)), len(names),
                             f"floor {floor} seed {seed} repeats a boss name")
        # The huge tier is where the old banks ran dry: 85 bosses against 24 first
        # names and 44 titles could not help but collide.
        for seed in (1, 77):
            names = [b.name for b in self._bosses(
                mg.generate(1, "huge", seed, images=False).floor)]
            self.assertGreater(len(names), 80)
            self.assertEqual(len(set(names)), len(names),
                             f"a huge floor 1 at seed {seed} repeats a boss name")

    def test_a_floor_never_recombines_a_first_name_or_a_title(self):
        """"Vexnia the Auditor" two rooms from "Vexnia the Landlord" reads as one
        boss with two entries, so a name or a title used once on a floor is spent."""
        firsts, titles = set(mg.BOSS_FIRST), sorted(mg.BOSS_TITLE, key=len, reverse=True)
        for (floor, seed), names in self.per_case.items():
            seen_first, seen_title = collections.Counter(), collections.Counter()
            for name in names:
                for word in name.replace(",", " ").replace('"', " ").split():
                    if word in firsts:
                        seen_first[word] += 1
                title = next((t for t in titles if name.endswith(t)), None)
                if title:
                    seen_title[title] += 1
            for bank, label in ((seen_first, "first name"), (seen_title, "title")):
                worst = bank.most_common(1)
                if worst and worst[0][1] > 1:
                    self.fail(f"floor {floor} seed {seed} uses the {label} "
                              f"{worst[0][0]!r} {worst[0][1]} times")

    # -- across floors and seeds ---------------------------------------------

    def test_two_floors_at_one_seed_are_not_the_same_dungeon(self):
        """Floors 1 and 2 are built by the same generator, floors 3 and 6 by
        another. The floor has to reach the rng stream, or one campaign seed
        describes both of a pair identically."""
        for a, b in ((1, 2), (3, 6)):
            for seed in (1, 77, 4242):
                one = mg.generate(a, "large", seed, images=False).floor
                two = mg.generate(b, "large", seed, images=False).floor
                # Bosses only, and strictly. The name space is in the millions, so
                # a single collision is evidence of a shared stream rather than
                # bad luck -- which is not true of the 225 settlement names, where
                # one floor collides with itself at an unrelated seed. Place names
                # are covered against a control in the next test.
                self.assertEqual({x.name for x in self._bosses(one)}
                                 & {x.name for x in self._bosses(two)}, set(),
                                 f"seed {seed}: floors {a} and {b} field the same bosses")

    @staticmethod
    def _places(fl) -> set:
        out = set()
        for attr in ("neighborhoods", "cells"):
            out |= {c.name for c in getattr(fl, attr, []) or [] if getattr(c, "name", None)}
        return out

    def test_no_floor_shares_a_stream_with_another(self):
        """Every generator used to start at random.Random(seed), so any two floors
        drawing on the same bank in the same order got the same values out of it.
        Checked against a control, because two floors overlapping on a 15-entry
        bank is arithmetic rather than a bug: a floor compared with *itself* at
        another seed is the most overlap a small bank can be blamed for."""
        for a in mg.FLOORS:
            for b in mg.FLOORS:
                if b <= a:
                    continue
                shared = control = 0
                for seed in (11, 4242):
                    fa = mg.generate(a, "medium", seed, images=False).floor
                    fb = mg.generate(b, "medium", seed, images=False).floor
                    other = mg.generate(a, "medium", seed + 9000, images=False).floor
                    names_a, names_b = self._names(fa), self._names(fb)
                    shared += len(names_a & names_b)
                    control += len(names_a & self._names(other))
                self.assertLessEqual(shared, control + 2,
                                     f"floors {a} and {b} at one seed share {shared} "
                                     f"generated names, against {control} for floor {a} "
                                     f"against itself at an unrelated seed")

    @classmethod
    def _names(cls, fl) -> set:
        """Generated proper nouns, which is where a shared stream shows. Loot and
        room features are deliberately left out: those banks are small enough that
        any two floors overlap on them whatever the seed."""
        out = cls._places(fl) | {b.name for b in cls._bosses(fl)}
        for attr in ("neighborhoods", "cells"):
            for c in getattr(fl, attr, []) or []:
                mob = getattr(c, "mob", None)
                if mob is not None:
                    out.add(getattr(mob, "name", str(mob)))
                for m in getattr(c, "mobs", []) or []:
                    out.add(getattr(m, "name", str(m)))
        return {n for n in out if n}

    def test_a_montage_does_not_run_out_of_names(self):
        counts = collections.Counter(self.all_names)
        distinct = len(counts) / len(self.all_names)
        self.assertGreater(distinct, 0.85,
                           f"only {distinct:.0%} of {len(self.all_names)} boss names "
                           f"across the montage are distinct")
        worst, hits = counts.most_common(1)[0]
        self.assertLessEqual(hits, 3, f"{worst!r} turns up {hits} times in one montage")

    def test_a_montage_draws_widely_from_the_banks(self):
        """Distinct full names are not the whole story. With 24 first names and 44
        titles every boss in a montage still came out of the same small hat --
        "Vexnia" 24 times and "the Understudy" 25 in 718 bosses -- and that is what
        a run of them sounds like, whether or not any two names matched."""
        firsts, titles = collections.Counter(), collections.Counter()
        known = set(mg.BOSS_FIRST)
        longest_first = sorted(mg.BOSS_TITLE, key=len, reverse=True)
        for name in self.all_names:
            for word in name.replace(",", " ").replace('"', " ").split():
                if word in known:
                    firsts[word] += 1
            title = next((t for t in longest_first if name.endswith(t)), None)
            if title:
                titles[title] += 1
        for bank, label, floor in ((firsts, "first names", 90), (titles, "titles", 90)):
            self.assertGreater(len(bank), floor,
                               f"a montage of {len(self.all_names)} bosses used only "
                               f"{len(bank)} different {label}")
            busiest, hits = bank.most_common(1)[0]
            share = hits / len(self.all_names)
            self.assertLess(share, 0.04,
                            f"{busiest!r} is on {share:.0%} of every boss in the montage")

    def test_no_one_shape_dominates(self):
        """The complaint was that the bosses sounded alike, not only that they
        shared names. Each shape leaves a mark that can be counted."""
        marks = {
            "nickname": lambda n: '"' in n,
            "a pair": lambda n: " and " in n,
            "The adj noun": lambda n: n.startswith("The "),
            "full name": lambda n: not n.startswith("The ") and '"' not in n
                                   and n.split()[-1] in set(mg.BOSS_SURNAME),
        }
        for label, hit in marks.items():
            share = sum(map(hit, self.all_names)) / len(self.all_names)
            self.assertGreater(share, 0.02, f"the {label} shape is effectively unused")
            self.assertLess(share, 0.5, f"the {label} shape is {share:.0%} of all names")

    def test_names_stay_short_enough_to_read(self):
        """Stacking a title onto an already multi-word mob produced things like
        "The Burning Goblin Bomb Bard the Non-Disclosure Agreement"."""
        longest = max(self.all_names, key=len)
        self.assertLessEqual(len(longest), mg.BossNamer.MAX_LEN,
                             f"{longest!r} is {len(longest)} characters")

    # -- the banks themselves ------------------------------------------------

    def test_every_shape_fills_without_a_missing_placeholder(self):
        """A typo in a template would otherwise surface as a KeyError mid-build, on
        whichever floor and seed happened to draw that shape."""
        parts = {"first": "A", "second": "B", "surname": "C", "nick": "D",
                 "title": "the E", "adj": "F", "noun": "G", "theme": "H"}
        for shape, weight in mg.BOSS_NAME_FORM:
            self.assertGreater(weight, 0, f"{shape!r} is weighted out of the deck")
            self.assertTrue(shape.format(**parts))
        for shape in mg.PARADE_BOSS_NAME:
            self.assertIn("{theme}", shape, f"{shape!r} drops the parade theme")
            self.assertTrue(shape.format(**parts))

    def test_the_parade_marshal_is_not_always_the_same(self):
        """Floor 11 fields one boss and used one shape, so the whole floor had as
        many possible boss names as it has themes."""
        names = {mg.generate(11, "medium", s, images=False).floor.boss.name
                 for s in range(25)}
        self.assertGreater(len(names), 20, f"25 seeds gave {len(names)} marshals")

    def test_a_pair_is_two_different_bosses(self):
        namer = mg.BossNamer(random.Random(3), mg.NBHD_ADJ)
        pairs = 0
        for _ in range(400):
            name = namer.name("Goblins")
            if " and " in name:
                pairs += 1
                left, right = name.split(" and ", 1)
                self.assertNotEqual(left.strip(), right.split(",")[0].strip())
        self.assertGreater(pairs, 5, "the pair shape never came up")


class LootBoxTest(unittest.TestCase):
    """Loot boxes: what a floor suggests, and what a box holds once opened.

    The two are separate on purpose. A floor names its boxes -- every boss's drop,
    every quest's and achievement's reward -- and rolls nothing; a LootRoller opens
    a box on demand, after a DM has decided what it is. Most checks here are about
    the parts that read wrong when they slip: effects on items that cannot carry
    them, power leaking up a tier, a low-tier item in a high-tier box, a box type
    turning up before its floor, and a tier that is not one of the six."""

    # Stated here rather than read from LOOT_BOXES["effect_kinds"]. Read from the
    # bank, the fit test approved whatever the bank said: a probe that let magic
    # items take worn effects again passed it. These are the design rules.
    NEVER = {
        "weapons": {"worn"},             # a sword does not silence footsteps
        "apparel": {"weapon"},           # a jacket does not deal damage on a hit
        "footwear": {"weapon"},
        "pet": {"weapon"},
        "magic": {"weapon", "worn"},     # a scroll is carried, not worn or swung
        "offworld": {"weapon"},
    }

    @classmethod
    def setUpClass(cls):
        cls.lb = mg.LOOT_BOXES
        cls.fx_kind = {e: k for tier in cls.lb["effects"].values() for e, k in tier}
        cls.fx_tier = {e: t for t, tier in cls.lb["effects"].items() for e, _ in tier}
        cls.item_pool, cls.item_band = {}, {}
        for pool, bank in cls.lb["items"].items():
            for band, items in (bank.items() if isinstance(bank, dict) else [(None, bank)]):
                for item in items:
                    cls.item_pool[item], cls.item_band[item] = pool, band
        # A spread of boxes: every rollable type at every tier, several times over.
        roller = mg.LootRoller(2024)
        # Fan boxes are the audience's call, one item and a vote, and have their
        # own tests below.
        types = [t for t in cls.lb["types"] + cls.lb["themed_types"]
                 if not t.get("special") and t["name"] != "Fan"]
        cls.opened = [roller.open(tier, t["name"])
                      for _ in range(6) for t in types for tier in mg.LOOT_BOX_TIERS]

    @staticmethod
    def _parse(line):
        """An item line back into (base item, [effects])."""
        body = re.sub(r"^\*\*.*?\*\*, ", "", line)
        base = body.split(" (")[0]
        effects = body[len(base) + 2:-1].split("; ") if " (" in body else []
        return base, effects

    # -- the floor suggests, and rolls nothing -----------------------------------

    def test_every_floor_has_the_section_once(self):
        for floor in mg.FLOORS:
            md = mg.generate(floor, "small", 11, images=False).markdown
            self.assertEqual(md.count("## Loot Boxes"), 1,
                             f"floor {floor} carries the loot section "
                             f"{md.count('## Loot Boxes')} times")
            self.assertIn("### Opening a box", md)
            self.assertIn("--open-box", md)
            self.assertNotIn("Box tiers, lowest to highest", md,
                             "the old one-line section came back")

    def test_a_floor_rolls_no_box_contents(self):
        """Decoupled means the write-up holds suggestions only. If an enchantment
        turns up in a floor's loot section, something is rolling boxes again."""
        effects = set(self.fx_tier)
        for floor in mg.FLOORS:
            md = mg.generate(floor, "medium", 4242, images=False).markdown
            section = md[md.index("## Loot Boxes"):md.index("## Crawler Stats")]
            self.assertNotIn("Ready to hand out", section)
            leaked = [e for e in effects if e in section]
            self.assertEqual(leaked, [], f"floor {floor} rolled contents: {leaked[:3]}")

    def test_rolling_boxes_never_touches_a_floor(self):
        """A roller has no floor to reach. Opening a hundred boxes between two
        generations of the same floor must leave every byte of it alone."""
        before = mg.generate(1, "medium", 4242)
        roller = mg.LootRoller(5)
        for _ in range(100):
            roller.open("Gold", "Boss")
        after = mg.generate(1, "medium", 4242)
        self.assertEqual(before.markdown, after.markdown)
        self.assertEqual([s for _, s in before.svgs], [s for _, s in after.svgs])

    def test_types_arrive_on_their_floor(self):
        """Sponsors start on Floor 4, so Benefactor boxes do; the leaderboard
        starts there too, so Bounty boxes do; Venison needs a ranked crawler to
        survive a floor, so it starts a floor later."""
        def table_types(md):
            sec = md[md.index("| Box | Earned for |"):md.index("### Opening a box")]
            sec = sec.split("### What this floor hands out")[0]
            return {ln.split("|")[1].strip() for ln in sec.splitlines()
                    if ln.startswith("| ") and "---" not in ln} - {"Box"}
        for floor in mg.FLOORS:
            md = mg.generate(floor, "small", 11, images=False).markdown
            listed = table_types(md)
            for t in self.lb["types"]:
                if t["from_floor"] <= floor:
                    self.assertIn(t["name"], listed, f"floor {floor} lost {t['name']}")
                else:
                    self.assertNotIn(t["name"], listed,
                                     f"{t['name']} boxes listed on floor {floor}, "
                                     f"before floor {t['from_floor']}")
        self.assertEqual(next(t for t in self.lb["types"]
                              if t["name"] == "Benefactor")["from_floor"], 4)

    def test_every_boss_names_its_drop(self):
        for floor in (1, 2, 3, 5, 6, 11):
            res = mg.generate(floor, "medium", 4242, images=False)
            md, fl = res.markdown, res.floor
            # Counted independently of mg.floor_bosses, which the suggestions use:
            # floor 5's bosses are the castle rulers, one per quadrant, and the
            # guardians some castles keep besides.
            bosses = BossNameTest._bosses(fl)
            for q in getattr(fl, "quadrants", []) or []:
                bosses += [q.castle.boss] + q.castle.guardians
            self.assertTrue(bosses, f"floor {floor} has no bosses to check")
            drops = [ln for ln in md.splitlines() if "  - Drops: a " in ln]
            self.assertEqual(len(drops), len(bosses),
                             f"floor {floor} has {len(bosses)} bosses and "
                             f"{len(drops)} drop lines")

    def test_the_suggestion_table_counts_every_named_box(self):
        """Every box the write-up names is in the table, and nothing else is."""
        for floor in (1, 3, 6, 11):
            md = mg.generate(floor, "large" if floor != 11 else "medium", 4242,
                             images=False).markdown
            start = md.index("### What this floor hands out")
            section = md[start:md.index("###", start + 3)]     # to the next heading
            rows = [ln for ln in section.splitlines()
                    if ln.startswith("| ") and "---" not in ln and "How many" not in ln]
            listed = sum(int(r.split("|")[2]) for r in rows)
            drops = sum(1 for ln in md.splitlines() if "  - Drops: a " in ln)
            self.assertGreaterEqual(listed, drops,
                                    f"floor {floor}: {drops} boss drops, {listed} in table")
            self.assertEqual(listed, len(mg.floor_box_suggestions(
                mg.generate(floor, "large" if floor != 11 else "medium", 4242,
                            images=False).floor)))

    def test_every_suggestion_can_be_pasted_back_in(self):
        """The point of the split: whatever a floor names, a DM can hand to the
        roller as written. Every suggestion's label must parse to itself."""
        for floor in mg.FLOORS:
            fl = mg.generate(floor, "medium", 4242, images=False).floor
            for sg in mg.floor_box_suggestions(fl):
                tier, box_type = mg.parse_box(f"a {sg.label}")
                self.assertEqual((tier, box_type["name"]), (sg.tier, sg.box_type),
                                 f"floor {floor}: {sg.label!r} parses as "
                                 f"{tier} {box_type['name']}")
                self.assertFalse(box_type.get("unknown"),
                                 f"floor {floor} suggests a {sg.label}, which the "
                                 f"roller does not know and would open as generic")

    def test_parse_reads_a_box_the_ways_a_dm_writes_one(self):
        for text in ("a Silver Boss Box", "Silver Boss", "silver boss box",
                     "  A SILVER BOSS BOX.  ", "the Silver Boss Box"):
            tier, t = mg.parse_box(text)
            self.assertEqual((tier, t["name"]), ("Silver", "Boss"), text)
        tier, t = mg.parse_box("Platinum Lucky Bastard")
        self.assertEqual((tier, t["name"]), ("Platinum", "Lucky Bastard"))
        for bad in ("Boss", "Shiny Boss", "Gold", ""):
            with self.assertRaises(mg.MapgenError, msg=bad):
                mg.parse_box(bad)

    # -- boss drops ---------------------------------------------------------------

    def test_boss_drops_climb_with_tier_and_depth(self):
        tiers = mg.LOOT_BOX_TIERS
        rank = lambda box: tiers.index(box.split()[0])
        for floor in mg.FLOORS:
            ladder = [rank(mg.boss_box(t, floor))
                      for t in ("neighborhood", "borough", "city", "top")]
            self.assertEqual(ladder, sorted(ladder),
                             f"floor {floor}: a bigger boss drops a smaller box")
        self.assertGreater(rank(mg.boss_box("neighborhood", 3)),
                           rank(mg.boss_box("neighborhood", 1)),
                           "a floor 3 neighborhood boss should out-drop floor 1's")
        self.assertEqual(mg.boss_box("neighborhood", 1), "Bronze Boss Box",
                         "the books' first neighborhood boss drops Bronze")
        for floor in mg.FLOORS:
            for tier in self.lb["boss_box"]["base"]:
                self.assertNotIn("Celestial", mg.boss_box(tier, floor),
                                 f"a {tier} boss on floor {floor} drops Celestial")

    # -- what is in a box ------------------------------------------------------

    def test_effects_fit_the_item_they_are_on(self):
        """A leather jacket that "deals extra damage to undead", or a spell scroll
        that "silences its owner's footsteps", was what the first draft produced."""
        checked = 0
        for box in self.opened:
            for line in box.items:
                base, effects = self._parse(line)
                barred = self.NEVER.get(self.item_pool[base], set())
                for e in effects:
                    checked += 1
                    self.assertNotIn(self.fx_kind[e], barred,
                                     f"{box.label}: {base} cannot carry {e!r}")
        # Only headline items are enchanted now, so there are fewer to check.
        self.assertGreater(checked, 500)

    def test_every_enchantable_pool_has_a_rule(self):
        """A pool added to the bank without a line in NEVER would be checked
        against nothing at all."""
        for pool in self.lb["enchantable"]:
            self.assertIn(pool, self.NEVER, f"no fit rule for the {pool!r} pool")

    def test_no_celestial_power_outside_a_celestial_box(self):
        """The first draft let a Gold Benefactor box open at Celestial, with every
        item carrying three world-breaking effects."""
        for box in self.opened:
            if box.opened_at == "Celestial":
                continue
            for line in box.items:
                for e in self._parse(line)[1]:
                    self.assertNotEqual(self.fx_tier[e], "Celestial",
                                        f"{box.label} carries {e!r}")

    # The house rule, stated here rather than read from LOOT_BOXES["contents"].
    # One item at the box's own tier; every other item lesser, its tier rolled:
    #   Celestial  3 more, each Gold to Legendary -- never a second Celestial
    #   Legendary  2 more, each Silver to Platinum -- never above or equal to it
    #   Gold       4 more, each Bronze or Silver
    #   Silver     3 more, Bronze
    #   Bronze     3 in all, Bronze
    # Platinum was left out of the rule: 3 more, each Bronze to Gold, between
    # Gold's four and Legendary's two and, like the rest, at most three tiers down.
    ITEMS = {"Bronze": 3, "Silver": 4, "Gold": 5, "Platinum": 4, "Legendary": 3,
             "Celestial": 4}
    LESSER = {"Bronze": {"Bronze"}, "Silver": {"Bronze"}, "Gold": {"Bronze", "Silver"},
              "Platinum": {"Bronze", "Silver", "Gold"},
              "Legendary": {"Silver", "Gold", "Platinum"},
              "Celestial": {"Gold", "Platinum", "Legendary"}}

    def test_a_box_holds_exactly_its_tiers_count(self):
        for box in self.opened:
            self.assertEqual(len(box.items), self.ITEMS[box.opened_at],
                             f"{box.label} (opened at {box.opened_at}) holds "
                             f"{len(box.items)} items")
            self.assertEqual(len(box.item_tiers), len(box.items))

    def test_one_item_at_the_boxs_tier_and_the_rest_rolled_lower(self):
        """A Celestial Weapon box used to hold four overpowered weapons: one at
        Celestial and three at Legendary. Now one item is at the box's tier and
        every other one rolls its tier from the box's lesser range."""
        for box in self.opened:
            self.assertEqual(box.item_tiers[0], box.opened_at,
                             f"{box.label}: the first item is {box.item_tiers[0]}")
            for t in box.item_tiers[1:]:
                self.assertIn(t, self.LESSER[box.opened_at],
                              f"{box.label}: a lesser item rolled {t}")
            named = [line for line in box.items if line.startswith("**")]
            self.assertLessEqual(len(named), 1, f"{box.label} names {len(named)} items")
            if named:
                self.assertEqual(named[0], box.items[0], "only the headline is named")

    def test_every_item_carries_its_own_tiers_power(self):
        """The tier each item says it rolled is the tier its enchantments are from:
        a Platinum lesser item in a Celestial box carries Platinum effects, two of
        them, and a Bronze one carries none."""
        per_item = {"Bronze": 0, "Silver": 1, "Gold": 1, "Platinum": 2, "Legendary": 2,
                    "Celestial": 3}
        checked = 0
        for box in self.opened:
            for tier, line in zip(box.item_tiers, box.items):
                base, effects = self._parse(line)
                if self.item_pool[base] not in self.lb["enchantable"]:
                    self.assertEqual(effects, [])
                    continue
                checked += 1
                self.assertEqual(len(effects), per_item[tier],
                                 f"{box.label}: a {tier} {base} carries {effects}")
                for e in effects:
                    self.assertEqual(self.fx_tier[e], tier,
                                     f"{box.label}: a {tier} {base} carries {e!r}")
        self.assertGreater(checked, 500)

    def test_lesser_tiers_roll_across_their_whole_range(self):
        """A roll, not a fixed step: across many boxes every tier a range allows
        comes up, and over-weighting any one of them would show here."""
        roller = mg.LootRoller(77)
        for tier, allowed in self.LESSER.items():
            seen = collections.Counter()
            for _ in range(150):
                seen.update(roller.open(tier, "Boss").item_tiers[1:])
            self.assertEqual(set(seen), allowed, f"{tier} lesser tiers: {dict(seen)}")
            if len(allowed) > 1:
                share = min(seen.values()) / sum(seen.values())
                self.assertGreater(share, 0.6 / len(allowed),
                                   f"{tier} lesser tiers are lopsided: {dict(seen)}")

    def test_a_celestial_weapon_box_is_one_god_tier_weapon(self):
        """The case the rule was written for: four items, one of them a Celestial
        weapon, the other three Gold to Legendary and mostly not weapons."""
        weapons = set(self.lb["items"]["weapons"])
        for seed in range(8):
            box = mg.LootRoller(seed).open("Celestial", "Weapon")
            self.assertEqual(len(box.items), 4)
            self.assertIn(self._parse(box.items[0])[0], weapons, "the main item is a weapon")
            self.assertEqual(box.item_tiers.count("Celestial"), 1, box.markdown())
            celestial = [l for l in box.items
                         if any(self.fx_tier[e] == "Celestial" for e in self._parse(l)[1])]
            self.assertEqual(len(celestial), 1, f"seed {seed}: {box.markdown()}")
            self.assertTrue(celestial[0].startswith("**"), "the god-tier one is named")
            self.assertTrue(set(box.item_tiers[1:]) <= {"Gold", "Platinum", "Legendary"})

    def test_the_line_reads_down_the_tiers(self):
        """Grouped under the tier each item rolled, best first, because a plain
        potion or tool says nothing about its own tier."""
        order = mg.LOOT_BOX_TIERS
        for box in self.opened[:200]:
            line = box.markdown()
            shown = [t for t in reversed(order) if f" {t}: " in line or f"— {t}: " in line]
            self.assertEqual(shown, sorted(set(box.item_tiers), key=order.index,
                                           reverse=True), line)
            ranks = [order.index(t) for t in box.item_tiers]
            self.assertEqual(ranks, sorted(ranks, reverse=True), line)

    def test_plain_items_follow_their_slot(self):
        """Potions, tools, explosives and oddities take no enchantment, so they come
        in bands, chosen by the tier the item rolled: a Gold Sapper's box leads with
        mid-band kit, a Legendary lesser item in a Celestial box is high-band."""
        bands = mg.LOOT_BANDS
        checked = 0
        for box in self.opened:
            for tier, line in zip(box.item_tiers, box.items):
                base, _ = self._parse(line)
                band = self.item_band[base]
                if band is None:
                    continue
                checked += 1
                self.assertEqual(band, bands[tier],
                                 f"{box.label}: {base!r} is a {band} item in a "
                                 f"{tier} slot")
        self.assertGreater(checked, 300)

    # -- gold ------------------------------------------------------------------

    # (1-10) x Floor ^ Tier, with Bronze counting as 1. Stated here, not read from
    # the bank, so a change to the formula has to be made in both places.
    POWER = {"Bronze": 1, "Silver": 2, "Gold": 3, "Platinum": 4, "Legendary": 5,
             "Celestial": 6}

    def test_floor_1_boxes_hold_no_gold(self):
        roller = mg.LootRoller(1)
        for tier in mg.LOOT_BOX_TIERS:
            box = roller.open(tier, "Boss", floor=1)
            self.assertEqual(box.gold, 0, f"a Floor 1 {box.label} holds gold")
            self.assertNotIn(" gold**", box.markdown())

    def test_gold_is_one_to_ten_times_floor_to_the_tier(self):
        roller = mg.LootRoller(2)
        for floor in (2, 3, 6, 9, 11):
            for tier in mg.LOOT_BOX_TIERS:
                scale = floor ** self.POWER[tier]
                seen = set()
                for _ in range(40):
                    box = roller.open(tier, "Adventurer", floor=floor)
                    self.assertEqual(box.gold % scale, 0,
                                     f"{box.gold} is not a multiple of {floor}^{self.POWER[tier]}")
                    self.assertTrue(1 <= box.gold // scale <= 10,
                                    f"Floor {floor} {tier}: {box.gold} is outside 1-10 x {scale}")
                    seen.add(box.gold // scale)
                self.assertGreater(len(seen), 5, "the 1-10 roll is not varying")
                self.assertIn(f"**{box.gold:,} gold**", box.markdown())

    def test_a_benefactor_box_pays_gold_at_the_tier_it_opens_at(self):
        box = mg.LootRoller(4).open("Bronze", "Benefactor", floor=5)
        self.assertEqual(box.opened_at, "Platinum")
        self.assertEqual(box.gold % 5 ** self.POWER["Platinum"], 0)
        self.assertGreaterEqual(box.gold, 5 ** self.POWER["Platinum"])

    def test_a_bounty_box_is_its_bounty_not_a_roll(self):
        for name in ("Bounty", "Venison"):
            box = mg.LootRoller(1).open("Legendary", name, floor=9)
            self.assertEqual(box.gold, 0, f"a {name} box added rolled gold to the bounty")

    def test_the_floor_table_shows_that_floors_gold(self):
        md = mg.generate(6, "small", 4242, images=False).markdown
        self.assertIn("| Gold on Floor 6 |", md)
        self.assertIn(f"| Celestial | 4 | {6 ** 6:,}–{10 * 6 ** 6:,} |", md)
        self.assertIn('--open-box "a Silver Boss Box" --floor 6', md)
        md1 = mg.generate(1, "small", 4242, images=False).markdown
        self.assertNotIn("Gold on Floor", md1)
        self.assertIn("Boxes hold no gold until Floor 2.", md1)

    def test_a_themed_box_leads_with_what_its_name_promises(self):
        """A Shoe box -- which a floor 1 achievement already awards -- leads with
        shoes. What sits beside them follows the same split as every other box."""
        roller = mg.LootRoller(8)
        footwear = set(self.lb["items"]["footwear"])
        for tier in mg.LOOT_BOX_TIERS:
            box = roller.open(tier, "Shoe")
            self.assertIn(self._parse(box.items[0])[0], footwear, box.markdown())

    # -- what the lesser items are ---------------------------------------------

    # The house rule, stated here rather than read from LOOT_BOXES["secondary"]:
    # each lesser item is the main item's own kind 15% of the time, another piece
    # of equipment (armor, accessories, weapons) 35%, a consumable 50%.
    SPLIT = {"same": 0.15, "equip": 0.35, "consumable": 0.50}
    EQUIP = {"weapons", "apparel", "footwear"}
    CONSUMABLE = {"consumables"}

    def _kind(self, main_pool, line):
        pool = self.item_pool[self._parse(line)[0]]
        if pool == main_pool:
            return "same"
        if pool in self.EQUIP:
            return "equip"
        if pool in self.CONSUMABLE:
            return "consumable"
        return f"other ({pool})"

    def test_lesser_items_split_fifteen_thirty_five_fifty(self):
        """Without this a box was one great thing and a pile to pawn. Checked for a
        box whose main item is equipment, one whose main item is not, and one whose
        main item is itself a consumable."""
        for tier, kind in (("Gold", "Weapon"), ("Legendary", "Boss"), ("Gold", "Quest"),
                           ("Platinum", "Survivor's")):
            roller = mg.LootRoller(31)
            seen = collections.Counter()
            for _ in range(1200):
                box = roller.open(tier, kind)
                main = self.item_pool[self._parse(box.items[0])[0]]
                seen.update(self._kind(main, l) for l in box.items[1:])
            total = sum(seen.values())
            others = [k for k in seen if k.startswith("other")]
            self.assertEqual(others, [], f"{tier} {kind}: lesser items from {others}")
            for k, want in self.SPLIT.items():
                got = seen[k] / total
                if kind == "Survivor's" and k != "equip":
                    continue        # its main item may itself be a consumable
                self.assertAlmostEqual(got, want, delta=0.04,
                                       msg=f"{tier} {kind}: {k} is {got:.0%}, want {want:.0%}")

    def test_a_weapon_box_reaches_another_weapon_only_through_the_fifteen(self):
        """Equipment leaves out the main item's own pool. Counted as equipment too,
        a Weapon box's lesser items would be weapons about 27% of the time."""
        roller = mg.LootRoller(5)
        weapons = set(self.lb["items"]["weapons"])
        lesser = [l for _ in range(1500) for l in roller.open("Gold", "Weapon").items[1:]]
        share = sum(self._parse(l)[0] in weapons for l in lesser) / len(lesser)
        self.assertAlmostEqual(share, 0.15, delta=0.03,
                               msg=f"{share:.0%} of a Weapon box's lesser items are weapons")

    def test_an_unknown_type_still_opens(self):
        """Achievements name their own boxes after whatever earned them. A name the
        bank does not know opens from the Adventurer pools and says so."""
        box = mg.LootRoller(1).open_text("Gold Podiatrist")
        self.assertEqual(box.label, "Gold Podiatrist Box")
        self.assertTrue(box.items)
        self.assertIn("Adventurer pools", box.note)

    def test_special_boxes_hold_what_they_hold(self):
        for name in ("Bounty", "Venison"):
            box = mg.LootRoller(1).open("Legendary", name)
            self.assertEqual(len(box.items), 1)
            self.assertIn("bounty", box.items[0])

    def test_a_bronze_benefactor_box_beats_a_gold_adventurer_box(self):
        """Straight from the books, and the reason Benefactor boxes open above
        their label."""
        tiers = mg.LOOT_BOX_TIERS
        for seed in range(5):
            roller = mg.LootRoller(seed)
            benefactor = roller.open("Bronze", "Benefactor")
            adventurer = roller.open("Gold", "Adventurer")
            self.assertGreater(tiers.index(benefactor.opened_at),
                               tiers.index(adventurer.opened_at))
            best = lambda box: max(tiers.index(self.fx_tier[e]) for line in box.items
                                   for e in self._parse(line)[1])
            self.assertGreater(best(benefactor), best(adventurer))

    def test_the_benefactor_cap_limits_promotion_not_the_box(self):
        """Capping the promotion at Legendary once demoted a Celestial Benefactor
        box to Legendary."""
        box = mg.LootRoller(9).open("Celestial", "Benefactor")
        self.assertEqual(box.opened_at, "Celestial")
        effects = self._parse(box.items[0])[1]
        self.assertTrue(effects and all(self.fx_tier[e] == "Celestial" for e in effects))
        self.assertEqual(mg.LootRoller(9).open("Gold", "Benefactor").opened_at, "Legendary")

    # -- volume: boxes are the most-generated thing in the project -------------

    # The floor under each bank, stated here rather than read from it -- a test
    # that took the bank's own size let a probe shrink weapons back to 16 and
    # pass. Sized against measured volume: a large Floor 1 names about 37 boxes,
    # a huge one about 100, and a DM opens them one after another.
    MIN_POOL = {"weapons": 45, "apparel": 45, "magic": 35, "offworld": 25, "pet": 25,
                "footwear": 12}
    MIN_BAND = 8
    MIN_EFFECTS = 20
    # Half of every lesser item is a consumable, and early floors' lesser items are
    # mostly Bronze or Silver, so the low band carries the most: at 20 it put the
    # same ration pack in six boxes on one huge floor.
    MIN_CONSUMABLES = {"low": 50, "mid": 35, "high": 25}

    def test_the_banks_stay_big(self):
        for pool, floor in self.MIN_POOL.items():
            self.assertGreaterEqual(len(self.lb["items"][pool]), floor,
                                    f"the {pool} pool shrank below {floor}")
        for band, floor in self.MIN_CONSUMABLES.items():
            self.assertGreaterEqual(len(self.lb["items"]["consumables"][band]), floor,
                                    f"consumables/{band} shrank below {floor}")
        for pool, bank in self.lb["items"].items():
            if isinstance(bank, dict):
                for band, items in bank.items():
                    self.assertGreaterEqual(len(items), self.MIN_BAND,
                                            f"{pool}/{band} shrank below {self.MIN_BAND}")
        for tier, effects in self.lb["effects"].items():
            self.assertGreaterEqual(len(effects), self.MIN_EFFECTS,
                                    f"{tier} enchantments shrank below {self.MIN_EFFECTS}")

    def test_weapon_boxes_in_a_row_repeat_nothing_until_the_pool_is_spent(self):
        """One roller holds its decks, so the CLI's --count and an app session do
        not repeat an item until the pool runs out. Before the banks grew, a
        Weapon box repeated its first item by the eighth box.

        Counted in weapons, not boxes: how many a box holds is a house rule that
        changes, and a Gold box went from two weapons to five."""
        floor = self.MIN_POOL["weapons"]
        weapons = set(self.lb["items"]["weapons"])
        for seed in (3, 4, 5):
            roller = mg.LootRoller(seed)
            seen = []
            while len(seen) < floor:
                seen += [b for b in (self._parse(l)[0] for l in
                                     roller.open("Gold", "Weapon").items) if b in weapons]
            seen = seen[:floor]
            self.assertEqual(len(seen), len(set(seen)),
                             f"seed {seed}: a weapon came round twice in the first "
                             f"{floor} drawn")

    def test_the_banks_are_big_enough_for_a_whole_floor(self):
        """Every box a large Floor 1 names, opened in one session, without a repeat.
        A huge floor names about a hundred boxes; the banks are not sized for
        that, and repeats are allowed there, but not clumped."""
        fl = mg.generate(1, "large", 4242, images=False).floor
        roller = mg.LootRoller(9)
        bases = [self._parse(l)[0] for sg in mg.floor_box_suggestions(fl)
                 for l in roller.open(sg.tier, sg.box_type).items]
        self.assertGreater(len(bases), 40)
        self.assertEqual(len(bases), len(set(bases)),
                         "a large floor's boxes repeat an item within one session")
        fl = mg.generate(1, "huge", 77, images=False).floor
        roller = mg.LootRoller(9)
        counts = collections.Counter(self._parse(l)[0] for sg in mg.floor_box_suggestions(fl)
                                     for l in roller.open(sg.tier, sg.box_type).items)
        self.assertLessEqual(max(counts.values()), 3,
                             f"a huge floor's boxes clump: {counts.most_common(2)}")

    def test_a_seeded_roller_replays_exactly(self):
        def run(seed):
            r = mg.LootRoller(seed)
            return [r.open(t, k).markdown() for t, k in
                    (("Gold", "Boss"), ("Bronze", "Pet"), ("Legendary", "Weapon"))]
        self.assertEqual(run(42), run(42))
        self.assertNotEqual(run(42), run(43))

    # -- canon -----------------------------------------------------------------

    def test_every_named_box_uses_a_canon_tier(self):
        """"Iron Quest Box" shipped in the quest rewards and is not one of the six.
        Checked across every word bank and every floor's output, so the next one
        is caught wherever it is written."""
        pattern = re.compile(r"\b([A-Z][a-z]+) [A-Z][\w']+(?: [A-Z][\w']+)? Box\b")
        texts = []
        for path in glob.glob(os.path.join(os.path.dirname(os.path.dirname(
                os.path.abspath(__file__))), "data", "*.json")):
            with open(path, encoding="utf-8") as f:
                texts.append(f.read())
        texts += [mg.generate(f, "medium", 4242, images=False).markdown
                  for f in mg.FLOORS]
        found = 0
        for text in texts:
            for m in pattern.finditer(text):
                found += 1
                self.assertIn(m.group(1), mg.LOOT_BOX_TIERS,
                              f"{m.group(0)!r} names a tier that is not one of the six")
        self.assertGreater(found, 50, "the pattern stopped matching anything")


class BenefactorBoxTest(unittest.TestCase):
    """A sponsor can see what the crawler is about to face. A Benefactor box the
    DM prepares for a threat leads with a counter worked into its main item, spends
    every lesser item on the same threat, and carries a note from the sponsor
    hinting at it. Unprepared, it is the ordinary Benefactor box."""

    @classmethod
    def setUpClass(cls):
        cls.ben = mg.LOOT_BOXES["benefactor"]
        cls.bands = mg.LOOT_BANDS

    def _counter_band(self, threat, item):
        for band, items in self.ben["threats"][threat]["items"].items():
            if item in items:
                return band
        return None

    def test_every_lesser_item_counters_the_threat_at_its_own_tier(self):
        roller = mg.LootRoller(12)
        for threat in mg.benefactor_threats():
            for tier in mg.LOOT_BOX_TIERS:
                box = roller.open(tier, "Benefactor", 4, threat=threat)
                self.assertEqual(box.threat, threat)
                for t, item in zip(box.item_tiers[1:], box.items[1:]):
                    band = self._counter_band(threat, item)
                    self.assertIsNotNone(band, f"{box.label} for {threat}: {item!r} is "
                                               f"not a counter to it")
                    self.assertEqual(band, self.bands[t],
                                     f"{box.label} for {threat}: a {t} slot holds a {band} counter")

    def test_the_main_item_carries_the_threats_counter(self):
        roller = mg.LootRoller(13)
        for threat in mg.benefactor_threats():
            for tier in ("Bronze", "Gold", "Celestial"):
                box = roller.open(tier, "Benefactor", 4, threat=threat)
                band = self.bands[box.opened_at]
                counters = self.ben["threats"][threat]["effects"][band]
                self.assertTrue(any(c in box.items[0] for c in counters),
                                f"{box.label} for {threat}: {box.items[0]}")

    def test_the_counter_takes_a_slot_rather_than_adding_one(self):
        """A prepared main item carries exactly as many enchantments as any other
        item of its tier; the counter replaces one of them. Added on top, a
        Platinum main item would carry three."""
        per_item = {"Platinum": 2, "Legendary": 2, "Celestial": 3}
        roller = mg.LootRoller(16)
        for threat in mg.benefactor_threats():
            for tier in ("Bronze", "Silver", "Celestial"):
                box = roller.open(tier, "Benefactor", 4, threat=threat)
                head = re.sub(r"^\*\*.*?\*\*, ", "", box.items[0])
                if " (" not in head:
                    continue                       # a plain main item has no slots
                effects = head[head.index(" (") + 2:-1].split("; ")
                self.assertEqual(len(effects), per_item[box.opened_at],
                                 f"{box.label} for {threat}: {box.items[0]}")

    def test_the_sponsor_hints_and_signs_it(self):
        roller = mg.LootRoller(14)
        for threat in mg.benefactor_threats():
            box = roller.open("Silver", "Benefactor", 4, threat=threat)
            self.assertTrue(any(f'"{n}"' in box.sponsor_note
                                for n in self.ben["threats"][threat]["notes"]), box.sponsor_note)
            self.assertTrue(any(f"From {sp}:" in box.sponsor_note for sp in self.ben["sponsors"]))
            self.assertTrue(box.markdown().endswith(box.sponsor_note), box.markdown())
            self.assertIn(f"prepared for {self.ben['threats'][threat]['label']}", box.markdown())

    def test_unprepared_it_is_the_ordinary_benefactor_box(self):
        """No counters, the usual 15/35/50 lesser items, and a sponsor's compliments."""
        every_counter = {i for t in self.ben["threats"].values()
                         for band in t["items"].values() for i in band}
        roller = mg.LootRoller(15)
        for _ in range(60):
            box = roller.open("Gold", "Benefactor", 4)
            self.assertEqual(box.threat, "")
            self.assertFalse(set(box.items) & every_counter, box.markdown())
            self.assertTrue(any(f'"{n}"' in box.sponsor_note
                                for n in self.ben["untargeted_notes"]))

    def test_a_threat_can_be_named_by_key_or_label(self):
        self.assertEqual(mg.find_threat("Fire"), "fire")
        self.assertEqual(mg.find_threat("the undead"), "undead")
        self.assertEqual(mg.find_threat("  SPELLCASTERS "), "casters")
        with self.assertRaises(mg.MapgenError):
            mg.find_threat("lava")

    def test_only_a_benefactor_box_is_prepared(self):
        box = mg.LootRoller(1).open("Gold", "Boss", 4, threat="fire")
        self.assertEqual(box.threat, "")
        self.assertEqual(box.sponsor_note, "")

    # A floor under each threat's stock, stated here rather than read from it.
    def test_every_threat_is_stocked(self):
        self.assertGreaterEqual(len(mg.benefactor_threats()), 12)
        self.assertGreaterEqual(len(self.ben["sponsors"]), 20)
        for key, t in self.ben["threats"].items():
            for band in ("low", "mid", "high"):
                self.assertGreaterEqual(len(t["items"][band]), 4, f"{key}/{band} items")
                self.assertGreaterEqual(len(t["effects"][band]), 1, f"{key}/{band} effects")
            self.assertGreaterEqual(len(t["notes"]), 3, f"{key} notes")


class ThreatSuggestionTest(unittest.TestCase):
    """From Floor 4, where sponsors start, each floor suggests what a Benefactor
    box could be prepared for, read from the floor's own bosses, mobs and hazards.
    It suggests; the DM picks. The risks are a floor reporting threats that are
    not on it, and the shared sections drowning out the ones that are."""

    def test_the_ghost_floor_is_about_the_undead(self):
        """Floor 8 is Ghosts of Earth. If the scan cannot see that, it sees nothing."""
        for seed in range(1, 6):
            md = mg.generate(8, "medium", seed, images=False).markdown
            top = mg.threat_suggestions(mg.floor_body(md))
            self.assertTrue(top, f"floor 8 seed {seed} suggests nothing")
            self.assertEqual(top[0].threat, "undead", f"floor 8 seed {seed}: {top}")

    def test_only_the_floors_own_text_counts(self):
        """Every floor carries the loot rules, which name all twelve threats, the
        stat rules and the crawler roster. None of that is about this floor."""
        body = "- Mob: Spore Hounds\n- Flora: spore clouds and a slow disease debuff\n"
        shared = ("\n## Other Crawlers\n- a team of fire mages, burning everything\n"
                  "\n## Loot Boxes\nfire, cold, poison, undead, water, darkness\n"
                  "\n## Crawler Stats\nPoison, disease, cold, heat are all Constitution\n")
        found = {t.threat for t in mg.threat_suggestions(mg.floor_body(body + shared))}
        self.assertEqual(found, {"poison"})
        for floor in mg.FLOORS:
            md = mg.generate(floor, "small", 4242, images=False).markdown
            body = mg.floor_body(md)
            for head in ("## Other Crawlers", "## Loot Boxes", "## Crawler Stats",
                         "## Achievements"):
                self.assertNotIn(head, body, f"floor {floor} body still holds {head}")

    def test_one_stray_word_is_not_a_theme(self):
        self.assertEqual(mg.threat_suggestions("- A brazier gives off a little fire.\n"), [])
        two = "- A brazier gives off fire.\n- The boss breathes flames.\n"
        self.assertEqual([t.threat for t in mg.threat_suggestions(two)], ["fire"])

    def test_signs_of_more_than_one_word_still_count(self):
        """Words are looked up one at a time, so a sign with a space or a hyphen in
        it needs its own pass. Without it these read as nothing at all."""
        plates = "- A pressure plate by the door.\n- Another pressure plate under the rug.\n"
        self.assertEqual([t.threat for t in mg.threat_suggestions(plates)], ["traps"])
        black = "- The tunnel goes pitch-black.\n- Pitch-black again past the bend.\n"
        self.assertEqual([t.threat for t in mg.threat_suggestions(black)], ["darkness"])

    def test_a_hyphen_still_splits_words(self):
        """The old pattern split on \\b, so "Rot-Touched" yielded "rot". Splitting
        on whole words must keep doing that."""
        text = "- Janitor mob: Rot-Touched Ursines.\n- Their bite leaves rot behind.\n"
        self.assertEqual([t.threat for t in mg.threat_suggestions(text)], ["poison"])

    def test_names_do_not_count(self):
        """A warlord called Ember is not a fire hazard; a boss called The Burning
        Goblin is a name. A mob that is literally made of fire still is."""
        names = "- Warlord: Peregrine Ember\n- Neighborhood Boss: The Burning Goblin\n"
        self.assertEqual(mg.threat_suggestions(names), [])
        real = "- Mob: Fire Changelings\n- They burn whatever they touch.\n"
        self.assertEqual([t.threat for t in mg.threat_suggestions(real)], ["fire"])

    # Phrases measured as false signals, stated here so the words that caused them
    # cannot quietly go back into the sign lists.
    FALSE_SIGNALS = [
        "Segment 1: rival pit lane", "Segment 4: rival pit lane",
        "After dark they go quiet and stalk.", "At night they go quiet after dark.",
        "Blind, but hunt by sound.", "Blind, but they hunt by smell.",
        "No magical repair, no consumable refresh.", "No magical healing between heats.",
        "A dead end with a draft.", "Another dead end.",
        "436 is the Abyss: bare platform.", "The Abyss again.",
        "The racer falls behind.", "A flight of stairs, then another flight.",
    ]

    def test_measured_false_signals_stay_out(self):
        text = "\n".join(f"- {p}" for p in self.FALSE_SIGNALS)
        self.assertEqual(mg.threat_suggestions(text, top=12), [],
                         "a phrase that is not a hazard read as one")

    def test_floors_before_sponsors_suggest_nothing(self):
        for floor in mg.FLOORS:
            md = mg.generate(floor, "medium", 4242, images=False).markdown
            has = "### What a sponsor would see coming" in md
            if floor < 4:
                self.assertFalse(has, f"floor {floor} suggests threats before sponsors exist")

    def test_the_floor_table_and_command_use_the_suggestions(self):
        for floor in (6, 8, 10):
            md = mg.generate(floor, "medium", 4242, images=False).markdown
            top = mg.threat_suggestions(mg.floor_body(md))
            self.assertTrue(top)
            for t in top:
                self.assertEqual(mg.find_threat(t.threat), t.threat)
                self.assertIn(f"`--for {t.threat}` ({t.label}) | {t.count} |", md)
            self.assertIn(f'--open-box "Gold Benefactor" --for {top[0].threat} --floor {floor}', md)

    def test_the_written_table_reads_only_the_floor_body(self):
        """Checked across many floors, because the roster's text -- a team of Fire
        Mage Arcanists, a status about being caught in the open -- only tips the
        count now and then, and three floors can agree by chance."""
        for floor in (4, 5, 6, 8, 9, 10, 11):
            for seed in range(1, 9):
                md = mg.generate(floor, "medium", seed, images=False).markdown
                want = mg.threat_suggestions(mg.floor_body(md))
                section = md.split("### What a sponsor would see coming")
                rows = []
                if len(section) > 1:
                    table = section[1].split("###")[0]
                    rows = re.findall(r"\| `--for (\w+)` \([^)]*\) \| (\d+) \|", table)
                self.assertEqual([(r, int(n)) for r, n in rows],
                                 [(t.threat, t.count) for t in want],
                                 f"floor {floor} seed {seed}")

    def test_the_example_is_from_the_floor(self):
        md = mg.generate(6, "medium", 4242, images=False).markdown
        body = re.sub(r"[*_`]", "", mg.floor_body(md))
        for t in mg.threat_suggestions(mg.floor_body(md)):
            core = t.example.strip("…").strip()
            self.assertIn(core[:30], re.sub(r"\s+", " ", body), t.example)

    def test_every_threat_has_signs(self):
        for key, t in mg.LOOT_BOXES["benefactor"]["threats"].items():
            self.assertGreaterEqual(len(t["signs"]), 8, f"{key} has too few signs")


class FanBoxTest(unittest.TestCase):
    """A Fan box is whatever the audience decided. The DM sets how much they liked
    whatever earned it; the audience votes twice -- two likes good, two dislikes
    bad, a split neutral. Good is one useful item at the box's tier, neutral one
    harmless and probably humiliating thing, bad a cost that grows with the box."""

    # The vote, stated here rather than read from mg.fan_odds.
    @staticmethod
    def ODDS(liked):
        p = liked / 100
        return {"good": p * p, "neutral": 2 * p * (1 - p), "bad": (1 - p) ** 2}

    GOOD_POOLS = {"weapons", "apparel", "footwear", "consumables"}

    @classmethod
    def setUpClass(cls):
        cls.fan = mg.LOOT_BOXES["fan"]
        cls.pool_of = {}
        for pool, bank in mg.LOOT_BOXES["items"].items():
            for item in ([i for b in bank.values() for i in b] if isinstance(bank, dict)
                         else bank):
                cls.pool_of[item] = pool

    def test_the_odds_are_a_double_vote(self):
        for liked in (0, 10, 25, 50, 70, 90, 100):
            want = self.ODDS(liked)
            got = mg.fan_odds(liked)
            for k in want:
                self.assertAlmostEqual(got[k], want[k], places=9, msg=f"{liked}% {k}")
        for bad in (-1, 101):
            with self.assertRaises(mg.MapgenError):
                mg.fan_odds(bad)

    def test_the_rolls_follow_the_odds(self):
        roller = mg.LootRoller(21)
        for liked in (30, 70):
            seen = collections.Counter(roller.open("Silver", "Fan", 3, liked=liked).outcome
                                       for _ in range(2000))
            for k, want in self.ODDS(liked).items():
                self.assertAlmostEqual(seen[k] / 2000, want, delta=0.04,
                                       msg=f"{liked}% liked: {k} came up {seen[k] / 2000:.0%}")

    def test_a_crowd_that_loved_or_hated_it_is_certain(self):
        roller = mg.LootRoller(22)
        self.assertEqual({roller.open("Gold", "Fan", 3, liked=100).outcome
                          for _ in range(50)}, {"good"})
        self.assertEqual({roller.open("Gold", "Fan", 3, liked=0).outcome
                          for _ in range(50)}, {"bad"})

    def test_good_is_one_useful_item_at_the_boxs_tier(self):
        roller = mg.LootRoller(23)
        fx_tier = {e: t for t, tier in mg.LOOT_BOXES["effects"].items() for e, _ in tier}
        for tier in mg.LOOT_BOX_TIERS:
            for _ in range(20):
                box = roller.open(tier, "Fan", 3, liked=100)
                self.assertEqual(len(box.items), 1, box.markdown())
                base = re.sub(r"^\*\*.*?\*\*, ", "", box.items[0]).split(" (")[0]
                self.assertIn(self.pool_of.get(base), self.GOOD_POOLS, box.items[0])
                inner = box.items[0][len(re.sub(r" \(.*", "", box.items[0])) + 2:-1]
                for e in (inner.split("; ") if " (" in box.items[0] else []):
                    self.assertEqual(fx_tier[e], tier, f"{box.label}: {e!r}")

    def test_neutral_is_one_harmless_thing(self):
        roller = mg.LootRoller(24)
        for _ in range(60):
            box = roller.open("Gold", "Fan", 3, liked=50)
            if box.outcome == "neutral":
                self.assertEqual(len(box.items), 1)
                self.assertIn(box.items[0], self.fan["neutral"])

    def test_bad_gets_worse_with_the_box(self):
        roller = mg.LootRoller(25)
        for tier in mg.LOOT_BOX_TIERS:
            band = mg.LOOT_BANDS[tier]
            for _ in range(10):
                box = roller.open(tier, "Fan", 3, liked=0)
                self.assertIn(box.items[0], self.fan["bad"][band],
                              f"a {tier} Fan box drew a bad outcome from outside {band}")

    def test_a_bad_box_holds_no_gold(self):
        roller = mg.LootRoller(26)
        self.assertGreater(roller.open("Gold", "Fan", 6, liked=100).gold, 0)
        self.assertEqual(roller.open("Gold", "Fan", 6, liked=0).gold, 0)
        neutral = next(b for b in (roller.open("Gold", "Fan", 6, liked=50) for _ in range(40))
                       if b.outcome == "neutral")
        self.assertGreater(neutral.gold, 0)

    def test_the_line_shows_the_vote(self):
        box = mg.LootRoller(27).open("Gold", "Fan", 3, liked=70)
        line = box.markdown()
        self.assertIn("70% liked it: 49% good, 42% neutral, 9% bad", line)
        self.assertIn(f"— {box.outcome.title()}", line)

    def test_the_fan_banks_are_stocked(self):
        self.assertGreaterEqual(len(self.fan["neutral"]), 30)
        for band in ("low", "mid", "high"):
            self.assertGreaterEqual(len(self.fan["bad"][band]), 10, band)


class LootCommandLineTest(unittest.TestCase):
    """--open-box, run as a subprocess the way a DM would."""

    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def _run(self, *args):
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        return subprocess.run([sys.executable, os.path.join(self.ROOT, "dcc_mapgen.py"),
                               *args], capture_output=True, text=True, env=env,
                              encoding="utf-8")

    def test_a_pasted_drops_line_opens(self):
        r = self._run("--open-box", "a Silver Boss Box", "--seed", "7")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(r.stdout.startswith("- **Silver Boss Box**"), r.stdout)
        self.assertIn("--seed 7", r.stderr)

    def test_count_and_several_boxes(self):
        r = self._run("--open-box", "Gold Weapon", "--open-box", "Bronze Pet",
                      "--count", "3", "--seed", "1")
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = r.stdout.strip().splitlines()
        self.assertEqual(sum("Gold Weapon Box" in l for l in lines), 3)
        self.assertEqual(sum("Bronze Pet Box" in l for l in lines), 3)

    def test_the_same_seed_opens_the_same_boxes(self):
        a = self._run("--open-box", "Platinum Boss", "--count", "2", "--seed", "11")
        b = self._run("--open-box", "Platinum Boss", "--count", "2", "--seed", "11")
        self.assertEqual(a.stdout, b.stdout)

    def test_the_floor_sets_the_gold(self):
        deep = self._run("--open-box", "Gold Boss", "--floor", "6", "--seed", "3")
        self.assertEqual(deep.returncode, 0, deep.stderr)
        self.assertRegex(deep.stdout, r"\*\*[\d,]+ gold\*\*")
        self.assertIn("Floor 6", deep.stderr)
        top = self._run("--open-box", "Gold Boss", "--seed", "3")
        self.assertNotIn(" gold**", top.stdout)
        self.assertIn("no gold", top.stderr)

    def test_for_and_liked(self):
        r = self._run("--open-box", "Gold Benefactor", "--for", "the undead",
                      "--open-box", "Gold Fan", "--liked", "0", "--floor", "5", "--seed", "4")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("prepared for the undead", r.stdout)
        self.assertIn("— Bad: ", r.stdout)
        for bad in (("--for", "lava"), ("--liked", "140")):
            r = self._run("--open-box", "Gold Benefactor", *bad)
            self.assertNotEqual(r.returncode, 0)
            self.assertNotIn("Traceback", r.stderr)

    def test_a_box_without_a_tier_is_refused_plainly(self):
        r = self._run("--open-box", "Shiny Boss")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("expected a tier", r.stderr)
        self.assertNotIn("Traceback", r.stderr)


class NightThreatTest(unittest.TestCase):
    """A night threat that takes the listed mob off the board has to leave another.

    Two entries in the bank describe a region whose mob only holds it for half the
    cycle -- "Dormant by day", and one whose real predator comes out after dark,
    which used to end with the parenthetical "(roll a second mob)". Neither rolled
    anything, so a region could be described as empty in daylight with nothing
    named to fill it. Tagged entries now get that second mob rolled for them."""

    @staticmethod
    def _regions(floor, size, seed):
        fl = mg.generate(floor, size, seed, images=False).floor
        return [c for c in fl.cells if hasattr(c, "night")]

    @classmethod
    def setUpClass(cls):
        cls.tags = {}
        for entry in mg.NIGHT_THREATS:
            text, shift = mg.night_threat(entry)
            cls.tags[text] = shift
        cls.regions = [r for floor in (3, 6) for size in ("small", "medium", "large")
                       for seed in range(1, 8)
                       for r in cls._regions(floor, size, seed)]

    def test_a_tagged_threat_always_gets_its_second_mob(self):
        tagged = 0
        for reg in self.regions:
            shift = self.tags[reg.night]
            if shift:
                tagged += 1
                self.assertIsNotNone(
                    reg.second_mob,
                    f"{reg.name} is told {reg.night!r} and has nobody holding the "
                    f"other half of the day")
                self.assertEqual(reg.second_shift, shift)
            else:
                self.assertIsNone(
                    reg.second_mob,
                    f"{reg.name} got a second mob from an untagged threat")
        self.assertGreater(tagged, 40, "too few tagged threats drawn to prove anything")

    def test_both_directions_of_the_split_are_used(self):
        shifts = collections.Counter(r.second_shift for r in self.regions if r.second_mob)
        self.assertGreater(shifts["day"], 5, "no region ever needed a daylight mob")
        self.assertGreater(shifts["night"], 5, "no region ever needed an after-dark mob")

    def test_the_second_mob_is_not_the_first(self):
        for reg in self.regions:
            if reg.second_mob:
                self.assertNotEqual(reg.second_mob.name, reg.mob.name,
                                    f"{reg.name} lists the same mob for both shifts")

    def test_the_write_up_names_the_second_mob(self):
        for floor in (3, 6):
            md = mg.generate(floor, "large", 4242, images=False).markdown
            regions = self._regions(floor, "large", 4242)
            split = [r for r in regions if r.second_mob]
            self.assertTrue(split, f"floor {floor} seed 4242 has no split region")
            for reg in split:
                label = ("Holds the region by day" if reg.second_shift == "day"
                         else "Takes the region after dark")
                self.assertIn(f"- **{label}:** {reg.second_mob.name}", md)
            # And the parenthetical that asked the table to do it is gone.
            self.assertNotIn("roll a second mob", md)

    # Phrases that say the listed mob is not in the region for part of the cycle.
    # A line like this without a tag is the original bug: the write-up says the
    # place empties out and names nothing that fills it.
    ABSENCE = ("dormant by day", "do not exist in daylight", "strictly nocturnal",
               "belongs to something else", "something else takes",
               "real predator comes out", "drives them underground",
               "dead by dawn", "moves in", "prey rather than predator",
               "surrender it")

    def test_the_two_original_offenders_stay_tagged(self):
        """Pinned by text, not derived from the bank. Every other test here builds
        its expectations out of NIGHT_THREATS, so untagging an entry moves the
        expectation with it and the regression passes -- which is exactly what
        happened when this was checked against a probe."""
        want = {"Dormant by day": "day", "real predator comes out": "night"}
        for phrase, shift in want.items():
            hits = [mg.night_threat(e) for e in mg.NIGHT_THREATS
                    if phrase in mg.night_threat(e)[0]]
            self.assertEqual(len(hits), 1,
                             f"expected exactly one threat saying {phrase!r}")
            self.assertEqual(hits[0][1], shift,
                             f"{hits[0][0]!r} needs a {shift!r} mob and is tagged "
                             f"{hits[0][1]!r}")

    def test_any_line_that_empties_a_region_is_tagged(self):
        """The bank is meant to be edited, so this has to hold for lines nobody has
        written yet, not only for the two that started it."""
        for entry in mg.NIGHT_THREATS:
            text, shift = mg.night_threat(entry)
            hit = next((p for p in self.ABSENCE if p in text.lower()), None)
            if hit and not shift:
                self.fail(f"{text!r} says {hit!r}, so the region has nobody for "
                          f'half the day. Tag it ["...", "day"] or ["...", "night"] '
                          f"and the generator will roll that mob.")

    def test_no_threat_still_asks_the_table_to_roll(self):
        """The bank is editable, so the instruction can come back. If a line tells
        the DM to roll a mob, the tag that makes the generator do it is missing."""
        for entry in mg.NIGHT_THREATS:
            text, shift = mg.night_threat(entry)
            if "roll a" in text.lower() and "mob" in text.lower():
                self.fail(f"{text!r} asks the table to roll; tag it instead")
            self.assertIn(shift, ("", "day", "night"),
                          f"{text!r} carries an unknown shift {shift!r}")

    def test_a_floor_does_not_repeat_a_night_threat(self):
        """Eight entries against eighteen regions put the same line on four of
        them. Dealt from a deck now, like the loot and the features."""
        for floor, size in ((3, "medium"), (3, "large"), (6, "large")):
            for seed in (1, 77, 4242):
                regions = self._regions(floor, size, seed)
                self.assertLessEqual(len(regions), len(mg.NIGHT_THREATS))
                lines = [r.night for r in regions]
                self.assertEqual(len(set(lines)), len(lines),
                                 f"floor {floor} {size} seed {seed} repeats a night "
                                 f"threat across {len(regions)} regions")


class StatRulesTest(unittest.TestCase):
    """The stat rules are reference text, so the risk is not variety but drift.

    Every number in the section is computed from CRAWLER_STATS["knobs"], and the
    point of that is that the prose and the at-a-glance table cannot disagree. If
    a dial is retuned and only one of them moves, this is what says so."""

    @classmethod
    def setUpClass(cls):
        cls.md = mg.generate(1, "small", 4242, images=False).markdown
        cls.section = cls.md[cls.md.index("## Crawler Stats"):]
        cls.k = mg.CRAWLER_STATS["knobs"]

    def test_every_floor_ends_with_the_rules(self):
        """Last section, on every floor. Appending them inside crawler_section put
        them wherever that floor prints its roster, which on floors 1 and 2 is
        halfway up, ahead of the loot boxes."""
        for floor in mg.FLOORS:
            md = mg.generate(floor, "small", 11, images=False).markdown
            self.assertEqual(md.count("## Crawler Stats"), 1,
                             f"floor {floor} does not carry the rules exactly once")
            headings = [l for l in md.splitlines() if l.startswith("## ")]
            self.assertEqual(headings[-1], "## Crawler Stats",
                             f"floor {floor} ends on {headings[-1]!r}, not the rules")

    def test_all_five_stats_are_covered(self):
        for st in mg.CRAWLER_STATS["stats"]:
            self.assertIn(f"**{st['name']} ({st['abbr']})**", self.section)
        self.assertEqual(len(mg.CRAWLER_STATS["stats"]), 5,
                         "the books have five adjustable stats")

    def test_no_placeholder_survives_into_the_document(self):
        """Every rule line is formatted with the knobs, so a knob renamed in the
        bank without being renamed in the prose would print a raw {placeholder}."""
        self.assertNotIn("{", self.section)
        self.assertNotIn("}", self.section)

    def test_the_prose_and_the_table_agree(self):
        """The whole reason the numbers live in one dict. Retune a dial and both
        the per-stat rules and the table have to move with it."""
        k = self.k
        for score in mg.CRAWLER_STATS["example_scores"]:
            # Inside the At a glance table only: the benchmark table higher up
            # also opens rows with "| 3 |", and matching that one proved nothing.
            table = self.section[self.section.index("### At a glance"):]
            row = next((ln for ln in table.splitlines()
                        if ln.startswith(f"| {score} |")), None)
            self.assertIsNotNone(row, f"no at-a-glance row for score {score}")
            for expected in (f"{score * k['lift_comfortable']:,} lb",
                             f"{score * k['lift_max']:,} lb",
                             f"+{score // k['attack_per']}",
                             f"{score * k['hp_per_con']:,}",
                             f"-{min(score * k['discount_per'], k['discount_cap'])}%"):
                self.assertIn(expected, row,
                              f"score {score} row is missing {expected!r}: {row}")
        self.assertIn(f"STR x {k['lift_comfortable']} lb", self.section)
        self.assertIn(f"STR x {k['lift_max']} lb", self.section)
        self.assertIn(f"CON x {k['hp_per_con']}", self.section)
        self.assertIn(f"+1 per {k['attack_per']} full points", self.section)

    def test_the_canon_anchors_are_not_quietly_edited(self):
        """Four things here come straight out of the books. They are the part that
        is not ours to retune, so they are pinned rather than left to a dial."""
        regen = dict(mg.CRAWLER_STATS["mana_regen"])
        self.assertEqual(regen[3], "1 per hour",
                         "the books put Intelligence 3 at one mana an hour")
        self.assertEqual(regen[17], "1 per minute",
                         "the books put Intelligence 17 at one mana a minute")
        self.assertIn("**Mana: equal to INT.**", self.section,
                      "mana equals Intelligence; it is not a multiple of it")
        marks = dict(mg.CRAWLER_STATS["benchmarks"])
        self.assertIn(4, marks, "4 is the books' average adult human")
        self.assertIn(10, marks, "10 is the books' natural human ceiling")

    def test_the_regen_lookup_takes_the_row_at_or_below_the_score(self):
        self.assertEqual(mg._mana_regen_for(3), "1 per hour")
        self.assertEqual(mg._mana_regen_for(4), "1 per hour")
        self.assertEqual(mg._mana_regen_for(17), "1 per minute")
        self.assertEqual(mg._mana_regen_for(18), "1 per minute")
        self.assertEqual(mg._mana_regen_for(1), "1 per hour")
        top = mg.CRAWLER_STATS["mana_regen"][-1]
        self.assertEqual(mg._mana_regen_for(top[0] + 50), top[1])

    def test_the_rules_are_the_same_on_every_floor_and_seed(self):
        """Reference text, so it must not drift with the dice."""
        reference = "\n".join(mg.stat_rules_section()).rstrip("\n")
        for floor, seed in ((1, 1), (3, 77), (9, 4242), (11, 5)):
            md = mg.generate(floor, "small", seed, images=False).markdown
            section = md[md.index("## Crawler Stats"):].rstrip("\n")
            self.assertEqual(section, reference,
                             f"floor {floor} seed {seed} renders different rules")


class QuestTest(unittest.TestCase):
    """Floors 3 and 6 post three times the quests they used to.

    A large floor carries about thirty across seven towns, against banks of ten
    objectives, ten rewards and eight flavor lines. Every component is dealt from
    a per-floor deck now, and the title has to name something the objective is
    actually about."""

    QUOTA = {"tiny": 3, "small": 3, "medium": 6, "large": 6, "xl": 9}

    @staticmethod
    def _towns(floor, size, seed):
        fl = mg.generate(floor, size, seed, images=False).floor
        return fl, [c for c in fl.cells if hasattr(c, "quests")]

    @classmethod
    def setUpClass(cls):
        cls.floors = {(f, s): cls._towns(f, s, 4242)
                      for f in (3, 6) for s in ("small", "medium", "large")}

    def test_a_town_posts_three_times_what_it_used_to(self):
        for (floor, size), (_, towns) in self.floors.items():
            for st in towns:
                if st.name == "Zockau":
                    continue                 # deliberately posts nothing; see below
                self.assertGreaterEqual(
                    len(st.quests), self.QUOTA[st.size],
                    f"{st.name} on floor {floor} {size} is {st.size} and posts "
                    f"{len(st.quests)} quests, under its quota")
                # A stairwell-unlock quest is assigned before the quota is topped
                # up, so one town on a floor can carry a single extra.
                self.assertLessEqual(len(st.quests), self.QUOTA[st.size] + 1)

    def test_zockau_posts_no_quests(self):
        """Floor 6 replaces a settlement with Zockau, hostile and hunters-only,
        and gives it no quest board. That is deliberate -- pinned here so the
        quota rules above cannot quietly start filling it."""
        found = 0
        for size in ("small", "medium", "large"):
            for seed in (1, 77, 4242):
                _, towns = self._towns(6, size, seed)
                zockau = [t for t in towns if t.name == "Zockau"]
                self.assertEqual(len(zockau), 1, f"floor 6 {size} has no Zockau")
                found += 1
                self.assertEqual(zockau[0].quests, [],
                                 "Zockau is supposed to post nothing")
                self.assertTrue(zockau[0].hostile)
        self.assertEqual(found, 9)

    def test_a_floor_does_not_repeat_a_quest(self):
        for (floor, size), (_, towns) in self.floors.items():
            quests = [q for st in towns for q in st.quests]
            for field, bank in (("objective", mg.QUEST_OBJECTIVE),
                                ("reward", mg.QUEST_REWARD),
                                ("flavor", mg.QUEST_FLAVOR)):
                values = [getattr(q, field) for q in quests]
                self.assertLessEqual(len(values), len(bank),
                                     f"floor {floor} {size} posts more quests than the "
                                     f"{field} bank holds, so this proves nothing")
                counts = collections.Counter(values)
                worst, hits = counts.most_common(1)[0]
                self.assertEqual(hits, 1,
                                 f"floor {floor} {size} uses the {field} {worst!r} "
                                 f"{hits} times across {len(values)} quests")

    def test_the_banks_outlast_a_large_floor(self):
        """The check above is only worth anything while the banks are bigger than
        the quest count. Raising the quota again means raising the banks."""
        for floor in (3, 6):
            _, towns = self.floors[(floor, "large")]
            posted = sum(len(st.quests) for st in towns)
            for name, bank in (("objective", mg.QUEST_OBJECTIVE),
                               ("reward", mg.QUEST_REWARD),
                               ("flavor", mg.QUEST_FLAVOR),
                               ("item", mg.QUEST_ITEM),
                               ("giver role", mg.QUEST_GIVER_ROLE)):
                self.assertGreaterEqual(
                    len(bank), posted,
                    f"a large floor {floor} posts {posted} quests against "
                    f"{len(bank)} {name}s, so it has to repeat itself")

    def test_a_title_only_names_what_the_quest_is_about(self):
        """Drawing the subject before the objective is what lets a title name it --
        and what let "The Price of the Town Charter" sit on top of a boundary
        dispute with no charter in it, because the objective never used the item."""
        for (floor, size), (fl, towns) in self.floors.items():
            regions = [c.name for c in fl.cells if not hasattr(c, "quests")]
            mobs = [c.mob.name for c in fl.cells if hasattr(c, "mob")]
            for st in towns:
                for q in st.quests:
                    with self.subTest(floor=floor, size=size, title=q.title):
                        for mob in mobs:
                            if mob in q.title:
                                self.assertIn(mob, q.objective)
                        for region in regions:
                            if mg.mid_phrase(region) in q.title:
                                self.assertIn(mg.mid_phrase(region), q.objective)
                        for item in mg.QUEST_ITEM:
                            if mg.cap_words(item) in q.title:
                                self.assertIn(item, q.objective)

    def test_a_proper_name_reads_inside_a_sentence(self):
        self.assertEqual(mg.mid_phrase("The Sunken Market"), "the Sunken Market")
        self.assertEqual(mg.mid_phrase("Grayhollow"), "Grayhollow")
        for (floor, size), (_, towns) in self.floors.items():
            for st in towns:
                for q in st.quests:
                    self.assertNotIn(" in The ", q.objective)
                    self.assertNotIn(" to The ", q.objective)
                    self.assertNotIn(" from The ", q.objective)

    def test_title_case_leaves_the_small_words_alone(self):
        """str.title() gives "Magistrate'S Seal" and "Set Of Certified Scales"."""
        self.assertEqual(mg.cap_words("magistrate's seal"), "Magistrate's Seal")
        self.assertEqual(mg.cap_words("set of certified scales"),
                         "Set of Certified Scales")
        self.assertEqual(mg.cap_words("the matter of the miller"),
                         "The Matter of the Miller")
        for (floor, size), (_, towns) in self.floors.items():
            for st in towns:
                for q in st.quests:
                    for small in (" Of ", " The ", " A ", " To ", " From ", " With "):
                        self.assertNotIn(small, q.title, f"{q.title!r}")


class LootAndFeatureTest(unittest.TestCase):
    """A floor should not keep handing out the same loot or the same room.

    Both banks were fifteen entries sampled independently per cell, which is the
    boss-mechanic bug again in a different place: a large floor 3 covered 18 regions
    with 11 loot themes and used one of them three times, and a huge floor 1 put the
    same loot theme on eight of its 64 neighborhoods. They are dealt from a deck
    now, so repeats start only once the bank is spent, and then evenly."""

    @staticmethod
    def _cells(floor, size, seed):
        fl = mg.generate(floor, size, seed, images=False).floor
        return [c for c in (getattr(fl, "cells", None)
                            or getattr(fl, "neighborhoods", None) or [])
                if hasattr(c, "loot")]

    def _banks(self, floor):
        """The feature bank a floor draws from; floors 3 and 6 share the ruins one."""
        return {"loot": mg.LOOT_THEMES,
                "feature": mg.NOTABLE_FEATURES if floor in (1, 2) else mg.RUIN_FEATURES}

    def test_a_floor_does_not_repeat_until_the_bank_runs_out(self):
        for floor, size in ((1, "large"), (2, "large"), (3, "medium"), (3, "large"),
                            (6, "large")):
            for seed in (1, 77, 4242):
                cells = self._cells(floor, size, seed)
                for field, bank in self._banks(floor).items():
                    self.assertLessEqual(len(cells), len(bank),
                                         f"this case no longer fits the {field} bank, "
                                         "so it cannot prove anything")
                    values = [getattr(c, field) for c in cells]
                    self.assertEqual(len(set(values)), len(values),
                                     f"floor {floor} {size} seed {seed} repeats a "
                                     f"{field} across {len(cells)} cells")

    def test_past_the_bank_the_repeats_are_even(self):
        """A continent is 400 neighborhoods against a 58-entry bank, so repetition
        is arithmetic there. Dealing is what keeps it from clumping: every entry is
        used n or n+1 times rather than one of them eight times."""
        for floor, size in ((1, "huge"), (1, "giant")):
            cells = self._cells(floor, size, 4242)
            for field, bank in self._banks(floor).items():
                counts = collections.Counter(getattr(c, field) for c in cells)
                self.assertEqual(len(counts), len(bank),
                                 f"floor {floor} {size} left part of the {field} "
                                 f"bank unused: {len(counts)} of {len(bank)}")
                spread = max(counts.values()) - min(counts.values())
                self.assertLessEqual(spread, 1,
                                     f"floor {floor} {size} uses its busiest {field} "
                                     f"{max(counts.values())} times and its quietest "
                                     f"{min(counts.values())}")

    def test_the_banks_cover_the_sizes_that_are_played(self):
        """The guard above only means something while the banks outlast a large
        floor, which is the biggest size every floor shares."""
        for floor in (1, 3, 6):
            cells = len(self._cells(floor, "large", 4242))
            for field, bank in self._banks(floor).items():
                self.assertGreaterEqual(
                    len(bank), cells,
                    f"the {field} bank ({len(bank)}) is smaller than a large floor "
                    f"{floor} ({cells} cells), so that floor must repeat itself")


class BossMechanicTest(unittest.TestCase):
    """A boss run should not be the same fight repeatedly.

    Mechanics used to be sampled per boss from one 14-entry list, which dedupes the
    pair a single boss gets and nothing across the floor: a large floor 1 repeated
    one mechanic five times over 26 slots, and a huge floor twelve times. They are
    dealt from a shuffled deck now, so a floor exhausts the pool before repeating."""

    @staticmethod
    def _bosses(fl):
        out = []
        for attr in ("neighborhoods", "cells"):
            for item in getattr(fl, attr, []) or []:
                if getattr(item, "boss", None):
                    out.append(item.boss)
        for group in (getattr(fl, "borough_bosses", {}) or {},
                      getattr(fl, "city_bosses", {}) or {}):
            out += list(group.values())
        if getattr(fl, "top_boss", None):
            out.append(fl.top_boss)
        return out

    @classmethod
    def setUpClass(cls):
        cls.known = set(mg.BOSS_MECHANICS["any"]) | set(mg.BOSS_MECHANICS["grand"])

    def _split(self, text):
        """Mechanics are joined with a space, so they are split back by matching."""
        found, rest = [], text
        while rest:
            hit = next((m for m in self.known if rest.startswith(m)), None)
            if hit is None:
                self.fail(f"unrecognised mechanic text: {rest[:60]!r}")
            found.append(hit)
            rest = rest[len(hit):].lstrip()
        return found

    def test_a_floor_does_not_repeat_until_the_pool_runs_out(self):
        pool = len(self.known)
        for floor, size in ((1, "large"), (2, "large"), (3, "large"), (6, "large")):
            with self.subTest(floor=floor, size=size):
                for seed in (1, 2, 3):
                    fl = mg.generate(floor, size, seed, images=False).floor
                    slots = [m for b in self._bosses(fl) for m in self._split(b.mechanic)]
                    counts = collections.Counter(slots)
                    # Repeats are only acceptable once every mechanic has been used.
                    allowed = max(1, -(-len(slots) // pool))
                    worst = max(counts.values()) if counts else 0
                    self.assertLessEqual(
                        worst, allowed,
                        f"floor {floor} {size} seed {seed}: a mechanic appears "
                        f"{worst} times across {len(slots)} slots")

    def test_even_the_biggest_floor_spreads_them(self):
        """A huge floor has more slots than mechanics, so some must repeat -- but
        only about as often as the arithmetic forces."""
        fl = mg.generate(1, "huge", 42, images=False).floor
        slots = [m for b in self._bosses(fl) for m in self._split(b.mechanic)]
        counts = collections.Counter(slots)
        self.assertGreater(len(slots), len(self.known), "expected more slots than mechanics")
        self.assertLessEqual(max(counts.values()), 3,
                             f"a mechanic appears {max(counts.values())} times")
        self.assertGreater(len(counts), len(self.known) * 0.8,
                           "most of the pool should be in play on a floor this size")

    def test_only_grand_bosses_get_arena_scale_mechanics(self):
        """A level-7 neighborhood boss should not be reshaping the arena."""
        grand = set(mg.BOSS_MECHANICS["grand"])
        for seed in range(6):
            fl = mg.generate(1, "large", seed, images=False).floor
            for nb in fl.neighborhoods:
                for mech in self._split(nb.boss.mechanic):
                    self.assertNotIn(mech, grand,
                                     f"neighborhood boss {nb.boss.name} got a grand mechanic")
            for boss in list(fl.borough_bosses.values()) + list(fl.city_bosses.values()):
                mechs = self._split(boss.mechanic)
                self.assertTrue(any(m in grand for m in mechs),
                                f"{boss.name} ({boss.tier}) got no grand mechanic")

    def test_the_pools_are_deep_enough_to_matter(self):
        self.assertGreater(len(mg.BOSS_MECHANICS["any"]), 40)
        self.assertGreater(len(mg.BOSS_MECHANICS["grand"]), 10)
        self.assertGreater(len(mg.PARADE_BOSS_MECHANICS), 12)

    def test_mechanics_are_not_listed_twice(self):
        seen = collections.Counter(m for group in mg.BOSS_MECHANICS.values() for m in group)
        dupes = sorted(m for m, n in seen.items() if n > 1)
        self.assertEqual(dupes, [], f"duplicated mechanics: {dupes}")

    def test_a_deck_deals_everything_before_repeating(self):
        deck = mg.Deck(random.Random(1), ["a", "b", "c"])
        self.assertEqual(sorted(deck.draw_many(3)), ["a", "b", "c"])
        self.assertEqual(sorted(deck.draw_many(3)), ["a", "b", "c"])


class OptionValidationTest(unittest.TestCase):
    """Bad options raise MapgenError rather than exiting or crashing."""

    def test_rejects_bad_combinations(self):
        for kwargs, expected in [
            ({"floor": 3, "size": "continent"}, "floor 1-2 only"),
            ({"floor": 12, "size": "small"}, "floor must be one of"),
            ({"floor": 1, "size": "enormous"}, "size must be one of"),
            ({"floor": 1, "size": "small", "stair_chance": 1.5}, "stair chance"),
            ({"floor": 1, "size": "small", "borough_boss_rate": -1}, "borough boss rate"),
        ]:
            with self.subTest(**kwargs):
                with self.assertRaises(mg.MapgenError) as caught:
                    mg.generate(**kwargs)
                self.assertIn(expected, str(caught.exception))


if __name__ == "__main__":
    unittest.main()
