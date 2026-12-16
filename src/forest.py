"""
WHIMSICAL FOREST - Forest Generation Module

Procedural world builder described by the "Forest Generation System" section of
``macro_architecture.md``: a scrollable forest larger than the viewport, laid
out with a seeded RNG so a run can be replayed exactly.

Layout rules implemented here (from the design document):

* minimum spacing of :data:`config.MIN_OBJECT_SPACING` pixels between objects,
* trees randomly distributed but never on the road or in the water,
* boulders in clusters of two to four, kept clear of the player spawn,
* one river that crosses the whole forest, plus one road,
* a bridge placed where the walking path meets the river,
* creature hiding spots inside trees, under boulders, under the bridge and in
  the river (water species only).

Public surface:
    :class:`TerrainObject`   - one placed object with sprite, collision, hide
    :class:`Forest`          - the generated world (``as_dict()`` matches the
                               documented ``generate_forest`` contract)
    :class:`ForestGenerator` - builder exposing ``generate_forest(w, h)``
    :class:`Camera`          - viewport that follows the hero through the world
"""
import math
import random

import pygame

import config
import logging_config
import sprites
import terrain
import village

_logger = logging_config.get_logger("forest")

#: Kinds that stop the hero from walking through them, and that the renderer
#: interleaves with the hero and the creatures by the depth of their feet.  The
#: vessel at the end of the island belongs on this list: a hero walks up to the
#: boat or walks round the plane, and neither is something to be passed through.
SOLID_KINDS = ("tree", "boulder", "house", "prop", "boat", "plane")
#: Kinds a creature may be concealed in, weighted by abundance.
HIDING_WEIGHTS = {"tree": 6, "boulder": 3, "bridge": 2, "river": 2}

#: Ground pixels drained by one river.  Rivers are a function of how much land
#: there is to drain, not of how many the player would like: an island twice the
#: size needs twice the drainage or every valley runs dry in the same place.
#:
#: This had to grow when :data:`config.RIVER_MIN_WIDTH_BODIES` was introduced,
#: because a river is not only drainage, it is a wall - and the wall has two
#: dimensions.  Channels used to pinch to a single mask cell, which drained a
#: quarter of the ground a channel now drains and separated the hero from
#: approximately nothing.  Holding the same number of rivers at the new width
#: cut the island into pieces the hero could roam around the edge of and nowehere
#: else, so the count came down by about the same factor the width went up: the
#: island keeps roughly the share of its surface under water that it used to, and
#: keeps roughly the share that used to be walkable.
RIVER_DENSITY_AREA = 1150000
#: Ground pixels per pond or lake.
LAKE_DENSITY_AREA = 460000
#: Inclusive range of rivers any island gets, however small or large.  See
#: :data:`RIVER_DENSITY_AREA` for why this no longer runs to half a dozen.
RIVERS_RANGE = (1, 3)
#: Inclusive range of standing-water bodies any island gets.
LAKES_RANGE = (2, 7)
#: Typical lake radius as a fraction of the world's shorter axis.  A pond is half
#: this and a lake twice it, so one call gives a world a mix of both.  Kept small:
#: standing water is meant to be a feature you walk up to, not something the map
#: has to go round.
LAKE_RADIUS_FRACTION = 0.020
#: Ground pixels that carry one upland.
MOUNTAIN_DENSITY_AREA = 420000
#: Inclusive range of uplands any island gets.
MOUNTAINS_RANGE = (1, 5)

# ---------------------------------------------------------------------------
# The way off the island
# ---------------------------------------------------------------------------
#: The sea, as a jetty cares about it: deep water and the wet sand the tide
#: leaves are both water the piles have to stand in.
SEA_TERRAIN = (terrain.OCEAN, terrain.SHOAL)
#: The four bearings a jetty can be driven out on, as ``(name, dx, dy)``.  A
#: pier is painted running east and turned through a right angle rather than
#: drawn on an arbitrary bearing, because a rotated sprite has a bounding box
#: and a walkable deck does not: on a diagonal the deck would be a diamond the
#: hero's square body could not be carried across.
PIER_BEARINGS = (("east", 1, 0), ("west", -1, 0), ("south", 0, 1),
                 ("north", 0, -1))
#: Candidate sites tried for one kind of departure before the generator gives up
#: on it and falls back to the other kind.  The candidates handed over to this loop
#: have already been proved walkable by the siting pass itself, so the list is short
#: and the first entry usually stands; the number is generous rather than tight
#: because the alternative is an island the hero is stranded on, and because the
#: list is ordered farthest-first, which puts the sites most likely to sit behind a
#: gorge at the front.
DEPARTURE_TRIES = 48
#: Share of an airfield's ground that may be wet or steep and still be handed a
#: strip.  A runway is metalled, so a ditch gets banked over rather than avoided,
#: but ground that is mostly fen is not a site, it is a bog with an ambition.
AIRFIELD_TOLERANCE = 0.12
#: How many times a walled-in departure is pulled up and stood again before the
#: island is given up on.  Each attempt re-sites against the planted island rather
#: than the bare ground the vessel was first stood on, so two is plenty: the first
#: failure says the canopy closed a clearing, the second says the coast itself has
#: nowhere to put a boat, and a third attempt would only be hoping for luck.
DEPARTURE_RELOCATIONS = 2


def land_area(terrain_map) -> float:
    """
    Dry ground an island offers, in square pixels, straight from its height field.

    This cannot be read off the terrain ids, because drainage is cut before any
    terrain id exists - the mask is still all ocean while the rivers are being
    traced into it.  Elevation is the one thing that is always meaningful.

    @param terrain_map: The :class:`terrain.TerrainMap` being built
    @returns Area of ground at or above sea level, in square pixels
    """
    sea = terrain_map.sea_level
    dry = sum(1 for height in terrain_map.elevation if height >= sea)
    return dry * float(terrain_map.cell * terrain_map.cell)


def build_drainage(rng, terrain_map, uplands=()):
    """
    Cut an island's rivers and standing water, scaled to how much land there is.

    The terrain module knows *how* to trace a river downhill and *how* to scoop a
    lake; this decides *how many* the world needs, which is a design question
    rather than a grid one.  Both counts follow the dry area, and the river count
    is floored at one per upland, because a mountain with nothing running off it
    looks painted on rather than weathered.

    @param rng: :class:`random.Random` the world is being built from
    @param terrain_map: The :class:`terrain.TerrainMap` to carve into
    @param uplands: Uplands raised by :meth:`terrain.TerrainMap.add_mountains`
    @returns ``(rivers, lakes)`` lists of the features actually cut
    """
    area = land_area(terrain_map)
    rivers = int(round(area / float(RIVER_DENSITY_AREA)))
    rivers = max(RIVERS_RANGE[0], min(RIVERS_RANGE[1], rivers))
    rivers = max(rivers, len(uplands or ()))
    lakes = int(round(area / float(LAKE_DENSITY_AREA)))
    lakes = max(LAKES_RANGE[0], min(LAKES_RANGE[1], lakes))
    traced = terrain_map.carve_rivers(rng, count=rivers)
    pools = terrain_map.carve_lakes(rng, count=lakes,
                                    radius=LAKE_RADIUS_FRACTION)
    _logger.debug("Drainage: %d rivers, %d lakes over %d px of land",
                  len(traced), len(pools), int(area))
    return traced, pools


def build_geography(rng, terrain_map) -> dict:
    """
    Raise an island, give it uplands, and drain it.

    The order of these five steps is the whole design, so they live together in one
    function rather than being spread across the caller:

    1. the island is raised from the sea as a height field,
    2. the height field is relaxed, because raw noise is spiky and a spiky field
       gives a coastline like a saw and a drainage like a scribble,
    3. uplands are pushed up, which is what gives the interior ground high enough to
       be rock and slopes steep enough to be cliff,
    4. the hollows left behind are filled, so that every cell on the island has a
       strictly lower neighbour and water can always find the sea,
    5. rivers are traced downhill and lakes scooped into the hollows they leave,
       and only then is the terrain derived - so water is carved into the ground
       rather than painted over it, and the derived ids never overwrite it.

    @param rng: :class:`random.Random` the world is being built from
    @param terrain_map: The :class:`terrain.TerrainMap` to fill in
    @returns Dict of ``coast``, ``uplands``, ``rivers`` and ``lakes``
    """
    coast = terrain_map.flood_island(rng)
    terrain_map.smooth_elevation(1)
    area = land_area(terrain_map)
    peaks = int(round(area / float(MOUNTAIN_DENSITY_AREA)))
    peaks = max(MOUNTAINS_RANGE[0], min(MOUNTAINS_RANGE[1], peaks))
    uplands = terrain_map.add_mountains(rng, count=peaks)
    terrain_map.fill_depressions()
    rivers, lakes = build_drainage(rng, terrain_map, uplands)
    terrain_map.derive_terrain(rng, coast=coast)
    _logger.debug("Geography: %d uplands, %d rivers, %d lakes",
                  len(uplands), len(rivers), len(lakes))
    return {"coast": coast, "uplands": uplands, "rivers": rivers,
            "lakes": lakes}


class Village(object):
    """
    One settled hamlet: where it stands, what kind it is, what is built on it.

    A village is deliberately a thin record.  It knows where its green is and what
    stands on the ground around it, and nothing at all about how to draw any of that
    or how the hero walks through it - the art lives in :mod:`village`, and this is
    the list of facts in between.

    @ivar x: World x of the village green
    @ivar y: World y of the village green
    @ivar style: Key of :data:`village.VILLAGE_STYLES` the place is built in
    @ivar radius: Radius of the ground the village owns, in pixels
    @ivar buildings: Layout dicts from :func:`village.layout_village`
    @ivar villagers: One dict per villager wandering the place
    @ivar spawn_point: ``(x, y)`` the hero is dropped at on arrival
    """

    def __init__(self, x, y, style: str, radius: int, buildings=(),
                 villagers=(), spawn_point=None):
        """
        Record one village.

        @param x: World x of the green
        @param y: World y of the green
        @param style: Village style name
        @param radius: Radius of the village's ground in pixels
        @param buildings: Layout dicts of houses and props
        @param villagers: Villager descriptors
        @param spawn_point: ``(x, y)`` arrival point, default the green's edge
        """
        self.x = int(x)
        self.y = int(y)
        self.style = str(style)
        self.radius = int(radius)
        self.buildings = list(buildings)
        self.villagers = list(villagers)
        #: Roads that leave this village, as :class:`Track` instances.
        self.tracks = []
        self.spawn_point = tuple(spawn_point) if spawn_point else (self.x,
                                                                   self.y)

    @property
    def houses(self) -> list:
        """
        The buildings that are houses rather than props.

        @returns Layout dicts whose ``kind`` is ``"house"``
        """
        return [item for item in self.buildings if item.get("kind") == "house"]

    @property
    def props(self) -> list:
        """
        The fittings and clutter of the green.

        @returns Layout dicts whose ``kind`` is ``"prop"``
        """
        return [item for item in self.buildings if item.get("kind") == "prop"]

    def as_dict(self) -> dict:
        """
        The village as plain data, for saving and for the preview tool.

        Every building's footprint is a :class:`pygame.Rect`, which is a C structure
        and not something a save file or a JSON dump can hold.  Flattening it to
        ``[x, y, w, h]`` is the difference between this being a way to store a village
        and this being a function that looks like one and raises :class:`TypeError`
        the first time anyone tries it.

        @returns Dict of the village's position, style and contents, with footprints
            as four-number lists
        """
        return {"x": self.x, "y": self.y, "style": self.style,
                "radius": self.radius,
                "buildings": [dict(item, rect=list(item["rect"]))
                              for item in self.buildings],
                "villagers": self.villagers, "spawn_point": self.spawn_point}

    def __repr__(self) -> str:
        """
        @returns Readable summary of the village and its size
        """
        return "<Village %s at %d,%d (%d houses)>" % (self.style, self.x,
                                                      self.y, len(self.houses))


class Track(object):
    """
    One road between two villages, and the water it has to get over.

    @ivar points: Routed ``(x, y)`` world points, in walking order
    @ivar start: Index of the village the road leaves from
    @ivar goal: Index of the village the road arrives at
    @ivar bridges: One dict per crossing, each with ``x``, ``y``,
        ``orientation``, ``width`` and ``length``
    """

    def __init__(self, points=(), start: int = -1, goal: int = -1):
        """
        Record one road.

        @param points: Routed ``(x, y)`` world points
        @param start: Index of the village at the near end
        @param goal: Index of the village at the far end
        """
        self.points = [(int(point[0]), int(point[1])) for point in points]
        self.start = int(start)
        self.goal = int(goal)
        self.bridges = []

    @property
    def length(self) -> float:
        """
        Walking distance of the road in world pixels.

        @returns Sum of the straight stretches between routed points
        """
        total = 0.0
        for (x_one, y_one), (x_two, y_two) in zip(self.points, self.points[1:]):
            total += math.hypot(x_two - x_one, y_two - y_one)
        return total

    def __repr__(self) -> str:
        """
        @returns Readable summary of the road's length and crossings
        """
        return "<Track %d->%d %.0f px, %d bridges>" % (self.start, self.goal,
                                                       self.length,
                                                       len(self.bridges))


class Departure(object):
    """
    The one place an island can be left from, and the vessel waiting there.

    Island hopping used to be a button on a card: the search ended, the button
    was pressed, and the next island arrived without the hero ever having to
    find their way back to the sea.  A departure is now a *place* - a jetty with
    a boat tied to it, or a strip of metalled ground with a plane on it - so the
    last act of an island is an errand, and the crew have something to say to a
    hero who turns up before the search is over.

    @ivar kind: ``"harbour"`` or ``"airfield"``
    @ivar vessel: The :class:`TerrainObject` the hero has to walk up to
    @ivar decks: Rects that carry a body over the water or across the apron
    @ivar board_point: ``(x, y)`` the hero stands on to be at the gangway
    @ivar clear: Box kept free of scenery and of hiding spots
    @ivar objects: Every object that was stood up to make this place, so a site
        that turns out not to work can be taken back out of the world again
    """

    def __init__(self, kind: str, vessel, decks=(), board_point=None,
                 clear=None, objects=()):
        """
        Build a departure record.

        @param kind: ``"harbour"`` or ``"airfield"``
        @param vessel: The boat or plane object the hero interacts with
        @param decks: Rects a body may be carried across water on
        @param board_point: ``(x, y)`` the hero has to reach, defaulting to the
            vessel's own centre
        @param clear: Box to keep clear of scenery, defaulting to the vessel
        @param objects: Objects placed for this departure, for unwinding
        """
        self.kind = str(kind)
        self.vessel = vessel
        self.decks = [pygame.Rect(rect) for rect in (decks or ())]
        self.board_point = (tuple(board_point) if board_point
                            else (vessel.rect.centerx, vessel.rect.centery))
        self.clear = pygame.Rect(clear) if clear is not None \
            else pygame.Rect(vessel.rect)
        self.objects = list(objects)

    @property
    def words(self) -> dict:
        """The wording this kind of departure is talked about in."""
        return config.DEPARTURE_SITES.get(
            self.kind, config.DEPARTURE_SITES["harbour"])

    @property
    def site_name(self) -> str:
        """``"harbour"`` or ``"airfield"``."""
        return self.words["site"]

    @property
    def vessel_name(self) -> str:
        """``"boat"`` or ``"plane"``."""
        return self.words["vessel"]

    @property
    def board_word(self) -> str:
        """The verb the prompt uses: "Board", "Climb into"."""
        return self.words["board"]

    @property
    def leave_word(self) -> str:
        """The verb the crew refuse with: "sail", "fly"."""
        return self.words["leave"]

    def board_box(self, reach: int = None) -> pygame.Rect:
        """
        The box a hero inside is standing at the vessel's gangway.

        @param reach: Radius of the box, default :data:`config.BOARD_RANGE`
        @returns :class:`pygame.Rect` centred on :attr:`board_point`
        """
        reach = int(config.BOARD_RANGE if reach is None else reach)
        box = pygame.Rect(0, 0, max(8, reach * 2), max(8, reach * 2))
        box.center = (int(self.board_point[0]), int(self.board_point[1]))
        return box

    def near(self, point, reach: int = None) -> bool:
        """
        Report whether ``(x, y)`` is standing at the gangway.

        @param point: ``(x, y)`` to test, usually the hero's own centre
        @param reach: Radius to allow, default :data:`config.BOARD_RANGE`
        @returns True when the point is inside :meth:`board_box`
        """
        try:
            return self.board_box(reach).collidepoint(int(point[0]),
                                                      int(point[1]))
        except (TypeError, ValueError):
            return False

    def distance_from(self, point) -> float:
        """
        How far ``(x, y)`` is from the gangway, in world pixels.

        @param point: ``(x, y)`` to measure from
        @returns Distance in pixels
        """
        return math.hypot(self.board_point[0] - point[0],
                          self.board_point[1] - point[1])

    def as_dict(self) -> dict:
        """
        Describe the departure for a tool or a log line.

        @returns Dict of kind, vessel kind, gangway point and clear box
        """
        return {
            'kind': self.kind,
            'vessel': self.vessel.kind if self.vessel is not None else None,
            'board_point': (int(self.board_point[0]), int(self.board_point[1])),
            'clear': tuple(self.clear),
            'decks': len(self.decks),
        }

    def __repr__(self):
        """Debug representation showing the kind and the gangway point."""
        return "<Departure %s at %d,%d>" % (self.kind, self.board_point[0],
                                            self.board_point[1])


def village_count(width: int, height: int) -> int:
    """
    How many villages a world of this size can feed.

    The answer is deliberately not "as many as fit".  A village needs ground its own
    people have cleared and a neighbour it can trade with, so the count follows the
    dry area rather than the map's ambition: a handful of villages on a large island
    reads as a settled country with room to spare, while forty reads as a housing
    development with a coastline attached.

    @param width: World width in pixels
    @param height: World height in pixels
    @returns Village count, clamped between :data:`config.MIN_VILLAGES` and
        :data:`config.MAX_VILLAGES`
    """
    area = max(1, int(width) * int(height))
    extra = area // max(1, int(config.VILLAGE_DENSITY_AREA))
    return max(config.MIN_VILLAGES,
               min(config.MAX_VILLAGES, config.MIN_VILLAGES + int(extra)))


def _water_near(terrain_map, col: int, row: int, reach: int) -> tuple:
    """
    Count the two kinds of water within reach of a site.

    Fresh and salt are counted separately because they make two different villages.
    A settlement with the sea at its door is a fishing village, with boats dragged up
    and nets over a frame; one with a river running past is a village with a mill, a
    trough and a ford.  A site with both is a real port, and the generator should say
    so rather than pick one of the two at random.

    @param terrain_map: The map being settled
    @param col: Site column
    @param row: Site row
    @param reach: Cells to look out in every direction
    @returns ``(fresh, salt)`` counts of river and sea cells within reach
    """
    fresh = salt = 0
    for row_step in range(-reach, reach + 1):
        for col_step in range(-reach, reach + 1):
            index = terrain_map.cell_index(col + col_step, row + row_step)
            if index < 0:
                continue
            value = terrain_map.grid[index]
            if value == terrain.WATER:
                fresh += 1
            elif value in (terrain.OCEAN, terrain.SHOAL):
                salt += 1
    return fresh, salt


#: Fresh-water cells within a village's reach that make a water wheel worth building.
#: Fewer than this and the stream is a drain: a mill needs a run of water the length
#: of its own wheel, not a puddle the width of one.
MILL_WATER_CELLS = 6
#: Ground gradient, in elevation steps per cell, that counts as a falling stream
#: rather than a standing one.  A mill is built where the ground drops; on level
#: ground the wheel has nothing to turn it.
MILL_FALL = 3
#: Sea cells within a village's reach that make it a place boats are kept.  This is
#: measured as a count rather than a yes-or-no so that a village at the head of a
#: narrow inlet, which has a great deal of shore near it and no harbour at all, does
#: not automatically become a port.
PORT_SALT_CELLS = 12
#: Elevation above the sea line that counts as upland rather than low country, and
#: therefore as the kind of ground that keeps sheep rather than grows corn.
UPLAND_HEIGHT = 60


def choose_style(rng, terrain_map, site: dict) -> str:
    """
    Decide what kind of village a site deserves, from the country around it.

    The style is not drawn from a hat.  Roof shape, wall colour and what sits on the
    green all follow from how a place makes its living, and how a place makes its
    living follows from its ground: a mill needs a falling stream, a fishing village
    needs water deep enough to land a boat on, a highland steading needs dry firm
    ground well away from both.  Rolling the style instead would put a mill on a
    hilltop with no water within a day's walk, which is exactly the sort of thing a
    procedural map gets wrong.

    @param rng: :class:`random.Random` the world is being built from
    @param terrain_map: The map being settled
    @param site: Site dict from :meth:`terrain.TerrainMap.site_villages`
    @returns A key of :data:`village.VILLAGE_STYLES`
    """
    reach = max(3, int(round(site["radius"] / float(terrain_map.cell))))
    fresh, salt = _water_near(terrain_map, site["col"], site["row"], reach)
    index = terrain_map.cell_index(site["col"], site["row"])
    height = terrain_map.elevation[index]
    rising = terrain_map.slope_at(site["col"], site["row"]) >= MILL_FALL
    # Where the ground does not decide, the roll does, so two villages standing on
    # very similar land do not come out of the same mould.
    whim = rng.random()
    if fresh >= MILL_WATER_CELLS and rising:
        return "mill"
    if salt >= PORT_SALT_CELLS and salt > fresh:
        return "fisher" if whim < 0.8 else "farmer"
    if height > terrain_map.sea_level + UPLAND_HEIGHT or whim < 0.15:
        return "highland"
    return "farmer" if whim < 0.75 else "mill"


def _mst_edges(points) -> list:
    """
    The cheapest set of road links that leaves every village reachable.

    Roads are laid as a spanning tree rather than a mesh.  A mesh of every village to
    every neighbour is what a motorway network looks like, and it is not what a map of
    a pre-industrial country looks like: real track networks are sparse, they have dead
    ends, and getting from one village to another is often a detour through a third.
    The minimum spanning tree gives exactly that shape and nothing else does.

    @param points: Sequence of ``(x, y)`` village centres
    @returns List of ``(from_index, to_index)`` pairs, in the order they were joined
    """
    count = len(points)
    if count < 2:
        return []
    joined = [0]
    pending = list(range(1, count))
    edges = []
    while pending:
        best = None
        for start in joined:
            for end in pending:
                delta_x = points[start][0] - points[end][0]
                delta_y = points[start][1] - points[end][1]
                reach = delta_x * delta_x + delta_y * delta_y
                if best is None or reach < best[0]:
                    best = (reach, start, end)
        edges.append((best[1], best[2]))
        joined.append(best[2])
        pending.remove(best[2])
    return edges


def _wet_reach(terrain_map, middle, bearing, corridor: int,
               limit_cells: int = 14) -> tuple:
    """
    How far the wet ground reaches either side of a crossing point.

    The route that meets the water is a line of points a pace or two apart, and the
    stretch of it that stands in water is what a crossing is recorded from - but a
    channel the road meets at an angle, or a pool that bulges out beside the ford, is
    wet a great deal further than the route's own points think it is.  Measuring the
    water along the road's own bearing is what lets the deck land on dry ground at
    both ends instead of stopping a pace short of one of them, which is the failure
    the hero feels: it walks out on to the planks, finds air at the far end, and has
    to come back the way it came with nothing to tell anybody why.

    The reach is measured across the whole width the deck will be walked on rather
    than along its centre line alone, because the hero is a body and not a line: a
    channel that tucks itself under the walker's south shoulder as it crosses is
    enough to stop it dead, however dry the planks are beneath its feet.

    @param terrain_map: The map the road is laid on
    @param middle: ``(x, y)`` world point in the middle of the wet stretch
    @param bearing: ``(dx, dy)`` direction the road crosses the water
    @param corridor: Width in pixels of the walking surface being bridged
    @param limit_cells: How many cells out to look for dry ground either side
    @returns ``(back, forward)`` signed distances in pixels from *middle* to the
        first dry ground behind and ahead of it along *bearing*
    """
    cell = terrain_map.cell
    length = math.hypot(float(bearing[0]), float(bearing[1]))
    if not length:
        return (0.0, 0.0)
    unit_x = float(bearing[0]) / length
    unit_y = float(bearing[1]) / length
    # The perpendicular of the crossing is the direction the deck's planks run.
    side_x, side_y = -unit_y, unit_x
    half = max(float(config.PLAYER_SIZE[0]), float(corridor)) * 0.5
    furthest = max(float(limit_cells) * cell, half + cell)
    back = forward = 0.0
    for offset in (-half, -half * 0.5, 0.0, half * 0.5, half):
        origin_x = middle[0] + side_x * offset
        origin_y = middle[1] + side_y * offset
        for sign in (-1.0, 1.0):
            wet = 0.0
            for step in range(1, int(furthest / (cell * 0.5)) + 2):
                distance = step * cell * 0.5
                x = int(origin_x + unit_x * sign * distance)
                y = int(origin_y + unit_y * sign * distance)
                index = terrain_map.cell_index(terrain_map.col_of(x),
                                               terrain_map.row_of(y))
                if index < 0 or terrain_map.grid[index] != terrain.WATER:
                    break
                wet = distance
            if sign < 0.0:
                back = min(back, -wet)
            else:
                forward = max(forward, wet)
    return (back, forward)


#: How far from the end of a bridge deck, in terrain cells, the water must be free
#: of dry ground.  A deck is only a crossing while the channel under it is the only
#: way over: a shingle bar, a spit, or the opposite bank of a strait the hero could
#: step across, all leave dry footing within a few paces of the deck - and a bridge
#: built where the hero could have walked round it is scenery with a name on it.
BRIDGE_END_TILES = 5


def _deck_clear(terrain_map, centre, direction, water_span) -> bool:
    """
    Ask whether a deck would stand on water, with nothing to walk round it by.

    Two things make a bridge worth building.  It must cross water that is actually
    an obstacle: a strait narrower than the hero's own standing room plus a turn is
    crossed by stepping over it, and a deck laid there is a bridge over nothing.
    And the water it crosses must be unbroken - the far bank of a narrow channel, or
    a shingle bar running through a wide one, both leave dry footing within a few
    paces of either end, which is the ground the hero would walk round the deck on.

    The land at either end is allowed, and expected: *water_span* is the wet ground
    between the two banks, measured by :func:`_wet_reach`, and the deck is laid a
    cell longer at each end than that so it lands.  What is looked for is therefore
    walked out from each bank over the water, in a fan, and any ground found there
    is ground the hero would use instead of the planks.

    @param terrain_map: The map the deck would be laid on
    @param centre: ``(x, y)`` world point at the middle of the water being crossed
    @param direction: ``(dx, dy)`` bearing the deck runs, along the road
    @param water_span: Wet ground between the two banks, in world pixels
    @returns True when the water is wide enough to stop the hero and unbroken
    """
    cell = max(1, int(terrain_map.cell))
    run = math.hypot(float(direction[0]), float(direction[1]))
    reach = BRIDGE_END_TILES * cell
    if not run or water_span < float(reach):
        return False            # the hero steps over it: no bridge is needed here
    ux, uy = float(direction[0]) / run, float(direction[1]) / run

    def dry(x, y):
        index = terrain_map.cell_index(terrain_map.col_of(x),
                                       terrain_map.row_of(y))
        return index < 0 or terrain_map.grid[index] not in (
            terrain.WATER, terrain.OCEAN, terrain.SHOAL)

    half = float(water_span) * 0.5
    step = max(cell // 2, 1)
    for sign in (1.0, -1.0):
        # Stand on the bank at one end and look out over the water the deck runs
        # over: ground inside the reach is a way round, whether it is the other
        # bank or a bar lying between them.  The fan is shallow on purpose - the
        # bank the deck lands on runs along the edge of this very line, and a wide
        # fan reads the landing itself as a way round, which vetoes every bridge
        # there is.
        end_x = centre[0] + ux * half * sign
        end_y = centre[1] + uy * half * sign
        for fan in (-0.18, 0.0, 0.18):
            cos, sin = math.cos(fan), math.sin(fan)
            vx, vy = (ux * cos - uy * sin) * -sign, (ux * sin + uy * cos) * -sign
            walked = step
            while walked <= reach:
                if dry(end_x + vx * walked, end_y + vy * walked):
                    return False
                walked += step
    return True


def _is_diagonal(bearing) -> bool:
    """
    Whether a crossing runs diagonally enough to be worth turning a deck for.

    A footbridge sited along one of the diagonals arrives with its bearing exactly
    athwart the grid, and turns accordingly; a road meets a river at whatever angle
    the road happens to arrive at, and a bridge twisted a few degrees off the grid to
    agree with a router is a bridge that looks like a mistake.  Within about eighteen
    degrees of forty-five the planks are worth the rotation; outside it a deck squared
    to the grid is what this has always built and what the roads were laid expecting.

    @param bearing: ``(dx, dy)`` the crossing runs along, or empty
    @returns True when the deck should be turned to the water
    """
    if not bearing or len(bearing) != 2:
        return False
    across, down = abs(float(bearing[0])), abs(float(bearing[1]))
    least, most = min(across, down), max(across, down)
    return bool(most) and least >= 0.75 * most


def _deck_footprints(centre, direction, length, width) -> list:
    """
    The planks a body may actually stand on along a turned deck.

    A bridge that has been turned to face its banks is drawn as one rotated sprite,
    but the walk code asks its questions with axis-aligned boxes, and the box round a
    deck at forty-five degrees is a good deal bigger than the deck: two corners of it
    are river that nothing is spanning, and a hero told it may walk there will find
    out otherwise from the middle of the crossing, with the far bank in sight.

    The deck is therefore walked out from end to end in strides of its own width, with
    a square of plank-way left at every stride, which is how a footbridge is built in
    any case - one bay of planks at a time.  Each square is then grown by a hand's
    width beyond the hero's own body: standing amidships at forty-five degrees, the
    corners of a walker reach past the wood and over the water at the sides, and the
    walk code would refuse to let it stand on the one bit of the river it is entitled
    to be crossing.

    @param centre: ``(x, y)`` middle of the deck
    @param direction: ``(dx, dy)`` unit vector the deck runs along
    @param length: Length of the deck in world pixels, landings included
    @param width: Width of the planking in world pixels
    @returns List of :class:`pygame.Rect` footprints, overlapping all the way along
    """
    span = max(1.0, float(length))
    side = max(float(config.PLAYER_SIZE[0]), float(width)) + 12.0
    stride = max(1.0, side * 0.5)
    boxes = []
    walked = -span * 0.5
    while True:
        at = (centre[0] + direction[0] * walked,
              centre[1] + direction[1] * walked)
        boxes.append(pygame.Rect(int(at[0] - side * 0.5),
                                 int(at[1] - side * 0.5),
                                 int(side) + 1, int(side) + 1))
        if walked >= span * 0.5:
            break
        walked = min(walked + stride, span * 0.5)
    return boxes


def _crossings(terrain_map, route) -> list:
    """
    Find every stretch of water a road has to go over, and bridge it.

    A road that meets a river at a ford is a good road; a road that meets a river at
    the cell the router happened to pick because it was the cheapest on the line is a
    road that stops at the bank.  So each unbroken run of water along the route becomes
    a bridge: set at the middle of the run, with its length measured from the farthest
    pair of points in that run plus the reach of the banks either side, so the deck
    actually lands on dry ground instead of stopping a metre short of one of them.

    Every run gets a deck, including a run one cell long.  A narrow stream is crossed
    in a single step, and a road that steps into the water and straight out again with
    nothing underfoot is the same road that stops at the bank - it has simply decided
    not to say so.  Before this ran the widest crossings were the only ones recorded,
    and the map ended up with rivers sawn through by causeway and no bridge on any of
    them.

    @param terrain_map: The map the road is laid on
    @param route: ``(x, y)`` world points of the routed road
    @returns One dict per crossing, with ``x``, ``y``, ``orientation``, ``width``
        and ``length``
    """
    if not route:
        return []
    cell = terrain_map.cell
    wet = []
    for point in route:
        index = terrain_map.cell_index(terrain_map.col_of(point[0]),
                                       terrain_map.row_of(point[1]))
        wet.append(index >= 0 and terrain_map.grid[index] == terrain.WATER)
    # Half-open ``[first, last)`` spans of the route that stand in water.  The
    # sentinel keeps the final run from needing its own copy of the flush.
    runs = []
    first = None
    for position, is_wet in enumerate(wet + [False]):
        if is_wet and first is None:
            first = position
        elif not is_wet and first is not None:
            runs.append((first, position))
            first = None
    bridges = []
    for first, last in runs:
        run = route[first:last]
        widest = 0.0
        for start in range(len(run)):
            for end in range(start + 1, len(run)):
                delta_x = run[start][0] - run[end][0]
                delta_y = run[start][1] - run[end][1]
                widest = max(widest, math.hypot(delta_x, delta_y))
        middle = run[len(run) // 2]
        # The deck runs with the road, so it lies across the water: the channel is
        # called horizontal when the road meets it going roughly north and south,
        # because that is the only way a track can cross an east-west river.
        delta_x = run[-1][0] - run[0][0]
        delta_y = run[-1][1] - run[0][1]
        # A run one cell long has no length of its own to take a bearing from, so it
        # borrows the direction of the road by looking at the dry ground either side
        # of it.  Left to itself it would report no movement at all, and every narrow
        # stream would come out of the comparison called horizontal by default.
        if not (delta_x or delta_y):
            before = route[first - 1] if first > 0 else None
            after = route[last] if last < len(route) else None
            if before is not None and after is not None:
                delta_x = after[0] - before[0]
                delta_y = after[1] - before[1]
            elif after is not None:
                delta_x = after[0] - run[0][0]
                delta_y = after[1] - run[0][1]
            elif before is not None:
                delta_x = run[-1][0] - before[0]
                delta_y = run[-1][1] - before[1]
        # The deck is measured against the surface the road actually has, not
        # against the width somebody asked for: a deck narrower than the metalling
        # it stands on leaves a stripe of road showing down each side of it, out in
        # the middle of the river where nothing could ever have parked.
        corridor = terrain_map.road_corridor_width()
        back, forward = _wet_reach(terrain_map, middle, (delta_x, delta_y),
                                   corridor)
        bearing = math.hypot(float(delta_x), float(delta_y))
        if bearing:
            # The deck is centred on the water rather than on the route's middle
            # point, because a ford that is wet three paces to the east and one to
            # the west wants a deck three paces to the east of where the road's
            # middle point happens to fall.
            centre = (back + forward) * 0.5
            middle = (middle[0] + float(delta_x) / bearing * centre,
                      middle[1] + float(delta_y) / bearing * centre)
        span = max(widest, forward - back)
        length = int(max(float(corridor), span + cell * 2.0))
        # A deck is only worth laying where the water is the only way over.  Where
        # the road meets a strait the hero could step across, or a channel with a
        # bar through the middle of it, the crossing is left as the ford the road
        # already is rather than bridged: the deck would stand in the shallows the
        # hero walks through, land on ground that runs out from under it, and give
        # the map a bridge over nothing.
        if (BRIDGE_END_TILES and (delta_x or delta_y)
                and not _deck_clear(terrain_map, middle,
                                    (delta_x, delta_y), forward - back)):
            continue
        bridges.append({"x": int(middle[0]), "y": int(middle[1]),
                        "orientation": "horizontal"
                        if abs(delta_y) >= abs(delta_x) else "vertical",
                        # The way the deck actually runs, kept alongside the
                        # orientation rather than instead of it: the orientation says
                        # which way up to paint the planks, and the bearing says how
                        # far round from there the banks really are.  A road meets a
                        # river at whatever angle it meets it, and a deck squared to
                        # the grid across a channel at forty-five degrees lands one
                        # end on the bank and the other in the water.
                        "bearing": (float(delta_x), float(delta_y)),
                        "width": corridor,
                        "length": length})
    return bridges


def _spawn_point(x, y, layout) -> tuple:
    """
    Where the hero is set down on arriving at a village.

    The green is the one piece of ground a village keeps clear of building, so it is
    the natural place to arrive - but the point directly south of the well is also
    exactly where the near side of the house ring stands, and dropping the hero inside
    a cottage is a bug the player finds on the first frame and the generator never
    sees at all.  So the standing room round the green is walked until a spot is found
    that nothing is built on.

    Two rings of candidates are tried rather than one.  The outer one is the road end,
    which is where a visitor should appear; the inner one is kept for a village whose
    houses crowd the full width of its green.  Neither reaches the middle, because the
    middle is where the well is.

    @param x: World x of the village green
    @param y: World y of the village green
    @param layout: The village's building footprints
    @returns ``(x, y)`` world point on the green, clear of every building
    """
    reach = max(24, int(config.VILLAGE_SPAWN_OFFSET))
    # Each footprint is grown by the hero's own body before the candidate is tested,
    # which is the same as asking "would the hero's box overlap this wall if it
    # stood here?".  Testing the point alone finds a gap a point could squeeze
    # through, and the generator has no body to discover the difference with.
    blocked = [item["rect"].inflate(config.PLAYER_SIZE[0],
                                     config.PLAYER_SIZE[1])
               for item in layout]
    for stride in (1.0, 0.74):
        for step in range(12):
            angle = math.pi * 0.5 + step * math.tau / 12.0
            point = (int(x + math.cos(angle) * reach * stride),
                     int(y + math.sin(angle) * reach * stride
                         * village.RING_SQUASH))
            if not any(rect.collidepoint(point) for rect in blocked):
                return point
    # Every candidate was built over, which means the layout has crowded the green
    # itself.  That is the layout's problem rather than this function's, and the outer
    # road end is still the least obstructed place to stand, so it is returned as is.
    return (int(x), int(y + reach))


#: Fraction of a village's holding that is trampled green rather than house plot.
#: The green is where the village lives and where a visitor arrives, so it is also
#: the ground a road is allowed to end on - which makes this the distance a road is
#: pulled back to when it reaches the village it was built for.
GREEN_RATIO = 0.62


def _lane_cells(terrain_map, tracks, clearance: int) -> frozenset:
    """
    The ground a road owns, measured from its centre line rather than its surface.

    A house asked whether it may stand on the highway is asked about the surface, and
    the surface is what :meth:`terrain.TerrainMap.paint_road` stamps: discs of a
    little over three cells across.  The hero walking down that surface is a body
    rather than a line, and the road's own end is not metalled at all - the last
    stretch into a village green is deliberately left as bare earth, because the
    metalling would otherwise run under the cottages the road was built to serve.  So
    a footprint tested against the surface alone is allowed to stand on the road's
    final hundred pixels, and the wall it raises there closes the road a hundred
    pixels short of the door it was built for.

    Measuring from the centre line of every routed track, by a body's passing width,
    is the question actually being asked: may the hero walk here, whatever the ground
    under it has been painted.  The answer is precomputed as a set of cells because
    every one of a village's house sites wants it, and asking a route a question per
    site would be a route's worth of work per site.

    @param terrain_map: The map the roads are laid on
    @param tracks: The :class:`Track` objects already routed
    @param clearance: Pixels each side of the centre line the road needs to itself
    @returns Set of cell indices no building may stand on
    """
    reach = max(1, int(math.ceil(max(1, int(clearance)) / float(terrain_map.cell))))
    reach_sq = float(reach * reach)
    cells = set()
    for track in tracks or ():
        for point in track.points:
            centre_col = terrain_map.col_of(point[0])
            centre_row = terrain_map.row_of(point[1])
            for row_step in range(-reach, reach + 1):
                for col_step in range(-reach, reach + 1):
                    if col_step * col_step + row_step * row_step > reach_sq:
                        continue
                    index = terrain_map.cell_index(centre_col + col_step,
                                                   centre_row + row_step)
                    if index >= 0:
                        cells.add(index)
    return frozenset(cells)


def _on_road(terrain_map, rect, lanes=()) -> bool:
    """
    Report whether a footprint stands on ground the road has already claimed.

    A house will stand on grass, on meadow, on sand, on the bare earth of a green;
    the buildability test says so, and it is right.  What a house will not do is
    stand on the highway, which was there first and is the reason the village is
    there at all.  The test is made against the surface rather than against the
    road's centreline, because the surface is what the hero walks down: a footprint
    overlapping a single road cell is a footprint with a wall in the lane, and the
    wall blocks the very road that was built to serve the house.

    The surface is not the whole of the highway though, and *lanes* - the cells from
    :func:`_lane_cells` - is what carries the rest of it: the road's unmetalled end,
    and the width the hero's body needs rather than the width the metalling happens
    to have come out at.  Both are asked of the same walk over the footprint.

    Building after the road is what makes this question answerable.  Asked before
    the road exists, the only honest answer to "may a house stand here?" is yes, and
    the road then has to thread the village without one - which it does by walking
    through the walls it could not see.

    @param terrain_map: The map the footprint is proposed for
    @param rect: Proposed footprint in world pixels
    @param lanes: Cell indices the road needs to itself, from :func:`_lane_cells`
    @returns True when any part of the footprint is metalled or in the lane
    """
    for row in range(terrain_map.row_of(rect.top),
                     terrain_map.row_of(rect.bottom - 1) + 1):
        for col in range(terrain_map.col_of(rect.left),
                         terrain_map.col_of(rect.right - 1) + 1):
            index = terrain_map.cell_index(col, row)
            if index in lanes:
                return True
            if terrain_map.cell_value(col, row) == terrain.ROAD:
                return True
    return False


def _trim_route(route, start, end, reach: int) -> list:
    """
    Pull a road back to the edge of the greens at either end of it.

    A road is routed from the middle of one village green to the middle of the next,
    because the middle is where each village is.  But the middle of a green is where
    its well stands, and the ground between the well and the houses is where the
    cart, the stocks and the trough get left.  A road run all the way in therefore
    finishes in a well, and a road that finishes in a well is a road the hero walks
    down until there is no more road, left standing in the middle of a village with
    nothing in front of it but furniture.

    Stopping at the green's edge costs nothing and buys the village its entrance.
    The green is open walking ground by definition, the hero arrives on it, and the
    last few strides across it are what arriving at a village ought to feel like.

    @param route: ``(x, y)`` world points of the routed road, in order
    @param start: ``(x, y)`` centre of the green the road leaves
    @param end: ``(x, y)`` centre of the green the road arrives at
    @param reach: Radius in pixels of the greens to stop outside
    @returns The points of the route that stand outside both greens, in order
    """
    limit = float(reach) * float(reach)
    first, last = 0, len(route) - 1
    while first < last:
        delta_x = route[first][0] - start[0]
        delta_y = route[first][1] - start[1]
        if delta_x * delta_x + delta_y * delta_y >= limit:
            break
        first += 1
    while last > first:
        delta_x = route[last][0] - end[0]
        delta_y = route[last][1] - end[1]
        if delta_x * delta_x + delta_y * delta_y >= limit:
            break
        last -= 1
    return route[first:last + 1]


def build_settlements(rng, terrain_map, houses=None, villagers=None) -> tuple:
    """
    Settle the island: site the villages, metal the roads, build the houses.

    Settlement is the last thing the geography does and the first thing the player
    sees, so it inherits everything before it.  Villages are sited on ground that will
    hold them, styled by the country around them, joined by roads that the router
    bends round the cliff and up the gentle side of the ridge, and the rivers those
    roads refuse to walk round get a bridge at the narrowest place they can be crossed.

    The order of the three passes is the whole design, and it went wrong once.  Every
    village used to be sited *and built* before a single road was routed, on the
    reasonable grounds that a road joins places that already exist.  What that missed
    is that a road is routed to the middle of a village green, and the middle of a
    green is ringed by houses: the road arrived by walking through the cottages, the
    stocks and the well, because nothing in the layout had ever been told that a road
    was coming.  Refusing to pave over the buildings left a road that stopped at the
    village's edge and started again inside its walls, which is worse - the hero could
    see the village and could not reach it.

    So the ground is settled in the order a country actually settles: the places are
    chosen, the roads are laid between them, and only then does anybody build, with
    the road already down and the house moved a few paces to leave the lane open.  A
    village gets an entrance because the road made one.

    @param rng: :class:`random.Random` the world is being built from
    @param terrain_map: The finished :class:`terrain.TerrainMap` to settle
    @param houses: ``(minimum, maximum)`` houses per village, rolled afresh for each
        village so the island is not four hamlets of identical size; default the
        style's own range
    @param villagers: ``(minimum, maximum)`` villagers per village, default config's
    @returns ``(villages, tracks, bridges)`` lists, in the order they were built
    """
    crowd_low, crowd_high = villagers or config.VILLAGERS_PER_VILLAGE
    count = village_count(terrain_map.width, terrain_map.height)
    sites = terrain_map.site_villages(
        rng, count=count, radius=config.VILLAGE_CLEARING_RADIUS,
        spacing=config.MIN_VILLAGE_SPACING)
    green = int(config.VILLAGE_CLEARING_RADIUS * GREEN_RATIO)
    villages = []
    recipes = []
    greens = []
    for site in sites:
        style = choose_style(rng, terrain_map, site)
        dwellings = (None if houses is None
                     else rng.randint(int(houses[0]), int(houses[1])))
        recipes.append((style, dwellings))
        # The trampled green is the ground the village shares, not the ground it
        # owns: the houses stand on their own plots at the edge of the clearing and
        # the bare earth stops at the doorsteps.  Trampling the whole holding leaves
        # a ring of waste beyond the last house, which is ground somebody would have
        # built on, fenced, or at least planted - and an empty ring is what a quarry
        # looks like.
        terrain_map.paint_plaza(site["x"], site["y"], green, rng)
        greens.append(pygame.Rect(site["x"] - green, site["y"] - green,
                                  green * 2, green * 2))
        tint_count = max(1, len(village.VILLAGER_TINTS))
        villages.append(Village(
            site["x"], site["y"], style, config.VILLAGE_CLEARING_RADIUS,
            villagers=[{"tint": rng.randrange(tint_count),
                        "seed": rng.randrange(1, 1 << 30)}
                       for _ in range(rng.randint(int(crowd_low),
                                                  int(crowd_high)))]))

    tracks = []
    bridges = []
    if len(villages) < 2:
        _logger.debug("Settlements: %d village(s) sited, no roads needed",
                      len(villages))
    else:
        points = [(settlement.x, settlement.y) for settlement in villages]
        # Every village is joined to the network by its nearest already-connected
        # neighbour: a minimum spanning tree.  Nearest-neighbour alone was tried and
        # fails on the island's own geography - two villages each reaching to the
        # third rather than to each other leave one of them with no road at all, and
        # a village with no road is a village the hero has to guess at across the
        # country.  The tree cannot do that: it spans by construction.
        edges = _mst_edges(points)
        built = set(edges)
        # A few of the shortest links the tree did not need are built anyway, because
        # a country with no loops is a country where every journey goes past the same
        # village twice, and because a road network with no second way round is one
        # fallen tree away from cutting a village clean off the map.
        spare = []
        for start in range(len(points)):
            for end in range(start + 1, len(points)):
                if (start, end) in built:
                    continue
                delta_x = points[start][0] - points[end][0]
                delta_y = points[start][1] - points[end][1]
                spare.append((delta_x * delta_x + delta_y * delta_y, start, end))
        spare.sort()
        for _reach, start, end in spare[:max(1, len(points) // 3)]:
            edges.append((start, end))

        # The roads are laid before a single wall is raised, so that the village
        # which arrives afterwards knows which side of its green to leave open.
        for start, end in edges:
            # A road is routed with a heavier hand on corners than the router's
            # default.  A* with no bend penalty produces the octagonal thing you get
            # drawing the shortest line on a grid: four long legs and four sharp
            # mitres, which is how a canal aqueduct looks and not how a track that
            # has been walked for three hundred years looks.
            route = terrain_map.route(points[start], points[end],
                                      terrain.ROAD_COSTS, bend=0.75)
            if not route:
                _logger.debug("Settlements: no route between village %d and %d",
                              start, end)
                continue
            route = _trim_route(route, points[start], points[end], green)
            if len(route) < 2:
                continue
            # Read the water before the road covers it.
            crossings = _crossings(terrain_map, route)
            terrain_map.paint_road(route, config.ROAD_WIDTH, avoid=greens)
            # Bank the road over the wet ground it brushes against.  The surface is
            # stamped in discs a little over three cells across and the hero is a
            # body rather than a line, so a track that runs within a pace of a fen
            # leaves the walker standing in the marsh with the road under its feet -
            # and the walk code refuses to step into marsh at all, however good the
            # going directly beneath it.  One cell of embankment, and only over
            # ground that would stop a walker, keeps the lane the width it looks.
            #
            # This pass is deliberately not kept out of the village greens the way
            # the metalling is.  A road's last stretch into a village is unpaved on
            # purpose, which leaves its end standing on whatever the green's ground
            # happens to be - and where the green runs down to marsh at one corner,
            # the arrival end of the road is then the one place on it a hero cannot
            # stand.  Only wet ground is banked, so the green stays bare earth
            # everywhere it was bare earth.
            terrain_map.paint_road(route,
                                   config.ROAD_WIDTH + 2 * terrain_map.cell,
                                   blocking_only=True)
            track = Track(route, start, end)
            track.bridges = crossings
            for crossing in crossings:
                bridges.append(crossing)
            villages[start].tracks.append(track)
            villages[end].tracks.append(track)
            tracks.append(track)

    # The houses come last, on ground that already knows where the road is.  A site
    # that would stand in the lane is refused rather than paved over, which is how a
    # village gets its entrance: not because anybody planned one, but because the
    # cart track was there first and the cottage that wanted its door moved a few
    # paces aside.  Do that often enough and the gaps line up into a street.
    #
    # The lane is measured from the centre line of every track rather than from the
    # metalled cells, because the last stretch of a road into a village is deliberately
    # not metalled and a cottage tested against the metalling alone is therefore free
    # to stand on it - which is exactly how a village ends up walled off from its own
    # road by the very houses the road was built to serve.
    lanes = _lane_cells(terrain_map, tracks, config.HOUSE_LANE_CLEARANCE)
    for settlement, (style, dwellings) in zip(villages, recipes):
        settlement.buildings = village.layout_village(
            rng, (settlement.x, settlement.y),
            int(config.VILLAGE_CLEARING_RADIUS * 0.95), style=style,
            houses=dwellings,
            fits=lambda rect, _map=terrain_map, _lanes=lanes: (
                _map.rect_is_buildable(rect, also=(terrain.PLAZA,))
                and not _on_road(_map, rect, _lanes)))
        settlement.spawn_point = _spawn_point(settlement.x, settlement.y,
                                              settlement.buildings)
    _logger.info("Settlements: %d villages, %d roads, %d bridges", len(villages),
                 len(tracks), len(bridges))
    return villages, tracks, bridges


def _rect_overlap(first, second, padding: int = 0) -> bool:
    """
    Report whether two ``(x, y, w, h)`` style rects overlap.

    @param first: First rect-like object
    @param second: Second rect-like object
    @param padding: Extra reach added to *first* before testing
    @returns True when the inflated rects intersect
    """
    left = int(first[0]) - padding
    top = int(first[1]) - padding
    right = left + int(first[2]) + padding * 2
    bottom = top + int(first[3]) + padding * 2
    return not (right <= int(second[0])
                or int(second[0]) + int(second[2]) <= left
                or bottom <= int(second[1])
                or int(second[1]) + int(second[3]) <= top)


def boulder_footprint(rect):
    """
    The ground a boulder sprite drawn at *rect* actually occupies.

    A boulder is drawn centred on its spot and its collision box is the middle band
    of the artwork, so the box does not reach the bottom of the sprite: the ground
    under the sprite's bottom edge is ground a few inches in front of the stone.
    Asking the placement rules about the footprint rather than the artwork is what
    stops a boulder being accepted on a strip of sand that is in front of it, with
    the stone itself standing in the sea behind.

    @param rect: ``(x, y, w, h)`` sprite box in world pixels
    @returns ``(x, y, w, h)`` footprint box in the same coordinates
    """
    width, height = int(rect[2]), int(rect[3])
    return (int(rect[0]) + width // 8, int(rect[1]) + height // 3,
            max(6, width * 3 // 4), max(6, height // 2))


#: Cache of solid masks, keyed by size.  See :func:`solid_mask`.
_SOLID_MASKS = {}


def solid_mask(size) -> pygame.Mask:
    """
    A completely solid mask of *size*, shared by everyone of that size.

    Testing a body against a drawn outline needs the body as a mask too, and the
    body is a rectangle - the hero's 40x40 body, a creature's 48x48 one - so the
    same handful of masks serve every test for the rest of the run.  Building one
    per test would cost more than the overlap it is there to perform.

    @param size: ``(width, height)`` of the body being tested
    @returns A :class:`pygame.mask.Mask` with every pixel set
    """
    key = (max(1, int(size[0])), max(1, int(size[1])))
    mask = _SOLID_MASKS.get(key)
    if mask is None:
        mask = pygame.Mask(key)
        mask.fill()
        _SOLID_MASKS[key] = mask
    return mask


class TerrainObject(object):
    """
    One placed object in the forest: sprite, collision box, hiding place.

    ``rect`` is the small box used for collision (trunk base, boulder
    footprint, the walls of a house but never its roof, ...) while
    ``sprite_rect`` covers the whole artwork so the renderer can blit it
    anchored where it was placed.  The gap between the two is the ground a body
    may stand on while being hidden by the artwork above it.

    @ivar kind: Object class such as ``"tree"`` or ``"river"``
    @ivar sprite: Surface drawn at the sprite rect
    @ivar sprite_rect: Full artwork rectangle in world coordinates
    @ivar rect: Impassable footprint derived from the artwork
    @ivar occupied_by: Creature concealed here, or None
    """

    def __init__(self, kind: str, position, sprite, size=None,
                 solid: bool = True, water: bool = False, hide_offset=(0, 0),
                 collision=None):
        """
        Build a placed object.

        @param kind: ``"tree"``, ``"boulder"``, ``"bridge"``, ``"river"`` or
            ``"road"``
        @param position: ``(x, y)`` top-left of the sprite
        @param sprite: Surface drawn at *position*
        @param size: ``(w, h)`` override for the sprite rect
        @param solid: When True the hero cannot walk through it
        @param water: When True the tile is river water (impassable on foot)
        @param hide_offset: ``(dx, dy)`` from the sprite top-left to the point
            where a concealed creature is drawn
        @param collision: Footprint override for artwork whose blocking shape
            is not the one this class would guess for its kind - a house drawn
            at a size the generic wall box would get wrong, for instance
        """
        self.kind = str(kind)
        self.sprite = sprite
        width = int(sprite.get_width() if size is None else size[0])
        height = int(sprite.get_height() if size is None else size[1])
        self.sprite_rect = pygame.Rect(int(position[0]), int(position[1]),
                                       width, height)
        self.solid = bool(solid)
        self.water = bool(water)
        self.hide_offset = (int(hide_offset[0]), int(hide_offset[1]))
        self.occupied_by = None
        self.rect = (pygame.Rect(collision) if collision is not None
                     else self._build_collision_rect())
        #: The blocking outline, cut from the artwork on first use.
        self._mask = None
        self._mask_built = False
        #: World coordinate the outline's top-left pixel sits at.
        self._mask_origin = (self.rect.x, self.rect.y)

    def _build_collision_rect(self) -> pygame.Rect:
        """
        Derive the collision box appropriate for this object's kind.

        Trees and houses are both drawn taller than the ground they occupy: a
        tree's trunk and a house's walls are what a body actually runs into, while
        the canopy above a trunk and the roof above a wall are only in the way of
        the eye.  Both therefore block their footprint alone, which is what lets
        the hero step under the leaves of a tree or behind the eaves of a cottage.

        @returns Rect covering the impassable footprint of the object
        """
        area = self.sprite_rect
        if self.kind == "tree":
            trunk_width = max(8, area.width // 4)
            trunk_height = max(10, area.height // 6)
            return pygame.Rect(area.centerx - trunk_width // 2,
                               area.bottom - trunk_height,
                               trunk_width, trunk_height)
        if self.kind == "boulder":
            return pygame.Rect(boulder_footprint(area))
        if self.kind == "house":
            return village.house_wall_rect(area)
        return pygame.Rect(area)

    @property
    def position(self) -> tuple:
        """``(x, y)`` top-left of the sprite."""
        return (self.sprite_rect.x, self.sprite_rect.y)

    @property
    def collision_mask(self):
        """
        The drawn outline of whatever part of this object blocks the hero.

        Built on first use and kept, because the hero asks this question several
        times a frame and the artwork never changes once it is standing.

        @returns A :class:`pygame.mask.Mask` in mask-local coordinates, or None
            when there is no artwork to read an outline off
        """
        if not self._mask_built:
            self._mask_built = True
            self._mask, self._mask_origin = self._build_collision_mask()
        return self._mask

    @property
    def mask_origin(self) -> tuple:
        """World coordinate of the collision mask's own top-left pixel."""
        self.collision_mask  # builds the mask and its origin on first read
        return self._mask_origin

    def _build_collision_mask(self) -> tuple:
        """
        Cut the blocking outline out of the artwork this object was drawn with.

        :meth:`_build_collision_rect` already decides *which part* of the drawing
        a body runs into - the trunk rather than the leaves, the walls rather than
        the roof.  This takes that further: within that band the hero is stopped by
        the pixels that were actually painted, so a trunk that tapers, a boulder
        with a hollow side and a cottage with a gable end all stop the hero in the
        shape they are seen in, instead of inside the rectangle drawn around them.

        The band is cropped out of the sprite into a surface of its own before the
        mask is read off it, which keeps the mask the size of the footprint rather
        than the size of the whole tree.

        @returns ``(mask, origin)`` - the outline, or None when there is nothing to
            test, and the world coordinate its top-left pixel sits at
        """
        fallback = (self.rect.x, self.rect.y)
        if self.sprite is None:
            return (None, fallback)
        band = pygame.Rect(self.rect)
        band.topleft = (band.x - self.sprite_rect.x, band.y - self.sprite_rect.y)
        band = band.clip(pygame.Rect(0, 0, self.sprite_rect.width,
                                     self.sprite_rect.height))
        if band.width < 1 or band.height < 1:
            return (None, fallback)
        piece = pygame.Surface((band.width, band.height), pygame.SRCALPHA)
        piece.blit(self.sprite, (0, 0), band)
        try:
            mask = pygame.mask.from_surface(piece)
        except pygame.error as exc:  # pragma: no cover - artwork always loads
            _logger.warning("Could not read the outline of the %s (%s)",
                            self.kind, exc)
            return (None, fallback)
        if not mask.count():
            # Nothing opaque was drawn where this object is meant to block - a
            # prop painted entirely outside its own footprint, say.  Falling back
            # to None keeps :meth:`blocks` on the footprint box rather than
            # turning the object into scenery the hero walks through.
            return (None, fallback)
        origin = (self.sprite_rect.x + band.x, self.sprite_rect.y + band.y)
        return (mask, origin)

    @property
    def hide_point(self) -> tuple:
        """World coordinate where a creature concealed here is drawn."""
        return (self.sprite_rect.x + self.hide_offset[0],
                self.sprite_rect.y + self.hide_offset[1])

    def blocks(self, rect) -> bool:
        """
        Report whether *rect* collides with this object's drawn outline.

        The footprint box is kept as the broad phase - one integer test that
        rejects nearly every question asked - and the answer is then read off the
        artwork, so the hero is stopped by the trunk it can see rather than by the
        box the trunk was drawn inside.  Objects with no readable artwork fall
        back on the box, which is what they have always done.

        @param rect: Rect-like box to test, in world coordinates
        @returns True when the box overlaps the painted outline
        """
        if not self.solid or not self.rect.colliderect(rect):
            return False
        mask = self.collision_mask
        if mask is None:
            return True
        origin = self.mask_origin
        return bool(mask.overlap(
            solid_mask(rect.size),
            (int(rect.x) - origin[0], int(rect.y) - origin[1])))

    def draw(self, screen, camera=None) -> None:
        """
        Blit the object, optionally shifted by a :class:`Camera`.

        @param screen: Destination surface
        @param camera: Camera translating world coordinates into screen space
        """
        if self.sprite is None:
            return
        target = self.sprite_rect
        if camera is not None:
            if not camera.visible(target):
                return
            target = camera.to_screen(target)
        screen.blit(self.sprite, target)

    def __repr__(self):
        """Debug representation showing kind and footprint."""
        return "<TerrainObject %s %s>" % (self.kind, self.rect)


class Forest(object):
    """
    The generated world: terrain objects plus the queries gameplay needs.

    Attributes mirror the documented ``generate_forest`` return shape so older
    call sites can keep reading a plain dict through :meth:`as_dict`.
    """

    #: Edge length of one cell of the lazily built blocking index (pixels).
    #: Large enough that a hero spans at most four cells, small enough that each
    #: cell holds only a handful of objects.
    INDEX_CELL = 250
    #: Cell size of the reachability map (pixels). Small enough that the hero's
    #: body fits inside a cell, large enough to map the world in a few frames.
    REACH_CELL = 16
    #: Fraction of the check radius a hiding spot must fit inside. The map is
    #: quantised, so a spot measured right on the limit is not one the hero can
    #: reliably stand on.
    REACH_SAFETY = 0.88

    def __init__(self, width: int, height: int, seed: int, terrain_map=None):
        """
        Create an empty world of *width* x *height* pixels.

        @param width: World width in pixels
        @param height: World height in pixels
        @param seed: RNG seed the world was generated from
        @param terrain_map: The :class:`terrain.TerrainMap` the island is made
            of, when one has been raised; without it the world has no ground to
            block or paint and only the placed objects mean anything
        """
        self.width = int(width)
        self.height = int(height)
        self.seed = int(seed)
        #: The island's ground: a mask of terrain ids over an elevation field.
        #: This is what decides where anything may stand, and what gets painted
        #: under everything else.
        self.terrain_map = terrain_map
        self.trees = []
        self.boulders = []
        self.roads = []
        self.river = []
        self.bridges = []
        #: Houses and props, in the order the villages were built.
        self.buildings = []
        #: Every placed object, in insertion order (also the draw order).
        self.objects = []
        #: Objects a creature can conceal itself inside.
        self.hiding_spots = []
        #: The :class:`Village` records, and the :class:`Track` roads between them.
        self.villages = []
        self.tracks = []
        self.spawn_point = (width // 2, height // 2)
        #: The :class:`Departure` the island is left from, once the generator has
        #: stood one; None until then, and on the rare island that offers no way
        #: off at all.
        self.departure = None
        #: Lazily built buckets of blocking objects, see _blocking_index.
        self._index = None
        #: Cached bridge decks, see _decks.
        self._decks_cache = None
        #: Cached water cells that no bridge deck covers, see water_rects.
        self._open_water = None
        #: Cached reachability maps, keyed by hero box, see _reach_maps.
        self._reach = {}
        #: Lazily built :class:`terrain.GroundPainter`, see draw_ground.
        self._ground = None

    def _invalidate(self) -> None:
        """
        Drop every view of the world that was derived from its contents.

        The blocking index, the bridge decks, the open-water list and the
        reachability maps are all built lazily from whatever is in the world right
        now, so anything that adds or removes an object has to clear them - a
        stale index lets the hero walk through a tree planted after it was cached,
        and a stale reach map hides half the island from the creature placement.
        """
        self._index = None
        self._decks_cache = None
        self._open_water = None
        self._reach = {}

    def add(self, obj: TerrainObject, hiding: bool = False) -> TerrainObject:
        """
        Register *obj* in the world and remember it for collision/drawing.

        @param obj: Object to place
        @param hiding: When True the object also counts as a hiding spot
        @returns The object that was added, for chaining
        """
        self.objects.append(obj)
        self._invalidate()
        if obj.kind == "tree":
            self.trees.append(obj)
        elif obj.kind == "boulder":
            self.boulders.append(obj)
        elif obj.kind == "road":
            self.roads.append(obj)
        elif obj.kind == "river":
            self.river.append(obj)
        elif obj.kind == "bridge":
            self.bridges.append(obj)
        elif obj.kind in ("house", "prop"):
            self.buildings.append(obj)
        if hiding:
            self.hiding_spots.append(obj)
        return obj

    def solids(self) -> list:
        """
        Collect the rectangles the hero cannot walk through.

        @returns List of pygame.Rect footprints of trees and boulders
        """
        return [obj.rect for obj in self.objects if obj.solid]

    def _decks(self) -> list:
        """
        The decks a body may be carried across water on, cached.

        Two things carry the hero over ground that would otherwise refuse to hold
        it: the deck of a bridge, and the jetty at the harbour, which is the same
        trick wearing different wood.  Both live here so every water test - the
        hero's, a creature's, the reachability map's - treats them alike.

        @returns List of pygame.Rect deck footprints
        """
        if self._decks_cache is None:
            decks = []
            for bridge in self.bridges:
                # An axis-aligned deck is its own bounding box and needs no saying;
                # one turned to its banks is not, see _deck_footprints.
                geometry = getattr(bridge, "deck", None)
                if geometry is None:
                    decks.append(bridge.rect)
                else:
                    decks.extend(_deck_footprints(*geometry))
            if self.departure is not None:
                decks.extend(self.departure.decks)
            self._decks_cache = decks
        return self._decks_cache

    def _open_cell(self, rect, values) -> bool:
        """
        Report whether *rect* covers a mask cell in *values* that nothing spans.

        The island's water and its cliffs are not objects with rectangles - they
        are cells in the terrain mask, and on a world this size there are ten
        thousand of them.  Indexing those alongside the scenery would cost more
        to build and more to search than simply reading the mask under the box,
        which is a handful of array lookups however big the world gets.  A bridge
        deck is the one thing that makes a water cell standable, so a cell under a
        deck is passed over.

        @param rect: Box to test, in world pixels
        @param values: Terrain ids that count as this question's answer
        @returns True when at least one uncovered cell under *rect* is in *values*
        """
        tmap = self.terrain_map
        if tmap is None:
            return False
        cell = tmap.cell
        decks = self._decks()
        first_col = max(0, tmap.col_of(rect.left))
        last_col = min(tmap.cols - 1, tmap.col_of(rect.right - 1))
        first_row = max(0, tmap.row_of(rect.top))
        last_row = min(tmap.rows - 1, tmap.row_of(rect.bottom - 1))
        for row in range(first_row, last_row + 1):
            base = row * tmap.cols
            for col in range(first_col, last_col + 1):
                if tmap.grid[base + col] not in values:
                    continue
                if any(deck.colliderect((col * cell, row * cell, cell, cell))
                       for deck in decks):
                    continue
                return True
        return False

    def _ground_blocks(self, rect) -> bool:
        """
        Report whether the island's own ground refuses to carry *rect*.

        @param rect: Box to test, in world pixels
        @returns True when sea, shoal, river, lake or cliff lies under the box
        """
        return self._open_cell(rect, terrain.BLOCKING_TERRAIN)

    def _blocking_index(self) -> dict:
        """
        Bucket every blocking object into a coarse grid, building it once.

        Trees, boulders and houses never move, yet the hero and up to twenty-five
        creatures each ask "can I stand here?" a few times per frame.  Testing all
        four hundred objects on every question would burn thousands of outline
        tests per frame, so the blockers are sorted into large cells the first
        time one is asked and every later query only inspects the handful of
        objects sharing its own cells.

        The buckets hold the objects rather than their rectangles, because the
        rectangle is only the first half of the question - the answer is read off
        the artwork, see :meth:`TerrainObject.blocks`.

        Water is not in here.  It used to be a row of tiles laid down as objects,
        which the index could hold; on an island it is the ground itself, and the
        mask answers that question far more cheaply, see :meth:`_open_cell`.

        @returns Mapping of ``(col, row)`` to the blocking objects inside it
        """
        if self._index is None:
            cell = max(50, int(self.INDEX_CELL))
            buckets = {}
            for obj in self.objects:
                if not obj.solid:
                    continue
                first_col = max(0, obj.rect.left // cell)
                first_row = max(0, obj.rect.top // cell)
                last_col = (max(obj.rect.right - 1, obj.rect.left)) // cell
                last_row = (max(obj.rect.bottom - 1, obj.rect.top)) // cell
                for row in range(first_row, last_row + 1):
                    for col in range(first_col, last_col + 1):
                        buckets.setdefault((col, row), []).append(obj)
            self._index = buckets
        return self._index

    def _blocking_objects(self, rect) -> list:
        """
        Blocking objects that share a grid cell with *rect*.

        An object spanning two cells is offered once, not twice: the question it
        is asked ends in an outline test rather than a comparison of two numbers,
        so asking it twice is not merely wasteful.

        @param rect: Proposed position of the hero or of a creature
        @returns Candidate list, usually far shorter than the whole world
        """
        cell = max(50, int(self.INDEX_CELL))
        buckets = self._blocking_index()
        first_col = max(0, int(rect[0]) // cell)
        first_row = max(0, int(rect[1]) // cell)
        last_col = int(max(rect[0], rect[0] + rect[2] - 1)) // cell
        last_row = int(max(rect[1], rect[1] + rect[3] - 1)) // cell
        found = []
        seen = set()
        for row in range(first_row, last_row + 1):
            for col in range(first_col, last_col + 1):
                for obj in buckets.get((col, row), ()):
                    if id(obj) in seen:
                        continue
                    seen.add(id(obj))
                    found.append(obj)
        return found

    def water_rects(self) -> list:
        """
        Collect every open river-and-pond cell, minus the ones a deck spans.

        The hero's own water test reads the mask, which is cheap enough to run
        every frame.  This exists for the checks that want the whole channel at
        once - the ones that ask whether a bridge reaches from bank to bank,
        rather than whether one body is standing in water.  Sea and beach are left
        out on purpose: they stop the hero by the same mask rule, but they are the
        edge of the world rather than something to be bridged.

        @returns List of one-cell pygame.Rect, cached until the world changes
        """
        if self._open_water is None:
            found = []
            tmap = self.terrain_map
            if tmap is not None:
                cell = tmap.cell
                decks = self._decks()
                for row in range(tmap.rows):
                    base = row * tmap.cols
                    for col in range(tmap.cols):
                        if tmap.grid[base + col] != terrain.WATER:
                            continue
                        tile = pygame.Rect(col * cell, row * cell, cell, cell)
                        if any(deck.colliderect(tile) for deck in decks):
                            continue
                        found.append(tile)
            self._open_water = found
        return self._open_water


    def in_water(self, rect) -> bool:
        """
        Report whether *rect* is standing in open fresh water.

        @param rect: Box to test
        @returns True when river or standing water is under the box and no deck
            of a bridge covers it
        """
        return self._open_cell(rect, (terrain.WATER,))

    def is_blocked(self, rect) -> bool:
        """
        Report whether *rect* would collide with the ground or with scenery.

        Two things refuse to carry the hero: the island itself, wherever it is
        sea, river, lake or cliff, and anything standing on it that was built
        solid.  Walking is also refused outside the world bounds so the hero
        cannot leave the forest, and allowed across water only where a bridge deck
        covers it.  Scenery is answered by its drawn outline rather than by the
        box around it, so a hero is stopped by a trunk and not by the square of
        air the trunk was painted inside.

        @param rect: Proposed position of the hero or of a creature
        @returns True when the position is not walkable
        """
        if not (rect.left >= 0 and rect.top >= 0
                and rect.right <= self.width and rect.bottom <= self.height):
            return True
        if self._ground_blocks(rect):
            return True
        for candidate in self._blocking_objects(rect):
            if candidate.blocks(rect):
                return True
        return False

    def remove(self, obj: TerrainObject) -> bool:
        """
        Take an object out of the world, clearing every index that knew it.

        The generator uses this to carve a corridor: scenery that walls the hero
        off from a bridge is removed rather than worked around, because a crossing
        the hero cannot reach makes half the island pointless.

        @param obj: Object to take away
        @returns True when the object was part of the world
        """
        if obj not in self.objects:
            return False
        self.objects.remove(obj)
        for bucket in (self.trees, self.boulders, self.roads, self.river,
                       self.bridges, self.buildings, self.hiding_spots):
            if obj in bucket:
                bucket.remove(obj)
        if obj.occupied_by is not None:
            obj.occupied_by = None
        self._invalidate()
        return True

    def cluster_mates(self, obj: TerrainObject) -> list:
        """
        Every boulder standing in the same outcrop as *obj*.

        A cluster is planted as one decision and the planting pass refuses an
        anchor that cannot hold the smallest outcrop, so a cluster index always
        names two to four stones - until something carves one out.  Anything
        that takes a stone down therefore needs the rest of them, which is what
        this is for.

        @param obj: Object to look up, normally a stone about to be carved
        @returns The whole cluster including *obj*; empty when it is not a stone
        """
        if obj.kind != "boulder":
            return []
        key = getattr(obj, "cluster", None)
        if key is None:
            return []
        return [stone for stone in self.boulders
                if stone is obj or getattr(stone, "cluster", None) == key]

    # -- reachability -----------------------------------------------------------
    def _hero_box(self, hero_size=None) -> tuple:
        """
        Normalise a hero collision box, defaulting to the configured hero.

        @param hero_size: ``(w, h)`` override, or None for config.PLAYER_SIZE
        @returns ``(w, h)`` in pixels, never smaller than four
        """
        size = config.PLAYER_SIZE if hero_size is None else hero_size
        return (max(4, int(size[0])), max(4, int(size[1])))

    def _reach_maps(self, hero_size=None) -> tuple:
        """
        Rasterise the standable cells and flood fill them from the spawn point.

        The hero is a box, not a point: a cell counts as standable only when the
        whole body fits on it, which is exactly what the walk code tests. The
        flood fill then answers the question the game actually asks - not "is
        this grass?" but "can the hero get there?", which is what separates a
        hiding spot worth hiding in from one that dooms the round.

        @param hero_size: ``(w, h)`` collision box, default the configured hero
        @returns ``(cols, rows, cell, standable, reached)`` bytearrays
        """
        size = self._hero_box(hero_size)
        cached = self._reach.get(size)
        if cached is not None:
            return cached
        cell = max(4, int(self.REACH_CELL))
        cols = max(1, self.width // cell)
        rows = max(1, self.height // cell)
        standable = bytearray(cols * rows)
        probe = pygame.Rect(0, 0, size[0], size[1])
        for row in range(rows):
            centre_y = row * cell + cell // 2
            base = row * cols
            for col in range(cols):
                probe.center = (col * cell + cell // 2, centre_y)
                if not self.is_blocked(probe):
                    standable[base + col] = 1
        reached = bytearray(cols * rows)
        start = self._nearest_standable(standable, cols, rows, cell)
        if start >= 0:
            self._fill_reachable(standable, reached, cols, rows, start)
        maps = (cols, rows, cell, standable, reached)
        self._reach[size] = maps
        return maps

    def _nearest_standable(self, standable, cols, rows, cell) -> int:
        """
        Find the standable cell closest to the spawn point.

        The spawn clearing is kept free of scenery, but a bridge landing or a
        boulder can still crowd it, so the fill starts from the closest cell the
        hero genuinely fits on rather than failing outright.

        @param standable: Bytearray marking cells the hero's body fits on
        @param cols: Grid width in cells
        @param rows: Grid height in cells
        @param cell: Grid resolution in pixels
        @returns Flat cell index, or -1 when the world has no standable cell
        """
        spawn_x, spawn_y = self.spawn_point
        best = None
        found = -1
        for index in range(len(standable)):
            if not standable[index]:
                continue
            col, row = index % cols, index // cols
            cost = ((col * cell + cell // 2 - spawn_x) ** 2
                    + (row * cell + cell // 2 - spawn_y) ** 2)
            if best is None or cost < best:
                best, found = cost, index
        return found

    @staticmethod
    def _fill_reachable(standable, reached, cols, rows, start) -> None:
        """
        Walk outward from one cell, marking every standable cell it can reach.

        @param standable: Bytearray marking cells the hero's body fits on
        @param reached: Bytearray to mark in place, seeded with *start*
        @param cols: Grid width in cells
        @param rows: Grid height in cells
        @param cell: Grid resolution in pixels (accepted for symmetry)
        @param start: Flat index of the cell to start from
        """
        reached[start] = 1
        queue = [start]
        while queue:
            index = queue.pop()
            col, row = index % cols, index // cols
            for next_col, next_row in ((col - 1, row), (col + 1, row),
                                       (col, row - 1), (col, row + 1)):
                if not (0 <= next_col < cols and 0 <= next_row < rows):
                    continue
                step = next_row * cols + next_col
                if reached[step] or not standable[step]:
                    continue
                reached[step] = 1
                queue.append(step)

    def reachable(self, point, hero_size=None) -> bool:
        """
        Report whether the hero can walk to the ground under *point*.

        @param point: ``(x, y)`` world coordinate to test
        @param hero_size: ``(w, h)`` collision box, default the configured hero
        @returns True when the hero can stand with its centre on that cell
        """
        cols, rows, cell, _standable, reached = self._reach_maps(hero_size)
        col = min(cols - 1, max(0, int(point[0]) // cell))
        row = min(rows - 1, max(0, int(point[1]) // cell))
        return bool(reached[row * cols + col])

    def reachable_in(self, rect, hero_size=None) -> bool:
        """
        Report whether any part of *rect* offers the hero a reachable footing.

        @param rect: ``(x, y, w, h)`` world area, such as one end of a bridge
        @param hero_size: ``(w, h)`` collision box, default the configured hero
        @returns True when at least one cell inside the area can be stood on
            after walking there from the spawn point
        """
        cols, rows, cell, _standable, reached = self._reach_maps(hero_size)
        first_col = min(cols - 1, max(0, int(rect[0]) // cell))
        last_col = min(cols - 1, max(0, int(rect[0] + rect[2] - 1) // cell))
        first_row = min(rows - 1, max(0, int(rect[1]) // cell))
        last_row = min(rows - 1, max(0, int(rect[1] + rect[3] - 1) // cell))
        for row in range(first_row, last_row + 1):
            base = row * cols
            for col in range(first_col, last_col + 1):
                if reached[base + col]:
                    return True
        return False

    def standing_distance(self, point, hero_size=None, limit=None):
        """
        Distance from *point* to the closest spot the hero can reach and stand.

        @param point: ``(x, y)`` world coordinate, usually a hiding spot's centre
        @param hero_size: ``(w, h)`` collision box, default the configured hero
        @param limit: Do not look further than this many pixels, defaulting to
            twice the check radius
        @returns Distance in pixels, or None when nothing reachable is in range
        """
        cols, rows, cell, _standable, reached = self._reach_maps(hero_size)
        reach = float(config.CHECK_RANGE * 2 if limit is None else limit)
        span = int(reach // cell) + 1
        centre_col = min(cols - 1, max(0, int(point[0]) // cell))
        centre_row = min(rows - 1, max(0, int(point[1]) // cell))
        first_row = max(0, centre_row - span)
        last_row = min(rows - 1, centre_row + span)
        first_col = max(0, centre_col - span)
        last_col = min(cols - 1, centre_col + span)
        best = None
        for row in range(first_row, last_row + 1):
            base = row * cols
            for col in range(first_col, last_col + 1):
                if not reached[base + col]:
                    continue
                cost = ((col * cell + cell // 2 - point[0]) ** 2
                        + (row * cell + cell // 2 - point[1]) ** 2)
                if best is None or cost < best:
                    best = cost
        return None if best is None else best ** 0.5

    def checkable(self, spot, reach=None, hero_size=None) -> bool:
        """
        Report whether the hero can stand close enough to reveal a hiding spot.

        A spot is only fair when some *reachable* standing position brings the
        hero's centre inside the check radius of the creature drawn there;
        anything else turns the win condition into a lottery.

        @param spot: Hiding spot to test, needs a ``hide_point``
        @param reach: Pixels the check key covers, default config.CHECK_RANGE
        @param hero_size: ``(w, h)`` collision box, default the configured hero
        @returns True when a creature hidden here can actually be found
        """
        hide = getattr(spot, "hide_point", None)
        if hide is None:
            return False
        wanted = float(config.CHECK_RANGE if reach is None else reach)
        near = self.standing_distance(hide, hero_size, limit=wanted * 1.5)
        return bool(near is not None and near <= wanted * self.REACH_SAFETY)

    def hiding_spots_for(self, kinds=None) -> list:
        """
        Return hiding spots, optionally filtered by object kind.

        @param kinds: Iterable of kind strings to keep, None to keep all
        @returns List of :class:`TerrainObject` instances
        """
        if kinds is None:
            return list(self.hiding_spots)
        wanted = set(kinds)
        return [spot for spot in self.hiding_spots if spot.kind in wanted]

    def free_hiding_spots(self) -> list:
        """
        Return the hiding spots no creature is occupying yet.

        @returns List of unoccupied :class:`TerrainObject` instances
        """
        return [spot for spot in self.hiding_spots if spot.occupied_by is None]

    def pick_hiding_spot(self, rng, taken=None) -> TerrainObject:
        """
        Choose an unoccupied hiding spot, weighted by object kind.

        Trees are the most abundant hiding place, rivers the rarest, matching
        the weighting in :data:`HIDING_WEIGHTS`.

        @param rng: :class:`random.Random` used for the weighted draw
        @param taken: Optional set of ``id(spot)`` values already claimed
        @returns Chosen spot, or None when the forest ran out of free spots
        """
        taken = taken or set()
        candidates = [spot for spot in self.free_hiding_spots()
                      if id(spot) not in taken]
        if not candidates:
            return None
        weights = [HIDING_WEIGHTS.get(spot.kind, 1) for spot in candidates]
        roll = rng.random() * float(sum(weights))
        cursor = 0.0
        for index, weight in enumerate(weights):
            cursor += weight
            if roll <= cursor:
                return candidates[index]
        return candidates[-1]

    def objects_near(self, position, radius: float) -> list:
        """
        Return every object whose sprite rect touches a square search area.

        @param position: ``(x, y)`` centre of the search
        @param radius: Half size of the search area in pixels
        @returns List of nearby :class:`TerrainObject` instances
        """
        box = (int(position[0] - radius), int(position[1] - radius),
               int(radius * 2), int(radius * 2))
        return [obj for obj in self.objects
                if _rect_overlap(box, obj.sprite_rect)]

    def as_dict(self) -> dict:
        """
        Express the world in the documented ``generate_forest`` dict shape.

        The shape predates the island.  It was written when the world had one road
        at a known height, one river at a known height and one bridge over it, and
        none of that is true now: the roads run wherever the ground allows, the
        rivers find the sea for themselves, and a country with three villages gets
        three crossings at least.  The keys are kept because the contract still
        promises them, but each now describes the collection it really stands for.

        @returns Dict of the world's scenery, water, crossings and settlements
        """
        return {
            'trees': [(tree.sprite, tree.position) for tree in self.trees],
            'boulders': [(stone.sprite, stone.position)
                         for stone in self.boulders],
            'road': {'tracks': len(self.tracks),
                     'points': [point for track in self.tracks
                                for point in track.points]},
            'river': {'cells': len(self.water_rects())},
            'bridge': {'count': len(self.bridges),
                       'rects': [bridge.rect for bridge in self.bridges]},
            'village': {'count': len(self.villages),
                        'villages': [place.as_dict()
                                     for place in self.villages]},
            'departure': self.departure.as_dict() if self.departure else None,
        }

    def draw_ground(self, screen, camera, time_ms: int = 0) -> None:
        """
        Paint the island's ground, and animate the water over it.

        The whole of the terrain - sea, beach, grass, meadow, heath, rock, cliff,
        the metalled roads and the trampled village greens - comes out of the mask
        through :class:`terrain.GroundPainter`, which bakes the ground into cached
        chunks so a frame costs the same whether the island is two thousand pixels
        across or twelve thousand.  Water is the one thing a baked surface cannot
        carry, so the painter re-marks it each frame, within the view only.

        @param screen: Destination surface
        @param camera: Camera translating world coordinates into screen space
        @param time_ms: Clock value driving the water animation
        """
        if self.terrain_map is None:
            screen.fill(config.COLORS['grass_green'])
            return
        if self._ground is None:
            self._ground = terrain.GroundPainter(self.terrain_map, self.seed)
        self._ground.draw(screen, camera, time_ms)

    def draw_bridge_decks(self, screen, camera) -> None:
        """
        Draw the decks the hero walks over: the bridges and the harbour jetty.

        Both are ground to be walked on rather than scenery to be walked round,
        so both go above the water and below the hero's feet - which is the same
        reason neither of them is solid, and why both their decks are in
        :meth:`_decks`.

        @param screen: Destination surface
        @param camera: Camera translating world coordinates into screen space
        """
        for obj in self.bridges:
            obj.draw(screen, camera)
        if self.departure is not None:
            for obj in self.departure.objects:
                if obj.kind == "pier":
                    obj.draw(screen, camera)


    def __repr__(self):
        """Debug representation listing the world size and object counts."""
        return "<Forest %dx%d trees=%d boulders=%d spots=%d>" % (
            self.width, self.height, len(self.trees), len(self.boulders),
            len(self.hiding_spots))

    # -- documented ``generate_forest`` dict interface ----------------------
    # The architecture contract returns a plain dict; ``Forest`` is a richer
    # object, so the mapping protocol below lets legacy call sites keep reading
    # ``forest['trees']`` unchanged. ``len()`` still counts placed objects,
    # which is what the gameplay code expects.
    def __getitem__(self, key: str):
        """Read one key of the documented ``generate_forest`` dict shape."""
        return self.as_dict()[key]

    def get(self, key: str, default=None):
        """
        Mapping style ``get`` against the documented dict shape.

        @param key: One of the documented ``generate_forest`` keys
        @param default: Value handed back when *key* is not part of the shape
        @returns The requested part of the forest, or *default*
        """
        return self.as_dict().get(key, default)

    def keys(self) -> list:
        """
        Keys of the documented ``generate_forest`` dict shape.

        @returns The five mapping keys in their documented order
        """
        return ['trees', 'boulders', 'road', 'river', 'bridge']

    def items(self) -> list:
        """
        ``(key, value)`` pairs of the documented dict shape.

        @returns One pair per documented key, in ``keys()`` order
        """
        data = self.as_dict()
        return [(key, data[key]) for key in self.keys()]

    def __contains__(self, key) -> bool:
        """Membership test against the documented dict keys."""
        return key in self.keys()

    def __iter__(self):
        """Iterate the documented dict keys."""
        return iter(self.keys())

    def __len__(self) -> int:
        """Number of placed terrain objects (not the dict key count)."""
        return len(self.objects)


class ForestGenerator(object):
    """
    Build the island the game is played on.

    ``generate_forest(width, height)`` raises a piece of country - an island, its
    uplands, its rivers and ponds - settles villages on the ground that will hold
    them, routes the roads that join them and bridges the water those roads cannot
    go round, then plants the trees and boulders the creatures hide in around the
    clearings all that leaves behind.  Every value is drawn from a seeded
    :class:`random.Random`, so the same seed reproduces exactly the same island.
    """

    #: Ground pixels consumed by one tree (drives the tree count).
    TREE_DENSITY_AREA = 11000
    #: Ground pixels consumed by one boulder cluster.
    CLUSTER_DENSITY_AREA = 62000
    #: Boulder-to-boulder spacing kept inside one cluster (pixels).
    CLUSTER_SPACING = 74
    #: Inclusive range of boulders dropped per cluster (design: two to four).
    BOULDERS_PER_CLUSTER = (2, 4)
    #: Clearance kept between two boulders of the same cluster (pixels).
    BOULDER_SPACING = 46
    #: Ground kept clear round a village beyond the radius it owns (pixels).  The
    #: clearing is where the trees stop, and this margin is the garden ground and
    #: the hedge between the last wall and the first trunk.
    VILLAGE_MARGIN = 46
    #: Terrain a tree may take root in.  Beach and mountain rock are ground that
    #: grows shingle and lichen rather than a canopy, and a pine standing in the
    #: tideline is the signature of a map filled in rather than grown.
    TREE_GROUND = (terrain.GRASS, terrain.MEADOW, terrain.SCRUB)
    #: Terrain a boulder may sit on.  Rock and sand are included: a scree slope
    #: with nothing loose on it and a beach with nothing on it are the two things
    #: boulders exist to be.
    BOULDER_GROUND = (terrain.GRASS, terrain.MEADOW, terrain.SCRUB, terrain.ROCK,
                      terrain.SAND)
    #: Walking room kept clear on every side of a bridge deck: the hero's body plus
    #: room to turn, so scenery can never wall a crossing off.
    BRIDGE_CORRIDOR = config.PLAYER_SIZE[0] + 24
    #: Extra corridor cleared on each further attempt to reconnect the villages.
    TRACK_CARVE_STEP = 40
    #: How many times the road corridor may be widened to reopen the island.
    TRACK_CARVE_TRIES = 3
    #: What may be taken out of the road corridor to reopen it.  Trees and boulders
    #: are the scenery that was planted after the road and has no opinion about it.
    #: Props - the cart, the fence, the drying rack - are the village's movable
    #: clutter, and a village that has parked a cart in its own entrance is a village
    #: that would have moved the cart itself.  Houses are not on the list: a house
    #: that stands in the lane is a mistake the layout made before the net ran, and
    #: knocking it down to reopen a road the hero will walk down twice is the cure
    #: killing the patient.
    TRACK_CARVE_KINDS = ("tree", "boulder", "prop")
    #: How many decks one island may be given to join itself back together, and
    #: how far a deck may be asked to reach.
    #:
    #: A river is now as wide as three of the hero standing shoulder to shoulder,
    #: which is the whole point of asking for it and also the whole problem: the
    #: hero will not step into water, and there is no swimming in a game about a
    #: lasso.  So every channel cut is a wall, and the island's existing guarantee
    #: - which reopens roads by taking trees out of them - has no answer at all for
    #: a wall made of water.  Cutting enough of them left heroes standing in a
    #: paddock, unable to reach their own boat.  What the world does about it is
    #: build the thing a river has always had: a crossing.
    CROSSING_TRIES = 8
    #: How far a deck may be asked to reach, in pixels.  Set by the width of a
    #: river rather than by what carpentry could manage: three bodies abreast plus
    #: the two banks they sit between, with room to spare for a crossing taken at an
    #: angle.  A wider sheet of water than this is a lake, and a lake is not crossed
    #: on a footbridge - that is what the boat in the harbour is for.
    CROSSING_REACH = 260
    #: The bearings a pair of banks is looked for along.  It used to probe the two
    #: axes of the grid and no further - east-and-west and north-and-south - which
    #: suits a channel cut by hand and suits a river that has gone where the land
    #: told it not at all: a river running north-east has no two banks facing one
    #: another due east or due north within any distance a deck could span, and the
    #: island then keeps a field the hero can only look at across the water because
    #: the siting was blind to one angle.  The diagonals are probed as well and
    #: costed as the longer walk they are, so a deck is still squared to the water
    #: wherever a square crossing exists to be had.
    CROSSING_BEARINGS = ((1, 0), (0, 1), (1, 1), (1, -1))
    #: Share of the walkable ground that may be left on the far side of a river
    #: with no crossing.  Not zero, because a pocket of two or three cells between
    #: two bends is a rock the hero can look at and hardly a grievance, and chasing
    #: the last few of them means building bridges nobody will ever walk over.
    CROSSING_SEVERED_SHARE = 0.02
    #: Decks laid across an island's rivers even when none of them has cut
    #: anything off.  Severance is the wrong sole measure: a river that the hero
    #: can walk around at its source is not severing a thing, and yet a country
    #: where a river is crossed nowhere but the one cart road is a country the
    #: player experiences as a corridor with fields on either side of it.  A
    #: handful of footbridges is what makes the same island walkable at a glance.
    CROSSINGS_MIN = 5
    #: How far apart two footbridges must stand, in pixels.  Two decks within
    #: throwing distance of each other read as one crossing with a spare, so the
    #: net is kept apart by roughly a screen and a half, which pushes the decks out
    #: along the water rather than letting them pile up at the first narrow neck.
    CROSSING_SPACING = 460
    #: How far apart a rescue deck must stand from one already standing.  Less than
    #: :attr:`CROSSING_SPACING`, because a causeway is aimed at ground the hero
    #: cannot reach and cannot be expected to land near anybody's door; more than
    #: nothing, because a second deck laid beside the first is one bridge that was
    #: built twice, which is the one thing about a bridge that everyone notices.
    RESCUE_SPACING = 220
    #: How far a deck may reach when it is laid to win back ground the island has
    #: cut itself off from.  Longer than a footbridge on purpose: at that point the
    #: choice is between a causeway and a permanent piece of the map the hero will
    #: never see, and a long bridge over a wide river is a thing bridges have always
    #: been.  :attr:`CROSSING_REACH` still governs the crossings laid for comfort,
    #: which should be the cheap ones.
    CAUSEWAY_REACH = 460
    #: How many times the island is surveyed for ground the scenery has sealed
    #: away.  Each survey rebuilds the reach maps and cuts up to
    #: :attr:`POCKETS_PER_SURVEY` doorways, so this is a bound on the measuring
    #: rather than on the carpentry: an island runs out of openable pockets long
    #: before it runs out of surveys.
    POCKET_TRIES = 10
    #: How many doorways one survey of the island may cut before the ground is
    #: measured again.  One, which is what it has always been and what the
    #: measurement says it should be: cutting four or six per survey on the theory
    #: that the reach maps are the expensive part took down seven trees and seven
    #: boulder clusters on the survey island to win back twenty cells of grass, and
    #: `tools/smoke_forest.py` quite rightly failed for it.  A doorway is only worth
    #: cutting while the map says it opens something.
    POCKETS_PER_SURVEY = 1
    #: Ground that may be left sealed by scenery before the island stops being
    #: carved.  A patch this size is a paddock the hero can look at, not a field
    #: the round is decided in, and chasing the last of them means an island with
    #: no trees left on it.
    POCKET_GROUND = 24
    #: Width of the footpath laid to ground the scenery has sealed, in world pixels:
    #: the hero's body and a hand's width of verge, which is what a track worn by
    #: walking looks like rather than the road a cart would take.
    FOOTPATH_WIDTH = config.PLAYER_SIZE[0] + 12
    #: How many tracks one island may be given before the island is decided to be
    #: genuinely cut off rather than merely overgrown, and how far one may be asked
    #: to run before it is a road wearing boots.
    FOOTPATHS_MAX = 12
    FOOTPATH_REACH = 260
    #: A field this size, in reach cells, is a paddock the hero can look at rather
    #: than a place worth walking to, and gets no track of its own.
    FOOTPATH_FIELD = 8
    #: Scale factors applied to :data:`config.TREE_SIZE` when rendering trees.
    TREE_SCALES = (0.82, 1.0, 1.24)
    #: Scale factors applied to :data:`config.BOULDER_SIZE` for boulders.
    BOULDER_SCALES = (0.78, 1.0, 1.26)
    #: Distinct sprites drawn per species and scale (many objects share them).
    SPRITES_PER_RECIPE = 2
    #: Centre-to-centre distance kept between two trunks (pixels).  Stated outright
    #: rather than derived from the candidate grid, because the grid decides how many
    #: trees are *offered* to the planter and this decides how close they may then
    #: stand: an island is made woodier by offering more slots, not by planting them
    #: nearer together.  Anything below about two body widths and the canopy starts
    #: sealing pockets the hero cannot walk into.
    TREE_SPACING = 52
    #: Ground area one candidate tree slot is offered for (pixels).  Deliberately
    #: far denser than :data:`config.TREE_DENSITY_AREA`: most slots go unanswered on
    #: an island because they fall in the sea, up a cliff, under a road or inside a
    #: village, and a grid counted out at the planting density leaves the woods
    #: half-empty on exactly the ground that wanted trees.
    TREE_SLOT_AREA = 2500
    #: Number of times a blocked slot is nudged before it is given up on.
    PLACEMENT_RETRIES = 3
    #: Height fraction of a tree where a creature crouches (0 = sprite top).
    TREE_HIDE_FRACTION = 0.46
    #: Height fraction of a boulder where a creature curls up.
    BOULDER_HIDE_FRACTION = 0.80
    #: Water hiding spots the island's rivers and ponds offer, however much water
    #: there is.  Taking every third water cell would give hundreds of spots on a
    #: world with a long river in it, which drowns out the trees and boulders the
    #: weighting is meant to keep dominant.
    WATER_SPOT_BUDGET = 90

    def __init__(self, seed: int = None):
        """
        Create a generator.

        @param seed: RNG seed; a fresh random one is chosen when omitted
        """
        self.seed = int(seed) if seed is not None else random.randrange(1, 2 ** 31)
        self.rng = random.Random(self.seed)

    def generate_forest(self, width: int = None, height: int = None,
                        departure: str = "auto") -> Forest:
        """
        Generate a complete, walkable island with a way off it.

        Seven passes, in this order, because each one reads what the last left:

        1. the ground is raised - the island, its uplands, its drainage - and the
           terrain ids derived from it, because everything after this is decided by
           where the sea, the rivers and the cliffs end up,
        2. the island is settled: villages sited on ground that will hold them,
           roads routed round the water they cannot cross, and a crossing recorded
           wherever a road has to go over it,
        3. the buildings and the bridge decks are stood up as objects, because a
           footprint on a mask can neither be drawn nor walked against,
        4. the hero is put where it will have somewhere to walk to, and the way off
           the island is stood at the coast or on the flat ground that pass four
           has now made safe to ask about - before the scenery, because the
           scenery is planted around both clearings and cannot be if they are not
           known yet,
        5. trees and boulders, the only pass that needs nothing but the ground and
           the clearings the earlier ones left behind,
        6. the water is bridged - once for the sake of the walking, and once again
           wherever the island had cut a piece of itself off - and the pockets of
           ground the planting has closed over are cut open again,
        7. the roads are proved walkable and, if they are not, cut back open, and
           the path to the vessel is cut open the same way.

        @param width: World width in pixels, defaults to config.FOREST_WIDTH
        @param height: World height in pixels, defaults to config.FOREST_HEIGHT
        @param departure: ``"harbour"``, ``"airfield"``, or ``"auto"`` to let the
            island decide; a kind that cannot be sited falls back to the other
        @returns Populated :class:`Forest`, also readable as the documented
            ``generate_forest`` dict
        """
        width = int(width or config.FOREST_WIDTH)
        height = int(height or config.FOREST_HEIGHT)
        self.rng = random.Random(self.seed)
        forest = Forest(width, height, self.seed)
        forest.terrain_map = self._raise_ground(forest)
        crossings = self._settle(forest)
        self._add_buildings(forest)
        self._add_bridges(forest, crossings)
        self._settle_spawns(forest)
        forest.spawn_point = self._choose_spawn(forest)
        self._stand_departure(forest, departure)
        self._place_trees(forest)
        self._place_boulder_clusters(forest)
        # Scenery first, water second, because the two are cured differently and
        # only one of the cures is visible from the far shore.  A pocket the trees
        # sealed is opened by taking a trunk out, which costs the island nothing it
        # wanted; ground the water cut off is answered with a deck, which is a
        # permanent piece of joinery across the view.  Run in the other order, the
        # crossing pass measures severance before the scenery has been asked to move,
        # and starts bridging its way out of woods.
        unsealed = self._unseal_pockets(forest)
        if unsealed:
            _logger.info("Cut %d doorway(s) into ground the scenery had sealed "
                         "away", unsealed)
        # Ground that no amount of felling opens - a lip, a heath packed too tight for
        # a body, a band of marsh - is answered the way a village would answer it, with
        # a track worn across it.  This runs before the crossing pass for the same
        # reason the carpentry does: ground opened by a footpath is ground that no
        # longer needs a bridge paid out for it.
        tracks = self._footpaths(forest)
        if tracks:
            _logger.info("Wore %d footpath(s) across ground the island had sealed",
                         tracks)
        self._guarantee_crossings(forest)
        self._guarantee_roads(forest)
        self._guarantee_departure(forest)
        self._register_hiding_spots(forest)
        _logger.info("Generated island %dx%d seed=%d: %d objects, %d villages, "
                     "%d hiding spots", forest.width, forest.height, forest.seed,
                     len(forest.objects), len(forest.villages),
                     len(forest.hiding_spots))
        return forest

    # -- geography ----------------------------------------------------------
    def _raise_ground(self, forest: Forest) -> terrain.TerrainMap:
        """
        Raise the island the world is going to stand on.

        @param forest: World being generated
        @returns The finished :class:`terrain.TerrainMap`
        """
        ground = terrain.TerrainMap(forest.width, forest.height)
        build_geography(self.rng, ground)
        return ground

    def _settle(self, forest: Forest) -> list:
        """
        Site the villages, route the roads between them and find the crossings.

        @param forest: World being settled, ground already raised
        @returns The crossings the roads will need, as recorded by
            :func:`build_settlements`, before anything is built over them
        """
        places, tracks, crossings = build_settlements(self.rng,
                                                      forest.terrain_map)
        forest.villages = list(places)
        forest.tracks = list(tracks)
        return list(crossings)

    # -- buildings and crossings --------------------------------------------
    def _add_buildings(self, forest: Forest) -> None:
        """
        Stand each village's houses and props up as objects in the world.

        The layout pass worked out where everything goes and the settlement pass
        trampled the green into the ground, but a footprint on a mask is not yet a
        building: it has to be drawn, and the hero has to be unable to walk through
        it.  So every one becomes a :class:`TerrainObject` carrying the artwork the
        village painter knows how to make, sitting on exactly the rectangle the
        layout chose - which is also what keeps the collision box honest, since the
        sprite is asked for at the footprint's own size rather than at some nominal
        one that would leave the walls standing where the door is.

        @param forest: World being built up, villages already sited
        """
        for place in forest.villages:
            for item in place.buildings:
                footprint = item["rect"]
                size = (footprint.width, footprint.height)
                collision = None
                if item["kind"] == "house":
                    art = village.create_house_sprite(
                        size=size, shape=item["shape"], roof=item.get("roof"),
                        wall=item.get("wall"), seed=item["seed"],
                        lit=item.get("lit", False))
                    # A roundhouse thatch hangs further out than a cottage eave,
                    # so the wall the hero runs into is worked out from the shape
                    # the house was actually drawn in rather than from a guess.
                    collision = village.house_wall_rect(footprint,
                                                        shape=item["shape"])
                else:
                    art = village.create_prop_sprite(kind=item["prop"],
                                                     size=size,
                                                     seed=item["seed"])
                forest.add(TerrainObject(item["kind"],
                                         (footprint.left, footprint.top), art,
                                         collision=collision))

    def _add_bridges(self, forest: Forest, crossings) -> None:
        """
        Lay a deck across every stretch of water a road was made to cross.

        The crossing record says where the road meets the water, which way the
        channel runs and how far the wet ground reaches; the deck has to be a sprite
        wide enough to walk along and long enough to land on both banks.  Getting
        that length wrong is the classic failure of a generated bridge - a deck that
        stops at the edge of the water leaves the hero walking into the river at one
        end and out of it at the other, and because the walk code refuses to move
        into blocked ground it simply stops there with no way back but the way it
        came.

        @param forest: World being built up, roads already routed
        @param crossings: One dict per water stretch, from :func:`build_settlements`
        """
        for crossing in crossings or ():
            # The sprite is painted as a bridge walked along its own width and then
            # turned through a right angle for a crossing walked up and down the
            # screen, so the span is always passed as the width and the walking
            # direction is what selects the orientation.  A channel that runs east
            # and west is therefore crossed "vertically".
            channel = str(crossing.get("orientation", "horizontal"))
            walking = "vertical" if channel == "horizontal" else "horizontal"
            size = (max(34, int(crossing["length"])),
                    max(24, int(crossing["width"])))
            seed = self.rng.randrange(1, 4096)
            bearing = crossing.get("bearing") or ()
            angled = _is_diagonal(bearing)
            if angled:
                # Painted east-west and then turned to the water.  A deck squared to
                # the grid across a channel that runs athwart it lands one end on the
                # bank and the other in the river, and the planks - which are part of
                # the sprite - stay square to the walking either way, which is the
                # only reason the turn costs nothing but the rotation.
                art = sprites.create_bridge_sprite(size, "horizontal", seed=seed)
                art = pygame.transform.rotate(
                    art, -math.degrees(math.atan2(float(bearing[1]),
                                                  float(bearing[0]))))
            else:
                art = sprites.create_bridge_sprite(size, walking, seed=seed)
            centre = (int(crossing["x"]), int(crossing["y"]))
            left = centre[0] - art.get_width() // 2
            top = centre[1] - art.get_height() // 2
            deck = TerrainObject('bridge', (left, top), art, solid=False,
                                 hide_offset=(art.get_width() // 2,
                                              art.get_height() // 2))
            if angled:
                # What the deck walks on is not the box it is drawn in, and the walk
                # code needs the difference, see :func:`_deck_footprints`.
                run = math.hypot(float(bearing[0]), float(bearing[1]))
                deck.deck = (centre, (float(bearing[0]) / run,
                                      float(bearing[1]) / run),
                             float(size[0]), float(size[1]))
            forest.add(deck)

    def _standable_near(self, forest: Forest, near, limit: int = None,
                        box=None) -> tuple:
        """
        Walk outward in rings from *near* until the hero finds ground it fits on.

        @param forest: World being searched
        @param near: ``(x, y)`` to search out from
        @param limit: How far out to look, or None for the whole world
        @param box: Box to test, default the hero's own
        @returns ``(x, y)`` box centre, or None when nothing within reach holds
        """
        probe = box or pygame.Rect(0, 0, *config.PLAYER_SIZE)
        step = max(8, int(forest.terrain_map.cell) if forest.terrain_map else 16)
        furthest = limit or max(forest.width, forest.height)
        for radius in range(step, max(step + 1, int(furthest)), step):
            for slice_index in range(24):
                angle = math.tau * slice_index / 24.0
                probe.center = (int(near[0] + math.cos(angle) * radius),
                                int(near[1] + math.sin(angle) * radius))
                if not forest.is_blocked(probe):
                    return probe.center
        return None

    def _settle_spawns(self, forest: Forest) -> None:
        """
        Move any village's arrival point off the ground the hero cannot stand on.

        A village chooses its own arrival point from the shape of its own clearing,
        and it does so before the houses have sprites, before the trees are planted
        and without ever having a body to try the ground with.  Anything left standing
        on that point - a wall the layout thought was a gap, a pond the site survey
        missed - then swallows the point whole, and a village whose arrival point is
        inside a wall is a village that cannot be walked to, however good the road
        into it is.

        @param forest: World being populated, buildings already standing
        """
        box = pygame.Rect(0, 0, *config.PLAYER_SIZE)
        for place in forest.villages:
            box.center = place.spawn_point
            if not forest.is_blocked(box):
                continue
            found = self._standable_near(forest, place.spawn_point,
                                         limit=int(place.radius) + 40, box=box)
            if found is None:
                _logger.warning("Village at (%d, %d) has no ground the hero can "
                                "stand on", place.x, place.y)
                continue
            place.spawn_point = found

    def _choose_spawn(self, forest: Forest) -> tuple:
        """
        Stand the hero in a village, on ground it can actually occupy.

        A village is the natural place to arrive: it is where the roads meet, and it
        is the one part of the island already promised to be open.  The walk code
        refuses to move a body out of blocked ground, so a hero dropped with its box
        overlapping a wall is stuck in that wall for the rest of the round, and the
        advertised point is only trusted once it has been tried with the hero's own
        collision box.

        @param forest: World being populated, spawn points already settled
        @returns ``(x, y)`` world point the hero can be centred on
        """
        box = pygame.Rect(0, 0, *config.PLAYER_SIZE)
        for place in forest.villages:
            box.center = place.spawn_point
            if not forest.is_blocked(box):
                return (int(place.spawn_point[0]), int(place.spawn_point[1]))
        found = self._standable_near(forest, (forest.width // 2,
                                              forest.height // 2))
        if found is not None:
            return found
        _logger.warning("No standable ground found; spawning at the world centre")
        return (forest.width // 2, forest.height // 2)

    # -- the way off the island -------------------------------------------------
    def _stand_departure(self, forest: Forest, wanted: str = "auto"):
        """
        Stand the vessel the hero has to reach in order to leave the island.

        An island gets a harbour or an airfield, whichever of the two the ground
        it was handed can actually provide.  The preference is the caller's, made
        on the island's number so that a run of them shows the player both; but a
        coast with nowhere to drive a jetty, or an island whose flat ground is all
        spoken for by villages, is not a reason to hand the player an island they
        cannot leave.  So the wanted kind goes first, the other is the safety net,
        and each is tried site by site rather than once and done.

        @param forest: World being built, its spawn already chosen
        @param wanted: ``"harbour"``, ``"airfield"`` or ``"auto"``
        @returns The :class:`Departure` that was stood, or None when the island
            genuinely has no way off it
        """
        order = list(config.DEPARTURE_KINDS)
        if wanted in order:
            order = [wanted] + [kind for kind in order if kind != wanted]
        elif wanted and wanted != "auto":
            order = [wanted]
        else:
            self.rng.shuffle(order)
        for kind in order:
            built = (self._stand_harbour(forest) if kind == "harbour"
                     else self._stand_airfield(forest))
            if built is not None:
                forest.departure = built
                _logger.info("Island %dx%d is left by %s at %d,%d",
                             forest.width, forest.height, built.kind,
                             built.board_point[0], built.board_point[1])
                return built
        # Neither kind would site, and a warning is not a way off.  Every beach the
        # harbour could have used is either the wrong shape of coast or ground the
        # hero cannot walk to, and the second of those is scenery's fault - so the
        # scenery is asked to move, once, before the island is declared a dead end.
        built = self._beach_a_way_off(forest)
        if built is not None:
            forest.departure = built
            _logger.info("Island %dx%d was cut a way off by force: %s at %d,%d",
                         forest.width, forest.height, built.kind,
                         built.board_point[0], built.board_point[1])
            return built
        _logger.warning("Island %dx%d has no way off it: neither a harbour beach "
                        "nor flat ground for a strip could be sited",
                        forest.width, forest.height)
        return None

    def _sea_bearing(self, forest: Forest, col: int, row: int, reach: int):
        """
        The direction the sea lies from one beach cell, if it lies anywhere.

        A jetty needs both sides of the coast to cooperate.  The water has to run
        away from the cell for as far as the jetty means to walk over it, or the
        boat ends up moored on the dry sand; and the land behind it has to be dry
        for a couple of cells, or the shore end of the deck is landed in a river
        mouth, a cliff, or the sea itself - which the hero then cannot walk to.

        @param forest: World being searched
        @param col: Column of the beach cell
        @param row: Row of the beach cell
        @param reach: How many cells of water the jetty will run over
        @returns ``(name, dx, dy)`` bearing, or None when no way works
        """
        tmap = forest.terrain_map
        for name, dx, dy in PIER_BEARINGS:
            wet = 0
            for step in range(1, reach + 1):
                index = tmap.cell_index(col + dx * step, row + dy * step)
                if index < 0 or tmap.grid[index] not in SEA_TERRAIN:
                    break
                wet += 1
            if wet < reach:
                continue
            ashore = True
            for step in (1, 2):
                index = tmap.cell_index(col - dx * step, row - dy * step)
                if index < 0 or tmap.grid[index] in terrain.BLOCKING_TERRAIN:
                    ashore = False
                    break
            if ashore:
                return (name, dx, dy)
        return None

    def _harbour_footprint(self, forest: Forest, x: int, y: int, bearing):
        """
        Lay a jetty and its boat out on the ground and see whether both fit.

        The whole harbour is measured here, once, so that a beach which cannot
        carry one is struck out while the sites are being gathered rather than
        after the generator has committed to trying it.  That distinction matters
        more than it sounds: the sites are ranked by how far they are from where
        the hero wakes up, and the far side of an island is exactly where its
        corners are, so a beach that cannot physically hold a jetty is also the
        kind of beach a distance ranking keeps putting at the top of the list.
        Measured first, the ranking only ever chooses between harbours that work.

        The deck is laid with its shore end one cell inland, so the first plank is
        on sand the hero has already been walked on, and its head ends out over the
        water the piles are standing in.  The boat lies up alongside the head rather
        than end-on to it, which is how a boat is tied to a jetty and what keeps the
        water it needs down to the strip the jetty already proved is there - a boat
        moored off the end of a jetty needs the sea to run on for twice as far, and
        half the island's beaches cannot offer that.

        @param forest: World being searched
        @param x: Centre x of the beach cell the jetty is driven from
        @param y: Centre y of that cell
        @param bearing: ``(name, dx, dy)`` as returned by :meth:`_sea_bearing`
        @returns Dict of name, pier, deck, head, boat and hull, or None when it
            will not all fit on the island and float on the sea
        """
        tmap = forest.terrain_map
        name, dx, dy = bearing
        cell = max(1, tmap.cell)
        pier_w, pier_h = config.PIER_SIZE
        boat_w, boat_h = config.BOAT_SIZE
        # A jetty is painted running east and turned through a right angle rather
        # than drawn on an arbitrary bearing, so its footprint is the sprite's box
        # with the two dimensions swapped on a north or south reach.
        width, height = ((pier_w, pier_h) if dx else (pier_h, pier_w))
        left = x - width // 2 + dx * (width // 2 - cell)
        top = y - height // 2 + dy * (height // 2 - cell)
        pier = pygame.Rect(left, top, width, height)
        if not (0 <= pier.left and 0 <= pier.top
                and pier.right <= forest.width
                and pier.bottom <= forest.height):
            return None
        deck = sprites.pier_deck_rect(pier)
        along = width if dx else height
        inset = min(width, height) // 3
        head_x = deck.centerx + dx * (along // 2 - inset)
        head_y = deck.centery + dy * (along // 2 - inset)
        moor = min(width, height) // 2 + boat_w // 3
        boat = pygame.Rect(0, 0, boat_w, boat_h)
        boat.center = (head_x - dy * moor, head_y + dx * moor)
        if not (0 <= boat.left and 0 <= boat.top
                and boat.right <= forest.width
                and boat.bottom <= forest.height):
            return None
        # The hull, not the sprite: a boat's mast and rigging are painted well above
        # the waterline, and insisting the whole box be under the sea would moor the
        # boat a third of its height up the beach it is tied to.
        hull = pygame.Rect(boat.x + boat_w // 8, boat.y + boat_h * 3 // 5,
                           boat_w * 3 // 4, max(6, boat_h // 4))
        if not all(tmap.value_at(px, py) in SEA_TERRAIN
                   for px, py in ((hull.left, hull.top), (hull.right, hull.top),
                                  (hull.left, hull.bottom),
                                  (hull.right, hull.bottom), hull.center)):
            return None
        return {'name': name, 'pier': pier, 'deck': deck,
                'head': (head_x, head_y), 'boat': boat, 'hull': hull}

    def _harbour_sites(self, forest: Forest) -> list:
        """
        Every beach a jetty could be driven out from, farthest first.

        The beach is scanned on a stride rather than cell by cell: a jetty is a
        hundred and fifty pixels long and a cell is sixteen, so asking every cell
        the same question would ask it forty times over inside one hundred paces
        of the same sand.

        Distance from the arrival point is a *ranking* and not a filter, and that
        distinction is what the smallest island depends on.  A fixed "the boat must
        be five hundred pixels from where you woke up" reads well on an island two
        thousand pixels across and starves an island sixteen hundred: its beaches
        are all closer than that to the middle of it, because the middle of it is
        all there is.  Ranked, the big island still gets a boat worth walking to
        and the small one still gets a boat at all.

        @param forest: World being searched, its spawn already chosen
        @returns List of ``(x, y, footprint)`` candidate sites
        """
        tmap = forest.terrain_map
        if tmap is None:
            return []
        cell = max(1, tmap.cell)
        span = min(forest.width, forest.height)
        reach = max(2, int(config.PIER_REACH_CELLS))
        stride = max(1, int(round(config.PIER_SIZE[0] / float(cell) / 5.0)))
        spawn = forest.spawn_point
        wanted = min(max(1, int(config.DEPARTURE_MIN_SPAWN_DISTANCE)),
                     int(span * 0.35))
        # A jetty driven through a village is refused outright, but the village's
        # *influence* is not: on a small island the beach a harbour could use is
        # the same beach the village was sited on, because both want flat ground
        # next to the sea.  So the hard rule is only that the buildings themselves
        # are not in the way, and the soft one - applied by ranking - is that a
        # harbour wants a stretch of sand to itself.
        hard = max(0, int(config.DEPARTURE_HARD_CLEAR))
        scored = []
        for x, y, col, row in tmap.open_cells(terrain.SAND):
            if col % stride or row % stride:
                continue
            near_village = min([math.hypot(x - place.x, y - place.y)
                                - place.radius for place in forest.villages]
                               or [1e9])
            if near_village < hard:
                continue
            bearing = self._sea_bearing(forest, col, row, reach)
            if bearing is None:
                continue
            footprint = self._harbour_footprint(forest, x, y, bearing)
            if footprint is None:
                continue
            # A beach the hero cannot walk to is not a harbour, it is a view of a
            # boat.  The question is asked of the jetty's shoreward end rather than
            # of the sampled sand cell, because the beach is only a few cells wide
            # and a hero box centred on one of them overlaps the sea and so counts
            # as nowhere to stand - which would refuse every beach on the island.
            # Any reachable footing anywhere along the pier's own footprint is
            # enough to get onto it; the deck's far end is proved separately, once
            # the deck exists to be walked on.
            #
            # Asking here rather than only in the siting loop costs one rectangle
            # lookup against a reachability map built once for the whole island, and
            # that is what makes it affordable to work the candidate list all the way
            # down instead of giving up after the first handful - and the first
            # handful of a list sorted farthest-first is exactly the handful most
            # likely to be on the far side of a gorge.
            if not forest.reachable_in(footprint['pier']):
                continue
            scored.append((math.hypot(x - spawn[0], y - spawn[1])
                           + min(max(0.0, near_village),
                                 float(config.DEPARTURE_MIN_VILLAGE_DISTANCE)),
                           x, y, footprint))
        return self._ordered_sites(scored, wanted)

    def _ordered_sites(self, scored: list, wanted: float) -> list:
        """
        Order candidate sites so the far ones are tried first, but not first.

        The farthest half is shuffled and offered before the nearer half, which
        gets the errand the departure is meant to be without the harbour sitting
        on the same beach every single island: the shuffle is the run's own RNG, so
        a seed still gets the same harbour every time it is grown.

        @param scored: ``(distance, x, y, detail)`` tuples, any order
        @param wanted: The distance a site is preferred for reaching, in pixels
        @returns List of ``(x, y, detail)`` in the order they should be tried
        """
        scored.sort(key=lambda entry: entry[0], reverse=True)
        pool = [entry for entry in scored if entry[0] >= wanted] or scored
        half = max(1, (len(pool) + 1) // 2)
        head, tail = pool[:half], pool[half:]
        self.rng.shuffle(head)
        self.rng.shuffle(tail)
        return [(x, y, detail) for _distance, x, y, detail in head + tail]

    def _stand_harbour(self, forest: Forest):
        """
        Drive a jetty out from a beach and moor the island's boat off its head.

        The jetty is the whole of the harbour.  The hero crosses the sand, walks
        the planks - the one place on the island where the sea is walked over
        rather than round - and steps into the boat from the mooring head, so the
        gangway point the game asks about is the head itself rather than the
        beach, because the head is the only ground a body can stand on and be
        *at* the boat.  The boat is therefore moored off the head and not dragged
        up on the sand beside it: a beached boat is a sunken one with better
        manners.

        A candidate is rejected rather than fudged when the deck would be driven
        through something already standing, or when the head cannot be stood on or
        walked to.  An island whose boat cannot be reached is an island the player
        has to abandon without knowing why, and that is a worse outcome than a
        slightly less pretty harbour.

        @param forest: World being built, its spawn already chosen
        @returns The :class:`Departure`, or None when no beach would do
        """
        sites = self._harbour_sites(forest)
        if forest.terrain_map is None or not sites:
            return None
        radius = max(0, int(config.DEPARTURE_CLEAR_RADIUS))
        hero = pygame.Rect(0, 0, *config.PLAYER_SIZE)
        turns = {"east": 0, "west": 180, "north": 90, "south": 270}
        for _x, _y, site in sites[:max(1, int(DEPARTURE_TRIES))]:
            pier, deck = site['pier'], site['deck']
            head_x, head_y = site['head']
            boat, hull = site['boat'], site['hull']
            if any(obj.solid and obj.rect.colliderect(pier)
                   for obj in forest.objects):
                continue
            art = sprites.create_pier_sprite(
                (pier.width, pier.height) if site['name'] in ("east", "west")
                else (pier.height, pier.width),
                seed=self.rng.randrange(1, 8192))
            if turns.get(site['name']):
                art = pygame.transform.rotate(art, turns[site['name']])
            pier_obj = TerrainObject('pier', (pier.x, pier.y), art, solid=False,
                                     hide_offset=(head_x - pier.x,
                                                  head_y - pier.y))
            boat_obj = TerrainObject(
                'boat', (boat.x, boat.y),
                sprites.create_boat_sprite(config.BOAT_SIZE, frame=0,
                                           seed=self.rng.randrange(1, 8192)),
                collision=hull)
            clear = pier.union(boat).inflate(radius, radius)
            departure = Departure('harbour', boat_obj, decks=[deck],
                                  board_point=(head_x, head_y), clear=clear,
                                  objects=[pier_obj, boat_obj])
            # The departure is hung on the world before the objects are added and
            # the site proved, because the deck is what makes the water under it
            # standable - and the proof asks whether the hero can stand there.
            forest.departure = departure
            forest.add(pier_obj)
            forest.add(boat_obj)
            hero.center = (head_x, head_y)
            if forest.is_blocked(hero) or not forest.reachable((head_x, head_y)):
                for obj in departure.objects:
                    forest.remove(obj)
                forest.departure = None
                continue
            return departure
        return None

    def _carve_to_reach(self, forest: Forest, start, goal, room: int,
                        limit: int) -> bool:
        """
        Cut a track from sealed ground until it meets the ground the hero has.

        The line is straight, because it is a last resort and not a road: nothing
        is asked of it but that it leave the trees and arrive at ground somebody
        can already stand on.  It stops the moment it does, so an island that was
        two doorways short of being walkable does not lose a wood, and it stops at
        water, because a track that runs into a river is a swimming lesson.

        @param forest: World being cut about
        @param start: ``(x, y)`` the sealed ground, to walk away from
        @param goal: ``(x, y)`` ground the hero certainly reaches, to walk towards
        @param room: Half-width of the track, in world pixels
        @param limit: How far the track may be cut before it is given up on
        @returns True when scenery was taken down and the track ended on footed
            ground - False when there was nothing to take down, or no way through
        """
        tmap = forest.terrain_map
        dx, dy = goal[0] - start[0], goal[1] - start[1]
        run = math.hypot(float(dx), float(dy))
        if not run or tmap is None:
            return False
        ux, uy = float(dx) / run, float(dy) / run
        cell = max(1, int(tmap.cell))
        cols, rows = tmap.cols, tmap.rows
        _maps_cols, _maps_rows, _size, _standable, reached = forest._reach_maps(None)
        cleared = 0
        for walked in range(cell, max(cell, int(limit)), cell):
            x, y = start[0] + ux * walked, start[1] + uy * walked
            col, row = tmap.col_of(x), tmap.row_of(y)
            index = tmap.cell_index(col, row)
            if index < 0:
                return bool(cleared)
            if tmap.grid[index] in (terrain.WATER, terrain.OCEAN, terrain.SHOAL):
                break           # the track would have to be bridged; it is not
            if 0 <= col < cols and 0 <= row < rows and reached[row * cols + col]:
                break           # the track has joined the ground the hero has
            box = (int(x) - room, int(y) - room, room * 2, room * 2)
            for obj in forest.objects_near((x, y), room):
                if obj.kind not in self.TRACK_CARVE_KINDS:
                    continue
                if _rect_overlap(box, obj.rect):
                    cleared += self._carve_out(forest, obj)
        return bool(cleared)

    def _beach_a_way_off(self, forest: Forest):
        """
        Cut a track to a beach and stand the harbour there, or admit the dead end.

        Both kinds of departure have refused this island, which means every beach
        either has no sea to drive a jetty out into or cannot be walked to.  The
        second of those is scenery, and scenery moves.  So the beaches the hero
        cannot reach are tried nearest first - nearest because a track across the
        island is a scar, and the beach that is closest to where the hero woke up
        is the shortest scar - and a track is cut to each in turn until the normal
        siting accepts one.

        @param forest: World being built, its spawn already chosen
        @returns The :class:`Departure`, or None when no beach could be opened
        """
        tmap = forest.terrain_map
        spawn = forest.spawn_point
        if tmap is None or not spawn:
            return None
        cell = max(1, tmap.cell)
        stride = max(1, int(round(config.PIER_SIZE[0] / float(cell) / 5.0)))
        hard = max(0, int(config.DEPARTURE_HARD_CLEAR))
        room = int(self.BRIDGE_CORRIDOR)
        _cols, _rows, _size, _standable, reached = forest._reach_maps(None)
        waiting = []
        for x, y, col, row in tmap.open_cells(terrain.SAND):
            if col % stride or row % stride or reached[row * _cols + col]:
                continue            # already walkable: the siting has had its turn
            near_village = min([math.hypot(x - place.x, y - place.y)
                                - place.radius for place in forest.villages]
                               or [1e9])
            if near_village < hard:
                continue
            waiting.append((math.hypot(x - spawn[0], y - spawn[1]), x, y))
        waiting.sort()
        limit = int(math.hypot(forest.width, forest.height) * 0.6)
        for _distance, x, y in waiting[:max(1, int(self.POCKET_TRIES))]:
            if not self._carve_to_reach(forest, (x, y), spawn, room, limit):
                continue
            built = self._stand_harbour(forest)
            if built is not None:
                return built
        return None

    def _airfield_sites(self, forest: Forest, tolerance: float = 0.0) -> list:
        """
        Flat, dry, walkable ground big enough to land a plane on.

        A strip wants a rectangle about three hundred pixels by forty-five, plus a
        circle of apron to park on, and it wants both clear of the villages and the
        roads that meet in them: an airfield in a forest is a wood with an
        ambition, and an airfield on a village green is a runway with a well in the
        middle of it.

        The apron is tested alongside the strip rather than assumed, because it is
        the part the plane and the hero actually stand on.  A strip with a burn
        across it is still a strip you can walk down; an apron with a burn across it
        is a plane sitting in a river, which is what the first version of this did,
        because metalling a runway and paving a river are not the same job - the
        ground painter refuses to lay metalling over water in the first place, and
        rightly so.

        @param forest: World being searched, its spawn already chosen
        @param tolerance: Share of the ground allowed to be wet or steep
        @returns List of ``(x, y, horizontal)`` candidate sites, farthest first
        """
        tmap = forest.terrain_map
        if tmap is None:
            return []
        cell = max(1, tmap.cell)
        span = min(forest.width, forest.height)
        length = max(120, int(config.RUNWAY_LENGTH))
        width = max(28, int(config.RUNWAY_WIDTH))
        apron = max(48, int(config.APRON_RADIUS))
        stride = max(1, int(round(length / float(cell) / 4.0)))
        spawn = forest.spawn_point
        wanted = min(max(1, int(config.DEPARTURE_MIN_SPAWN_DISTANCE)),
                     int(span * 0.35)) + length // 2
        hard = max(0, int(config.DEPARTURE_HARD_CLEAR)) + apron
        scored = []
        for x, y, col, row in tmap.open_cells():
            if col % stride or row % stride:
                continue
            near_village = min([math.hypot(x - place.x, y - place.y)
                                - place.radius for place in forest.villages]
                               or [1e9])
            if near_village < hard:
                continue
            for horizontal in (True, False):
                strip, apron_box = self._airfield_boxes(x, y, horizontal)
                if strip.left < 0 or strip.top < 0 \
                        or strip.right > forest.width \
                        or strip.bottom > forest.height:
                    continue
                if apron_box.left < 0 or apron_box.top < 0 \
                        or apron_box.right > forest.width \
                        or apron_box.bottom > forest.height:
                    continue
                if not (tmap.rect_is_buildable(strip, tolerance=tolerance)
                        and tmap.rect_is_buildable(
                            apron_box, tolerance=tolerance)):
                    continue
                # The apron is where the plane and the hero both stand, so ground
                # the hero cannot walk to is ground to park nothing on.  Checked
                # here, against a map built once for the island and looked up in,
                # so every candidate can be worked rather than only the first few.
                if not forest.reachable(apron_box.center):
                    continue
                scored.append((math.hypot(x - spawn[0], y - spawn[1])
                               + min(max(0.0, near_village),
                                     float(config.DEPARTURE_MIN_VILLAGE_DISTANCE)),
                               x, y, horizontal))
                break
        return self._ordered_sites(scored, wanted)

    def _airfield_boxes(self, x: int, y: int, horizontal: bool) -> tuple:
        """
        The strip and the apron of an airfield centred on one point.

        The apron is hung off the end of the strip and to one side of it, which is
        where an apron belongs: a plane taxis off the end of a runway, turns, and
        parks beside it rather than in the middle of it, and the hero has to be able
        to walk down the whole length of the strip without going round a parked
        machine to do so.

        @param x: Centre x of the site
        @param y: Centre y of the site
        @param horizontal: True when the strip runs east-west
        @returns ``(strip, apron)`` rects in world pixels
        """
        length = max(120, int(config.RUNWAY_LENGTH))
        width = max(28, int(config.RUNWAY_WIDTH))
        apron = max(48, int(config.APRON_RADIUS))
        strip = pygame.Rect(0, 0, length, width)
        if horizontal:
            strip.center = (x, y)
            apron_box = pygame.Rect(0, 0, apron * 2, apron * 2)
            apron_box.center = (x + length // 2 - apron // 3,
                                y + apron + width // 2)
        else:
            strip.width, strip.height = width, length
            strip.center = (x, y)
            apron_box = pygame.Rect(0, 0, apron * 2, apron * 2)
            apron_box.center = (x + apron + width // 2,
                                y + length // 2 - apron // 3)
        return strip, apron_box

    def _stand_airfield(self, forest: Forest):
        """
        Metal a strip and park the island's plane on the apron beside its end.

        The strip is painted with the same metalled ground a road is and the apron
        with the same trampled ground a village green is, which is not a shortcut
        but the reason the airfield works at all: both are ground the hero can walk
        on, both are ground the scenery pass refuses to plant a tree in, and both
        are already painted by the ground painter, so the airfield arrives looking
        as though it had always been there.

        The plane is parked on the apron rather than in the middle of the strip,
        because a plane in the middle of a runway is a plane that has not been
        parked, and because the hero has to be able to walk up to its side and be
        *at* it without standing in the path it would take off along.

        The ground is asked for twice, dry first and then tolerantly, because the
        two answers want different things.  A strip laid across a burn is a strip
        the painter will not actually lay - metalling stops at the water's edge, and
        rightly does - so the first pass asks for ground with not one wet cell in
        either the strip or the apron.  Only when the island has nothing to offer
        does the second pass let a scrape of fen or a corner of shingle through, and
        even then the plane is not stood until the ground under it has been proved
        walkable, which is the test that catches what the mask cannot see.

        @param forest: World being built, its spawn already chosen
        @returns The :class:`Departure`, or None when no flat ground would do
        """
        if forest.terrain_map is None:
            return None
        for tolerance in (0.0, AIRFIELD_TOLERANCE):
            built = self._stand_airfield_on(forest, tolerance)
            if built is not None:
                return built
        return None

    def _stand_airfield_on(self, forest: Forest, tolerance: float):
        """
        Try to site an airfield, accepting ground up to *tolerance* unbuildable.

        @param forest: World being built, its spawn already chosen
        @param tolerance: Share of the strip or apron allowed to be wet or steep
        @returns The :class:`Departure`, or None when no site on this ground works
        """
        tmap = forest.terrain_map
        sites = self._airfield_sites(forest, tolerance)
        if not sites:
            return None
        plane_w, plane_h = config.PLANE_SIZE
        sock_w, sock_h = config.WINDSOCK_SIZE
        radius = max(0, int(config.DEPARTURE_CLEAR_RADIUS))
        hero = pygame.Rect(0, 0, *config.PLAYER_SIZE)
        for x, y, horizontal in sites[:max(1, int(DEPARTURE_TRIES))]:
            strip_box, apron_box = self._airfield_boxes(x, y, horizontal)
            apron_x, apron_y = apron_box.center
            plane = pygame.Rect(0, 0, plane_w, plane_h)
            plane.center = (apron_x, apron_y)
            sock = pygame.Rect(0, 0, sock_w, sock_h)
            sock.center = (apron_x - plane_w // 2 - sock_w, apron_y + 6)
            if sock.left < 0 or sock.top < 0:
                continue
            # The hero walks up to the plane from the near side of the apron, so
            # that ground is proved before anything is painted: metalling it can
            # only make it better to walk on, never worse.
            board = (plane.centerx,
                     plane.bottom + config.PLAYER_SIZE[1] // 2 + 4)
            hero.center = board
            if forest.is_blocked(hero) or not forest.reachable(board):
                continue
            if horizontal:
                points = [(strip_box.left - 8, strip_box.centery),
                          (strip_box.right + 8, strip_box.centery)]
                metalled = strip_box.height
            else:
                points = [(strip_box.centerx, strip_box.top - 8),
                          (strip_box.centerx, strip_box.bottom + 8)]
                metalled = strip_box.width
            tmap.paint_road(points, width=metalled, value=terrain.ROAD)
            tmap.paint_plaza(apron_x, apron_y, max(1, apron_box.width) // 2,
                             rng=self.rng, value=terrain.PLAZA)
            # The ground the reachability maps were built from just changed, and
            # nothing else will tell them so: the mask is not an object being
            # added, and no one invalidates a landscape.
            forest._invalidate()
            hull = pygame.Rect(plane.x + plane_w // 6, plane.y + plane_h // 2,
                               plane_w * 2 // 3, max(8, plane_h * 2 // 5))
            plane_obj = TerrainObject(
                'plane', (plane.x, plane.y),
                sprites.create_plane_sprite(config.PLANE_SIZE, frame=0,
                                            seed=self.rng.randrange(1, 8192)),
                collision=hull)
            base = pygame.Rect(sock.x + sock_w // 4, sock.bottom - 8,
                               max(4, sock_w // 2), 8)
            sock_obj = TerrainObject(
                'prop', (sock.x, sock.y),
                sprites.create_windsock_sprite(config.WINDSOCK_SIZE,
                                               frame=self.rng.randrange(4)),
                collision=base)
            clear = strip_box.union(apron_box).union(plane).union(sock)
            clear = clear.inflate(radius, radius)
            departure = Departure('airfield', plane_obj, decks=[],
                                  board_point=board, clear=clear,
                                  objects=[plane_obj, sock_obj])
            forest.departure = departure
            forest.add(plane_obj)
            forest.add(sock_obj)
            hero.center = board
            if forest.is_blocked(hero) or not forest.reachable(board):
                # The metalling stays behind: a strip with nothing parked on it
                # is untidy, and untidy beats an island the hero is trapped on.
                _logger.warning("Airfield at %d,%d could not be walked to; "
                                "trying the next site", apron_x, apron_y)
                for obj in departure.objects:
                    forest.remove(obj)
                forest.departure = None
                continue
            return departure
        return None

    # -- scenery ---------------------------------------------------------------
    def _cell_under(self, forest: Forest, x: int, y: int) -> int:
        """
        The terrain id under one world point, or open sea when off the mask.

        @param forest: World being queried
        @param x: World x coordinate in pixels
        @param y: World y coordinate in pixels
        @returns One of the terrain ids from :mod:`terrain`
        """
        tmap = forest.terrain_map
        if tmap is None:
            return terrain.GRASS
        index = tmap.cell_index(tmap.col_of(x), tmap.row_of(y))
        return terrain.OCEAN if index < 0 else tmap.grid[index]

    def _ground_will_carry(self, forest: Forest, rect, allowed) -> bool:
        """
        True when the ground a candidate would root in is ground that grows it.

        Scenery used to be scattered over the whole world and then kept off the two
        bands that had been drawn through it.  On an island the ground decides
        instead, and it decides differently for a tree than for a stone: a canopy
        stops where the shingle starts, while the scree above the treeline is
        exactly where loose rock belongs.

        @param forest: World being populated
        @param rect: ``(x, y, w, h)`` candidate box
        @param allowed: Terrain ids this kind of object may stand on
        @returns True when the object's own footing is on permitted ground
        """
        # The sample is taken at the base rather than the middle, because a sprite
        # is anchored where it meets the ground and its artwork then reaches up
        # over ground it is not standing on.
        return self._cell_under(forest, int(rect[0]) + int(rect[2]) // 2,
                                int(rect[1]) + int(rect[3]) - 2) in allowed

    def _paves(self, forest: Forest, rect) -> bool:
        """
        True when a candidate would stand on a road or a village green.

        A trunk in the middle of a metalled track is worse than untidy: the track is
        what the hero walks between villages, and one trunk in the wrong place
        narrows it below the width of a body.  The whole footprint is asked rather
        than a line drawn across its base, because ground that reaches over the edge
        of a green is ground standing on the green: the tree that passes a base-line
        test and then leans a metre of trunk over the metalling blocks the lane just
        as effectually as one planted in it, and it is the lane the hero is walking.

        @param forest: World being populated
        @param rect: ``(x, y, w, h)`` candidate box
        @returns True when the metalled or trampled surface must be kept clear
        """
        tmap = forest.terrain_map
        if tmap is None:
            return False
        top, bottom = int(rect[1]) + 1, int(rect[1]) + int(rect[3]) - 1
        left, right = int(rect[0]) + 1, int(rect[0]) + int(rect[2]) - 1
        for row in range(tmap.row_of(top), tmap.row_of(bottom) + 1):
            for col in range(tmap.col_of(left), tmap.col_of(right) + 1):
                index = tmap.cell_index(col, row)
                if index >= 0 and tmap.grid[index] in (terrain.ROAD,
                                                       terrain.PLAZA):
                    return True
        return False

    def _clear_of_village(self, forest: Forest, rect) -> bool:
        """
        True when a candidate stands clear of every village's own ground.

        A village is sited on land its people cleared, and the treeline stops where
        the clearing does.  Planting the canopy up against the houses - or on top of
        the ones already standing - throws away the one thing that makes a
        settlement read as a settlement rather than as a camp in the woods.

        @param forest: World being populated, villages already sited
        @param rect: ``(x, y, w, h)`` candidate box
        @returns True when no village claims the ground the candidate wants
        """
        for place in forest.villages:
            reach = int(place.radius) + self.VILLAGE_MARGIN
            if _rect_overlap((place.x - reach, place.y - reach, reach * 2,
                              reach * 2), rect):
                return False
        return True

    def _clear_of_bridge(self, forest: Forest, rect) -> bool:
        """
        True when *rect* does not cover a bridge deck or its landings.

        Scenery planted on the deck would both look wrong and stop the hero from
        ever crossing, and on an island a blocked crossing is not one dead end but
        the loss of whichever half of the country the road was going to.

        @param forest: World being populated
        @param rect: ``(x, y, w, h)`` candidate box
        @returns True when every crossing stays usable
        """
        room = int(self.BRIDGE_CORRIDOR)
        for bridge in forest.bridges:
            if _rect_overlap(bridge.rect, rect, room):
                return False
        return True

    # -- keeping the island connected ---------------------------------------
    def _stranded_villages(self, forest: Forest) -> list:
        """
        The villages the hero cannot walk to from the point it was dropped at.

        @param forest: World being checked, spawn already chosen
        @returns Villages with no footpath from the spawn, empty when all connect
        """
        return [place for place in forest.villages
                if not forest.reachable(place.spawn_point)]

    def _carve_out(self, forest: Forest, obj: TerrainObject) -> int:
        """
        Take one object blocking a corridor down, and its outcrop with it.

        Boulder clusters are planted as a single decision, and the planting pass
        throws away an anchor that cannot hold the smallest outcrop so that
        creatures never curl up under one lone, obvious stone.  A corridor that
        clips a single stone out of an outcrop recreates exactly the lone stone
        the planting pass refuses, so the whole knoll comes down instead: a
        cleared knoll reads as a clearing, half an outcrop reads as a mistake.

        @param forest: World being carved
        @param obj: Object whose footprint stands in the corridor
        @returns Number of objects removed
        """
        removed = 0
        for stone in forest.cluster_mates(obj) or [obj]:
            if forest.remove(stone):
                removed += 1
        return removed

    def _carve_tracks(self, forest: Forest, extra: int = 0) -> int:
        """
        Take the scenery back out of the road corridor, widening it if asked.

        Trees are planted after the roads are routed, and the planting rules keep a
        trunk off the metalled cells themselves - but a trunk standing just off the
        edge can still narrow a track below the width of the hero, and a road the
        hero cannot fit along is a road that leads nowhere.  So the corridor is
        measured in body widths rather than guessed from the width of the painted
        surface, and only the blocking footprint is taken: a canopy may overhang the
        path for the look of it as long as the trunk itself stands clear.

        @param forest: World being populated
        @param extra: Extra pixels of corridor to clear on this attempt
        @returns Number of objects removed
        """
        clearance = config.ROAD_CLEARANCE + max(0, int(extra))
        removed = 0
        for track in forest.tracks:
            for point in track.points:
                box = (point[0] - clearance, point[1] - clearance,
                       clearance * 2, clearance * 2)
                for obj in forest.objects_near(point, clearance):
                    if obj.kind not in self.TRACK_CARVE_KINDS:
                        continue
                    if _rect_overlap(box, obj.rect):
                        removed += self._carve_out(forest, obj)
        return removed

    def _terrain_cells(self, forest: Forest, maps, values) -> bytearray:
        """
        Mark every reach-grid cell whose terrain is one of the given categories.

        Scenery is deliberately not consulted.  Trees and boulders can be taken out
        - the generator already does exactly that to reopen a road - whereas ground
        cannot, so a pocket walled in by a copse is a scenery problem this guarantee
        can leave to the scenery, while ground on the far side of a channel is the
        one thing only carpentry can reach.

        @param forest: World being searched
        @param maps: ``(cols, rows, cell, standable, reached)`` from _reach_maps
        @param values: Terrain values to look for
        @returns Bytearray marking the cells that match
        """
        cols, rows, cell, standable, reached = maps
        terrain_map = forest.terrain_map
        found = bytearray(cols * rows)
        if terrain_map is None:
            return found
        grid = terrain_map.grid
        wanted = frozenset(values)
        for row in range(rows):
            base = row * cols
            for col in range(cols):
                at = terrain_map.cell_index(
                    terrain_map.col_of(col * cell + cell // 2),
                    terrain_map.row_of(row * cell + cell // 2))
                if at >= 0 and grid[at] in wanted:
                    found[base + col] = 1
        return found

    @staticmethod
    def _spread(ground, cols: int, rows: int, start: int) -> bytearray:
        """
        Flood over ground from one cell, ignoring everything standing on it.

        @param ground: Bytearray of cells the island would carry
        @param cols: Grid width in cells
        @param rows: Grid height in cells
        @param start: Cell index to start from
        @returns Bytearray of every ground cell reachable from *start*
        """
        got = bytearray(cols * rows)
        if start < 0 or not ground[start]:
            return got
        got[start] = 1
        pending = [start]
        order = 0
        while order < len(pending):
            index = pending[order]
            order += 1
            col, row = index % cols, index // cols
            for step in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                near_col, near_row = col + step[0], row + step[1]
                if not (0 <= near_col < cols and 0 <= near_row < rows):
                    continue
                near = near_row * cols + near_col
                if got[near] or not ground[near]:
                    continue
                got[near] = 1
                pending.append(near)
        return got

    def _severed_ground(self, forest: Forest) -> tuple:
        """
        Find the ground the hero has, and the part of it the island cut off.

        Widening a channel takes ground out of the world without taking a single
        cell of it off the map: the grass on the far bank is as walkable as ever and
        as far away as the other side of a river.  Nothing else in the codebase
        notices, because everything else asks "is this grass?" - which it is -
        rather than "can the hero get there?".

        The second question is asked with the hero's body, which is the only answer
        that means anything, and it is not paid for twice: the reach maps already
        hold both halves of it - ground the 40 px body fits on and ground the body
        can be walked to from the spawn - so severance is the cells that are one and
        not the other, one pass over the grid and no flood fill of its own.

        Asking with the body rather than with the terrain is also what makes this
        layer agree with the player.  Measured on terrain alone, an island is almost
        never cut: a two-cell neck of shingle between two stretches of water is
        ground, and a hero whose shoulders are wider than that is not walking over
        it.  Measured on the body, the same island reports the cuts the hero actually
        runs into - and, until the scenery has been dealt with, the pockets that the
        trees sealed, which is why :meth:`_unseal_pockets` runs before this and not
        after: a pocket that a trunk could be removed from must not be answered with
        a causeway, because that is the ugliest possible cure for a tree.

        @param forest: World being checked, spawn already chosen
        @returns ``(stranded cells, ground cells, maps, ground, reachable)``
        """
        maps = forest._reach_maps(None)
        cols, rows, _cell, standable, reached = maps
        stranded = [index for index in range(cols * rows)
                    if standable[index] and not reached[index]]
        return stranded, sum(standable), maps, standable, reached

    @staticmethod
    def _bodies(mask, cols: int, rows: int) -> list:
        """
        Every connected body of cells in a mask, biggest first.

        Biggest first, because the aim is to hand the hero back a field rather than
        a footstep, and because the handful of openings an island is allowed to be
        given are better spent on the ground that matters.

        @param mask: Bytearray of the cells worth grouping
        @param cols: Grid width in cells
        @param rows: Grid height in cells
        @returns List of bodies, each a list of cell indexes, largest first
        """
        seen = bytearray(cols * rows)
        bodies = []
        for index in range(cols * rows):
            if seen[index] or not mask[index]:
                continue
            seen[index] = 1
            body = [index]
            order = 0
            while order < len(body):
                here = body[order]
                order += 1
                col, row = here % cols, here // cols
                for step in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    near_col, near_row = col + step[0], row + step[1]
                    if not (0 <= near_col < cols and 0 <= near_row < rows):
                        continue
                    near = near_row * cols + near_col
                    if seen[near] or not mask[near]:
                        continue
                    seen[near] = 1
                    body.append(near)
            bodies.append(body)
        bodies.sort(key=len, reverse=True)
        return bodies

    def _unseal_pockets(self, forest: Forest) -> int:
        """
        Cut open the ground the scenery has sealed away from the hero.

        Widening the rivers did not so much sever the island as crowd it.  A wider
        wet band means more scrub and fen, more of the ground the clustering rules
        pack tight, and a tight pack closes over grass that is as walkable as ever
        and now has no way onto it.  Every check the generator makes asks about the
        ground, and the ground is fine - it is the approach that has gone, and what
        the hero finds is a wall of trunks with a paddock behind it.

        So this asks the hero's question instead.  Stand on the ground the hero can
        reach and walk outwards over ground, taking no notice of what is planted on
        it: the ground the hero cannot in fact stand on is the far side of a wall,
        and whatever stands between the two is scenery.  Scenery is what
        :meth:`_carve_out` was written for, one doorway at a time - and where the
        doorway is held by something that cannot be moved, the next pocket is
        tried, because a house in the way is a village's business, not this one's.

        @param forest: World being opened up, spawn already chosen
        @returns How many doorways were cut
        """
        opened = 0
        hopeless = set()
        stalled = None
        for _survey in range(self.POCKET_TRIES):
            maps = forest._reach_maps(None)
            cols, rows, cell, standable, reached = maps
            # The pockets are found on the terrain and the need for them is measured
            # with the body, and it has to be that way round.  A pocket is the grass
            # the scenery closed over *plus* the ring of green doing the closing,
            # because the doorway to cut is somewhere in that ring: leave the
            # blockers out of the mask and every pocket left is an interior with no
            # wall of its own to cut into, which is exactly what this method did
            # when it was last "improved" - it carved nothing at all, and reported
            # success while doing it.  The body is then asked the separate question
            # of whether any of this carpentry is worth another survey.
            ground = self._terrain_cells(forest, maps, terrain.OPEN_TERRAIN)
            shut = bytearray(cols * rows)
            waiting = 0
            for index in range(cols * rows):
                if ground[index] and not reached[index]:
                    shut[index] = 1
                if standable[index] and not reached[index]:
                    waiting += 1
            if waiting <= self.POCKET_GROUND:
                break           # what is left is landscape, not a locked island
            if stalled is not None and waiting >= stalled:
                break           # the last doors let nobody out: cut no more wood
            stalled = waiting
            cut = 0
            for pocket in self._bodies(shut, cols, rows):
                # Every cell of the pocket that touches ground the hero already
                # reaches is a possible doorway, not just the first one the scan
                # happens on.  One of them may be held by a house wall, and giving
                # up on the pocket because of it leaves a paddock locked behind a
                # boulder thirty paces along the same rim - which is what this
                # loop did, and what the stranded ground in
                # :file:`tools/dev/_stranded_check.py` has been counting ever since.
                rim = []
                for index in pocket:
                    if index in hopeless:
                        continue
                    col, row = index % cols, index // cols
                    if any(reached[(row + dy) * cols + col + dx]
                           for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))
                           if 0 <= col + dx < cols and 0 <= row + dy < rows):
                        rim.append(index)
                for doorway in rim:
                    point = (doorway % cols * cell + cell // 2,
                             doorway // cols * cell + cell // 2)
                    room = int(self.BRIDGE_CORRIDOR)
                    box = (point[0] - room, point[1] - room, room * 2, room * 2)
                    taken = 0
                    for obj in forest.objects_near(point, room):
                        if obj.kind not in self.TRACK_CARVE_KINDS:
                            continue
                        if _rect_overlap(box, obj.rect):
                            taken += self._carve_out(forest, obj)
                    if not taken:
                        hopeless.add(doorway)
                        continue        # try the next place along the same wall
                    opened += 1
                    cut += 1
                    break           # one doorway per pocket; the next survey re-walks
                if cut >= self.POCKETS_PER_SURVEY:
                    break           # every further cut is measured against a stale map
            if not cut:
                break               # nothing left that carpentry could open
        return opened

    def _footpaths(self, forest: Forest) -> int:
        """
        Lay a footpath to every field the island sealed away from the hero.

        :meth:`_unseal_pockets` asks whether scenery is in the way, and where it is,
        felling it opens the ground again.  That is not always the answer.  A paddock
        can be sealed by ground instead: a lip the hero's legs cannot climb, a heath
        whose trunks stand a little too close for a body to slip between, a band of
        marsh too soft to cross anywhere but at one thickness.  Nothing stands in the
        doorway, so nothing is cut, and the island keeps a field the hero can look at
        and never walk in - which the checks count as stranded ground to this day.

        So the ground is answered with the thing a village would actually make: a
        track.  Stand on the ground the hero reaches, find the sealed field nearest to
        it, and wear a way across - scenery taken out of the line, the lip graded to
        what a ankle can step over, and the surface left as trodden earth rather than
        metalled, because a footpath cobbled across a sheep field is a road wearing
        boots.  The line bends of its own accord: nobody walks in a straight line, and
        :meth:`terrain.TerrainMap.paint_road` rounds a bend it is given, which is what
        makes the result read as worn rather than ruled.

        @param forest: World being opened up, spawn already chosen
        @returns How many tracks were laid
        """
        laid = 0
        hopeless = set()
        waiting = None
        last = -1
        for _survey in range(2 * self.FOOTPATHS_MAX):
            maps = forest._reach_maps(None)
            cols, rows, cell, _standable, reached = maps
            ground = self._terrain_cells(forest, maps, terrain.OPEN_TERRAIN)
            shut = bytearray(cols * rows)
            for index in range(cols * rows):
                if ground[index] and not reached[index]:
                    shut[index] = 1
            sealed = sum(shut)
            if waiting is not None and sealed >= waiting:
                # The last track was laid and the island reached no further: the field
                # is beyond a footpath, and a second track at it would only be a
                # second scar beside the first.
                hopeless.add(last)
            waiting = sealed
            regions = [body for body in self._bodies(shut, cols, rows)
                       if len(body) >= self.FOOTPATH_FIELD]
            if not regions or sealed <= self.FOOTPATH_FIELD:
                break
            if laid >= self.FOOTPATHS_MAX:
                break
            near, from_cell = self._nearest_walked(maps)
            opened = 0
            for body in regions:
                marker = min(body)
                if marker in hopeless:
                    continue
                best, best_distance = -1, 0
                for index in body:
                    if index in hopeless or near[index] < 0:
                        continue
                    if best < 0 or near[index] < best_distance:
                        best, best_distance = index, near[index]
                if best < 0 or best_distance * cell > self.FOOTPATH_REACH:
                    hopeless.add(marker)
                    continue        # the sea or a cliff owns this field outright
                here = (best % cols * cell + cell // 2,
                        best // cols * cell + cell // 2)
                there = from_cell[best]
                if there is None or not self._lay_path(forest, there, here):
                    hopeless.add(marker)
                    continue
                laid += 1
                last = marker
                opened = 1
                break       # the next track is measured against ground just moved
            if not opened:
                break       # every field left is beyond what a track can do
        return laid

    def _nearest_walked(self, maps) -> tuple:
        """
        How far every cell stands from ground the hero already reaches, and which.

        @param maps: The ``(cols, rows, cell, standable, reached)`` reach maps
        @returns ``(distance, source)`` lists in cell order, the source holding the
            world point of the reached cell each cell was reached from, or None
        """
        cols, rows, cell, _standable, reached = maps
        size = cols * rows
        distance = [-1] * size
        source = [None] * size
        from collections import deque
        front = deque()
        for index in range(size):
            if reached[index]:
                distance[index] = 0
                source[index] = (index % cols * cell + cell // 2,
                                 index // cols * cell + cell // 2)
                front.append(index)
        while front:
            here = front.popleft()
            col, row = here % cols, here // cols
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                col_x, col_y = col + dx, row + dy
                if not (0 <= col_x < cols and 0 <= col_y < rows):
                    continue
                there = col_y * cols + col_x
                if distance[there] >= 0:
                    continue
                distance[there] = distance[here] + 1
                source[there] = source[here]
                front.append(there)
        return distance, source

    def _lay_path(self, forest: Forest, there, here) -> bool:
        """
        Wear a track between two points, or decline where the ground says no.

        The line is walked on paper first and only then broken: a track that is
        half-laid before it discovers a river is a scar with no destination.  Scenery
        comes out of the way of its own accord, the height is graded to a ramp between
        the two ends it joins so a lip becomes a step rather than a wall, and the
        surface is left as trodden sand - the same ground a beach is made of, and the
        thing a field track actually is.  Open water is the one refusal: a sand causeway
        across a channel is a bridge pretending to be a path, and this is neither.

        @param forest: World the track is worn across
        @param there: ``(x, y)`` the ground the hero already reaches
        @param here: ``(x, y)`` the ground the hero was kept from
        @returns True when a track was laid
        """
        tmap = forest.terrain_map
        if tmap is None:
            return False
        cell = max(1, int(tmap.cell))
        dx, dy = here[0] - there[0], here[1] - there[1]
        run = math.hypot(float(dx), float(dy))
        if not run or run > float(self.FOOTPATH_REACH):
            return False
        ux, uy = float(dx) / run, float(dy) / run
        # Nobody walks a straight line.  The middle of the track is pulled aside by a
        # sixth of its own length, which is enough for the eye to read it as walking
        # rather than ruling, and :meth:`paint_road` rounds the bend it is handed.
        bend = self.rng.uniform(-0.16, 0.16) * run
        middle = ((there[0] + here[0]) * 0.5 - uy * bend,
                  (there[1] + here[1]) * 0.5 + ux * bend)
        line = (there, middle, here)
        wet = (terrain.WATER, terrain.OCEAN, terrain.SHOAL)
        start_height = int(tmap.elevation[max(0, tmap.cell_index(
            tmap.col_of(there[0]), tmap.row_of(there[1])))])
        end_height = int(tmap.elevation[max(0, tmap.cell_index(
            tmap.col_of(here[0]), tmap.row_of(here[1])))])
        step = max(cell // 2, 1)
        walked = []
        for (first, last) in ((there, middle), (middle, here)):
            span = math.hypot(last[0] - first[0], last[1] - first[1])
            count = max(1, int(span / step))
            for place in range(count + 1):
                ratio = place / float(count)
                x = first[0] + (last[0] - first[0]) * ratio
                y = first[1] + (last[1] - first[1]) * ratio
                walked.append((x, y, (ratio / 2.0 if first is there
                                      else 0.5 + ratio / 2.0)))
        for x, y, along in walked:
            index = tmap.cell_index(tmap.col_of(x), tmap.row_of(y))
            if index < 0:
                return False
            if tmap.grid[index] in wet:
                return False      # the channel would have to be bridged, not worn
        room = int(self.FOOTPATH_WIDTH) // 2
        # The metalling is one thing and the walking is another: the hero is a body,
        # so the trees have to stand back half a body beyond the edge of the sand or
        # the track is walkable on the map and not in fact.  This is also how a real
        # path looks - worn ground with the wood stepping back from it.
        shoulder = room + max(20, int(config.PLAYER_SIZE[0]) // 2)
        roofs = [obj.rect for obj in forest.objects if obj.kind == "house"]
        # Ground somebody has already made - a road, a village green - is not to be
        # worn through: a track that crosses a metalled road should arrive at it and
        # leave by the far side, not cut a causeway of sand clean through the street.
        # The made cells are therefore remembered and put back once the track is laid.
        verge = room // cell + 2
        made = []
        for x, y, along in list(walked) + [(there[0], there[1], 0.0),
                                           (here[0], here[1], 1.0)]:
            col, row = tmap.col_of(x), tmap.row_of(y)
            for row_step in range(-verge, verge + 1):
                for col_step in range(-verge, verge + 1):
                    index = tmap.cell_index(col + col_step, row + row_step)
                    if index >= 0 and tmap.grid[index] in (terrain.ROAD,
                                                           terrain.PLAZA):
                        made.append((index, tmap.grid[index]))
            box = (int(x) - shoulder, int(y) - shoulder,
                   shoulder * 2, shoulder * 2)
            for obj in forest.objects_near((x, y), shoulder + 64):
                if obj.kind not in self.TRACK_CARVE_KINDS:
                    continue
                if _rect_overlap(box, obj.rect):
                    self._carve_out(forest, obj)
            index = tmap.cell_index(col, row)
            # The ramp: the ground is never lifted, only shaved, and only as far as
            # the line between the two ends it joins.  A lip therefore becomes a step.
            top = start_height + (end_height - start_height) * along
            if int(tmap.elevation[index]) > int(top):
                tmap.elevation[index] = int(top)
        tmap.paint_road(line, width=int(self.FOOTPATH_WIDTH),
                        value=terrain.SAND, avoid=roofs)
        for index, value in made:
            tmap.grid[index] = value
        # The ground under the hero's feet has changed and nothing told it: the reach
        # maps, the blocking index and the open-water list are all built from the world
        # as it was, and until they are dropped the new track is walkable only on the
        # ground and not in anybody's bookkeeping.
        forest._invalidate()
        return True


    def _crossing_route(self, forest: Forest, start, end, reach=None) -> list:
        """
        Sample the straight line between two banks, and keep it only if it is one.

        The nearest pair of cells across a cut are not necessarily square to the
        channel.  Take the shortcut across the inside of a bend and the line leaves
        the river and climbs the bank before it reaches the far side, and a deck
        built along that line lands one end in a tree and the other in nothing at
        all.  So the line is walked cell by cell, and accepted only when everything
        between the two dry ends is open water - an island mid-stream, a spur of
        bank, or a line that never touches the river at all all disqualify it.

        @param forest: World being crossed
        @param start: ``(x, y)`` of the bank the hero can already stand on
        @param end: ``(x, y)`` of the bank it cannot reach
        @param reach: How long a deck may be, defaulting to a footbridge
        @returns Route points across the water, empty when this is no crossing
        """
        terrain_map = forest.terrain_map
        cell = max(1, int(terrain_map.cell))
        step = max(4, cell // 2)
        span = math.hypot(end[0] - start[0], end[1] - start[1])
        longest = float(self.CROSSING_REACH if reach is None else reach)
        if not (1.0 <= span <= longest):
            return []
        count = max(2, int(span // step) + 1)
        route = []
        wet = []
        for order in range(count + 1):
            share = order / float(count)
            point = (start[0] + (end[0] - start[0]) * share,
                     start[1] + (end[1] - start[1]) * share)
            index = terrain_map.cell_index(terrain_map.col_of(point[0]),
                                           terrain_map.row_of(point[1]))
            route.append(point)
            wet.append(index >= 0 and terrain_map.grid[index] == terrain.WATER)
        if not any(wet) or all(wet):
            return []
        first = wet.index(True)
        last = len(wet) - 1 - wet[::-1].index(True)
        if not all(wet[first:last + 1]):
            return []
        return route

    def _lay_crossing(self, forest: Forest, route) -> bool:
        """
        Bridge a crossing, and clear the scenery the deck and its landings stand in.

        Decks are laid by the same code that bridges a road, so a footbridge and a
        causeway are the same piece of wood and obey the same rules about reaching
        dry ground.  The scenery then has to get out of the way - and out of the way
        it has to be along the whole deck, not merely at the ends, because a trunk
        standing mid-span is a hero walking into bark halfway across a river, which
        is both the worst place to be stopped and the one the planter cannot see:
        the trees were planted before this bridge was thought of, and they have no
        opinion about it.

        @param forest: World being crossed
        @param route: Points from bank to bank, from :meth:`_crossing_route`
        @returns True when a deck was actually laid
        """
        crossings = _crossings(forest.terrain_map, route)
        if not crossings:
            return False
        before = len(forest.bridges)
        self._add_bridges(forest, crossings)
        if len(forest.bridges) == before:
            return False
        # Every deck that was just built is then cleared of scenery, measured from
        # the deck rather than from the line the deck was built along.  The two are
        # not the same box: a deck is snapped to the grid it is walked on and can
        # stand a cell wider than the crossing it carries, and a trunk left standing
        # just off the end of that is a hero walking into bark halfway over a river.
        room = int(self.BRIDGE_CORRIDOR)
        for bridge in forest.bridges[before:]:
            clear = bridge.rect.inflate(room * 2, room * 2)
            reach = int(math.hypot(clear.width, clear.height) / 2.0) + room
            for obj in forest.objects_near(bridge.rect.center, reach):
                if obj.kind not in self.TRACK_CARVE_KINDS:
                    continue
                if _rect_overlap(clear, obj.rect):
                    self._carve_out(forest, obj)
        return True

    @staticmethod
    def _bank(water, ground, standable, cols: int, rows: int, col: int, row: int,
              step, limit: int):
        """
        Walk away from a stretch of river until ground the hero fits on returns.

        The first *dry* cell is not a bank: dryness is measured from a cell's centre
        while the hero is a body forty pixels across, so a bank can be dry for
        sixteen pixels and bulrush for the next sixty, and a deck landed there
        delivers the hero into the reeds with the far shore in sight.  So the walk
        goes on over ground the body will not occupy, and a crossing that never
        finds a footing is refused rather than built short.

        @param water: Bytearray of open river cells in the reach grid
        @param ground: Bytearray of cells the island itself would carry
        @param standable: Bytearray of ground the hero's body fits on
        @param cols: Reach grid width
        @param rows: Reach grid height
        @param col: Column of the water cell to walk from
        @param row: Row of the water cell to walk from
        @param step: ``(dx, dy)`` bearing to walk along
        @param limit: How many cells the whole crossing may take
        @returns ``(cell index, cells walked)``, or None when no bank is reached
        """
        for stride in range(1, limit + 1):
            near_col, near_row = col + step[0] * stride, row + step[1] * stride
            if not (0 <= near_col < cols and 0 <= near_row < rows):
                return None
            index = near_row * cols + near_col
            if ground[index]:
                if standable[index]:
                    return index, stride
                continue        # dry, but the hero would stand half in the water
            if not water[index]:
                return None     # a cliff, the sea, or the edge of the world
        return None

    def _spread_crossings(self, forest: Forest, maps, ground, water,
                          length=None, reach=None, want=None) -> list:
        """
        Choose where the island's footbridges want to stand, cheapest first.

        Every candidate is a line grown out of the water until it finds bank on
        both sides, square to the channel rather than the shortest distance between
        two points.  That is what makes a deck cheap - it is as long as the river
        and nothing else - and it is also what makes it stand: a line taken across
        the inside of a bends lands one end in a tree and the other in nothing.

        Cheapness is then discounted by how far the nearest door is, and candidates
        are kept apart by :attr:`CROSSING_SPACING`, because the narrowest neck is
        never the only one an island has, and five decks side by side cross one
        river while leaving the other two as far apart as they were.

        @param forest: World being crossed
        @param maps: ``(cols, rows, cell, standable, reached)`` from _reach_maps
        @param ground: Bytearray of cells the island itself would carry
        @param water: Bytearray of open river cells
        @param length: How long a deck may be, defaulting to :attr:`CROSSING_REACH`;
            a rescue asks for :attr:`CAUSEWAY_REACH`, because a causeway has to
            reach across water wide enough that a footbridge could not
        @param reach: Bytearray of the ground the hero can already walk.  Needed
            with ``want``: a rescue must start on ground the hero is standing on and
            arrive at ground the island cut off, or it is a shortcut and not a rescue
        @param want: Cells the far end has to arrive at, in the same case
        @returns ``[(start, end)]`` pairs of bank points, spread along the water
        """
        cols, rows, cell, standable, reached = maps
        longest = float(self.CROSSING_REACH if length is None else length)
        limit = max(2, int(longest) // max(1, cell))
        cap = self.CROSSINGS_MIN if want is None else self.CROSSING_TRIES
        # A crossing is built for someone to walk to it.  The narrowest neck on the
        # island may be a day's walk from anybody's door, and a deck nobody reaches
        # is scenery rather than a bridge - so the village gates are folded into the
        # score, which puts the first few crossings where the hero actually is.
        gates = None
        if want is None:
            gates = [place.spawn_point for place in forest.villages]
            gates.append(forest.spawn_point)
        found = []
        for row in range(1, rows - 1, 2):
            for col in range(1, cols - 1, 2):
                if not water[row * cols + col]:
                    continue
                for step in self.CROSSING_BEARINGS:
                    # A stride along a diagonal is the diagonal of a cell, so the
                    # crossing it finds is longer in feet than in strides: the reach
                    # it may search is shortened and its cost raised by that same
                    # ratio, which is what keeps a square crossing the cheaper bid
                    # wherever the water is offering one.
                    ratio = math.hypot(float(step[0]), float(step[1]))
                    stride_limit = max(2, int(limit / ratio))
                    near = self._bank(water, ground, standable, cols, rows,
                                      col, row, step, stride_limit)
                    far = self._bank(water, ground, standable, cols, rows,
                                     col, row, (-step[0], -step[1]),
                                     stride_limit)
                    if near is None or far is None:
                        continue        # no footing to land a deck on
                    if want is not None and not (
                            (reach[near[0]] and far[0] in want)
                            or (reach[far[0]] and near[0] in want)):
                        continue        # crosses nothing the island is missing
                    cost = float(near[1] + far[1]) * ratio
                    if gates is not None:
                        at = ((col + 0.5) * cell, (row + 0.5) * cell)
                        cost += min(math.hypot(at[0] - gate[0],
                                               at[1] - gate[1])
                                    for gate in gates) / cell * 0.35
                    found.append((cost, near[0], far[0]))
        found.sort()
        picked = []
        # A cart bridge already standing here is not a place for a second deck:
        # the roads were bridged first, on purpose, so what they chose is off the
        # table and the footbridges go and cross the water nobody drove over.
        used = [bridge.rect.center for bridge in forest.bridges]
        # Comfort bridges are kept a screen and a half apart, so that an island's
        # decks read as a scattering of crossings rather than a row of them.  A
        # rescue may come closer - the ground it wins back is on the far side of the
        # water and nobody has walked there to mind where the last deck stood - but
        # not beside a deck it could have walked past, because two spans within a
        # bowshot of each other read as one bridge with a spare, and the second
        # opening is better spent on the next cut.
        apart = (float(self.RESCUE_SPACING) if want is not None
                 else float(self.CROSSING_SPACING)) ** 2
        for _cost, near, far in found:
            start = (near % cols * cell + cell // 2,
                     near // cols * cell + cell // 2)
            end = (far % cols * cell + cell // 2, far // cols * cell + cell // 2)
            middle = ((start[0] + end[0]) * 0.5, (start[1] + end[1]) * 0.5)
            if any((middle[0] - here[0]) ** 2 + (middle[1] - here[1]) ** 2 < apart
                   for here in used):
                continue
            # Two banks facing one another across water is not yet a crossing: the
            # line between them may clip a bank, or the water may be shallow enough to
            # step over, and either way the deck is refused further down.  Asking that
            # here rather than there is what keeps the crossings offered worth the
            # space they take up - a cheap diagonal that carries nothing crowds out
            # the square crossing that would, and the island then builds no bridge at
            # all on the water it could have bridged.
            if not self._deck_would_stand(forest, start, end, longest):
                continue
            used.append(middle)
            picked.append((start, end))
            if len(picked) >= cap:
                break
        return picked

    def _deck_would_stand(self, forest: Forest, start, end, longest) -> bool:
        """
        Ask of two banks whether a deck could be laid between them at all.

        The siting and the joinery ask two different questions of the same ground, and
        until now the siting answered neither: :meth:`_crossing_route` refuses a line
        that is not open water from bank to bank, and :func:`_deck_clear` refuses water
        a hero could step over and channels with a bar through the middle of them.
        Refused there, a crossing is merely not offered here, which costs nothing but
        the asking - and buys back the place on the list the refused crossing was
        wasting.  The measure is the one the deck will be built to, taken off the same
        map, so the two cannot end up disagreeing about what the ground is.

        @param forest: World being crossed
        @param start: ``(x, y)`` bank at one end of the proposed deck
        @param end: ``(x, y)`` bank at the other end
        @param longest: How long a deck may be, as the caller offered it
        @returns True when a deck could stand along the line between the banks
        """
        if not self._crossing_route(forest, start, end, longest):
            return False
        terrain_map = forest.terrain_map
        bearing = (float(end[0] - start[0]), float(end[1] - start[1]))
        middle = ((start[0] + end[0]) * 0.5, (start[1] + end[1]) * 0.5)
        back, forward = _wet_reach(terrain_map, middle, bearing,
                                   terrain_map.road_corridor_width())
        return _deck_clear(terrain_map, middle, bearing, forward - back)

    def _running_water(self, maps, wet, sea) -> bytearray:
        """
        Keep the water that goes somewhere and drop the water that merely sits.

        There is one water in this world and it is called :data:`terrain.WATER`:
        a river and a pond in a field are the same terrain id, because the ground
        painter does not care and neither should anything that walks on it.  A
        bridge has to care.  A deck thrown across a pond is not a crossing, it is
        a pier, and it ruins the one thing standing water is good for on an island
        - being somewhere else, visibly, and unbridgeable.

        So the water is grouped into bodies and a body is allowed a bridge only
        when it drains: some cell of it lies near the sea, which is what makes it
        the same water in August as it was in March, and what makes the two banks
        of it the two banks of something.  Near, and not on: a river is carved to
        the beach and the beach is sand, so a channel that reaches the tideline
        within a few cells is on its way out and a pond half a field away is not.
        A lake a river runs through drains too, and rightly belongs to the river;
        it is then the connectivity rule in :meth:`_guarantee_crossings` that stops
        a pier being laid across one of its bays, because a bay has a shore and a
        shore is a path somebody had already walked.

        @param maps: ``(cols, rows, cell, standable, reached)`` from _reach_maps
        @param wet: Bytearray of water cells, over the reach grid
        @param sea: Bytearray of sea and beach cells, over the same grid
        @returns Bytearray of the water cells that belong to running water
        """
        cols, rows = maps[0], maps[1]
        # "Near the sea", grown the cheap way.  The naive box - every sea cell
        # painting the 7x7 square around it - reads close to fifty cells for each
        # cell of ocean, and the ocean is the largest thing on the map.  Growing
        # three cells along each row and then three cells along each column gives
        # the same square for four passes over the grid, which matters because a
        # world asks this question once per bridge it considers.
        spread = 4              # three cells of reach, plus the cell itself
        shore = bytearray(len(sea))
        for row in range(rows):
            base = row * cols
            run = 0
            for col in range(cols):                 # east from every sea cell
                if sea[base + col]:
                    run = spread
                elif run:
                    run -= 1
                if run:
                    shore[base + col] = 1
            run = 0
            for col in range(cols - 1, -1, -1):     # and west from it
                if sea[base + col]:
                    run = spread
                elif run:
                    run -= 1
                if run:
                    shore[base + col] = 1
        grown = bytearray(shore)
        for col in range(cols):
            run = 0
            for row in range(rows):                 # south from the tideline
                if shore[row * cols + col]:
                    run = spread
                elif run:
                    run -= 1
                if run:
                    grown[row * cols + col] = 1
            run = 0
            for row in range(rows - 1, -1, -1):     # and north from it
                if shore[row * cols + col]:
                    run = spread
                elif run:
                    run -= 1
                if run:
                    grown[row * cols + col] = 1
        shore = grown
        kept = bytearray(len(wet))
        for body in self._bodies(wet, cols, rows):
            drains = False
            for index in body:
                if shore[index]:
                    drains = True
                    break
            if drains:
                for index in body:
                    kept[index] = 1
        return kept

    def _ground_labels(self, maps, ground) -> list:
        """
        Number every piece of ground the island has, biggest piece first.

        Two cells wearing the same number means the hero can walk from one to the
        other without swimming, which is the question a deck has to be asked before
        it is allowed to exist.  Scenery is deliberately not in this measure: a
        road of trees can be cut and the layers that cut it run before this one, so
        ground that is merely overgrown counts as joined.

        @param maps: ``(cols, rows, cell, standable, reached)`` from _reach_maps
        @param ground: Bytearray of walkable cells, over the reach grid
        @returns List of component numbers per cell, 0 where there is no ground
        """
        cols, rows = maps[0], maps[1]
        labels = [0] * (cols * rows)
        for order, body in enumerate(self._bodies(ground, cols, rows), 1):
            for index in body:
                labels[index] = order
        return labels

    @staticmethod
    def _cuts_ground(labels, cols: int, cell: int, start, end) -> bool:
        """
        Report whether a deck between two banks would join two pieces of island.

        @param labels: Component numbers from :meth:`_ground_labels`
        @param cols: Reach grid width
        @param cell: Reach grid cell in pixels
        @param start: ``(x, y)`` bank point at one end of the deck
        @param end: ``(x, y)`` bank point at the other end
        @returns False when the hero could already have walked round this water
        """
        def number(point):
            col = min(cols - 1, max(0, int(point[0]) // cell))
            row = min(len(labels) // cols - 1, max(0, int(point[1]) // cell))
            return labels[row * cols + col]

        near, far = number(start), number(end)
        return near != far and 0 not in (near, far)

    def _guarantee_crossings(self, forest: Forest) -> int:
        """
        Bridge the island's water, twice over and for two different reasons.

        The first pass is for comfort.  Three layers already make sure the round
        can be finished, and every one of them works by taking scenery away: a
        village the hero cannot walk to gets the trees around it removed, and
        failing that gets its arrival point moved.  None of that is an answer to a
        river, because there is nothing to remove and nowhere to move a harbour to
        that is not on the other side of one - so crossings are laid where they are
        cheapest to build and nearest to somebody's door, which is what a river has
        always had a bridge for.

        The second pass is for necessity.  It asks what ground the island has cut
        off from itself, ignoring the scenery that can be cleared and counting only
        the water that cannot, and answers each cut with a causeway until the share
        left across the water is small enough to be called landscape.

        Neither pass may build a bridge where one is not needed, which is two
        questions rather than one.  Is there another way round?  If the ground at
        both ends of a deck is ground the hero can already walk between, then the
        deck is scenery and it is refused - this is the whole of the pond rule and
        most of the lake rule, because standing water has a shore, and a shore is a
        path somebody had already walked.  Is it standing water at all?  That is the
        rest of the lake rule: :meth:`_running_water` keeps the water that drains to
        the sea and hands the rest back as nothing worth bridging.

        @param forest: World being populated, spawn already chosen
        @returns How many decks were laid
        """
        maps = forest._reach_maps(None)
        ground = self._terrain_cells(forest, maps, terrain.OPEN_TERRAIN)
        wet = self._terrain_cells(forest, maps, (terrain.WATER,))
        sea = self._terrain_cells(forest, maps,
                                  (terrain.OCEAN, terrain.SHOAL, terrain.SAND))
        water = self._running_water(maps, wet, sea)
        laid = 0
        # Comfort decks are refused standing water, not refused *unneeded* water.
        # A river the hero could walk down to its mouth in a mile is still the thing
        # a bridge was invented for, and an island with no footbridge anywhere on it
        # reads as unused ground.  The severance gate is therefore the rescue pass's
        # alone, where a deck has to earn its place by winning grass back.
        for start, end in self._spread_crossings(forest, maps, ground, water):
            route = self._crossing_route(forest, start, end)
            if route and self._lay_crossing(forest, route):
                laid += 1
        waiting = None
        for _attempt in range(max(1, int(self.CROSSING_TRIES))):
            stranded, dry, maps, ground, got = self._severed_ground(forest)
            if dry <= 0 or len(stranded) <= dry * self.CROSSING_SEVERED_SHARE:
                if laid:
                    _logger.info("Laid %d footbridge(s) across the island's water",
                                 laid)
                return laid
            if waiting is not None and len(stranded) >= waiting:
                break       # the last deck achieved nothing: neither would another
            waiting = len(stranded)
            labels = self._ground_labels(maps, ground)
            wet = self._terrain_cells(forest, maps, (terrain.WATER,))
            sea = self._terrain_cells(forest, maps, (terrain.OCEAN,
                                                     terrain.SHOAL,
                                                     terrain.SAND))
            built = False
            for start, end in self._spread_crossings(
                    forest, maps, ground, self._running_water(maps, wet, sea),
                    self.CAUSEWAY_REACH, got, set(stranded)):
                if not self._cuts_ground(labels, maps[0], maps[2], start, end):
                    continue        # ground cut off by a pond has a shore to walk
                route = self._crossing_route(forest, start, end,
                                             self.CAUSEWAY_REACH)
                if route and self._lay_crossing(forest, route):
                    built = True
                    break
            if not built:
                break
            laid += 1
        stranded, dry, maps, ground, got = self._severed_ground(forest)
        if dry > 0 and len(stranded) > dry * self.CROSSING_SEVERED_SHARE:
            _logger.warning("%d of %d ground cells are still cut off by water "
                            "after %d crossing(s)", len(stranded), dry, laid)
        return laid

    def _guarantee_roads(self, forest: Forest) -> bool:
        """
        Reopen the island's roads until every village can be walked to.

        The hero is dropped in one village and the round is only winnable if the
        creatures hidden around the others can be reached, so "the roads exist" is
        not enough - they have to be walkable, which is a question about the
        scenery planted after them rather than about the routing that drew them.
        Rather than guess how wide a corridor the hero needs, this measures it with
        the same flood fill the game relies on and cuts it open until the villages
        that were cut off can be reached again.

        Cutting is the only tool that reaches a road buried by scenery, and it is the
        wrong tool for a village whose arrival point has simply been set down in a
        pocket of its own making - a green with a well in the middle and a fence on
        every side of it is not a blocked road, and tearing the fence out would fix
        the wrong thing.  So a village still cut off after the corridor has been
        opened as far as it will go gets its arrival point moved instead, which is
        what a traveller does when the lane is shut: walks on round the wall to the
        next opening.

        @param forest: World being populated, spawn already chosen
        @returns True when every village ended up reachable
        """
        for attempt in range(max(1, int(self.TRACK_CARVE_TRIES))):
            # The corridor is opened before the question is asked rather than only
            # after it has been answered badly.  Asking first and cutting later means
            # a road with a boulder in the middle of it survives untouched for as
            # long as the villages happen to hang together, and a road the hero
            # cannot walk down is a road the hero cannot walk down whether or not it
            # was also the only way round to the next village.
            removed = self._carve_tracks(
                forest, attempt * int(self.TRACK_CARVE_STEP))
            stranded = self._stranded_villages(forest)
            if not stranded:
                if attempt:
                    _logger.info("Reopened the island's roads after %d widening(s)",
                                 attempt)
                elif removed:
                    _logger.info("Cleared %d object(s) off the road corridor",
                                 removed)
                return True
            _logger.info("Cleared %d object(s) off the road corridor (attempt %d, "
                         "%d village(s) cut off)", removed, attempt + 1,
                         len(stranded))
            if not removed:
                break
        stranded = self._stranded_villages(forest)
        if stranded:
            moved = self._relocate_spawns(forest, stranded)
            if moved:
                _logger.info("Moved %d village arrival point(s) onto open ground",
                             moved)
            stranded = self._stranded_villages(forest)
        if stranded:
            _logger.warning("%d village(s) cannot be walked to from the spawn",
                            len(stranded))
        return not stranded

    def _relocate_spawns(self, forest: Forest, stranded) -> int:
        """
        Move a cut-off village's arrival point to ground the hero can walk onto.

        @param forest: World being populated, spawn already chosen
        @param stranded: Villages whose arrival point cannot be walked to
        @returns How many arrival points were moved
        """
        box = pygame.Rect(0, 0, *config.PLAYER_SIZE)
        moved = 0
        for place in stranded:
            found = self._walkable_near(forest, (place.x, place.y),
                                        limit=int(place.radius) + 80, box=box)
            if found is None or found == tuple(place.spawn_point):
                continue
            # The hero is dropped at whichever village was chosen as its arrival
            # point, and that choice was made from these same points.  Moving one
            # and leaving the hero standing at the old coordinates would relocate
            # the village and leave the player where the village used to be.
            if tuple(forest.spawn_point) == tuple(place.spawn_point):
                forest.spawn_point = found
            place.spawn_point = found
            moved += 1
        return moved

    def _guarantee_departure(self, forest: Forest) -> int:
        """
        Make certain the vessel can be walked to, by force if need be.

        The vessel is stood before the canopy is planted, and the keep-clear box
        stops a trunk standing on the jetty or in front of the plane - but the
        ground leading up to that box is planted like any other, and a ring of
        trunks closed around the clearing leaves the hero staring at a boat it can
        see and cannot reach.  The reachability the siting pass proved was proved
        against an island with no trees on it, and has to be proved again now the
        trees are there.

        Three things are tried, in the least destructive order.  If the island has
        no vessel on it at all - the siting pass found nowhere to put one while the
        ground was still bare - one is stood now, which is a different question with
        a different answer, see below.  Otherwise, first a corridor is cut from the
        gangway toward ground the hero is already known to be able to walk to, the
        same way the roads are cut, and only the blocking footprint comes out: a
        canopy may lean over the path for the look of it as long as the trunk itself
        stands clear.  If that does not do it then the site itself is cut off from
        the island - a spit with one neck, a beach behind a gorge - and the whole
        departure is taken back down and stood again, this time against the island as
        the hero will actually meet it, so the siting pass's own proof does the work
        and walks past every site the scenery has walled in.

        @param forest: World being populated, scenery already planted
        @returns Number of objects removed
        """
        departure = forest.departure
        if departure is None:
            # Nothing could be sited when the island was still bare.  That is not
            # the same question as whether anything can be sited now: the roads
            # have been guaranteed since, which means metalling over ground that
            # could not be walked on when the first attempt was made, and the
            # island is now the one the hero will actually be dropped into.  So an
            # island that failed to find a way off gets a second, later opinion.
            _logger.info("Island %dx%d found no way off while it was bare; asking "
                         "again now the roads and the canopy are down",
                         forest.width, forest.height)
            self._stand_departure(forest)
            departure = forest.departure
            if departure is None:
                return 0
        removed = 0
        for _attempt in range(DEPARTURE_RELOCATIONS + 1):
            if forest.reachable(departure.board_point):
                return removed
            removed += self._carve_to_departure(forest)
            if forest.reachable(departure.board_point):
                return removed
            if not self._relocate_departure(forest):
                break
            departure = forest.departure
            if departure is None:
                break
        if departure is None:
            _logger.warning("Island %dx%d has no way off it after all: every site "
                            "the scenery left is walled in",
                            forest.width, forest.height)
        else:
            _logger.warning("The %s at %d,%d still cannot be walked to",
                            departure.kind, departure.board_point[0],
                            departure.board_point[1])
        return removed

    def _carve_to_departure(self, forest: Forest) -> int:
        """
        Cut a corridor of clear ground from the gangway out into the island.

        The corridor is driven toward each village's arrival point in turn, nearest
        first, rather than at the middle of the map, because a village is the one
        place on the island whose reachability has already been fought for and won.

        @param forest: World being populated, scenery already planted
        @returns Number of objects removed
        """
        departure = forest.departure
        if departure is None:
            return 0
        board = departure.board_point
        clearance = config.PLAYER_SIZE[0] + 26
        step = max(8, clearance // 2)
        goals = sorted(((math.hypot(place.spawn_point[0] - board[0],
                                    place.spawn_point[1] - board[1]),
                         place.spawn_point)
                        for place in forest.villages),
                       key=lambda entry: entry[0])
        goals = [point for _distance, point in goals]
        goals.append((forest.width // 2, forest.height // 2))
        removed = 0
        for goal in goals:
            vector = (goal[0] - board[0], goal[1] - board[1])
            length = max(1.0, math.hypot(*vector))
            unit = (vector[0] / length, vector[1] / length)
            travelled = 0.0
            while travelled <= length:
                point = (int(board[0] + unit[0] * travelled),
                         int(board[1] + unit[1] * travelled))
                box = (point[0] - clearance, point[1] - clearance,
                       clearance * 2, clearance * 2)
                for obj in forest.objects_near(point, clearance):
                    if obj.kind not in self.TRACK_CARVE_KINDS:
                        continue
                    if _rect_overlap(box, obj.rect):
                        removed += self._carve_out(forest, obj)
                # The whole line is cut before the world is asked whether that was
                # enough: the answer costs a fresh reachability map, and asking it
                # every few pixels would rebuild the map a hundred times to learn
                # what one more cut would have settled.
                travelled += step * 4
            if forest.reachable(board):
                break
        if removed:
            _logger.info("Cleared %d object(s) from the path to the %s", removed,
                         departure.kind)
        return removed

    def _relocate_departure(self, forest: Forest) -> bool:
        """
        Take the failed site back out of the world and stand another one.

        The siting pass proves its own reachability, so re-running it once the
        scenery exists chooses against the island as the hero will meet it rather
        than against the bare ground it was first stood on.  The kind that just
        failed is asked for last: whatever walled in that site is more likely to be
        a shape of the coast than a property of the one beach that was tried.

        Ground a failed airfield metalled stays metalled, for the reason the siting
        pass already gives for leaving it behind - an untidy yard beats an island
        the hero is trapped on.

        @param forest: World being populated, scenery already planted
        @returns True when a departure that can be walked to is now standing
        """
        departure = forest.departure
        if departure is None:
            return False
        _logger.info("The %s at %d,%d is walled in; standing the other way off "
                     "instead", departure.kind, departure.board_point[0],
                     departure.board_point[1])
        for obj in departure.objects:
            forest.remove(obj)
        forest.departure = None
        kinds = [kind for kind in config.DEPARTURE_KINDS
                 if kind != departure.kind]
        # Asking for the other kind is only a preference: _stand_departure walks
        # the whole list, so the kind that just failed is still considered - it is
        # simply considered last, on the grounds that whatever walled in this site
        # is likelier a shape of the coast than a property of the one beach that
        # happened to be tried.
        built = self._stand_departure(forest, wanted=(kinds or ["auto"])[0])
        if built is None:
            return False
        if not forest.reachable(built.board_point):
            # The new site has not had its own corridor cut yet; give it the same
            # chance the first site was given before calling it a failure.
            self._carve_to_departure(forest)
        if forest.reachable(built.board_point):
            return True
        for obj in built.objects:
            forest.remove(obj)
        forest.departure = None
        return False

    def _walkable_near(self, forest: Forest, near, limit: int = None,
                       box=None) -> tuple:
        """
        Walk outward in rings until the hero finds ground it can stand on *and*
        walk to from wherever it was dropped.

        :meth:`_standable_near` answers whether a body fits; this answers whether the
        body has anywhere to have come from, which is the question a village's
        arrival point actually has to satisfy.  A pocket of open ground behind a
        garden fence fits a hero perfectly and reaches it nowhere.

        @param forest: World being searched, spawn already chosen
        @param near: ``(x, y)`` to search out from
        @param limit: How far out to look, or None for the whole world
        @param box: Box to test, default the hero's own
        @returns ``(x, y)`` box centre, or None when nothing within reach holds
        """
        probe = box or pygame.Rect(0, 0, *config.PLAYER_SIZE)
        step = max(8, int(forest.terrain_map.cell) if forest.terrain_map else 8)
        furthest = limit or max(forest.width, forest.height)
        for radius in range(step, max(step + 1, int(furthest)), step):
            for slice_index in range(24):
                angle = math.tau * slice_index / 24.0
                point = (int(near[0] + math.cos(angle) * radius),
                         int(near[1] + math.sin(angle) * radius))
                probe.center = point
                if forest.is_blocked(probe):
                    continue
                if forest.reachable(point):
                    return point
        return None

    def _too_close(self, placed: list, x: int, y: int, spacing: int) -> bool:
        """
        True when ``(x, y)`` is within *spacing* pixels of an already placed
        centre, keeping the canopy from merging into an impenetrable wall.

        @param placed: List of ``(x, y)`` centres used so far
        @param x: Proposed centre x
        @param y: Proposed centre y
        @param spacing: Minimum distance to keep
        @returns True when the proposed position is too crowded
        """
        limit = float(spacing) * float(spacing)
        for other_x, other_y in placed:
            delta_x = other_x - x
            delta_y = other_y - y
            if delta_x * delta_x + delta_y * delta_y < limit:
                return True
        return False

    def _near_spawn(self, rect, forest: Forest) -> bool:
        """
        True when *rect* would block the tile the hero spawns on.

        @param rect: ``(x, y, w, h)`` candidate box
        @param forest: World being populated (owns ``spawn_point``)
        @returns True when the spawn clearing must be kept free
        """
        spawn_x, spawn_y = forest.spawn_point
        radius = config.CLEAR_SPAWN_RADIUS
        return _rect_overlap(
            (spawn_x - radius, spawn_y - radius, radius * 2, radius * 2), rect)

    def _near_departure(self, forest: Forest, rect) -> bool:
        """
        True when a candidate would stand in the way of the way off the island.

        The ground round a boat or a plane is kept as clear as the spawn clearing
        is, and for a reason of its own on top of the obvious one: the hero has to
        be able to walk up to the vessel, and the look key pressed beside it has to
        mean "get aboard" rather than "there is something in the gorse behind the
        propeller".

        @param forest: World being populated
        @param rect: ``(x, y, w, h)`` candidate box
        @returns True when the candidate overlaps the departure's clear box
        """
        departure = forest.departure
        if departure is None:
            return False
        return bool(_rect_overlap(departure.clear, rect))

    def _in_departure(self, forest: Forest, obj: TerrainObject) -> bool:
        """
        True when an object would hide a creature at the gangway.

        @param forest: World being populated
        @param obj: Candidate hiding spot
        @returns True when its hide point falls inside the clear box
        """
        departure = forest.departure
        if departure is None:
            return False
        return bool(departure.clear.collidepoint(obj.hide_point))

    def _candidate_ok(self, forest: Forest, rect, placed: list, spacing: int,
                      ground=TREE_GROUND) -> bool:
        """
        Run every placement rule the island has for one candidate.

        The rules are the same in spirit as the ones the band world had - keep the
        spawn clear, keep the road clear, keep the crossings clear - but they are
        read off the ground and off what is already standing on it rather than off
        two drawn bands, which is what lets the same code work on a coastline of any
        shape.  Order matters for the cheap reason: the terrain test is a handful of
        array lookups and rejects most of the sea and every cliff before the
        distance checks have to look at anything.

        @param forest: World being populated
        @param rect: ``(x, y, w, h)`` candidate box in world coordinates
        @param placed: Centres already occupied (spacing check)
        @param spacing: Minimum distance to other objects of the same family
        @param ground: Terrain ids this kind of object may be rooted in
        @returns True when the candidate may be planted
        """
        if rect[0] < 0 or rect[1] < 0 \
                or rect[0] + rect[2] > forest.width \
                or rect[1] + rect[3] > forest.height:
            return False
        if not self._ground_will_carry(forest, rect, ground):
            return False
        if self._paves(forest, rect):
            return False
        if self._near_spawn(rect, forest):
            return False
        if self._near_departure(forest, rect):
            return False
        if not self._clear_of_village(forest, rect):
            return False
        if not self._clear_of_bridge(forest, rect):
            return False
        return not self._too_close(placed, rect[0] + rect[2] // 2,
                                   rect[1] + rect[3] // 2, spacing)

    # -- sprite helpers ---------------------------------------------------------
    def _sprite_library(self, factory, base_size, scales, variants: int) -> list:
        """
        Render a small library of scenery sprites shared by many objects.

        Rendering one sprite per tree would cost seconds and several hundred
        surfaces; instead a handful of recipes (species x scale x detail stamp)
        are drawn once and re-used. Sharing the surfaces also keeps the world
        memory-flat, because a tree is nothing but a surface plus a rectangle.

        @param factory: ``create_tree_sprite`` / ``create_boulder_sprite``
        @param base_size: Reference ``(w, h)`` taken from :mod:`config`
        @param scales: Iterable of scale factors to apply to *base_size*
        @param variants: Number of species/shape variants to render
        @returns List of surfaces drawn with this generator's seeded RNG
        """
        library = []
        for variant in range(max(1, int(variants))):
            for scale in scales:
                size = (max(12, int(base_size[0] * scale)),
                        max(12, int(base_size[1] * scale)))
                for _ in range(max(1, int(self.SPRITES_PER_RECIPE))):
                    library.append(factory(size, variant,
                                           self.rng.randrange(1, 1 << 15)))
        return library

    def _grid_slots(self, forest: Forest, cell: int):
        """
        Yield jittered slot centres tiling the world, in shuffled order.

        A jittered grid spreads scenery far more evenly than pure rejection
        sampling (which tends to leave holes), while the shuffle keeps the trees
        from being planted in a visible marching order.

        @param forest: World being populated
        @param cell: Edge length of one grid cell in pixels
        @returns Generator of ``(x, y)`` anchor points in world coordinates
        """
        columns = max(1, int(forest.width) // cell)
        rows = max(1, int(forest.height) // cell)
        slots = [(col, row) for row in range(rows) for col in range(columns)]
        self.rng.shuffle(slots)
        for col, row in slots:
            yield (int((col + self.rng.random()) * cell),
                   int((row + self.rng.random()) * cell))

    def _ground_area(self, forest: Forest, ground) -> int:
        """
        How much of the island is made of the ground being asked about.

        A density figure written as "one tree per eleven thousand pixels" was
        written for a world that was all forest floor.  On an island most of those
        pixels are sea, cliff, metalling, village and the beach between them, and
        counting the whole bounding box asks the trees to account for ground they
        were never going to grow in - which is how a wooded island ends up with
        sixty-eight trees on it and looks like a park.  Measuring the ground that
        will actually carry a root is the same promise kept honestly.

        @param forest: World being populated
        @param ground: Terrain ids the object being counted may be rooted in
        @returns Area in square pixels of the world covered by those terrains
        """
        tmap = forest.terrain_map
        if tmap is None:
            return int(forest.width) * int(forest.height)
        wanted = set(ground)
        cells = sum(1 for value in tmap.grid if value in wanted)
        return cells * int(tmap.cell) * int(tmap.cell)

    def _try_slot(self, forest: Forest, anchor_x: int, anchor_y: int, sprite,
                  placed: list, spacing: int, cell: int, ground=None):
        """
        Seat *sprite* on a slot, nudging it aside when something is in the way.

        Rejection sampling alone throws away a quarter of the good candidates:
        a slot that fails only because a neighbour happens to sit close by is
        usually fine a few dozen pixels to the left. Nudging recovers those
        slots, which keeps the tree count at the configured density instead of
        quietly falling short of it.

        @param forest: World being populated
        @param anchor_x: Starting trunk x in world pixels
        @param anchor_y: Starting trunk y in world pixels
        @param sprite: Surface to seat, anchored by its bottom-centre corner
        @param placed: Centres already occupied
        @param spacing: Minimum distance to keep from *placed*
        @param cell: Grid cell that bounds how far a nudge may wander
        @param ground: Terrain ids the object may be rooted in, default trees'
        @returns ``(left, top)`` sprite corner, or None when every try failed
        """
        for attempt in range(max(1, int(self.PLACEMENT_RETRIES))):
            left = anchor_x - sprite.get_width() // 2
            top = anchor_y - sprite.get_height()
            rect = (left, top, sprite.get_width(), sprite.get_height())
            if self._candidate_ok(forest, rect, placed, spacing,
                                  self.TREE_GROUND if ground is None else ground):
                return (left, top)
            anchor_x = int(anchor_x + (self.rng.random() - 0.5) * cell)
            anchor_y = int(anchor_y + (self.rng.random() - 0.5) * cell)
        return None

    # -- trees -------------------------------------------------------------------
    def _place_trees(self, forest: Forest) -> None:
        """
        Grow the canopy over the ground that will carry it.

        The tree count follows :attr:`config.TREE_DENSITY_AREA` measured against the
        ground that will carry a root rather than against the world's bounding box.
        Each candidate is rejected when its trunk would stand on beach, shingle,
        water, cliff, a road or a village green, when it would wall off the spawn or
        a crossing, or when it would crowd a neighbour; a surviving sprite anchors
        its trunk base on the slot so the tree appears to grow out of the ground
        rather than float over it.

        @param forest: World being populated
        """
        cell = max(40, int(math.sqrt(self.TREE_SLOT_AREA)))
        spacing = int(self.TREE_SPACING)
        wanted = int(self._ground_area(forest, self.TREE_GROUND)
                     / float(self.TREE_DENSITY_AREA))
        library = self._sprite_library(sprites.create_tree_sprite,
                                       config.TREE_SIZE, self.TREE_SCALES, 3)
        placed = []
        planted = 0
        for anchor_x, anchor_y in self._grid_slots(forest, cell):
            if planted >= wanted:
                break
            sprite = library[self.rng.randrange(len(library))]
            seated = self._try_slot(forest, anchor_x, anchor_y, sprite, placed,
                                    spacing, cell, self.TREE_GROUND)
            if seated is None:
                continue
            left, top = seated
            forest.add(TerrainObject('tree', (left, top), sprite))
            placed.append((left + sprite.get_width() // 2,
                           top + sprite.get_height() // 2))
            planted += 1
        _logger.debug("Planted %d trees (target %d) in %dx%d", planted, wanted,
                      forest.width, forest.height)

    # -- boulders -------------------------------------------------------------------
    def _place_boulder_clusters(self, forest: Forest) -> None:
        """
        Drop clusters of two to four boulders where the ground wants a stone.

        Cluster anchors keep :data:`config.MIN_OBJECT_SPACING` pixels from each
        other so the hero can always slip between outcrops, while the members of
        one cluster huddle at :attr:`CLUSTER_SPACING` pixels so they read as a
        single rocky outcrop - the kind creatures curl up underneath.  Boulders are
        allowed on ground a tree would be thrown out of, which is what puts loose
        rock on the scree and along the shingle instead of only in the meadow.

        @param forest: World being populated
        """
        cell = max(160, config.MIN_OBJECT_SPACING)
        wanted = int(self._ground_area(forest, self.BOULDER_GROUND)
                     / float(self.CLUSTER_DENSITY_AREA))
        anchors = []
        probe_w, probe_h = config.BOULDER_SIZE
        for anchor_x, anchor_y in self._grid_slots(forest, cell):
            if len(anchors) >= wanted:
                break
            # The rules are asked of the footprint the stone will actually occupy,
            # not of the artwork drawn around it: see boulder_footprint().
            probe = boulder_footprint((anchor_x - probe_w // 2,
                                       anchor_y - probe_h // 2,
                                       probe_w, probe_h))
            if self._candidate_ok(forest, probe, [], cell,
                                  self.BOULDER_GROUND):
                anchors.append((anchor_x, anchor_y))

        library = self._sprite_library(sprites.create_boulder_sprite,
                                       config.BOULDER_SIZE,
                                       self.BOULDER_SCALES, 3)
        placed = []
        clusters = 0
        smallest = min(self.BOULDERS_PER_CLUSTER)
        for anchor_x, anchor_y in anchors:
            target = self.rng.randint(*self.BOULDERS_PER_CLUSTER)
            stones = []
            for _ in range(target * 6):
                if len(stones) >= target:
                    break
                angle = self.rng.random() * 2.0 * math.pi
                reach = 10.0 + self.rng.random() * max(8, self.CLUSTER_SPACING)
                centre_x = int(anchor_x + math.cos(angle) * reach)
                centre_y = int(anchor_y + math.sin(angle) * reach * 0.7)
                sprite = library[self.rng.randrange(len(library))]
                left = centre_x - sprite.get_width() // 2
                top = centre_y - sprite.get_height() // 2
                rect = (left, top, sprite.get_width(), sprite.get_height())
                if not self._candidate_ok(forest, boulder_footprint(rect),
                                          placed, self.BOULDER_SPACING,
                                          self.BOULDER_GROUND):
                    continue
                placed.append((centre_x, centre_y))
                stones.append((left, top, sprite))
            if len(stones) < smallest:
                # Too cramped to read as an outcrop: leave the whole anchor bare
                # so creatures never hide under a lone, obvious boulder.
                continue
            for left, top, sprite in stones:
                obj = TerrainObject('boulder', (left, top), sprite)
                #: Index of the cluster this stone belongs to (debug overlay).
                obj.cluster = clusters
                forest.add(obj)
            clusters += 1
        _logger.debug("Placed %d boulder clusters (%d stones) from %d anchors",
                      clusters, len(placed), len(anchors))

    # -- hiding spots -------------------------------------------------------------
    def _hide_offset(self, obj: TerrainObject, height_fraction: float) -> tuple:
        """
        Compute where a creature concealed inside *obj* should be drawn.

        @param obj: Object about to be flagged as a hiding spot
        @param height_fraction: Fraction of the sprite height to drop from its
            top edge (0.5 centres the creature on the artwork)
        @returns ``(dx, dy)`` offset from the sprite's top-left corner
        """
        area = obj.sprite_rect
        return (area.width // 2, int(area.height * height_fraction))

    def _offer_spot(self, forest: Forest, obj: TerrainObject,
                    height_fraction: float, reach: int, skipped: dict) -> bool:
        """
        Give *obj* its hide offset, then register it only if it can be found.

        @param forest: World being populated
        @param obj: Candidate hiding spot
        @param height_fraction: Fraction of the sprite a creature crouches at
        @param reach: Pixels the check key covers
        @param skipped: Tally of rejected spots per kind, updated in place
        @returns True when the object became a hiding spot
        """
        obj.hide_offset = self._hide_offset(obj, height_fraction)
        if self._in_departure(forest, obj):
            # Nothing hides at the gangway.  A creature tucked behind the boat
            # would make the look key mean two things at once in the one place
            # where it has to mean the other one, and the crew would find their
            # ship waiting on a hero who was always three paces away.
            skipped[obj.kind] = skipped.get(obj.kind, 0) + 1
            return False
        if forest.checkable(obj, reach):
            forest.hiding_spots.append(obj)
            return True
        skipped[obj.kind] = skipped.get(obj.kind, 0) + 1
        return False

    def _register_hiding_spots(self, forest: Forest) -> None:
        """
        Flag the objects creatures may conceal themselves inside.

        Every tree and boulder becomes a candidate and each bridge deck counts as
        one.  Water is the interesting case: on an island the rivers and ponds are
        ground rather than a row of placed tiles, so there is nothing standing in
        them for a creature to hide in until :meth:`_place_water_spots` puts
        something there.

        Each spot also receives the offset at which a concealed creature is drawn, so
        a creature peeks out of the canopy or the water instead of vanishing
        completely - that partial silhouette is what the player learns to spot.

        A candidate is only registered once the hero has been shown to be able to
        walk to within the check radius of it. A creature tucked into a pocket behind
        a wall of trunks, or into a river whose bank is too narrow to stand on, could
        never be revealed - and a round that cannot be finished is not a game, it is
        a frustration with a timer on it.

        @param forest: World being populated
        """
        reach = int(config.CHECK_RANGE)
        skipped = {}
        # Placed first rather than offered first: putting an object in the world
        # throws away the reachability map every later offer has to rebuild, so all
        # the adding is done up front and the map is built once for the whole pass.
        self._place_water_spots(forest)
        for obj in forest.trees:
            self._offer_spot(forest, obj, self.TREE_HIDE_FRACTION, reach, skipped)
        for obj in forest.boulders:
            self._offer_spot(forest, obj, self.BOULDER_HIDE_FRACTION, reach,
                             skipped)
        for obj in forest.bridges:
            if obj not in forest.hiding_spots:
                self._offer_spot(forest, obj, 0.5, reach, skipped)
        for obj in forest.river:
            self._offer_spot(forest, obj, 0.5, reach, skipped)
        if skipped:
            _logger.info("Left out %d spot(s) the hero could not reach: %s",
                         sum(skipped.values()),
                         ", ".join("%s %d" % pair
                                   for pair in sorted(skipped.items())))
        _logger.debug("Registered %d hiding spots across %d kinds",
                      len(forest.hiding_spots),
                      len(set(spot.kind for spot in forest.hiding_spots)))

    def _place_water_spots(self, forest: Forest) -> None:
        """
        Stand a marker on some of the island's water for the species that live in it.

        The markers are deliberately not solid and never drawn - the ground painter
        already paints the water, and the mask already refuses to carry the hero
        across it.  They exist so that a water creature has somewhere to be hidden
        and somewhere to be found.  Only a bounded number are made: a long river
        would otherwise offer more hiding places than every tree on the island put
        together, and swamp the weighting that keeps the canopy dominant.

        @param forest: World being populated
        """
        tmap = forest.terrain_map
        if tmap is None:
            return
        wet = []
        for row in range(tmap.rows):
            base = row * tmap.cols
            for col in range(tmap.cols):
                if tmap.grid[base + col] == terrain.WATER:
                    wet.append((col, row))
        if not wet:
            return
        budget = max(1, int(self.WATER_SPOT_BUDGET))
        wet = wet[::max(1, len(wet) // budget)]
        self.rng.shuffle(wet)
        tile_w, tile_h = config.RIVER_TILE_SIZE
        art = sprites.create_river_sprite(tile_w, tile_h, frame=0)
        cell = tmap.cell
        for col, row in wet:
            centre_x = col * cell + cell // 2
            centre_y = row * cell + cell // 2
            forest.add(TerrainObject('river', (centre_x - tile_w // 2,
                                               centre_y - tile_h // 2), art,
                                     solid=False, water=True))


class Camera(object):
    """
    Viewport that follows the hero through a world larger than the window.

    The camera remembers the world coordinate hidden under the top-left corner of
    the window (:attr:`offset`) and converts between the two spaces:

    * :meth:`to_screen` shifts a world rectangle for blitting,
    * :meth:`visible` culls anything that cannot be seen,
    * :meth:`screen_to_world` maps the mouse pointer back into the world.

    Only :meth:`follow` and :meth:`center_on` move the camera; every other method
    is a read-only query, which keeps the drawing code side-effect free.

    @ivar offset: ``(x, y)`` world coordinate of the viewport's top-left corner
    """

    #: Share of the remaining distance covered per 60 Hz frame while easing.
    FOLLOW_SMOOTHING = 0.16
    #: Extra pixels of margin kept around a rect before it is culled.
    CULL_MARGIN = 48

    def __init__(self, view_size, world_size, world_rect=None):
        """
        Create a camera looking at the centre of the scrollable area.

        @param view_size: ``(w, h)`` of the window in pixels
        @param world_size: ``(w, h)`` of the forest in pixels
        @param world_rect: Optional ``(x, y, w, h)`` scrollable area, useful
            when the playable band is smaller than the whole world
        """
        self.view_width = max(1, int(view_size[0]))
        self.view_height = max(1, int(view_size[1]))
        self.world_width = max(1, int(world_size[0]))
        self.world_height = max(1, int(world_size[1]))
        if world_rect is None:
            self.world_rect = pygame.Rect(0, 0, self.world_width,
                                          self.world_height)
        else:
            self.world_rect = pygame.Rect(world_rect)
        self.offset = [0, 0]
        self.center_on((self.world_rect.centerx, self.world_rect.centery))

    # -- queries ------------------------------------------------------------------
    @property
    def position(self) -> tuple:
        """``(x, y)`` world coordinate of the viewport's top-left corner."""
        return (int(self.offset[0]), int(self.offset[1]))

    def view_rect(self) -> pygame.Rect:
        """
        Portion of the world currently on screen, in world coordinates.

        @returns Rect covering the viewport
        """
        return pygame.Rect(self.position[0], self.position[1],
                           self.view_width, self.view_height)

    def visible(self, rect, margin: int = None) -> bool:
        """
        Report whether *rect* can be seen in the viewport.

        @param rect: World-space rect-like box to test
        @param margin: Culling margin override in pixels
        @returns True when any part of *rect* is on screen
        """
        area = pygame.Rect(int(rect[0]), int(rect[1]), int(rect[2]),
                           int(rect[3]))
        pad = self.CULL_MARGIN if margin is None else int(margin)
        return self.view_rect().inflate(pad * 2, pad * 2).colliderect(area)

    def to_screen(self, rect) -> pygame.Rect:
        """
        Translate a world rectangle into window coordinates.

        @param rect: World-space rect-like box
        @returns New rect shifted by the camera offset
        """
        return pygame.Rect(int(rect[0]) - self.position[0],
                           int(rect[1]) - self.position[1],
                           int(rect[2]), int(rect[3]))

    def world_to_screen(self, point) -> tuple:
        """
        Translate a world point into window coordinates.

        @param point: ``(x, y)`` in world pixels
        @returns ``(x, y)`` in window pixels
        """
        return (int(point[0]) - self.position[0],
                int(point[1]) - self.position[1])

    def screen_to_world(self, point) -> tuple:
        """
        Translate a window point such as the mouse into world coordinates.

        @param point: ``(x, y)`` in window pixels
        @returns ``(x, y)`` in world pixels
        """
        return (int(point[0]) + self.position[0],
                int(point[1]) + self.position[1])

    # -- movement -----------------------------------------------------------------
    def _clamp(self, x, y) -> tuple:
        """
        Keep an offset inside the scrollable area, centring small worlds.

        @param x: Proposed left edge in world pixels
        @param y: Proposed top edge in world pixels
        @returns ``(x, y)`` clamped so the window never shows empty space
        """
        left = self.world_rect.left
        top = self.world_rect.top
        max_x = max(left, self.world_rect.right - self.view_width)
        max_y = max(top, self.world_rect.bottom - self.view_height)
        return (int(min(max(int(x), left), max_x)),
                int(min(max(int(y), top), max_y)))

    @staticmethod
    def _centre(target) -> tuple:
        """
        Read the centre of a rect-like or point-like follow target.

        Besides plain rects and ``(x, y)`` points this accepts anything naming
        its own centre - a :class:`player.Player` exposes ``position`` - so the
        game loop can hand the camera the hero without unpacking it first.

        @param target: Rect, rect-like sequence, ``(x, y)`` point, or an object
            with a ``center``/``position`` attribute
        @returns ``(x, y)`` centre in world pixels
        """
        centre_x = getattr(target, 'centerx', None)
        centre_y = getattr(target, 'centery', None)
        if centre_x is not None and centre_y is not None:
            return (int(centre_x), int(centre_y))
        for attribute in ('center', 'position'):
            point = getattr(target, attribute, None)
            if point is None:
                continue
            try:
                return (int(point[0]), int(point[1]))
            except (TypeError, IndexError, KeyError):
                continue
        return (int(target[0]), int(target[1]))

    def center_on(self, target) -> tuple:
        """
        Jump so *target* sits in the middle of the window.

        @param target: Rect or ``(x, y)`` point in world coordinates
        @returns The new offset
        """
        centre_x, centre_y = self._centre(target)
        self.offset = list(self._clamp(centre_x - self.view_width // 2,
                                       centre_y - self.view_height // 2))
        return self.position

    def follow(self, target, dt: float = 1.0, snap: bool = False) -> tuple:
        """
        Ease the viewport towards *target* so the hero stays framed.

        The smoothing keeps scrolling comfortable while the player walks, and
        *snap* is used the moment a round starts so nothing glides into view.

        @param target: Rect or ``(x, y)`` point the hero occupies
        @param dt: Frame time measured in 60 Hz frames (1.0 == one frame)
        @param snap: Jump straight to the target instead of easing
        @returns The new offset
        """
        centre_x, centre_y = self._centre(target)
        desired_x, desired_y = self._clamp(centre_x - self.view_width // 2,
                                           centre_y - self.view_height // 2)
        if snap:
            self.offset = [desired_x, desired_y]
            return self.position
        factor = min(1.0, max(0.0, self.FOLLOW_SMOOTHING * max(0.0, float(dt))))
        self.offset[0] += self._step(desired_x - self.offset[0], factor)
        self.offset[1] += self._step(desired_y - self.offset[1], factor)
        self.offset = list(self._clamp(self.offset[0], self.offset[1]))
        return self.position

    @staticmethod
    def _step(gap: int, factor: float) -> int:
        """
        Turn a remaining distance and an easing factor into a pixel step.

        Rounding a small gap down would strand the camera permanently a few
        pixels short of the hero, so a non-zero gap always advances one pixel.

        @param gap: Signed number of pixels still to travel
        @param factor: Easing factor in the 0.0 - 1.0 range
        @returns Signed pixel displacement, never larger than *gap*
        """
        if gap == 0:
            return 0
        step = int(round(gap * factor))
        if step == 0:
            return 1 if gap > 0 else -1
        if abs(step) > abs(gap):
            return gap
        return step

    def resize(self, view_size) -> tuple:
        """
        Adopt a new window size (resolution change) and re-clamp the offset.

        @param view_size: New ``(w, h)`` of the window in pixels
        @returns The new offset
        """
        self.view_width = max(1, int(view_size[0]))
        self.view_height = max(1, int(view_size[1]))
        self.offset = list(self._clamp(self.offset[0], self.offset[1]))
        return self.position

    def __repr__(self):
        """Debug representation showing viewport and world size."""
        return '<Camera offset=%r view=%dx%d world=%dx%d>' % (
            self.position, self.view_width, self.view_height,
            self.world_width, self.world_height)
