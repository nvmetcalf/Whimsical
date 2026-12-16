"""Measure how wide a river actually is, everywhere along its course.

The generator widens a river as it descends, which is right for a real river and
was wrong here: a source cut one mask cell across is ten pixels of water, a gap
the hero walks across without breaking stride, so every river could be crossed
anywhere and the boat had nothing to do.  This walks each traced course and, at
point after point along it, grows a disc of water until it touches a bank, and
reports the narrowest stretch of water the hero can actually meet.

A short sounding is not believed on its own.  A course can run through a lake, a
point can stand on a shoal, a section can clip a bend, and all three read narrow
while the water is nothing of the kind - which is exactly how this check spent a
while failing islands that had no fault in them.  So every short sounding is taken
again on every bearing, and against a disc the width the river promised: only where
no such disc fits anywhere near that stretch of course is the channel thinner than
promised.  `python tools/dev/_riverwidth_check.py 5` holds every river to the widest
width a river is ever dealt, which is how the check proves the disc still bites.
"""
import math
import os
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "src"))

import config  # noqa: E402
import forest as forest_module  # noqa: E402
import terrain as terrain_module  # noqa: E402

#: Worlds to survey.  Width is a property of the generator, but a layout only
#: turns up a pinch now and then, and "now and then" is the whole problem.
SEEDS = tuple(range(1, 11))


def capture_rivers(seed):
    """
    Build one world, keeping the rivers the generator traced through it.

    Width only means something measured square to a course, so the centreline
    polylines are the thing under test - but the :class:`forest.Forest` that
    comes back does not hold on to them once the ground is painted.  Rather than
    re-derive the drainage and risk measuring a different river than the game
    cut, the carver is asked to hand its own result over as it goes past.

    @param seed: Seed to generate from
    @returns ``(world, rivers)``
    """
    caught = []
    original = terrain_module.TerrainMap.carve_rivers

    def spy(self, rng, count=3, spacing=0, source=None):
        traced = original(self, rng, count=count, spacing=spacing,
                         source=source)
        caught.extend(traced or ())
        return traced

    terrain_module.TerrainMap.carve_rivers = spy
    try:
        world = forest_module.ForestGenerator(seed).generate_forest()
    finally:
        terrain_module.TerrainMap.carve_rivers = original
    return world, caught


def water_value(terrain_map):
    """The mask value that means open water, read off the map itself."""
    value = getattr(terrain_module, "WATER", None)
    if value is not None:
        return value
    return terrain_map.grid[0]      # the corner of every map is sea


def band_width(steps, cell):
    """
    Turn a count of half-cell steps of water into a width in pixels.

    The plus-one is the cell stood on, which the walk never counts.  It is also
    the reason a point that is not water any longer still reports one cell rather
    than nothing, and why a reading of one cell means "there is no water here"
    instead of "the water here is thin".

    @param steps: Half-cell steps of contiguous water found
    @param cell: Mask cell size in pixels
    @returns Width of that band of water, in pixels
    """
    return int(round((steps * 0.5 + 1) * cell))


def on_water(terrain_map, here, water) -> bool:
    """
    Report whether the point a sounding stands on is open water.

    @param terrain_map: Map holding the finished cut mask
    @param here: Point stood on, in world pixels
    @param water: Mask value that means open water
    @returns True when the mask still calls that cell water
    """
    cell = max(1, int(terrain_map.cell))
    index_at = terrain_map.cell_index(int(here[0]) // cell, int(here[1]) // cell)
    return index_at >= 0 and terrain_map.grid[index_at] == water


def span_along(terrain_map, here, over, down, water, cell, reach_cells):
    """
    Count the half-cells of water that run through one point on one bearing.

    @param terrain_map: Map holding the cut mask
    @param here: Point stood on, in world pixels
    @param over: Bearing unit vector x
    @param down: Bearing unit vector y
    @param water: Mask value that means open water
    @param cell: Mask cell size in pixels
    @param reach_cells: How far either side to look before giving up
    @returns Count of half-cell steps of water found in both directions
    """
    count = 0
    for sign in (-1, 1):
        for step in range(1, int(reach_cells * 2) + 1):
            offset = step * cell * 0.5 * sign
            index_at = terrain_map.cell_index(
                int(here[0] + over * offset) // cell,
                int(here[1] + down * offset) // cell)
            if index_at < 0 or terrain_map.grid[index_at] != water:
                break
            count += 1
    return count


def sounding_spans(terrain_map, here, water, reach_cells=60, step_degrees=15):
    """
    Measure the water through one point on every bearing, and report each one.

    One sounding answers one question and a bend lets it answer the wrong one: a
    cross-section thrown off the average direction of the course can run further
    along the water than across it, or fall short of the far bank because the
    channel has already turned away.  Turning through every bearing and taking the
    widest says whether there is a channel at that point at all, and how thin the
    tightest cut through it is, which is more than a single line can say.  Bearings
    are taken over half a turn only, since a line and the same line run backwards
    are the same sounding.

    @param terrain_map: Map holding the cut mask
    @param here: Point stood on, in world pixels
    @param water: Mask value that means open water
    @param reach_cells: How far either side of each bearing to look
    @param step_degrees: Degrees between bearings
    @returns Widths in pixels, one per bearing, widest first
    """
    cell = max(1, int(terrain_map.cell))
    spans = []
    for degree in range(0, 180, max(1, int(step_degrees))):
        angle = math.radians(degree)
        spans.append(band_width(
            span_along(terrain_map, here, math.cos(angle), math.sin(angle),
                       water, cell, reach_cells), cell))
    spans.sort(reverse=True)
    return spans


def course_direction(points, index, reach=6):
    """
    The direction to sound square to, and how far apart it was drawn from.

    A course is a staircase of single-cell steps, and in the headwaters the carver
    stalls: a dozen points land inside one another, the direction they imply is
    noise, and a cross-section thrown off that direction is a random line through
    the water rather than a section across it.  So the gap the direction was drawn
    from comes back with it, and says which soundings mean something and which do
    not.

    @param points: The river's centreline, in world pixels
    @param index: Which centreline point the sounding stands on
    @param reach: How many points either side the direction is taken from
    @returns ``(across, along, window)`` unit vectors and the pixels between the
        two points they were drawn from, or ``(None, None, 0)`` when they coincide
    """
    earlier = points[max(0, int(index) - int(reach))]
    later = points[min(len(points) - 1, int(index) + int(reach))]
    run_x = later[0] - earlier[0]
    run_y = later[1] - earlier[1]
    length = math.hypot(run_x, run_y)
    if not length:
        return None, None, 0
    return -run_y / length, run_x / length, int(round(length))


#: How far along the course to look for a wider stretch before a narrow sounding
#: is believed.  A river promises its width as a rule, not at every grain of its
#: bank, and water the hero can step into two paces later and find knee-deep
#: nowhere is not a channel cut too thin.
PINCH_LOOK = 90


def disc_fits(terrain_map, here, radius, water, spokes=8) -> bool:
    """
    Report whether a disc of this radius rests entirely in water.

    Eight spokes tell a channel from the edge of one at the sizes this check
    cares about, and the mask is cut in whole cells, so anything finer is
    measuring the grid rather than the water.

    @param terrain_map: Map holding the cut mask
    @param here: Centre of the disc, in world pixels
    @param radius: Radius of the disc, in pixels
    @param water: Mask value that means open water
    @param spokes: How many directions to probe from the centre
    @returns True when every spoke lands in water
    """
    cell = max(1, int(terrain_map.cell))
    for spoke in range(max(3, int(spokes))):
        angle = 2.0 * math.pi * spoke / float(max(3, int(spokes)))
        index_at = terrain_map.cell_index(
            int(here[0] + math.cos(angle) * radius) // cell,
            int(here[1] + math.sin(angle) * radius) // cell)
        if index_at < 0 or terrain_map.grid[index_at] != water:
            return False
    return True


def wet_values(water):
    """
    The mask values that are water of any kind, read off the terrain module.

    The check's own soundings want the river's water alone - a river whose breadth
    is measured across shoals is not a river - but asking whether a point stands in
    the sea wants every wet value, because a channel traced along the coast has the
    ocean lying against it under a different number, and mistaking the sea for land
    is how open water came to be reported as a narrow channel.

    @param water: The mask value that means river water
    @returns Set of mask values that a spoke crossing counts as water
    """
    values = {int(water)}
    for name in ("OCEAN", "SHOAL"):
        value = getattr(terrain_module, name, None)
        if isinstance(value, int):
            values.add(value)
    return values


def sea_water(terrain_map, here, water, radius, spokes=16, want=12):
    """
    Report whether water lies all around a point rather than in a band.

    A river is something you cross.  Water runs one way under you and stands on
    neither hand, and land lies in most directions from any point in it.  A bay is
    the opposite shape: water in every direction and the shore off in one corner.
    Counting which of those a sounding stands in costs a handful of mask reads and
    needs no idea where the channel was meant to run, which matters when the course
    was traced along a shore in the first place and the section across it measures
    two headlands rather than a river.

    @param terrain_map: Map holding the finished cut mask
    @param here: Point stood on, in world pixels
    @param water: Mask values that count as water, from `wet_values`
    @param radius: How far to feel for land in each direction
    @param spokes: How many directions to feel
    @param want: How many of them must be water to count as open sea
    @returns True when water lies in most directions from the point
    """
    cell = max(1, int(terrain_map.cell))
    wet = 0
    for spoke in range(max(4, int(spokes))):
        angle = 2.0 * math.pi * spoke / float(max(4, int(spokes)))
        index_at = terrain_map.cell_index(
            int(here[0] + math.cos(angle) * radius) // cell,
            int(here[1] + math.sin(angle) * radius) // cell)
        if index_at >= 0 and terrain_map.grid[index_at] in water:
            wet += 1
    return wet >= int(want)


def wide_water(terrain_map, points, index, water, needed, look=PINCH_LOOK):
    """
    Find water as wide as the river promised, at or near one point on its course.

    A single narrow sounding can mean a hundred honest things - the point standing
    on a shoal, the course running through a lake, a bend the section clipped - and
    one dishonest thing: water narrower than it was promised.  A disc of the
    promised width tells them apart, because the hero meets a river by walking up
    to it rather than by standing at one dot on a drawn centreline.  If such a disc
    fits anywhere along a stretch of the course either side, the river was as broad
    as promised there and this sounding was noise; only where none fits anywhere
    near has a channel been cut too thin to cross.

    @param terrain_map: Map holding the finished cut mask
    @param points: The river's centreline, in world pixels
    @param index: Which centreline point the sounding stands on
    @param water: Mask value that means open water
    @param needed: The width the river promised, in pixels
    @param look: How far along the course to search for wider water
    @returns The point that had the wider water, or None when none was found
    """
    cell = max(1, int(terrain_map.cell))
    radius = max(1, (int(needed) - cell) // 2)
    span = max(1, int(look) // cell)
    first = max(0, int(index) - span)
    last = min(len(points) - 1, int(index) + span)
    for other in range(first, last + 1):
        if disc_fits(terrain_map, points[other], radius, water):
            return other
    return None


def channel_width(terrain_map, points, index, water, reach_cells=60):
    """
    Measure the river across at one point on its course.

    The direction to measure square to is taken from points well apart along the
    course rather than from the two neighbours of the point under test.  A
    downhill walk is a staircase of single-cell steps, so the turn implied by two
    neighbours is nearer to guesswork than to geometry, and a cross-section set
    up on that guess reports a pinch at a bend that has nothing wrong with it.
    The width itself is read at half cells: the mask is cut in whole cells, and
    measuring it in whole cells again reports the grid rather than the river.

    @param terrain_map: Map holding the cut mask
    @param points: The river's centreline, in world pixels
    @param index: Which centreline point to stand on
    @param water: Mask value that means open water
    @param reach_cells: How far either side to look before giving up
    @returns Width of the water band across the flow, in pixels
    """
    cell = max(1, int(terrain_map.cell))
    here = points[index]
    over, down, _window = course_direction(points, index)
    if over is None:
        return 0
    return band_width(span_along(terrain_map, here, over, down, water, cell,
                                 reach_cells), cell)


def main():
    low, high = getattr(config, "RIVER_WIDTH_BODIES_RANGE", (2, 5))
    bodies = max(1, int(getattr(config, "RIVER_MIN_WIDTH_BODIES", 3)))
    if len(sys.argv) > 1:
        # Hold every river to a width of the caller's choosing, which is how the
        # check proves the disc test still bites rather than excusing everything:
        # at five bodies, the widest a river is ever dealt, real channels fail.
        bodies = max(1, int(sys.argv[1]))
    needed = bodies * int(config.PLAYER_SIZE[0])
    # How far a sounding feels for land before it decides it is standing in a bay
    # rather than a river: two hero bodies, which is well inside the narrowest
    # channel a river is ever dealt and so cannot mistake one for the other.
    sea_radius = 2 * int(config.PLAYER_SIZE[0])
    print("rivers are dealt a width between %d and %d bodies, so none may be "
          "under %d px (%d bodies of %d px)"
          % (low, high, needed, bodies, int(config.PLAYER_SIZE[0])))
    problems = []
    measured = 0
    # What a short sounding turns out to be when it is sounded again on every
    # bearing: ground the mask has since drained from under the course, a section
    # that clipped a bend instead of crossing the channel, or water that really is
    # as thin as the one line said it was.  Only the last is a generator fault.
    causes = {"broad": 0, "dry": 0, "room": 0, "thin": 0}
    for seed in SEEDS:
        world, rivers = capture_rivers(seed)
        terrain_map = world.terrain_map
        if not rivers:
            print("  seed %2d: no rivers cut on this island" % seed)
            continue
        water = water_value(terrain_map)
        wet = wet_values(water)
        worst = None
        thin_here = 0
        for river in rivers:
            points = river.get("points") or ()
            if len(points) < 4:
                continue
            samples = []
            # Neither end of a course can be trusted to be river: the head can be
            # traced out in a bay and the tail runs into the sea, and the disc and
            # bearing tests below decide what is a channel rather than guessing at
            # which end of the point list the carver wrote first.
            for index in range(4, max(4, len(points) - 10), 3):
                samples.append((channel_width(terrain_map, points, index,
                                              water), index))
            if not samples:
                continue
            measured += len(samples)
            for width, index in samples:
                if width >= needed:
                    continue
                here = points[index]
                spans = sounding_spans(terrain_map, here, water)
                middle = spans[len(spans) // 2]
                if sea_water(terrain_map, here, wet, sea_radius):
                    causes["broad"] += 1
                    cause = ("water lies in most directions for %d px, so the "
                             "course is standing in a bay or the sea, where a "
                             "river has no width to sound" % sea_radius)
                elif not on_water(terrain_map, here, water):
                    causes["dry"] += 1
                    cause = "the course is not standing on water any more"
                else:
                    room = wide_water(terrain_map, points, index, water, needed)
                    if room is not None:
                        causes["room"] += 1
                        cause = ("%d px of water on half of all bearings, and "
                                 "water as wide as promised %d point(s) along the "
                                 "course, so the channel is not thin here"
                                 % (middle, abs(room - index)))
                    else:
                        causes["thin"] += 1
                        thin_here += 1
                        cause = ("no disc %d px across fits within %d px of the "
                                 "course, and half of all bearings find no more "
                                 "than %d px, so this channel is thinner than "
                                 "promised" % (needed, PINCH_LOOK, middle))
                print("    seed %2d point %4d: sounds %d px; %s"
                      % (seed, index, width, cause))
            narrowest = min(samples)
            if worst is None or narrowest < worst:
                worst = narrowest
        print("  seed %2d: %d rivers, %d cells/mask, narrowest channel %s px"
              % (seed, len(rivers), terrain_map.cell,
                 worst[0] if worst is not None else "n/a"))
        if thin_here:
            problems.append("seed %d: %d stretch(es) of channel cut thinner than "
                            "%d px" % (seed, thin_here, needed))
    if not measured:
        problems.append("no river channel was measured at all")
    print("\n%d soundings taken across %d seeds"
          % (measured, len(SEEDS)))
    print("soundings under %d px: %d were sea or bay, %d were drained ground, "
          "%d were wide water the sounding had missed, %d were channels cut too "
          "thin"
          % (needed, causes["broad"], causes["dry"], causes["room"],
             causes["thin"]))
    print("PROBLEMS:", problems if problems else "none")
    print("RESULT:", "PASS" if not problems else "FAIL")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
