"""Work out which scenery seals the pockets the hero cannot walk into.

Run with ``python tools/dev/_pockets.py``.

``tools/dev/_reachcheck.py`` proves the round can always be finished, but it also
prints a region count and a stranded-cell count per world, and those are not zero:
the hero still runs into cul-de-sacs.  The obvious explanation - trunks standing
52 px apart, too close for a 40 px body to slip between - is easy to state and hard
to act on, because trunk spacing is what makes the forest a forest.

So this measures rather than argues.  It rebuilds the same worlds with one family of
scenery switched off at a time and reports how many regions the ground breaks into
and how many standable cells end up stranded.  A family that is really sealing
pockets makes the ground noticeably more connected when it is removed; a family that
changes nothing was never what sealed them.  The last variant, with no scenery at
all, is what the island, its villages and its roads do on their own.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "tools", "dev"))
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame  # noqa: E402
import config  # noqa: E402
import forest as forest_module  # noqa: E402
import _reachcheck as reach  # noqa: E402

#: Worlds to measure.  Four is enough to show a trend and cheap to rebuild.
SEEDS = (1, 2, 3, 4)
#: A density this large plants nothing in the family it is applied to.
NONE_DENSITY = 10 ** 9


def measure(forest_obj):
    """
    Count the regions and stranded cells of one world, as the hero's body fits it.

    @param forest_obj: World to survey
    @returns ``(regions, stranded_cells)`` on the survey grid
    """
    cols, rows, grid = reach.walkable(forest_obj, config.PLAYER_SIZE)
    seen, _start = reach.reachable(forest_obj, cols, rows, grid)
    _labels, sizes, _boxes = reach.components(cols, rows, grid)
    return (len(sizes), sum(grid) - sum(seen))


def main(argv):
    """
    Rebuild the survey worlds once per scenery variant and print the comparison.

    @param argv: Unused; the variants and seeds are fixed
    @returns Process exit code, always 0 - this reports, it does not judge
    """
    pygame.init()
    generator = forest_module.ForestGenerator
    tree_area = generator.TREE_DENSITY_AREA
    cluster_area = generator.CLUSTER_DENSITY_AREA
    variants = (("trees and boulders", tree_area, cluster_area,
                 generator.TREE_SPACING),
                ("no boulders", tree_area, NONE_DENSITY, generator.TREE_SPACING),
                ("no trees", NONE_DENSITY, cluster_area, generator.TREE_SPACING),
                ("neither", NONE_DENSITY, NONE_DENSITY, generator.TREE_SPACING),
                ("trees 90 px apart", tree_area, cluster_area, 90))
    for label, trees, clusters, spacing in variants:
        generator.TREE_DENSITY_AREA = trees
        generator.CLUSTER_DENSITY_AREA = clusters
        generator.TREE_SPACING = spacing
        print("%s:" % label)
        for seed in SEEDS:
            forest_obj = generator(seed).generate_forest()
            regions, stranded = measure(forest_obj)
            print("   seed %-3d trees %3d boulders %3d regions %3d stranded %4d "
                  "cells" % (seed, len(forest_obj.trees), len(forest_obj.boulders),
                             regions, stranded))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
