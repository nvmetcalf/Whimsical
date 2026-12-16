"""Overview render of a generated world, for eyeballing the geography.

Procedural geography is not something a table of cell counts can vouch for: an
island can be 60% land and still look like a blob with a hole in it, and a road
network can connect every village and still run straight through a mountain
range.  This writes a scaled-down picture of a world to ``logs`` so the shapes
can be looked at directly.

Run ``python tools/dev/_world_preview.py --help``.  Stages:

``terrain``  island, coastline, uplands and water only
``world``    the finished forest, with roads, villages and bridges drawn on top
"""
import argparse
import os
import random
import sys
import time

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_SRC = os.path.join(_ROOT, "src")
for _path in (_SRC, _ROOT):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import config  # noqa: E402  (the path setup above must run first)
import terrain  # noqa: E402


#: How strongly the overview shades relief, and the range it is clamped to.
RELIEF_STRENGTH = 0.018
RELIEF_RANGE = (0.60, 1.45)


def render_map(terrain_map, scale: int = 3, relief: bool = True):
    """
    Paint a terrain mask into a small surface and blow it back up.

    The picture is hillshaded rather than flat, because the whole point of looking
    at a generated world is to judge its *relief* - whether a ridge reads as a ridge
    and a valley drains the way it should - and a flat palette cannot show any of
    that.  Light comes from the top left, so a slope facing that way is lit and one
    facing away falls into shadow, which is the same trick every paper map uses.

    @param terrain_map: The :class:`terrain.TerrainMap` to draw
    @param scale: Pixels per mask cell in the finished picture
    @param relief: When False, draw flat terrain colours with no shading
    @returns Surface of the whole world at ``scale`` pixels per cell
    """
    import pygame

    cols, rows = terrain_map.cols, terrain_map.rows
    grid = terrain_map.grid
    height = terrain_map.elevation
    low, high = RELIEF_RANGE
    small = pygame.Surface((cols, rows))
    for row in range(rows):
        base = row * cols
        above = max(0, row - 1) * cols
        below = min(rows - 1, row + 1) * cols
        for col in range(cols):
            index = base + col
            value = grid[index]
            colour = terrain.TERRAIN_COLORS[value]
            if relief and value not in terrain.ANIMATED_TERRAIN:
                left = height[base + max(0, col - 1)]
                right = height[base + min(cols - 1, col + 1)]
                up = height[above + col]
                down = height[below + col]
                factor = 1.0 + ((right - left) + (down - up)) * RELIEF_STRENGTH
                factor = max(low, min(high, factor))
                colour = tuple(int(max(0, min(255, round(channel * factor))))
                               for channel in colour[:3])
            small.set_at((col, row), colour)
    return pygame.transform.scale(
        small, (cols * max(1, int(scale)), rows * max(1, int(scale))))


def draw_overlay(surface, terrain_map, forest, scale: int = 3) -> None:
    """
    Draw the roads, villages and bridges a finished world adds on top.

    @param surface: Rendered overview to mark up, in place
    @param terrain_map: The world's terrain mask, for cell-to-pixel maths
    @param forest: The :class:`forest.Forest` whose features are drawn
    @param scale: Pixels per mask cell used by :func:`render_map`
    """
    import pygame

    cell = terrain_map.cell
    span = max(1, int(scale))

    def to_screen(*point) -> tuple:
        """
        Convert one world point to the overview's shrunken picture.

        A world pixel becomes ``scale / cell`` picture pixels, so the sum of a
        world's width in pixels times the scale over the cell size - not the width
        divided by the two, which is what puts every marker in the top left corner
        and makes the whole overlay look like a scribble in the margin.

        @param point: ``(x, y)`` world coordinates
        @returns ``(x, y)`` pixel coordinates on *surface*
        """
        return (int(point[0]) * span // cell, int(point[1]) * span // cell)

    for river in getattr(forest, "rivers", []):
        points = getattr(river, "points", None)
        if points:
            pygame.draw.lines(surface, (16, 32, 210), False,
                              [to_screen(x, y) for x, y in points], 1)
    for road in getattr(forest, "roads", []):
        points = getattr(road, "points", None)
        if points:
            pygame.draw.lines(surface, (252, 244, 214), False,
                              [to_screen(x, y) for x, y in points], 1)
    for bridge in getattr(forest, "bridges", []):
        if isinstance(bridge, dict):
            centre_x, centre_y = bridge["x"], bridge["y"]
            if bridge.get("orientation") == "horizontal":
                span_x, span_y = bridge["width"], bridge["length"]
            else:
                span_x, span_y = bridge["length"], bridge["width"]
        else:
            centre_x = bridge.rect.centerx
            centre_y = bridge.rect.centery
            span_x, span_y = bridge.rect.width, bridge.rect.height
        corner = to_screen(centre_x - span_x / 2.0, centre_y - span_y / 2.0)
        pygame.draw.rect(surface, (110, 255, 110),
                         pygame.Rect(corner[0] - 1, corner[1] - 1,
                                     max(3, int(span_x) * span // cell),
                                     max(3, int(span_y) * span // cell)), 1)
    for village in getattr(forest, "villages", []):
        centre = to_screen(village.x, village.y)
        pygame.draw.circle(surface, (255, 88, 56), centre, 4)
        pygame.draw.circle(surface, (255, 224, 190), centre, 2)
    spawn = getattr(forest, "spawn_point", None)
    if spawn:
        pygame.draw.circle(surface, (255, 255, 255), to_screen(*spawn), 3)


class Sketch(object):
    """
    Stand-in for a world that has only got as far as its geography.

    :func:`draw_overlay` reads ``rivers``, ``lakes``, ``roads``, ``bridges``,
    ``villages`` and ``spawn_point`` off whatever it is handed, so the geography
    stage can be previewed with a bag of attributes rather than by building a
    whole :class:`forest.Forest` that has nothing in it yet.

    @ivar rivers: River dicts as returned by :meth:`terrain.TerrainMap.carve_rivers`
    @ivar lakes: Lake dicts as returned by :meth:`terrain.TerrainMap.carve_lakes`
    """

    def __init__(self, rivers=(), lakes=(), roads=(), bridges=(), villages=(),
                 spawn_point=None):
        """
        Record one stage of a world's build.

        @param rivers: Rivers cut so far
        @param lakes: Lakes cut so far
        @param roads: Roads laid so far
        @param bridges: Bridges placed so far
        @param villages: Villages sited so far
        @param spawn_point: ``(x, y)`` the hero starts at, when one is known
        """
        self.rivers = list(rivers)
        self.lakes = list(lakes)
        self.roads = list(roads)
        self.bridges = list(bridges)
        self.villages = list(villages)
        self.spawn_point = spawn_point


def build_terrain(seed: int, width: int, height: int, settle: bool = False):
    """
    Build the geography stage of a world, optionally settled.

    @param seed: World seed
    @param width: World width in pixels
    @param height: World height in pixels
    @param settle: When True, villages are sited and roads routed over the finished
        geography, which is the whole of what a world has beyond its ground
    @returns ``(terrain_map, sketch, milliseconds)``
    """
    import forest as forest_module

    rng = random.Random(seed)
    terrain_map = terrain.TerrainMap(width, height)
    started = time.perf_counter()
    features = forest_module.build_geography(rng, terrain_map)
    sketch = Sketch(rivers=features["rivers"], lakes=features["lakes"])
    if settle:
        villages, tracks, bridges = forest_module.build_settlements(
            rng, terrain_map)
        sketch.villages = villages
        sketch.roads = tracks
        sketch.bridges = bridges
        if villages:
            sketch.spawn_point = villages[0].spawn_point
    return terrain_map, sketch, (time.perf_counter() - started) * 1000.0


def parse_args(argv=None):
    """
    Parse the command line.

    @param argv: Argument list, defaulting to ``sys.argv[1:]``
    @returns Parsed :class:`argparse.Namespace`
    """
    parser = argparse.ArgumentParser(
        description="Render an overview of a generated world.")
    parser.add_argument("--seed", type=int, default=20261110)
    parser.add_argument("--width", type=int, default=config.FOREST_WIDTH)
    parser.add_argument("--height", type=int, default=config.FOREST_HEIGHT)
    parser.add_argument("--scale", type=int, default=3,
                        help="pixels per terrain cell in the picture")
    parser.add_argument("--stage", choices=("terrain", "world"),
                        default="terrain")
    parser.add_argument("--out", default=None,
                        help="PNG path, default logs/_world_<seed>.png")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    """
    Render one world and report what it is made of.

    @param argv: Argument list, defaulting to ``sys.argv[1:]``
    @returns Process exit code
    """
    options = parse_args(argv)
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
    import pygame

    pygame.init()
    pygame.display.set_mode((320, 240))
    terrain_map, forest, elapsed = build_terrain(
        options.seed, options.width, options.height,
        settle=options.stage == "world")
    surface = render_map(terrain_map, options.scale)
    draw_overlay(surface, terrain_map, forest, options.scale)
    destination = options.out or os.path.join(
        _ROOT, "logs", "_world_%s_%d.png" % (options.stage, options.seed))
    pygame.image.save(surface, destination)
    tally = {}
    for value in range(len(terrain.TERRAIN_NAMES)):
        count = terrain_map.count(value)
        if count:
            tally[terrain.terrain_name(value)] = count
    print("seed %d  %dx%d  cell %d  build %.0f ms"
          % (options.seed, terrain_map.width, terrain_map.height,
             terrain_map.cell, elapsed))
    print("terrain  : %s" % ", ".join("%s %d" % pair
                                      for pair in sorted(tally.items())))
    print("features : %d rivers, %d lakes, %d roads, %d bridges, %d villages"
          % (len(getattr(forest, "rivers", [])),
             len(getattr(forest, "lakes", [])),
             len(getattr(forest, "roads", [])),
             len(getattr(forest, "bridges", [])),
             len(getattr(forest, "villages", []))))
    if forest is not None and getattr(forest, "rivers", None):
        print("rivers   : %s" % ", ".join(
            "%d cells" % river["length"] for river in forest.rivers))
    print("written  : %s" % destination)
    pygame.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
