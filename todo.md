# Whimsical Forest - remaining work

This list used to describe the original stub skeleton.  Every item in it has
since been implemented, so it has been rewritten to reflect the tree as it
actually stands (re-verified 2026-11-11 with the commands below).

## How this tree is checked

| Command | What it proves |
| --- | --- |
| `python tools/dev/_run_all.py` | Runs every smoke test plus the module boot, the root launcher and `--help`; writes `logs/_tests_<stamp>.txt` and exits non-zero on the first failure |
| `python tools/dev/_audit.py` | AST + live-import audit: dotted symbol chains, duplicate definitions, settings keys, leftover markers, unused imports |
| `python tools/dev/_style.py` | Blank lines, line width, trailing whitespace, tabs, line endings, `@param` / `@returns` docstring completeness |
| `python tools/dev/_tidy.py` | Rewrites the mechanical whitespace problems in place |
| `python tools/smoke_app.py --shots` | Plays a whole session and writes `logs/smoke_app_<screen>.png` for every screen it visits |
| `python tools/dev/_display_probe.py` | Opens a real window and mixer on this machine's hardware (no dummy driver) and reports the SDL driver, desktop sizes and mixer format |
| `python tools/dev/_audio_check.py` | Plays the click effect and the main theme through the real output device - the smoke suite runs muted, so this is the only check that sound actually arrives |
| `python tools/dev/_keycheck.py` | Holds each bound key on a pygame-shaped keyboard state and checks the hero actually moves - the path the real game uses and the one the `{action: bool}` test shortcut skips |
| `python tools/dev/_floor_check.py` | Builds the smallest island the options menu can be stepped down to and proves each one has a way off it that the hero can stand on and walk to - the size where wide rivers used to take both the harbour beach and the flat strip ground |
| `python tools/dev/_reachcheck.py` | Maps the world the way the hero's body actually fits it and proves every hiding spot in twelve worlds can be walked to and revealed, plus that every bridge deck stands on ground the hero can occupy and belongs to the same piece of land as the spawn |
| `python tools/dev/_pockets.py` | Rebuilds four worlds with one family of scenery switched off at a time and reports which scenery is actually sealing the pockets the hero cannot walk into |
| `python -m src.main --auto-start --frames 3 --no-audio` | Boots a real round head-less and exits 0 |
| `python -m src.main --auto-start --frames 150` | Same round on a real 800x600 window with real audio |

Latest run (2026-11-15): 20 of 21 jobs green.  `python tools/dev/_run_all.py`
now runs the legs, landing, river-width, walled-in, music, reach, departure,
roster-fit and footprint checks beside the smoke tests, and
`python tools/dev/_style.py` reports 0 problems in 24 files.  Two generator
decisions changed since the last writing: rivers are now dealt a width of their
own between two and five hero bodies (`RIVER_WIDTH_BODIES_RANGE`) instead of every
channel being cut to the same breadth, and the smallest island the game may build
has been raised to 2000x1500 - the size it boots at and the size every check is
measured against - because the smaller islands were where a wide river could take
both the harbour beach and the flat strip ground and leave an island with no way
off.  The river-width check that was the one red job is green on all ten seeds:
`_channel_floor` now rounds its cut radius up by a whole cell (`ceil(radius + 1.5)`)
instead of the half cell the grid simply throws away, and
`TerrainMap.guarantee_channel_width` sounds every course once the rivers have been
cut and re-cuts the cross-sections the ground left thinner than the breadth they
were dealt (loose end 7).  The narrowest channel across the ten swept seeds is 130 px
against the 80 px that two bodies promise.  Two new checks have been added since, and
`python tools/dev/_run_all.py` now carries them along with the stranded diagnostic:
`tools/dev/_bridge_end_check.py` (a deck may touch ground only where it lands, and no
end may look out over ground the hero could walk round) and
`tools/dev/_stranded_check.py`, which was running by hand only.

## Stranded ground is impassable to creatures

Pockets of dry ground the hero cannot walk to are most of the remaining stranded
cells, and their walls are no longer water at all - the diagnostic reports `water on
the wall 0 cells` and walls of grass, meadow and sand, ground too narrow or too soft
for a 40 px body.  A creature standing in one is a view-only exhibit, so the ground
is now closed to them outright rather than merely discouraged, in one place
(`Creature._on_hero_ground`) judged against the flood fill from the spawn point:

- A flyer is not offered such a tile, however near the rope could reach it.
- A walker will not step into one: a creature's body is narrower than the hero's, so
  a gap it can slip through is no proof the hero can follow, and the wander AI used
  to exploit exactly that.
- A swimmer is the deliberate exception, because open water is never the hero's
  ground.  Its rule is the rope instead: it may only occupy water within
  `LASSO_RANGE + LASSO_GRAB_RADIUS` of ground the hero can *reach*, which keeps it
  off the far side of a channel and beside the bank the hero is standing on, while
  fleeing as well as at rest.

The test is `reachable_in` on the creature's box grown by `MAINLAND_MARGIN`, not
`reachable` on the square it occupies: a hiding spot is meant to put a creature half
inside a trunk, where the hero's body will not fit, and judging the exact square
would forbid every legitimate nook in the forest.


## Nothing may end up where the hero cannot follow

A creature the player can see but never reach is a worse outcome than one they
never find, and three ways to produce one were still open:

- **A flyer came down wherever its nerve ran out.**  After `LANDING_TRIES` failed
  searches the height was given up on the spot, which is how a phoenix spent the
  rest of the round standing in a river.  Now the whole island is searched once
  (`_world_reach`) and the creature flies to that tile instead; the height is only
  surrendered when a world genuinely offers nowhere, which beats circling forever.
- **A kraken fled straight through everything and out of reach.**  Fleeing ignored
  the world for every species, so a swimmer bolted up the middle of a wide river -
  in the one element the hero cannot follow it into, visible from the bank and
  uncatchable.  `_flee_step` now holds a water creature inside the rope's reach,
  turning it to run along the bank when straight ahead would carry it out; it keeps
  swimming and stays catchable.  Everything with legs still runs for the horizon
  and leaves the island, which is the round's punishment for a slow hero.
- **The walled-in check could no longer do what its labels said.**  Its arms set
  `RIVER_MIN_WIDTH_BODIES`, which used to *be* the river width, so once width was
  dealt per river all three arms built the same island and reported the same
  numbers.  The arms now set `RIVER_WIDTH_BODIES_RANGE` as well, and measured
  against each other they say something worth knowing: uniform two-body rivers
  strand 539 cells and leave 89.9% of the dry ground reachable, the dealt 2-5 mix
  strands 134 and reaches 97.0%, and every river five bodies wide strands 151 and
  reaches 96.6%.  Wider water is the *more* walkable island, because water broad
  enough to sever ground gets a crossing laid over it and water thin enough to
  wade mostly does not.


## Every creature can now be reached (and how that is enforced)

Players could hide-browse a whole forest and still be unable to reveal several
creatures.  Measuring twelve worlds with the hero's real 40x40 body - not the
point sample `smoke_forest` uses - found the actual causes:

- **28.9% of hiding spots (1436 of 4974) could never be checked**, because no
  reachable place to stand brought the hero's centre inside the 64 px check
  radius.  River tiles were the worst: 183 of 264 (69%) failed, since the
  meandering band steps up to ~24 px between 64 px columns and pushes the bank
  out of reach.
- **The footbridge was walled off on 5 of 12 seeds.**  The clearance then only
  guarded the deck plus 44 px, and a trunk standing 76 px past the end of the
  deck was invisible to it - the hero walked onto the planks, found a tree where
  the path should be, and lost the entire far half of the forest (2000+ cells of
  grass stranded).  The planter now clears `BRIDGE_CORRIDOR` - the hero's body
  plus room to turn - around every deck, and each deck is sized from the water
  its road actually meets instead of from a fixed span.
- **Tree spacing assumed a 40 px hero fits a 12-28 px gap.**  Trunks are 16-24
  px wide and the old ratio allowed 52 px centre-to-centre, so scenery regularly
  sealed pockets (18-31 separate regions per world).  Trees and boulders were
  also spaced only within their own family, so a tree could sit flush against a
  boulder.

Three layers now guarantee the round can always be finished:

1. `Forest` owns a reachability map (`_reach_maps`, `reachable`, `reachable_in`,
   `standing_distance`, `checkable`) built from the hero's own collision box -
   the same `is_blocked` the walk code uses - and flood filled from the spawn.
2. `ForestGenerator._guarantee_roads` asks that map which villages the hero can
   no longer walk to (`_stranded_villages`) and opens the road corridor back out
   (`_carve_tracks`) until they can - moving a village's arrival point when the
   village itself, not the road, is what shuts it in.
   `_register_hiding_spots` refuses to register a spot the hero cannot stand
   within `CHECK_RANGE * REACH_SAFETY` of.
3. `CreatureManager` re-checks every spot it is handed (`_spot_is_findable`) and
   puts loose creatures on ground that is reachable, not merely walkable
   (`_open_position`), so a forest built elsewhere cannot hand out an
   unfindable creature.

Measured across the twelve worlds `tools/dev/_reachcheck.py` surveys: **0
unreachable spots in 1258**, **0 creatures that cannot be found**, and every
bridge deck standing on ground the hero can occupy on the same piece of land as
its spawn.  Islands now take 830-1370 ms to raise (the heightmap, the villages,
the road net and this guarantee all live inside that).  Small scenery pockets
still exist - the player can bump into one - they simply no longer contain a
creature or a village; closing them entirely is open work below.

## What automation still cannot prove

- **Physical key presses.** The name-to-keycode conversion is now checked
  against pygame's own table for every bindable key (`physical keys` line in
  `smoke_app`), which is the strongest proof available without hardware - it is
  exactly what caught the WASD-does-nothing bug.  What still needs a human is
  ergonomics: whether the default layout is comfortable, and whether a re-bind
  captured from the options menu feels right.
- **Sound quality.** `_audio_check.py` proves bytes reach the device; it cannot
  say whether the procedural score is pleasant or too loud at 70%.
- **Feel.** Walk speed, camera easing, hint clarity and whether the creatures
  are actually findable in a real 3-minute session.

## Polish spotted in the captured frames

Looking at `logs/smoke_app_*.png` with human eyes turned up things no
assertion catches:

- The road tiles read as brick masonry rather than a footpath; the plank
  spacing makes it look like a low wall.
- River tiles show hard grid seams and rectangular banks - the water does not
  blend into the grass.
- The kraken renders as an unidentifiable purple blob at creature scale; the
  white bird reads as a ghost.
- On the pause card the world dims but the floating hint and the bottom toast
  stay at full brightness, which looks inconsistent.

## Verified working (do not re-implement)

- `src/app_core.py` - display, main loop, event routing, per-state rendering,
  clean shutdown (`tools/smoke_app.py` walks menu -> play -> victory -> replay).
- `src/game_state.py` - state machine with an overlay resume stack, so
  PAUSED / OPTIONS / GAME_OVER / TRAVEL hand control back to whoever opened
  them.
- `src/input_manager.py` - action map, rebinding with swap semantics, so a
  conflict can never leave an action unbound.
- `src/settings.py` - validation, draft/apply/undo, conflict-free key bindings
  even in a hand-edited `settings.json`.
- `src/menu.py` - title, pause, options and victory screens; dropdowns, hover,
  click and keyboard navigation.  The victory card is a report and not a launch
  pad: it lists every species found with its own portrait and hands control back,
  because an island is left by walking to the boat or the plane and asking it to
  go.  The voyage card counts the crew aboard down and hands the run back to the
  menu once the sea will not take a bigger hull.
- `src/forest.py`, `src/creature.py`, `src/player.py`, `src/sprites.py`,
  `src/audio_generator.py` - layout rules, hiding and AI, hero movement and
  notification bubbles, procedural sprites, procedural music and SFX
  (`smoke_forest`, `smoke_creature`, `smoke_player`, `smoke_sprites`,
  `generate_audio`).
- `src/terrain.py`, `src/village.py` - the heightmap island with its rivers,
  ponds, beaches, cliffs, meadow and scrub; the road net routed between the
  villages and the crossings it reports where a road cannot go round the water;
  and the villages themselves - houses, props, clearings and arrival points.
  The mask `terrain` returns is the authority on what may be built on and what
  stops a body: the world builder plants, bridges and routes against it,
  `smoke_forest` checks the layout in it, and `smoke_player` walks the roads it
  allows.  `grow_map_size()` is the same call the voyage screen reads ahead in:
  each victory adds `ISLAND_GROWTH_PERCENT` to both axes, snapped to whole
  terrain cells and capped at `MAX_WORLD_SIZE`, and `can_sail()` is whether the
  next island would still be bigger than this one.
- Scenery blocks by the pixels it draws, not by the box around them:
  `TerrainObject.blocks()` tests the hero against a `pygame.mask` cut from the
  blocking band of the sprite (`src/terrain.py`), so the hero walks into the gap
  under a canopy, between the stones of a cluster and through the door of a hut,
  while the trunk, the stone and the wall still stop him.  `src/forest.py` keeps
  a blocking index so a step only asks about the few objects it can reach, and
  `smoke_player` proves the trunk holds and the canopy does not.

## Loose ends (real, verified)

1. **No player-facing documentation.** There is no `README`; controls, first
   run behaviour (assets are generated on first launch) and the command line
   flags only live in `--help` and docstrings.
2. **No test framework.** The smoke scripts are standalone and must be run
   through `tools/dev/_run_all.py`; there is no `pytest` layout, no coverage
   and no CI configuration.
3. **`tools/dev/_*.py` are scratch tools.** They work, but they are undocumented
   outside their own docstrings and are not wired into a single `check` entry
   point.  Either promote them to a supported `tools/check.py` or drop them
   once a real linter/test runner lands.
4. **Legacy input path.** `Player.handle_input` still falls back to
   `pygame.key.get_pressed()` with its own copy of the default layout when no
   `InputManager` is passed, which bypasses rebinding.  It is only reachable
   from direct `Player(...)` construction in tests; delete it once every call
   site supplies an `InputManager`.
5. **Test blind spot to keep an eye on.** Several input tests hand the input
   manager a `{action: bool}` dictionary, which short-circuits to action names
   and skips the name-to-keycode conversion entirely - the real game passes a
   pygame key sequence.  Any new input test must use the sequence path (see
   `_check_keycodes` in `tools/smoke_app.py`), or it will not cover what the
   player actually experiences.
6. **Scenery still seals small pockets.** Creatures no longer hide in them, and
   no village is cut off by them, but the hero can still walk into a cul-de-sac:
   16-27 separate regions and 335-550 stranded 16 px cells per world.  The old
   guess that trunk spacing is what seals them does not survive being measured
   (`python tools/dev/_pockets.py`: four worlds, one family of scenery switched
   off at a time):

   | Regions / stranded cells | Both | No boulders | No trees | Neither |
   | --- | --- | --- | --- | --- |
   | seed 1 | 16 / 429 | 8 / 106 | 6 / 11 | 1 / 0 |
   | seed 2 | 26 / 344 | 22 / 493 | 12 / 134 | 7 / 88 |
   | seed 3 | 24 / 335 | 20 / 340 | 13 / 548 | 7 / 232 |
   | seed 4 | 27 / 534 | 11 / 242 | 9 / 280 | 5 / 360 |

   Both families seal pockets, and the bare island - villages, props, water and
   cliffs alone - still leaves 1-7 regions of its own.  Spacing trunks 90 px
   centre-to-centre instead of 52 px costs 23-51% of the trees (86 becomes 42 on
   seed 2) and moves regions 16->12, 26->18, 24->27, 27->13: a poor trade, and
   seed 3 gets worse.  What has not been tried is the gate a trunk and a boulder
   form together: the two passes still measure candidates only against their own
   family, each keeping its own `placed` list (`_place_trees`,
   `_place_boulder_clusters`), so nothing stops a stone standing 20 px off a
   trunk.  `tools/dev/_reachcheck.py` prints the region and stranded-cell counts
   per world, so any fix is measured rather than argued about.
   Re-measured over 12 worlds after blocking moved to the drawn outline: 0
   unreachable hiding spots, 0 unfindable creatures and every bridge deck
   standable in its own region, with 18-30 regions and 149-665 stranded grass
   cells a world - the outline neither opens these pockets nor closes them, so
   this stays open.

   2026-11-15: the sealing is now attacked rather than merely measured.
   Widening every river to three bodies (~120 px) pushed the wet band inland,
   which crowded the island and cut parts of it clean off, so generation grew
   two guarantees and the tree grew two tools:

   - `_guarantee_crossings` lays the footbridges a hero wants (spaced by
     `CROSSING_SPACING`, scored against the village gates so the first decks
     land where people are) and then causeways aimed at the ground the water has
     cut off, until what remains stranded is landscape rather than a broken
     world (`CROSSING_SEVERED_SHARE`, 2%).  A bank has to be ground the hero's
     40 px body actually fits on - `_bank` walks on over dry cells too narrow to
     stand on instead of landing a deck in the bulrushes - and each deck is then
     cleared of scenery measured from the deck rect outwards by
     `BRIDGE_CORRIDOR`, which is the same box the tests ask about.

     Later the same day both passes were put under a stricter leave-alone rule: a
     deck may only be laid where it is *wanted*, which is two tests rather than
     one.  `_ground_labels` numbers every piece of ground the island has and
     `_cuts_ground` refuses any candidate whose two banks already wear the same
     number - the hero could walk round that water, so the deck was scenery.
     `_running_water` groups the water into bodies and keeps only the bodies that
     drain to the sea (a channel that reaches the sand within three cells is on
     its way out), because a river and a pond are the same terrain id and only
     hydrology tells them apart: no bridge goes over a pond, and none over a lake
     either unless the lake is genuinely the reason a field cannot be reached.

     OPEN, and red in the suite.  Measured today: `_walled_in_check` FAILs - 414
     of 5614 cells stranded on narrow rivers (92.7%) and 531 of 4749 on three
     wide ones (88.9%, floor 90%, ceiling 665) - and the log says the same thing
     twice: `still cut off by water after 0 crossing(s)`.  Not one deck survives
     the two new gates, not even on the island where a deck demonstrably used to
     help.  `smoke_forest` is green throughout (0 decks, 98.4% reachable).

     2026-11-15, measured with `tools/dev/_stranded_check.py`, and the answer
     killed the theory written here first.  That theory - that severance and
     `_ground_labels` disagree about connectivity, so the gates refused legitimate
     rescues - is **wrong**, and the tool says why in one line: on all three survey
     islands, every reportable stranded region is classed **"no water wall at
     all"**, and it is all of them - 316 of 414 cells on the narrow island, 469 of
     531 on the wide, the remainder being specks between bends.  The cells sealing
     that ground are `grass`, `meadow`, `scrub`, `sand`, `fen` and `rock`: green
     the hero's 40 px body does not fit on, either because something is standing on
     it or because the strip is a cell or two wide between two arms of a river.
     No bridge touches any of it.  Which means the two gates never blocked a
     rescue, the decks the old code laid were pure coincidence, and the reason the
     count fell to 0 was simply that the comfort pass had been building shortcuts
     and the severance rule stopped it from building those.

     What was therefore done, in judgement order:

     - **`_spread_crossings` had one parameter doing two jobs.** `reach` is
       subscripted as the mask of ground the hero can walk (line 3522) *and* read
       as `reach is None` to choose deck length.  It is now `length` and `reach`,
       separately documented.  This was caught by the new tool raising
       `TypeError: 'int' object is not subscriptable`; a "cleanup" that passed
       `CAUSEWAY_REACH` into the old parameter would have crashed the rescue pass
       the same way, which is worth knowing about the change, not just the bug.
     - **Footbridges are back.** The comfort pass is still refused standing water -
       `_running_water` decides that, and ponds and lakes keep their silence - but
       it is no longer refused *unneeded* water, because a river you could walk
       down to its mouth in a mile is still what bridges are for and an island with
       no bridge on it reads as unused ground.  Severance stays the rescue pass's
       own bar, where a deck must win grass back to exist.  The survey islands went
       from 0 decks to 4 and 5; `smoke_forest` from 0 to 1, which is a world whose
       rivers genuinely cut nothing.
     - **New `RESCUE_SPACING = 220`.** Rescue decks were exempt from `CROSSING_SPACING`
       altogether, so successive rescues could land beside one another: two spans
       within a bowshot read as one bridge built twice, which is the one thing about
       a bridge that everybody notices.  Comfort spacing is unchanged.
     - **`_running_water` grows the coast in four line passes instead of painting a
       7x7 square per sea cell** - the ocean is the biggest thing on the map and a
       world asks this once per bridge it considers.
     - **`_unseal_pockets` was left alone after being wrongly improved twice.**
       Measuring pockets as `standable and not reached` deletes the sealing ring
       from the mask, so every pocket becomes an interior with no wall to cut and
       the pass carves nothing while reporting success (stranded went 414 to 420
       and dry rose, which is the tell).  Cutting six doorways per survey to save
       reach-map rebuilds took down seven trees and seven boulder clusters to win
       back twenty cells, and `smoke_forest` failed for it.  Both edits reverted;
       what survives is the stall guard - stop cutting when the last doors let
       nobody out - and a stop when what remains is under `POCKET_GROUND`.
     - **`_cuts_ground` clamps the row as well as the column**, which could have run
       off the end of the label list for a bank point on the bottom edge.
     - **`src/creature.py::_ground_is_valid` fails closed.** A `TypeError` from
       `standing_distance` used to return True, letting a flyer land wherever the
       rope cannot reach; that is now False, with the missing-method stub still
       allowed to answer nothing.  Water dwellers are also no longer disqualified
       from their own element - the river spots exist for the kraken, and a kraken
       asked to be dry was being told its home is invalid.

     Still open, and red: `walled-in` at 88.4% against a 90% floor.  It read 88.9%
     before this round of changes, so the wide island is marginally worse, not
     unchanged - the comfort decks and the paved ground they carry move both the
     numerator and the denominator, and the honest reading is that nothing here
     fixed it and one of these changes nudged it down by seventeen cells.  The
     measurement says the cure is neither a bridge nor a doorway: it is either
     widening ground that is walkable but too narrow for the hero, or deciding the
     90% floor is aimed at a different island than wide rivers make.  That is a
     design call, so it has been left for one.

     New tool for the next session, **written, crashed once, fixed, never run to
     completion** - the terminal in this session wedged partway through (later
     commands stopped executing at all), so treat it as unverified.  The one crash
     was `terrain.TERRAIN_NAMES` being a tuple of names indexed by id, not a dict;
     `survey` now enumerates it.  `tools/dev/_stranded_check.py` walks each stranded
     region on the same three islands `_walled_in_check` builds and prints what its
     wall is made of (terrain histogram), how far its water is from drained ground
     in cells, the narrowest bank pair in px, and how many candidate decks survive
     each gate under three label sets - `standable`, `OPEN_TERRAIN`, and a walked
     flood of `standable`.  Run `python -u tools\dev\_stranded_check.py > logs\_stranded.txt 2>&1`
     (three islands, a couple of minutes; `-u` because a buffered report is lost if
     the run is cut) and read the tally: "refused by how connected the ground is
     said to be" confirms the model mismatch above; "the water here does not drain"
     with a small nearest-sea distance instead points at the radius; "no water wall
     at all" means the ground is sealed by shoal or cliff and no bridge will ever
     be the answer.  One more number worth knowing before trusting it: the island
     reports 5614 standable cells while the crossing pass is running and 5650 once
     generation has finished, because roads and plazas are paved after the crossings
     are counted - the two tools are not wrong, they measure at different moments.
   - `_unseal_pockets` cuts a doorway into the biggest piece of walkable terrain
     the hero cannot reach, using the same `TRACK_CARVE_KINDS` the road corridor
     is cut with: ground sealed by trees and stones lets itself out through trees
     and stones, not through a village.
   - `tools/smoke_player.py` holds a bearing until the hero is stopped instead of
     turning every 0.75 s, so the ground it covers measures the island's
     connectivity (1435x919 px on a 2600x2000 world) rather than the jitter of a
     drunken walk.
   - `tools/dev/_walled_in_check.py` builds one island at three river widths and
     reports what each strands (358 cells of 5826 narrow, 402 of 4914 wide,
     against a ceiling of 665), and `tools/dev/_bridge_probe.py` prints the walls
     a spawn is standing in.  Both now run in `_run_all.py` alongside the legs,
     landing, river-width, departure and music checks.

   Still open: pockets are cut down, not to nothing - 47 to 521 cells a world remain
   unreachable, walled now by sand, meadow and grass too narrow or too soft for a 40 px
   body rather than by water at all.  Creatures are barred from that ground, which keeps
   them reachable; handing it back to the player wants a widening pass judged by
   walkability rather than by terrain type.  A nook a creature is willing to hide in is
   not necessarily a nook worth reaching, and that question is still nowhere asked.

7. **One seed in ten has a river head cut thinner than the floor promises, and the
   check is right about it.**  Rivers are dealt a width of two to five hero bodies
   (`RIVER_WIDTH_BODIES_RANGE`), so the floor is two bodies, 80 px, and
   `python tools/dev/_riverwidth_check.py` sounds every river against it.  Seed 7
   comes back with two stretches of 65-70 px.  Suspecting the sounding, every short
   reading is now taken again three ways - on twelve bearings, against a disc the
   width the river promised, and by counting how many directions are open water -
   and none of them excuses it: half of all bearings find 75-90 px, no disc 80 px
   across fits anywhere along 90 px of that course, and land lies on most sides of
   the point, which is what a channel looks like and not a bay.  The 370 px that one
   bearing finds is the channel's own length, not its breadth.  So it was the
   rounding, as it always looked like being: `_channel_floor` rounded the cut radius
   with `ceil(radius + 0.5)`, which absorbed the slack meant to keep two bodies two
   bodies, and the head of a river is where a half cell is the whole difference.
   Two edits closed it.  The rounding gives a whole cell now (`ceil(radius + 1.5)`),
   because `_cut_channel` floods a disc of radius `half - 0.5` and the grid keeps only
   the cells whose centres fall inside it, so the last fraction was never water.  And
   `TerrainMap.guarantee_channel_width` asks the finished ground the question the check
   asks - stand in the channel, look square across it, is the water as broad as it was
   dealt? - and cuts again where it is not, which also covers the stretches where a
   second river cuts across on its way down.  `tools/dev/_riverwidth_check.py` is green
   on all ten seeds, seed 7 among them, and the narrowest channel it can find is 130 px
   against the 80 px promised.  `python tools/dev/_riverwidth_check.py 5` still holds
   every river to the widest width a river is ever dealt and reports thin stretches by
   the hundred, which is how it is known the three tests excuse rather than forgive.


## A bridge is only worth building where the water stops somebody

Two rules now gate a deck: `forest._deck_clear` applies them in `_crossings` before the
planks are laid, and `tools/dev/_bridge_end_check.py` asks them again of the decks that
were actually planted.  A deck may touch ground only where it lands, and neither end may
look out over dry ground within `BRIDGE_END_TILES` (five cells) of it: a strait the hero
steps over, a spit, or a shingle bar lying in the channel all leave the hero a way round,
and a bridge built where the hero could have walked round it is scenery with a name on
it.  What is measured is the *water* - the wet span `_wet_reach` finds between the two
banks - and not the length of the deck, which is deliberately laid a cell longer at each
end so that it lands.  Measuring the padded length was tried first: it read the landing
as a way round and vetoed every crossing on every world.  The A/B in
`logs/_bridge_ab.py` grows the same five seeds both ways and is what caught that - with
the rule switched off those seeds plant 2, 1, 1, 1 and 1 deck, and with it on, two decks
survive across the ten swept worlds, both of them legal.  That is the rule working, not
the rule broken: a road router crosses a river where the water is cheapest to step
through, and most of the crossings it chooses are places the hero could wade, which is
precisely where a bridge is scenery.  `BRIDGE_END_TILES` is the dial if that turns out to be too strict a reading - the sweep deliberately fails a world that has lost every
deck, so bridges cannot quietly go extinct without the suite saying so.  The two decks
that do survive are both 70x145 px across a river channel, and the reach check still
reports 0 unreachable hiding spots and 0 unfindable creatures across twelve worlds.  One
consequence worth watching: `creature.HABITAT_ORDER` promises a bridge creature among the
guaranteed round, and a world with no bridge has nowhere to hide one - which the smoke
test tolerates rather than fails, but which is now an ordinary shape of world rather than
a rare one.

## No island without a way off it

`_stand_departure` used to warn and return None when neither a harbour beach nor flat
ground for a strip could be sited.  It now makes one instead: `_beach_a_way_off` takes
the beaches the hero cannot reach, nearest first, cuts a track toward the spawn with
`_carve_to_reach` - straight, since nothing is asked of it but that it leave the trees,
stopping the moment it meets ground the hero has or water it would have to bridge - and
hands the beach back to the ordinary harbour siting.  Carpentry rather than siting, and
the last thing tried before an island is called a dead end.

The pockets of ground that scenery seals, which is what the stranded cells now mostly
are, are no longer given up on after a single try either.  `_unseal_pockets` walks every
cell of a pocket's rim that touches reached ground instead of the first one its scan
happens on, so a doorway held by a house wall no longer abandons a paddock lying behind
a boulder thirty paces along the same wall.


## Ground the island sealed off now gets a footpath

The stranded cells that were left after the carpentry were walled by *ground* rather
than by scenery: a lip the hero cannot climb, trunks standing a little too close for a
body to slip between, a band of marsh that can only be crossed at one thickness.
`_unseal_pockets` looks for something to take down, finds nothing, and the field stays
unreachable - which is why the checks still counted a couple of hundred cells apiece.

`ForestGenerator._footpaths` answers ground with ground. It stands on the flood the hero
already reaches, finds the sealed field nearest to it, and wears a track across: scenery
taken out of the line, the height shaved to a ramp between the two ends it joins - never
lifted, so a lip becomes a step - and the surface left as trodden sand rather than
metalled, because a footpath cobbled across a sheep field is a road wearing boots. The
line bends by a sixth of its own length, since nobody walks a straight line and
`TerrainMap.paint_road` rounds a bend it is handed, which is what makes the result read
as worn rather than ruled. Open water is the one refusal (a sand causeway across a
channel is a bridge pretending to be a path); houses are protected, and made ground -
road and village green - is remembered before the track is laid and put back after, so a
track arrives at a street and leaves by its far side instead of cutting through it. The
pass runs after the carpentry and before the crossing pass, for the reason the carpentry
does: ground opened by a footpath is ground that no longer needs a bridge paid out for
it. `FOOTPATH_WIDTH`, `FOOTPATHS_MAX`, `FOOTPATH_REACH` and `FOOTPATH_FIELD` in
`forest.ForestGenerator` are the dials.

What it bought, measured on the stranded check's own categories rather than on the total
(the total also moves with the water, which is a different pass): the scenery-sealed
paddocks on the narrow-river island fell from pockets of 47, 40, 35, 34 and 33 cells to
pockets of 28, 21, 16, 15 and 14, and the reach check's stranded grass fell from 373 to
176 cells on seed 6 and from 696 to 239 on seed 7, with a dozen tracks laid on each
surveyed island - and the reach check still reports 0 unreachable hiding spots and 0
unfindable creatures across twelve worlds.

What it did not buy is the honest remainder, and the check now says what it is: the
biggest surviving region on that island is 198 cells described as "water wall, but no bank
pair within reach of a deck". A footpath rightly refuses to cross open water, so that
ground is a deck's work, and `_guarantee_crossings` reports "after 0 crossing(s)" - it no
longer finds any crossing it will accept since the channels were given their full width.
That is the next thing to look at, and it is a bridge question rather than a path one:
either the bank-pair test needs revisiting now that rivers are wider, or a field behind a
wide river is simply a field the village never walked to either.

Verified with the whole suite: 19 checks green (`tools/dev/_run_all.py` - smoke sprites,
forest, creature, player, app, plus legs, landing, river width, bridge end, walled-in,
stranded, music, key, lasso/weather, reach, departure, floor, roster fit, footprint and
audio verify), and the style check reports 0 problems - having first caught a missing
blank line between the two new methods, which is the check doing its job.


## The bank pair now looks along the diagonals too

The stranded check had named the survivor precisely: 198 cells described as "water wall,
but no bank pair within reach of a deck", on an island whose crossing pass reported laying
"0 crossing(s)" as though there were nothing to cross. The reason is in
`_spread_crossings`, which grows a line out of the water until it finds bank on both sides
- and grew it along two bearings only, east-and-west and north-and-south. A river that runs
north-east has no two banks facing one another due east or due north within any distance a
deck could span. The siting was not choosing badly; it was blind to an angle, and the field
across the water stayed a view.

Three things had to change, and the middle one was only found because the first made
things worse.

- `ForestGenerator.CROSSING_BEARINGS` probes the two diagonals as well. A stride along a
  diagonal is the diagonal of a cell, so the reach searched and the cost are both scaled by
  that ratio, which is what keeps a crossing squared to the water the cheaper bid wherever
  the water is offering one.
- A crossing record now carries the `bearing` it runs on, and `_add_bridges` turns the deck
  to it. `_is_diagonal` turns only within about eighteen degrees of forty-five: a bridge
  skewed a few degrees to agree with a router reads as a mistake, while a bridge athwart a
  channel that runs athwart the grid reads as built for that channel. What a body walks on
  is not the box a rotated sprite is drawn in - two corners of that box are river that
  nothing is spanning - so `_deck_footprints` walks the deck end to end in strides of its own
  width, leaving a square of plank-way at every stride, and `Forest._decks` believes those
  instead of the bounding box.
- **The siting must not offer a crossing that cannot carry one.** With the diagonals probed
  and nothing else changed, decks went from two to nil: a diagonal crossing is genuinely the
  cheap one, it filled the handful of crossings a survey is allowed to be offered, and every
  one of them was refused downstream by `_crossing_route` or `_deck_clear`. So
  `_deck_would_stand` now asks those two questions - is the line open water from bank to
  bank, and is the water too wide to step over and free of a bar - before a candidate is
  listed. Refused there, it simply is not offered, and the place on the list goes to a
  crossing that will stand.

Measured with `logs/_bridge_diag_ab.py`, which grows the same ten worlds both ways with the
pre-filter on in both: square bearings plant 2 decks, the diagonals plant 4, two of them
turned. On the larger survey worlds `tools/dev/_deck_walk_check.py` finds 9 decks across ten
worlds where it found 2, all of them walkable, and the stranded check's 198-cell field is off
the list - the narrow-river island went from 373 stranded cells and 92.3% of the island
standable to 308 and 93.7%.

That check is new and in the suite. It asks of every planted deck that its middle and both
landings are ground the hero fits on and that the spawn's flood arrives at, and of every
*turned* deck that the planks actually drawn lie along the span the footing believes in - a
turn the wrong way round would lay the bridge out along the river, and nothing else
comparing wood to footing is exactly the sort of thing that passes every other check.
`_bridge_end_check.py` was corrected to match: it measures a turned deck along its own
bearing rather than round its bounding box, which for a deck at forty-five degrees is
largely river, and it says how many decks were turned, so a sweep in which the diagonals
came to nothing on these worlds says so out loud rather than quietly passing.

What this does not touch is the scenery-sealed paddocks above, which are walled by ground
and trees and stay the footpath pass's business.

The check earned its place on its first run, and then failed for a reason of its own: it
took one line down the middle of the deck and reported the planks missing, which is exactly
what the seams between planks - left transparent on purpose so the water shows through - do
to a single line. Asked instead at the two ends of the footing, and swept right across the
planking, it passes; and `logs/_turn_probe.py`, which paints the same bridge and measures
which way the wood actually ended up lying, is what showed that the rotation was never the
thing at fault. Ten worlds, 9 decks, 2 of them turned to the water, every one of them walked
through end to end.


## Candidate enhancements (ideas, not defects)

- Gamepad / controller bindings alongside the keyboard map.
- Crossfade between the main theme and the gameplay loop instead of a hard cut.
- Adjustable UI text scale and a colour-blind-safe hint palette.
- Localisation: every string is inline English today.
- Per-profile settings files, and remembering the last seed for a "continue".
- Sprite atlas packing plus a culling benchmark if the forest grows past the
  current ~2000x1500 world.

## Dependencies

`requirements.txt` matches the runtime: `pygame-ce==2.5.8`, `numpy==2.5.4`
on CPython 3.15.  No binary assets are committed - sprites, music and effects
are generated into `assets/` on first run, which is why `.gitignore` ignores
`assets/audio/*.wav` and `assets/images/`.
