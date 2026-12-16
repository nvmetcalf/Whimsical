"""Do the bridges on these islands stand over water the hero could not walk round?

:func:`tools/dev/_crossing_sweep.py` proved the crossing pass out by asking only
whether a deck could be *reached* once it was built.  That question leaves a bridge
free to be pointless: a deck laid across a strait the hero could step over, or laid
where a shingle bar runs through the middle of the channel, stands over nothing the
hero would have been stopped by, and the map has scenery with a name on it.  The
rule that keeps a bridge honest is the one :func:`forest._deck_clear` applies before
a deck is laid - the deck must be over the water for all of its length except where
it lands, and neither end may look out over dry ground within
:data:`forest.BRIDGE_END_TILES` cells - and this asks it of the decks that actually
got planted, on every world in the sweep.

Asking the finished worlds rather than the siting is the point: a deck that passes
the test while it is planned can fail it after the scenery, the roads and the
causeways have had their turn on the ground underneath it.

Nothing is changed by this tool.  The pass mark is that no world reports a deck
grounded away from its ends or overlooked by ground it could be walked round, and
the count of decks swept is reported with it, so a sweep that silently lost every
bridge cannot read as a pass.
"""
import math
import os
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "src"))

import config  # noqa: E402
import terrain  # noqa: E402
import forest as forest_module  # noqa: E402

#: The worlds swept, the same handful the rest of the dev checks use.
SEEDS = range(1, 11)
#: Everything the hero would not be walking on; a deck may stand in any of it.
WET = (terrain.WATER, terrain.OCEAN, terrain.SHOAL)


def decks(forest_obj) -> list:
    """
    Every bridge deck planted on a world.

    @param forest_obj: The world that was grown
    @returns List of :class:`forest.TerrainObject` of kind ``bridge``
    """
    return [obj for obj in forest_obj.objects if obj.kind == "bridge"]


def dry(terrain_map, x, y) -> bool:
    """
    Whether the ground under a world point is ground the hero could walk on.

    @param terrain_map: The world's terrain
    @param x: World x
    @param y: World y
    @returns True when the cell is off the map or is not open water
    """
    index = terrain_map.cell_index(terrain_map.col_of(x), terrain_map.row_of(y))
    return index < 0 or terrain_map.grid[index] not in WET
def sounding(terrain_map, centre, direction, length, tiles):
    """
    Where a deck stands wrong, told apart by which rule it breaks.

    @param terrain_map: The world's terrain
    @param centre: ``(x, y)`` middle of the deck
    @param direction: ``(dx, dy)`` the bearing the deck runs along
    @param length: Length of the deck in world pixels
    @param tiles: How far from an end ground counts as a way round
    @returns ``(grounded, overlooked)``: how many samples of the deck's own line
        stand on ground away from the two landings, and how many of the ends look
        out over ground within the reach
    """
    cell = max(1, int(terrain_map.cell))
    run = math.hypot(float(direction[0]), float(direction[1]))
    if not run or length <= 0.0:
        return 0, 0
    ux, uy = float(direction[0]) / run, float(direction[1]) / run
    half = float(length) * 0.5
    step = max(cell // 2, 1)
    grounded = 0
    walked = -int(half)
    while walked <= int(half):
        # A cell's play at either end is the landing, and the only ground the deck
        # is allowed to stand on; anything drier than that is the deck running
        # aground, or a bar it was laid over the top of.
        if abs(abs(walked) - half) > cell and dry(terrain_map,
                                                  centre[0] + ux * walked,
                                                  centre[1] + uy * walked):
            grounded += 1
        walked += step
    # The water the deck actually crosses, found by walking out from its middle to
    # the first dry ground either way - which is how the siting measured it, and so
    # how short the span has to be before an end looks out over a way round.
    wet_run = 0.0
    for sign in (1.0, -1.0):
        walked = 0.0
        while walked <= half + 2 * cell:
            walked += step
            if dry(terrain_map, centre[0] + ux * walked * sign,
                   centre[1] + uy * walked * sign):
                break
            wet_run += walked
    overlooked = 1 if wet_run < float(tiles * cell) else 0
    return grounded, overlooked
def main() -> int:
    """
    Sweep the worlds and report every deck that fails the rule it was sited by.

    @returns 0 when every deck on every world stands over water alone
    """
    tiles = int(forest_module.BRIDGE_END_TILES)
    print("a deck may touch ground only where it lands, and neither end may look "
          "out over dry ground within %d cells (%d hero bodies of standing room)"
          % (tiles, round(tiles * 10 / float(config.PLAYER_SIZE[0]), 1)))
    problems = []
    found = 0
    angled = 0
    for seed in SEEDS:
        world = forest_module.ForestGenerator(seed).generate_forest()
        tmap = world.terrain_map
        cell = max(1, int(tmap.cell))
        grounded = overlooked = 0
        planted = decks(world)
        for obj in planted:
            rect = obj.rect
            found += 1
            geometry = getattr(obj, "deck", None)
            if geometry is not None:
                # A turned deck knows its own bearing and its own length, which is
                # more than its bounding box knows: the box round a bridge at forty-
                # five degrees is largely river, and measured that way the deck would
                # report itself as standing on ground along half its length.
                centre, direction, length, _planking = geometry
                angled += 1
            else:
                centre = (rect.centerx, rect.centery)
                # The long way of the deck is the way it crosses, so the ends are the
                # two short sides - the only ground it is allowed to stand on.
                if rect.height > rect.width:
                    direction, length = (0, 1), float(rect.height)
                else:
                    direction, length = (1, 0), float(rect.width)
            bad, near = sounding(tmap, centre, direction, length, tiles)
            if bad:
                grounded += 1
                problems.append("seed %d: deck at %d,%d stands on ground away from "
                                "its ends (%d sample(s))"
                                % (seed, rect.centerx, rect.centery, bad))
            if near:
                overlooked += 1
                problems.append("seed %d: deck at %d,%d has dry ground within %d px "
                                "of an end - it could be walked round"
                                % (seed, rect.centerx, rect.centery, tiles * cell))
        print("  seed %2d: %d deck(s), %d grounded, %d overlooked"
              % (seed, len(planted), grounded, overlooked))
    print("\n%d deck(s) swept across %d world(s), %d of them turned to the water"
          % (found, len(list(SEEDS)), angled))
    if not found:
        problems.append("no deck was planted on any world - the sweep proved nothing")
    elif not angled:
        print("NOTE: every deck planted runs square to the grid - the diagonals were "
              "probed and nothing came of them on these worlds")
    for line in problems[:20]:
        print("PROBLEM: " + line)
    print("RESULT:", "FAIL" if problems else "PASS")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
