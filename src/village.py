"""WHIMSICAL FOREST - Village Art and Layout

The brief asks for villages "spread around the map, with different styles and
looks".  That is two separate problems, and this file keeps them apart:

* the *looks* - houses, props and villagers, drawn procedurally from a handful of
  style recipes, so a village can be recognisably its own without a single image
  file being shipped; and
* the *layout* - where a building may stand, which is a question about the ground
  under it, so the caller supplies a predicate rather than this module guessing.

Four roof shapes are enough to make villages read as different places.  A cottage
and a longhouse can share their walls, their door and their windows and still be
unmistakably different buildings, because what gives a building character at this
sprite size is the roof: its pitch, its shape and its material.  Villages are then
told apart by which roofs they allow, how tightly they crowd, and what they keep in
the middle - a fishing hamlet of roundhouses with troughs and nets does not look
like a hill village of slate longhouses with stock pens, and neither looks like a
mill town with its tiles and its carts.

Public surface:
    :func:`create_house_sprite`    - one house, drawn from a style recipe
    :func:`house_wall_rect`        - the part of that house you cannot walk through
    :func:`create_prop_sprite`     - well, fence, cart, lantern, stock, trough, net
    :func:`create_villager_sprite` - one wandering villager
    :func:`layout_village`         - place buildings round a village green
    :data:`VILLAGE_STYLES`         - the recipes the generator picks between
"""
import math
import random

import pygame

import config
import logging_config
import sprites

_logger = logging_config.get_logger("village")

# ---------------------------------------------------------------------------
# Style recipes
# ---------------------------------------------------------------------------
#: Roof shapes a house may have: a shallow gable, a hipped roof with clipped ends,
#: a thatched roundhouse cone, and a steep gable with a tall stack.
HOUSE_SHAPES = ("gabled", "hipped", "conical", "steep")

#: Footprint of each shape in pixels.  The height covers the whole sprite including
#: the roof, so a steep house is taller for its roof, not for its walls.
HOUSE_SIZES = {
    "gabled": (86, 74),
    "hipped": (94, 68),
    "conical": (74, 80),
    "steep": (64, 96),
}

#: Fraction of a house sprite's height that the roof claims, for the ordinary
#: shapes.  The painter lays the roof down to this line and the walls beneath it,
#: and the same number decides the part of a house a body cannot walk through -
#: see :func:`house_wall_rect`.  Keeping one pair of numbers for both means the
#: hero is never stopped by a wall that is not drawn, or stopped by a roof that is.
ROOF_HEIGHT_FRACTION = 0.54
#: A roundhouse wears a deeper cone, so more of its sprite is thatch than wall.
CONICAL_ROOF_HEIGHT_FRACTION = 0.64
#: Fraction of the sprite width the eaves throw past the wall on each side.  A
#: roundhouse thatch projects further, because it has to shelter the wall it is
#: protecting or the rain runs straight down the plaster it was built to keep dry.
EAVE_FRACTION = 1.0 / 14.0
CONICAL_INSET_FRACTION = 1.0 / 7.0
#: How far the roof lip overlaps the top of the wall band.
WALL_LIP_FRACTION = 1.0 / 16.0
#: Ground left unpainted at the foot of the sprite, where the shadow is laid.
WALL_GROUND_MARGIN = 3

#: Footprint of each prop in pixels.
PROP_SIZES = {
    "well": (34, 30),
    "fence": (58, 22),
    "cart": (48, 32),
    "lantern": (14, 42),
    "stock": (54, 34),
    "trough": (46, 26),
    "net": (50, 36),
}

#: Villager clothes, ``(cloth, trim)`` palette pairs.  Cycled through rather than
#: drawn at random, so a village has a handful of recognisable regulars in it
#: instead of an endless stream of one-off strangers.
VILLAGER_TINTS = (
    ("cloth_red", "earth_brown"),
    ("cloth_blue", "slate_dark"),
    ("cloth_green", "bark_dark"),
    ("cloth_cream", "wattle_dark"),
    ("thatch_gold", "slate_dark"),
)


def _tone(name, default=(160, 150, 130)):
    """
    Look up one palette entry, tolerating a name the config does not define.

    Village colours are decorative.  A missing entry should make a house look
    plainly painted, not stop the game from starting, so every lookup carries a
    fallback rather than raising.

    @param name: Key into :data:`config.COLORS`
    @param default: Colour returned when *name* is absent
    @returns ``(r, g, b)`` colour
    """
    value = config.COLORS.get(name)
    if value is None:
        return tuple(default)
    return tuple(value[:3])


#: One entry per village style the generator may choose between.
#:
#: ``shapes`` are the roofs that village is allowed to use - a village that mixes
#: all four looks like a housing estate, while one that uses two looks like a place
#: with a building tradition.  ``spacing`` is the gap kept between two buildings as
#: a fraction of the village radius, ``crowd`` how far from the green a building may
#: stand, ``props`` is the mix that gives the village its trade, and ``houses`` is
#: the household count the village rolls for itself.
#:
#: The household count is bounded by the frontage the clearing offers rather than by
#: how big a village ought to look.  A ring of houses stands at about 0.94 of the
#: clearing's radius, which is a little under a thousand pixels of frontage, and a
#: household costs its own width plus a lane wide enough for the hero to walk down
#: between its neighbours - about a hundred and fifty pixels.  Six plots, then, and
#: one of them generally wet or under the road.  Asking a village for eight houses it
#: has no ground for does not make it bigger; it makes every village the same size as
#: the one that was asked for six, and hides the fact that the styles differ.
VILLAGE_STYLES = {
    "fisher": {
        "shapes": ("conical", "gabled"),
        "roof": (("reed_roof", "reed_dark"), ("thatch_gold", "thatch_dark")),
        "wall": ("plaster", "wattle"),
        "spacing": 0.10,
        "crowd": 0.94,
        "props": ("trough", "net", "lantern", "well"),
        "houses": (3, 6),
    },
    "farmer": {
        "shapes": ("gabled", "hipped"),
        "roof": (("thatch_gold", "thatch_dark"), ("reed_roof", "reed_dark")),
        "wall": ("plaster", "bark_light"),
        "spacing": 0.17,
        "crowd": 1.00,
        "props": ("stock", "cart", "well", "fence"),
        "houses": (3, 6),
    },
    "highland": {
        "shapes": ("steep", "hipped"),
        "roof": (("slate_roof", "slate_dark"), ("turf_roof", "turf_dark")),
        "wall": ("stone_gray", "plaster_cool"),
        "spacing": 0.21,
        "crowd": 0.82,
        "props": ("stock", "fence", "lantern", "well"),
        "houses": (2, 5),
    },
    "mill": {
        "shapes": ("steep", "gabled", "hipped"),
        "roof": (("tile_roof", "tile_dark"), ("slate_roof", "slate_dark")),
        "wall": ("plaster_cool", "plaster"),
        "spacing": 0.13,
        "crowd": 0.96,
        "props": ("well", "cart", "lantern", "fence"),
        "houses": (4, 6),
    },
}

#: Style names in a stable order, so a seed picks the same village every run
#: regardless of how the interpreter happens to iterate a dictionary.
VILLAGE_STYLE_NAMES = tuple(sorted(VILLAGE_STYLES))


def style_of(name: str) -> dict:
    """
    Fetch one village recipe by name, falling back to the farming style.

    @param name: Key of :data:`VILLAGE_STYLES`
    @returns The recipe, or a copy of the ``farmer`` recipe for an unknown name
    """
    recipe = VILLAGE_STYLES.get(str(name))
    if recipe is None:
        return dict(VILLAGE_STYLES["farmer"])
    return recipe


def _wall_band(width: int, height: int, shape: str = "gabled") -> tuple:
    """
    Work out the band of wall a house of this size and shape stands on.

    The roof is painted over the head of this band and its eaves throw past the
    sides of it, which is what makes a house look built rather than printed: thatch
    has to stick out past the plaster or the rain runs down the wall it was raised
    to keep dry.  Both the painter and the collision box come through here, so the
    wall that stops the hero is exactly the wall the hero can see.

    @param width: Sprite width in pixels
    @param height: Sprite height in pixels
    @param shape: One of :data:`HOUSE_SHAPES`
    @returns ``(left, top, width, height)`` of the wall band inside the sprite
    """
    conical = str(shape) == "conical"
    eave = max(2, int(width * EAVE_FRACTION))
    inset = max(3, int(width * CONICAL_INSET_FRACTION)) if conical else eave
    roof_band = max(height // 2,
                    int(height * (CONICAL_ROOF_HEIGHT_FRACTION if conical
                                  else ROOF_HEIGHT_FRACTION)))
    top = roof_band - max(1, int(height * WALL_LIP_FRACTION))
    return (inset, top, max(8, width - inset * 2),
            max(8, height - top - WALL_GROUND_MARGIN))


def house_wall_rect(rect, shape: str = "gabled") -> pygame.Rect:
    """
    The part of a house a body cannot walk through: its walls, and not its roof.

    A tree is walked behind.  Its trunk stops you and the canopy above it does
    not, so you can step in under the leaves and be hidden by them, and nobody
    would dream of fencing off the shade.  A house throws the same projection, and
    for the same reason - the eaves hang past the wall on every side and the thatch
    overhangs the top of it - so the ground a roof shelters is open ground.
    Blocking the whole sprite made every cottage a solid box a third bigger than
    the building drawn on it, and walled off lanes that were never built on.

    @param rect: The house's full sprite rectangle, in world coordinates
    @param shape: One of :data:`HOUSE_SHAPES`, which decides the eave width
    @returns Rect covering the walls, inset from the sprite on three sides
    """
    area = pygame.Rect(rect)
    left, top, width, height = _wall_band(area.width, area.height, shape)
    return pygame.Rect(area.left + left, area.top + top, width, height)


def create_house_sprite(size=None, shape: str = "gabled", roof=None,
                        wall: str = "plaster", seed: int = 7, lit: bool = False):
    """
    Draw one house in the three-quarter view the rest of the game is drawn in.

    The roof is the subject of this function.  At this sprite size a wall is a
    rectangle and every rectangle is the same rectangle, but a roof can be shallow
    or steep, square or round, thatched or slated - and it is the roof that tells a
    player what kind of place they have walked into long before they can read a
    window.  Everything below it is deliberately ordinary: plaster, one door facing
    the viewer, two windows, a stack on the gable end.

    Light falls from the top left, matching the hillshading on the overview map, so
    the near-left roof slope is lit and the far one is in shadow.  A house shaded
    the other way round reads as a flat cut-out lying on top of the ground rather
    than standing on it.

    @param size: ``(width, height)`` override, default this shape's footprint
    @param shape: One of :data:`HOUSE_SHAPES`
    @param roof: ``(light, dark)`` palette names for the two roof slopes
    @param wall: Palette name for the wall plaster
    @param seed: Deterministic seed for stack placement and shingle tone
    @param lit: When True the windows glow, for a house with someone in it
    @returns Surface containing the rendered house
    """
    shape = str(shape)
    if shape not in HOUSE_SHAPES:
        shape = "gabled"
    default = HOUSE_SIZES[shape]
    width = max(24, int(size[0] if size else default[0]))
    height = max(26, int(size[1] if size else default[1]))
    tones = tuple(roof or ("thatch_gold", "thatch_dark"))
    wall_name = str(wall)

    def paint():
        surface = sprites._new_surface((width, height))
        rng = sprites._rnd(seed * 7919 + HOUSE_SHAPES.index(shape) * 31)
        light_roof = _tone(tones[0], (206, 166, 84))
        dark_roof = _tone(tones[1], (158, 122, 58))
        plaster = _tone(wall_name, (236, 226, 202))
        timber = _tone("door_wood", (108, 72, 40))
        glass = _tone("water_foam", (198, 236, 250))
        glow = _tone("window_glow", (252, 214, 128))

        # The roof overhangs the walls, so the wall block is inset by the eave
        # width.  Leaving that gap is what stops a house looking like a box with a
        # lid resting exactly on its own edges.  A roundhouse is inset further again,
        # because its thatch has to project past the wall it is protecting or the
        # rain runs straight down the walls it was built to keep dry.  The same
        # figures give the collision box, see :func:`house_wall_rect`.
        eave = max(2, int(width * EAVE_FRACTION))
        roof_band = max(height // 2,
                        int(height * (CONICAL_ROOF_HEIGHT_FRACTION
                                      if shape == "conical"
                                      else ROOF_HEIGHT_FRACTION)))
        body = pygame.Rect(_wall_band(width, height, shape))
        sprites._soft_shadow(surface, (2, height - 8, width - 4, 6), alpha=100)

        # --- walls ----------------------------------------------------------
        if shape == "conical":
            # A roundhouse wall is a short cylinder, not a box: straight sides down
            # to a rounded bottom.  Four right angles under a conical roof is the one
            # combination that makes a roundhouse look like a failed cottage, and the
            # rounded base is also what tells the eye this building is round in plan.
            pygame.draw.rect(surface, plaster,
                             (body.left, body.top, body.width,
                              max(4, body.height - body.width // 5)))
            pygame.draw.ellipse(surface, plaster,
                                (body.left, body.bottom - body.width // 2,
                                 body.width, body.width // 2))
            pygame.draw.line(surface, sprites._shade(plaster, 0.72),
                             (body.right - max(2, width // 16), body.top + 2),
                             (body.right - max(2, width // 16),
                              body.bottom - body.width // 5), 1)
        else:
            pygame.draw.rect(surface, plaster, body)
            # The right-hand wall turns away from the light, so it takes a band of
            # shadow; without it the wall is one flat plane and the house has no
            # depth.
            pygame.draw.rect(surface, sprites._shade(plaster, 0.76),
                             (body.right - max(2, width // 15), body.top,
                              max(2, width // 15), body.height))
            pygame.draw.line(surface, sprites._shade(plaster, 1.10),
                             (body.left, body.top), (body.left, body.bottom - 1), 1)
            pygame.draw.rect(surface, timber, (body.left, body.bottom - 3,
                                               body.width, 3))
            if body.height > 26:
                pygame.draw.rect(surface, sprites._shade(timber, 1.2),
                                 (body.left, body.top + 2, body.width, 2))

        # --- door and windows ------------------------------------------------
        # The door is deliberately large for the wall it is set in.  A door drawn to
        # true proportion against a house this small ends up six pixels wide, and a
        # six-pixel door reads as a window with the glass painted out.
        door_w = max(8, body.width // 4)
        door_h = max(11, int(body.height * 0.74))
        door = pygame.Rect(body.centerx - door_w // 2,
                           body.bottom - door_h - 2, door_w, door_h)
        pygame.draw.rect(surface, timber, door)
        pygame.draw.rect(surface, sprites._shade(timber, 1.35), door, 1)
        pygame.draw.circle(surface, _tone("lantern_glow", (255, 208, 112)),
                           (door.right - 3, door.centery + 1), 1)
        pane = max(5, min(10, body.width // 6))
        for side in (-1, 1):
            centre_x = body.centerx + side * (body.width * 3 // 8)
            window = pygame.Rect(centre_x - pane // 2,
                                 body.top + max(3, body.height // 7), pane, pane)
            if window.left <= door.left or window.right >= door.right:
                continue
            pygame.draw.rect(surface, glow if lit else glass, window)
            pygame.draw.rect(surface, timber, window, 1)
            pygame.draw.line(surface, timber, (window.centerx, window.top),
                             (window.centerx, window.bottom - 1), 1)

        # --- roof, then the stack that sits on it ------------------------------
        _paint_roof(surface, shape, width, max(1, height // 20), roof_band,
                    max(2, width // 6), light_roof, dark_roof, rng)
        return surface

    key = sprites.cache_key('house', shape, width, height, tones, wall_name,
                            int(seed), bool(lit))
    return sprites._cached_render(key, paint)


def _paint_roof(surface, shape, width, apex_y, eave_y, ridge, light, dark, rng):
    """
    Draw the roof, its shingle courses, and the stack that pokes through it.

    Split out from the house painter because this is the one part that genuinely
    differs between styles - everything else is the same wall with the same door -
    and because four roofs is the entire visual vocabulary the game has for "these
    are not the same people as those people over the hill".

    @param surface: Destination surface, drawn on in place
    @param shape: One of :data:`HOUSE_SHAPES`
    @param width: Sprite width in pixels
    @param apex_y: Y of the ridge or apex
    @param eave_y: Y where the roof meets the wall
    @param ridge: Half-length of the ridge, in pixels
    @param light: Colour of the slope facing the light
    @param dark: Colour of the slope facing away
    @param rng: :class:`random.Random` placing the stack
    """
    left, right, mid = 0, width - 1, width // 2
    # The stack goes on before the roof, not after.  Drawn afterwards it sits on top
    # of the slope like a stamp, and the only honest way to show a chimney is the
    # other way round: the roof covers the part of it that is inside the building,
    # and what survives above the slope is the part that is outside it.
    _roof_stack(surface, shape, width, apex_y, eave_y, rng)
    if shape == "conical":
        pygame.draw.polygon(surface, dark, [(mid, apex_y), (right, eave_y),
                                            (left, eave_y)])
        pygame.draw.polygon(surface, light, [(mid, apex_y), (mid, eave_y),
                                             (left, eave_y)])
        # Concentric courses of thatch, widening as they descend.  Straight lines
        # running down a cone read as a flat triangle; rings are the only way to
        # show that this roof is round.
        for ring in range(2, 6):
            ratio = ring / 6.0
            y = int(apex_y + (eave_y - apex_y) * ratio)
            half = max(1, int((right - left) * 0.5 * ratio))
            pygame.draw.line(surface, sprites._shade(dark, 0.86),
                             (mid - half, y), (mid + half, y), 1)
        pygame.draw.circle(surface, _tone("bark_dark", (92, 45, 14)),
                           (mid, apex_y + 1), max(1, width // 22))
        pygame.draw.line(surface, sprites._shade(dark, 0.7),
                         (left, eave_y), (right, eave_y), 1)
        return

    inset = max(3, width // 6)
    shoulder = apex_y + max(3, int((eave_y - apex_y) * 0.34))
    if shape == "steep":
        pygame.draw.polygon(surface, dark, [(mid - ridge, shoulder),
                                            (mid + ridge, shoulder),
                                            (right, eave_y), (left, eave_y)])
        pygame.draw.polygon(surface, light, [(mid - ridge, apex_y),
                                             (mid + ridge, apex_y),
                                             (mid + ridge, shoulder),
                                             (mid - ridge, shoulder)])
        pygame.draw.polygon(surface, sprites._shade(dark, 0.78),
                            [(mid + ridge, shoulder), (right, eave_y),
                             (mid + ridge, eave_y)])
        top, near = shoulder, mid + ridge
    elif shape == "hipped":
        pygame.draw.polygon(surface, dark, [(left + inset, apex_y + 1),
                                            (right - inset, apex_y + 1),
                                            (right, eave_y), (left, eave_y)])
        pygame.draw.polygon(surface, light, [(left + inset, apex_y + 1),
                                             (mid, apex_y + 1), (mid, eave_y),
                                             (left, eave_y)])
        pygame.draw.polygon(surface, sprites._shade(dark, 0.8),
                            [(right - inset, apex_y + 1), (right, eave_y),
                             (mid, eave_y), (mid, apex_y + 1)])
        top, near = apex_y, inset
    else:  # gabled
        # The near slope is a trapezoid whose top edge is the ridge, and the ridge is
        # inset only slightly: a gable seen from its long side has a ridge nearly as
        # long as the building, and shortening it is what turns a gable into a hip.
        gable = max(2, width // 14)
        pygame.draw.polygon(surface, dark, [(left, eave_y), (right, eave_y),
                                            (right - gable, apex_y),
                                            (left + gable, apex_y)])
        pygame.draw.polygon(surface, sprites._shade(light, 1.06),
                            [(left, eave_y), (mid, eave_y),
                             (left + gable, apex_y)])
        top, near = apex_y, gable
    _roof_courses(surface, top, eave_y, near, light, dark)


def _roof_courses(surface, top_y, eave_y, shrink, light, dark) -> None:
    """
    Lay the shingle courses across a roof, narrowing as they rise.

    They are the only texture the roof gets, and they are what stops it reading as
    one flat polygon laid over the wall: parallel lines that follow the eave tell
    the eye this is hundreds of small overlapping pieces of thatch, tile or slate,
    which is what a roof actually is.

    @param surface: Destination surface, drawn on in place
    @param top_y: Y the courses start from, at the top of the main slope
    @param eave_y: Y the courses end at, along the eave
    @param shrink: How much the roof narrows at the top, in pixels
    @param light: Colour of the slope facing the light
    @param dark: Colour of the slope facing away
    """
    span = max(1, eave_y - top_y)
    for course in range(1, max(3, span // 5) + 1):
        ratio = course / float(max(3, span // 5) + 1)
        y = int(top_y + span * ratio)
        inset = int(shrink * (1.0 - ratio))
        pygame.draw.line(surface, sprites._shade(dark, 0.84),
                         (inset, y), (surface.get_width() - 1 - inset, y), 1)
    pygame.draw.line(surface, sprites._shade(light, 1.25),
                     (0, eave_y), (surface.get_width() - 1, eave_y), 1)
    pygame.draw.line(surface, sprites._shade(dark, 0.66),
                     (0, eave_y + 1), (surface.get_width() - 1, eave_y + 1), 1)


def _roof_stack(surface, shape, width, apex_y, eave_y, rng) -> None:
    """
    Put a chimney through the roof, on whichever side of the ridge has room.

    A roundhouse is skipped entirely: its smoke hole is at the apex, and sticking a
    brick stack through a thatched cone looks wrong for the very good reason that it
    is wrong.  Everything else gets one stack, drawn before the roof polygons so the
    slope hides the part of it that stands inside the building, placed off-centre
    from a seeded roll so a row of houses by the same builder does not march in
    perfect alignment.

    @param surface: Destination surface, drawn on in place
    @param shape: One of :data:`HOUSE_SHAPES`
    @param width: Sprite width in pixels
    @param apex_y: Y of the ridge
    @param eave_y: Y where the roof meets the wall
    @param rng: :class:`random.Random` placing the stack along the ridge
    """
    if shape == "conical":
        return
    stack_w = max(4, width // 16)
    # Deliberately stubby.  A chimney drawn to the height that would actually carry
    # smoke away from a roof this small ends up taller than the house, and a house
    # with a pale spire on it reads as a lighthouse rather than as a dwelling.
    stack_h = max(8, min(15, (eave_y - apex_y) // 3))
    side = 1 if rng.random() < 0.72 else -1
    offset = rng.randrange(width // 8, max(width // 8 + 1, width // 4))
    centre_x = width // 2 + side * offset
    stack = pygame.Rect(min(width - stack_w - 1, max(1, centre_x - stack_w // 2)),
                        max(0, apex_y - stack_h // 3), stack_w, stack_h)
    stone = sprites._mix(_tone("stone_light", (168, 166, 160)),
                         _tone("slate_dark", (68, 74, 86)), 0.28)
    pygame.draw.rect(surface, stone, stack)
    pygame.draw.rect(surface, sprites._shade(stone, 0.72),
                     (stack.right - max(1, stack_w // 3), stack.top,
                      max(1, stack_w // 3), stack.height))
    pygame.draw.rect(surface, sprites._shade(stone, 1.16),
                     (stack.left - 1, stack.top, stack.width + 2,
                      max(2, stack_h // 6)))


def create_prop_sprite(kind: str = "well", size=None, seed: int = 11):
    """
    Draw one village prop.

    Props are what make a village a place rather than a housing estate: the well
    everyone meets at, the stock pen that says this village eats meat it has to walk
    to market, the nets that say it eats fish instead.  Each is drawn from a
    silhouette - a hoop roof over a round curb, three rails and two posts, a bed on
    two big wheels - because at this size and distance detail is invisible, and a
    prop that relies on detail reads as an unidentifiable smudge.

    @param kind: Key of :data:`PROP_SIZES`
    @param size: ``(width, height)`` override, default this prop's footprint
    @param seed: Deterministic seed for plank, rope and tone variation
    @returns Surface containing the rendered prop
    """
    kind = str(kind)
    if kind not in PROP_SIZES:
        kind = "well"
    default = PROP_SIZES[kind]
    width = max(8, int(size[0] if size else default[0]))
    height = max(8, int(size[1] if size else default[1]))

    def paint():
        surface = sprites._new_surface((width, height))
        rng = sprites._rnd(seed * 6151 + len(kind) * 101)
        palette = {
            "timber": _tone("door_wood", (108, 72, 40)),
            "pale": _tone("bark_light", (176, 108, 54)),
            "dark": _tone("bark_dark", (92, 45, 14)),
            "stone": _tone("stone_light", (168, 166, 160)),
            "rope": _tone("reed_roof", (172, 154, 106)),
            "glow": _tone("lantern_glow", (255, 208, 112)),
            "water": _tone("water_mid", (42, 140, 200)),
            "thatch": _tone("thatch_dark", (158, 122, 58)),
        }
        sprites._soft_shadow(surface, (2, height - 6, width - 4, 5), alpha=90)
        _PROP_PAINTERS[kind](surface, width, height, palette, rng)
        return surface

    key = sprites.cache_key('prop', kind, width, height, int(seed))
    return sprites._cached_render(key, paint)


def _paint_well(surface, width, height, tone, rng) -> None:
    """
    Draw a stone well with a small pitched roof on two posts.

    @param surface: Destination surface, drawn on in place
    @param width: Sprite width in pixels
    @param height: Sprite height in pixels
    @param tone: Shared prop palette
    @param rng: :class:`random.Random` for variation
    """
    curb_h = max(6, height // 3)
    curb = pygame.Rect(3, height - curb_h - 5, width - 6, curb_h)
    pygame.draw.ellipse(surface, tone["stone"], curb)
    pygame.draw.ellipse(surface, tone["dark"], curb, 2)
    pygame.draw.ellipse(surface, _tone("water_deep", (18, 92, 150)),
                        (curb.left + 3, curb.top, max(2, curb.width - 6),
                         max(2, curb.height // 2)))
    post_w = max(2, width // 14)
    roof_base = max(4, height // 3)
    pygame.draw.rect(surface, tone["timber"], (5, roof_base, post_w,
                                               curb.top - roof_base + 3))
    pygame.draw.rect(surface, tone["timber"],
                     (width - 5 - post_w, roof_base, post_w,
                      curb.top - roof_base + 3))
    # A pitched roof rather than a hoop: a hoop reads as a bucket handle at this
    # size, and a bucket handle on top of a well is not a thing that exists.
    apex = max(1, height // 10)
    pygame.draw.polygon(surface, tone["pale"],
                        [(1, roof_base + 2), (width - 1, roof_base + 2),
                         (width // 2, apex)])
    pygame.draw.polygon(surface, sprites._shade(tone["pale"], 0.72),
                        [(width // 2, apex), (width - 1, roof_base + 2),
                         (width // 2, roof_base + 2)])
    pygame.draw.line(surface, tone["rope"], (width // 2, roof_base + 3),
                     (width // 2, curb.top + 2), 1)
    pygame.draw.rect(surface, tone["timber"],
                     (width // 2 - 3, curb.top + 1, 6, 5))
    pygame.draw.rect(surface, tone["pale"],
                     (width // 2 - 3, curb.top + 1, 6, 2))


def _paint_fence(surface, width, height, tone, rng) -> None:
    """
    Draw a three-post paddock fence.

    @param surface: Destination surface, drawn on in place
    @param width: Sprite width in pixels
    @param height: Sprite height in pixels
    @param tone: Shared prop palette
    @param rng: :class:`random.Random` for variation
    """
    rail_h = max(2, height // 7)
    post_w = max(3, width // 14)
    posts = max(3, width // 18)
    for index in range(posts):
        x = int(index * (width - post_w) / float(max(1, posts - 1)))
        pygame.draw.rect(surface, tone["timber"], (x, 0, post_w, height - 4))
        pygame.draw.rect(surface, tone["pale"], (x, 0, max(1, post_w // 2),
                                                 height - 4))
    for row in range(2):
        y = max(1, height // 6) + row * max(3, height // 3)
        pygame.draw.line(surface, tone["pale"], (0, y), (width - 1, y + 1),
                         rail_h)


def _paint_cart(surface, width, height, tone, rng) -> None:
    """
    Draw a farm cart bed on two spoked wheels.

    @param surface: Destination surface, drawn on in place
    @param width: Sprite width in pixels
    @param height: Sprite height in pixels
    @param tone: Shared prop palette
    @param rng: :class:`random.Random` for variation
    """
    bed = pygame.Rect(2, height // 4, width - 4, max(4, height // 3))
    pygame.draw.rect(surface, tone["timber"], bed)
    pygame.draw.rect(surface, tone["pale"],
                     (bed.left, bed.top, bed.width, max(2, bed.height // 3)))
    for slat in range(1, 4):
        x = bed.left + bed.width * slat // 4
        pygame.draw.line(surface, tone["dark"], (x, bed.top),
                         (x, bed.bottom - 1), 1)
    wheel_r = max(4, height // 3)
    axle_y = height - wheel_r - 2
    for centre in (wheel_r + 1, width - wheel_r - 1):
        pygame.draw.circle(surface, tone["dark"], (centre, axle_y), wheel_r, 2)
        pygame.draw.circle(surface, tone["timber"], (centre, axle_y),
                           max(1, wheel_r // 3))
        pygame.draw.line(surface, tone["dark"], (centre - wheel_r, axle_y),
                         (centre + wheel_r, axle_y), 1)
        pygame.draw.line(surface, tone["dark"], (centre, axle_y - wheel_r),
                         (centre, axle_y + wheel_r), 1)


def _paint_lantern(surface, width, height, tone, rng) -> None:
    """
    Draw a lamp post with a lit head.

    @param surface: Destination surface, drawn on in place
    @param width: Sprite width in pixels
    @param height: Sprite height in pixels
    @param tone: Shared prop palette
    @param rng: :class:`random.Random` for variation
    """
    post_w = max(2, width // 4)
    pygame.draw.rect(surface, tone["timber"],
                     (width // 2 - post_w // 2, height // 4, post_w,
                      height - height // 4 - 3))
    head = max(5, width)
    lamp = pygame.Rect(width // 2 - head // 2, 3, head, max(4, height // 4))
    pygame.draw.rect(surface, tone["dark"], lamp)
    pygame.draw.rect(surface, tone["glow"],
                     (lamp.left + 1, lamp.top + 1, max(1, lamp.width - 2),
                      max(1, lamp.height - 2)))
    pygame.draw.polygon(surface, tone["dark"],
                        [(lamp.left - 1, lamp.top), (lamp.right + 1, lamp.top),
                         (lamp.centerx, max(0, lamp.top - 3))])


def _paint_stock(surface, width, height, tone, rng) -> None:
    """
    Draw a stock pen: railed enclosure with a trough of feed inside it.

    @param surface: Destination surface, drawn on in place
    @param width: Sprite width in pixels
    @param height: Sprite height in pixels
    @param tone: Shared prop palette
    @param rng: :class:`random.Random` for variation
    """
    pen = pygame.Rect(1, height // 3, width - 2,
                      max(4, height - height // 3 - 5))
    pygame.draw.rect(surface, sprites._with_alpha(tone["pale"], 200), pen)
    pygame.draw.rect(surface, tone["timber"], pen, 2)
    for row in range(1, 3):
        y = pen.top + pen.height * row // 3
        pygame.draw.line(surface, tone["timber"], (pen.left, y),
                         (pen.right - 1, y), 2)
    for post in range(3):
        pygame.draw.rect(surface, tone["dark"],
                         (pen.left + pen.width * post // 2, pen.top - 2, 3,
                          pen.height + 4))
    # A pen with nothing in it reads as a decorative garden edging rather than as
    # somewhere animals are kept, so the trough is not optional.
    pygame.draw.ellipse(surface, tone["thatch"],
                        (pen.left + 4, pen.top + 3, max(3, pen.width // 2),
                         max(3, pen.height // 3)))


def _paint_trough(surface, width, height, tone, rng) -> None:
    """
    Draw a water trough: a hooped tub on four stubby legs, with water in it.

    @param surface: Destination surface, drawn on in place
    @param width: Sprite width in pixels
    @param height: Sprite height in pixels
    @param tone: Shared prop palette
    @param rng: :class:`random.Random` for variation
    """
    leg_h = max(3, height // 5)
    tub = pygame.Rect(2, 1, width - 4, max(6, height - leg_h - 3))
    for leg in (tub.left + 2, tub.right - 4):
        pygame.draw.rect(surface, tone["dark"],
                         (leg, tub.bottom - 1, 3, leg_h + 2))
    pygame.draw.rect(surface, tone["timber"], tub)
    pygame.draw.rect(surface, tone["pale"],
                     (tub.left, tub.top, tub.width, max(2, tub.height // 3)))
    pygame.draw.rect(surface, tone["dark"], tub, 1)
    for hoop in range(1, 3):
        x = tub.left + tub.width * hoop // 3
        pygame.draw.line(surface, tone["dark"], (x, tub.top),
                         (x, tub.bottom - 1), 2)
    # The water is drawn as a bright band just inside the rim rather than as a
    # filled ellipse, because the trough is seen slightly from above and the only
    # part of the surface that catches the light is the far edge of it.
    pygame.draw.line(surface, _tone("water_foam", (198, 236, 250)),
                     (tub.left + 2, tub.top + 2), (tub.right - 3, tub.top + 2),
                     max(2, tub.height // 4))


def _paint_net(surface, width, height, tone, rng) -> None:
    """
    Draw a fishing net hanging over a pair of posts to dry.

    A net is drawn as an open diamond grid rather than as a filled shape, because a
    net is defined by what is missing from it.  Filling the silhouette in gives a
    sack, and a fishing village with a sack drying on it is a different and much
    poorer story than one with a net.

    @param surface: Destination surface, drawn on in place
    @param width: Sprite width in pixels
    @param height: Sprite height in pixels
    @param tone: Shared prop palette
    @param rng: :class:`random.Random` for variation
    """
    post_w = max(2, width // 18)
    bar_y = max(2, height // 6)
    for side in (2, width - 2 - post_w):
        pygame.draw.rect(surface, tone["timber"],
                         (side, bar_y, post_w, height - bar_y - 3))
    pygame.draw.rect(surface, tone["pale"], (0, bar_y, width, max(2, post_w)))
    mesh = sprites._with_alpha(_tone("cloth_cream", (232, 220, 190)), 235)
    # The net narrows as it hangs, and the mesh follows that narrowing.  A grid hung
    # dead straight is a fence, and this village already has one of those.
    strands = 5
    columns = 4
    top_left, top_right = 4, width - 5
    bottom_left = int(width * 0.24)
    bottom_right = int(width * 0.76)
    foot = height - 5
    for index in range(strands + 1):
        ratio = index / float(strands)
        pygame.draw.line(surface, mesh,
                         (int(top_left + (top_right - top_left) * ratio),
                          bar_y + 2),
                         (int(bottom_left + (bottom_right - bottom_left) * ratio),
                          foot), 1)
    for row in range(1, columns + 1):
        ratio = row / float(columns)
        left_x = int(top_left + (bottom_left - top_left) * ratio)
        right_x = int(top_right + (bottom_right - top_right) * ratio)
        y = int(bar_y + 2 + (foot - bar_y - 2) * ratio)
        pygame.draw.line(surface, mesh, (left_x, y), (right_x, y), 1)
    # A lead line along the bottom: the weight that holds a net open in the water is
    # also the one thing about it that is unmistakable when it is hung out to dry.
    pygame.draw.line(surface, tone["dark"], (bottom_left, foot),
                     (bottom_right, foot), max(2, height // 14))
    for index in range(strands + 1):
        ratio = index / float(strands)
        pygame.draw.circle(surface, tone["dark"],
                           (int(bottom_left + (bottom_right - bottom_left) * ratio),
                            foot), max(1, width // 24))


#: Which painter draws which prop, keyed by :data:`PROP_SIZES`.
_PROP_PAINTERS = {
    "well": _paint_well,
    "fence": _paint_fence,
    "cart": _paint_cart,
    "lantern": _paint_lantern,
    "stock": _paint_stock,
    "trough": _paint_trough,
    "net": _paint_net,
}


def create_villager_sprite(size=(22, 32), tint: int = 0, seed: int = 3,
                           hat: bool = True):
    """
    Draw one villager, standing and facing the viewer.

    Villagers are scenery rather than characters: they are there to make a village
    look inhabited from across the green, and to be walked past.  So the sprite is
    built from the three things that read as "person" at twenty pixels - a head, a
    tunic of a solid colour, and a stance with two feet apart - and nothing else.
    Faces at this size are just smudges, and a smudge reads as a deformity.

    The default height is deliberately about two fifths of a house.  Made to any
    larger scale the villagers dominate their own village and the whole settlement
    reads as a model railway; made smaller they vanish against the ground.

    @param size: ``(width, height)`` of the sprite
    @param tint: Index into :data:`VILLAGER_TINTS` for the clothes
    @param seed: Deterministic seed for hair and hem variation
    @param hat: When False the villager goes bare-headed
    @returns Surface containing the rendered villager
    """
    width = max(12, int(size[0]))
    height = max(18, int(size[1]))
    tint = int(tint) % len(VILLAGER_TINTS)

    def paint():
        surface = sprites._new_surface((width, height))
        rng = sprites._rnd(seed * 104729 + tint * 17 + (1 if hat else 0))
        cloth = _tone(VILLAGER_TINTS[tint][0], (184, 62, 56))
        trim = _tone(VILLAGER_TINTS[tint][1], (139, 69, 19))
        skin = _tone("plaster", (236, 226, 202))
        skin = sprites._mix(skin, _tone("cloth_red", (184, 62, 56)), 0.16)
        hair = _tone("bark_dark", (92, 45, 14))

        sprites._soft_shadow(surface, (2, height - 5, width - 4, 4), alpha=95)
        leg_h = max(4, height // 5)
        hem_y = height - leg_h - 4
        torso = pygame.Rect(width // 6, hem_y - max(8, height // 2),
                            max(6, width - width // 3),
                            max(8, height // 2))
        # Two feet set apart, not one blob: a single column under a tunic reads as a
        # post, and a post does not walk.
        foot_w = max(2, width // 5)
        for offset in (-1, 1):
            pygame.draw.rect(surface, trim,
                             (torso.centerx + offset * foot_w - foot_w // 2,
                              hem_y + 1, foot_w, leg_h))
            pygame.draw.rect(surface, sprites._shade(trim, 0.7),
                             (torso.centerx + offset * foot_w - foot_w // 2,
                              hem_y + leg_h - 2, foot_w, 2))
        pygame.draw.rect(surface, cloth, torso)
        pygame.draw.rect(surface, sprites._shade(cloth, 0.78),
                         (torso.right - max(1, width // 8), torso.top,
                          max(1, width // 8), torso.height))
        pygame.draw.rect(surface, trim,
                         (torso.left, torso.bottom - max(2, torso.height // 4),
                          torso.width, max(2, torso.height // 4)))
        # Arms hang inside the tunic's silhouette, separated from it by a darker
        # line; without that line the torso is one wide block with no shoulders.
        for offset in (-1, 1):
            arm = pygame.Rect(torso.centerx
                              + offset * (torso.width // 2 - max(1, width // 10))
                              - max(1, width // 12),
                              torso.top + 2, max(2, width // 7),
                              torso.height - max(3, torso.height // 4))
            pygame.draw.rect(surface, sprites._shade(cloth, 0.86), arm)
            pygame.draw.rect(surface, skin,
                             (arm.left, arm.bottom, arm.width,
                              max(2, height // 14)))
        head_r = max(3, min(width // 3, height // 7))
        head = pygame.Rect(0, 0, head_r * 2, head_r * 2)
        head.center = (width // 2, torso.top - head_r + 1)
        pygame.draw.ellipse(surface, skin, head)
        pygame.draw.arc(surface, hair, head, 3.3, 6.05, max(1, head_r // 2))
        pygame.draw.rect(surface, hair,
                         (head.left + 1, head.top + 1, head.width - 2,
                          max(1, head_r // 2)))
        if hat:
            brim = pygame.Rect(head.left - max(1, head_r // 2),
                               head.top + max(1, head_r // 2),
                               head.width + max(2, head_r),
                               max(2, head_r // 2))
            pygame.draw.ellipse(surface, sprites._mix(trim, (60, 46, 30), 0.4),
                                brim)
            pygame.draw.rect(surface, trim,
                             (head.centerx - head_r + 1, brim.top - head_r,
                              head_r * 2 - 2, head_r + 1))
        return surface

    key = sprites.cache_key('villager', width, height, tint, int(seed),
                            bool(hat))
    return sprites._cached_render(key, paint)


# ---------------------------------------------------------------------------
# Layout
# ---------------------------------------------------------------------------
#: Fraction of the village radius left clear in the middle as the village green.
#: This has to be big enough to hold the well and the clutter around it - the
#: fittings are thirty to sixty pixels across, and a green narrower than two of them
#: side by side leaves the village with a well and nothing else.
GREEN_FRACTION = 0.45
#: How many times a rejected building site may be nudged before it is given up on.
SITE_RETRIES = 5
#: Nominal width a household needs along a ring, in pixels, before the ring is
#: considered full.  Houses are roughly this wide, so this is what decides how many
#: fit before they start standing on each other.
HOUSE_FRONTAGE = 70
#: The lane between two neighbouring houses has to be wide enough for the hero to
#: walk down.  A ring is a wall for every purpose that matters - the hero cannot
#: walk through a house - so a ring whose gaps are narrower than a body turns the
#: village green into a locked room, and a village the hero cannot walk out of takes
#: every road, every creature and every other village on the island with it.  The
#: style's own spacing is a roof-clearance figure, worked out so that neighbouring
#: gables do not overlap on the page, and it has never once been tested against a
#: body walking between them.
GATE_CLEARANCE = config.PLAYER_SIZE[0] + 16
#: How flat the ring of houses is drawn, as a fraction of its width, so the village
#: arrives as the ellipse a tilted view makes of a circle on level ground.
RING_SQUASH = 0.86


def _overlaps(rect, placed, gap: int) -> bool:
    """
    Report whether *rect* crowds any already-placed footprint.

    @param rect: Proposed footprint
    @param placed: Footprints already accepted
    @param gap: Clearance kept between two buildings, in pixels
    @returns True when the proposal is too close to something standing
    """
    for other in placed:
        if rect.inflate(gap * 2, gap * 2).colliderect(other):
            return True
    return False


def layout_village(rng, centre, radius: int, style: str = "farmer",
                   houses: int = None, props: int = None, fits=None) -> list:
    """
    Place a village's houses and props around its green.

    Buildings go on rings rather than being scattered, because that is how a village
    actually forms: households face the piece of ground they share, and the settlement
    grows outward from it.  Scattering them uniformly produces exactly the thing no
    village ever is - eight houses equidistant from one another with nothing in the
    middle.  How many rings there are is decided by the ground rather than by a fixed
    pair of radii: another ring is only added where a whole house will fit between the
    last one and the green, so a small holding takes one and a large one two or three.
    At the clearing radius the generator uses today that works out as exactly one ring
    for every style, which is not a limitation of the layout but of the ground it is
    given - a second ring needs a clearing about a fifth wider again.

    The green is left deliberately empty apart from a well and a prop or two.  It is
    where the villagers walk and where the hero arrives, and a village with its green
    built over reads as a crowd rather than as a community.

    Nothing here knows anything about terrain: the caller passes ``fits``, which says
    whether a footprint stands on ground a building may occupy.  That keeps this
    module reusable for a camp, a farmstead or a shrine without its having to invent
    a terrain system to go with it.

    @param rng: :class:`random.Random` the village is being laid out from
    @param centre: ``(x, y)`` world position of the village green
    @param radius: Radius in pixels of the ground the village may use
    @param style: Key of :data:`VILLAGE_STYLES`
    @param houses: Household count, default the style's own range
    @param props: Prop count, default one per prop kind the style keeps
    @param fits: ``callable(rect) -> bool``, True when a footprint may stand there
    @returns List of dicts with ``kind``, ``shape`` or ``prop``, ``rect``, ``lit``
        and ``seed``, ordered back to front so they can be drawn in sequence
    """
    recipe = style_of(style)
    fits = fits or (lambda rect: True)
    centre_x, centre_y = int(centre[0]), int(centre[1])
    radius = max(60, int(radius))
    if houses is None:
        low, high = recipe["houses"]
        houses = rng.randint(low, high)
    if props is None:
        props = max(2, len(recipe["props"]))
    gap = int(radius * float(recipe["spacing"]))
    crowd = float(recipe["crowd"])
    shapes, roofs, walls = recipe["shapes"], recipe["roof"], recipe["wall"]

    placed = []
    built = []
    # A random start angle, and a slight wobble on top of evenly spaced angles.
    # Perfectly even angles look planned, and a planned village is a modern idea;
    # real ones curve round their green at whatever width the ground allowed.
    start = rng.uniform(0.0, math.tau)
    # Houses are laid ring by ring rather than alternating between rings.  Laid
    # alternately, the second ring inherits the first ring's angles and every outer
    # household ends up directly behind an inner one, where the two are too close to
    # stand - which silently halves the village's capacity and leaves it looking like
    # three cottages round a pond.  Staggering the outer ring half a step puts each
    # house in the gap its neighbour left instead.
    # Ring radii come from the ground rather than from a fixed pair of fractions.
    # The outer ring stands where the village's own land runs out, and every ring
    # inside it is set half a house-depth nearer the green.  Two rings fixed at
    # fractions of the radius look tidy on paper and produce a crowd in practice,
    # because a house is very nearly as deep as the gap the fractions leave between
    # them - and a village whose second ring is rejected for standing in the first
    # ring's walls is a village that quietly lost half its households.
    frontage = max(HOUSE_SIZES[shape][0] for shape in shapes)
    depth = max(HOUSE_SIZES[shape][1] for shape in shapes)
    # The pitch is the width of the widest house the style builds plus the clearance
    # the style wants between neighbours.  A nominal frontage smaller than the houses
    # themselves promises slots that the overlap test then refuses, and the ring fills
    # to half its capacity with houses that were never going to be accepted.
    pitch = max(HOUSE_FRONTAGE, frontage) + max(gap, GATE_CLEARANCE)
    rings = []
    standing = radius * crowd * 0.94
    # A ring is only worth another if the ground inside it will still hold a whole
    # house clear of the green: the next ring in stands half a depth nearer the
    # middle, and it has to stay clear of the green's own edge by the same margin.
    # ``rings`` is built outermost first and reversed below, so ``rings[0]`` is always
    # the ring nearest the green whatever the ground settled on.
    while len(rings) < 3 and standing > radius * GREEN_FRACTION + depth * 0.5:
        rings.append(standing)
        standing -= depth * 0.5 + gap
    rings.reverse()
    for ring_index, standing in enumerate(rings):
        if len(built) >= houses:
            break
        # The girth is taken from the ellipse the ring is drawn as rather than the
        # circle it is thought in: the squash shortens the ground between houses by
        # more than a tenth, and a ring counted off the circle ends up standing
        # closer together than the pitch that was used to count it.
        reach = standing * RING_SQUASH
        girth = math.pi * (3.0 * (standing + reach)
                           - math.sqrt((3.0 * standing + reach)
                                       * (standing + 3.0 * reach)))
        per_ring = max(3, int(girth / pitch))
        step = math.tau / per_ring
        # The outer ring is staggered half a step against the one inside it, so a
        # household stands in the gap its neighbour left rather than behind it.
        offset = start + (step * 0.5 if ring_index % 2 else 0.0)
        # The ring is counted out for the households it could hold and then walked
        # twice.  The first pass takes the frontages in order; the second goes back
        # along the same angles filling the plots the first pass had to leave - the
        # corner that turned out to be wet, the frontage the lane came in on, the
        # plot a neighbour's gables reached a little further than expected.  Walked
        # once, a village that lost three of six plots to bad ground simply has three
        # houses, and a hamlet of three cottages where the ground holds six is a
        # village that quietly lost half its people to the map generator.
        for slot in range(per_ring * 2):
            if len(built) >= houses:
                break
            angle = offset + slot * step + rng.uniform(-0.16, 0.16)
            # The ring is a band of ground rather than a line drawn on it.  A site
            # refused where the lane comes in, or where the field turns to wet, has
            # to be able to step a pace further out and try again, and a ring drawn
            # at one distance offers nowhere to step.  It also makes the village look
            # like what it is: households set down over a generation at whatever
            # depth each one wanted, not a colonnade.
            distance = standing * rng.uniform(0.93, 1.08)
            shape = shapes[(ring_index * per_ring + slot) % len(shapes)]
            base_w, base_h = HOUSE_SIZES[shape]
            scale = rng.uniform(0.86, 1.16)
            width = max(24, int(base_w * scale))
            height = max(26, int(base_h * scale))

            def site(at_angle, at_distance, _width=width, _height=height):
                """
                The footprint a household stands on at one place on the ring.

                The ring is squashed rather than drawn true, because the view is
                tilted and a circle of houses on level ground arrives as an ellipse.
                It is squashed gently, though: at the old two-thirds the houses at
                the east and west of the green were pressed close enough together
                that their roofs overlapped, and the overlap test threw them away.

                The footprint is anchored by its bottom centre, because that is
                where the building meets the ground: the sprite then grows upward out
                of its site instead of the site floating in the middle of the walls.

                @param at_angle: Bearing round the green, in radians
                @param at_distance: Distance from the green's centre, in pixels
                @param _width: Footprint width bound at definition time
                @param _height: Footprint height bound at definition time
                @returns :class:`pygame.Rect` standing on that ground
                """
                point_x = centre_x + math.cos(at_angle) * at_distance
                point_y = centre_y + math.sin(at_angle) * at_distance * RING_SQUASH
                return pygame.Rect(int(point_x - _width // 2),
                                   int(point_y - _height + 8), _width, _height)

            rect = site(angle, distance)
            for try_index in range(SITE_RETRIES):
                if fits(rect) and not _overlaps(rect, placed, gap):
                    break
                # A household that cannot stand where it was first set down moves
                # along the street rather than off it.  Shunting the footprint a
                # random pace this way and that was the first attempt and it fails
                # sideways: the thing that refused the site is usually the road
                # coming into the green, and a house has to travel a quarter of the
                # way round the ring to get out of its lane, which is a good deal
                # further than five random paces of eighteen pixels reliably carry
                # it.  Sliding along the ring keeps the house on the ground the ring
                # was chosen for, and moves it to the next frontage a neighbour has
                # not taken - which is exactly what a builder does when the corner
                # plot is wet.
                angle += (-1.0, 1.0)[try_index % 2] * step * (0.3 + 0.22 * try_index)
                if try_index > 1:
                    # Still refused after the frontages either side have been tried
                    # is a ground problem rather than a position one, and the depth
                    # of the ring is where the ground changes.
                    distance = standing * rng.uniform(0.90, 1.10)
                rect = site(angle, distance)
            if not (fits(rect) and not _overlaps(rect, placed, gap)):
                continue
            placed.append(rect)
            built.append({
                "kind": "house",
                "shape": shape,
                "roof": roofs[(ring_index * per_ring + slot) % len(roofs)],
                "wall": walls[(ring_index * per_ring + slot) % len(walls)],
                "rect": rect,
                "lit": rng.random() < 0.34,
                "seed": rng.randrange(1, 100000),
            })

    # The well goes on the green itself, dead centre.  A village without one is a
    # village whose people walked down to the river for water, which is a different
    # and much less interesting claim about how they lived - and a well in the middle
    # is also the landmark the hero navigates by on arriving.
    well_w, well_h = PROP_SIZES["well"]
    well = pygame.Rect(centre_x - well_w // 2, centre_y - well_h + 6,
                       well_w, well_h)
    if fits(well) and not _overlaps(well, placed, 8):
        placed.append(well)
        built.append({"kind": "prop", "prop": "well", "rect": well,
                      "seed": rng.randrange(1, 100000)})

    # The yard is the ground between the well and the nearest ring of houses, and it
    # is worked out from where the houses actually stand rather than from a fraction
    # of the village radius.  Props scattered by fraction land in the inner ring's
    # walls, get thrown out by the overlap test, and the village ends up with a well
    # and nothing else - no cart, no stocks, no fence mending.
    innermost = rings[0] if rings else radius * GREEN_FRACTION
    yard = max(radius * GREEN_FRACTION * 0.55 + 12.0, innermost - depth * 0.8)
    placed.extend(_place_props(rng, centre, radius, recipe, placed, fits, props,
                               built, yard))
    built.sort(key=lambda item: item["rect"].bottom)
    return built


def _place_props(rng, centre, radius, recipe, placed, fits, count, built,
                 yard: float = 0.0) -> list:
    """
    Scatter a village's props round the edge of its green.

    Props are placed after the houses on purpose.  Placed first they would be
    pushed aside by every house that arrived after them, and half of them would end
    up outside the village; placed last they simply fill the gaps the households
    left, which is both cheaper and closer to how a yard actually accumulates its
    clutter.

    They are spaced from each other by a body's width rather than by the eight
    pixels that would be enough to keep two carts from sharing a wheel.  A green is
    not a museum: the hero is set down on it, and a heap of yard clutter standing
    shoulder to shoulder makes a wall as sure as any fence - the arrival point lands
    inside it, unblocked as far as any single footprint is concerned, and the village
    is then a place the hero can see and walk to but not stand in.  A village with
    three fences and no lane between them has bought itself a pen.

    @param rng: :class:`random.Random` the village is being laid out from
    @param centre: ``(x, y)`` world position of the village green
    @param radius: Radius in pixels of the ground the village may use
    @param recipe: The village's style recipe
    @param placed: Footprints already standing, which props must not crowd
    @param fits: ``callable(rect) -> bool``, True when a footprint may stand there
    @param count: How many props to try for
    @param built: List of accepted items, appended to in place
    @param yard: Farthest distance from the green's centre a prop may stand, which
        is where the nearest ring of houses begins
    @returns The prop footprints that were accepted, for ``placed`` to keep
    """
    centre_x, centre_y = int(centre[0]), int(centre[1])
    # The well is already standing on the green by the time this runs, so it is
    # dropped from the ring: two wells in one village is not variety, it is a bug.
    kinds = [kind for kind in recipe["props"] if kind != "well"]
    if not kinds:
        kinds = ["fence"]
    accepted = []
    near = radius * GREEN_FRACTION * 0.42
    far = max(near + 14.0, float(yard) or radius * GREEN_FRACTION * 1.4)
    for index in range(max(0, int(count))):
        kind = kinds[index % len(kinds)]
        base_w, base_h = PROP_SIZES[kind]
        angle = rng.uniform(0.0, math.tau)
        # Kept off the very middle of the green and off the houses: the ring this
        # draws from is the strip between the two, which is exactly where a village
        # keeps the things it uses every day and does not need indoors.
        distance = rng.uniform(near, far)
        point_x = centre_x + math.cos(angle) * distance
        point_y = centre_y + math.sin(angle) * distance * 0.86
        rect = pygame.Rect(int(point_x - base_w // 2),
                           int(point_y - base_h + 5), base_w, base_h)
        for _try in range(SITE_RETRIES):
            if fits(rect) and not _overlaps(rect, placed, GATE_CLEARANCE):
                break
            rect.x += rng.randrange(-16, 17)
            rect.y += rng.randrange(-12, 13)
        if not (fits(rect) and not _overlaps(rect, placed, GATE_CLEARANCE)):
            continue
        placed.append(rect)
        built.append({"kind": "prop", "prop": kind, "rect": rect,
                      "seed": rng.randrange(1, 100000)})
        accepted.append(rect)
    return accepted
