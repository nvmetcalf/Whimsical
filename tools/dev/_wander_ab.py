"""Was the hero's wander always this short, or did widening the rivers do it?

The player smoke test asks the hero to wander for 2400 frames and cover at least
400x250 px.  Widening the rivers to three bodies came out 30 px short of the
width, which is either a real loss of ground or a threshold that was always
sitting on an edge.  Both are worth knowing, and neither can be settled by
arguing: this generates the same island twice, once with rivers as narrow as
they used to be and once as wide as they are now, and measures how far the hero
actually gets in each.
"""
import os
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import config  # noqa: E402
import forest as forest_module  # noqa: E402
import player as player_module  # noqa: E402
import input_manager as input_module  # noqa: E402
import smoke_player  # noqa: E402

#: The world and hero the smoke test itself uses, so this measures the same thing.
SEED = 20261108
WIDTH, HEIGHT = 2600, 2000
#: What the generator was asked for before the channels were widened.
OLD_DENSITY = 300000
OLD_RANGE = (2, 6)


def wander(bodies, density, river_range):
    """
    Build one island at a given river width and walk the hero around it.

    @param bodies: Shortest channel, counted in hero bodies abreast
    @param density: Ground pixels drained by one river
    @param river_range: Fewest and most rivers an island may be dealt
    @returns ``(width, height)`` of the ground covered, plus walkable share
    """
    config.RIVER_MIN_WIDTH_BODIES = bodies
    config.RIVER_WIDTH_BODIES_RANGE = (bodies, bodies)
    forest_module.RIVER_DENSITY_AREA = density
    forest_module.RIVERS_RANGE = river_range
    world = forest_module.ForestGenerator(SEED).generate_forest(WIDTH, HEIGHT)
    hero = player_module.Player(world_size=(world.width, world.height))
    hero.respawn(world.spawn_point, world)
    manager = input_module.InputManager()
    bounds = smoke_player._random_walk(world, hero, manager, [])
    wide = bounds[1] - bounds[0]
    high = bounds[3] - bounds[2]
    share = world.reachable_share() if hasattr(world, "reachable_share") else None
    return wide, high, share


def main():
    import pygame
    pygame.init()
    pygame.display.set_mode((640, 480))
    print("%-34s %6s %6s %s" % ("rivers", "wide", "high", "passes 400x250"))
    results = {}
    for label, bodies, density, river_range in (
            ("as they were (1 body, 6 max)", 1, OLD_DENSITY, OLD_RANGE),
            ("as they are now (3 bodies, 3)", 3, 1150000, (1, 3)),
            ("3 bodies but six of them", 3, OLD_DENSITY, OLD_RANGE)):
        wide, high, share = wander(bodies, density, river_range)
        results[label] = (wide, high)
        print("%-34s %6d %6d %s" % (label, wide, high,
                                    "yes" if (wide >= 400 and high >= 250)
                                    else "NO"))
    problems = []
    narrow_wide, narrow_high = results["as they were (1 body, 6 max)"]
    now_wide, now_high = results["as they are now (3 bodies, 3)"]
    if narrow_wide < 400 or narrow_high < 250:
        print("\nThe narrow rivers fail the same test, so this is not the "
              "widening: the wander threshold was already on an edge.")
    else:
        problems.append("widening the rivers cost the hero ground: %dx%d px "
                        "against %dx%d px" % (now_wide, now_high,
                                              narrow_wide, narrow_high))
    print("PROBLEMS:", problems if problems else "none")
    print("RESULT:", "PASS" if not problems else "FAIL")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
