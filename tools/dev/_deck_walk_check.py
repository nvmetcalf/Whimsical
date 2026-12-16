"""Can the hero walk the decks that were planted, square or turned?

:func:`forest._deck_footprints` decides what a turned deck is walkable on, and a
bridge drawn at forty-five degrees occupies a very different box from the one it is
drawn in.  This grows worlds, finds every deck, and asks of the middle and both
landings whether the hero's body fits there and whether the flood fill from the spawn
gets there - which is the only question a bridge has to answer.

Run with ``python logs/_deck_cross_check.py``.
"""
import math
import os
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "src"))

import pygame  # noqa: E402
import forest as forest_module  # noqa: E402

# Reading the alpha of a sprite needs a display to read it against, and the dummy
# driver named above gives the tools a screen nobody can see.
pygame.display.set_mode((32, 32))

SEEDS = range(1, 11)
swept = angled = bad = 0
for seed in SEEDS:
    world = forest_module.ForestGenerator(seed).generate_forest(2600, 2000)
    builder = forest_module.ForestGenerator(seed)
    stranded, dry, _maps, _ground, _reached = builder._severed_ground(world)
    cols, rows, cell, standable, reached = world._reach_maps(None)

    def at(point, key):
        col = min(cols - 1, max(0, int(point[0]) // cell))
        row = min(rows - 1, max(0, int(point[1]) // cell))
        return key[row * cols + col]

    report = []
    for bridge in world.bridges:
        geometry = getattr(bridge, "deck", None)
        swept += 1
        if geometry is not None:
            centre, direction, length, width = geometry
            angled += 1
            ends = [(centre[0] - direction[0] * length * 0.5,
                     centre[1] - direction[1] * length * 0.5),
                    centre,
                    (centre[0] + direction[0] * length * 0.5,
                     centre[1] + direction[1] * length * 0.5)]
            label = "turned"
            # A turned deck is drawn by rotating a sprite and walked on a footprint
            # built from the same bearing, so both could be quietly wrong together if
            # the turn went the wrong way round.  The planks themselves are therefore
            # asked, at the two ends of the footing rather than in its middle: a bridge
            # laid out along the river instead of across it still has wood under
            # anybody standing in the middle of it, and it is the ends of it that would
            # be over nothing.  Each end is swept right across the planking, because the
            # seams between the planks are deliberately left transparent for the water to
            # show through, and a single line taken down the middle of a bridge finds
            # gaps as often as it finds wood.
            planks = pygame.surfarray.array_alpha(bridge.sprite)
            across, down = planks.shape
            angle = math.atan2(float(direction[1]), float(direction[0]))
            cos, sin = math.cos(angle), math.sin(angle)
            landings = 0
            for share in (-0.42, 0.42):
                along = length * share
                for step in range(13):
                    side = width * (step / 12.0 - 0.5)
                    u = int(across / 2.0 + along * cos - side * sin)
                    v = int(down / 2.0 + along * sin + side * cos)
                    if (0 <= u < across and 0 <= v < down
                            and planks[u, v] > 8):
                        landings += 1
                        break
            if landings < 2:
                bad += 1
                report.append("    turned deck at %d,%d: %d of its 2 ends are not "
                              "standing on the wood drawn for them"
                              % (bridge.rect.centerx, bridge.rect.centery,
                                 landings))
        else:
            rect = bridge.rect
            if rect.height > rect.width:
                ends = [(rect.centerx, rect.top),
                        (rect.centerx, rect.centery),
                        (rect.centerx, rect.bottom)]
            else:
                ends = [(rect.left, rect.centery),
                        (rect.centerx, rect.centery),
                        (rect.right, rect.centery)]
            label = "square"
        fits = sum(1 for point in ends if at(point, standable))
        walked = sum(1 for point in ends if at(point, reached))
        if walked < 3:
            bad += 1
            report.append("    %s deck at %d,%d: %d of 3 points standable, %d of 3 "
                          "reached" % (label, bridge.rect.centerx,
                                       bridge.rect.centery, fits, walked))
    planted = len(world.bridges)
    print("seed %2d: %d deck(s), %d stranded of %d ground cells"
          % (seed, planted, sum(1 for v in stranded if v), dry))
    for line in report:
        print(line)
print("\n%d deck(s) checked, %d turned to the water, %d not walked through end to "
      "end" % (swept, angled, bad))
print("RESULT:", "FAIL" if bad else "PASS")
sys.exit(1 if bad else 0)
