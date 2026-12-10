# DCC Mapgen

A procedural floor/map generator in the style of the *Dungeon Crawler Carl* book series (Matt Dinniman). Generates Markdown write-ups and SVG/PNG maps for Floors 1–6 and 8–11, with random (but seed-reproducible) neighborhoods, bosses, mobs, loot, quests, and — for Floors 1 and 2 — a full room-by-room layout for every neighborhood.

> **Unofficial fan project.** This tool is not affiliated with, endorsed by, or reviewed by Matt Dinniman, his publishers, or any other rights holders. It's a GM/worldbuilding aid built from publicly available fan-wiki lore, meant for personal tabletop/solo use.

## Features

- **Floors 1 & 2** — neighborhood/borough/city grid, from small up through large (1 City). Beyond that, huge/giant/massive/continent tile multiple Cities together — County (4 Cities), State (9), Country (16), Continent (25) — each City keeping its own City Boss, with one top-tier boss (County/State/Country/Continent) overseeing all of them. Bosses (with a word-bank uniqueness guard so names/forms don't collide), loot boxes, achievements, an Elite, other crawler teams, the tutorial guild, and a full connected **room graph** per neighborhood (safe rooms, hidden passages, guild hall, filler rooms, corridor encounters). Each neighborhood **crosses into the ones beside it** at a room on each side of their shared edge: its Entrance is the way in from the neighbor nearer the floor's entry, and the write-up and both room maps say where each crossing comes out. Each borough's boss chamber sits at the corner its four neighborhoods share, the city's where its boroughs meet and a top-tier boss's at the floor's middle: every neighborhood around one has a way in from one of its rooms, given in that room's line, under the boss ("Reached from") and as a tag in that corner of the room map. `--stair-chance` and `--borough-boss-rate` tune how often neighborhood stairwells and borough bosses show up.
- **Floor 3** (The Over City) — settlements on a wilderness grid, roaming bosses, locked stairwells, a quest board per town, one Elite.
  - **Guilds on the map:** a key under the map lists every settlement's guilds, its tutorial guild hall, race guildhalls and class guildhalls, and a line clicked picks the settlement. Floor 6's map has the same key.
  - **Around each settlement:** a town takes up part of its cell, and the rest is wilderness with a mob of its own, levelled by its distance from the hub as a region's is, and a line on what the land is like. No boss lives there, but one may wander in: the write-up lists which, and the map names the first two under the town. Floor 6's settlements, Zockau included, are the same, in jungle. The descriptions are `SETTLEMENT_OUTSKIRTS` in `data/floor3.json` and `JUNGLE_OUTSKIRTS` in `data/floor6.json`.
  - **Roaming bosses:** each boss wanders every cell within its range, settlements' outskirts included, and the write-up lists them. The range is one cell up to a cap set by the map's size: 1 on a small map, 2 on a medium, 3 on a large. It's an editable number on the boss's region; set it to 0 and the boss stays home. Floor 6's bosses roam the same way.
- **Floor 4** (The Iron Tangle) — schematic rail/transit map, laid out the way the books lay it out, with its content from this project's own word banks rather than the books' plot:
  - **Stations:** every line has stairwells at 12, 24, 36, 48 and 72. A transfer has a safe room only if its number is prime, a Desperado Club if it ends in 1, and a Club Vanquisher if it ends in 9.
  - **Transfers and safe rooms:** most stations on the Iron Tangle are transfers, to far more lines than a floor details. So besides meeting each other, each line meets lines that aren't detailed, at a prime in each stretch a party uses: the yard to the stairwells, the stairwells to its spawn, and the forty stations past it. That gives every line a safe room in each stretch, and a floor 4–6 safe rooms on small, 8–12 on medium and 14–21 on large. A transfer to a line that isn't detailed is marked "not detailed here" on the line's list, says "change for the X Line" in its safe room's heading, and appears as a short stub in that line's color on the map.
  - **Withdrawal:** the drug is named, the Rev-Up Amazing Cure-All Vitamin Immunity Shot, and a supplier hands out the shots at every exit-only cavern. Three stages, each with its symptoms, its toll and what its dead come back as; a schedule for each line, fitted to the countdown; and two things that go wrong on the last day.
  - **Ghoul stations:** the five stairwell stations, each named, on the map too, with one kind of ghoul gathering there. Station 12 belongs to the janitors, three hold what each withdrawal stage raises, and one holds a ghoul of its own. Each says what adds to the crowd, how it grows over the countdown, what it does when the stairwell opens and what its control sigil does; at one of them, enough ghouls merge into a boss.
  - **Getting around:** which car carries whom, and how long the floor takes to cross. Each line says how long its crawlers have before their train reaches 435, how far it is to walk back to the stairwells, and how many stops ahead the nearest exit cavern is. The books give the anchors: a stop every 2 to 20 minutes, about three days from 11 to 435, stations a block or two apart up to 72 and 40 or 50 miles apart out past 300. The curves between them are ours, tunable in `FLOOR4_CFG`. Two special lines run outside the colored ones, one back from the stairwell stations and one for staff only.
  - **Safe rooms and hubs:** every safe room is somebody's business, with a proprietor, something on offer and a quest. One or two hubs per floor, where far more lines meet than the floor details, have shops, guilds and a noticeboard quest. A key under the map lists each hub's guilds.
  - **Named trains:** every one starts a timed quest when boarded, with a reward and a failure.
  - **Station 75:** an interdiction depot, its repair carts at five times train speed, their times worked out from the same model as the trains. Derailments and boiler blowouts are possible, and bring its crews out.
  - **The tail and the yards:** how to fight the Station Mimic, 435's non-combatant staff, the Abyss's pull, and every yard the floor's lines run from. Station 435 has its own marker on the map.
  - **Achievements:** the ones most often earned on the Iron Tangle. Every quest and achievement box shows up in the floor's box suggestions. Nothing says what opens the portals at the Abyss.
- **Floor 5** (The Bubbles) — four quadrants, castles, factions. Each castle's ruler is its quadrant's boss: a borough boss, or a city boss in the castle meant to fall last, as the books field borough bosses at L52–55 and a city boss at L82. Harder castles keep borough-boss guardians as well, and killing one doesn't take the castle. A popped bubble lets its crawlers out, but they can't enter another until it has popped too.
  - **Crawlers and where they start:** the bubble's 130–170 crawlers are shared out unevenly between the quadrants, at least 15 to each, and each quadrant says how many it holds, since none can leave until its castle falls. Each quadrant has two to four starting sites by size (the books' Air quadrant had four), each with its share of crawlers: a faction's own settlement with its safe-room inn, the quadrant mob's ground ("the Kite City of the Razorfoxes", where a crawler starts in a fight), or a ruin with an abandoned safe room. Other Crawlers names the quadrant and the site each group is at.
  - **Mobs:** each quadrant fields two to four kinds of hostile mob by size (the books field three to five), the castle's garrison first, none sharing a name or a habit; each mob ground belongs to a different one while they go round. Each quadrant also has one white-tagged mob that won't attack unless provoked, a hazard rather than an enemy: the books' Big Boy Blues in the Sea, and our own elsewhere. All of them are in the Bestiary.
  - **Quests:** each faction posts quests (one each on a small bubble, three on a large, the books' nine), shaped like the books' Fifth Floor ones — free a prisoner, find out who killed my son, kill someone, stay out of a building, get a loose creature back — and filled in with the bubble's own castles, rulers, rival factions, settlements and mobs.
  - **Achievements:** nine the books hand out on the Fifth Floor, leaving out the ones tied to its plot, then eight built on how a bubble works. Their boxes reach the floor's box suggestions and open in the roller.
  - Both sections say they are suggested ideas, not a definitive list.
- **Floor 6** (The Hunting Grounds) — Floor 3's grid reskinned as jungle, with hunter parties (written up hunter by hunter; see [Hunters](#hunters)) and a bounty board.
  - **Towns:** Zockau, the hunters' city, sits in the middle of the top row, and an XL town always sits in the middle of the southern edge (a town already there grows to XL and keeps its name). Outside Zockau there is always at least one entrance to each crawler club: the Desperado Club in every XL town, the southern one included, and Club Vanquisher in one other town. The map gives each town's clubs a line of their own. A boss whose cell a town takes moves to a region with none, so the floor keeps all its bosses, and the Elite always lives in a town that's there. Quests don't unlock stairwells on this floor: none of its stairwells is locked behind one.
- **Floor 7** (The Great Race) — the race through one-way glass tubes that the books' crawlers never got to run. The course is a set of choices: from the starting chute, then at every hub, pick one of the tubes out. A small floor is 3 choices, 5 times, in 6 days; a medium 5, 7 and 9; a large 7, 9 and 12. Every tube leads to a hub in the next row (3 on a small or medium floor, 4 on a large), the last row's to the exit portals, and every hub ahead can be reached from every hub behind.
  - **Threat levels:** every tube's label is plain, and gives its length in km and miles with the hours beside it at a walking pace of 5 km/h (3 mph); a floor's countdown is that many hours of walking. Lv 0 has nothing in it and runs about half the floor; Lv 1 is a puzzle gate, an equation or riddle that is probably a galactic in-joke and takes sponsor support ("What is the relative mass of black hole Alpha-619?"), with a note for the DM, from a bank of over fifty drawn from the books' lore, dealt so that no floor asks one twice; Lv 2 is ordinary mobs on a hike, about a third of the floor; Lv 3 a corridor of elite mobs; Lv 4 mobs and a lot of traps; Lv 5 to 9 a short corridor and then a boss, a neighborhood, borough, city, county or floor boss by the level, which reopens a while after the boss or the party is dead, the boss respawned. Every hub offers a slow tube, a fight and a boss corridor at the least, the slow one usually a zero tube. Mobs and bosses come from Floors 1 and 2's banks.
  - **Bosses climb with the course:** the chute and the first rows (the first third of the course, and always row 1) have only neighborhood and borough bosses (Lv 5–6), the middle third borough to county (Lv 6–8), and the last third city, county or the floor's own (Lv 7–9). A row's boss corridors are dealt so it repeats a tier only once it has used every one it can hold, and no hub offers the same tier twice. The Threat Levels section says where each stage runs, and each row says what its boss corridors can be. The stages are `boss_stages` in `FLOOR7_CFG`.
  - **Mobs climb too:** a tube's mobs come from its row's band, which runs from Level 45–55 out of the chute to 66–78 out of the last row, with an elite corridor's 8 higher, against a party expected at 65 to 73: the first rows are under the party and the last ones over it. Each row says its band. The two ends are `mob_climb` in `FLOOR7_CFG`.
  - **Tubes shut behind a party:** every tube stays shut for a while after a party goes in, the higher the threat the longer: an hour for a zero or puzzle tube, 2 to 4 for the fights, and 5, 6, 8, 10 and 12 for a boss corridor by tier, counted from the end of the fight (`hold` in `FLOOR7_CFG`). From the middle or the back of the pack, a fight or a boss corridor is sometimes shut when the party reaches it (one time in five, or two in five), with the hours until it opens in the write-up and on the map; a slow tube never is, and from the front nothing is.
  - **The janitors:** this floor's janitor mob is a swarm, one to a floor from a bank of eight out of fairy tales (the Piper's Rats, the Cobbler's Elves, the Breadcrumb Birds, the Tin Soldiers, the Gingerbread Men, the Briar Hedge, the Frog Princes, the Red Shoes), and it doesn't wait for the race to end. It comes down the chute at hour 12 and goes down every tube at once, by a crawler's rules but for the uses: each tube's mouth holds it for the hours that tube stays shut, and it walks the tube at half the pace. So it takes the shortest way into every hub, which is the boss corridors, and is at the exit portals days before the countdown ends; every hub's line and card give the hour its front gets there, and every tube's line the hours it goes in and comes out. Everything behind the front is the swarm, which is what makes the long tubes look safe: nothing catches a party inside a zero tube, and the far end has mostly been the swarm's for days (now and then no faster tube leads to a hub, and it really is clear; the hub's hour says). It is something to run from. It starts at Level 40, a mob on a floor boss's points, and grows 12 levels a day on what the race leaves, with 2 more for every boss the party leaves dead and 5 for every crawler it eats; a table gives its level and the health that breaks it off a party (a quarter of its own, for 3 hours' grace) day by day. Nothing kills it, a safe room keeps it out but not away, and a party behind the front gets ahead again only by walking through it. Its section also says what the party notices when the front is close, what being in it does, and what slows it. It is in the Bestiary and on the map, and can be edited or rewritten. Its numbers are `pursuer` in `FLOOR7_CFG`.
  - **Uses:** the lower the threat, the fewer parties a tube takes before it closes: a zero tube once, a puzzle tube twice, up to five for Lv 4. Tubes are one way. The slow tubes are the trap: two zero tubes in a row and the countdown wins.
  - **Where you start:** the pods open in order, and the write-up says where the party is in the pack, front, middle or back (rolled per seed; editable). From the middle, the zero tubes of the first half of the course are closed by the time you reach them; from the back, every zero tube is, and the puzzle tubes of the first half too. The write-up marks each closed tube, and the map strikes it through.
  - **Hubs:** every one is a pitstop, and each rolls what it has: a safe room three times in four, a shop three in five, a guild hall one in five, and an entrance to the Desperado Club and to Club Vanquisher one in four each (the odds are `FLOOR7_CFG["pitstop"]`). The write-up and the map say what each has; now and then a hub is a bare junction. The map draws the course top to bottom, a card per hub listing its tubes in colour by band, and a line to each hub its tubes reach. Click a hub or a tube to edit it. The floor's two canon achievements are listed, and reach the box suggestions.
- **Floor 8** (Ghosts of Earth) — polar folklore map with totem cards and a deckmaster ladder. The write-up gives all three phases: Phase 1's zones and their creatures, Phase 2's region and deckmasters, and Phase 3, the race home or, without a key, another region. The Summary gives the days each runs (1–14, 15–17 and 18–21 on the usual 21-day countdown). Every region has safe rooms, 2, 4 or 8 by the floor's size (small, medium, large): each is in its zone's write-up, with what it is and how far and which way it is from the starting structure, and is a numbered square on its region's map. The first is always 4–9 km from the start; the rest are spread over the rings and wedges. What a safe room is comes from `SAFE_ROOMS8` in `data/floor8.json`, and how many from `SIZE8_CFG`. Each region's Legendaries and its Unique are in the Bestiary with full stat lines and hits: a Legendary on a county boss's points (5 a level) and a Unique, a demigod in the books, on a floor boss's (9). A zone's own creatures are statted by their card's rarity, not as ordinary mobs: Common and Uncommon on 2 points a level, Rare and Very Rare on 3, Mythic on 4. Every one of them, a Unique included, hits as a mob does: one attack a round, a Common on d6s and the rest on d8s, times the floor's multiplier. A rarer creature is stronger by its points, which are its health and what it adds to a hit (`card_builds` in `FLOOR8_CFG`). Every card has a bond, or two, out of eighteen marks (Kin, Ember, Tide, Spark, Thorn, Rime, Brawl, Blight, Loam, Gale, Omen, Hive, Flint, Veil, Wyrm, Hollow, Iron, Glamour), the creature's own wherever it's caught and given by what the creature is: Killer Whales are Tide + Hollow, the Yeti Rime + Brawl. The **Totem Synergies** section says what two or three of a bond out together do, what each pairing does, which two bonds each is strong against (25% more damage, `strong_bonus`), and which of each region's creatures carry which. Each creature's bonds are `CREATURE_BONDS` in `data/floor8.json`; one added to the bank without an entry there gets a single bond by its name. A Mythic, Legendary or Unique card has a personality, which says how the totem behaves once it's out. Bonds and personalities are `TOTEM_BONDS` and `TOTEM_PERSONALITIES` in `data/floor8.json`, and both can be changed on a card in the edit panel.
  - **Where on Earth:** a squad is somewhere different in each phase, and the floor has three maps.
    - **Phase 1** is in the region the squad picked for itself. In the books that's one of 293 regions all over the Earth; here it's any of the 60 places in `data/floor8.json`. `--place Havana` (or **Starting place** in the app and on the page) picks it, and the place says which folklore region it's in. `--list-places` names them all. Left alone, the seed picks.
    - **Phase 2** is somewhere else. The squad is offered three other regions, each of a different folklore and none its own (the books' announcement says "at least two"), and goes to one. That region has a map of its own, **Phase 2 region**, with its own zones and creatures; the deckmasters, the vending machine and the key are on it, not on the squad's own map. Its two stairwells belong to the squads that started there.
    - **Phase 3 with a key** is back on the first map: the race home, below.
    - **Phase 3 without a key** is a third region. The squad is offered two or three, none of them its own or one Phase 2 offered, where key-holders are racing home. It's placed at a key-holder's stairwell door in the one it picks, with other squads after the same key; the stairwell opens to that squad's key only, so the way down is to take it. The write-up gives how many squads there have keys, two to four key-holders by the map's size (crawlers, levels, six totems, where each is dropped, the way to its stairwell, how many wait at its door and what it means to do), whose door the party is at, and the squads there with it. The map, **Phase 3 region, without a key**, numbers each key-holder's drop and draws its line home, the party's in red.
    - **Picking:** the write-up takes the first region offered each time and lists the others. `--phase2` and `--phase3` take another, by its number as offered or by name (`--phase2 2`, `--phase3 Bergen`); the app and the page have a 1st/2nd/3rd pick for each, and **Choice** under Phase 2 or No key in the edit panel takes a number or a name. A place that wasn't offered works too, and the write-up says it was the DM's call. Another pick deals that region again and nothing else: a region is the same on a seed however the squad gets to it.
    - Each is dealt on a stream of its own, so the squad's own region is what it was on any seed. A floor file from before this has its deckmasters lifted out of the squad's zones and gets the regions a fresh build would.
  - **Phase 3, the race home:** the countdown's last four days, from midnight on December 26th. Fewer than half the region's squads (a quarter to 45%) have their key; each is dropped at a random point in the region and races home to the stairwell by its own start, which the key opens for that squad alone. Every other squad is a **blocker**: at midnight it's placed at a key-holder's stairwell door, as many to a door as there are blockers to key-holders, with its six totems and the cards it has left, and its only way down is to take that squad's key before the floor collapses. The write-up says how many hold keys and how many block each door; where the party is dropped and how far it is in a straight line to their stairwell, in km, miles and hours on foot at 5 km/h, through which zones; which rival squads have keys and race home, which block the party's door and which block someone else's; and, for a party with no key, points to the region it goes to instead. **At your door** lists the squads waiting there, each with its crawlers and their levels, six totems (Common to Mythic, rarest first; a rival keeps what it caught) and how it means to stop you. The map marks the drop, draws the dashed line home, and says under the map how far it is and how many wait; a click on either opens Phase 3 in the edit panel. Dealt on a stream of its own, so nothing else on a floor moved; a floor file from before Phase 3 gets what a fresh build of its seed would. The blocking squads' names, logos and tactics are `BLOCKER_SQUADS`, `BLOCKER_LOGOS` and `BLOCKER_TACTICS` in `data/floor8.json`.
  - **Card rarities:** T'Ghee cards come in seven rarities: Common, Uncommon, Rare, Very Rare, Mythic, Legendary and Unique. Each region's creatures are banked by rarity. Its Common and Uncommon creatures, three of each, and two of its Rares are local animals whose real name, taken literally, is what they do: Monk Seals (seals that know martial arts) in the Caribbean, Poison Dart Frogs (play darts, poisoned) in Latin America, Moon Bears (moon you, then maul you) in East Asia. Everything rarer is supernatural: the rest of the Rares, four Very Rare, four Mythic and five Legendary. Its one Unique is a local legend: the Kraken, Scylla, Baba Yaga, the Loch Ness Monster, Bulgasari, the Yeti, the Simurgh, Anansi, La Llorona, the Lusca, Bigfoot or Kurangaituku.
  - **Where they live:** rarer creatures live farther out. Every zone holds two, each written up with its totem card: Common and Uncommon in ring 1, Rare and Very Rare in ring 2, Very Rare and Mythic in ring 3. Legendaries keep their places in the outer rings, and the Unique keeps to one outer zone, away from them where it can be, at level 90 to 99. Rival squads carry what they've caught, Common to Very Rare. The map shows each zone's rarer creature, its commoner one after a "+", and marks the Unique. The banks are each region's `creatures` in `data/floor8.json`. A floor file from before rarities gets the creatures a fresh build of its seed would, and its rival squads keep their totems.
- **Floor 9** (Faction Wars) — the nine-slice pie around Larracos, warlords, stance paths.
- **Floor 10** (Don't Come In Last) — seven-heat race season, garage/vehicle/upgrades.
- **Floor 11** (A Parade of Horribles) — parade route, judges, arena boss.
- **What's switched on** — every floor's write-up says which of the dungeon's systems are new on that floor, which have gone, which are still on from earlier floors, and what the next floor brings: sponsors from Floor 4 (a second on 5, a third on 6), the leaderboard and personal spaces from 4, races and classes on 3, guilds and the thirty-member party cap on 6, the Desperado Club's levels on 3, 6 and 9, and so on. The floors come from the DCC Database's Crawler, Safe Rooms, Sponsors, Guilds, Marketplace and Game Guide pages. Where two pages disagree, the System's own announcement wins: personal spaces go on sale on the Fourth Floor. There is no blood bar: an earlier version gave Floors 6 and 8 one that drained in safe rooms, but nothing in the Database has one, so it is gone.
- **Shops and prices** — from Floor 3, where marketplaces open, every write-up has a price list and the rules for buying and selling. From the books:
  - general stores are everywhere and buy anything, but sell at three times a specialist's price;
  - specialists are only in settlements;
  - merchants have only so much gold to buy with;
  - a shopkeeper exaggerates unless the crawler's Charisma beats the shopkeeper's level;
  - a personal space costs 50,000 gold.

  The books name no item prices, so those are this project's own. An item's list price is about the gold in a loot box of its tier on that floor (5 × the kind's factor × Floor ^ tier), so finding an item is worth about as much as finding the gold. Kind factors run from potions at ×0.5 to offworld goods at ×2. A general store pays a quarter of list. Charisma moves both buying and selling by the stat rules' 2% a point. An opened box says what a general store would pay for everything in it. The numbers live in `SHOP_RULES` in `data/common.json`.
- **Campaigns** — other crawler teams carry from floor to floor, keeping who they are and where they stand with the party, until their luck runs out. From Floor 3 they carry a party of named races and classes too, and from Floor 4 a Top Ten leaderboard with bounties tracks who is ranked, who fell off and who came back. See [Campaigns](#campaigns).
- A **desktop app** (`dcc_mapgen_gui.py`) wrapping all of the above: pick a floor and size, generate, and read the write-up and browse every map without leaving the window. See [Desktop app](#desktop-app).
- **Make a floor your own** — rename a boss, raise a level, rewrite a description or a quest in the app's edit panel and watch the write-up and maps redraw, or save the floor as a **floor file** and edit it in any text editor. See [Floor files](#floor-files-make-a-floor-your-own).
- Every floor supports `--seed` for reproducible maps — byte-for-byte, and [tested](#tests) as such — and `--image`/`--save` for SVG or PNG output (PNG needs the optional `resvg-py` package). The seed is per floor: one seed carried across a whole campaign gives a different dungeon on each floor.
- `--rooms-for` can (re)generate just the room-level detail for one neighborhood from a floor you already generated and are playing, without touching the rest of the data. The new rooms keep the old ones' crossings and chamber ways: the Entrance is still the way in, a way stays in the room it was in while that room can still have it, and any that had to move are listed, since the rest of the write-up still names the old rooms.

Word banks (names, mobs, bosses, loot, room flavor, etc.) live in `data/*.json` — edit those to add or reskin content without touching the code.

Mob vocabulary is shared rather than kept per floor. `data/common.json` holds `MOB_NOUN`
and `MOB_ADJ` grouped by where a word can show up — `anywhere`, `urban`, `rail`,
`jungle` — and `FLOOR_MOB_TAGS` says which of those each floor draws from, and how
heavily:

```json
"FLOOR_MOB_TAGS": { "4": { "anywhere": 2, "rail": 3 } }
```

The tag is picked first by weight, then a word from it, so the Iron Tangle leads with
porters and signalmen but still turns up the occasional Hazard-Pay Shark. To add a mob,
drop it under the tag it belongs to; to give a floor a new habitat, add the tag to both
banks and list it for that floor.

A mob's quirk and the System's description of it come from `MOB_QUIRKS` and
`SYSTEM_DESC` in the same file, 100 quirks and 120 descriptions, and a floor deals
them: no two mobs on a floor share a quirk or a description until its bank runs out.
The land around a Floor 3 or 6 settlement, dealt on its own stream, takes what the
floor's own mobs haven't got first.

`BOSS_MECHANICS` is split the same way, into `any` and `grand`. Neighborhood bosses
draw only from `any`; borough, city and top-tier bosses take one `grand` mechanic —
the arena-scale ones that reshape a room — plus one ordinary one. A floor deals them
from a shuffled deck, so it runs through every mechanic before repeating any, and a
boss run is not the same fight over and over.

Boss *names* are built the same way. `BOSS_NAME_FORM` holds the shapes a name can
take, with a weight each, and a floor deals them from a deck so it works through all
of them before reusing one:

```json
["{first} {title}", 6],
["The {adj} {noun} {title}", 4],
["{first} \"{nick}\" {surname}", 2],
["{first} and {second}, {title}", 1]
```

The placeholders are filled from `BOSS_FIRST` (137), `BOSS_TITLE` (152),
`BOSS_SURNAME` (70) and `BOSS_NICKNAME` (36), plus the floor's own adjective bank
and the mob the boss leads. A first name or a title spent on one boss is not reused
on that floor, so no two bosses read as the same person, and a name longer than 50
characters is rerolled — stacking a title onto an already multi-word mob produced
*The Burning Goblin Bomb Bard the Non-Disclosure Agreement*. Floor 11's single
Marshal has its own shapes in `PARADE_BOSS_NAME`.

Quests on Floors 3 and 6 work the same way. A town posts three, six or nine of them
by size, so a large floor carries about thirty across seven towns — far more than
`rng.choice` on a ten-entry bank can fill without repeating. Objectives, items,
rewards, flavor lines, giver trades and title forms are each dealt from their own
per-floor deck, and the banks are sized to outlast a large floor:

| bank | entries | | bank | entries |
|---|---|---|---|---|
| `QUEST_OBJECTIVE` | 52 | | `QUEST_REWARD` | 40 |
| `QUEST_ITEM` | 50 | | `QUEST_FLAVOR` | 40 |
| `QUEST_GIVER_ROLE` | 42 | | `QUEST_RELATIVE` | 24 |
| `QUEST_TITLE` | 22 | | | |

`QUEST_TITLE` is new — the five title forms used to be inlined in the code and all
keyed off the giver's trade or the town, which a nine-quest town repeats at once.
Titles can now name the thing the quest is about (`{item}`, `{mob}`, `{region}`),
and a form is only used if the objective actually mentioned that thing, so you never
get *The Price of the Town Charter* over a boundary dispute with no charter in it.
Note that `{settlement}` in an objective means *somewhere else* while `{town}` in a
title means the place posting the quest.

### Loot boxes

Every floor's write-up has a **Loot Boxes** section, and every boss names the box it
drops. The rules are canon: boxes open only in a safe room or a guildhall, opening
is all or nothing, the type says what is inside and the tier says how good it is,
and a Benefactor box outranks every other type tier for tier — a Bronze Benefactor
box beats a Gold Adventurer box.

`LOOT_BOXES` in `data/common.json` holds eleven box types, each with the floor it
first appears on: Benefactor and Bounty boxes arrive with sponsors and the
leaderboard on Floor 4, Venison a floor later. Boss drops climb with both the boss's
tier and the floor's depth — Floor 1's neighborhood bosses drop Bronze, as the books'
first one did; Floor 11's Marshal drops Legendary — and no boss drops Celestial.

A floor **suggests** boxes and never rolls them. Its write-up ends the loot section
with a table of every box it names — boss drops, quest rewards, achievement
rewards — grouped, so a DM can see the floor's loot at a glance. What goes *in* a
box is rolled separately, after the DM has decided what the box is: hand out the
Silver Boss Box as suggested, or make it Gold, or make it a Weapon box, then open it.

```
python dcc_mapgen.py --open-box "a Silver Boss Box" --floor 3   # pasted straight off a write-up
python dcc_mapgen.py --open-box "Gold Weapon" --count 3 --floor 6 --seed 7
```

```
- **Celestial Weapon Box** — Celestial: **Marjorie's Mistake**, a meat cleaver (pauses
  the floor's countdown for its owner once; shows its owner every crawler on the floor;
  turns one of its owner's achievements into its Platinum version). Platinum: a scroll
  of short-range teleport; a potion of water breathing; a vial of liquid luck.
  **279,936 gold**.
```

In the desktop app the **Loot Boxes** tab does the same: it lists the current floor's
boxes and fills in the floor, picking one fills in the tier and type, and any of them
can be changed before **Open**. Because nothing about a box touches the floor,
rolling one can never move a map.

**What a box holds.** One item is at the box's own tier and of the box's type. Every
other item is lesser, and rolls two things: its tier, evenly, from the box's range —
so a Celestial box never holds a second Celestial — and what kind of thing it is.
That second roll is what keeps a box from being one great item and a pile to pawn:

| A lesser item is… | Chance |
|---|---:|
| the same kind as the main item (a Weapon box: another weapon) | 15% |
| another piece of equipment — armor, accessories, weapons — other than that kind | 35% |
| a consumable: a potion, a scroll | 50% |

Equipment leaves out the main item's own kind, so a Weapon box reaches another weapon
only through the 15% rather than about 27% of the time. For a Boss box, which mixes
weapons, apparel and magic, "the same kind" is whatever its main item turned out to
be. The line groups items under the tier each rolled, best first, since a potion or a
tool says nothing about its own tier.

| Tier | At the box's tier | Lesser items | Each rolled from | Gold, from Floor 2 |
|---|---:|---:|---|---|
| Bronze | 1 | 2 | Bronze | (1–10) × Floor |
| Silver | 1 | 3 | Bronze | (1–10) × Floor² |
| Gold | 1 | 4 | Bronze, Silver | (1–10) × Floor³ |
| Platinum | 1 | 3 | Bronze to Gold | (1–10) × Floor⁴ |
| Legendary | 1 | 2 | Silver to Platinum | (1–10) × Floor⁵ |
| Celestial | 1 | 3 | Gold to Legendary | (1–10) × Floor⁶ |

Floor 1 boxes hold no gold. A Benefactor box pays the gold of the tier it opens at,
and a Bounty or Venison box holds its bounty rather than a roll. Each floor's
write-up prints the gold range for its own floor beside the tier table — on Floor 6
a Bronze box holds 6–60 gold and a Celestial one 46,656–466,560. The counts, the
lesser tier ranges, the 15/35/50 split and the gold formula are all in `LOOT_BOXES` in
`data/common.json`.

Boxes are the most generated thing in the project — a large Floor 1 names about 37,
a huge one about 100 — so the banks are sized for volume: 460 items in ten pools and
154 enchantments. Consumables carry the most, being half of every lesser item, so
they have the biggest bank: 136, most of them in the low band that early floors'
Bronze and Silver items draw from. A roller keeps its decks for as long as it runs, so boxes opened
together with `--count`, or in one app session, work through a whole pool before
repeating anything; every box a large Floor 1 names comes out of one session with no
item twice.

Enchantments are tagged by what they can sit on (`weapon`, `worn` or `any`), so a
jacket never "deals extra damage on a hit" and a scroll never "silences its owner's
footsteps". Items that take no enchantment — potions, tools, explosives, oddities —
come in low, mid and high bands: a plain headline item sits in its box's band, so a
Gold Sapper's box leads with mid-band kit, while the Bronze filler draws from the low
band. Achievement boxes the banks already award (Shoe,
Sapper's, Goblin, Lucky Bastard…) open from pools that match their names, and any
name the bank does not know still opens, from the Adventurer pools.

**Benefactor boxes.** A sponsor can see what their crawler is about to face, and a
DM handing over a Benefactor box is usually setting up something specific. Prepare
the box for it:

```
python dcc_mapgen.py --open-box "Silver Benefactor" --for "the undead" --floor 6
```

```
- **Silver Benefactor Box** *(opened at Legendary; prepared for the undead)* —
  Legendary: **Lettice's Punchline**, a bundle of incense (the undead cannot touch its
  owner; +10 to Charisma while visible, which sponsors notice). Platinum: a scroll of
  turn undead. Silver: a vial of holy water. **15,552 gold**. From the Society for
  Earthling Appreciation: "They don't stay down."
```

The main item takes a counter as one of its enchantments, every lesser item is a
counter to the same threat at the tier it rolled, and the sponsor signs a note that
hints without telling — they are not allowed to just say. There are twelve threats:
fire, cold, poison, undead, water, darkness, falls, traps, swarms, giants, flyers and
casters, each with counters at three power levels in `LOOT_BOXES.benefactor`.
Unprepared, a Benefactor box is the ordinary one, with a sponsor's compliments.

From Floor 4, where sponsors start, each floor's write-up suggests what to prepare
for. It reads the floor's own bosses, mobs, hazards and features for words that
point at a threat and lists the strongest, with the line that shows it best:

```
| Prepare for | Signs | For example |
|---|---:|---|
| `--for poison` (poison and gas) | 9 | Flora: Spore clouds at dusk: a slow disease debuff unless yo… |
| `--for water` (deep water) | 9 | River: runs through here; crossing is no crossing:… |
| `--for giants` (something huge) | 4 | Dr. Havel-Sung's party (Half-Giant, 3 hunters, Level 50) |
```

It suggests; the DM picks. Floor 8, Ghosts of Earth, comes out undead every time;
Floor 11's parade, with nothing in particular to prepare for, suggests nothing. The
sections every floor shares — the crawler roster, the loot rules that name all twelve
threats, the stat rules — are left out of the reading. So are names (a warlord called
Peregrine Ember is not a fire hazard), single stray words, and a handful of words
measured as false signals: "pit" is Floor 10's pit lane, "after dark" is about night,
"Blind, but hunt by sound" is a mob quirk. The signal words for each threat are in
`LOOT_BOXES.benefactor.threats.<threat>.signs`. In the app, the threat suggestions
head the Loot Boxes tab's list; picking one sets up a prepared Benefactor box.

**Fan boxes.** A Fan box is the audience's call. Set how much they liked whatever
earned it, and they vote twice: two likes is good, two dislikes bad, a split neutral.

| Liked | Good | Neutral | Bad |
|---:|---:|---:|---:|
| 90% | 81% | 18% | 1% |
| 70% | 49% | 42% | 9% |
| 50% | 25% | 50% | 25% |
| 30% | 9% | 42% | 49% |
| 10% | 1% | 18% | 81% |

Good is one useful item — equipment or a consumable — at the box's tier. Neutral is
one harmless thing, probably at the crawler's expense: *a framed photo of your ex,
signed "thinking of you"*. Bad costs them, and costs more the bigger the box — a
Bronze Fan box glitter-bombs the crawler until the next safe room; a Legendary one
might reanimate their ex, armed and still upset about the thing. Good and neutral
boxes carry the floor's gold; a bad one does not.

```
python dcc_mapgen.py --open-box "Gold Fan" --liked 70 --floor 6
```

In the app, both are on the **Loot Boxes** tab: a "Benefactor prepared for" list and a
"Fan box liked %" box that shows the odds as you type.

Floors 3 and 6 give every region a day mob and a `NIGHT_THREATS` line saying what
changes after dark. Most of those lines are the same mob behaving differently, but
some mean it is only there for half the cycle — and those need a second creature.
An entry tagged with a shift gets one rolled:

```json
["Dormant by day; at night they hunt in packs led by a Level +5 alpha.", "day"],
["At night they retreat to nests and the region's real predator comes out.", "night"],
"Night doubles their level and halves their loot."
```

The tag names the half the listed mob *doesn't* cover, so the first line gets the
region a daylight mob and the second gets it an after-dark one. Plain strings get
nothing extra. About three regions on a large floor come out with two mobs on the
same level band. The second of those entries used to end with the parenthetical
"(roll a second mob)", which is a generator asking the table to finish its job;
[a test](#tests) now fails on any line that asks for a roll, and on any new line
that says a region empties out without carrying a tag.

Loot themes (`LOOT_THEMES`, 58) and room features (`NOTABLE_FEATURES` for Floors 1–2,
`RUIN_FEATURES` for Floors 3 and 6) are dealt from a deck for the same reason. They
used to be fifteen entries sampled per cell, so a large Floor 3 covered 18 regions
with 11 loot themes and used one of them three times. A floor now works through the
bank before repeating anything, and past that — a continent is 400 neighborhoods —
the repeats are spread evenly instead of clumping.

## Examples

| Main map | Room detail (per neighborhood) |
|---|---|
| ![main map example](sample/floor1_large_seed914613.png) | ![room detail example](sample/floor1_large_seed914613_room_A.png) |

(`sample/floor1_large_seed914613.md` in this repo is a full sample write-up for a large dungeon if you want to see the Markdown output.)

## Installation

### Option A: run from source (any OS)

Requires Python 3.9+.

```
git clone https://github.com/MumblesCrzy/DCC_Mapgen.git
cd DCC_Mapgen
pip install -r requirements.txt   # optional, only needed for PNG output
python dcc_mapgen.py --floor 1 --size medium
python dcc_mapgen_gui.py          # ...or the desktop app
```

### Option B: standalone executable (Windows or Linux)

Check the [Releases](../../releases) page for bundled builds — no Python install required. Each platform ships two: `dcc_mapgen` (the command line) and `dcc_mapgen_gui` (the [desktop app](#desktop-app)). All are built automatically from this repo via GitHub Actions.

On Linux the desktop app needs your distribution's Tk package if it isn't already present (`sudo apt install python3-tk` on Debian/Ubuntu); the command-line build needs nothing.

### Option C: in a browser, phones included

Nothing to install: open **https://mumblescrzy.github.io/DCC_Mapgen/**. It does what the desktop app does, campaigns included; see [Web page](#web-page-phones). It is also the one to use with a screen reader.

## Desktop app

```
python dcc_mapgen_gui.py
```

![the desktop app showing a large Floor 1 map](sample/gui.png)

Floor, size and seed are always on the left; the options below them swap to match the
floor you picked, so you only ever see settings that affect the map in front of you.
**Generate** fills the *Maps* tab and the *Text* tab, and **Save output...** writes the
same `floorN_size_seedS.md` plus map files that `--save` produces on the command line.

Using a screen reader? The desktop app can't be read by one; the
[web page](#web-page-phones) can.

- The map dropdown lists every map the floor produces — the overview plus one room map
  per neighborhood on floors 1–2, or the seven heats on floor 10.
- **Fit**, **1:1** and **+**/**−** zoom; each step re-renders from the SVG rather than
  scaling pixels, so text stays sharp however far you zoom in. Drag to pan, scroll to
  scroll, ctrl+scroll to zoom.
- The seed box is filled in with the seed that was used, so a map you like can be
  re-rolled or tweaked without hunting for it.
- On floors 1–2, the **stairwell chance** and **borough boss rate** sliders run 0–100%,
  in whole percents: a click on the track or an arrow key moves one percent. They are
  `--stair-chance` and `--borough-boss-rate`, which take the same thing as a fraction
  (50% is `0.5`).
- **Edit floor** (above the map, or **Edit → Edit this floor**, Ctrl+E) opens a panel
  to the right of the map where you can change anything on the floor and see it
  redrawn. You can also click a part of the map to edit it. See
  [Editing in the app](#editing-in-the-app).
- **File → Re-roll rooms from a saved floor** is `--rooms-for` in the GUI: point it at a
  floor 1–2 Markdown file this app wrote and re-roll one neighborhood's rooms. They keep
  the neighborhood's crossings and its ways into boss chambers, and say which moved.
- The **Loot Boxes** tab lists every box the current floor names; pick one, change its
  tier or type if you like, and open it. See [Loot boxes](#loot-boxes).
- The **Campaign** tab carries crawler teams between floors. It is where you change
  where a team stands with the party, add a group met at the table, and rewrite a
  group's crawler count, latest report or fate — alive or dead. See
  [Campaigns](#campaigns).
- The **Leaderboard** tab is the campaign's Top Ten from Floor 4, and everyone who
  has ever been on it. Rank anyone, take them off, set their multiplier, kill them, or
  add a crawler of your own. See [The leaderboard](#the-leaderboard).

The inline preview uses `resvg-py` (`pip install -r requirements.txt`). Without it the app
still generates and saves everything — maps just save as SVG, and **Open in browser**
shows the map instead of the built-in preview.

`python dcc_mapgen_gui.py --self-test` (or `python gui_smoke_test.py`) drives the app
through a generate and checks the write-up, the map list and the rendered preview all
arrive — this is what CI runs against the packaged builds.

## Crew level: a floor for the crew you have

Every floor is written for the books' crawlers. Carl and Donut reach Floor 8 at about
Level 70, and that's the crew its zones, deckmasters and rival squads are set against.
A crew that's ahead of that, or behind it, would find the floor too soft or too hard.

Give the level of your crew's highest crawler as it arrives on the floor, and every
level on the floor moves by the difference from the level the floor is written for:

```
python dcc_mapgen.py --floor 8 --seed 42 --crew 100      # written for 70: every level 30 higher
python dcc_mapgen.py --list-crew-levels                  # what each floor is written for
```

In the app it's **Crew level**, under the size and seed; on the web page it's **Crew's
highest level** under **More options**. Both say what the floor in front of you is
written for. Left blank, the floor is as written.

| Floor | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Written for Level | 1 | 10 | 13 | 27 | 41 | 47 | 63 | 70 | 81 | none | 100 |

- **What moves:** mob bands, bosses, janitors, settlement guards and their mayors,
  Floor 6's hunters, Floor 7's swarm, Floor 8's deckmasters, keymaster, Legendaries,
  Uniques, blocking squads and key-holders, Floor 11's bosses, shopkeepers, and the two
  crawler levels the Bestiary measures bosses against. The Bestiary's stats, hits and
  cutoffs are worked out from the levels as moved.
- **What doesn't:** anything else. A band moved whole is rolled the same way, so the
  same seed gives the same map, mobs, names, loot and other crawlers at any crew level,
  and a mob keeps its build (a brute stays a brute, with more points). What a dead mob
  leaves behind on Floor 4 (grubs, hatchlings) stays at Level 1 or 2. Floor 10 is a
  race with no mob levels, and doesn't take a crew level.
- **By the same number of levels, not in proportion:** Floor 8's first ring is
  Level 40–50 for a crew at 70, and 70–80 for a crew at 100. The gaps between a floor's
  own levels stay as written.
- **Never below Level 1:** a crew far behind a low floor moves it as far down as its
  lowest mob allows, and the Summary says so.
- **The Summary's first line** says the crew level the floor was built for and how far
  its levels moved. A floor file keeps it, and the floor is drawn again the same way;
  the edit panel shows it but doesn't change it, since that would mean building the
  floor again.
- **The levels a floor is written for** are `MOB_BUILDS.crew_levels` in
  `data/common.json`: the leaderboard level of the floor before, which is Carl's at the
  end of that floor's book, and 70 for Floor 8. Change them there if your reading of
  the books differs.

## Floor files: make a floor your own

Every floor can be saved as a **floor file**, `floorN_size_seedS.floor.json`, which
holds everything the write-up and the maps are drawn from. Change anything in it —
a boss's name or level, a neighborhood's mob, a description, a quest — and draw it
again: the write-up and every map come out with your changes. The desktop app can
make those changes for you, so you don't have to open the file at all.

### Editing in the app

Generate a floor, or open a floor file, and click **Edit floor** above the map (Ctrl+E).
A panel opens to the right of the map:

- **The tree** lists the floor's parts, as the write-up names them: neighborhoods and
  their bosses, rooms and mobs; stations and trains; quadrants, castles and quests; and
  so on for each floor. Open a part to see what it holds.
- **Click the map** to pick a part there instead, on every floor. Pointing at a part
  names it; a click opens the panel on it. Dragging still moves the map. What a click
  can pick:
  - **Floors 1 and 2:** a neighborhood, its boss or its mob, or a borough, city or
    top-tier boss, by its marker or its line in the key; on a room map, a room (by its
    marker, its label or its line in the list) or a corridor encounter, and the tag of a
    crossing into the neighborhood next door, which opens the room it comes out in
    (double-click it to go to that neighborhood's room map), or of a way into a boss
    chamber, which opens that boss.
  - **Floors 3 and 6:** a settlement or region, a region's mob, boss and stairwell, a
    settlement's mayor, quests and outskirts mob, a boss named as wandering into a
    settlement's outskirts, the Elite, each line of the stairwell list, a settlement by
    its line in the guild key, and on Floor 6 a hunter party by its camp.
  - **Floor 4:** a line (by its name or the line itself), a station (its marker, its
    number, what it has, its stairwell), a ghoul station by its name over its column,
    the yards, the depot, the Station Mimic and 435's staff by their columns, a
    named train by its line in the key, and a hub by its line in the guild key.
  - **Floor 5:** a quadrant by its slice; its faction, mob, sites, castle and ruler by
    their lines; the castle by its marker; the factions by the line under the map.
  - **Floor 8:** a zone by its slice of its ring, a safe room by its numbered square,
    and Phase 3 by its drop marker or its line under the map; on Phase 2's map a deckmaster by its zone's DM line; on the
    map for a squad without a key, a key-holder by its numbered drop.
  - **Floor 9:** a team by its slice, and a stairwell chamber by its icon.
  - **Floor 10:** on each heat's map, the heat, a segment (its number or its hazard),
    and the field of rivals.
  - **Floor 11:** a route event (its dot or its words), the boss by the arena or its
    line, and the arena's roster.
- **Double-click a neighborhood** on the overview to go to its room map (the first
  click opens it in the panel too). **Right-click** a part for a menu: edit it, open
  its room map, or, on a room map, go back to the main map.
- **The part you picked lights up on the map**, wherever you picked it. If the map on
  show doesn't draw it, what holds it lights up instead: a room's neighborhood on the
  overview. A part off the screen is scrolled into view.
- **The form** below it has the part's values: names and descriptions as text, levels
  and counts as numbers, yes/no values as tick boxes, lists one item a line. Change
  what you like and click **Apply** (Ctrl+Enter). The write-up, every map and the
  Bestiary are redrawn with the change. **Revert** puts the form back as it was.
- **Rename everywhere.** If what you renamed is written anywhere else on the floor,
  for example a castle's name inside its ruler's name or a quest, the app lists where
  and asks whether to change it there too.
- **Undo** (Ctrl+Z) takes back the last change, and the one before that, up to 50.
- **Save output...** (Ctrl+S) writes the edited floor: the write-up, the maps and the
  floor file, so you can open it later and keep editing.
- **Locked values** are shown greyed out. They are what ties the floor together or lays
  out its map: a neighborhood's letter, a room's id and doors, a station's number, a
  line's colour, a quadrant's name. Change what is on the floor; where things are stays
  as generated.
- **A value of the wrong kind is refused** with what it should be ("Level should be a
  whole number, not 'lots'"), and nothing changes.

The campaign's record (other crawlers, the leaderboard, the board's news) isn't in the
panel: edit it in the **Campaign** and **Leaderboard** tabs, where a change carries to
the next floor.

The [web page](#web-page-phones) has the same editor in its **Edit** tab, and a tap on
its map does what a click does here; the editor works with a screen reader, which the
desktop app doesn't.

### Floor files by hand

- **Saving:** the desktop app's **Save output...** and the command line's `--save`
  write it beside the Markdown and maps. `--floor-file PATH` writes just the floor file.
- **Editing:** any text editor. It's JSON, laid out one value a line, and each part
  says what it is (`"__type__": "Boss"`), so you can find what you want to change.
- **Drawing it again:** **File → Open floor file...** (Ctrl+O) in the app, or
  `python dcc_mapgen.py --from my_floor.floor.json` with `--out`, `--image` or `--save`
  as usual. In the app, after editing the file, **File → Reload floor file** (Ctrl+R)
  redraws it.

What is worked out from the floor follows your edits: raise a boss's level and the
Bestiary stats it at the new level. What changes, and what doesn't:

- **Sentences with a name written into them keep the old name.** Some text is written
  once, when the floor is generated, with a name inside it, such as a quest that names a
  castle. Renaming the castle by hand doesn't change that quest; search the file for the
  old name to find every place it appears. (The app's edit panel finds them for you.)
- **Changing what is there is fine; changing the layout isn't, yet.** Adding or removing
  neighborhoods, stations or rooms, or moving them, changes the layout the map is drawn
  from.
- **An edited floor is no longer its seed.** The file is the floor now, and its seed only
  says where it started.
- **No campaign.** A floor file is drawn as it stands, so `--from` doesn't continue a
  campaign, and opening one in the app leaves the campaign alone.
- **Mistakes are named.** A value of the wrong kind says which one, e.g.
  `data.cells[1].level_range[0] should be a whole number, not "ten"`. A file can only
  build floor parts, so one passed around online can't make the app do anything else.

## Web page (phones)

**https://mumblescrzy.github.io/DCC_Mapgen/**

For phones and tablets, or any browser: pick a floor, size and seed, and the page
shows the map (pinch, the mouse wheel or the buttons to zoom, about where you point;
drag to move it; **1:1** for its own size), the write-up (with a list to jump between
sections), and the desktop app's other tabs: Loot Boxes, Edit, Campaign and
Leaderboard. **Save everything** downloads the write-up, the floor file and every map
as PNG, in a folder in one `.zip`, as the desktop app's Save output does; a map on its
own saves as PNG or SVG, and the write-up as Markdown.

**With a screen reader, use the web page.** It works with NVDA, JAWS, Narrator,
VoiceOver and TalkBack. The desktop app doesn't: Tk, the toolkit it is built with,
shows a screen reader nothing but the window's title.

- **Every map is also told in words.** **Read this map as text**, under the map, opens
  the write-up at the section that describes it: the Layout table on Floors 1, 2, 3
  and 6, a neighborhood's rooms (each with the rooms it connects to) for a room map,
  the lines, quadrants, zones, teams, heats or parade route on the other floors.
- **The layout is a table**, not a drawing in characters: rows run north to south and
  columns west to east, and each cell says what is there in words ("B: stairwell,
  boss, hunter camp"). A list under it says where each kind of place is ("Stairwells:
  A, B, P").
- **The write-up is headings, lists and tables.** Jump by heading, or use **Jump to a
  section**. Every table's first column is its row header, so moving down a column
  names the row too. A table too wide for the screen scrolls on its own and takes
  focus so the arrow keys can scroll it.
- **Focus goes where you are sent.** Generating says what was made ("Floor 4, medium,
  seed 4242: 1 map and a write-up"). Picking a suggested box says which and moves to
  **Open**. The tabs take the arrow keys, Home and End.

- **Add to Home Screen** installs it like an app, and after the first visit it works
  offline.
- **Floor files.** **Save floor file** downloads the floor as a `.floor.json`, the same
  file the desktop app and `--save` write: edit it in any text editor, and **Open a floor
  file** draws it again, here or in the desktop app. See
  [Floor files](#floor-files-make-a-floor-your-own).
- **Re-roll one neighborhood's rooms** from a Floor 1 or 2 write-up you saved: pick the
  `.md` file and a letter. The new rooms keep the neighborhood's crossings and its ways
  into boss chambers, as the desktop app's re-roll does, and any that had to move are
  listed.
- **Edit** (the fourth tab) is the desktop app's edit panel for a phone: a trail back to
  the floor, the parts of the part you're on as buttons to step into, and its values as
  a form. **Apply** (or Enter) draws the write-up and every map again with the change;
  renaming something written elsewhere on the floor asks whether to change it there too;
  **Undo** steps back through every change. Locked values, the ones the map is laid out
  by, are shown but can't be changed. Save floor file keeps the edits, and so does a
  reload. It works with a screen reader: stepping into a part moves to its name, and
  what each change did is read out under the form.
- **Tap the map** to pick a part there: a small menu offers to **Edit** it, to **Open**
  the map that shows it up close (a neighborhood's rooms, or the neighborhood next door
  from a crossing's tag), or, on a room map, to go **Back to the main map**. A drag
  still pans, and with a mouse, pointing at a part names it. The part being edited is
  outlined on the map. What a tap can pick is what a click picks in the desktop app,
  on every floor.
- **A reload brings back what was on show**, a floor (edits and all) or re-rolled rooms,
  kept in that browser on that device. A floor too big to keep there says so; Save floor file keeps
  it anywhere.
- **Same seed, same floor.** The page runs this repo's `dcc_mapgen.py` itself, in the
  browser, through [Pyodide](https://pyodide.org) (Python compiled to WebAssembly).
  There is no server, and nothing is sent anywhere.
- The first visit downloads Python, a few megabytes, and takes a few seconds to start
  on a phone. After that it is cached.
- **Every option the desktop app has**, under **More options**, shown for the floors
  that take it: the countdown, the crew's highest level, mob levels, and Floor 8's folklore region, starting place and
  picks of region for Phases 2 and 3; on Floors 1 and 2 the
  boss-chamber stairwells and the neighborhood stairwell and borough boss sliders; Floor
  9's warlord names, wildcard faction and projected winner and runner-up (picked from the
  factions, the only names the generator takes); Floor 10's vehicle and party size.
- **Campaign and Leaderboard**, the desktop app's tabs: start a campaign or open a
  campaign file, and every floor generated carries its groups on. Pick a group to change
  its standing ("us" for the players' own), crawler count, fate or latest report; add a
  group met at the table; and on the leaderboard re-rank a crawler, change their
  multiplier, kill them or bring them back, or add one. The campaign is kept in the
  browser, as the floor on show is, and comes back on a reload; **Save campaign file**
  downloads the same file the desktop app reads and writes, so a campaign moves between
  the two. Opening a floor file doesn't touch it.
- **Loot Boxes** opens boxes on the visit's roller, as the desktop app's tab does, with
  **Copy** for everything opened and **Clear**.
- What only the desktop app has: its menu's keyboard shortcuts, Reload floor file (open
  the file again instead) and Open in browser (the page is one). The Massive and
  Continent sizes work, but make 257–401 maps, so they are slow on a phone.

How it is built and checked:

- `web/` holds the page: `index.html`, `app.js`, `style.css`, and `web_api.py`, the thin
  layer the page calls in Python. `python web/build_site.py` assembles it with the
  generator and its `data/` into `_site/`, which `python -m http.server --directory
  _site` serves locally.
- `.github/workflows/pages.yml` publishes it to GitHub Pages on every release tag, or
  by hand from the Actions tab. One-time setup: **Settings → Pages → Build and
  deployment → Source: GitHub Actions**, and, so that a tag may publish, **Settings →
  Environments → github-pages → Deployment branches and tags → Add deployment branch
  or tag rule → Ref type: Tag, pattern `v*`**. Without that rule the tag's deploy is
  turned away ("not allowed to deploy to github-pages due to environment protection
  rules"); run the workflow by hand on `main` instead.
- Before it publishes, and on every push, CI checks that the generator gives every
  [golden](#tests) floor byte for byte under Pyodide (`web/check_pyodide.mjs`), and
  drives the built page in a phone-sized browser, online and then offline
  (`web/smoke_test.mjs`). Along the way it runs [axe-core](https://github.com/dequelabs/axe-core)
  over the page as it starts, with a map on show, the write-up and the loot boxes, in
  the light theme and the dark, and checks the keyboard and focus behaviour above.

## Campaigns

Every floor reports the other crawler teams sharing it. A campaign follows those
teams from floor to floor, so the group the party traded with on Floor 1 is still
out there on Floor 6 — or died on Floor 4 and is remembered for it.

```
python dcc_mapgen.py --floor 1 --size medium --campaign mycrawl.json
python dcc_mapgen.py --floor 2 --size medium --campaign mycrawl.json
```

The file is created on first use, so the same flag starts a campaign and continues
one. Every team still alive comes onto the next floor keeping its name, who they
were before the Collapse, and where it stands with the party; only its fate is
dealt again. A team whose fate comes up fatal leaves the floor but stays on the
roster, with the floor it died on.

The party also meets new groups on every floor, not only when deaths have left
room — 8.1 million crawlers enter Floor 1 and no party can know a fraction of them.
So a roster turns over rather than dwindling: it settles at about four teams on a
medium floor and eight on a large one, whatever the dice do.

Teams that have already lived through a floor or two are harder to kill than ones
the party has just met — around three times harder, once a team is four floors in.
Harder, not safe: a veteran still dies, and roughly half of full Floor 1-to-11 runs
end with one of the original groups still out there.

Standing is the part the party changes in play. Befriend the group that attacked
them on Floor 2, or fall out with an ally:

```
python dcc_mapgen.py --floor 3 --campaign mycrawl.json --standing "Thistle=allied"
```

A unique partial name is enough. The five standings that come with reaction text are
`hostile`, `territorial`, `wary`, `friendly` and `allied`, but any wording is
accepted — a table that decides a group is "owed a favour" can write that.

One more standing is offered, and it isn't a stance towards the party: **`us`** is the
players' own group. Put the party on the roster with **Add group...**, or set any
group to `us`, and it comes to every floor without being dealt anything: no report,
no fate, no crawlers. It isn't written up among the other crawlers, and it doesn't
take one of the floor's places, so a campaign that starts with only the party on the
roster meets the same groups as one that starts empty. Its crawler count stays a
plain number at any depth, since the players pick their own races and classes. The
generator never deals it onto the leaderboard; put the party's crawlers on the list
yourself, and they stay there while the party lives. Move it to any other standing
and it's dealt like any other group from the next floor on.

In the desktop app this is the **Campaign** tab: open or start a roster, and every
floor generated afterwards carries it. The table lists everyone met so far, the dead
greyed out with the floor that killed them, and standing is editable there. The
[web page](#web-page-phones) has the same tab; it keeps the campaign in the browser,
and **Save campaign file** downloads the same file, to keep or to open in the app.

Not every group the party meets comes out of the generator. **Add group...** adds one
met at the table — a name, who they were before the Collapse, how many crawlers are
in it, where they stand with the party, the floor they were met on, and their latest
report. From the next floor generated on, an added group is carried like any other:
dealt a fresh report each floor, picking races and classes on Floor 3, able to
thrive or die. What the generator never does is rename it or re-deal its standing,
which it does to every group it has just met itself. Added groups are marked
"(added)" in the table.

Any group's **crawler count**, **latest report** and **fate** — steady, thriving,
costly or fatal — can be rewritten from the same panel as its standing. Fatal kills
the group on the floor it was last seen, and it stops carrying; any other fate brings
a dead group back, which is how you undo a mistake or run a resurrection. The edit
corrects that floor's entry in the group's history rather than adding a second one,
and marks it as yours. Either way, the next floor generated deals every living group
a fresh report.

The crawler count works differently either side of Floor 3:

- **Floors 1–2.** Nobody has a race or class yet, so the count is only a number.
  The floor prints it under the group ("Five crawlers."), each report moves it the
  way it would move a party — a costly floor costs one — and Floor 3 deals exactly
  that many crawlers instead of rolling the group's size. A group the generator met
  has no number at all until Floor 3, unless you give it one.
- **Floor 3 and deeper.** The count is the crawlers. Raising it deals newcomers who
  share no race or class with anyone already there, as a merge does on a generated
  floor; lowering it drops the most recent to join first. A group added on Floor 3
  or deeper is dealt its races and classes as soon as you add it — with the level 6
  upgrades already taken past Floor 6 — and one added with the count left blank is
  sized by the generator on the next floor, like any other.

![the Campaign tab, five floors into a run](sample/gui_campaign.png)

Carrying a campaign never changes the floor itself. Teams are dealt from their own
random stream, so the same seed gives the same map and the same everything else
whether or not a campaign is open.

### Races and classes

Floor 3 is where the System makes every surviving crawler choose a race and a
class, so from Floor 3 down each team is listed with the crawlers in it:

```
- **Day 1 — Team Grayson Park** (*territorial*) — formed from a laundromat and the people waiting on the dryers; holed up out at the edge of the map, waiting out something they have no intention of fighting.
  - Four crawlers: a Harpy Rogue Trapmaster, a Changeling Former Child Actor, a Satyr Explosives Engineer, an Ashkin Hired Mercenary.
```

The race is a permanent transformation and is never rerolled — a Gnoll met on Floor
3 is still a Gnoll on Floor 11. The class can move, but only the way the System
moves it: `CRAWLER_CLASS_UPGRADE` in `data/common.json` maps the classes with a
documented level 6 upgrade onto what they become, and a team standing on Floor 6 or
deeper has taken it. A Pit Fighter met on Floor 4 is a Pit Champion by Floor 6.
About two teams in five field someone who upgraded.

The party itself grows and shrinks with what the floor's report says happened to
the group, so the two never contradict each other. A report can say so explicitly:
a status in `TEAM_STATUS` written as `[text, delta]` moves the headcount by that
much, and `[text, delta, "upgrade"]` marks one that claims a class upgrade and
makes sure somebody in the group can show it. Anything left as a plain string
falls back to what its outcome usually costs — a `costly` floor takes one crawler,
the other three outcomes leave the group as it was. A group is never thinned past
its last survivor; that is what `fatal` is for.

```json
"costly": [
  "loses their healer to a trapped loot box {where}",
  ["reduced to one survivor, still moving {where}", -6],
  ["burns every consumable they own getting clear {where}", 0]
]
```

The race bank (`CRAWLER_RACE`, 46 entries) and the class bank (`CRAWLER_CLASS`, 102)
are both in `data/common.json`. The classes are taken from the series' own list;
the races are anchored on the ones the books name and filled out with picks the
System would plausibly offer. Both are ordinary word banks — edit them.

### Crawler stats

Every floor's write-up ends with a **Crawler Stats** section: a one-page rules
reference for running the party and the teams the campaign is tracking. Five stats,
every effect given per point, no hidden modifier tables.

| | per point |
|---|---|
| **STR** | comfortable lift `STR x 60 lb`, max lift `STR x 75 lb`, +1 melee damage per 3 |
| **CON** | max health `CON x 15`, out-of-combat regeneration `CON x 2` per hour |
| **DEX** | +1 ranged/thrown per 3, +1 dodge per 4, initiative is the raw score |
| **INT** | mana *equals* INT, on a regeneration curve from 1/hour to effectively instant |
| **CHA** | -2% shop prices per point to a floor of -60%, one pet per 10 |

What comes from the books: the five stats, 3–5 as a typical starting range, 9–10 as
the natural human ceiling, mana being equal to Intelligence rather than a multiple
of it, and both ends of the mana regeneration curve (Intelligence 3 recovers one
point an hour, Intelligence 17 one a minute). Everything else is this project's own
arithmetic, sanity-checked against the anchors the books do give rather than derived
from them — Strength 30 works out at seven and a half average humans' worth of lift
here, against the books' "as strong as six ordinary humans", which is the right
neighbourhood and not a match.

All of it is tunable. `CRAWLER_STATS.knobs` in `data/common.json` holds every number
the section prints, the per-stat prose is formatted from that same dict, and the
at-a-glance table is computed from it — so changing `lift_comfortable` from 60 to 55
moves the rules and the table together, and [a test](#tests) fails if it ever moves
only one of them.

Crawlers gain **3 stat points per level**, as in the official RPG and the books,
banked until the race and class on Floor 3 and spent in a safe room after that.

The section also closes with a line on statting up the teams from Other Crawlers,
which is the point of putting it in the campaign material rather than in a separate
reference file: 4s across the board, plus 3 points per level, weighted toward
whatever the crawler's class is for. Put an ordinary group a little above the
floor's ordinary mobs, and the leaderboard ahead of that, where the books put
Carl: level 27 to 41 across the Fourth Floor, 41 to 47 across the Fifth.

### Bestiary

Every floor with mobs ends its own material with a **Bestiary**: each mob and boss
the floor names, statted from its level on the crawler rules, so a DM has numbers
as well as a level. Every stat starts at 4, then the points per level depend on what
the thing is:

| | points per level |
|---|---|
| a crawler | 3 |
| an ordinary mob | 1 |
| a settlement's mayor, on Floors 3 and 6 | 1 (tiny) to 5 (XL), by the settlement's size |
| a neighborhood boss | 2 |
| a borough boss | 3 |
| a city boss | 4 |
| a county, state, country or continent boss | 5, 6, 7, 8 |
| Floor 11's floor boss | 9 |

So an ordinary mob at a crawler's level has a third of the crawler's points, and
it takes a city boss to out-point a crawler of its own level. What makes a mob
dangerous is its trick, which the generator already writes. The numbers are
there so the trick is what decides the fight, not the DM's guesswork.

- **The spread** follows the mob's type, worked out from its noun: brute,
  skirmisher, swarm, caster, undead, charmer, worker or beast. In a name the head
  noun decides, so Goblin Shamankas are casters and Tunnel Trolls brutes. Its
  adjective and gimmick lean the spread further: Bureaucratic and trap-setting
  mobs run to Intelligence, Corpulent ones to Constitution, ones that steal and
  flee to Dexterity.
- **About one mob in eight is poorly built**, as some in the books are: all
  Strength and no sense, a glass jaw, all Charisma for a fight that isn't this one,
  brilliant and helpless, or spread so thin it is good at nothing.
- **HP is CON × 15 and MP is INT**, as for a crawler. Few mobs cast spells, so MP is
  fuel for the mob's trick: 3 a use, coming back at a crawler's rate for the same
  Intelligence. What a mob simply is, such as exploding or regenerating, costs
  nothing.
- ***Even for*** is the crawler level with as many points to spend.

The Bestiary ends with **Bosses against a party**, a table of how many crawlers each
boss's stat points are worth at three levels:
- an ordinary crawler on that floor, at the median of the floor's ordinary mob band
  tops, so one late outlier like Floor 4's mimic spawn doesn't set it;
- a leaderboard crawler, from `MOB_BUILDS.party_levels`: Carl's level at the end of
  the floor's book, where Book 1 is Floors 1 and 2 and Book N is Floor N+1 after
  that (47 on Floor 5, 63 on Floor 6, 81 on Floor 8). Floors 9–11 have no book yet,
  so they carry on at his pace of about nine levels a floor;
- a crawler of the boss's own level.

Stat points don't care how a crawler fights: a caster's Intelligence counts the
same as a brawler's Strength. The table leaves out gear, class and the boss's
mechanic, and says so: deeper down, gear and abilities mean a party needs fewer
people, and the mechanic can mean it needs more. Where one round of the boss's
hardest hits drops a crawler of that level, the cell says **one round** instead of a
number. Then no number of crawlers is enough: each one goes down before doing anything.

Last comes **You're going to die**, listing every mob and boss, hardest round first,
with what it hits for by the table's house rules (see [Combat](#combat)) and what
that does to a crawler:
- **A mob's hit** is one die at level 1 and one more every five levels, d6s for an
  ordinary mob and d8s for an elite, plus a third of its STR, or of its INT for a
  trick that hits harder and has the MP.
- **A boss's hit** is as many dice, of its tier's die, plus a third of its main stat:
  INT for a caster, STR for the rest. The die climbs with the tiers: d6 for a neighborhood boss, d8 borough, d10 city,
  d12 county, d20 state and d100 country and up, with two attacks a round from borough,
  three from county and four from continent. The table gives the dice, the biggest
  hit, the attacks a round and the to-hit bonus, a fifth of the level.
- **The floor's multiplier:** every mob's and boss's hit is then multiplied by half
  the floor's number, plus one (×1.5 on Floor 1, ×5 on Floor 8, ×6.5 on Floor 11),
  the whole hit, rounded down. The table shows it as `(9d6+10) ×5`, and the biggest
  hit, the rounds and the cutoffs are all after it. It's `floor_mult` under `COMBAT`
  in `data/common.json`.
- **Rounds to drop** an ordinary crawler on the floor and a leaderboard one, at
  average rolls, with the crawler's points spread evenly.
- **One round** is the level below which one round of its hardest hits drops a
  crawler outright. Two crawlers are measured: one with their points spread evenly,
  and a veteran with half of them in Constitution.
- **The floor's cutoff** is the level its hardest-hitting ordinary mob stops dropping
  the evenly spread crawler in one round. Below that, a crawler shouldn't be on the
  floor at all.

Ordinary mobs gain a point a level to a crawler's three and hit with one die, so an
ordinary crawler lives through a full round of their own floor's mobs even at the
dice's most and with the floor's multiplier. Floor 8 is the exception: its creatures
are statted by their cards, and a round of a rarer one's hardest hits can drop an
ordinary crawler. Bosses are a different matter: Floor 11's floor boss, with four
attacks a round of (27d100+180) ×6.5, drops an evenly spread ordinary crawler in one
round.

Each build is seeded by the mob itself, so the same mob at the same level always
has the same stats, and adding the Bestiary moved nothing else on any floor. The
numbers live in `MOB_BUILDS` in `data/common.json`.

### Combat

Every write-up carries a **Combat** section, just ahead of the Crawler Stats: the
table's house rules for a hit, written from Floor 6, Day 10, the same on every floor.
The Bestiary's hits are worked out by them. In short:
- **The milestone multiplier:** a skill's or a spell's level multiplies its dice: ×1 to
  level 4, ×2 from 5, ×3 from 10, ×4 at 15, then ×6, ×7, ×8, ×9, and ×12 from 20.
- **Weapons:** dice times the multiplier, plus bonus dice at ×1, the item's bonus, the
  skill level and a third of Strength for melee and hand-thrown weapons (not guns,
  bows, crossbows or mounts). A free second strike is dice, item bonus and a third of
  Strength, nothing else.
- **Spells:** dice (2d6 unless the spell says) times the multiplier, plus the level and
  a third of Intelligence; an area spell rolls once for every target. A stored cell
  keeps at most 50, and a bank going off is the sum of its cells, ×2 overclocked and
  ×1.5 each for a wet or a stunned target.
- **Healing over time** is 3% of full health times the multiplier a turn for ten turns;
  **potions** heal 20, 35, 50, 75 or 100% of full health by grade.
- **Pets** hit one die, and one more per five of their own levels, plus their gear's
  flat bonus, times one plus its percentage.
- **Mobs** hit one die, and one more per five levels (d6 ordinary, d8 for elites,
  mayors and hunters), plus a third of STR or INT, at d20 + level ÷ 5 to hit.
- **The floor multiplier:** every mob's and boss's damage is times half the floor's
  number, plus one. Not a crawler's or a pet's.
- **Experience:** a mob or a boss is worth 100 ^ ((1 + level ÷ 1,000) × (1 + tier ÷ 10)),
  rounded down, where the tier is its rung on a ladder: 1 ordinary mobs, 2 neighborhood
  bosses, 3 elites, mayors, hunters and borough bosses, 4 city, 5 county, 6 state,
  7 country, 8 floor (and continent). The Bestiary has an **XP** column. A crawler's
  level is min(250, floor(ln(XP ÷ 25,000 + 1) ÷ ln 1.02) + 1): 500 XP for Level 2, and
  2% more for each level after. On Floor 8 a creature's rung goes by its card's rarity
  (`card_xp`). All of it is `xp` under `COMBAT` in `data/common.json`.
- **Bosses** hit one die, and one more per five levels, of their tier's die, plus a
  third of their main stat (INT for a caster, STR for the rest): d6 neighborhood, d8 borough, d10 city, d12 county, d20 state, d100 country,
  continent and floor. The attacks a round past city are this project's extension of
  the table.
- **To hit:** d20 + skill bonus (half the skill level; a fifth of the level for a pet or
  a mob) + item bonus + Dexterity edge (a third of the attacker's less a quarter of a
  defender's who sees it, never beyond ±10) against 10 + armor; a natural 20 hits, a
  natural 1 misses. Provisional, as the rules have it.

The numbers are `COMBAT` in `data/common.json`; the section and the Bestiary are
formatted from it, so retuning one moves both.

### Mayors

Every settlement on Floors 3 and 6 names a mayor, Zockau included. A mayor is an
NPC, not a boss, and 25 to 30 levels below their own town's guards, since taking a
settlement is part of the dungeon: level 30 to 65 on Floor 3, by the town's size,
and 65 to 70 on Floor 6. Each settlement's write-up gives the mayor's name, level
and race, what they were before the office, and a stat line: the five stats, HP,
MP, melee, and the crawler level with as many points. The map writes the mayor's
level and name in the settlement's cell.

- **Stats** follow the Bestiary's rules, with points a level by the size of the
  settlement: 1 for a tiny one, 2 small, 3 medium, 4 large, 5 XL. A tiny town's
  mayor has the points of a level 10 to 12 crawler on Floor 3, one a party there
  can take; an XL city's comes close to Floor 3's city boss without passing it.
  The numbers are `MOB_BUILDS.mayor_points` in `data/common.json`.
- **The build** comes from the mayor's background: a retired arena champion is a
  brute, a merchant who bought the office a charmer, the keeper of the town shrine
  a caster. A mayor is never poorly built.
- **Names** are a first name nobody else on the floor has, boss or quest giver, and
  an epithet: Rodney the Tolerated, Esmeralda the Lifelong. No two mayors on a floor
  share a background or an epithet. The banks are `MAYOR_BACKGROUND` and
  `MAYOR_EPITHET` in `data/floor3.json`.
- **Editing:** the edit panel has a Mayor under each settlement. A new name or level
  restats them; their build stays with their background.

Mayors are drawn on a stream of their own after the floor is built, so adding them
moved nothing else on any floor. A floor file saved before mayors gets the ones a
fresh build of its seed would, when it opens. A mayor's background isn't counted
by the sponsor's threat scan, either: a mayor who once turned back a flood is no
sign of deep water on the floor.

### Hunters

Floor 6's hunter parties are written up hunter by hunter. Hunters carry the same
gear and spells crawlers do; offworld tech is contraband, and only gets in
smuggled. Each party's leader comes first, and everyone in it has:

- **A name and a role:** bruiser, skirmisher, tracker, caster, medic, trapper or
  beast handler, from `HUNTER_ROLES` in `data/floor6.json`. No two names on a floor
  are the same, and no two in a party start alike.
- **Stats like a crawler's:** 4 in every stat plus 3 points a level, spread by the
  role, so a level 50 hunter has 170 points, a level 50 crawler's. Every hunter
  starts at level 50, as the books' hunters did that season (20 levels over their
  usual 30).
- **Gear from the loot banks** a crawler's boxes draw from, by role: a weapon and
  armor for a bruiser, a focus and two spell scrolls for a caster, a focus and
  healing for a medic, explosives and a tool for a trapper. A beast handler keeps a
  tamed mob from the floor's own jungle as a minion. Weapons and foci are Gold, with
  one enchantment, and the leader's are Platinum, with two; armor and boots are
  Silver.
- **Smuggled tech:** about half the parties have one piece of offworld tech, from
  the loot banks' offworld pool, carried by one hunter.

Camps and hunting styles that used to assume offworld tech now use what the dungeon
has: a ruin ringed with traps rather than turrets, a cave behind a warded door
rather than a portal generator, a familiar scouting overhead rather than drones.
Hunters are drawn on a stream of their own after the floor is built, so nothing
else on a floor moved; a floor file saved before them gets the ones a fresh build
would, when it opens. The edit panel lists each party's members: a new name or
level restats a hunter, and their build stays the one their role gave them. Their
gear isn't counted by the sponsor's threat scan: an enchantment says what a weapon
is good against, not what is on the floor.

### The leaderboard

From Floor 4, the Other Crawlers section ends with the Dungeon Leaderboard: the Top
Ten by ratings, each with a bounty on their head. The bounty is the figure for the
rank times the crawler's multiplier:

| Rank | 1 | 2 | 3 | 4 | 5 | 6–10 |
| --- | --- | --- | --- | --- | --- | --- |
| Bounty | 1,000,000 | 500,000 | 400,000 | 300,000 | 200,000 | 100,000 |

The multiplier counts the floors a crawler has spent on the list: x1 on their first,
x2 on their second, and so on. It is remembered when they drop off. A crawler ranked
on Floors 4 and 5 who falls off on 6 and comes back on 7 is x3, not x1.

The first floor of a campaign from 4 down deals the list. A few places go to crawlers
from groups the party has met, a group having a good floor being likelier to put
someone there; the rest go to strangers with names from a new bank. A list first
dealt deeper than Floor 4 has been running since then, so its crawlers arrive with
multipliers to match.

After that the list is the DM's. A generated floor does only three things to it:

- everyone still on the list gets one more on their multiplier;
- anyone whose group the floor wiped out, or who is no longer in it, dies, and their
  bounty is claimed;
- the empty places at the bottom go to newcomers.

Nobody is moved up or down by the generator.

The campaign file keeps everyone who has ever been ranked: when they came onto the
list, fell off, came back or died, with the rank and multiplier they had at each.
The write-up for each floor after the first says what changed since the last one,
your own changes included.

The rules for killing a ranked crawler are printed under the table: the Bounty Box
for the killer, and the Venison Box for a crawler who reaches the next floor still
ranked. The leaderboard is what gives a Bounty Box its figure.

In the desktop app and on the web page this is the **Leaderboard** tab. It lists everyone ever ranked:
the list first, then former crawlers, then the dead. For the selected crawler:

- **Rank:** give a former crawler a rank to bring them back with their multiplier,
  or clear it to take a crawler off. Everyone below a new rank moves down one, and
  tenth is pushed off.
- **Multiplier:** set it outright. Later floors still add one to it.
- **Killed...:** kills them and claims the bounty. A crawler from a group takes their
  place in that group with them; if they were its last crawler, the group dies too.
  **Bring back** undoes it.
- **Add crawler...:** puts someone new on the list, a stranger or one of the party's
  own. A crawler from a group has to be one of its crawlers, so you pick their race
  from the group and their class comes with them.

## Usage

### One example per floor

```
python dcc_mapgen.py --floor 1  --size medium --seed 42                                    # The Collapse: neighborhoods/boroughs/city, full room graphs
python dcc_mapgen.py --floor 2  --size large  --seed 42                                    # Same shape as Floor 1, tougher mob band, bosses roam
python dcc_mapgen.py --floor 3  --size medium --seed 42                                    # The Over City: settlements, quests, roaming bosses
python dcc_mapgen.py --floor 4  --size large  --seed 42                                    # The Iron Tangle: schematic rail/transit map
python dcc_mapgen.py --floor 5  --size medium --seed 42                                    # The Bubbles: four quadrants, castles, factions
python dcc_mapgen.py --floor 6  --size large  --seed 42                                    # The Hunting Grounds: jungle, hunter parties, bounty board
python dcc_mapgen.py --floor 7  --size medium --seed 42                                    # The Great Race: one-way tubes, hubs, threat levels
python dcc_mapgen.py --floor 8  --size medium --region "East Asia" --seed 42               # Ghosts of Earth: folklore polar map, totem cards
python dcc_mapgen.py --floor 8  --place Havana --phase2 2 --phase3 Bergen --seed 42        # start in Havana; Phase 2 in the 2nd region offered; no key, so Bergen
python dcc_mapgen.py --floor 9  --size large  --warlords generated --wildcard --seed 42    # Faction Wars: nine-slice pie around Larracos
python dcc_mapgen.py --floor 10 --size medium --vehicle biological --party 3 --seed 42     # Don't Come In Last: seven-heat race season
python dcc_mapgen.py --floor 11 --size large  --seed 42                                    # A Parade of Horribles: route, judges, arena boss
```


### More options

```
python dcc_mapgen.py --floor 1 --size small --days 5 --out floor1.md
python dcc_mapgen.py --floor 2 --size large --seed 9 --out f2.md --image f2.svg
python dcc_mapgen.py --floor 2 --size large --save maps/     # writes maps/floor2_large_seedNNN.md + .png + room maps
python dcc_mapgen.py --floor 1 --size massive --seed 1        # Country: 16 Cities, 1 Country Boss
python dcc_mapgen.py --floor 1 --size continent --seed 1       # Continent: 25 Cities, 1 Continent Boss
python dcc_mapgen.py --floor 1 --size large --stair-chance 0.5 --borough-boss-rate 0.5
python dcc_mapgen.py --floor 8 --seed 42 --crew 100            # a crew whose highest is Level 100: every level 30 higher

# Add room-level detail to a neighborhood you already generated and are playing:
python dcc_mapgen.py --rooms-for my_floor1.md --rooms-for-label C --seed 42 --image roomC.png
```

Run `python dcc_mapgen.py --help` for the full flag list (per-floor options like `--region`, `--warlords`, `--vehicle`, `--party`, etc.).

## Tests

```
python -m unittest discover -s tests -v
```

Stdlib `unittest`, so nothing needs installing, and it finishes in a few seconds.
GitHub Actions runs it on every push across Linux and Windows.

`tests/golden.json` pins a hash of the Markdown and maps for every floor at every
size, plus the multi-city tiers and each floor's own options. Two things are checked:

- **Output hasn't drifted.** Any change to what the generator emits fails the golden
  test. When the change is intended, `python tests/update_golden.py` refreshes the
  hashes and prints which cases moved — commit that diff with the change, and it
  doubles as a record of what the change actually affected.
- **Seeds are genuinely reproducible.** The corpus is regenerated in separate
  interpreters under a spread of `PYTHONHASHSEED` values. Python salts string
  hashes per process, so anything that lets the iteration order of a set or dict
  reach the output produces a different map each run — the same seed, a different
  dungeon. Three such bugs had shipped in this project (corridor encounters, the
  Floor 9 stairwell angles, and the Floor 4 transfer connectors); within a single
  process all three were invisible, because that order is stable until the
  interpreter restarts.

A third group covers the floor 1–2 crawler roster, which is dealt rather than rolled
so a floor gets a spread of fates and dispositions: no roster repeats a name, origin
or status; a floor of more than one team is never all fatalities; the dispositions
span the hostile–allied scale; and a name like "What's Left of X" only lands on a
team that actually lost something.

A fourth covers the parties those teams field from Floor 3: nobody has a race or a
class before the floor that offers them, a race is never rerolled afterwards, the
level 6 upgrade is taken on Floor 6 and never walked back, and no party doubles up
on a race or a class. That last one goes wrong about twice in four thousand team
reports, so it is checked against two hundred campaigns dealt without their maps
rather than against the pinned corpus.

A fifth is about bosses not sounding alike, which the pinned hashes cannot see at
all: no floor repeats a boss name or recombines a first name or a title it has
already used, no one name shape accounts for more than half the bosses in a
montage, the banks are wide enough that no single first name or title lands on more
than 4% of them, and two floors generated from the same seed field no boss in
common. That last was a live bug: every generator started from `random.Random(seed)`,
so Floors 1 and 2 — which share a generator — described the same dungeon at the same
seed, down to all 21 boss names, and Floors 3 and 6 came back with a third of their
bosses in common. Each floor derives its own stream from the seed now. That check runs
against a control, because two floors overlapping on a 15-entry bank is arithmetic,
not a bug: the yardstick is how much a floor overlaps with *itself* at another seed.

A sixth is the same idea applied to what fills a floor: no floor repeats a loot theme,
a room feature or a quest while its bank still has unused entries, past that the
repeats are even rather than clumped, and the banks are checked against the cell and
quest counts of a large floor so the first guard cannot quietly stop meaning anything.
A quest title is also checked against its own objective, and Floor 6's Zockau is
pinned at zero quests, that being deliberate rather than an oversight.

The night-threat bank was 8 entries against 18 regions, which put the same line on
four of them, so it grew to 47 and is dealt from a deck like the rest.

An eighth covers loot boxes. On the floor side: every boss names its drop, box types
never turn up before the floor that introduces them, boss drops climb with tier and
depth and never reach Celestial, the floor rolls no box contents, every box it names
parses straight back into the roller, and opening a hundred boxes leaves a floor
byte-identical. On the box side: no effect sits on an item that cannot carry it, no
box holds anything but its tier's count — one item at its tier, the rest rolled
across exactly the lesser range the house rule gives, every tier in it coming up and
none outside it — lesser items split 15/35/50 between the main item's own kind, other
equipment and consumables, a Weapon box reaches another weapon only through the 15%,
each item carries its own tier's power, plain items follow the
band of the tier they rolled, gold is (1–10) × Floor ^ Tier
from Floor 2 and none on Floor 1, a Bronze Benefactor box beats a Gold Adventurer
box, Weapon boxes opened back to back repeat no weapon until the pool is spent, and
each pool has a floor stated in the test —
not read from the bank — so the banks cannot quietly shrink back. And every box
named anywhere, in any word bank or any floor's output, uses one of the six canon
tiers.

Benefactor and Fan boxes have their own groups. A prepared Benefactor box spends every
lesser item on a counter to its threat at the tier it rolled, its main item carries
the counter in place of an enchantment rather than beside one, and its sponsor's note
hints at the threat; no other box type takes a threat. A Fan box's odds are the
double vote, stated in the test and checked over two thousand rolls; 100% liked is
always good and 0% always bad; good is one useful item at the box's tier, neutral one
harmless thing, bad one cost from the box's band, and a bad box pays no gold. The
threat suggestions are checked against Floor 8 always reading undead, the shared
sections never counting, names and single stray words never counting, words of more
than one word still counting, every measured false signal staying out, and the table
in fifty-six written floors matching a fresh reading of each floor's own text.

Floor 4's station layout has its own group, with the rules written into the test:
- every line has stairwells at exactly 12, 24, 36, 48 and 72;
- a station has a safe room, Desperado Club or Club Vanquisher exactly when its
  number says so, both in the floor data and in the write-up;
- every floor has at least one safe room;
- every line has a safe room in each stretch a party uses, wherever that stretch
  has a prime, and a large floor has at least ten;
- a transfer to a line that isn't detailed names a real line color, says so in the
  write-up and is drawn on the map, and never shares its number with another
  line's own platform;
- a station two lines share reads the same from either;
- each line's withdrawal stages fall inside the countdown, down to a three-day floor;
- each ghoul station has a different ghoul, with 12 the janitors' and every
  withdrawal stage's dead at one of the others, and exactly one merged boss, never
  the janitors';
- every day a ghoul station names falls inside the countdown;
- 435 is on the map and in the text for every line;
- travel times meet the books' anchors, written into the test, and each line's
  printed ride, walk and exit cavern match the model;
- every prime transfer is a business with its own proprietor, named the same from
  each line it is on;
- each floor has the right number of hubs, never on a safe room while another
  transfer is free;
- every safe room and hub posts a quest, and every named train starts one, none of
  them the same on a floor;
- every quest and achievement box reaches the floor's box suggestions;
- at volume, a station number two lines share by chance is still two stations;
- the drug is named and supplied, 435's staff are non-combatants, the depot's cart
  times are the travel model's divided by five, every yard a line runs from is
  described, and no two ghoul stations share a sigil;
- none of the books' own Floor 4 creatures or events turns up in the write-up, and
  nothing says what opens the portals at the Abyss.

Floor 5's bosses have their own group, with the books' tiers written into the test:
- every castle ruler is a borough boss above its quadrant's mobs, except the one in
  the castle meant to fall last, a city boss at L78–84, so one to a bubble; no boss
  is on a tier of our own any more;
- guardians come none at the easiest castle and up to two at the hardest, each a
  borough boss between its quadrant's mobs and its ruler, written up as not taking
  the castle, in the Bestiary, dropping a box, and never sharing a ruler's first name;
- the rules say a popped bubble lets crawlers out but not into another bubble, and
  that its stairwells have no time limit;
- the quadrants' crawlers add up to the bubble's, unevenly, never under 15 to a
  quadrant or 2 to a site, even with the shares forced far wider than the bubble's;
- each quadrant has its number of sites, adding up to its crawlers: a faction's own
  settlement, named as it is, the quadrant mob's ground, or a ruin with a safe room,
  and a quadrant with no faction always has a ruin;
- every group in Other Crawlers is at a real quadrant and site, no two at one site
  while there are sites to spare;
- each quadrant has its number of hostile mobs, the garrison first, from its own
  bank, inside the floor's level band, no noun, adjective or habit twice, every
  one written up and in the Bestiary; and one white-tagged mob, written up as not
  attacking unless provoked and in the Bestiary as white-tagged;
- mob grounds go to the quadrant's mobs, a different one each while they last;
- each faction posts its quota of quests, nine on a large bubble, no two from the
  same template, each in the write-up and the box suggestions;
- every name a quest fills in is really on the floor, checked by reading each quest
  back against its template: the castle's own ruler and quadrant, a rival that is
  never the giver's own faction, that rival's settlement, the quadrant's mob;
- the books' Fifth Floor achievements are listed with the books' rewards, and every
  boxed reward is a box the roller knows;
- both sections say they are suggested ideas, not a definitive list.

The leaderboard has its own group. The canon bounties are written into the test
rather than read from the bank, and checked against the table every floor prints:
nothing before Floor 4, a full Top Ten at x1 on Floor 4, and every bounty its rank's
figure times the multiplier. The multiplier is followed floor by floor — up one for
each floor on the list, not for a floor off it, and kept through a return. Also
checked:

- a ranked crawler from a group really is one of that group's crawlers, through the
  Floor 6 upgrades;
- nobody on the list shares a first name or surname, over two hundred lists;
- whoever a group loses — wiped out, cut down, or killed from the leaderboard —
  leaves the list dead, and the next floor refills it to ten;
- someone who fell off is never dealt back on under a new name;
- each refused edit leaves the campaign exactly as it was;
- the whole leaderboard survives a save and load.

The players' own group, standing `us`, has its own group:
- it is offered as a standing and never dealt to a group the generator meets;
- it comes to every floor, Floors 1 to 6, with no report, fate or crawlers dealt, and
  isn't written up as another crawler group;
- a campaign that starts with only the party meets the same groups and the same
  leaderboard as one that starts empty;
- its crawler count stays a number at any depth;
- the generator never deals it onto the leaderboard, even after it has crawlers; one
  of its crawlers put there by the DM stays, with their own class, until the party
  dies;
- moved to another standing, it is dealt a report again.

The bestiary has its own group, with the points per level written into the test:
3 for a crawler, 1 for an ordinary mob, 2, 3 and 4 for neighborhood, borough and
city bosses. It checks:
- every build adds up exactly, and HP, MP, melee and *even for* follow from it;
- each type leads with the stats it should;
- a description leans the build;
- about one in eight is poorly built, with its dumped stats at 1;
- the head noun decides the type;
- a build never touches anything else's random;
- every floor with mobs lists every one of them, with the table matching the builds;
- every boss's party equivalents are its points over a crawler's (20 plus 3 a level),
  with the ordinary level set by the median band top, not one outlier, and
  "one round" exactly where one round of its hardest hits is at least that
  crawler's HP;
- the leaderboard crawler is Carl at the end of the floor's book, with the books'
  levels written into the test;
- a mob's hit is one die per five levels (and one), d6s or an elite's d8s, plus a third
  of STR, or of INT for a trick that hits harder; a boss's is as many of its
  tier's dice plus a third of its INT if it's a caster and its STR if not; a round equal to the
  crawler's HP drops them;
- every floor lists every mob and boss hardest round first, with its dice, biggest
  hit, attacks and to-hit, the rounds that drop an ordinary and a leaderboard
  crawler, and the level that lives through a round, and the floor's cutoff comes
  from its ordinary mobs, not its bosses;
- every hit is multiplied by half the floor's number, plus one, the multipliers
  written into the test, and a build made off any floor hits as written;
- an ordinary crawler lives through a round of every ordinary mob on their floor,
  Floor 8's rarer creatures aside, and the Floor 11 boss drops an ordinary crawler
  there in one round.

Combat has its own group, with the house rules written into the test as formulas,
the XP rule and the level curve among them, each mob's and boss's XP checked against
its rung and its row in the Bestiary:
- the milestone multiplier at every step, 1 to 25;
- a weapon's damage with and without Strength, with bonus dice, rolled within its
  range; a free second strike; a spell at its level; a cell's cap; a bank with its
  multipliers; heal-over-time ticks and every potion grade; a pet's dice and gear;
- a mob's dice, biggest hit, trick, to-hit and row, and which row each kind hits by;
  a boss's dice by its level, rolled within its range, with its main stat added, and
  the ladder of dice and attacks up the tiers; the Dexterity edge and its cap, natural 20 and 1, a
  hit's arithmetic and the chance over a d20;
- the boss that feeds on the countdown gains a phase every six hours;
- the Combat section is on every floor, with its tables, and is shared matter the
  threat scan ignores.

The land around Floors 3 and 6's settlements, and how far their bosses roam, have
their own group, with the caps written into the test (1, 2 and 3 cells on a small,
medium and large map). It checks:
- every settlement's outskirts has a description from its floor's bank, none twice on
  a floor, a mob no other cell has, the levels a region that far out would have, and
  no boss;
- every boss roams one cell up to its map's cap, and a large map's bosses reach one,
  two and three;
- a boss's roaming cells are exactly those within its range, written up as such, and
  a settlement lists exactly the bosses whose range reaches it;
- the write-up gives the outskirts under each town and the Bestiary its mob;
- the town is a box in the top part of its cell on the map;
- adding outskirts and ranges changed nothing else on the floor, and a floor file from
  before them, its bosses roaming to one neighbor, opens with the same ones;
- a range edited to 0 keeps a boss home and out of every settlement, and a wide one
  reaches the whole map.

Mayors have their own group, with their rules written into the test: 25 to 30
levels below their town's guards, 1 to 5 points a level from a tiny settlement to an
XL one, never poorly built. It checks:
- every settlement on Floors 3 and 6 has one, Zockau included, with no name,
  background or epithet repeated, and no first name already on the floor;
- every mayor's build adds up at their settlement size's points a level, every size
  is checked, and the build keeps their background's type and is the same every time;
- the write-up gives each one under their own town, with the stat line their build
  says;
- adding mayors changed nothing else on the floor;
- a floor file saved without mayors opens with the same ones a fresh build has;
- a new name or level reaches the write-up and the map, restatted, and the build
  can't be edited apart from the background;
- a mayor's background is not a sign for the sponsor's threat scan;
- a race reads as one of its people: a dwarf, a city elf, a lizardman, a goblin.

Floor 6's hunters have their own group, with the rules written into the test: the
same gear and spells as crawlers, offworld tech only smuggled, 3 points a level from
level 50. It checks:
- every party is as many hunters as it says, leader first, each with a role, the
  build that role gives, and that role's gear, with no name used twice;
- every build adds up at a crawler's points a level;
- every piece of gear is from the crawler loot banks, or a tamed mob from the floor,
  and none of it is offworld; at most one smuggled piece a party, from the offworld
  pool, in about half the parties; no camp or hunting style is built on offworld
  tech;
- weapons and foci carry Gold's one enchantment, a leader's Platinum's two;
- the write-up gives every hunter with their stats, gear and anything smuggled;
- adding hunters changed nothing else on the floor, and a floor file saved before
  them opens with the same ones;
- a new level restats a hunter and the party's heading says so, and the build is
  shown but not edited;
- a hunter's gear is not a sign for the sponsor's threat scan;
- no floor offers a ransom for a hunter, which the books don't.

Floor 6's towns have their own group, over thirty seeds at each size:
- Zockau sits in the middle of the top row, and an XL town in the middle of the
  southern edge, with Funeral Bell guards, a jungle race, nine quests, a mayor and
  outskirts;
- outside Zockau there is a Desperado Club entrance and a Club Vanquisher entrance,
  written up and on the map;
- every boss the floor's size calls for is still on it, and the Elite's town is one
  of its towns;
- no quest unlocks a stairwell here, while Floor 3's still do.

Floor 7's course has its own group, with the sizes, the threat levels, the uses and
the boss tiers written into the test. It checks:
- a small floor is 3 choices, 5 times, 6 days, a medium 5, 7, 9, a large 7, 9, 12;
  every hub offers that many tubes, slowest first, each to a hub in the next row and
  the last row's to the exit, with every hub ahead reachable;
- tubes are measured in km at 5 km/h, their miles and hours following from it;
- every threat level is what it says: a zero tube empty and at least four tenths of
  the floor's walking, a puzzle gate from the bank, a hike shorter than a zero tube, elites
  above the ordinary band, two or three traps, and a boss of the tier its level
  names at that tier's level, whose corridor reopens; every hub has a slow tube, a
  fight and a boss corridor, and the slow one is a zero tube more often than not;
- no floor asks a puzzle twice: the bank holds more than a large floor has hubs, no
  question is in it twice, and a large floor has a puzzle tube at every hub;
- uses fall with the threat, one to five, and a boss corridor takes one party at a
  time;
- every mob is from Floors 1 and 2's pools, none twice, every boss named and formed
  once, with a mechanic from the decks;
- the write-up labels every tube plainly, mob, boss, traps and puzzle included, with
  its uses and whether it's closed on arrival, and each hub's pitstop;
- pitstops roll what they have at the odds written into the test, over forty floors,
  the chute has nothing, and a hub's line names exactly what it rolled;
- where the party starts closes the tubes the rule says, in the write-up and on the
  map, and every start comes up;
- the Bestiary has every tube's mob and boss, and the days can be set;
- mobs climb row by row: every tube's band is inside its row's, the rows step up
  from under the party's level to over it, and each row says its band;
- every tube shuts behind a party for its threat's hours and says so; from the front no corridor is shut on arrival, from the
  middle and the back fight and boss corridors are at the odds written into the
  test, never for longer than they stay shut, and never a slow tube;
- the janitors' clock: down the chute at hour 12, into each tube once its mouth has
  held them, out after twice its hours at pace, at each hub by the first tube to get
  them there, row by row, and at the exit before the floor ends; a zero tube's far
  end is theirs before anyone walking it more often than not, but not always; the
  hours are in the write-up and on the map;
- the janitor mob is a swarm from the bank, Level 40 and growing 12 a day, in the
  summary, its own section with its level and break-out health by day, the Bestiary
  (a mob on a floor boss's points, never poorly built) and the map; it is dealt on
  its own, so nothing else moved, a floor file from before it gets the one its seed
  would, and one a DM has rewritten is kept, with its clock by its own start;
- bosses climb row by row: nothing above borough in the chute or row 1, no
  neighborhood boss past the first third, every row inside its stage; no hub offers
  a tier twice, and no row deals a tier a second time before every one it can hold
  has come up once; every tier comes up, and each row says what it can hold.

Floor 8's card rarities have their own group, with the seven rarities, each ring's
two, and every region's Unique written into the test. It checks:
- every region fills every rarity, three or more apiece and five Legendaries, with
  no creature twice; its first three Commons and Uncommons and two Rares are animals
  written up as their pun, and nothing rarer is an animal; the Caribbean's Monk
  Seals are Uncommon;
- every zone holds one creature of each of its ring's rarities, from the region's
  own bank, each rarity dealt from a deck; Legendaries are the region's own; there
  is one Unique a floor, in the outer ring, at level 90 to 99, apart from the
  Legendaries where it can be; rival squads' totems are Common to Very Rare;
- the write-up gives every creature under its zone with its card, and the Unique;
  the map shows both creatures and marks the Unique; nothing says "Epic";
- a floor file from before rarities, one mob a zone, opens with the same creatures,
  and its rival squads keep their totems.

Floor 8's Phase 3 has its own group, with its rules written into the test. It checks:
- Phase 3 is the countdown's last four days, after days 1–14 and 15–17, and a
  shorter countdown squeezes the first two phases instead; the section sits
  between Phase 2 and the rival squads;
- fewer than half the squads have a key, a quarter to 45%, and as many squads
  block the party's door as there are blockers to each key-holder, give or take
  the rounding;
- the drop is in the zone its bearing and distance put it in; the way home is the
  straight line to the middle of the stairwell's zone, its km, miles and hours
  written up, through the zones it crosses; the map draws it;
- a rival with a key races home and never blocks; every squad at the door holds six
  different totems from the region, Common to Mythic, rarest first, a rival keeping
  what it caught; names, logos and tactics are from the banks, none twice at a door;
  a party without a key is pointed to the region it goes to;
- nothing else on the floor moved, and a floor file from before Phase 3 gets the
  same one; no blocking squad's words read as a threat sign.

A crew's level has its own group, with the level each floor is written for written
into the test. It checks:
- every floor but the Tenth says what level it's written for, and takes a crew level;
- on every such floor, a crew ahead or behind moves every mob's and boss's level and
  band by the difference, leaves Floor 4's newly hatched alone, keeps each mob's name,
  place, tier and build, and gives the same write-up but for its numbers and the same
  maps; the Summary says the crew's level, the floor's and how far the levels moved;
- a crew at the floor's own level changes nothing but that line;
- Floor 8 for a crew at 100: zones in all three regions, Legendaries, Uniques,
  deckmasters, the keymaster, blocking squads and key-holders are each 30 higher, as
  are the rule about deckmasters, the map's ring bands, shopkeepers and the leaderboard
  crawler the Bestiary measures against;
- levels stop at 1: a Level 2 crew on Floor 3 moves it 7 down and is told that's all;
- a floor's own settings are put back after a build, and after one that fails;
- a floor file and a redraw keep the crew's level, a Floor 8 region dealt again on a
  changed pick is dealt at it, and the edit panel shows it locked;
- Floor 10, and a level under 1 or over 999, are refused.

Floor 8's Legendaries and Uniques have their own group. It checks that every one, in
all three regions, is in the Bestiary under its zone at its level, a Legendary on a
county boss's points and a Unique on a floor boss's, the most there is, each hitting once a round on an elite's die, none poorly built, with
its row in the write-up; that the zones' own creatures are still ordinary mobs; and
that a crew level moves them with everything else.

Floor 8's totems have their own group. It checks:
- a zone's creature is statted by its card's rarity, on the points and dice written
  into the test, none from Rare up poorly built, each rarity hits no softer than
  the one below, and nothing on the floor has more than one attack a round;
- there are eighteen bonds, pairing round in one ring, each strong against two others
  and with two strong against it, no two strong against each other; every creature in
  the bank has one or two of its own, every bond is used, and every card, a
  Legendary's and a Unique's included, carries its creature's;
- Mythic, Legendary and Unique cards have a personality from the bank and no other
  card does;
- the write-up has the synergy table, each region's creatures by bond, and each
  card's bond and personality on its line;
- a floor file from before gets what a fresh build would, a region's cards are the
  same however it's reached, and a DM's own bond or personality is kept.

Floor 8's safe rooms have their own group. It checks:
- every region, the squad's own and each it goes to, has 2, 4 or 8 by size, no place
  twice, each inside the region;
- the first is 4–9 km from the start, the rest go round the rings in turn in wedges
  of their own, and what each is suits its ring;
- the Summary and each region's section list them by zone, distance and direction,
  a zone's heading says it has one, and each has its line in its zone;
- each map has a numbered square for each, in the slice of the zone it's said to be
  in, and a click on one finds it;
- a floor with its safe rooms taken away is otherwise the same floor; a region has
  the same ones however the squad reaches it, at any crew level;
- a floor file from before gets what a fresh build would, and one moved in the edit
  panel moves zone in the write-up.

Where a Floor 8 squad goes has its own group, with the books' counts written into
the test. It checks:
- a starting place is found by its name, its city or the start of either, says its
  region, and gives the zones naming that region would; a place that isn't one, or
  that's in another region than the one asked for, is refused;
- Phase 2 offers three regions, each of another folklore and none the squad's own,
  and takes the first; the deckmasters, the vending machine and the key are in that
  region's zones, by ring, and none are left in the squad's own; its zones are
  written up under its city's name with its own folklore's creatures;
- another pick, by number, name or city, deals that region and nothing else; a
  place that wasn't offered is taken and said to be the DM's call; a number past
  the offers, the squad's own start or a name that's no place is refused;
- a squad without a key is offered two or three regions, both counts turning up,
  none its own or Phase 2's; fewer than half the squads there have a key; the
  key-holders written up are two to four by size, each with six totems of that
  region rarest first, a drop, a stairwell and the way to it, and a plan from the
  bank, none twice; the party is at one of their doors with up to three squads;
- the floor has three maps, titled and tied to their sections; the third draws one
  line home for each key-holder; a deckmaster's map is Phase 2's;
- a choice changed in the edit panel draws what a fresh build with that pick
  would, and one that names no place is put back;
- a floor file from before, deckmasters in the squad's own zones, draws as a fresh
  build does.

Floor files have their own group:
- every pinned floor, saved and opened again, draws the same write-up and maps byte
  for byte, with its floor, size, seed and stairwell setting;
- the file reads like the floor: every part says what it is, and no tuple is
  tagged, so a level range is a plain `[3, 5]` on one line;
- an edited boss's name and level reach the write-up, the map and the Bestiary, and a
  note of your own added to the file is kept through a re-save;
- a file can build floor parts and nothing else: naming one of the generator's
  functions, or anything it imported, is refused;
- each hand-edit mistake says where it is (the wrong kind of value, a missing field,
  broken JSON, a newer file, a floor this generator doesn't make);
- `--save` writes the floor file, `--from` draws it the same as the saved write-up,
  `--floor-file` writes one on its own, and `--from` with `--campaign` is refused
  without touching the campaign;
- a file missing something the floor looks for (a Floor 8 stairwell) is reported as a
  value the generator can't draw, not a crash.

The edit panel has its own group, covering one floor of each kind and every option
that reaches code the plain sizes don't:
- every part and value the panel lists is where its path says, every part has a label,
  and the campaign's record is left to its own tabs;
- every kind of value the panel offers, on every floor, is changed (text rewritten,
  numbers to zero and up one, tick boxes both ways, a line added) and the floor still
  draws; a value that can't be changed without breaking the floor must be locked;
- what lays out the map is locked: a neighborhood's letter and place, a room's id and
  doors, a corridor's two rooms, a line's colour and yard, a station's number, a
  quadrant's name, a Floor 8 zone's stairwell; and an empty faction slot isn't offered
  as a blank to type in;
- what is typed in is read the way the floor holds it: numbers checked, names trimmed,
  a level range in order and the right length, blank lines dropped, a locked value
  refused;
- renaming Floor 5's castle everywhere finds its ruler's name, leaves the old name
  nowhere in the write-up, puts the new one on the map, and reaches text in a row;
- Undo puts every floor back exactly, and an edit is kept in the floor file.

`python dcc_mapgen_gui.py --self-test` also opens the panel on a Floor 5, renames a
castle everywhere, is refused a level of the wrong kind, finds a quadrant's name locked,
and undoes it all.

Clicking the map has its own group:
- every map of every pinned floor marks its parts, every area it marks is a part the
  edit panel lists, lies on its map, and has its middle on it;
- marking the areas changes no map, and is off again afterwards;
- on every pinned Floor 1 and 2, a click picks what the map draws there: each
  neighborhood by its name, its boss by its line, every borough, city and top-tier
  boss by its marker and its line in the key; each room by its marker, its label and
  its line in the list, each corridor encounter by its line, and the room map's title
  its neighborhood;
- on every other pinned floor, the same for its own parts: a click on each label the
  map writes picks the part it belongs to (a region's mob, boss and stairwell, a hunter
  camp, a station by its number on its own line, a ghoul station by its name over its
  own column, a quadrant's castle and ruler, a zone, a deckmaster, a team, a heat's
  segments, a route event, the arena's boss), and each slice of a round map is its
  quadrant's, zone's or team's out to its rim, while the start on Floor 8 and Larracos
  on Floor 9 are no one's;
- where two are drawn one over the other, the one on top wins, and a round marker's
  corners are not on it;
- a map's areas worked out in one thread take nothing from a floor drawn in another;
- a neighborhood, and anything in it, names its room map for a double-click to go to,
  and a Floor 10 heat its heat's map; a borough boss has no map of its own;
- the guild key under Floors 3 and 6's maps names every guild in every settlement,
  the tutorial guild hall included, and Floor 4's every guild in every hub, a line
  wrapped where it runs long rather than cut short; a click on a line picks its
  settlement or hub, and a floor without guilds draws no key. Floor 7's hub cards
  carry each hub's guild.

The self-test then clicks a room on its map and checks that the panel opens on it and
it lights up, that pointing names it, that a drag picks nothing, that a boss clicked
on the overview opens, that a room picked in the panel lights its neighborhood on the
overview, that pointing at a neighborhood says a double-click goes to its rooms, that
right-clicking it offers to edit it or open its room map, that a double-click does go
there, that a room map's right-click menu goes back to the main map, that a crossing's
tag, double-clicked, goes to the room it comes out in next door, that closing the panel
puts the light out, and that File → Re-roll rooms keeps a neighborhood's crossings and
its way into the borough boss's chamber. On Floor 5 it clicks a quadrant's slice and checks that
it opens and its slice lights up.

What's switched on and shops have their own groups, with the books' facts written into the tests rather than read back from the banks:
- each system arrives on the DCC Database's floor, and each floor's list of new, gone and still-on systems is checked against those floors;
- shops open on Floor 3, and a general store charges three times a specialist's price;
- a personal space costs 50,000 gold, and is not on sale until Floor 4;
- every list price is within reach of the gold in a box of its tier, and rises with tier and floor;
- every kind of loot has a price and a shop;
- Charisma reads the same as the stat rules;
- an opened box's sale value adds up its items, is nothing before Floor 3, and is nothing for a Fan box's joke.

A seventh group covers the stat rules, where the risk is drift rather than variety:
the section renders identically on every floor and seed, it is the last section of
every write-up, no `{placeholder}` survives into it, the prose and the at-a-glance
table are checked against each other value by value, and the handful of figures that
come from the books are pinned separately from the ones that are ours to retune.

What a screen reader is given has its own group:
- every pinned floor's layout is a table, never a drawing in characters: one row per
  row of the grid, rows named north to south and columns west to east, its columns
  lined up in the `.md` file, each cell at its zone's place with what is there in words
  (entry, stairwell, boss, settlement, river...), and the list under it saying the same;
- a neighborhood with two hidden stairwells says so;
- the loot box threat scan reads past the layout, so a river written into six cells is
  not six signs of deep water;
- every map of every pinned floor names a section of its write-up that tells it in
  words: a room map its neighborhood's, a heat its heat's, and the web page is handed
  the same.

The web page's own checks (`web/smoke_test.mjs`, in CI) cover the rest: axe-core finds
nothing on the page as it starts, with a map on show, the write-up and the loot boxes,
in both themes; the map says where it is told in words, and **Read this map as text**
lands on that heading with focus; a section picked from the jump list gets focus; the
tabs answer the arrow keys, Home and End; and picking a box moves focus to **Open**. It
also saves a floor file and opens it again to the same write-up, re-rolls a
neighborhood's rooms from a write-up the page saved (crossings kept), and reloads to
find the re-rolled rooms, then a floor, back where they were. In the Edit tab it steps
down to a castle (focus following), renames it with Enter and accepts changing the name
everywhere, has a level of the wrong kind refused, finds nothing axe-core flags, undoes
the rename, and reloads to find an edit kept. On the map it taps a Floor 5 quadrant's
slice (its menu open, axe-core finds nothing; Escape puts it away), taps a Floor 1
neighborhood and opens its rooms, finds that a drag opens nothing and that a mouse
pointing names a room, taps the room and edits it (focus following), finds it outlined
on its map, and goes back to the main map. Zooming keeps the map where you point: the
wheel zooms about the pointer, + about the middle, a drag moves the map as far as the
pointer moved, and Fit shows the whole map, centred, at the top. Every floor shows its
own options (axe-core finding nothing with Floor 1's sliders open), and Floor 9's
projected winner and Floor 10's vehicle reach the write-up. **Save everything**
downloads a zip holding the write-up, the floor file and every map as PNG, and a map
saves on its own as PNG; Copy puts the boxes opened on the clipboard and Clear empties
them. A campaign started on the page carries a group onto the next floor; a group
picked takes focus, changes standing to "us", and one met at the table is added; a
leaderboard crawler is re-ranked, killed and brought back; axe-core finds nothing on
either tab; Save campaign file downloads the campaign, changes and all; a reload brings
it back, and Close puts it away.

The page's Python side has its own tests in the main suite: a floor file saved on the
page is the file the desktop app saves and opens to the same floor; a bad one (broken
JSON, not a floor file, a newer version) says what is wrong; rooms re-roll exactly as
`--rooms-for` does, taking the floor and its size from the write-up's title; and a
write-up that can't be re-rolled (another floor, no such letter, not a write-up, a bad
seed) says why. The Edit tab's side walks every part as the desktop panel lists it, and
its values with the same kinds and locks; a rename asks first and changes nothing until
answered, then reaches the write-up and the map (or, answered no, only the one place);
an edit is kept in the floor file, and Undo steps back to the floor exactly as it was;
and a value of the wrong kind, a locked value or a part that's gone changes nothing.
A tap on the page's map finds what a click in the desktop app does: the same areas in
the same order on every map, each named as the editor names it, with the map that shows
it up close; an edit renames them; re-rolled rooms have none.
Every option reaches the generator as the desktop app's panel passes it, the sliders as
whole percents, and changes the floor; a floor that doesn't take one leaves it out; a
slider past 100, a party of seven or a percent that isn't a number says so; and every
faction offered as Floor 9's winner is one the generator takes. Floors generated in a
campaign on the page are the floors the desktop app generates in one, and the campaign
file is the one it writes, opening again to the same campaign; a floor file opened
doesn't touch it, a floor that can't be made leaves it as it was, and closed, floors
are standalone again. Each change on the Campaign and Leaderboard tabs is the desktop
tab's call with its checks and its words: a standing, count, fate and report saved; a
blank standing, a count that isn't one, an unknown fate or a group that's gone refused;
a group added on the deepest floor seen, and not twice; a crawler re-ranked, taken off
with the multiplier remembered, killed, brought back and added. There is no
leaderboard to add to before Floor 4.

Floors 1 and 2's crossings have their own group:
- every edge two neighborhoods share has one crossing each way, the same two rooms from
  either side, and none goes where it shouldn't: a safe room, the guild hall, a hidden
  passage or the boss chamber;
- a neighborhood's Entrance is its crossing from a neighbor nearer the floor's entry,
  except in the entry neighborhood, and its other crossings are different rooms while
  there are enough;
- crossings are drawn from a stream of their own: take them away and the floor is the
  one generated before they were kept;
- the write-up says, in each room's line, which way it crosses and where it comes out;
- each room map draws a tag for every crossing on its own side of the map, a click on
  it picks the room it comes out in and a double-click goes to that room's map, and no
  crossing's dashed way runs through any room but its own;
- a floor file saved before crossings and chamber ways were kept still opens, and draws
  without them;
- every borough boss's chamber has a way in from each of its four neighborhoods, at the
  corner they share; a city's from the four around its middle, and a top-tier boss's
  from the four at the floor's middle; none into a borough with no boss; and each from
  an ordinary room, another than the neighborhood's crossings while there are enough;
- chamber ways are drawn from a stream of their own too, and leave the crossings as
  they were;
- the write-up says, in each room's line, where it leads into a chamber, and each boss
  lists the rooms it is reached from;
- each room map puts each chamber's tag in its own corner, a click on it picks the boss,
  no two tags overlap, and none sits on the room list.

Re-rolling one neighborhood's rooms has its own group:
- it reads every neighborhood of a write-up this version saves: the boss's "Drops" line,
  added in a later version, had left it unable to read any;
- the new rooms keep every crossing (the same room next door, the same way round), the
  Entrance as the way in, every chamber way (the same chamber, the same corner), and
  each in the room it was in while that room can still have it;
- what had to move is listed, and nothing else;
- the rooms' lines and the room map show them all;
- a write-up from before ways out were kept still re-rolls, without them;
- `--rooms-for` on the command line does the same.

If you add a floor, the suite fails until `tests/corpus.py` covers it.

## License

GPL-3.0 — see [LICENSE](LICENSE). The code is free to use, modify, and redistribute under those terms; the *Dungeon Crawler Carl* setting, names, and lore referenced by the word banks belong to their respective rights holders.
