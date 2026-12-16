"""
WHIMSICAL FOREST - Configuration Module

Single source of truth for global, dependency-free constants: screen
resolutions, frame rate, gameplay tuning, key bindings, sprite sizes, world
dimensions, audio synthesis parameters, asset locations and the named colour
palette every renderer in the project draws from.

This module only depends on the standard library (``os``) so that it can be
loaded by tests, tooling and other modules without side effects. Modules that
need pygame key constants translate the string key names found here
(see ``input_manager.py``).
"""
import os

# Screen Configuration
SCREEN_WIDTH = 800
SCREEN_HEIGHT = 600
FPS = 60

#: Resolutions offered by the options menu dropdown, as (width, height) pairs.
AVAILABLE_RESOLUTIONS = [
    (800, 600),
    (1024, 768),
    (1280, 720),
    (1366, 768),
    (1600, 900),
    (1920, 1080),
]

#: Human readable labels for :data:`AVAILABLE_RESOLUTIONS` (1:1 with that list).
RESOLUTION_LABELS = ["%dx%d" % (width, height)
                     for width, height in AVAILABLE_RESOLUTIONS]

#: Dropdown label used when the player wants a borderless fullscreen desktop.
FULLSCREEN_LABEL = "Fullscreen"

#: Window chrome.
WINDOW_CAPTION = "Whimsical Forest"

# Gameplay Constants
PLAYER_SPEED = 4
DEFAULT_CREATURE_COUNT = 10

#: Lower/upper bound enforced by the options menu creature-count control.
MIN_CREATURE_COUNT = 3
MAX_CREATURE_COUNT = 25

# ---------------------------------------------------------------------------
# Map size
# ---------------------------------------------------------------------------
#: Smallest world the generator will build, and the world the game boots with:
#: the options menu cannot be stepped below it, and one stride of its stepper lands
#: on it exactly.  It used to sit two strides lower, and the smaller islands were
#: where the generator kept failing to find a way off - a wide river would take the
#: beach and the flat ground together, leaving an island with neither harbour nor
#: strip.  Bigger islands are not a proof that cannot happen, but they are the size
#: every measurement of siting, bridging and reachability has been taken against,
#: so the game no longer builds worlds it was never measured on.
MIN_MAP_WIDTH = 2000
MIN_MAP_HEIGHT = 1500
#: The world the game boots with, which is also the smallest one on offer.
DEFAULT_MAP_WIDTH = 2000
DEFAULT_MAP_HEIGHT = 1500
#: The options-menu steppers move in strides this wide, so a player cannot tap
#: their way to a world the generator was never measured against.
MAP_SIZE_STEP = 200
#: Structural ceiling per axis.  Memory usually binds far below this; the ceiling
#: is what keeps a machine with a lot of free RAM from asking the generator for
#: a world whose object lists alone would take minutes to lay out.
MAP_AXIS_CEILING = 12000
#: Fraction of the *free* physical memory one world may occupy.  The world is
#: rebuilt from scratch every round, so holding half of what is available keeps
#: the rest for the window, the audio buffers and whatever else is running.
MAP_MEMORY_FRACTION = 0.5
#: Fallback free-memory figure used when the OS cannot be asked (non-Windows,
#: non-POSIX, or a sandbox that refuses the call).  Deliberately conservative.
MAP_MEMORY_FALLBACK_BYTES = 2 * 1024 * 1024 * 1024

#: The world is larger than the viewport; the camera scrolls to follow the hero.
#: These are the defaults - the live size comes from the ``map_width`` and
#: ``map_height`` settings and may be far larger.
FOREST_WIDTH = DEFAULT_MAP_WIDTH
FOREST_HEIGHT = DEFAULT_MAP_HEIGHT

#: Edge length of one cell of the terrain mask (pixels).  Small enough that the
#: hero's 40 px body resolves coastline, river and path detail, and small enough
#: that a coastline reads as a coastline rather than as a staircase; large enough
#: that a 2000x1500 world is still a few tens of kilobytes.
TERRAIN_CELL = 10
#: How many hero bodies wide a river may be, counted across anywhere along its
#: course.  Each river is dealt a width of its own between these two, so an island
#: has a beck it has to wade and a broad one it has to bridge, which is the
#: difference between a map with water on it and a map drained by rivers.  Two
#: bodies is the floor because a channel a hero can hop stops being the boundary
#: that gives the lasso, the boat and the bridge anything to do; five is the ceiling
#: because past that a river is an arm of the sea and the interior stops being
#: walkable at all.
RIVER_WIDTH_BODIES_RANGE = (2, 5)
#: Narrowest a river may be, counted in hero bodies.  This is the low end of
#: :data:`RIVER_WIDTH_BODIES_RANGE` and the answer given to anything that asks how
#: wide a river has to be without knowing which river it means - the width check
#: among them, which holds every channel on the island to this, the thinnest the
#: generator is allowed to cut.
RIVER_MIN_WIDTH_BODIES = 2
#: Edge length of one cached ground chunk (pixels).  Chunk surfaces are painted
#: once and blitted per frame, so this trades memory for frame rate.
GROUND_CHUNK = 256
#: How many painted chunks stay resident before the oldest is dropped.  Sized so
#: a full screen of chunks plus a lap of walking never repaints.
GROUND_CHUNK_CACHE = 64

#: Minimum distance kept between two large terrain objects (pixels).
MIN_OBJECT_SPACING = 150

#: Radius around the player spawn point that is kept free of solid obstacles.
CLEAR_SPAWN_RADIUS = 140

#: Distance (pixels) at which the "something is hiding here" hint appears and
#: at which the Space key can successfully reveal a creature.  The hero still
#: has to stand this close to read a habitat, but catching something is no
#: longer done at arm's length - see :data:`LASSO_RANGE`.
CHECK_RANGE = 64

# ---------------------------------------------------------------------------
# Tiles, and the reach of a lasso
# ---------------------------------------------------------------------------
#: Edge length of one tile of ground, in world pixels.  The island is not laid
#: out on a rigid grid - the ground is painted in :data:`TERRAIN_CELL` specks
#: and scenery stands wherever the generator likes - so "a tile" has to mean
#: the patch of ground a creature occupies, which is what a player reads as one
#: square when they eye a distance across the grass.
TILE_SIZE = 48
#: How far a lasso reaches, counted in tiles so the number means the same thing
#: to the person holding the rope as it does to the code that measures it.
LASSO_RANGE_TILES = 3
#: :data:`LASSO_RANGE_TILES` reduced to world pixels, which is what everything
#: that actually measures a distance wants.
LASSO_RANGE = int(TILE_SIZE * LASSO_RANGE_TILES)
#: Pixels per 60 Hz frame the loop flies out from the hero's hand.
LASSO_SPEED = 7.2
#: Pixels per 60 Hz frame the rope snaps back in, which is quicker than the
#: throw so a miss feels like a miss rather than a slow apology.
LASSO_RETRACT_SPEED = 11.0
#: Radius around the flying loop that counts as a catch.  A little generous on
#: purpose: a loop is a ring of rope, not a bucket, and a player who aimed at a
#: fox should not be told the rope went through it.
LASSO_GRAB_RADIUS = 26
#: Frames of lock-out after a throw, so holding the key down cannot flail.
LASSO_COOLDOWN = 26
#: Frames a caught creature is cinched before it is banked and removed.
LASSO_CINCH = 14

# ---------------------------------------------------------------------------
# Creatures with wings
# ---------------------------------------------------------------------------
#: Species that fly.  Everything with wings lifts off rather than waiting in its
#: spot to be found, which is what makes the lasso worth carrying: a thing that
#: can leave the ground gives up its nook and has to be run down first, and a
#: rope takes it before it gets the chance, from further than the check key.
FLYING_SPECIES = ("bird", "phoenix", "pegasus", "griffin", "fairy", "dragon")
#: How close the hero may come before a perched creature takes to the air.
#: Deliberately shorter than :data:`LASSO_RANGE`: a flyer has to be catchable
#: from the very distance it objects to, or the lasso would be a promise the
#: hero cannot keep and the wings would only ever be unfair.
FLUSH_RADIUS = 118
#: Pixels per frame a startled creature climbs away from the grass.
FLY_LIFTOFF_SPEED = 3.4
#: Pixels per frame a flushed creature cruises at while it looks for a new nook.
FLY_CRUISE_SPEED = 2.4
#: Frames a flushed creature stays on the wing before it settles again.  Long
#: enough to be a chase, short enough that nobody loses a creature forever.
FLY_RECOVER = 330
#: Pixels a creature in the air is drawn above the shadow of its own feet.
FLY_ALTITUDE = 30
#: Frames of the take-off and landing glide, during which the altitude eases.
FLY_GLIDE_FRAMES = 22

# ---------------------------------------------------------------------------
# Weather and the turning of the day
# ---------------------------------------------------------------------------
#: The sky is open and nothing falls out of it.
WEATHER_CLEAR = "clear"
#: Rain: drops fall, and each one that meets something leaves a splash.
WEATHER_RAIN = "rain"
#: Snow: flakes settle, the island whitens, and it stays white for a while.
WEATHER_SNOW = "snow"
#: Every condition the sky may wear, in the order the HUD lists them.
WEATHER_KINDS = (WEATHER_CLEAR, WEATHER_RAIN, WEATHER_SNOW)
#: Seconds of real time a full dawn-to-dawn cycle takes.  Long enough that the
#: hero watches the light go rather than blinking at it, short enough that a
#: single island is not over before the first night falls.
DAY_LENGTH_SECONDS = 210.0
#: Seconds of daylight as a fraction of the cycle; the rest is night.
DAYLIGHT_FRACTION = 0.62
#: How long a spell of one kind lasts before the sky reconsiders, in seconds.
WEATHER_SPELL_SECONDS = (26.0, 58.0)
#: Odds of each change of mind, drawn in order: rain, then snow, else clear.
RAIN_CHANCE = 0.34
SNOW_CHANCE = 0.26
#: Seconds of snowfall after which the drifts begin to give way, so a storm
#: that has passed leaves the ground white for a while rather than clearing the
#: moment the sky does.
SNOW_MELT_DELAY_SECONDS = 22.0
#: Fraction of full cover the island loses per second once it starts to thaw.
#: Slow enough that the white is still there when the hero comes back round to
#: the same clearing, and slow enough to watch go while they stand in it.
SNOW_MELT_RATE = 0.038
#: Fraction of full cover a spell of snowing lays down per second.
SNOW_FALL_RATE = 0.085
#: Deepest the white may get, as a fraction of full cover.
SNOW_DEPTH_MAX = 1.0
#: Seconds of clear sky needed before the last of the white is counted gone.
SNOW_GONE_SECONDS = 90.0
#: Raindrops and flakes alive at once, and the splash animations alongside them.
RAIN_DROP_COUNT = 150
SNOW_FLAKE_COUNT = 120
SPLASH_COUNT = 26
#: Frames a splash ring takes to open and fade on the surface it was dropped on.
SPLASH_LIFETIME = 16

# ---------------------------------------------------------------------------
# Villages and the roads that join them
# ---------------------------------------------------------------------------
#: Every world, however small, carries at least this many villages.  The default
#: map size is the one this number was measured against.
MIN_VILLAGES = 3
#: Hard upper bound so a huge map still generates in a sane time.
MAX_VILLAGES = 9
#: Extra world pixels that buy one more village beyond the minimum.
VILLAGE_DENSITY_AREA = 1400000
#: Closest two village centres may stand to each other (pixels).
MIN_VILLAGE_SPACING = 560
#: Radius of the cleared, trampled ground around a village centre (pixels).  This
#: is the ground the village actually owns: its houses stand inside it, so it is
#: sized by what a house costs in width rather than by how bare a patch of earth
#: looks nicest on a map - a cottage is about ninety pixels across, and a clearing
#: narrower than four cottages is a yard with a few doors in it.
VILLAGE_CLEARING_RADIUS = 190
#: Villagers wandering a village, giving it its "lived in" feel.
VILLAGERS_PER_VILLAGE = (3, 6)
#: Width of the metalled road surface painted into the ground (pixels).  This is
#: a request rather than a promise: the ground is painted in cells, so the surface
#: comes out at least this wide and never narrower.  It is set from the hero's own
#: body rather than from what looks dainty on a map, because a track the hero
#: cannot fit along is a track that leads nowhere - and where the track runs over
#: water, the ground beside it is not there to be stepped into.
ROAD_WIDTH = 56
#: Half width of the walkable road corridor kept clear of scenery.  The road's own
#: surface is painted cell by cell and so comes out wider than :data:`ROAD_WIDTH`;
#: this is that surface plus room for a body to pass a trunk without rubbing it.
ROAD_CLEARANCE = 44
#: How far a house or a prop must stand from a road's centre line.  Deliberately
#: less than :data:`ROAD_CLEARANCE`, which is the corridor the *planted* scenery is
#: held out of: a trunk at the road's edge narrows the lane for everybody who comes
#: after, and a tree that was planted over a track can be cut.  A cottage that
#: merely leans at the lane leaves the hero a strip of metalling wider than itself
#: to walk down, and pulling houses back to the full corridor would take most of a
#: village's frontage away to protect a road nobody is standing in.
HOUSE_LANE_CLEARANCE = 30
#: Villages are handed to the hero as the spawn point, so keep the spawn clear.
VILLAGE_SPAWN_OFFSET = 46

#: Ground pixels consumed by one tree.  Lives here rather than on the generator
#: so the map-size estimator in ``terrain.py`` can price scenery without
#: importing the world builder.
TREE_DENSITY_AREA = 11000
#: Ground pixels consumed by one boulder cluster.
CLUSTER_DENSITY_AREA = 62000

# Sprite Sizes (width, height)
PLAYER_SIZE = (40, 40)
CREATURE_SIZE = (48, 48)
TREE_SIZE = (80, 100)
BOULDER_SIZE = (60, 50)
BRIDGE_SIZE = (100, 60)
BOAT_SIZE = (128, 96)
ROAD_TILE_SIZE = (128, 48)
RIVER_TILE_SIZE = (64, 64)
BUTTON_SIZE = (200, 52)
OPTION_BUTTON_SIZE = (260, 44)
NOTIFICATION_SIZE = (128, 40)
DROPDOWN_SIZE = (180, 32)
SLIDER_SIZE = (220, 24)

#: Player animation tuning.
ANIMATION_FRAMES = 2
ANIMATION_STEP_MS = 170

# Creature Settings
CREATURE_SPEED = 2
#: Fleeing (just revealed) creatures move this much faster while escaping.
CREATURE_FLEE_SPEED = 7
#: Frames a creature wanders before picking a new random heading.
MOVE_INTERVAL = 30
#: Frames a fleeing creature spends scampering across the screen before it
#: leaves the forest for good.
FLEE_LIFETIME = 260

#: Mythological creatures available in the forest (architecture contract).
CREATURE_TYPES = [
    "unicorn", "dragon", "fairy",
    "goblin", "pegasus", "griffin",
    "kraken", "phoenix", "minotaur",
]

#: Ordinary animals that can also turn up (kept for sprite/asset compatibility).
ANIMAL_TYPES = ["rabbit", "fox", "bird"]

#: Points awarded per creature type (5-30 depending on rarity).
CREATURE_SCORE_VALUES = {
    "goblin": 5,
    "rabbit": 5,
    "fox": 6,
    "bird": 6,
    "fairy": 8,
    "minotaur": 10,
    "griffin": 12,
    "pegasus": 14,
    "kraken": 18,
    "dragon": 22,
    "phoenix": 30,
    "unicorn": 25,
}
DEFAULT_SCORE_VALUE = 5

#: Where a creature may be concealed, weighted by availability in the world.
HIDING_SPOT_TYPES = ["tree", "boulder", "bridge", "river"]

#: Flavour text shown when the player stands next to an occupied hiding spot.
HINT_TEXTS = {
    "tree": "Something rustles in the leaves...",
    "boulder": "A boulder wobbles slightly...",
    "bridge": "You hear scratching under the bridge...",
    "river": "The water is rippling...",
}
#: Flavour text shown next to an already emptied hiding spot.
EMPTY_HINT_TEXT = "Whatever was here has already scampered off."

#: Text shown when a creature is discovered.
FOUND_TEXT = "+1"
#: Title of the card shown when the last creature is found.  It is a report
#: rather than a reward screen: the card lists what was found and tells the hero
#: where the boat or the plane is waiting.
WIN_TITLE_TEXT = "You found every creature!"
#: Toast shown once the last creature has vanished, and the card's first line.
WIN_BODY_TEXT = "Every creature on this island has been found"
#: Heading over the roster of species drawn on the victory card, each with its
#: own portrait beside it.
WIN_ROSTER_TEXT = "Every kind you found:"
#: Stands in for the roster rows that will not fit when the window is too short
#: to show one line per species, so the card's buttons stay on screen.
WIN_ROSTER_MORE_TEXT = "and %d more"
#: Edge length of the portrait standing beside each species on the victory card.
#: Matched to the size a creature is drawn at in the world, so the face on the
#: card is the same face the player spotted between the ferns.
ROSTER_PORTRAIT_SIZE = 44

# ---------------------------------------------------------------------------
# Island hopping
# ---------------------------------------------------------------------------
#: How much bigger the next island is than the one the hero just finished, as a
#: percentage of each axis.  Five percent is deliberately modest: it is the
#: smallest growth a player can actually feel - a two thousand pixel island
#: gains a hundred pixels of new coast, which is a whole cove to go and find -
#: while leaving room for a dozen islands before the world outgrows the machine
#: that generates it.
ISLAND_GROWTH_PERCENT = 5.0
#: Frames the crossing between two islands takes.  Long enough for the boat to
#: be seen to be sailing rather than teleporting, short enough that nobody
#: watches it twice; a click or any key cuts it short.
VOYAGE_FRAMES = 240
#: Title of the crossing screen, when the island is left by sea.
VOYAGE_TITLE_TEXT = "Setting Sail"
#: Body text of the crossing screen, when the island is left by sea.
VOYAGE_BODY_TEXT = "Making for the next island"
#: Title of the crossing screen, when the island is left by air.
FLIGHT_TITLE_TEXT = "Wheels Up"
#: Body text of the crossing screen, when the island is left by air.
FLIGHT_BODY_TEXT = "Climbing out over the water"

# ---------------------------------------------------------------------------
# Leaving the island
# ---------------------------------------------------------------------------
#: The two ways an island can be left: a boat moored at a harbour, a plane
#: parked on an airfield.  Which one an island gets is decided by the island's
#: number, so a run of them shows the player both, and the generator falls back
#: to the other kind when the coast or the flat ground is not where it needs to
#: be - an island the player cannot leave is not an island, it is a dead end.
DEPARTURE_KINDS = ("harbour", "airfield")
#: Per-kind wording and sizes.  ``site`` is what the place is called, ``vessel``
#: what the hero has to get on, ``leave`` the verb the crew use and ``title``
#: the caption of the card that sends them off.
DEPARTURE_SITES = {
    "harbour": {"site": "harbour", "vessel": "boat", "leave": "sail",
                "board": "Board"},
    "airfield": {"site": "airfield", "vessel": "plane", "leave": "fly",
                 "board": "Climb into"},
}
#: Size of the jetty sprite pushed out from the beach over the sea.
PIER_SIZE = (150, 74)
#: Size of the aeroplane parked on the airfield.
PLANE_SIZE = (150, 92)
#: Size of the windsock that shows which way the wind is off the water.
WINDSOCK_SIZE = (34, 46)
#: How close the hero has to stand for the look key to mean "get aboard" rather
#: than "look for a creature".  Deliberately tight: the ground the vessel stands
#: on is kept clear of hiding spots so the two questions never compete.
BOARD_RANGE = 56
#: The vessel is never parked on top of the place the hero arrives at, because a
#: departure the player reaches in three steps is not an errand.
DEPARTURE_MIN_SPAWN_DISTANCE = 520
#: ...and never inside the village it arrives in, whose green is already spoken
#: for by the well, the houses and the roads that meet there.  This one is a
#: preference, applied by ranking the beaches rather than by ruling them out:
#: on a small island the sand a harbour could use is the same sand the village
#: was sited on, because both of them want flat ground next to the sea.
DEPARTURE_MIN_VILLAGE_DISTANCE = 300
#: The floor under that preference - the distance from a village's own edge
#: inside which no jetty is driven at all, because a pier between two cottages is
#: not a harbour, it is an alley.
DEPARTURE_HARD_CLEAR = 70
#: Ground kept free of trees, boulders and hiding spots around the vessel, so
#: the hero can always walk up to it and the look key near it means one thing.
DEPARTURE_CLEAR_RADIUS = 130
#: How far the jetty reaches past the last dry cell, in terrain cells.
PIER_REACH_CELLS = 4
#: Length, width and apron radius of the strip the aeroplane is parked on, in
#: world pixels.  The strip is metalled with the same ground a road is, which is
#: what keeps the canopy from growing through the runway.
RUNWAY_LENGTH = 300
RUNWAY_WIDTH = 44
APRON_RADIUS = 76
#: Caption of the button that closes the victory card so the hero can walk to
#: the vessel.  There is no "set sail" button any more: the boat is a place the
#: player has to go and stand next to.
RETURN_BUTTON_TEXT = "Go to the %s"
#: Painted over the vessel while the hero is close enough to board it.
BOARD_PROMPT_TEXT = "%s the %s  [press %s]"
#: Shown when the hero asks the vessel to leave with creatures still unfound.
DEPARTURE_LOCKED_TEXT = "The %s will not %s until every creature is found"
#: Shown when the island is finished and the archipelago has run out of room.
DEPARTURE_FINAL_TEXT = ("The %s is ready to leave, but the charted sea holds no "
                        "bigger island than this one")
#: Shown at the foot of the victory card once the island is finished.  It says
#: what is true at that moment - the creatures are found and the vessel is waiting
#: somewhere else on the island - rather than claiming anyone has sailed.
DEPARTURE_READY_TEXT = "The %s is waiting at the %s - %d creatures found"
#: Toast shown when the victory card is closed and the hero has to find its way
#: to the vessel; ``%s`` is the site, ``%d`` the distance in paces.
DEPARTURE_WAYFIND_TEXT = "The %s is %d paces %s of here"
#: Caption of the island counter, on the HUD and on the crossing card.
ISLAND_LABEL_FORMAT = "Island %d"

#: Notifications live this many frames (~1 s at 60 FPS).
NOTIFICATION_LIFETIME = 60

# Key Bindings Dictionary
# Action names map onto textual key names; ``input_manager.InputManager`` turns
# those names into pygame key constants at runtime so that bindings can be
# reconfigured from the options menu without this module importing pygame.
KEY_BINDINGS = {
    'up': 'w',
    'down': 's',
    'left': 'a',
    'right': 'd',
    'check': 'space',
    'pause': 'escape'
}

#: Architecture-contract alias of :data:`KEY_BINDINGS`.
DEFAULT_KEY_BINDINGS = dict(KEY_BINDINGS)

#: Actions that translate into a movement direction vector.
MOVEMENT_ACTIONS = ("up", "down", "left", "right")

#: Every bindable action, in options-menu display order.
#: There is deliberately no ``lasso`` action.  The game has one verb key and
#: Space is it: the rope rides on ``check`` rather than on a key of its own.
#: One press is arbitrated by :meth:`app_core.GameApp._dispatch_playing` as
#: board the vessel, else look, else cast the rope - so Space throws precisely
#: in the cases where it used to do nothing at all, and nothing Space did
#: before this arrangement stops doing it now.
BINDABLE_ACTIONS = ("up", "down", "left", "right", "check", "pause")

#: Secondary (always accepted) fallback movement keys, used in addition to the
#: configured bindings so WASD players still get arrows and vice versa.
FALLBACK_MOVEMENT_KEYS = {
    'up': ('up',),
    'down': ('down',),
    'left': ('left',),
    'right': ('right',),
}

# Color Palette - 20 Named Colors as RGB Tuples
COLORS = {
    # Basic colors
    'forest_green': (34, 139, 34),
    'sky_blue': (135, 206, 235),
    'earth_brown': (139, 69, 19),
    'wood_brown': (160, 82, 45),
    'grass_green': (50, 205, 50),

    # Additional colors for variety
    'stone_gray': (128, 128, 128),
    'water_blue': (0, 191, 255),
    'cloud_white': (245, 245, 245),
    'sun_yellow': (255, 255, 0),
    'moon_gray': (211, 211, 211),

    # UI colors
    'gold': (255, 215, 0),
    'silver': (192, 192, 192),
    'bronze': (205, 127, 50),
    'red': (255, 0, 0),
    'orange': (255, 165, 0),
    'purple': (128, 0, 128),
    'pink': (255, 192, 203),

    # Background and terrain
    'sand_yellow': (244, 164, 96),
    'dirt_brown': (101, 67, 33),
    'snow_white': (255, 250, 250),

    # Terrain shading helpers (derived families of the palette above)
    'canopy_dark': (24, 96, 38),
    'canopy_light': (96, 196, 84),
    'bark_dark': (92, 45, 14),
    'bark_light': (176, 108, 54),
    'road_dirt': (150, 122, 84),
    'road_dirt_dark': (112, 90, 62),
    'road_edge': (92, 74, 50),
    'road_marking': (226, 214, 178),
    'water_deep': (18, 92, 150),
    'water_mid': (42, 140, 200),
    'water_foam': (198, 236, 250),
    'rock_dark': (84, 88, 94),
    'rock_light': (176, 180, 186),
    'moss_green': (108, 148, 72),
    'shadow': (24, 26, 22),

    # Island, upland and fresh water (world generation)
    'ocean_deep': (26, 78, 122),
    'ocean_mid': (40, 112, 166),
    'ocean_shallow': (74, 152, 198),
    'ocean_foam': (222, 242, 250),
    'sand_light': (238, 220, 168),
    'sand_mid': (214, 190, 134),
    'sand_dark': (178, 154, 104),
    'cliff_face': (104, 94, 84),
    'cliff_light': (150, 138, 122),
    'cliff_top': (104, 138, 76),
    'rock_face': (152, 150, 146),
    'rock_snow': (226, 230, 236),
    'meadow_green': (104, 176, 82),
    'meadow_light': (138, 198, 106),
    'scrub_green': (86, 132, 68),
    'fen_green': (74, 118, 78),
    'reed_green': (98, 134, 84),
    # Forest floor between the trees.  Deliberately not ``grass_green``: that lime
    # is the right colour for a cartoon canopy and the wrong one for a hundred
    # thousand pixels of ground to walk over.
    'terrain_grass': (86, 150, 78),
    'terrain_grass_dark': (66, 122, 62),
    'plaza_dirt': (168, 142, 106),
    'plaza_dirt_dark': (128, 106, 76),
    'heather_purple': (148, 112, 158),

    # Village architecture
    'thatch_gold': (206, 166, 84),
    'thatch_dark': (158, 122, 58),
    'plaster': (236, 226, 202),
    'plaster_dark': (198, 186, 160),
    # Two more plasters than the warm one: a lime-washed cottage and a cold grey
    # one are different buildings even under the same roof, and a highland village
    # built entirely in warm cream would look like the farming one up a hill.
    'plaster_cool': (206, 212, 210),
    'plaster_cool_dark': (168, 176, 176),
    'stone_light': (168, 166, 160),
    'slate_roof': (96, 104, 118),
    'slate_dark': (68, 74, 86),
    'tile_roof': (176, 84, 58),
    'tile_dark': (132, 58, 40),
    'turf_roof': (92, 138, 74),
    'turf_dark': (64, 104, 54),
    'reed_roof': (172, 154, 106),
    'reed_dark': (130, 114, 74),
    'wattle': (146, 108, 66),
    'wattle_dark': (104, 74, 44),
    'window_glow': (252, 214, 128),
    'door_wood': (108, 72, 40),
    'village_smoke': (226, 226, 222),
    'lantern_glow': (255, 208, 112),
    'cloth_red': (184, 62, 56),
    'cloth_blue': (72, 104, 164),
    'cloth_green': (96, 142, 84),
    'cloth_cream': (232, 220, 190),

    # UI family
    'ui_background': (34, 42, 36),
    'ui_panel': (52, 66, 54),
    'ui_panel_light': (78, 96, 78),
    'ui_border': (146, 168, 132),
    'ui_text': (242, 240, 226),
    'ui_text_dim': (176, 184, 168),
    'gold_dark': (176, 142, 12),
    'crimson': (188, 42, 42),
    'black': (12, 12, 12),
    'white': (255, 255, 255),
}


# Gameplay settings
DIFFICULTIES = ['Easy', 'Normal', 'Hard']
CREATURE_SPAWN_RATES = ['Slow', 'Normal', 'Fast']

#: Roaming speed multiplier picked by the "spawn rate" dropdown, which decides
#: how quickly wandering creatures pad from one nook to the next.
CREATURE_SPEED_BY_SPAWN_RATE = {'Slow': 0.6, 'Normal': 1.0, 'Fast': 1.7}

#: Wander cadence (frames between heading changes) chosen by the difficulty
#: dropdown; higher difficulty means creatures change heading more often.
MOVE_INTERVAL_BY_DIFFICULTY = {'Easy': 45, 'Normal': MOVE_INTERVAL, 'Hard': 15}

# ---------------------------------------------------------------------------
# Asset locations
# ---------------------------------------------------------------------------
#: Directory that holds this module, and the project root that contains it.
_SRC_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(_SRC_DIR)
SETTINGS_FILE = "settings.json"


def asset_path(relative_path: str) -> str:
    """
    Resolve a project relative path such as ``assets/audio/sfx_hover.wav``.

    @param relative_path: Path relative to the project root (slashes or
        backslashes accepted); absolute paths are returned unchanged
    @returns Absolute, normalised filesystem path
    """
    if os.path.isabs(relative_path):
        return os.path.normpath(relative_path)
    normalised = str(relative_path).replace("\\", "/").strip("/")
    return os.path.normpath(os.path.join(PROJECT_ROOT, *normalised.split("/")))


def ensure_directory(directory_path: str) -> str:
    """
    Create *directory_path* (and parents) when missing, never raising.

    @param directory_path: Directory to create, project relative or absolute
    @returns The normalised absolute directory path
    """
    absolute = asset_path(directory_path)
    try:
        os.makedirs(absolute, exist_ok=True)
    except OSError:
        # Read-only media or a race with another process: callers surface the
        # real error when they subsequently try to write inside the folder.
        pass
    return absolute


#: Spritesheets listed in the implementation plan; optional. When a sheet is
#: missing the renderer falls back to fully procedural pixel art.
HERO_SPRITESHEET = "assets/images/hero_spritesheet.png"
CREATURE_SPRITESHEET = "assets/images/creature_spritesheet.png"
TERRAIN_SPRITESHEET = "assets/images/terrain_spritesheet.png"
UI_BUTTON_SPRITESHEET = "assets/images/ui_menu_buttons.png"

#: Generated/loaded audio clips (see ``audio_generator.py``).
MAIN_THEME_FILE = "assets/audio/music_main_theme.wav"
GAMEPLAY_MUSIC_FILE = "assets/audio/music_gameplay_loop.wav"
#: The three other exploration loops.  One of the four is chosen when an island
#: is grown, so an archipelago does not play the same seven minutes of music on
#: every shore; see :data:`audio_generator.GAMEPLAY_SONGS`.
GAMEPLAY_SHALLOWS_FILE = "assets/audio/music_shallows.wav"
GAMEPLAY_HOLLOW_FILE = "assets/audio/music_hollow.wav"
GAMEPLAY_DRIFT_FILE = "assets/audio/music_drift.wav"
SFX_HOVER_FILE = "assets/audio/sfx_button_hover.wav"
SFX_CLICK_FILE = "assets/audio/sfx_button_click.wav"
SFX_HAPPY_ALERT_FILE = "assets/audio/sfx_happy_alert.wav"
SFX_FANFARE_FILE = "assets/audio/sfx_fanfare.wav"
SFX_SPLASH_FILE = "assets/audio/sfx_splash.wav"
SFX_RUSTLE_FILE = "assets/audio/sfx_rustle.wav"
#: The vessel's departure call, sounded the moment the hero climbs aboard.
SFX_SAIL_FILE = "assets/audio/sfx_departure_horn.wav"
#: The blunt two-note refusal of a vessel that will not start yet.
SFX_DENY_FILE = "assets/audio/sfx_denial.wav"
#: Sidecar recording which arrangement each cached soundtrack was rendered
#: from, so an edit to an arrangement reaches the player instead of being
#: shadowed by the WAV left behind by the previous one.
MUSIC_STAMPS_FILE = "assets/audio/music_stamps.json"

# ---------------------------------------------------------------------------
# Audio synthesis parameters (array based - no third party audio library)
# ---------------------------------------------------------------------------
AUDIO_SAMPLE_RATE = 22050
AUDIO_BIT_DEPTH = 16
AUDIO_CHANNELS = 1
#: Mixer buffer size; small enough for responsive SFX, large enough to avoid
#: audible drop-outs while mixing two music layers.
AUDIO_BUFFER_SIZE = 2048

#: Required minimum loop lengths from the design document (seconds).
MAIN_THEME_MIN_SECONDS = 65
GAMEPLAY_MUSIC_MIN_SECONDS = 70
#: The menu theme's march.  The design document asked for "120 bpm cheerful",
#: and 120 turned out to be half the cheer: at that pace the same notes drag, and
#: the tune read as a fantasy trailer rather than a sunny morning.  132 is the
#: tempo where the melody actually skips, and 145 is where it actually dances -
#: still short of the pace where a tune stops being singable and becomes a chase.
MAIN_THEME_BPM = 145
#: The first exploration loop, now at a walking pace that leaves room to look
#: around.  Music this slow is not waiting for the player to do something; it is
#: the speed at which somebody walks through a wood noticing things.
GAMEPLAY_MUSIC_BPM = 71
#: The other three loops each keep their own pace, because tempo is the quickest
#: way to tell two exploration themes apart: the first of these three wanders,
#: the second sits still, the third moves along without hurrying.  All four sit
#: under eighty, which is the line past which a loop starts telling the player
#: somewhere to be.
GAMEPLAY_SHALLOWS_BPM = 78
GAMEPLAY_HOLLOW_BPM = 63
GAMEPLAY_DRIFT_BPM = 74

#: Default mix levels (0.0 - 1.0).
DEFAULT_MUSIC_VOLUME = 0.7
DEFAULT_SFX_VOLUME = 0.5
MIN_VOLUME = 0.0
MAX_VOLUME = 1.0
VOLUME_STEPS = 20

# ---------------------------------------------------------------------------
# Runtime settings defaults (mutable copies live in settings.GameSettings)
# ---------------------------------------------------------------------------
DEFAULT_SETTINGS = {
    'resolution_label': RESOLUTION_LABELS[0],
    'fullscreen': False,
    'map_width': DEFAULT_MAP_WIDTH,
    'map_height': DEFAULT_MAP_HEIGHT,
    'creature_count': DEFAULT_CREATURE_COUNT,
    'difficulty': DIFFICULTIES[1],
    'spawn_rate': CREATURE_SPAWN_RATES[1],
    'music_volume': DEFAULT_MUSIC_VOLUME,
    'sfx_volume': DEFAULT_SFX_VOLUME,
    'muted': False,
    'key_bindings': dict(DEFAULT_KEY_BINDINGS),
    'seed': None,
}

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
LOG_FILE = "logs/whimsical_forest.log"
LOG_LEVEL = "INFO"
LOG_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
LOG_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
LOG_MAX_BYTES = 512 * 1024
LOG_BACKUP_COUNT = 3
