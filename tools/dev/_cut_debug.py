"""Why does the crossing guarantee lay nothing? Print what it actually sees."""
import os
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "src"))

import config  # noqa: E402
import forest as forest_module  # noqa: E402
import terrain as terrain_module  # noqa: E402

world = forest_module.ForestGenerator(20261108).generate_forest(2600, 2000)
builder = forest_module.ForestGenerator(20261108)
stranded, dry, maps, ground, got = builder._severed_ground(world)
cols, rows, cell, standable, reached = maps
print("ground %d, severed %d, grid %dx%d at %d px" % (dry, len(stranded),
                                                      cols, rows, cell))


def terrain_at(point):
    tmap = world.terrain_map
    at = tmap.cell_index(tmap.col_of(point[0]), tmap.row_of(point[1]))
    return terrain_module.TERRAIN_NAMES[tmap.grid[at]] if at >= 0 else "off"


cuts = builder._water_cuts(world, maps, stranded, ground, got)
print("water cuts found: %d" % len(cuts))
for steps, near, far in cuts[:6]:
    start = (near % cols * cell + cell // 2, near // cols * cell + cell // 2)
    end = (far % cols * cell + cell // 2, far // cols * cell + cell // 2)
    span = ((end[0] - start[0]) ** 2 + (end[1] - start[1]) ** 2) ** 0.5
    route = builder._crossing_route(world, start, end)
    crossings = forest_module._crossings(world.terrain_map, route) if route else []
    print("  cut steps %d span %.0f px  near %s  far %s  route %d  decks %d"
          % (steps, span, terrain_at(start), terrain_at(end), len(route),
             len(crossings)))

# And what is actually around the stranded ground: water, or something else?
kinds = {}
for index in stranded:
    col, row = index % cols, index // cols
    for step in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        other_col, other_row = col + step[0], row + step[1]
        if not (0 <= other_col < cols and 0 <= other_row < rows):
            continue
        other = other_row * cols + other_col
        if standable[other] or reached[other]:
            continue
        point = (other_col * cell + cell // 2, other_row * cell + cell // 2)
        kinds[terrain_at(point)] = kinds.get(terrain_at(point), 0) + 1
print("what walls the stranded ground in:", kinds)
