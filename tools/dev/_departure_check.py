"""Check that every island can actually be left, and that leaving it is an errand.

Run with ``python tools/dev/_departure_check.py``.

Island hopping is no longer a button on a card: the hero has to walk to a boat or
a plane and ask it to go, which makes the departure a place, and places can be put
in awkward spots.  Four things have to hold on every island, and none of them are
proved by the siting pass alone, because the vessel is stood while the island is
still bare ground and the canopy is planted afterwards:

* the island has a way off it at all - a dead end is not an island;
* the gangway can be walked to from wherever the hero was dropped;
* the gangway will hold the hero's whole body, which for a harbour means standing
  on a jetty deck over water;
* no hiding spot sits inside the keep-clear box, because the look key can only
  mean one thing where the hero stands.

It also reports which kind of vessel each island ended up with, so a run can be
seen to produce both a harbour and an airfield rather than quietly falling back to
whichever ground was easiest to find.
"""
import math
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "src"))
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame  # noqa: E402
import config  # noqa: E402
import forest as forest_module  # noqa: E402

#: Seeds and sizes to grow, cycled across the two kinds of departure so that a run
#: asks for a harbour and an airfield equally often.  Every size here is one the
#: game can be asked to build - the smallest is the floor the options menu cannot
#: step below, the rest are strides above it - because probing islands the generator
#: is no longer allowed to make only finds faults in worlds nobody will play.
CASES = tuple((20260607 + index * 37,
               (((int(config.MIN_MAP_WIDTH), int(config.MIN_MAP_HEIGHT)),
                 (2200, 1600), (2400, 1800),
                 (2800, 2100))[index % 4]),
               ("harbour", "airfield")[index % 2])
              for index in range(24))


def check_island(island, seed, size, wanted, problems):
    """
    Grow one island and ask whether it can honestly be walked off.

    @param island: Which case this is, for the report
    @param seed: World seed to grow
    @param size: ``(width, height)`` of the island in pixels
    @param wanted: The kind of departure this island was asked for
    @param problems: List to append every failure to
    @returns The kind of vessel the island ended up with, or None when it has
        no way off it at all
    """
    world = forest_module.ForestGenerator(seed=seed).generate_forest(
        size[0], size[1], departure=wanted)
    gone = world.departure
    if gone is None:
        problems.append("seed %d asked for %s at %dx%d and got no way off at all"
                        % (seed, wanted, size[0], size[1]))
        return None
    hero = pygame.Rect(0, 0, *config.PLAYER_SIZE)
    hero.center = gone.board_point
    stands = not world.is_blocked(hero)
    walks = world.reachable(gone.board_point)
    crowded = [spot for spot in world.hiding_spots
               if gone.clear.collidepoint(spot.hide_point)]
    distance = math.hypot(gone.board_point[0] - world.spawn_point[0],
                          gone.board_point[1] - world.spawn_point[1])
    print("island %2d seed %d %dx%d asked %-8s got %-8s board %5d,%5d dist %4d "
          "stands %-5s walks %-5s decks %d spots-in-clear %d"
          % (island, seed, size[0], size[1], wanted, gone.kind,
             gone.board_point[0], gone.board_point[1], distance, stands, walks,
             len(gone.decks), len(crowded)), flush=True)
    if not stands:
        problems.append("seed %d: the gangway at %s will not hold the hero"
                        % (seed, gone.board_point))
    if not walks:
        problems.append("seed %d %s: the gangway at %s cannot be walked to"
                        % (seed, gone.kind, gone.board_point))
    if crowded:
        problems.append("seed %d: %d hiding spot(s) sit at the gangway, so the "
                        "look key there would mean two things"
                        % (seed, len(crowded)))
    if gone.vessel.kind not in forest_module.SOLID_KINDS:
        problems.append("seed %d: the %s would never be drawn"
                        % (seed, gone.vessel.kind))
    return gone.kind


def main() -> int:
    """
    Grow every case and report every island that could not be left.

    @returns Process exit code, 0 when every island had a reachable vessel
    """
    pygame.init()
    pygame.display.set_mode((64, 64))
    problems = []
    kinds = {}
    for island, (seed, size, wanted) in enumerate(CASES, 1):
        kind = check_island(island, seed, size, wanted, problems)
        kinds[kind or "none"] = kinds.get(kind or "none", 0) + 1
    print("kinds seen: %s" % kinds)
    print("PROBLEMS: %s" % ("; ".join(problems) if problems else "none"))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
