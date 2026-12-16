"""Why is the hero walled out of the ground the island has?

:meth:`tools/dev/_walled_in_check.py` measures how much ground is stranded and
says nothing about what does the stranding.  That question became urgent when
bridges were restricted to running water that actually severs ground: the survey
island dropped to zero decks and 88.9% of its dry ground reachable, and there
are two opposite readings of that - either the rule is right and the decks the
old code laid were incidental, or the tests that gate a deck are refusing ones
that would genuinely work.  They are told apart by walking up to the wall of each
stranded piece of ground and asking the generator's own questions of it.

For every stranded region this reports what the wall is made of, how far its
water is from the sea, and how many bank pairs survive each gate - water that
drains, and ground that is cut - under both sets of ground labels the generator
currently keeps.  Nothing is changed and nothing is judged: the numbers are the
product, and the pass mark is in :file:`todo.md`.
"""
import math
import os
import sys
from collections import deque

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "src"))

import config  # noqa: E402
import terrain  # noqa: E402
import forest as forest_module  # noqa: E402

#: The world the player smoke test and the walled-in check build.
SEED = 20261108
WIDTH, HEIGHT = 2600, 2000
#: Ground smaller than this is a rock between two bends, not a reportable region.
MIN_BODY = 12
#: The same three islands the walled-in check measures, so the two agree.
VARIANTS = (("narrow rivers (as they were)", 1, 300000, (2, 6)),
            ("wide rivers, three of them", 3, 1150000, (1, 3)),
            ("wide rivers, six of them", 3, 300000, (2, 6)))
WATER_NAME = terrain.TERRAIN_NAMES[terrain.WATER]


def sea_distance(sea, cols, rows):
    """
    How far every cell stands from the nearest open water, in cells.

    @param sea: Bytearray of the cells that drain (sea, shoal, sand)
    @param cols: Grid width in cells
    @param rows: Grid height in cells
    @returns List of cell distances, -1 where nothing drains is reachable
    """
    dist = [-1] * (cols * rows)
    front = deque()
    for index in range(cols * rows):
        if sea[index]:
            dist[index] = 0
            front.append(index)
    while front:
        here = front.popleft()
        col, row = here % cols, here // cols
        for step in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            near_col, near_row = col + step[0], row + step[1]
            if not (0 <= near_col < cols and 0 <= near_row < rows):
                continue
            near = near_row * cols + near_col
            if dist[near] >= 0:
                continue
            dist[near] = dist[here] + 1
            front.append(near)
    return dist


def name_of(masks, index):
    """
    Which terrain an index is, by looking it up in the masks this tool built.

    @param masks: Dict of terrain name to bytearray over the reach grid
    @param index: Reach-grid cell to name
    @returns The terrain's readable name, or ``"?"`` when no mask claims it
    """
    for name, mask in masks.items():
        if mask[index]:
            return name
    return "?"


def kept(forest, gen, labels, maps, pairs):
    """
    Count the bank pairs that would make a deck, under one set of labels.

    @param forest: World being surveyed
    @param gen: Generator whose gates are being asked
    @param labels: Ground labels handed to :meth:`ForestGenerator._cuts_ground`
    @param maps: The reach maps the labels were built from
    @param pairs: ``[(start, end)]`` bank pairs to test
    @returns How many pairs pass both the severance gate and the route test
    """
    cols, cell = maps[0], maps[2]
    total = 0
    for start, end in pairs:
        if not gen._cuts_ground(labels, cols, cell, start, end):
            continue
        if gen._crossing_route(forest, start, end, gen.CAUSEWAY_REACH):
            total += 1
    return total



def survey(label, bodies, density, river_range, tallies):
    """
    Break one island's stranded ground into regions and ask what seals each.

    @param label: Name of this island variant, for the report
    @param bodies: Shortest channel, counted in hero bodies abreast
    @param density: Ground pixels drained by one river
    @param river_range: Fewest and most rivers an island may be dealt
    @param tallies: Dict of verdict to cells, updated in place across islands
    @returns Dict of the island's headline numbers
    """
    config.RIVER_MIN_WIDTH_BODIES = bodies
    config.RIVER_WIDTH_BODIES_RANGE = (bodies, bodies)
    forest_module.RIVER_DENSITY_AREA = density
    forest_module.RIVERS_RANGE = river_range
    world = forest_module.ForestGenerator(SEED).generate_forest(WIDTH, HEIGHT)
    gen = forest_module.ForestGenerator(SEED)
    stranded, dry, maps, _ground, reached = gen._severed_ground(world)
    cols, rows, cell, standable, _reach = maps
    print("\n%s\n%s: %d of %d ground cells stranded - the hero can stand on "
          "%.1f%% of the island"
          % ("=" * 78, label, len(stranded), dry,
             100.0 * (dry - len(stranded)) / max(1, dry)))

    masks = {name: gen._terrain_cells(world, maps, (value,))
             for value, name in enumerate(terrain.TERRAIN_NAMES)}
    sea = gen._terrain_cells(world, maps, (terrain.OCEAN, terrain.SHOAL,
                                           terrain.SAND))
    open_ground = gen._terrain_cells(world, maps, terrain.OPEN_TERRAIN)
    wet = gen._terrain_cells(world, maps, (terrain.WATER,))
    running = gen._running_water(maps, wet, sea)
    dist = sea_distance(sea, cols, rows)
    spawn_x, spawn_y = world.spawn_point
    home_cell = min(cols * rows - 1, max(0, int(spawn_y) // cell * cols
                                         + int(spawn_x) // cell))
    # Three ways of being connected, and the generator uses two of them in one
    # sentence: ground as terrain, ground the body fits on, and ground the body
    # can actually be walked over from where it stands.
    labels_fit = gen._ground_labels(maps, standable)
    labels_open = gen._ground_labels(maps, open_ground)
    labels_walk = gen._ground_labels(maps,
                                     gen._spread(standable, cols, rows, home_cell))
    home = labels_fit[home_cell]
    wanted = set(stranded)
    bank_wet = gen._spread_crossings(world, maps, standable, wet,
                                     gen.CAUSEWAY_REACH, reached, wanted)
    bank_run = gen._spread_crossings(world, maps, standable, running,
                                     gen.CAUSEWAY_REACH, reached, wanted)

    def arriving(pairs, body):
        """The bank pairs whose far end lands inside this region."""
        inside = set(body)
        chosen = []
        for near, far in pairs:
            index = min(cols * rows - 1, max(0, int(far[1]) // cell * cols
                                             + int(far[0]) // cell))
            if index in inside:
                chosen.append((near, far))
        return chosen

    mask = bytearray(cols * rows)
    for index in stranded:
        mask[index] = 1
    regions = gen._bodies(mask, cols, rows)
    small = sum(len(body) for body in regions if len(body) < MIN_BODY)
    for body in regions:
        if len(body) < MIN_BODY:
            continue
        walls = {}
        water = []
        for index in body:
            col, row = index % cols, index // cols
            for step in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                near_col, near_row = col + step[0], row + step[1]
                if not (0 <= near_col < cols and 0 <= near_row < rows):
                    walls["edge of world"] = walls.get("edge of world", 0) + 1
                    continue
                near = near_row * cols + near_col
                if standable[near]:
                    continue
                name = name_of(masks, near)
                walls[name] = walls.get(name, 0) + 1
                if name == WATER_NAME:
                    water.append(near)
        span = [dist[index] for index in water if dist[index] >= 0]
        pairs_wet = arriving(bank_wet, body)
        pairs_run = arriving(bank_run, body)
        across = [math.hypot(far[0] - near[0], far[1] - near[1])
                  for near, far in pairs_wet]
        kept_run = kept(world, gen, labels_fit, maps, pairs_run)
        kept_wet = kept(world, gen, labels_fit, maps, pairs_wet)
        kept_open = kept(world, gen, labels_open, maps, pairs_wet)
        kept_walk = kept(world, gen, labels_walk, maps, pairs_wet)
        apart = sum(1 for index in body if labels_fit[index] == home)
        if kept_run:
            verdict = "a legal deck exists and the pass still left it stranded"
        elif kept_walk or kept_open:
            verdict = "refused by how connected the ground is said to be"
        elif kept_wet:
            verdict = "the water here does not drain, so the gate refused it"
        elif water and not across:
            verdict = "water wall, but no bank pair within reach of a deck"
        elif water:
            verdict = "water wall, banks found and still no deck kept"
        else:
            verdict = "no water wall at all"
        print("  %5d cells  %s" % (len(body), verdict))
        print("           box %4d,%4d %4dx%-4d  wall: %s"
              % (min(index % cols for index in body) * cell,
                 min(index // cols for index in body) * cell,
                 (max(index % cols for index in body)
                  - min(index % cols for index in body) + 1) * cell,
                 (max(index // cols for index in body)
                  - min(index // cols for index in body) + 1) * cell,
                 ", ".join("%s %d" % pair for pair
                           in sorted(walls.items(), key=lambda kv: -kv[1])[:3])
                 or "nothing but ground the body does not fit on"))
        print("           decks kept - running water %d, any water %d, open-"
              "terrain labels %d, walked labels %d | %d of %d cells wear the "
              "spawn's own label" % (kept_run, kept_wet, kept_open, kept_walk,
                                     apart, len(body)))
        print("           water on the wall %d cells, of which draining %d | "
              "nearest drained ground %s cells away | narrowest bank pair %s px"
              % (len(water), sum(1 for index in water if running[index]),
                 min(span) if span else "-", int(min(across)) if across else "-"))
        key = "%s | %s" % (" ".join(label.split()[:3]), verdict)
        tallies[key] = tallies.get(key, 0) + len(body)
    if small:
        print("  %5d cells in regions too small to report" % small)
        tallies["small regions between bends"] = tallies.get(
            "small regions between bends", 0) + small
    return {"stranded": len(stranded), "dry": dry}


def main():
    """
    Survey every island variant and add the verdicts up.

    @returns 0, because a diagnostic is never the thing that failed
    """
    tallies = {}
    for label, bodies, density, river_range in VARIANTS:
        survey(label, bodies, density, river_range, tallies)
    print("\n%s\nWHAT THE STRANDED GROUND IS BEHIND, ACROSS ALL THREE ISLANDS\n%s"
          % ("=" * 78, "=" * 78))
    total = sum(tallies.values())
    for key in sorted(tallies, key=lambda item: -tallies[item]):
        print("  %6d cells  %5.1f%%  %s"
              % (tallies[key], 100.0 * tallies[key] / max(1, total), key))
    print("\nREAD-ONLY DIAGNOSTIC - nothing was changed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
