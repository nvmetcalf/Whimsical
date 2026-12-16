"""Prove the smallest island the game may build always has a way off it.

The generator used to be allowed to build islands two strides smaller than this,
and they were the ones that came out unescapable: a wide river would take the
harbour beach and the flat ground for a strip together, and the hero stood on an
island with neither boat nor plane.  The floor has been raised to the size the game
boots at, so this check holds that decision in place - it asks, of the smallest
island the options menu can be stepped down to, whether a departure was sited and
whether the hero can walk to it.

Run:  python tools/dev/_floor_check.py [islands]
"""

import logging
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))), "src"))

import pygame                                          # noqa: E402

import config                                          # noqa: E402
import forest as forest_module                         # noqa: E402

logging.getLogger("whimsical").setLevel(logging.ERROR)

ISLANDS = max(2, int(sys.argv[1])) if len(sys.argv) > 1 else 6


def main():
    width = int(config.MIN_MAP_WIDTH)
    height = int(config.MIN_MAP_HEIGHT)
    print("smallest island the game may build: %dx%d (%d of them)"
          % (width, height, ISLANDS))
    problems = []
    for index in range(ISLANDS):
        seed = 20260903 + index * 41
        wanted = ("harbour", "airfield")[index % 2]
        world = forest_module.ForestGenerator(seed=seed).generate_forest(
            width, height, departure=wanted)
        gone = world.departure
        if gone is None:
            problems.append("seed %d: island has no way off it" % seed)
            continue
        hero = pygame.Rect(0, 0, *config.PLAYER_SIZE)
        hero.center = gone.board_point
        if world.is_blocked(hero) or not world.reachable(gone.board_point):
            problems.append("seed %d: the %s cannot be walked to"
                            % (seed, gone.kind))
            continue
        print("  seed %d  %-8s board %5d,%-5d stands and walks"
              % (seed, gone.kind, gone.board_point[0], gone.board_point[1]))
    print("PROBLEMS: %s" % (problems or "none"))
    print("RESULT: %s" % ("FAIL" if problems else "PASS"))


if __name__ == "__main__":
    main()
