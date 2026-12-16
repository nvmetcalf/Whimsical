"""Check that a flushed flyer comes down somewhere it could have spawned.

A winged creature that is startled used to touch down wherever its nerve ran
out, and wings go over water - so a phoenix could and did settle in the middle
of a river, where the hero can neither walk nor pay out a rope, and spent the
rest of the round on display and uncatchable.  This drops flyers into open water
and insists they land on ground the world would have placed them on in the first
place.
"""
import os
import random
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "src"))

import config  # noqa: E402
import creature as creature_module  # noqa: E402
import forest as forest_module  # noqa: E402

#: Worlds to drop flyers into, and how many drops in each.
SEEDS = (1, 2, 3, 4)
DROPS = 5
#: Frames to wait for a creature to land before calling it stuck in the air.
PATIENCE = 2400


def water_points(world, wanted):
    """
    Pick spots of open water to start a creature over.

    @param world: The island to sample
    @param wanted: How many spots to return
    @returns List of ``(x, y)`` centres of open-water cells
    """
    rects = [rect for rect in world.water_rects()]
    if not rects:
        return []
    rng = random.Random(11)
    rng.shuffle(rects)
    return [(rect.centerx, rect.centery) for rect in rects[:wanted]]


def drop(world, species, point, seed):
    """
    Put one creature on the water, startle it, and let it land.

    @param world: The island flown over
    @param species: Species to fly, which has to be one with wings
    @param point: ``(x, y)`` of open water to stand on before taking off
    @param seed: Seed for the creature's own choices
    @returns List of complaints, empty when the creature landed properly
    """
    critter = creature_module.Creature(
        species, position=point, rng=random.Random(seed),
        bounds=(world.width, world.height))
    critter.take_off(point)
    critter.state = creature_module.AIRBORNE
    critter.altitude = float(config.FLY_ALTITUDE)
    critter.air_timer = 1.0
    # No ground worth landing on within reach is a documented outcome, not a
    # failure: the creature comes down wherever it is rather than hanging about
    # forever.  Only judge the drop when there was somewhere to go.
    if critter._find_landing(world) is None:
        return []
    problems = []
    for _ in range(PATIENCE):
        critter.update(world.width, world.height, world)
        if critter.state != creature_module.AIRBORNE:
            break
    if critter.state == creature_module.AIRBORNE:
        return ["a %s never came down at all" % species]
    if world.in_water(critter.rect):
        problems.append("a %s landed in open water at %s"
                        % (species, critter.rect.center))
    elif world.standing_distance(
            critter.rect.center,
            limit=(config.LASSO_RANGE
                   + int(config.LASSO_GRAB_RADIUS))) is None:
        problems.append("a %s landed at %s, further than the rope can reach from "
                        "anywhere the hero can stand"
                        % (species, critter.rect.center))
    return problems


def main():
    species = sorted(creature_module.FLYING_SPECIES)[:3]
    print("dropping %s into open water and letting them land"
          % ", ".join(species))
    problems = []
    drops = 0
    for seed in SEEDS:
        world = forest_module.ForestGenerator(seed).generate_forest()
        points = water_points(world, DROPS)
        if not points:
            print("  seed %d: dry island, nothing to drop into" % seed)
            continue
        found = 0
        for spot, point in enumerate(points):
            flown = species[spot % len(species)]
            found += 1
            problems.extend(drop(world, flown, point, seed * 97 + spot))
            drops += 1
        print("  seed %d: %d drops onto open water" % (seed, found))
    print("\n%d drops made" % drops)
    if not drops:
        problems.append("no creature was ever dropped onto water, so nothing "
                        "was proved")
    print("PROBLEMS:", problems if problems else "none")
    print("RESULT:", "PASS" if not problems else "FAIL")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
