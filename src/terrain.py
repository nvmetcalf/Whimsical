"""
WHIMSICAL FOREST - Terrain Mask, Ground Painting and Map Size Limits

The world used to be "everything is grass, plus a handful of objects sitting on
top of it".  An island with a coastline, cliffs, mountains, rivers that run any
way, ponds and villages needs the opposite: the *ground itself* has to say what
kind of place every square of it is, and everything else - trees, crags, houses,
the hero's own feet - has to agree with it.

This module owns three things:

* :class:`TerrainMap` - a coarse grid of terrain ids plus an elevation layer,
  with the raster operations (discs, thick strokes, smoothing, nearest-search)
  the world generator needs to carve an island out of an empty sea.
* :class:`GroundPainter` - bakes that grid into cached pixel chunks so a world
  of any size draws at a constant cost, and adds the animated touches (sea foam,
  river sparkle) a baked surface cannot carry.
* The map size limits - :func:`available_memory_bytes`,
  :func:`world_footprint_bytes` and :func:`clamp_map_size`, which turn "as big
  as I want" into a number this machine can actually afford.

Terrain ids are single bytes so the mask stays cheap: even a 12000x12000 world
is only a couple of megabytes of grid.
"""
import collections
import ctypes
import heapq
import math
import os
import random

import pygame

import config
import logging_config

_logger = logging_config.get_logger("terrain")

# ---------------------------------------------------------------------------
# Terrain ids (kept as small ints: the mask is a bytearray)
# ---------------------------------------------------------------------------
#: Open sea.  Impassable.
OCEAN = 0
#: Shallow water just offshore, drawn paler.  Impassable.
SHOAL = 1
#: Dry sand - the beach that rings the island.  Walkable.
SAND = 2
#: Sea cliff.  Impassable on foot, which is what makes a cliff a cliff.
CLIFF = 3
#: Ordinary forest floor.  Walkable.
GRASS = 4
#: Flower-rich open ground, kept clearer of trees.  Walkable.
MEADOW = 5
#: Heath and scrub on steeper ground.  Walkable.
SCRUB = 6
#: Waterlogged fen at the edge of standing water.  Walkable but soft.
FEN = 7
#: Mountain scree and high pasture.  Walkable; the crags on it are not.
ROCK = 8
#: Fresh water - river channels, ponds and lakes.  Impassable.
WATER = 9
#: Metalled road, painted into the ground so it can run any way.  Walkable.
ROAD = 10
#: Trampled village ground.  Walkable.
PLAZA = 11

#: Human readable name of every terrain id, indexed by id.
TERRAIN_NAMES = (
    "ocean", "shoal", "sand", "cliff", "grass", "meadow", "scrub", "fen",
    "rock", "water", "road", "plaza")

#: Terrain the hero's feet can rest on.
OPEN_TERRAIN = frozenset((SAND, GRASS, MEADOW, SCRUB, FEN, ROCK, ROAD, PLAZA))
#: Terrain that stops the hero dead, before objects are considered.
BLOCKING_TERRAIN = frozenset((OCEAN, SHOAL, CLIFF, WATER))
#: Terrain a village may be built on.
BUILDABLE_TERRAIN = frozenset((SAND, GRASS, MEADOW, SCRUB, ROCK))


def _in_boxes(boxes, col: int, row: int) -> bool:
    """
    Report whether one cell falls inside any box of cell-coordinate bounds.

    @param boxes: Iterable of ``(left, top, right, bottom)`` inclusive cell boxes
    @param col: Column to test
    @param row: Row to test
    @returns True when the cell lies within at least one box
    """
    for left, top, right, bottom in boxes:
        if left <= col <= right and top <= row <= bottom:
            return True
    return False


#: Base colour of every terrain id, indexed by id.
TERRAIN_COLORS = (
    config.COLORS['ocean_deep'],      # OCEAN
    config.COLORS['ocean_shallow'],   # SHOAL
    config.COLORS['sand_mid'],        # SAND
    config.COLORS['cliff_face'],      # CLIFF
    config.COLORS['terrain_grass'],   # GRASS
    config.COLORS['meadow_green'],    # MEADOW
    config.COLORS['scrub_green'],     # SCRUB
    config.COLORS['reed_green'],      # FEN
    config.COLORS['rock_face'],       # ROCK
    config.COLORS['water_mid'],       # WATER
    config.COLORS['road_dirt'],       # ROAD
    config.COLORS['plaza_dirt'],      # PLAZA
)

#: How far each terrain's colour may wander per cell, as a brightness factor.
TERRAIN_VARIATION = (
    0.04, 0.05, 0.06, 0.07, 0.07, 0.08, 0.08, 0.06, 0.09, 0.05, 0.05, 0.05)


def terrain_name(value: int) -> str:
    """
    Readable name of one terrain id.

    @param value: Terrain id
    @returns Name from :data:`TERRAIN_NAMES`, or ``"unknown"`` past the end
    """
    index = int(value)
    if 0 <= index < len(TERRAIN_NAMES):
        return TERRAIN_NAMES[index]
    return "unknown"


def _quantile(values, fraction: float) -> float:
    """
    The value below which *fraction* of *values* falls.

    Quantiles rather than fixed thresholds, because a noise field's range drifts
    with the seed: "the steepest third of the shoreline" has to mean the same
    thing on every island, and a hard cut-off would give some worlds no cliffs at
    all and others nothing but.

    @param values: Iterable of numbers
    @param fraction: Share of the sample that should fall below the result
    @returns The sampled value, or 0.0 for an empty sample
    """
    ordered = sorted(values)
    if not ordered:
        return 0.0
    index = int(round(max(0.0, min(1.0, float(fraction)))
                      * (len(ordered) - 1)))
    return ordered[index]


def format_bytes(count: int) -> str:
    """
    Human readable byte count, for the options menu.

    @param count: Number of bytes
    @returns String such as ``"7.4 GB"`` or ``"512 MB"``
    """
    value = float(max(0, int(count)))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024.0 or unit == "TB":
            if unit == "B":
                return "%d B" % int(value)
            return "%.1f %s" % (value, unit)
        value /= 1024.0
    return "%.1f TB" % value


# ---------------------------------------------------------------------------
# Map size: how big may a world get on this machine?
# ---------------------------------------------------------------------------
#: Bytes per pixel held by a painted ground chunk (RGBA).
BYTES_PER_GROUND_PIXEL = 4
#: Rough per-object bookkeeping on top of the sprite surface, in bytes.
OBJECT_OVERHEAD_BYTES = 320


class _MemoryStatusEx(ctypes.Structure):
    """Mirror of the Win32 ``MEMORYSTATUSEX`` structure (order matters)."""

    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def _windows_free_memory():
    """
    Free physical memory reported by the Windows API.

    @returns Byte count, or None when the call is unavailable or fails
    """
    try:
        status = _MemoryStatusEx()
        status.dwLength = ctypes.sizeof(_MemoryStatusEx)
        kernel32 = ctypes.windll.kernel32
        if not kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return None
        return int(status.ullAvailPhys)
    except (AttributeError, OSError, ValueError):
        return None


def _posix_free_memory():
    """
    Free physical memory reported by ``sysconf`` on POSIX systems.

    @returns Byte count, or None when the call is unavailable or fails
    """
    try:
        page = int(os.sysconf("SC_PAGE_SIZE"))
        pages = int(os.sysconf("SC_AVPHYS_PAGES"))
    except (AttributeError, KeyError, OSError, ValueError):
        return None
    if page <= 0 or pages <= 0:
        return None
    return page * pages


def available_memory_bytes() -> int:
    """
    Physical memory this machine could hand the game right now.

    Asking for *free* rather than *total* memory matters: this is what the
    options menu offers as "as big as you want", and a world sized against total
    memory would start swapping the moment anything else decided to wake up.

    @returns Bytes available, floored at the configured fallback
    """
    free = _windows_free_memory() if os.name == "nt" else None
    if free is None:
        free = _posix_free_memory()
    if not free or free <= 0:
        free = int(config.MAP_MEMORY_FALLBACK_BYTES)
    return int(free)


def memory_budget_bytes() -> int:
    """
    The slice of free memory one world is allowed to occupy.

    @returns :data:`config.MAP_MEMORY_FRACTION` of the free physical memory
    """
    return int(available_memory_bytes() * config.MAP_MEMORY_FRACTION)


def ground_resident_bytes() -> int:
    """
    Bytes the ground chunk cache holds regardless of how big the world is.

    The cache is deliberately bounded, so this is a flat cost rather than a term
    that grows with the map - which is exactly why a large world stays affordable.

    @returns Bytes held by :data:`config.GROUND_CHUNK_CACHE` painted chunks
    """
    chunk_side = max(1, int(config.GROUND_CHUNK))
    return chunk_side * chunk_side * BYTES_PER_GROUND_PIXEL * max(
        1, int(config.GROUND_CHUNK_CACHE))


def per_pixel_cost() -> float:
    """
    Bytes one extra square pixel of world drags in, everything included.

    Shared by :func:`world_footprint_bytes` and :func:`memory_limited_area` so
    the number the options menu offers and the number the estimator reports can
    never quietly disagree with each other.

    @returns Bytes per square pixel of world area
    """
    cell = max(1, int(config.TERRAIN_CELL))
    tree_w, tree_h = config.TREE_SIZE
    boulder_w, boulder_h = config.BOULDER_SIZE
    per_tree = (tree_w * tree_h * BYTES_PER_GROUND_PIXEL
                + OBJECT_OVERHEAD_BYTES)
    per_stone = (boulder_w * boulder_h * BYTES_PER_GROUND_PIXEL
                 + OBJECT_OVERHEAD_BYTES)
    grids = 3.0 / float(cell * cell)
    trees = per_tree / float(max(1, int(config.TREE_DENSITY_AREA)))
    # One cluster anchor yields two to four boulders; three is the midpoint.
    stones = 3.0 * per_stone / float(max(1, int(config.CLUSTER_DENSITY_AREA)))
    return grids + trees + stones


def memory_limited_area() -> int:
    """
    Largest world area the memory budget can carry.

    :func:`world_footprint_bytes` is linear in area once the bounded chunk cache
    is treated as a constant, so the ceiling is solved for directly instead of
    searched for.

    @returns Area in square pixels, never negative
    """
    variable = per_pixel_cost()
    if variable <= 0.0:
        return 0
    return int(max(0.0, memory_budget_bytes() - ground_resident_bytes())
               / variable)


def map_size_ceiling() -> tuple:
    """
    Biggest map the options menu may offer, and what decided it.

    Two ceilings compete: the memory budget (half of what is free) and the
    structural per-axis ceiling, past which generation stops being a one-off
    cost and starts being a wait.  The tighter of the two wins.

    @returns ``(max_width, max_height, reason)`` snapped to the stepper grid
    """
    cell = max(1, int(config.MAP_SIZE_STEP))
    axis = max(cell, int(config.MAP_AXIS_CEILING))
    area = memory_limited_area()
    # Keep the default map's proportions so a memory-capped world still reads as
    # a map rather than a square squeezed out of a wide one.
    ratio = float(config.DEFAULT_MAP_WIDTH) / float(config.DEFAULT_MAP_HEIGHT)
    height = int(math.sqrt(max(1.0, area / max(0.05, ratio))))
    width = int(height * ratio)
    memory_bound = width >= axis or height >= axis
    width = max(int(config.MIN_MAP_WIDTH),
                min(width, axis) // cell * cell)
    height = max(int(config.MIN_MAP_HEIGHT),
                 min(height, axis) // cell * cell)
    reason = ("the %d px structural ceiling" % axis
              if memory_bound else "%d%% of %s free memory"
              % (int(config.MAP_MEMORY_FRACTION * 100),
                 format_bytes(available_memory_bytes())))
    return (width, height, reason)


def grow_map_size(width, height, percent: float = None) -> tuple:
    """
    Return the size of the next island, grown out of the one just finished.

    Island hopping grows each axis by :data:`config.ISLAND_GROWTH_PERCENT`, so
    the area - the thing that actually decides how much forest there is to walk
    through - grows by a little over that.  The result is kept inside the same
    bounds the options menu offers and rounded onto the terrain cell grid, which
    is what the mask is measured in; unlike :func:`clamp_map_size` it is *not*
    snapped to :data:`config.MAP_SIZE_STEP`, because that grid is the width of a
    stepper button press, and five percent of a world is far finer than that.

    An island already at the ceiling comes back unchanged, which is how the
    caller learns the archipelago has stopped growing.

    @param width: World width of the island just finished, in pixels
    @param height: World height of the island just finished, in pixels
    @param percent: Growth per axis, defaulting to
        :data:`config.ISLAND_GROWTH_PERCENT`
    @returns ``(width, height)`` of the next island, whole terrain cells
    """
    growth = float(config.ISLAND_GROWTH_PERCENT if percent is None else percent)
    cell = max(1, int(config.TERRAIN_CELL))
    max_width, max_height, _reason = map_size_ceiling()
    bounds = ((width, int(config.MIN_MAP_WIDTH), max_width),
              (height, int(config.MIN_MAP_HEIGHT), max_height))
    result = []
    for wanted, minimum, maximum in bounds:
        try:
            value = int(round(float(wanted) * (1.0 + growth / 100.0)))
        except (TypeError, ValueError):
            value = int(wanted if wanted else minimum)
        value = max(minimum, min(maximum, int(round(value))))
        snapped = int(round(value / float(cell))) * cell
        result.append(max(minimum, min(maximum, snapped)))
    return (result[0], result[1])


#: Ceiling on the number of mask cells one world may hold.  Generation cost is
#: dominated by per-cell Python loops, so past this the cell grows instead of
#: the grid: a 12000x12000 world then maps at 32 px per cell rather than 16,
#: which is still finer than the hero's own 40 px body.
MAX_MASK_CELLS = 420000


def choose_cell(width: int, height: int, base: int = None) -> int:
    """
    Pick a mask cell size that keeps generation time bounded at any map size.

    @param width: World width in pixels
    @param height: World height in pixels
    @param base: Preferred cell size, default :data:`config.TERRAIN_CELL`
    @returns Cell edge in pixels, a whole multiple of the preferred size
    """
    preferred = max(4, int(base or config.TERRAIN_CELL))
    cells = max(1, int(width)) * max(1, int(height)) / float(
        preferred * preferred)
    if cells <= MAX_MASK_CELLS:
        return preferred
    scale = int(math.ceil(math.sqrt(cells / float(MAX_MASK_CELLS))))
    return preferred * max(1, scale)


class TerrainMap(object):
    """
    The ground of the world as a grid of terrain ids plus an elevation layer.

    Elevation drives everything: the sea floods the low ground to make the
    island, rivers are traced downhill, cliffs appear where the coast steps up
    sharply, and mountains are simply ground high enough to be rock.  Deriving
    the terrain ids from one continuous field is what lets a river run north,
    south or diagonally without a single special case - it follows the slope.

    @ivar width: World width in pixels
    @ivar height: World height in pixels
    @ivar cell: Edge length of one mask cell, in pixels
    @ivar cols: Number of mask columns
    @ivar rows: Number of mask rows
    @ivar grid: ``bytearray`` of terrain ids, row major
    @ivar elevation: ``bytearray`` of heights, 0 (deep sea) to 255 (summit)
    """

    #: Elevation at or above this is dry land; below it the sea floods.
    SEA_LEVEL = 96
    #: Elevation band above sea level that stays beach rather than grass.  This is
    #: what decides how wide the sand is, so it is measured in height rather than
    #: in cells: a steep coast gets a narrow beach and a gentle one a wide one, which
    #: is what the two actually look like from the water.
    BEACH_BAND = 7
    #: Elevation at which ground turns to mountain rock.
    ROCK_LEVEL = 190
    #: Elevation at which slopes become heath rather than forest.
    SCRUB_LEVEL = 152
    #: Gradient (elevation steps per cell) steep enough to be a cliff.  Set well
    #: above what the island's own relief produces, because this rule is only meant
    #: to catch a scarp severe enough to stop a road; everything else that deserves
    #: to look like rock is placed deliberately by :meth:`_mark_shoreline`.
    CLIFF_SLOPE = 45
    #: How many cells inland a sea cliff runs back from the water.  A cliff is a
    #: headland with a face and a top, not a one-cell line drawn round the map.
    CLIFF_DEPTH = 3
    #: Curvature of the height profile running inland from the coast.  Below one,
    #: because a beach is a shelf the sea meets at an angle: the ground has to climb
    #: away from the water quickly enough that sand stays a band round the edge
    #: rather than becoming most of the island.
    COAST_PROFILE = 0.78
    #: How fast the sea deepens offshore, relative to how fast the land climbs.
    #: Just under one leaves a shallow shelf to wade before the deep water starts,
    #: and keeps it to a band rather than flooding half the map in pale blue.
    SHELF_PROFILE = 0.92
    #: Elevation steps a river may cross uphill to get past a shallow sill.
    #: Zero would strand every river in the first hollow noise happens to dig.
    SILL_TOLERANCE = 6
    #: Share of the island's height that a source must stand at or above to be
    #: worth starting a river from.  A share rather than a fixed elevation because
    #: the height a given seed produces drifts with the map size, and a hard number
    #: would leave some islands with six rivers and others with none at all.
    SOURCE_HEIGHT_SHARE = 0.72
    #: Elevation a river is allowed to start from, used only when a share of the
    #: island's own relief cannot be measured.
    SOURCE_ELEVATION = 122
    #: Elevation steps a river channel is cut below the ground it runs through.
    #: Kept well under :data:`CLIFF_SLOPE` so digging a stream does not accidentally
    #: give every one of its banks a cliff.
    CHANNEL_DEPTH = 12
    #: Path cells a river drains before its channel widens by one cell either side.
    CATCHMENT_PER_WIDEN = 20
    #: Half-width, in mask cells, that a channel reaches at its widest.  This is
    #: a ceiling on how far a river may widen as it drains, not a floor on how
    #: narrow it may start: see :meth:`_channel_floor`, which sets the narrowest
    #: stretch from the width of the hero instead.
    MAX_CHANNEL_HALF = 3
    #: Elevation a lake floor is scooped down to, relative to sea level.  Above it,
    #: not below: fresh water sits *in* a bowl, and digging the bowl under the sea
    #: makes the terrain rules read the ground all round it as seabed, so every pond
    #: arrives ringed in shallow salt water instead of reeds.
    LAKE_DEPTH = 12
    #: Steepest slope a lake may sit on, in elevation steps per cell.
    LAKE_MAX_SLOPE = 9
    #: Share of a village's clearing allowed to be reed, shingle or open water.
    #: Ground flat and dry enough to build on is ground the reeds have already
    #: settled on, so a site that had to be perfect the whole way across would
    #: leave the island uninhabited.
    SITE_TOLERANCE = 0.14

    def __init__(self, width: int, height: int, cell: int = None):
        """
        Create an all-ocean world of *width* x *height* pixels.

        @param width: World width in pixels
        @param height: World height in pixels
        @param cell: Mask cell edge in pixels, default chosen for the size
        """
        self.width = max(1, int(width))
        self.height = max(1, int(height))
        self.cell = max(4, int(cell or choose_cell(self.width, self.height)))
        self.cols = -(-self.width // self.cell)
        self.rows = -(-self.height // self.cell)
        size = self.cols * self.rows
        self.grid = bytearray(size)
        self.elevation = bytearray(size)
        #: Sea level actually used by :meth:`derive_terrain`.
        self.sea_level = self.SEA_LEVEL
        #: Bumped by every mutation so derived caches can tell they are stale.
        self._revision = 0

    # -- indexing -----------------------------------------------------------
    def col_of(self, x) -> int:
        """
        Mask column containing a world x coordinate.

        @param x: World x in pixels
        @returns Column index, clamped into the grid
        """
        return max(0, min(self.cols - 1, int(x) // self.cell))

    def row_of(self, y) -> int:
        """
        Mask row containing a world y coordinate.

        @param y: World y in pixels
        @returns Row index, clamped into the grid
        """
        return max(0, min(self.rows - 1, int(y) // self.cell))

    def cell_index(self, col: int, row: int) -> int:
        """
        Flat index of a mask cell, or -1 when it falls outside the world.

        @param col: Column index
        @param row: Row index
        @returns Flat ``bytearray`` index, or -1
        """
        if col < 0 or row < 0 or col >= self.cols or row >= self.rows:
            return -1
        return row * self.cols + col

    def cell_value(self, col: int, row: int) -> int:
        """
        Terrain id of one mask cell; outside the world is open ocean.

        @param col: Column index
        @param row: Row index
        @returns Terrain id
        """
        index = self.cell_index(col, row)
        return OCEAN if index < 0 else self.grid[index]

    def set_cell(self, col: int, row: int, value: int) -> bool:
        """
        Write one mask cell.

        @param col: Column index
        @param row: Row index
        @param value: Terrain id to store
        @returns True when the cell was inside the world and written
        """
        index = self.cell_index(col, row)
        if index < 0:
            return False
        self.grid[index] = int(value) & 0xFF
        self._revision += 1
        return True

    def value_at(self, x, y) -> int:
        """
        Terrain id under a world coordinate.

        @param x: World x in pixels
        @param y: World y in pixels
        @returns Terrain id
        """
        return self.cell_value(self.col_of(x), self.row_of(y))

    def set_at(self, x, y, value: int) -> bool:
        """
        Paint the mask cell covering a world coordinate.

        @param x: World x in pixels
        @param y: World y in pixels
        @param value: Terrain id to store
        @returns True when written
        """
        return self.set_cell(self.col_of(x), self.row_of(y), value)

    def cell_elevation(self, col: int, row: int) -> int:
        """
        Ground height of one mask cell; outside the world is sea floor.

        @param col: Column index
        @param row: Row index
        @returns Elevation, 0 (deep sea) to 255 (summit)
        """
        index = self.cell_index(col, row)
        return 0 if index < 0 else self.elevation[index]

    def elevation_at(self, x, y) -> int:
        """
        Ground height under a world coordinate.

        @param x: World x in pixels
        @param y: World y in pixels
        @returns Elevation, 0 (deep sea) to 255 (summit)
        """
        return self.cell_elevation(self.col_of(x), self.row_of(y))

    # -- raster operations --------------------------------------------------
    def fill_disc(self, centre, radius: int, value: int, only=None) -> int:
        """
        Paint a filled circle of one terrain id.

        @param centre: ``(x, y)`` world centre of the disc
        @param radius: Radius in world pixels
        @param value: Terrain id to paint
        @param only: Optional container of ids this may overwrite; None paints
            over anything
        @returns Number of cells painted
        """
        cell = self.cell
        centre_col = self.col_of(centre[0])
        centre_row = self.row_of(centre[1])
        reach = max(0, int(radius))
        reach_cells = reach // cell + 1
        reach_sq = float(reach * reach)
        painted = 0
        for row in range(centre_row - reach_cells, centre_row + reach_cells + 1):
            delta_y = (row - centre_row) * cell
            for col in range(centre_col - reach_cells,
                             centre_col + reach_cells + 1):
                index = self.cell_index(col, row)
                if index < 0:
                    continue
                if only is not None and self.grid[index] not in only:
                    continue
                delta_x = (col - centre_col) * cell
                if delta_x * delta_x + delta_y * delta_y > reach_sq:
                    continue
                self.grid[index] = int(value) & 0xFF
                painted += 1
        if painted:
            self._revision += 1
        return painted

    def stroke(self, points, width: int, value: int, only=None) -> int:
        """
        Paint a thick band through a list of world points.

        Samples are taken half a cell apart so a long, shallow segment still
        leaves a continuous band rather than a dotted one.

        @param points: Sequence of ``(x, y)`` world coordinates
        @param width: Band width in world pixels
        @param value: Terrain id to paint
        @param only: Optional container of ids this may overwrite; None paints
            over anything
        @returns Number of cells painted
        """
        path = [(float(px), float(py)) for px, py in (points or [])]
        if not path:
            return 0
        if len(path) == 1:
            return self.fill_disc(path[0], max(1, width // 2), value, only)
        painted = 0
        step = max(1.0, self.cell * 0.5)
        radius = max(1, int(width) // 2)
        for (start_x, start_y), (end_x, end_y) in zip(path, path[1:]):
            delta_x = end_x - start_x
            delta_y = end_y - start_y
            slices = max(1, int(math.hypot(delta_x, delta_y) / step))
            for slice_index in range(slices + 1):
                ratio = slice_index / float(slices)
                painted += self.fill_disc(
                    (start_x + delta_x * ratio, start_y + delta_y * ratio),
                    radius, value, only)
        return painted

    def smooth(self, passes: int = 1) -> None:
        """
        Remove single-cell spikes from the terrain ids.

        A majority filter, not a blur: blurring a terrain id averages grass into
        ocean and produces nonsense, whereas taking the mode keeps coastlines
        where they were drawn and only removes the speckle rasterising leaves.

        @param passes: Number of majority-filter passes to run
        """
        cols, rows = self.cols, self.rows
        source = self.grid
        for _ in range(max(0, int(passes))):
            result = bytearray(source)
            for row in range(1, rows - 1):
                base = row * cols
                for col in range(1, cols - 1):
                    index = base + col
                    tally = {}
                    for offset in (-cols - 1, -cols, -cols + 1, -1, 0, 1,
                                   cols - 1, cols, cols + 1):
                        value = source[index + offset]
                        tally[value] = tally.get(value, 0) + 1
                    centre = source[index]
                    result[index] = max(
                        tally, key=lambda value: (tally[value],
                                                  value == centre))
            self.grid = result
            source = self.grid
            self._revision += 1

    # -- queries ------------------------------------------------------------
    def count(self, value: int) -> int:
        """
        Number of mask cells holding one terrain id.

        @param value: Terrain id to count
        @returns Cell count
        """
        return self.grid.count(int(value) & 0xFF)


    def open_cells(self, value=None):
        """
        Iterate the world centres of every walkable cell.

        @param value: Optional terrain id to restrict the scan to
        @returns Generator of ``(x, y, col, row)`` tuples
        """
        cell = self.cell
        wanted = None if value is None else (int(value) & 0xFF)
        for row in range(self.rows):
            base = row * self.cols
            for col in range(self.cols):
                stored = self.grid[base + col]
                if wanted is None:
                    if stored not in OPEN_TERRAIN:
                        continue
                elif stored != wanted:
                    continue
                yield (col * cell + cell // 2, row * cell + cell // 2, col,
                       row)

    def cells_above(self, minimum: int = 0, maximum: int = 255) -> list:
        """
        World centres of every cell inside an elevation band.

        Selection has to be by elevation rather than by terrain id, because the
        rivers and the uplands are traced into the height field before any
        terrain id exists to ask about.

        @param minimum: Lowest elevation to accept, inclusive
        @param maximum: Highest elevation to accept, inclusive
        @returns List of ``(x, y, col, row)`` tuples in row-major order
        """
        cell = self.cell
        floor = max(0, int(minimum))
        ceiling = min(255, int(maximum))
        found = []
        for row in range(self.rows):
            base = row * self.cols
            for col in range(self.cols):
                height = self.elevation[base + col]
                if floor <= height <= ceiling:
                    found.append((col * cell + cell // 2,
                                  row * cell + cell // 2, col, row))
        return found

    def slope_at(self, col: int, row: int) -> int:
        """
        Steepest ground gradient touching one cell, in elevation steps per cell.

        @param col: Column index
        @param row: Row index
        @returns Largest absolute height difference to any of the eight
            neighbours, which is what separates a hillside from a cliff
        """
        centre = self.cell_elevation(col, row)
        steepest = 0
        for delta_row in (-1, 0, 1):
            for delta_col in (-1, 0, 1):
                if not delta_col and not delta_row:
                    continue
                index = self.cell_index(col + delta_col, row + delta_row)
                if index < 0:
                    continue   # off the map is not a cliff, it is simply unknown
                steepest = max(steepest, abs(self.elevation[index] - centre))
        return steepest

    # -- physical geography -------------------------------------------------
    def noise(self, rng, cells: int = 5, octaves: int = 3) -> list:
        """
        Fractal value noise over the whole grid, in the 0.0 - 1.0 range.

        Value noise rather than a gradient field because all the generator needs
        is a smooth, seeded, directionless wobble - and this version interpolates
        a random lattice with a smoothstep, so it has no grid-aligned creases to
        give the coastline a preference for horizontal and vertical.

        @param rng: :class:`random.Random` the world is being built from
        @param cells: Lattice cells across the shortest axis of the first octave
        @param octaves: Number of detail layers to sum
        @returns Flat list, row major, one float per cell
        """
        total = [0.0] * (self.cols * self.rows)
        weight = 0.0
        amplitude = 1.0
        span = max(1, min(self.cols, self.rows))
        for octave in range(max(1, int(octaves))):
            # Each octave halves the wavelength, measured in grid cells.
            step = max(1.0, span / float(max(1, int(cells)) * (2 ** octave)))
            grid_x = max(1, int(round(self.cols / step)))
            grid_y = max(1, int(round(self.rows / step)))
            total = [existing + sample * amplitude for existing, sample
                     in zip(total, self._octave(rng, grid_x, grid_y))]
            weight += amplitude
            amplitude *= 0.5
        if weight <= 0.0:
            return total
        return [value / weight for value in total]

    def _octave(self, rng, grid_x: int, grid_y: int) -> list:
        """
        One bilinearly interpolated octave of value noise.

        @param rng: :class:`random.Random` feeding the lattice
        @param grid_x: Lattice cells across the grid's width
        @param grid_y: Lattice cells across the grid's height
        @returns Flat list, row major, one float per cell
        """
        lattice = [[rng.random() for _ in range(grid_x + 1)]
                   for _ in range(grid_y + 1)]
        out = [0.0] * (self.cols * self.rows)
        scale_x = grid_x / float(self.cols)
        scale_y = grid_y / float(self.rows)
        for row in range(self.rows):
            float_y = (row + 0.5) * scale_y
            y_zero = min(grid_y - 1, int(float_y))
            t_y = float_y - y_zero
            t_y = t_y * t_y * (3.0 - 2.0 * t_y)
            upper = lattice[y_zero]
            lower = lattice[y_zero + 1]
            base = row * self.cols
            for col in range(self.cols):
                float_x = (col + 0.5) * scale_x
                x_zero = min(grid_x - 1, int(float_x))
                t_x = float_x - x_zero
                t_x = t_x * t_x * (3.0 - 2.0 * t_x)
                top = upper[x_zero] + (upper[x_zero + 1] - upper[x_zero]) * t_x
                bottom = (lower[x_zero]
                          + (lower[x_zero + 1] - lower[x_zero]) * t_x)
                out[base + col] = top + (bottom - top) * t_y
        return out

    def flood_island(self, rng, sea_level: int = None, peak: int = 142,
                     wobble: float = 0.27, roundness: float = 3.6,
                     inset: float = 0.10, bays: float = 0.7) -> list:
        """
        Raise an island out of open sea and store it as an elevation field.

        The shape is a superellipse rather than a circle: a circle wastes the
        corners of a wide map as permanent sea while a rectangle looks
        manufactured.  The coastline is then bent twice over - once by a
        low-frequency field that gives the island its lobes, once by a much finer
        one that cuts the bays, headlands and spits a real shore is made of.  And
        the height profile is a power curve rather than a ramp: an exponent below
        one makes the ground climb away from the water at an angle, instead of
        shelving up so gently that sand ends up covering most of the island.

        The same curve is mirrored offshore, which is what puts a pale shelf of
        shallow water round the coast before the deep blue begins, rather than a
        hard line between beach and abyss.

        @param rng: :class:`random.Random` the world is being built from
        @param sea_level: Elevation at or above which ground is dry
        @param peak: Elevation of the island's interior before mountains are
            added.  Kept below :data:`SCRUB_LEVEL` on purpose: the interior of an
            island is forest, not alpine scree, and it is :meth:`add_mountains`
            that is supposed to make ground high enough to be rock.
        @param wobble: How far the coastline may wander from the ideal shape, as
            a fraction of the distance from centre to coast
        @param roundness: Superellipse exponent; higher fills the corners more
        @param inset: Fraction of the half width left as open sea all the way
            round, so the island is never cut off by the world edge
        @param bays: Strength of the fine coastline bend, relative to *wobble*
        @returns The low-frequency coastline field, reused later to place cliffs
        """
        sea = int(self.SEA_LEVEL if sea_level is None else sea_level)
        self.sea_level = sea
        lobes = self.noise(rng, cells=3, octaves=4)
        inlets = self.noise(rng, cells=9, octaves=4)
        detail = self.noise(rng, cells=8, octaves=3)
        power = max(2.0, float(roundness))
        rise = max(1.0, float(peak) - sea)
        profile = max(0.35, min(2.0, float(self.COAST_PROFILE)))
        divisor = max(0.2, 1.0 - 2.0 * max(0.0, min(0.4, float(inset))))
        span_x = max(1.0, float(self.cols - 1))
        span_y = max(1.0, float(self.rows - 1))
        for row in range(self.rows):
            base = row * self.cols
            normal_y = (((row + 0.5) / span_y) * 2.0 - 1.0) / divisor
            power_y = abs(normal_y) ** power
            for col in range(self.cols):
                normal_x = (((col + 0.5) / span_x) * 2.0 - 1.0) / divisor
                index = base + col
                radial = (abs(normal_x) ** power + power_y) ** (1.0 / power)
                radial += (lobes[index] - 0.5) * 2.0 * float(wobble)
                radial += (inlets[index] - 0.5) * 2.0 * float(wobble * bays)
                # A bay that bites all the way through would leave an island with a
                # hole in it, which is not an island.
                offset = max(-8.0, min(0.88, 1.0 - radial))
                slope = math.copysign(abs(offset) ** profile, offset)
                if offset < 0.0:
                    slope *= self.SHELF_PROFILE
                # The roughness has to stay small next to the slope it sits on.
                # Nudge the ground by more than the ground falls over one wavelength
                # of the nudge and the field stops being a hillside with texture and
                # becomes a thousand closed hollows, which depression filling then
                # has to terrace over - and a terrace is a cliff.
                height = sea + rise * slope + (detail[index] - 0.5) * 5.0
                self.elevation[index] = max(0, min(255, int(round(height))))
        self._revision += 1
        return lobes

    def smooth_elevation(self, passes: int = 1) -> None:
        """
        Relax the height field so that water has somewhere to run.

        Raw noise is full of one-cell hollows, and a river that falls into one of
        those stops dead, which is how a generator ends up with six short streams
        and nothing reaching the sea at all.  A weighted cross filter takes the
        hollows out without moving the shape, because the cell itself counts four
        times: a hill keeps its height and only its spikes go.

        @param passes: Number of relaxation passes to run
        """
        cols, rows = self.cols, self.rows
        for _ in range(max(0, int(passes))):
            source = self.elevation
            result = bytearray(source)
            for row in range(1, rows - 1):
                base = row * cols
                for col in range(1, cols - 1):
                    index = base + col
                    total = (source[index] * 4
                             + source[index - cols] + source[index + cols]
                             + source[index - 1] + source[index + 1])
                    result[index] = (total + 4) // 8
            self.elevation = result
            self._revision += 1

    def fill_depressions(self, epsilon: int = 1) -> int:
        """
        Raise the ground until every cell on the island can drain to the sea.

        This is the step that decides whether the drainage looks like hydrology or
        like a plate with scratches on it.  Tracing rivers over raw noise gives a
        walk that falls into the first hollow the noise digs and stops there, and
        nothing done to the walk can fix that, because the ground genuinely has no
        way out.  Filling the hollows first - raising each cell just above the
        lowest ground water could spill over on its way to the sea - means every
        single cell is left with a neighbour strictly lower than itself, so a river
        started anywhere is guaranteed to arrive at the coast, and the valleys it
        carves are the ones the surrounding ground already drains into.

        The fill runs outward from the sea in order of increasing height, which is
        what makes it cheap: each cell is visited exactly once, and the queue does
        the work of finding the lowest spill point.

        @param epsilon: Height difference kept between a cell and the ground it
            drains to, in elevation steps.  One is enough to break a tie; more would
            flatten the island against its own coastline.
        @returns Number of cells that had to be raised
        """
        cols, rows = self.cols, self.rows
        size = cols * rows
        sea = int(self.sea_level)
        step = max(1, int(epsilon))
        frontier = []
        settled = bytearray(size)
        for index in range(size):
            if self.elevation[index] < sea:
                settled[index] = 1
                heapq.heappush(frontier, (int(self.elevation[index]), index))
        # The world edge is treated as a place water can leave through as well, so
        # that a map whose coast does not quite close cannot dam an inland sea.
        for col in range(cols):
            for index in (col, (rows - 1) * cols + col):
                if not settled[index]:
                    settled[index] = 1
                    heapq.heappush(frontier, (int(self.elevation[index]), index))
        for row in range(1, rows - 1):
            for index in (row * cols, row * cols + cols - 1):
                if not settled[index]:
                    settled[index] = 1
                    heapq.heappush(frontier, (int(self.elevation[index]), index))
        raised = 0
        while frontier:
            height, index = heapq.heappop(frontier)
            col = index % cols
            row = index // cols
            for row_step in (-1, 0, 1):
                for col_step in (-1, 0, 1):
                    if not col_step and not row_step:
                        continue
                    target = self.cell_index(col + col_step, row + row_step)
                    if target < 0 or settled[target]:
                        continue
                    settled[target] = 1
                    own = int(self.elevation[target])
                    floor = min(255, height + step)
                    if own < floor:
                        self.elevation[target] = floor
                        raised += 1
                        heapq.heappush(frontier, (floor, target))
                    else:
                        heapq.heappush(frontier, (own, target))
        if raised:
            self._revision += 1
        return raised

    def add_mountains(self, rng, count: int = 3, minimum: int = 64,
                      maximum: int = 116, spacing: float = 0.16) -> list:
        """
        Push a few ridges up out of the island's interior.

        Each upland is a cone cut to nothing at its own radius, not a gaussian.  A
        gaussian never quite reaches zero, so two standing side by side merge into
        one wide dome with a top flat enough to be called a plateau - which is
        exactly how bad procedural mountains give themselves away.  A cone keeps the
        summit a point, leaves the plain beyond its radius untouched, and makes the
        steep ground narrow enough that cliffs appear in bands on its flanks instead
        of papering over the whole upland.

        The cones are then squashed on one axis and turned through a random angle,
        so what comes out reads as a ridge running some way rather than as the same
        round hill again.

        @param rng: :class:`random.Random` the world is being built from
        @param count: Number of uplands to raise
        @param minimum: Smallest additional height, in elevation steps
        @param maximum: Largest additional height, in elevation steps
        @param spacing: Minimum distance between two summits, as a fraction of the
            world's shorter axis
        @returns List of ``(x, y, radius, height)`` in world pixels for each upland
            actually raised, which the generator uses to scatter crags
        """
        placed = []
        cell = self.cell
        span = max(float(cell), min(self.width, self.height))
        gap = span * max(0.0, float(spacing))
        wanted = max(0, int(count))
        attempts = 0
        while len(placed) < wanted and attempts < wanted * 8 + 8:
            attempts += 1
            centre_x = self.width * rng.uniform(0.16, 0.84)
            centre_y = self.height * rng.uniform(0.16, 0.84)
            # Only raise ground where there is already enough ground to raise: a
            # peak dropped on the sea shelf would push a spurious peninsula out into
            # the water.  This has to be an elevation test rather than a terrain one,
            # because uplands are raised before any terrain id is derived.
            if self.elevation_at(centre_x, centre_y) < self.sea_level + 20:
                continue
            if any(math.hypot(centre_x - peak[0], centre_y - peak[1]) < gap
                   for peak in placed):
                continue
            radius = span * rng.uniform(0.10, 0.20)
            squash = rng.uniform(0.34, 0.72)
            turn = rng.uniform(0.0, math.pi)
            cosine = math.cos(turn)
            sine = math.sin(turn)
            inverse_major = 1.0 / max(1.0, radius)
            inverse_minor = 1.0 / max(1.0, radius * squash)
            height = rng.uniform(minimum, maximum)
            reach = int(radius) + cell
            first_col = self.col_of(centre_x - reach)
            last_col = self.col_of(centre_x + reach)
            first_row = self.row_of(centre_y - reach)
            last_row = self.row_of(centre_y + reach)
            for row in range(first_row, last_row + 1):
                base = row * self.cols
                delta_y = row * cell + cell // 2 - centre_y
                along_y = delta_y * sine
                across_y = delta_y * cosine
                for col in range(first_col, last_col + 1):
                    delta_x = col * cell + cell // 2 - centre_x
                    # Rotate the offset into the ridge's own frame: the major axis
                    # is the one it runs along, the minor one is the squashed side.
                    along = (delta_x * cosine + along_y) * inverse_major
                    across = (-delta_x * sine + across_y) * inverse_minor
                    squared = along * along + across * across
                    if squared >= 1.0:
                        continue
                    # The square of the falloff keeps the top pointy and the foot
                    # gentle, which is the part a road can still be climbed.
                    remaining = 1.0 - squared
                    bump = height * remaining * remaining
                    index = base + col
                    self.elevation[index] = max(
                        0, min(255, self.elevation[index] + int(round(bump))))
            placed.append((int(centre_x), int(centre_y), int(radius),
                           int(round(height))))
        self._revision += 1
        return placed

    def carve_rivers(self, rng, count: int = 3, spacing: int = 0,
                     source: int = None) -> list:
        """
        Trace drainage lines from the high ground down to the sea.

        Rivers are walked downhill one cell at a time rather than drawn as curves,
        which is what lets a river run north, south or diagonally without the
        generator knowing or caring which way: gravity picks the direction, and the
        walk follows the valley the surrounding ground already implies.  Each step
        prefers the lowest neighbour but is nudged by a little noise and by a
        penalty for changing direction, so the channel meanders the way water
        actually does instead of falling straight down the fall line.

        A river that meets one already cut is drawn to it, so the network grows as
        tributaries rather than as a set of parallel flumes.  A walk that ends in a
        hollow it cannot drain leaves a spring-fed pool where it stops, which is not
        a fault: on an island with no groundwater to speak of, that is where ponds
        come from.

        @param rng: :class:`random.Random` the world is being built from
        @param count: Maximum number of rivers to start
        @param spacing: Minimum distance in world pixels between two sources; 0
            picks a fraction of the world's shorter axis
        @param source: Elevation a source must sit at or above
        @returns List of dicts with ``points``, ``widths``, ``length``, ``source``
            and ``mouth`` for each river actually cut
        """
        wanted = max(0, int(count))
        if not wanted:
            return []
        gap = int(spacing) or int(min(self.width, self.height) * 0.22)
        floor = int(source) if source is not None else self.source_floor()
        floor = max(int(self.sea_level) + 1, floor)
        candidates = self.cells_above(floor)
        rng.shuffle(candidates)
        rivers = []
        for start_x, start_y, col, row in candidates:
            if len(rivers) >= wanted:
                break
            if any(math.hypot(start_x - river["source"][0],
                              start_y - river["source"][1]) < gap
                   for river in rivers):
                continue
            river = self._carve_stream(rng, col, row)
            if river is not None:
                rivers.append(river)
        # Every course is cut before any of them is measured, because a river is
        # dealt a breadth and the ground it leaves behind is not obliged to match
        # it until somebody asks.  Asking here, once, is cheaper than the map-wide
        # sounding that has been finding the shortfall afterwards.
        self.guarantee_channel_width(rivers)
        return rivers

    def source_floor(self) -> int:
        """
        The elevation a river may be started from, measured off this island.

        Taking a share of the island's own relief rather than a fixed height is
        what makes the drainage scale with the world: a big island with a lot of
        high ground gets its rivers spread right out into the interior instead of
        all six of them crowding round the one cell that happens to clear a hard
        threshold.

        @returns Elevation that the highest :data:`SOURCE_HEIGHT_SHARE` of the dry
            ground stands at or above
        """
        dry = [height for height in self.elevation
               if height >= self.sea_level]
        if not dry:
            return int(self.SOURCE_ELEVATION)
        return int(round(_quantile(dry, self.SOURCE_HEIGHT_SHARE)))

    def _channel_floor(self, bodies: int = None) -> int:
        """
        Narrowest half-width, in mask cells, a river may ever be cut to.

        A real river is a thread at its source and a channel at its mouth, and
        the generator reproduced that faithfully - which meant a source cut one
        mask cell across, or ten pixels of water, a gap the hero walks across
        without noticing.  A river that can be crossed anywhere is not the
        boundary that gives the boat, the bridge and the rope something to do, so
        the narrowest stretch anywhere on the course is set from the hero's own
        body rather than from how much ground the river has drained: even the
        spring on a hilltop runs several bodies wide.

        How many bodies is the river's own affair - each one is dealt a width
        between :data:`config.RIVER_WIDTH_BODIES_RANGE`'s two ends - so this takes
        that number and answers for one river, falling back to the floor asked for
        when the caller does not have a river in mind.

        @param bodies: Width across this particular river, in hero bodies
        @returns Half-width in cells, at least one
        """
        if bodies is None:
            bodies = max(1, int(getattr(config, "RIVER_MIN_WIDTH_BODIES", 3)))
        across = bodies * max(1, int(config.PLAYER_SIZE[0]))
        # :meth:`_cut_channel` floods a disc of radius ``half - 0.5`` cells, so a
        # channel of half-width ``half`` lies two radii across.  Solving that for
        # the width wanted and rounding the half *up* matters: rounding down
        # comes in under the minimum on every mask size that does not divide
        # evenly, which is most of them.
        cell = max(1, int(self.cell))
        # A whole cell of slack on top of the radius, not the half cell the
        # arithmetic would ask for, because the mask is not continuous.  Water is
        # flooded in whole square cells, and a square grid's diagonal is shorter
        # in cells than its axes, so a river that runs north-east measures about
        # nine tenths of the width a river of the same half-width running due
        # south does.  Without this the promise held for a river going downhill
        # and quietly failed for one going across.  Note the slack is in whole
        # cells on purpose: the half cell added below the ceiling here is absorbed
        # by the rounding and changes no channel at all.
        radius = across / (2.0 * cell) + 1.0
        # And rounded up twice over.  :meth:`_cut_channel` floods a disc whose
        # radius is ``half - 0.5`` and then keeps only the cells whose centre
        # falls inside it, so the last fraction of the radius is thrown away by
        # the grid: a river dealt two bodies on a ten-pixel mask came out of the
        # rounding at six or seven cells of water where eight were promised, and
        # the sounding in :file:`tools/dev/_riverwidth_check.py` - which measures
        # the water and not the intention - has been reporting exactly that ever
        # since.  A whole cell of play on the rounding, so the channel it cuts is
        # never the one cell under the breadth the river was dealt.
        return max(1, int(math.ceil(radius + 1.5)))

    def guarantee_channel_width(self, rivers: list) -> int:
        """
        Re-cut every stretch of river the finished course left too thin to cross.

        A stream is cut from its source down, one cross-section at a time, and the
        cross-sections overlap; where two rivers meet, where a course runs along the
        map edge, and where a later stream cuts across an earlier one, the water
        that ends up on the ground is not what the width list promised.  This asks
        the ground the same question the check asks - stand in the channel, look
        across it, is the water as broad as it was dealt? - and cuts the channel
        again where it is not.

        @param rivers: The traced rivers, each with ``points`` and ``widths``
        @returns How many cross-sections were cut a second time
        """
        cell = max(1, int(self.cell))
        recut = 0
        for river in rivers or []:
            points = river.get("points") or ()
            widths = river.get("widths") or ()
            for order, point in enumerate(points):
                if order >= len(widths):
                    break
                half = max(1, (int(widths[order]) - 1) // 2)
                here = self.cell_index(self.col_of(point[0]),
                                       self.row_of(point[1]))
                if here < 0 or self.grid[here] != WATER:
                    continue        # the sea, or the edge, owns this stretch
                # The channel runs with the course, so the breadth is measured
                # square to it - which is the direction the next and last points
                # of the course give.
                ahead = points[order + 1] if order + 1 < len(points) else None
                behind = points[order - 1] if order else None
                if ahead is not None:
                    dx, dy = ahead[0] - point[0], ahead[1] - point[1]
                elif behind is not None:
                    dx, dy = point[0] - behind[0], point[1] - behind[1]
                else:
                    continue
                run = math.hypot(float(dx), float(dy))
                if not run:
                    continue
                # One cell inside the bank on each side, which is where a channel
                # that came out too thin is short of water.
                probe = (half - 1) * cell
                thin = False
                for sign in (1.0, -1.0):
                    index = self.cell_index(
                        self.col_of(point[0] - dy / run * probe * sign),
                        self.row_of(point[1] + dx / run * probe * sign))
                    if index < 0 or self.grid[index] != WATER:
                        thin = True
                        break
                if not thin:
                    continue
                self._cut_channel(self.col_of(point[0]),
                                  self.row_of(point[1]), half,
                                  min(int(self.elevation[here]),
                                      int(self.sea_level)))
                recut += 1
        if recut:
            self._revision += 1
        return recut


    def _channel_ceiling(self, floor_half: int = None) -> int:
        """
        Widest half-width a channel may reach, in mask cells.

        :data:`MAX_CHANNEL_HALF` only means anything once the floor has been
        cleared.  On a coarse mask the floor can sit above the configured
        ceiling, and a river told to widen only as far as a ceiling it has
        already passed starts at its maximum and never widens a pixel.

        @param floor_half: The floor of the river being asked about, defaulting
            to the floor of the narrowest river the world may be dealt
        @returns Half-width in cells, above the floor given
        """
        floor = self._channel_floor() if floor_half is None else int(floor_half)
        return max(int(self.MAX_CHANNEL_HALF), floor + 2)

    def _carve_stream(self, rng, col: int, row: int, limit: int = 6000):
        """
        Walk one river from its source to the sea, then cut its channel.

        The path is found against the untouched height field and only cut
        afterwards.  Cutting as the walk went would lower the ground under the
        river's own feet, and the next step would then read every unflooded
        neighbour as uphill and stall on the spot.

        @param rng: :class:`random.Random` the world is being built from
        @param col: Column of the source cell
        @param row: Row of the source cell
        @param limit: Most cells a single river may run through
        @returns River dict, or None when the walk was too short to be a river
        """
        cell = self.cell
        path = []
        visited = set()
        direction = None
        # Each river gets its own meander: a sine wave of lateral bias with a
        # length and a starting phase drawn for it alone.  Without it a river on a
        # smooth cone falls straight down the fall line every time, and a delta of
        # perfectly straight parallel channels is the single most convincing tell
        # that nobody drew this.
        period = rng.uniform(7.0, 15.0)
        phase = rng.uniform(0.0, 2.0 * math.pi)
        strength = rng.uniform(4.0, 11.0)
        for order in range(max(4, int(limit))):
            index = self.cell_index(col, row)
            if index < 0:
                break
            height = self.elevation[index]
            if height < self.sea_level:
                break                       # the sea: nothing drains past it
            if path and self.grid[index] == WATER:
                break                       # joined a river already cut
            path.append((col, row, height))
            visited.add((col, row))
            step = self._downhill(rng, col, row, direction,
                                  math.sin(order / period + phase) * strength,
                                  visited)
            if step is None:
                break                       # a hollow with no way down
            direction = (step[0] - col, step[1] - row)
            col, row = step
        if len(path) < 4:
            return None
        points = []
        widths = []
        # This river's own width, dealt from the pack rather than read off a
        # constant: an island where every channel is the same breadth is a grid
        # with water in it.  The width is chosen once for the whole course, because
        # a river that changed breadth at every bend would be a fault line, not a
        # river - it widens below here the way real ones do, as its catchment
        # arrives behind it.
        narrow, broad = getattr(config, "RIVER_WIDTH_BODIES_RANGE", (2, 5))
        narrow = max(1, int(narrow))
        broad = max(narrow, int(broad))
        floor_half = self._channel_floor(rng.randint(narrow, broad))
        # The ceiling means anything only above this river's floor, and a broad
        # river starts close to the configured maximum, so the room to widen is
        # measured from where it begins rather than from the map's idea of wide.
        ceiling_half = self._channel_ceiling(floor_half)
        for order, (col, row, height) in enumerate(path):
            # A river is narrow at its source and wide where it meets the sea,
            # because that is where everything it has collected arrives - but it
            # is never allowed to be narrower than the hero, however little
            # ground the stream has drained by then, so the widening is clamped
            # from below as well as above.
            half = max(floor_half,
                       min(ceiling_half,
                           1 + order // self.CATCHMENT_PER_WIDEN))
            self._cut_channel(col, row, half,
                              max(0, height - self.CHANNEL_DEPTH))
            points.append((col * cell + cell // 2, row * cell + cell // 2))
            widths.append(half * 2 + 1)
        self._revision += 1
        return {"points": points, "widths": widths, "length": len(path),
                "source": points[0], "mouth": points[-1]}

    def _downhill(self, rng, col: int, row: int, direction, meander: float,
                  visited=None):
        """
        The next cell down a river's path.

        Candidates are scored rather than simply picked for being lowest.  A
        straight drop is cheap, turning is mildly expensive, and the *meander*
        biases one side of the current heading over the other - which is what turns
        a fall line into an S-curve.  Doubling back is expensive enough that a river
        only does it when the ground genuinely forces it.

        When nothing lower exists at all the walk is allowed to cross a shallow
        sill rather than give up, because a hollow dug by noise is not a reason for
        a river to stop halfway to the sea.  Deeper sills are still impassable, so
        real ridges still divide the drainage.

        @param rng: :class:`random.Random` supplying the last tie-break
        @param col: Column the water is standing on
        @param row: Row the water is standing on
        @param direction: ``(dx, dy)`` the water arrived travelling, or None
        @param meander: Signed lateral bias, positive meaning turn right
        @param visited: Cells this river has already occupied, to stop a loop
        @returns ``(col, row)`` to move to, or None when there is nowhere to go
        """
        index = self.cell_index(col, row)
        if index < 0:
            return None
        height = self.elevation[index]
        already = visited or ()
        for climb in (0, max(0, int(self.SILL_TOLERANCE))):
            best = None
            best_cost = None
            for row_step in (-1, 0, 1):
                for col_step in (-1, 0, 1):
                    if not col_step and not row_step:
                        continue
                    next_col = col + col_step
                    next_row = row + row_step
                    if (next_col, next_row) in already:
                        continue
                    step_index = self.cell_index(next_col, next_row)
                    if step_index < 0:
                        continue
                    lower = self.elevation[step_index]
                    if lower > height + climb:
                        continue
                    if col_step and row_step and (
                            self.cell_elevation(next_col, row) >= height
                            and self.cell_elevation(col, next_row) >= height):
                        continue   # would squeeze between two shoulders level with it
                    if self.grid[step_index] == WATER:
                        cost = -1000.0   # an existing channel is always the valley
                    else:
                        cost = float(lower) + rng.random() * 3.0
                        if climb and lower > height:
                            cost += (lower - height) * 3.0
                        if direction:
                            # Cross product's sign says which side this step lies
                            # on; dot product says whether it goes anywhere forward.
                            cross = col_step * direction[1] - row_step * direction[0]
                            forward = (col_step * direction[0]
                                       + row_step * direction[1])
                            cost -= cross * meander
                            if forward <= 0:
                                cost += 14.0
                            elif (col_step, row_step) != direction:
                                cost += 4.0
                    if best_cost is None or cost < best_cost:
                        best_cost = cost
                        best = (next_col, next_row)
            if best is not None:
                return best
        return None

    def _cut_channel(self, col: int, row: int, half: int, level: int) -> None:
        """
        Carve one cross-section of a river: water in the mask, hollow in the ground.

        The cross-section is a disc of radius ``half - 0.5`` cells rather than a
        square of side ``2 * half``, so a river widening as it descends rounds out
        rather than stepping out in blocky increments.

        @param col: Column at the centre of the cross-section
        @param row: Row at the centre of the cross-section
        @param half: Half-width of the channel, in mask cells
        @param level: Elevation the channel floor is cut down to
        """
        radius = max(0.5, int(half) - 0.5)
        radius_sq = radius * radius
        reach = int(math.ceil(radius))
        floor = max(0, int(level))
        for row_step in range(-reach, reach + 1):
            for col_step in range(-reach, reach + 1):
                if col_step * col_step + row_step * row_step > radius_sq:
                    continue
                index = self.cell_index(col + col_step, row + row_step)
                if index < 0:
                    continue
                self.grid[index] = WATER
                if self.elevation[index] > floor:
                    self.elevation[index] = floor

    def carve_lakes(self, rng, count: int = 3, radius: float = 0.035,
                    spacing: int = 0) -> list:
        """
        Scoop standing water into the flattest inland ground.

        Lakes are sited rather than scattered: the search wants ground that is flat,
        inland, and low enough to be a bowl but high enough not to be a beach the
        sea has simply forgotten to fill.  Each one is then cut as a main bowl with
        a few offset lobes, because a single circle reads instantly as a puddle
        drawn with a compass, and no natural lake has that outline.

        @param rng: :class:`random.Random` the world is being built from
        @param count: Maximum number of lakes and ponds to cut
        @param radius: Typical radius as a fraction of the world's shorter axis;
            each lake is cut between half and twice this
        @param spacing: Minimum distance in world pixels between two lakes; 0 picks
            a fraction of the world's shorter axis
        @returns List of dicts with ``x``, ``y`` and ``radius`` in world pixels
        """
        wanted = max(0, int(count))
        if not wanted:
            return []
        span = float(min(self.width, self.height))
        gap = int(spacing) or int(span * 0.22)
        floor = self.sea_level + self.BEACH_BAND + 14
        ceiling = self.SCRUB_LEVEL - 6
        candidates = self.cells_above(floor, ceiling)
        rng.shuffle(candidates)
        lakes = []
        for x, y, col, row in candidates:
            if len(lakes) >= wanted:
                break
            if self.slope_at(col, row) > self.LAKE_MAX_SLOPE:
                continue
            if any(math.hypot(x - lake["x"], y - lake["y"]) < gap
                   for lake in lakes):
                continue
            reach = int(round(span * radius * rng.uniform(0.35, 1.9)
                              / float(self.cell)))
            if reach < 1:
                continue
            if not self._lake_site_ok(col, row, reach, floor):
                continue
            lakes.append(self._cut_lake(rng, col, row, reach))
        return lakes

    def _lake_site_ok(self, col: int, row: int, reach: int, floor: int) -> bool:
        """
        Report whether a lake of this size fits here without falling off the land.

        The search for flat inland ground finds plenty of spots on the inside of a
        bay's neck, or on the shoulder of a ridge where a pond would immediately
        spill over the edge.  Testing the ring round the proposed bowl, rather than
        only its centre, is what rejects those: a lake is only a lake if the ground
        holds still all the way round it.

        @param col: Column of the proposed centre
        @param row: Row of the proposed centre
        @param reach: Radius of the proposed bowl, in mask cells
        @param floor: Lowest elevation the site must stand at
        @returns True when the whole footprint is dry, flat and inland
        """
        if self.grid[self.cell_index(col, row)] == WATER:
            return False
        ring = reach + 1
        for angle in range(0, 360, 45):
            probe_col = col + int(round(math.cos(math.radians(angle)) * ring))
            probe_row = row + int(round(math.sin(math.radians(angle)) * ring))
            index = self.cell_index(probe_col, probe_row)
            if index < 0 or self.elevation[index] < floor:
                return False
            # Two lakes merged into one read as a generator that ran out of ideas,
            # and a lake poured into a river turns the river into a canal.
            if self.grid[index] == WATER:
                return False
        return True

    def _cut_lake(self, rng, col: int, row: int, reach: int) -> dict:
        """
        Cut one lake as the union of several overlapping bowls.

        A single disc is the wrong shape for standing water at any size: it has one
        centre, one radius and a perfectly circular shore, and the eye reads that as
        a hole dug by a machine in about a tenth of a second.  Flooding four to six
        bowls of comparable size, scattered round the proposed centre and each
        slightly smaller than the whole, gives an outline that bulges where it bulges
        and pinches where it pinches - and it works for a garden pond as well as for
        a lake, which one big disc plus a few token lobes never did.

        @param rng: :class:`random.Random` placing the lobes
        @param col: Column of the lake's centre
        @param row: Row of the lake's centre
        @param reach: Radius of the finished lake, in mask cells
        @returns Dict with the lake's world centre and radius in world pixels
        """
        cell = self.cell
        lobes = 3 if reach <= 3 else rng.randint(4, 6)
        for lobe in range(lobes):
            angle = rng.random() * 2.0 * math.pi
            # The first lobe sits on the centre so the lake always covers the spot
            # the siting search chose; the rest are free to wander off it.
            offset = reach * rng.uniform(0.0 if not lobe else 0.25, 0.6)
            radius = max(1, int(round(reach * rng.uniform(0.5, 0.85))))
            self._cut_bowl(col + int(round(math.cos(angle) * offset)),
                           row + int(round(math.sin(angle) * offset)), radius)
        self._revision += 1
        return {"x": col * cell + cell // 2, "y": row * cell + cell // 2,
                "radius": reach * cell}

    def _cut_bowl(self, col: int, row: int, reach: int) -> int:
        """
        Flood one circular bowl and dig a graded hollow under it.

        The floor is not simply dropped below sea level.  Doing that leaves a
        vertical wall, and a wall is indistinguishable from a cliff to the terrain
        rules - so every pond on the island would arrive ringed in unclimbable rock.
        Lowering the ground along a square falloff over an apron three cells wider
        than the water itself gives a shore gentle enough to walk down to the water,
        which is the whole point of a pond.

        @param col: Column of the bowl's centre
        @param row: Row of the bowl's centre
        @param reach: Radius of the water, in mask cells
        @returns Number of cells flooded
        """
        reach = max(1, int(reach))
        reach_sq = float(reach * reach)
        apron = reach + 3
        apron_sq = float(apron * apron)
        inverse = 1.0 / apron_sq
        floor = max(0, int(self.sea_level) + max(1, int(self.LAKE_DEPTH)))
        flooded = 0
        for row_step in range(-apron, apron + 1):
            for col_step in range(-apron, apron + 1):
                squared = col_step * col_step + row_step * row_step
                if squared > apron_sq:
                    continue
                index = self.cell_index(col + col_step, row + row_step)
                if index < 0:
                    continue
                ground = self.elevation[index]
                target = floor + int((ground - floor) * squared * inverse)
                if ground > target:
                    self.elevation[index] = max(0, target)
                if squared <= reach_sq:
                    self.grid[index] = WATER
                    flooded += 1
        return flooded

    def derive_terrain(self, rng=None, coast=None, cliff_share: float = 0.24,
                       meadow_share: float = 0.16) -> dict:
        """
        Turn the elevation field into the terrain ids everything else reads.

        The coastline is the interesting part of this, and it is handled by
        :meth:`_mark_shoreline` once the rest of the grid exists: the brief wants an
        island ringed mostly by sand and occasionally by cliff, and that distinction
        comes from how the coast was bent, not from how steep the ground happens to
        be.  Everything away from the water is decided by height alone, with one
        exception - genuinely steep ground is cliff wherever it turns up, so a
        shoulder steep enough to break a road shows up as rock underfoot too.

        Cells already marked as fresh water are left alone, so rivers and lakes
        carved into the elevation before this runs survive it.

        @param rng: :class:`random.Random` used for the meadow field; a stable
            one is substituted when omitted
        @param coast: The coastline field returned by :meth:`flood_island`
        @param cliff_share: Fraction of the coast that should be cliff
        @param meadow_share: Fraction of the low interior that should be meadow
        @returns Tally of how many cells of each terrain were written
        """
        if rng is None:
            rng = random.Random(0x5EED)
        if coast is None:
            coast = self.noise(rng, cells=3, octaves=4)
        meadow = self.noise(rng, cells=6, octaves=3)
        sea = self.sea_level
        beach = sea + self.BEACH_BAND
        # The coast field is smooth and roughly normal-ish around its mean, so a
        # quantile of it is what "the steepest 30% of the shoreline" means.
        cliff_cut = _quantile(coast, max(0.0, min(1.0, 1.0 - cliff_share)))
        meadow_cut = _quantile(meadow, max(0.0, min(1.0, 1.0 - meadow_share)))
        tally = {}
        for row in range(self.rows):
            base = row * self.cols
            for col in range(self.cols):
                index = base + col
                current = self.grid[index]
                if current == WATER:
                    tally[WATER] = tally.get(WATER, 0) + 1
                    continue
                height = self.elevation[index]
                if height < sea - 8:
                    value = OCEAN
                elif height < sea:
                    value = SHOAL
                elif height < beach:
                    value = SAND
                elif self.slope_at(col, row) >= self.CLIFF_SLOPE:
                    value = CLIFF
                elif height >= self.ROCK_LEVEL:
                    value = ROCK
                elif height >= self.SCRUB_LEVEL:
                    value = SCRUB
                elif meadow[index] >= meadow_cut:
                    value = MEADOW
                else:
                    value = GRASS
                self.grid[index] = value
                tally[value] = tally.get(value, 0) + 1
        self._mark_shoreline(coast, cliff_cut)
        self._mark_wetlands()
        self._revision += 1
        return tally

    def _distance_to_sea(self) -> list:
        """
        How many cells inland each cell is from the sea, as a Chebyshev distance.

        @returns Flat list of whole-cell distances, zero on the sea itself
        """
        cols, rows = self.cols, self.rows
        size = cols * rows
        pending = collections.deque()
        distance = [-1] * size
        for index in range(size):
            if self.grid[index] in (OCEAN, SHOAL):
                distance[index] = 0
                pending.append(index)
        while pending:
            index = pending.popleft()
            col = index % cols
            row = index // cols
            step = distance[index] + 1
            for row_step in (-1, 0, 1):
                for col_step in (-1, 0, 1):
                    if not col_step and not row_step:
                        continue
                    target = self.cell_index(col + col_step, row + row_step)
                    if target < 0 or distance[target] >= 0:
                        continue
                    distance[target] = step
                    pending.append(target)
        return distance

    def _mark_shoreline(self, coast, cliff_cut: float) -> None:
        """
        Decide, cell by cell, whether the coast here is beach or cliff.

        The brief asks for an island ringed mostly by sand and occasionally by
        cliff, and the obvious way to do that - look for steep ground by the water -
        fails, because an island raised from a smooth height field has no steep
        ground by the water anywhere.  Slope would give either no cliffs at all or
        cliffs in whatever hollows the noise happened to dig.

        So the shoreline is classified instead of measured.  Every cell within one
        cell of the sea is shore; the headland field that bent the coastline in the
        first place says whether that stretch of shore was pushed up hard or shelved
        out gently, and the hard stretches are given a few cells of depth so a cliff
        reads as a headland rather than as a one-cell line drawn round the map.

        @param coast: The low-frequency coastline field from :meth:`flood_island`
        @param cliff_cut: Coastline value at or above which the shore is rock
        """
        cols, rows = self.cols, self.rows
        distance = self._distance_to_sea()
        for row in range(rows):
            base = row * cols
            for col in range(cols):
                index = base + col
                near = distance[index]
                if near <= 1 or near > self.CLIFF_DEPTH + 2:
                    continue
                if self.elevation[index] < self.sea_level:
                    continue
                if coast[index] < cliff_cut:
                    continue
                # The face itself is always rock; the ground behind it only joins
                # the headland if it is still climbing, which gives the cliff a ragged
                # back edge instead of a straight line cut three cells inland.
                if near <= self.CLIFF_DEPTH or self.slope_at(col, row) >= 4:
                    self.grid[index] = CLIFF

    def _mark_wetlands(self) -> None:
        """
        Turn the ground ringing standing water into fen.

        Reeds and soft ground at a lake's edge are what make a pond look like a
        place water has been meeting land for a while, and they give the generator
        somewhere honest to put the species that want shallows rather than open
        river.

        Cells that are themselves water are left as they are; only their open
        neighbours are reclassified, and never a beach, which would eat the
        coastline.
        """
        fresh = []
        for row in range(self.rows):
            base = row * self.cols
            for col in range(self.cols):
                if self.grid[base + col] == WATER:
                    fresh.append((col, row))
        for col, row in fresh:
            for delta_row, delta_col in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                index = self.cell_index(col + delta_col, row + delta_row)
                if index < 0:
                    continue
                if self.grid[index] in (GRASS, MEADOW, SCRUB):
                    self.grid[index] = FEN

    # -- settlement surface ---------------------------------------------------
    def paint_plaza(self, x, y, radius: int, rng=None, value: int = PLAZA) -> int:
        """
        Stamp the trampled ground a village wears round its green.

        The clearing is not a clean circle.  A perfect circle of bare earth in the
        middle of a forest is the single most convincing sign that a map was drawn
        rather than lived in, so the edge is wobbled by a set of smooth per-angle
        offsets - the same trick the coastline uses - which gives a footprint that
        has been worn wide where the paths leave it and narrow where it was left
        alone.

        Water is never overwritten.  A village sited over a pond should have a pond
        in it, not a village built through one.

        @param x: World x of the green's centre
        @param y: World y of the green's centre
        @param radius: Radius of the clearing in world pixels
        @param rng: :class:`random.Random` shaping the edge, optional
        @param value: Terrain id to stamp, :data:`PLAZA` by default
        @returns Number of cells stamped
        """
        rng = rng or random.Random(0)
        centre_col, centre_row = self.col_of(x), self.row_of(y)
        reach = max(1, int(round(int(radius) / float(self.cell))))
        # Three harmonics of the wobble, sampled smoothly round the circle.  They
        # start at the second harmonic rather than the first on purpose: the first
        # would only shift the clearing off its own centre, and the third and fourth
        # are what make the edge worn wide in one place and pinched in another.
        phase = [rng.uniform(0.0, math.tau) for _ in range(3)]
        stroke = [rng.uniform(0.10, 0.26) for _ in range(3)]
        stamped = 0
        for row_step in range(-reach - 1, reach + 2):
            for col_step in range(-reach - 1, reach + 2):
                index = self.cell_index(centre_col + col_step,
                                        centre_row + row_step)
                if index < 0 or self.grid[index] in (OCEAN, SHOAL, WATER):
                    continue
                distance = math.hypot(col_step, row_step)
                if distance > reach + 1:
                    continue
                angle = math.atan2(row_step, col_step)
                edge = reach * (1.0 + sum(
                    stroke[order] * math.sin((order + 2) * angle + phase[order])
                    for order in range(3)))
                if distance <= edge:
                    self.grid[index] = value
                    stamped += 1
        if stamped:
            self._revision += 1
        return stamped

    def road_half_width(self, width: int = 0) -> int:
        """
        Half the metalled surface, in cells, for a requested width in pixels.

        The surface is painted cell by cell, so a requested width is only ever a
        floor: rounding it down would hand back a track narrower than whoever asked
        for it thinks they got, and where that track runs over water a narrower
        track is one the hero's body hangs off the edge of.  Rounding up costs a
        cell of verge and keeps the promise.

        @param width: Requested surface width in pixels, default config's
        @returns Radius in cells of the disc stamped along the route
        """
        wanted = int(width) or config.ROAD_WIDTH
        return max(1, int(math.ceil(wanted / (2.0 * self.cell))))

    def road_corridor_width(self, width: int = 0) -> int:
        """
        The width a road actually comes out at, in pixels, for a request.

        Anything laid over the top of a road - the deck of a bridge most of all -
        has to be measured against the surface that exists rather than against the
        number somebody typed, or it sits in the middle of a wider strip of
        metalling with a stripe of it showing down each side.

        @param width: Requested surface width in pixels, default config's
        @returns Width in pixels of the painted corridor
        """
        return (2 * self.road_half_width(width) + 1) * self.cell

    def paint_road(self, points, width: int = 0, value: int = ROAD,
                   avoid=(), blocking_only: bool = False) -> int:
        """
        Metal a road along a chain of world points.

        The surface is stamped as a run of overlapping discs rather than drawn as one
        thick line, because a thick line has square-cut ends and hard corners, and a
        track that turns a corner like a ruler has never been walked by anyone.
        Discs give a road that rounds its own bends.

        Water is painted over rather than avoided.  Where a road meets a river the
        ground underneath should say "road", which is exactly what a causeway or a
        bridge deck is: the alternative is a strip of impassable channel straight
        through the middle of the only crossing for a day's walk either way.

        Buildings are the one thing that must not be paved over.  A road is routed to
        a village's centre, which is the middle of its green, so the last stretch of
        every road runs in among the houses - and a road that arrives by walking
        through three cottages and the well is a road that was drawn by someone who
        has never had to knock on a door.  Anything the caller puts in *avoid* is left
        as the ground it was, and the road simply bends round it in the map.

        *blocking_only* narrows the job to the ground that would stop the hero.  A
        road is metalled in discs, so its edge is a hand's width from the centre line
        and no further, and the hero is a body rather than a line: standing in the
        middle of the track, the corners of it reach past the metalling and into
        whatever the verge happens to be.  Where that verge is fen or open water the
        hero is then standing in the marsh with a road under its feet, which the walk
        code reads as impassable and refuses.  Banking the road one cell wider than
        the surface, and only over the wet ground, is what an embankment is; asked to
        pave everything it would ribbon the whole island in grey, so the question is
        only ever asked of ground that would otherwise stop a walker.

        @param points: ``(x, y)`` world waypoints, in order
        @param width: Metalled width in world pixels, default config's
        @param value: Terrain id to stamp, :data:`ROAD` by default
        @param avoid: Footprints in world pixels the road may not cover
        @param blocking_only: Stamp only cells the hero could not walk over anyway
        @returns Number of cells stamped
        """
        path = [(int(point[0]), int(point[1])) for point in (points or ())]
        if len(path) < 2:
            return 0
        half = self.road_half_width(width)
        half_sq = float(half * half)
        guarded = [(self.col_of(box[0]), self.row_of(box[1]),
                    self.col_of(box[0] + box[2]),
                    self.row_of(box[1] + box[3])) for box in (avoid or ())]
        stamped = 0
        for (start_x, start_y), (goal_x, goal_y) in zip(path, path[1:]):
            span = max(abs(goal_x - start_x), abs(goal_y - start_y))
            steps = max(1, int(span / max(1.0, self.cell * 0.5)))
            for step in range(steps + 1):
                ratio = step / float(steps)
                centre_col = self.col_of(start_x + (goal_x - start_x) * ratio)
                centre_row = self.row_of(start_y + (goal_y - start_y) * ratio)
                for row_step in range(-half, half + 1):
                    for col_step in range(-half, half + 1):
                        if col_step * col_step + row_step * row_step > half_sq:
                            continue
                        if guarded and _in_boxes(guarded, centre_col + col_step,
                                                 centre_row + row_step):
                            continue
                        index = self.cell_index(centre_col + col_step,
                                                centre_row + row_step)
                        if index < 0 or self.grid[index] == value:
                            continue
                        if blocking_only and self.grid[index] not in \
                                BLOCKING_TERRAIN:
                            continue
                        self.grid[index] = value
                        stamped += 1
        if stamped:
            self._revision += 1
        return stamped

    def rect_is_buildable(self, rect, tolerance: float = 0.0,
                          also=()) -> bool:
        """
        Report whether a footprint stands on ground a building may occupy.

        Sampling the corners and the centre is not enough.  A house whose centre is
        on firm grass and whose west corner is in a pond is a house with a pond in its
        west room, and the terrain rules will happily agree with it because the centre
        said so.  So every cell the footprint covers is checked.

        A tolerance is offered because the two things it gets used for want different
        answers.  A house must be on dry ground through its whole footprint, so it is
        called with none; a village site is a circle of ground three hundred pixels
        across, and insisting that not one cell of it is a tuft of reed or a scrape of
        scree rejects every site on the map, because ground that flat and that dry is
        exactly where the reeds have already settled.

        *also* widens the ground that counts, and exists for the village's own
        trampled green.  The green is not natural ground, which is why it is not on
        the list; but it is the one piece of country a house is entitled to stand on,
        since the village that owns the house is the thing that wore the ground bare
        in the first place.  Refuse it and the ring of cottages that leans on the
        green's edge - which is every ring - is refused wholesale, and the village
        ends up with a green, a well, and nothing else.

        @param rect: ``(x, y, w, h)`` footprint in world pixels
        @param tolerance: Share of the footprint's cells allowed to be unbuildable
        @param also: Extra terrain ids that count as buildable ground
        @returns True when no more than *tolerance* of the footprint is wet or steep
        """
        firm = BUILDABLE_TERRAIN
        if also:
            firm = firm | frozenset(also)
        left, top = int(rect[0]), int(rect[1])
        right, bottom = left + int(rect[2]), top + int(rect[3])
        allowed = float(max(0.0, tolerance))
        covered = 0
        unbuildable = 0
        for row in range(self.row_of(top), self.row_of(bottom) + 1):
            for col in range(self.col_of(left), self.col_of(right) + 1):
                index = self.cell_index(col, row)
                covered += 1
                if index < 0 or self.grid[index] not in firm:
                    unbuildable += 1
                    if unbuildable > allowed * covered + 0.5:
                        return False
        return unbuildable <= allowed * max(1, covered) + 0.5

    def disc_is_buildable(self, col: int, row: int, reach: int,
                          tolerance: float = 0.0) -> bool:
        """
        Report whether a disc of ground around one cell may be settled on.

        A village's clearing is round, but the rectangle that contains it is a third
        bigger again, and the extra ground is all in the four corners - ground the
        village will never use, and ground that on this island is very often the sea.
        Testing the square therefore throws out good sites for the shape of the test
        rather than for anything about the ground.

        @param col: Centre column
        @param row: Centre row
        @param reach: Radius of the disc, in cells
        @param tolerance: Share of the disc's cells allowed to be unbuildable
        @returns True when no more than *tolerance* of the disc is wet or steep
        """
        reach = max(1, int(reach))
        allowed = float(max(0.0, tolerance))
        covered = 0
        unbuildable = 0
        for row_step in range(-reach, reach + 1):
            for col_step in range(-reach, reach + 1):
                if col_step * col_step + row_step * row_step > reach * reach:
                    continue
                covered += 1
                index = self.cell_index(col + col_step, row + row_step)
                if index < 0 or self.grid[index] not in BUILDABLE_TERRAIN:
                    unbuildable += 1
                    if unbuildable > allowed * covered + 0.5:
                        return False
        return unbuildable <= allowed * max(1, covered) + 0.5

    def site_villages(self, rng, count: int = 3, radius: int = 150,
                      spacing: int = 560, coastward: float = 0.42) -> list:
        """
        Choose village sites: flat, inland, dry, and apart from each other.

        Villages are sited on the ground rather than on a grid, and the ground gets
        the veto.  A candidate cell has to be open grass, meadow or heath - not
        beach, not fen, not rock - stand on ground no steeper than a lake basin, and
        lie within a band of the sea: far enough in to be out of reach of a storm,
        close enough for its people to trade by water.  The clearing itself is then
        tested as a disc, and is allowed :data:`SITE_TOLERANCE` of its ground to be
        wet or broken, because a circle three hundred pixels across that is dry and
        flat the whole way round is ground the reeds would have settled on by now.
        That still leaves considerably less room than the map appears to offer, which
        is the honest answer: most of an island is either too wet, too steep, or the
        sea.

        The steepness test is made at the centre cell alone.  Testing the whole disc
        would be stricter, but the disc is what the village will flatten and terrace
        for itself, whereas a road outside its door is not ground it can do anything
        about - so the site is judged on the ground its green actually stands on.

        @param rng: :class:`random.Random` the world is being built from
        @param count: Number of villages to site
        @param radius: Radius in pixels of ground each village needs
        @param spacing: Closest two centres may stand, in world pixels
        @param coastward: Share of the map's shorter axis a village may sit from the
            sea and still be reachable by a boat
        @returns List of dicts with ``x``, ``y``, ``col``, ``row`` and ``radius``;
            shorter than *count* when the island cannot feed that many
        """
        wanted = max(0, int(count))
        if not wanted:
            return []
        span = float(min(self.width, self.height))
        reach = max(1, int(round(int(radius) / float(self.cell))))
        gap = max(1, int(int(spacing) / self.cell))
        distance = self._distance_to_sea()
        inland = max(3, int(round(span * 0.035 / float(self.cell))))
        limit = max(inland + 2, int(span * float(coastward) / float(self.cell)))
        candidates = []
        for row in range(self.rows):
            base = row * self.cols
            for col in range(self.cols):
                index = base + col
                if self.grid[index] not in (GRASS, MEADOW, SCRUB):
                    continue
                if distance[index] < inland or distance[index] > limit:
                    continue
                if self.slope_at(col, row) > self.LAKE_MAX_SLOPE:
                    continue
                candidates.append((col, row))
        rng.shuffle(candidates)
        sites = []
        for col, row in candidates:
            if len(sites) >= wanted:
                break
            if any(abs(col - site["col"]) < gap
                   and abs(row - site["row"]) < gap for site in sites):
                continue
            if not self.disc_is_buildable(col, row, reach,
                                          tolerance=self.SITE_TOLERANCE):
                continue
            sites.append({"x": col * self.cell + self.cell // 2,
                          "y": row * self.cell + self.cell // 2,
                          "col": col, "row": row, "radius": int(radius)})
        return sites

    # -- routing ------------------------------------------------------------
    def route(self, start, goal, costs: dict, bend: float = 0.35):
        """
        Cheapest walking route between two world points, found by A*.

        Roads are not drawn as straight lines between villages: a straight line
        across an island crosses every river at a right angle and drives straight
        through the sea.  Routing over a cost field instead means the road bends
        around the cliff, climbs the gentle side of a ridge, and meets the river
        somewhere narrow enough to bridge - which is how real tracks behave, and
        it needs no special case for direction because the terrain decides.

        @param start: ``(x, y)`` world start
        @param goal: ``(x, y)`` world goal
        @param costs: ``{terrain id: cost per cell}``; ids missing from the map
            are impassable
        @param bend: Extra cost applied to turning, so a route does not stair-step
            when a smooth curve is available
        @returns List of ``(x, y)`` world points, or None when no route exists
        """
        start_cell = (self.col_of(start[0]), self.row_of(start[1]))
        goal_cell = (self.col_of(goal[0]), self.row_of(goal[1]))
        if start_cell == goal_cell:
            return [tuple(start), tuple(goal)]
        routable = self._routable(costs)
        if start_cell not in routable or goal_cell not in routable:
            return None
        came_from, _costs = self._astar(start_cell, goal_cell, costs, bend)
        if goal_cell not in came_from:
            return None
        cell = self.cell
        path = []
        current = goal_cell
        while current != start_cell:
            path.append((current[0] * cell + cell // 2,
                         current[1] * cell + cell // 2))
            current = came_from[current]
        path.append((int(start[0]), int(start[1])))
        path.reverse()
        return path

    def _routable(self, costs: dict) -> set:
        """
        Cells whose terrain has a route cost, i.e. everything passable.

        Cached per cost table so a network of a dozen routes over the same map
        pays the scan once rather than once per pair of villages.

        @param costs: ``{terrain id: cost per cell}`` mapping in use
        @returns Set of ``(col, row)`` cells a road may enter
        """
        cache = self.__dict__.setdefault("_routable_cache", {})
        signature = (tuple(sorted(costs.items())), self._revision)
        found = cache.get(signature)
        if found is None:
            found = set()
            for row in range(self.rows):
                base = row * self.cols
                for col in range(self.cols):
                    if self.grid[base + col] in costs:
                        found.add((col, row))
            cache[signature] = found
        return found

    def _astar(self, start_cell, goal_cell, costs: dict, bend: float):
        """
        Run the A* search itself.

        @param start_cell: ``(col, row)`` cell to start from
        @param goal_cell: ``(col, row)`` cell to reach
        @param costs: ``{terrain id: cost per cell}`` mapping
        @param bend: Penalty applied when the heading changes
        @returns ``(came_from, cost_so_far)`` covering every cell reached
        """
        cols, rows = self.cols, self.rows
        root_two = math.sqrt(2.0)

        def heuristic(cell):
            """
            Octile distance to the goal - admissible for 8-way movement.

            @param cell: ``(col, row)`` cell to score
            @returns Lower bound on the remaining cost
            """
            delta_x = abs(cell[0] - goal_cell[0])
            delta_y = abs(cell[1] - goal_cell[1])
            return (max(delta_x, delta_y)
                    + (root_two - 1.0) * min(delta_x, delta_y))

        came_from = {start_cell: None}
        cost_so_far = {start_cell: 0.0}
        heading = {start_cell: None}
        counter = 0
        frontier = [(heuristic(start_cell), counter, start_cell)]
        while frontier:
            _estimate, _tie, current = heapq.heappop(frontier)
            if current == goal_cell:
                break
            previous = heading[current]
            for delta_row in (-1, 0, 1):
                for delta_col in (-1, 0, 1):
                    if not delta_col and not delta_row:
                        continue
                    step = (current[0] + delta_col, current[1] + delta_row)
                    if step[0] < 0 or step[1] < 0 or step[0] >= cols \
                            or step[1] >= rows:
                        continue
                    base_cost = costs.get(self.cell_value(*step))
                    if base_cost is None:
                        continue
                    diagonal = bool(delta_col and delta_row)
                    # Squeezing past the corner of two blocked cells would let a
                    # road through a gap the hero's own body cannot pass.
                    if diagonal and (self.cell_value(current[0] + delta_col,
                                                     current[1]) not in costs
                                     or self.cell_value(
                                         current[0], current[1] + delta_row)
                                     not in costs):
                        continue
                    step_cost = base_cost * (root_two if diagonal else 1.0)
                    direction = (delta_col, delta_row)
                    if previous is not None and direction != previous:
                        step_cost += max(0.0, float(bend))
                    total = cost_so_far[current] + step_cost
                    if step in cost_so_far and cost_so_far[step] <= total:
                        continue
                    cost_so_far[step] = total
                    came_from[step] = current
                    heading[step] = direction
                    counter += 1
                    heapq.heappush(frontier,
                                   (total + heuristic(step), counter, step))
        return came_from, cost_so_far


#: Terrain that shimmers, and therefore cannot be baked into a chunk.
ANIMATED_TERRAIN = (OCEAN, SHOAL, WATER)

#: Per-cell cost of laying a road over each terrain, used by the router.
#: Terrain missing from this table is impassable to a road, which is what keeps
#: tracks out of the sea and off the cliff faces.  Water is expensive rather
#: than impossible: crossing it costs a bridge, and the router only pays that
#: where it has no cheaper way round.
ROAD_COSTS = {
    ROAD: 0.35,
    PLAZA: 0.45,
    MEADOW: 1.0,
    GRASS: 1.15,
    SAND: 1.6,
    SCRUB: 1.7,
    FEN: 2.6,
    ROCK: 2.9,
    WATER: 4.2,
}


def _lighter(color, factor: float = 1.2):
    """
    Brighten a colour for highlights.

    @param color: ``(r, g, b)`` colour
    @param factor: Multiplicative brightness, above 1 to lighten
    @returns Clamped ``(r, g, b)`` tuple
    """
    return tuple(int(max(0, min(255, round(channel * factor))))
                 for channel in color[:3])


def _darker(color, factor: float = 0.8):
    """
    Darken a colour for shading and texture speckle.

    @param color: ``(r, g, b)`` colour
    @param factor: Multiplicative brightness, below 1 to darken
    @returns Clamped ``(r, g, b)`` tuple
    """
    return _lighter(color, factor)


def _with_alpha(color, alpha: int):
    """
    Give a colour an explicit alpha component.

    @param color: ``(r, g, b)`` colour
    @param alpha: Opacity 0 (clear) to 255 (opaque)
    @returns ``(r, g, b, a)`` tuple
    """
    return (int(color[0]), int(color[1]), int(color[2]),
            int(max(0, min(255, alpha))))


def _dot(surface, color, pos) -> None:
    """
    Set one pixel of a surface.

    There is no ``pygame.draw.point`` in pygame-ce: the module has long since
    dropped the single-pixel primitive the docs still list, and asking for it
    raises an ``AttributeError`` from the middle of the ground painter, where a
    texture speckle is hardly worth a crash over.  ``Surface.set_at`` is what the
    sprite painters in this project already use for the same job, so it is what
    the ground uses too.

    @param surface: Surface being marked
    @param color: ``(r, g, b)`` or ``(r, g, b, a)`` colour
    @param pos: ``(x, y)`` pixel to set
    """
    x, y = int(pos[0]), int(pos[1])
    width, height = surface.get_size()
    if x < 0 or y < 0 or x >= width or y >= height:
        return  # unlike draw.point, set_at raises rather than ignoring this
    surface.set_at((x, y), color)


class GroundPainter(object):
    """
    Bakes a :class:`TerrainMap` into cached pixel chunks and animates the water.

    A world can now be far larger than the screen, so the ground cannot be
    repainted per frame - and it cannot be painted once into one giant surface
    either, because that is exactly the allocation the map-size limit exists to
    avoid.  Chunks solve both: each is painted the first time it is seen, kept in
    a bounded cache, and blitted thereafter, so drawing costs the same whether
    the island is 2000 or 12000 pixels across.

    Water is the one thing a baked surface cannot carry, so the sea and the
    rivers are re-marked per frame over the baked base - only within the view,
    and only a bounded number of marks, so a huge lake costs no more than a
    small one.

    @ivar map: The :class:`TerrainMap` being painted
    @ivar chunk: Edge length of one painted chunk, in world pixels
    """

    #: Number of shimmer marks drawn per frame, however much water is in view.
    SPARKLE_BUDGET = 260

    def __init__(self, terrain_map, seed: int = 0):
        """
        Create a painter for *terrain_map*.

        @param terrain_map: The world ground to paint
        @param seed: World seed, so the same island speckles identically
        """
        self.map = terrain_map
        self.seed = int(seed)
        self.chunk = max(32, int(config.GROUND_CHUNK))
        self._chunks = {}
        self._order = []
        self._water = None

    def invalidate(self) -> None:
        """
        Drop every painted chunk, e.g. after the mask changed mid-generation.

        The generator paints roads and villages into the mask, so anything
        already baked is stale the moment it does; the painter is cheap to
        rebuild because chunks are only ever painted when first seen.
        """
        self._chunks.clear()
        self._order = []
        self._water = None

    def _cell_colour(self, value: int, col: int, row: int):
        """
        Base colour of one cell, nudged deterministically off the flat tone.

        A single flat colour per terrain is what makes procedural ground look
        like a spreadsheet; a small per-cell wobble reads as texture for free.

        @param value: Terrain id of the cell
        @param col: Mask column
        @param row: Mask row
        @returns ``(r, g, b)`` colour to fill the cell with
        """
        base = TERRAIN_COLORS[value] if 0 <= value < len(TERRAIN_COLORS) \
            else (0, 0, 0)
        variation = (TERRAIN_VARIATION[value]
                     if 0 <= value < len(TERRAIN_VARIATION) else 0.05)
        # A cheap integer hash of the cell coordinate: stable, no RNG state.
        mixed = (col * 73856093) ^ (row * 19349663) ^ (self.seed * 83492791)
        wobble = ((mixed >> 5) % 1000) / 1000.0
        factor = 1.0 - variation + wobble * variation * 2.0
        return tuple(int(max(0, min(255, round(channel * factor))))
                     for channel in base[:3])

    def paint_chunk(self, chunk_x: int, chunk_y: int) -> pygame.Surface:
        """
        Paint one chunk of ground in world coordinates.

        @param chunk_x: World x of the chunk's left edge
        @param chunk_y: World y of the chunk's top edge
        @returns Opaque surface of at most :attr:`chunk` pixels on a side
        """
        terrain = self.map
        cell = terrain.cell
        size = min(self.chunk, max(1, terrain.width - chunk_x))
        height = min(self.chunk, max(1, terrain.height - chunk_y))
        surface = pygame.Surface((size, height))
        surface.fill(TERRAIN_COLORS[OCEAN])
        first_col = chunk_x // cell
        first_row = chunk_y // cell
        last_col = (chunk_x + size - 1) // cell
        last_row = (chunk_y + height - 1) // cell
        rng = random.Random((chunk_x * 1000003 + chunk_y) ^ self.seed)
        for row in range(first_row, last_row + 1):
            for col in range(first_col, last_col + 1):
                value = terrain.cell_value(col, row)
                colour = self._cell_colour(value, col, row)
                left = max(col * cell, chunk_x) - chunk_x
                top = max(row * cell, chunk_y) - chunk_y
                right = min((col + 1) * cell, chunk_x + size) - chunk_x
                bottom = min((row + 1) * cell, chunk_y + height) - chunk_y
                if right <= left or bottom <= top:
                    continue
                pygame.draw.rect(surface, colour,
                                 (left, top, right - left, bottom - top))
                self._detail(surface, value, left, top, right - left,
                             bottom - top, col, row, rng)
                self._blend_edge(surface, value, col, row, left, top, right,
                                 bottom, chunk_x, chunk_y, cell, rng)
        return surface

    #: Cells of ground per texture speckle, per terrain.  Smaller is busier.
    TEXTURE_DENSITY = {SAND: 90, GRASS: 130, MEADOW: 120, SCRUB: 110, FEN: 110,
                       ROCK: 150, ROAD: 70, PLAZA: 80}

    def _detail(self, surface, value: int, x: int, y: int, width: int,
                height: int, col: int, row: int, rng) -> None:
        """
        Add the per-terrain texture that keeps large areas from going flat.

        @param surface: Chunk being painted
        @param value: Terrain id of the cell being textured
        @param x: Chunk-local left of the cell
        @param y: Chunk-local top of the cell
        @param width: Width of the cell on the chunk
        @param height: Height of the cell on the chunk
        @param col: Mask column, so a road can tell which way it runs here
        @param row: Mask row
        @param rng: Chunk RNG, so the texture bakes identically every time
        """
        if width < 3 or height < 3:
            return
        base = (TERRAIN_COLORS[value] if 0 <= value < len(TERRAIN_COLORS)
                else (0, 0, 0))
        if value in (OCEAN, SHOAL, WATER):
            self._water_lines(surface, base, x, y, width, height)
            return
        if value == CLIFF:
            self._cliff_strata(surface, base, x, y, width, height)
            return
        if value in (ROAD, PLAZA):
            self._metalled(surface, base, x, y, width, height, col, row, rng)
            return
        density = self.TEXTURE_DENSITY.get(value, 130)
        tone = _darker(base, 0.82)
        for _ in range(max(2, width * height // density)):
            _dot(surface, tone, (rng.randrange(x, x + width),
                                 rng.randrange(y, y + height)))
        if value == MEADOW:
            self._flowers(surface, x, y, width, height, rng)
        elif value in (GRASS, SCRUB, FEN):
            light = _lighter(base, 1.16)
            for _ in range(max(1, width * height // 320)):
                pygame.draw.line(
                    surface, light,
                    (rng.randrange(x, x + width), rng.randrange(y, y + height)),
                    (rng.randrange(x, x + width), rng.randrange(y, y + height)),
                    1)
        elif value == ROCK:
            light = _lighter(base, 1.18)
            for _ in range(max(1, width * height // 260)):
                px = rng.randrange(x + 1, x + width - 1)
                py = rng.randrange(y + 1, y + height - 1)
                pygame.draw.line(surface, light, (px, py),
                                 (px + rng.randint(1, 3), py + 1), 1)

    @staticmethod
    def _water_lines(surface, base, x: int, y: int, width: int,
                     height: int) -> None:
        """
        Draw the standing wave lines that make water read as water.

        @param surface: Chunk being painted
        @param base: Base colour of the water cell
        @param x: Chunk-local left of the cell
        @param y: Chunk-local top of the cell
        @param width: Width of the cell on the chunk
        @param height: Height of the cell on the chunk
        """
        tone = _lighter(base, 1.14)
        for offset in range(y + 2, y + height - 1, 5):
            pygame.draw.line(surface, tone, (x + 1, offset),
                             (x + width - 1, offset), 1)

    @staticmethod
    def _cliff_strata(surface, base, x: int, y: int, width: int,
                      height: int) -> None:
        """
        Draw the vertical strata and turf cap of a sea cliff.

        @param surface: Chunk being painted
        @param base: Base colour of the cliff cell
        @param x: Chunk-local left of the cell
        @param y: Chunk-local top of the cell
        @param width: Width of the cell on the chunk
        @param height: Height of the cell on the chunk
        """
        for offset in range(x + 2, x + width - 1, 4):
            pygame.draw.line(surface, _darker(base, 0.76),
                             (offset, y + 1), (offset + 1, y + height - 1), 1)
        pygame.draw.rect(surface, TERRAIN_COLORS[CLIFF][:3],
                         (x, y, width, max(1, height // 4)))
        pygame.draw.line(surface, _lighter(base, 1.25), (x, y), (x + width, y),
                         1)

    @staticmethod
    def _flowers(surface, x: int, y: int, width: int, height: int,
                 rng) -> None:
        """
        Scatter the wildflowers that mark a meadow out from ordinary grass.

        @param surface: Chunk being painted
        @param x: Chunk-local left of the cell
        @param y: Chunk-local top of the cell
        @param width: Width of the cell on the chunk
        @param height: Height of the cell on the chunk
        @param rng: Chunk RNG
        """
        palette = (config.COLORS['sun_yellow'], config.COLORS['cloth_cream'],
                   config.COLORS['pink'], config.COLORS['heather_purple'])
        for _ in range(max(1, width * height // 420)):
            _dot(surface, palette[rng.randrange(len(palette))],
                 (rng.randrange(x, x + width),
                  rng.randrange(y, y + height)))

    def _metalled(self, surface, base, x: int, y: int, width: int, height: int,
                  col: int, row: int, rng) -> None:
        """
        Draw metalled road or trampled village ground, ruts and all.

        The ruts follow whichever way the surface happens to run at this cell: a
        road out of a village can head anywhere the terrain allows, so direction
        is read from the neighbouring cells rather than assumed.

        @param surface: Chunk being painted
        @param base: Base colour of the cell
        @param x: Chunk-local left of the cell
        @param y: Chunk-local top of the cell
        @param width: Width of the cell on the chunk
        @param height: Height of the cell on the chunk
        @param col: Mask column of the cell
        @param row: Mask row of the cell
        @param rng: Chunk RNG
        """
        dark = _darker(base, 0.8)
        light = _lighter(base, 1.14)
        for _ in range(max(2, width * height
                           // self.TEXTURE_DENSITY.get(ROAD, 70))):
            px = rng.randrange(x, x + width)
            py = rng.randrange(y, y + height)
            _dot(surface, dark if rng.random() < 0.62 else light, (px, py))
        if self.map.cell_value(col, row) != ROAD:
            return
        west = self.map.cell_value(col - 1, row)
        east = self.map.cell_value(col + 1, row)
        north = self.map.cell_value(col, row - 1)
        south = self.map.cell_value(col, row + 1)
        rut = _with_alpha(dark, 110)
        if (west == ROAD or east == ROAD) and not (north == ROAD
                                                   or south == ROAD):
            pygame.draw.line(surface, rut, (x, y + height // 3),
                             (x + width, y + height // 3), 1)
            pygame.draw.line(surface, rut, (x, y + height * 2 // 3),
                             (x + width, y + height * 2 // 3), 1)
        else:
            pygame.draw.line(surface, rut, (x + width // 3, y),
                             (x + width // 3, y + height), 1)
            pygame.draw.line(surface, rut, (x + width * 2 // 3, y),
                             (x + width * 2 // 3, y + height), 1)

    def _blend_edge(self, surface, value: int, col: int, row: int, left: int,
                    top: int, right: int, bottom: int, chunk_x: int,
                    chunk_y: int, cell: int, rng) -> None:
        """
        Dither a cell's edge into a different neighbouring terrain.

        Hard cell squares make a coastline look like a chessboard.  Scattering a
        few pixels of the neighbour's colour across the shared border costs
        almost nothing and turns the join into something that reads as ground.

        @param surface: Chunk being painted
        @param value: Terrain id of the cell being edged
        @param col: Mask column of the cell
        @param row: Mask row of the cell
        @param left: Chunk-local left edge, already clipped to the chunk
        @param top: Chunk-local top edge, already clipped to the chunk
        @param right: Chunk-local right edge, already clipped to the chunk
        @param bottom: Chunk-local bottom edge, already clipped to the chunk
        @param chunk_x: World x of the chunk's left edge
        @param chunk_y: World y of the chunk's top edge
        @param cell: Mask cell edge in pixels
        @param rng: Chunk RNG
        """
        band = max(2, cell // 3)
        edges = (
            (self.map.cell_value(col + 1, row),
             max(right - band, left), top, right, bottom),
            (self.map.cell_value(col - 1, row),
             left, top, min(left + band, right), bottom),
            (self.map.cell_value(col, row + 1),
             left, max(bottom - band, top), right, bottom),
            (self.map.cell_value(col, row - 1),
             left, top, right, min(top + band, bottom)),
        )
        for other, band_left, band_top, band_right, band_bottom in edges:
            if other == value or band_right <= band_left \
                    or band_bottom <= band_top:
                continue
            tone = self._cell_colour(other, col, row)
            for _ in range(max(1, (band_right - band_left)
                               + (band_bottom - band_top)) // 3):
                _dot(surface, tone,
                     (rng.randrange(band_left, band_right),
                      rng.randrange(band_top, band_bottom)))
        if value in (OCEAN, SHOAL, CLIFF):
            return
        sea = any(self.map.cell_value(col + delta_col, row + delta_row)
                  in (OCEAN, SHOAL) for delta_col, delta_row in
                  ((1, 0), (-1, 0), (0, 1), (0, -1)))
        if not sea:
            return
        foam = config.COLORS['ocean_foam']
        for _ in range(max(1, (right - left) + (bottom - top)) // 6):
            if rng.random() < 0.5:
                point = (rng.randrange(left, right),
                         rng.choice((top, max(top, bottom - 1))))
            else:
                point = (rng.choice((left, max(left, right - 1))),
                         rng.randrange(top, bottom))
            _dot(surface, foam, point)

    # -- chunk cache --------------------------------------------------------
    def surface_at(self, chunk_x: int, chunk_y: int) -> pygame.Surface:
        """
        Return a painted chunk, baking it on first request.

        @param chunk_x: World x of the chunk's left edge
        @param chunk_y: World y of the chunk's top edge
        @returns Cached surface covering that block of ground
        """
        key = (chunk_x, chunk_y)
        surface = self._chunks.get(key)
        if surface is not None:
            return surface
        surface = self.paint_chunk(chunk_x, chunk_y)
        self._chunks[key] = surface
        self._order.append(key)
        limit = max(4, int(config.GROUND_CHUNK_CACHE))
        while len(self._order) > limit:
            self._chunks.pop(self._order.pop(0), None)
        return surface

    def _view(self, screen, camera) -> pygame.Rect:
        """
        World rectangle that needs painting for this frame.

        @param screen: Destination surface, used when there is no camera
        @param camera: The :class:`~forest.Camera` in use, or None
        @returns Rect in world coordinates, clamped to the world
        """
        if camera is not None:
            view = camera.view_rect()
        else:
            size = screen.get_size() if screen is not None else (800, 600)
            view = pygame.Rect(0, 0, size[0], size[1])
        world = pygame.Rect(0, 0, self.map.width, self.map.height)
        return view.clamp(world) if view.width < world.width else view

    def draw(self, screen, camera, time_ms: int = 0) -> None:
        """
        Blit every chunk the viewport can see, then animate the water over them.

        @param screen: Destination surface
        @param camera: The :class:`~forest.Camera` in use, or None
        @param time_ms: Clock value driving the shimmer
        """
        if screen is None:
            return
        view = self._view(screen, camera)
        size = self.chunk
        first_x = max(0, view.left // size) * size
        first_y = max(0, view.top // size) * size
        offset = camera.position if camera is not None else (0, 0)
        last_x = min(view.right, self.map.width)
        last_y = min(view.bottom, self.map.height)
        world_y = first_y
        while world_y < last_y:
            world_x = first_x
            while world_x < last_x:
                surface = self.surface_at(world_x, world_y)
                screen.blit(surface, (world_x - offset[0], world_y - offset[1]))
                world_x += size
            world_y += size
        self._shimmer(screen, camera, view, time_ms)

    def _water_cells(self) -> list:
        """
        World centres of every animated water cell, found once and cached.

        @returns List of ``(x, y, terrain id)`` tuples
        """
        if self._water is None:
            cell = self.map.cell
            found = []
            for row in range(self.map.rows):
                base = row * self.map.cols
                for col in range(self.map.cols):
                    value = self.map.grid[base + col]
                    if value in ANIMATED_TERRAIN:
                        found.append((col * cell + cell // 2,
                                      row * cell + cell // 2, value))
            self._water = found
        return self._water

    def _shimmer(self, screen, camera, view: pygame.Rect,
                 time_ms: int) -> None:
        """
        Draw the travelling sparkle marks that say "this water is moving".

        The marks are placed on a fixed grid of water cells and stepped through
        over time, so the animation is stable frame to frame and costs the same
        whether the viewport holds a pond or the open sea.

        @param screen: Destination surface
        @param camera: The :class:`~forest.Camera` in use, or None
        @param view: World rect on screen this frame
        @param time_ms: Clock value driving the phase of the shimmer
        """
        cells = self._water_cells()
        if not cells:
            return
        total = len(cells)
        budget = min(total, self.SPARKLE_BUDGET)
        phase = (int(time_ms) // 120) % max(1, total)
        offset = camera.position if camera is not None else (0, 0)
        foam = config.COLORS['ocean_foam']
        fresh = config.COLORS['water_foam']
        for step in range(budget):
            x, y, value = cells[(phase + step * max(1, total // budget))
                                % total]
            if not (view.left - 8 <= x <= view.right + 8
                    and view.top - 8 <= y <= view.bottom + 8):
                continue
            wobble = ((x * 7 + y * 13 + phase * 5) % 11) - 5
            tone = foam if value in (OCEAN, SHOAL) else fresh
            pygame.draw.line(screen, tone,
                             (x - offset[0] + wobble, y - offset[1]),
                             (x - offset[0] + wobble + 5, y - offset[1]), 1)
