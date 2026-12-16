"""Measure whether the hero can actually stand close enough to every spot.

Run with ``python tools/dev/_reachcheck.py [seeds]``.

The check key reveals a creature when the hero's *centre* is within
``config.CHECK_RANGE`` of the creature's centre, and the hero's centre can only
be where its whole 40x40 body fits.  A hiding spot is therefore only honest if
some reachable standing position lands inside that radius - "the forest is
connected" is not enough, and neither is the point-sampled flood fill in
``tools/smoke_forest.py``, which ignores the hero's body entirely.

This script rasterises the world at ``CELL`` pixels, marks every cell whose
centre admits the hero's box, flood fills from the spawn point, and then asks
each registered hiding spot how far the nearest reachable standing position is.
"""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "src"))

import pygame  # noqa: E402
import config  # noqa: E402
import creature as creature_module  # noqa: E402
import forest as forest_module  # noqa: E402
import terrain as terrain_module  # noqa: E402

#: Grid resolution in pixels; fine enough to place the 40 px hero accurately.
CELL = 16
#: Seeds to survey.  Enough different worlds to catch the rare bad layout.
SEEDS = tuple(range(1, 13))


def walkable(forest_obj, hero_size, cell=CELL):
    """
    Mark every grid cell whose centre admits the hero's whole body.

    @param forest_obj: World to probe
    @param hero_size: ``(w, h)`` collision box of the hero
    @param cell: Grid resolution in pixels
    @returns ``(cols, rows, bytearray)`` with 1 on standable cells
    """
    cols = max(1, forest_obj.width // cell)
    rows = max(1, forest_obj.height // cell)
    grid = bytearray(cols * rows)
    probe = pygame.Rect(0, 0, int(hero_size[0]), int(hero_size[1]))
    for row in range(rows):
        centre_y = row * cell + cell // 2
        for col in range(cols):
            probe.center = (col * cell + cell // 2, centre_y)
            if not forest_obj.is_blocked(probe):
                grid[row * cols + col] = 1
    return (cols, rows, grid)


def reachable(forest_obj, cols, rows, grid, cell=CELL):
    """
    Flood fill the standable cells reachable from the spawn point.

    @param forest_obj: World the fill runs over
    @param cols: Grid width in cells
    @param rows: Grid height in cells
    @param grid: Standable-cell map from :func:`walkable`
    @param cell: Grid resolution in pixels
    @returns ``(bytearray, start_index)`` with 1 on reachable cells
    """
    spawn = forest_obj.spawn_point
    start = ((max(0, min(rows - 1, int(spawn[1]) // cell)) * cols)
             + max(0, min(cols - 1, int(spawn[0]) // cell)))
    seen = bytearray(cols * rows)
    if not grid[start]:
        # The spawn can legitimately land on a footprint; fall back to the
        # nearest standable cell so the fill is not silently empty.
        best, found = None, -1
        for index in range(len(grid)):
            if not grid[index]:
                continue
            col, row = index % cols, index // cols
            cost = ((col * cell - spawn[0]) ** 2 + (row * cell - spawn[1]) ** 2)
            if best is None or cost < best:
                best, found = cost, index
        if found < 0:
            return (seen, -1)
        start = found
    seen[start] = 1
    queue = [start]
    while queue:
        index = queue.pop()
        col, row = index % cols, index // cols
        for next_col, next_row in ((col - 1, row), (col + 1, row),
                                   (col, row - 1), (col, row + 1)):
            if not (0 <= next_col < cols and 0 <= next_row < rows):
                continue
            step = next_row * cols + next_col
            if seen[step] or not grid[step]:
                continue
            seen[step] = 1
            queue.append(step)
    return (seen, start)


def spot_distance(spot, seen, cols, rows, cell, limit):
    """
    Distance from a hiding spot to the nearest reachable standing position.

    @param spot: Hiding spot being measured
    @param seen: Reachability map from :func:`reachable`
    @param cols: Grid width in cells
    @param rows: Grid height in cells
    @param cell: Grid resolution in pixels
    @param limit: Do not look further than this many pixels
    @returns Distance in pixels, or None when nothing reachable is in range
    """
    point = spot.hide_point
    span = int(limit // cell) + 1
    centre_col = int(point[0]) // cell
    centre_row = int(point[1]) // cell
    best = None
    for row in range(max(0, centre_row - span), min(rows, centre_row + span + 1)):
        for col in range(max(0, centre_col - span), min(cols, centre_col + span + 1)):
            if not seen[row * cols + col]:
                continue
            cost = ((col * cell + cell // 2 - point[0]) ** 2
                    + (row * cell + cell // 2 - point[1]) ** 2)
            if best is None or cost < best:
                best = cost
    return None if best is None else best ** 0.5


def components(cols, rows, grid, cell=CELL):
    """
    Label the connected regions of standable ground.

    Tells apart the two very different failures: one huge region cut off by the
    river (a bridge problem) versus many small pockets walled in by scenery (a
    placement problem.

    @param cols: Grid width in cells
    @param rows: Grid height in cells
    @param grid: Standable-cell map from :func:`walkable`
    @param cell: Grid resolution in pixels
    @returns ``(labels, sizes, boxes)`` - per-cell blob id, blob sizes, and each
        blob's ``(left, right, top, bottom)`` bounding box in pixels
    """
    labels = [0] * (cols * rows)
    sizes = {}
    boxes = {}
    blob = 0
    for index in range(len(grid)):
        if not grid[index] or labels[index]:
            continue
        blob += 1
        labels[index] = blob
        queue = [index]
        count = 0
        first_col = last_col = index % cols
        first_row = last_row = index // cols
        while queue:
            here = queue.pop()
            col, row = here % cols, here // cols
            count += 1
            first_col = min(first_col, col)
            last_col = max(last_col, col)
            first_row = min(first_row, row)
            last_row = max(last_row, row)
            for next_col, next_row in ((col - 1, row), (col + 1, row),
                                       (col, row - 1), (col, row + 1)):
                if not (0 <= next_col < cols and 0 <= next_row < rows):
                    continue
                step = next_row * cols + next_col
                if not grid[step] or labels[step]:
                    continue
                labels[step] = blob
                queue.append(step)
        sizes[blob] = count
        boxes[blob] = (first_col * cell, last_col * cell,
                       first_row * cell, last_row * cell)
    return (labels, sizes, boxes)


def approach_wall(forest_obj, hero_size, x, y, dx, dy, limit=240, step=8):
    """
    Walk the hero's box away from a deck end and name whatever stops it.

    @param forest_obj: World to probe
    @param hero_size: ``(w, h)`` collision box of the hero
    @param x: World x of the deck end being probed
    @param y: World y of the deck end being probed
    @param dx: ``-1`` to probe west, ``1`` to probe east, ``0`` to hold still
    @param dy: ``-1`` to probe north, ``1`` to probe south, ``0`` to hold still
    @param limit: How many pixels to probe before giving up
    @param step: Probe resolution in pixels
    @returns ``(distance, description)``; distance is None when the way stays
        clear for the whole probe
    """
    probe = pygame.Rect(0, 0, int(hero_size[0]), int(hero_size[1]))
    travelled = 0
    while travelled <= limit:
        probe.center = (int(x) + dx * travelled, int(y) + dy * travelled)
        if forest_obj.is_blocked(probe):
            walls = [obj for obj in forest_obj.objects
                     if obj.solid and obj.rect.colliderect(probe)]
            if walls:
                return (travelled, ", ".join("%s %s" % (obj.kind, obj.rect)
                                             for obj in walls[:4]))
            tmap = forest_obj.terrain_map
            if tmap is not None:
                value = tmap.cell_value(tmap.col_of(probe.centerx),
                                        tmap.row_of(probe.centery))
                return (travelled, "the %s under it"
                        % terrain_module.TERRAIN_NAMES[value])
            return (travelled, "something the world will not say")
        travelled += step
    return (None, "")


def unfindable_creatures(forest_obj, reach, count=10, seed=7):
    """
    Hide a real round and ask whether the hero could find every creature.

    This is the property the player actually experiences: not that the forest
    looks connected, but that each creature the manager places can be walked to
    and revealed from somewhere the hero can reach.

    @param forest_obj: World to play a round in
    @param reach: Pixels the check key covers
    @param count: Creatures to hide for the round
    @param seed: Seed for the manager's own draws
    @returns List of creatures with no reachable standing position in range
    """
    manager = creature_module.CreatureManager(forest=forest_obj, count=count,
                                              seed=seed)
    stranded = []
    for critter in manager.creatures:
        near = forest_obj.standing_distance(critter.position, limit=reach * 1.5)
        if near is None or near > reach:
            stranded.append(critter)
    return stranded


def survey(seed, reach):
    """
    Measure every hiding spot in one generated world.

    @param seed: Seed to generate from
    @param reach: Pixels the check key covers
    @returns Dict of counts, per-kind tallies and the worst spot
    """
    started = time.perf_counter()
    forest_obj = forest_module.ForestGenerator(seed).generate_forest()
    gen_ms = (time.perf_counter() - started) * 1000.0
    cols, rows, grid = walkable(forest_obj, config.PLAYER_SIZE)
    seen, start = reachable(forest_obj, cols, rows, grid)
    labels, sizes, boxes = components(cols, rows, grid)
    home = labels[start] if start >= 0 else 0
    decks = []
    for bridge in forest_obj.bridges:
        deck = bridge.rect
        # The deck is asked the hero's own question: can a body stand in the middle
        # of it, and does that spot belong to the same piece of ground the hero
        # starts on?  A deck that fails either is a road that goes nowhere.
        cell = (deck.centery // CELL) * cols + deck.centerx // CELL
        decks.append({"rect": deck,
                      "open": bool(grid[cell]) if 0 <= cell < len(grid) else False,
                      "home": bool(home and 0 <= cell < len(grid)
                                   and labels[cell] == home)})
    by_kind = {}
    unreachable = []
    worst = (0.0, None)
    for spot in forest_obj.hiding_spots:
        distance = spot_distance(spot, seen, cols, rows, CELL, reach + CELL * 2)
        tally = by_kind.setdefault(spot.kind, [0, 0])
        tally[1] += 1
        if distance is not None and distance <= reach:
            tally[0] += 1
            continue
        unreachable.append((spot, distance))
        shown = distance if distance is not None else 9999.0
        if shown > worst[0]:
            worst = (shown, spot)
    critters = unfindable_creatures(forest_obj, reach, seed=seed)
    return {"forest": forest_obj, "gen_ms": gen_ms, "unfindable": len(critters),
            "spots": len(forest_obj.hiding_spots),
            "by_kind": by_kind,
            "unreachable": unreachable, "worst": worst,
            "standable": sum(1 for flag in grid if flag),
            "reached": sum(1 for flag in seen if flag),
            "regions": len(sizes), "home": home, "boxes": boxes,
            "biggest": sorted(((count, blob) for blob, count in sizes.items()),
                              reverse=True)[:3],
            "decks": decks}


def main(argv):
    """
    Survey a batch of worlds and report how many hiding spots are unreachable.

    @param argv: Command line arguments; extra integers override the seed list
    @returns Process exit code (0 when every spot in every world is reachable)
    """
    pygame.init()
    reach = float(config.CHECK_RANGE)
    seeds = tuple(int(arg) for arg in argv) or SEEDS
    print("hero box %dx%d, check range %d px, grid %d px"
          % (config.PLAYER_SIZE[0], config.PLAYER_SIZE[1], reach, CELL))
    kinds = {}
    total_spots = 0
    total_bad = 0
    total_lost = 0
    slowest = 0.0
    for seed in seeds:
        result = survey(seed, reach)
        bad = len(result["unreachable"])
        total_spots += result["spots"]
        total_bad += bad
        detail = "  ".join("%s %d/%d" % (kind, tally[0], tally[1])
                           for kind, tally in sorted(result["by_kind"].items()))
        print("seed %-5d spots %3d  unreachable %2d  unfindable critters %d  "
              "stranded grass %4d cells  gen %3.0f ms  %s"
              % (seed, result["spots"], bad, result["unfindable"],
                 result["standable"] - result["reached"], result["gen_ms"],
                 detail))
        total_lost += result["unfindable"]
        slowest = max(slowest, result["gen_ms"])
        for spot, _distance in result["unreachable"]:
            kinds[spot.kind] = kinds.get(spot.kind, 0) + 1
        if bad:
            shown, spot = result["worst"]
            print("         worst: %s at %s needs %.0f px"
                  % (spot.kind, spot.hide_point, shown))
        regions = ", ".join(
            "%d%s at x%d-%d y%d-%d"
            % (count, "*" if blob == result["home"] else "",
               result["boxes"][blob][0], result["boxes"][blob][1],
               result["boxes"][blob][2], result["boxes"][blob][3])
            for count, blob in result["biggest"])
        decks = result["decks"]
        print("         %d regions (%s)  %d deck(s): %s"
              % (result["regions"], regions, len(decks),
                 ", ".join("%s standable=%s same-region=%s"
                           % (entry["rect"], entry["open"], entry["home"])
                           for entry in decks) or "none"))
        for entry in decks:
            if entry["home"]:
                continue
            deck = entry["rect"]
            if deck.width >= deck.height:
                ends = (("west", deck.left - 4, deck.centery, -1, 0),
                        ("east", deck.right + 4, deck.centery, 1, 0))
            else:
                ends = (("north", deck.centerx, deck.top - 4, 0, -1),
                        ("south", deck.centerx, deck.bottom + 4, 0, 1))
            for label, end_x, end_y, probe_x, probe_y in ends:
                gap, wall = approach_wall(result["forest"], config.PLAYER_SIZE,
                                          end_x, end_y, probe_x, probe_y)
                print("         %s end of deck %s: %s"
                      % (label, deck,
                         "clear" if gap is None
                         else "blocked after %d px by %s" % (gap, wall)))
    print()
    print("surveyed %d worlds, %d hiding spots, %d unreachable (%.1f%%), "
          "%d creature(s) in a live round that cannot be found, "
          "slowest generation %.0f ms"
          % (len(seeds), total_spots, total_bad,
             100.0 * total_bad / max(1, total_spots), total_lost, slowest))
    if kinds:
        print("unreachable by kind: %s"
              % ", ".join("%s %d" % pair for pair in sorted(kinds.items())))
    if total_bad or total_lost:
        verdict = ("%d spot(s) cannot be checked, %d creature(s) cannot be found"
                   % (total_bad, total_lost))
    else:
        verdict = ("every hiding spot is reachable and every hidden creature "
                   "can be found")
    print("RESULT: %s" % verdict)
    return 1 if (total_bad or total_lost) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
