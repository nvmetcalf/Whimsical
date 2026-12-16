"""What is the hero's neighbourhood walled in by, on the seed the smoke test uses?

Run with ``python tools/dev/_bridge_probe.py``.

The wander check measures one seeded random walk, so a small number can mean
either "the island is cut up" or "the walk never found the door".  This asks the
question the walk cannot answer: what actually stands between the hero's starting
ground and the rest of the island, and where did the carpentry end up standing.
"""
import logging
import math
import os
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "src"))
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

import config  # noqa: E402
import forest as forest_module  # noqa: E402
import terrain as terrain_module  # noqa: E402

world = forest_module.ForestGenerator(20261108).generate_forest(2600, 2000)
spawn = world.spawn_point
print("spawn %r, %d village(s), %d bridge(s)"
      % (spawn, len(world.villages), len(world.bridges)))
for bridge in world.bridges:
    print("  deck at %r %s %dx%d"
          % (bridge.rect.center, getattr(bridge, "orientation", "?"),
             bridge.rect.width, bridge.rect.height))
    print("     %.0f px from the spawn" % math.dist(bridge.rect.center, spawn))

maps = world._reach_maps(None)
cols, rows, cell, standable, reached = maps
names = terrain_module.TERRAIN_NAMES
tmap = world.terrain_map


def terrain_of(point):
    at = tmap.cell_index(tmap.col_of(point[0]), tmap.row_of(point[1]))
    return tmap.grid[at] if at >= 0 else terrain_module.OCEAN


near = 250
wall = {}
whole = 0
for index in range(cols * rows):
    if not reached[index]:
        continue
    col, row = index % cols, index // cols
    here = (col * cell + cell // 2, row * cell + cell // 2)
    if math.dist(here, spawn) > near:
        continue
    whole += 1
    for step in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        other_col, other_row = col + step[0], row + step[1]
        if not (0 <= other_col < cols and 0 <= other_row < rows):
            continue
        other = other_row * cols + other_col
        if reached[other]:
            continue
        if terrain_module.WATER == terrain_of(here):
            key = "the hero's own bank is water"
        elif terrain_module.WATER == terrain_of((other_col * cell + cell // 2,
                                                 other_row * cell + cell // 2)):
            key = "water beyond"
        elif standable[other]:
            key = "dry ground the scenery is standing on"
        else:
            key = "%s beyond" % names[terrain_of(
                (other_col * cell + cell // 2, other_row * cell + cell // 2))]
        wall[key] = wall.get(key, 0) + 1
print("the hero's first %d px touches:" % near)
for key, count in sorted(wall.items(), key=lambda item: -item[1]):
    print("  %-40s %d edge(s)" % (key, count))
print("ground within %d px the hero can stand on: %d cell(s)" % (near, whole))

wide = 0
box = [10 ** 7, -1, 10 ** 7, -1]
for row in range(rows):
    for col in range(cols):
        point = (col * cell + cell // 2, row * cell + cell // 2)
        if terrain_of(point) == terrain_module.WATER:
            wide += 1
        if reached[row * cols + col]:
            box[0] = min(box[0], point[0])
            box[1] = max(box[1], point[0])
            box[2] = min(box[2], point[1])
            box[3] = max(box[3], point[1])
print("river cells: %d (%.0f px of water at %d px cells)"
      % (wide, wide * cell * 0.8, cell))
print("island reach: %d of %d standable cells, spanning %dx%d px"
      % (sum(reached), sum(standable), box[1] - box[0], box[3] - box[2]))
