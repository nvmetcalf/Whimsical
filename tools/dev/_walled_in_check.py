"""Is the hero walled in by the rivers, or did the random walk just give up?

The player smoke test once covered 370x284 px of ground on wide-river islands and
1735x728 on narrow ones, and the number was taken as evidence that the hero was
shut in.  A wander only measures where the hero happened to be told to go: that
one turned on a timer every 45 frames and could not find a way out of a village
lane, never mind an island.  The walk now holds a bearing until it is stopped, and
this tool ignores walkers entirely - it flood-fills the island from the spawn
point, which answers the only question that matters about a river: how much of the
world is still on the hero's side of it.
"""
import os
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "src"))

import config  # noqa: E402
import forest as forest_module  # noqa: E402

#: The world the player smoke test builds.
SEED = 20261108
WIDTH, HEIGHT = 2600, 2000
#: What the generator asked for before the channels were widened.
OLD_DENSITY = 300000
OLD_RANGE = (2, 6)
#: Share of the dry ground the hero has to be able to walk on for an island to be
#: worth landing on.  Anything less and the round is won by whoever happens to be
#: on the hero's side of the water.
MIN_REACHABLE_SHARE = 0.90
#: How much ground an island may leave on the far side of a wall, counted in cells
#: rather than as a share of the island.  A share is the wrong measure for a change
#: that adds water: a wider channel takes dry ground out of the world, so the same
#: pockets of unreachable grass are a bigger proportion of a smaller island, and the
#: proportion says nothing about whether the hero is walled in.  665 is the worst
#: world the twelve-world reach survey measured before any of this, recorded in
#: todo.md; an island is held to the standard the project has already lived with.
STRANDED_CEILING = 665


def layout(spread, density, river_range, seed=SEED, width=WIDTH, height=HEIGHT):
    """
    Build one island and flood-fill it from the spawn point.

    @param spread: ``(narrowest, broadest)`` a river may be dealt, in hero bodies
    @param density: Ground pixels drained by one river
    @param river_range: Fewest and most rivers an island may be dealt
    @param seed: Which island to build
    @param width: World width in pixels
    @param height: World height in pixels
    @returns Dict of the measurements that say whether the island works
    """
    config.RIVER_MIN_WIDTH_BODIES = spread[0]
    config.RIVER_WIDTH_BODIES_RANGE = spread
    forest_module.RIVER_DENSITY_AREA = density
    forest_module.RIVERS_RANGE = river_range
    world = forest_module.ForestGenerator(seed).generate_forest(width, height)
    cols, rows, cell, standable, reached = world._reach_maps(None)
    dry = sum(1 for value in standable if value)
    got = sum(1 for value in reached if value)
    low_x = low_y = None
    high_x = high_y = 0
    for row in range(rows):
        for col in range(cols):
            if not reached[row * cols + col]:
                continue
            low_x = col if low_x is None else min(low_x, col)
            low_y = row if low_y is None else min(low_y, row)
            high_x = max(high_x, col)
            high_y = max(high_y, row)
    rivers = len(getattr(world, "rivers", ()) or ())
    return {
        "rivers": rivers,
        "dry": dry,
        "stranded": dry - got,
        "share": (got / float(dry)) if dry else 0.0,
        "wide": (high_x - low_x + 1) * cell,
        "high": (high_y - low_y + 1) * cell,
        "bridges": len([item for item in world.objects
                        if getattr(item, "kind", "") == "bridge"]),
    }


def main():
    problems = []
    print("%-30s %7s %8s %8s %8s %8s %7s"
          % ("island", "dry px2", "stranded", "reached", "wide", "high", "decks"))
    rows = {}
    for label, spread, density, river_range in (
            ("narrow rivers (as they were)", (2, 2), OLD_DENSITY, OLD_RANGE),
            ("rivers as dealt, 2-5 bodies", (2, 5), OLD_DENSITY, OLD_RANGE),
            ("five bodies wide, 3 rivers", (5, 5), 1150000, (1, 3))):
        found = layout(spread, density, river_range)
        rows[label] = found
        print("%-30s %7d %8d %7.1f%% %8d %8d %7d"
              % (label, found["dry"], found["stranded"],
                 found["share"] * 100.0, found["wide"], found["high"],
                 found["bridges"]))
    narrow = rows["narrow rivers (as they were)"]
    now = rows["rivers as dealt, 2-5 bodies"]
    if now["share"] < MIN_REACHABLE_SHARE:
        problems.append("wide rivers leave the hero %.1f%% of the dry ground "
                        "instead of the %.0f%% an island has to offer"
                        % (now["share"] * 100.0, MIN_REACHABLE_SHARE * 100.0))
    if now["stranded"] > STRANDED_CEILING:
        problems.append("the wide island strands %d cells of ground the hero "
                        "cannot stand on, past the %d the twelve-world survey "
                        "left on the table" % (now["stranded"], STRANDED_CEILING))
    print("the narrow island strands %d cells of %d, the wide one %d of %d: the "
          "wider water itself took %d cells of dry ground out of the world"
          % (narrow["stranded"], narrow["dry"], now["stranded"], now["dry"],
             narrow["dry"] - now["dry"]))
    print("PROBLEMS:", problems if problems else "none")
    print("RESULT:", "PASS" if not problems else "FAIL")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
