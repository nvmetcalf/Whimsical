"""
WHIMSICAL FOREST - Sprite Generation Module

Fully procedural sprite rendering for the whole game: terrain (trees, roads,
rivers, bridges, boulders, grass), characters (hero + mythological creatures)
and UI furniture (menu buttons, option rows, notification bubbles, panels).

Every renderer returns an ``SRCALPHA`` :class:`pygame.Surface` so it can be
blitted straight onto the display with per-pixel transparency, and every colour
comes from ``config.COLORS`` so the whole game can be re-themed from one place.
Rendered surfaces are cached by argument signature because the game loop asks
for the same sprites hundreds of times per minute.

Optional art: the plan lists spritesheets under ``assets/images/``. When a sheet
exists it is loaded, frame-sliced and used; when it does not, the procedural
renderer below paints equivalent pixel art, so work is never blocked on missing
binary assets.

Renderers:
    terrain    - create_tree_sprite(), create_road_sprite(),
                 create_river_sprite(), create_bridge_sprite(),
                 create_boulder_sprite(), create_ground_tile()
    voyage     - create_boat_sprite()
    characters - create_player_sprite(), create_player_frames(),
                 create_creature_sprite(), create_creature_hint_sprite()
    ui         - create_menu_button(), create_option_button(),
                 create_notification_sprite(), create_ui_panel(),
                 create_dropdown_sprite(), create_slider_sprite(),
                 create_toggle_sprite(), create_hud_badge(),
                 create_gradient_background()
"""
import math
import os
import random

import pygame

import config
import logging_config

#: Cache of rendered surfaces keyed by ``renderer|arguments``.
_SURFACE_CACHE = {}
#: Cache of loaded spritesheets keyed by relative asset path.
_SHEET_CACHE = {}
#: Cache of fonts keyed by pixel height.
_FONT_CACHE = {}
#: Asset paths whose "missing, using procedural art" notice was already logged.
_WARNED_PATHS = set()

_logger = logging_config.get_logger("sprites")


def cache_key(renderer: str, *parts) -> str:
    """
    Build a stable cache key for a render request.

    @param renderer: Renderer name, e.g. ``"tree"``
    @param parts: Argument values that change the produced surface
    @returns String key usable in :data:`_SURFACE_CACHE`
    """
    return "%s|%s" % (renderer, "|".join(repr(part) for part in parts))


def _cached_render(key: str, paint):
    """
    Return the cached surface for *key*, painting a new one on a cache miss.

    @param key: Cache key produced by :func:`cache_key`
    @param paint: Zero-argument callable returning a freshly painted surface
    @returns Cached (or newly painted, then cached) surface
    """
    surface = _SURFACE_CACHE.get(key)
    if surface is None:
        surface = paint()
        _SURFACE_CACHE[key] = surface
    return surface


def _new_surface(size) -> pygame.Surface:
    """
    Create a per-pixel transparent surface with a sane minimum size.

    @param size: ``(width, height)`` in pixels
    @returns New ``SRCALPHA`` surface at least 1x1 pixels big
    """
    width = max(1, int(size[0]))
    height = max(1, int(size[1]))
    return pygame.Surface((width, height), pygame.SRCALPHA)


def _mix(color, other, ratio: float = 0.5):
    """
    Blend two colours while preserving the alpha channel.

    @param color: Base ``(r, g, b[, a])`` colour
    @param other: Colour blended towards
    @param ratio: 0.0 keeps *color* untouched, 1.0 keeps *other*
    @returns Blended RGBA tuple, components clamped to 0-255
    """
    ratio = min(1.0, max(0.0, float(ratio)))
    base = list(color) + [255]
    target = list(other) + [255]
    blended = []
    for index in range(4):
        value = base[index] + (target[index] - base[index]) * ratio
        blended.append(int(max(0, min(255, round(value)))))
    return tuple(blended)


def _shade(color, factor: float):
    """
    Lighten (factor above 1) or darken (factor below 1) a colour.

    @param color: ``(r, g, b[, a])`` colour to scale
    @param factor: Multiplicative brightness factor
    @returns Scaled RGBA tuple
    """
    base = list(color) + [255]
    scaled = []
    for index in range(3):
        value = base[index] * factor
        scaled.append(int(max(0, min(255, round(value)))))
    scaled.append(int(base[3]))
    return tuple(scaled)


def _with_alpha(color, alpha: int):
    """
    Return *color* carrying an explicit alpha component.

    @param color: ``(r, g, b[, a])`` colour
    @param alpha: Opacity value 0 (invisible) - 255 (opaque)
    @returns RGBA tuple
    """
    return (int(color[0]), int(color[1]), int(color[2]),
            int(max(0, min(255, alpha))))


def _rnd(seed: int) -> random.Random:
    """
    Build a deterministic RNG so procedural sprites are identical every run.

    @param seed: Integer seed
    @returns :class:`random.Random` instance
    """
    return random.Random(int(seed) & 0xFFFFFFFF)


def load_spritesheet(relative_path: str):
    """
    Load and cache a spritesheet from the project ``assets/images`` folder.

    Missing art is never fatal: the procedural renderers provide equivalent
    pixel art, so the situation is logged once per path and ``None`` returned.

    @param relative_path: Project relative path such as
        ``assets/images/hero_spritesheet.png``
    @returns Loaded SRCALPHA surface, or None when the sheet is unavailable
    """
    if not relative_path:
        return None
    if relative_path in _SHEET_CACHE:
        return _SHEET_CACHE[relative_path]

    absolute_path = config.asset_path(relative_path)
    surface = None
    if os.path.isfile(absolute_path):
        try:
            if not pygame.get_init():
                pygame.display.init()
            surface = pygame.image.load(absolute_path).convert_alpha()
        except (pygame.error, OSError) as exc:
            _logger.warning("Could not load spritesheet %s: %s", absolute_path, exc)
            surface = None
    elif relative_path not in _WARNED_PATHS:
        _WARNED_PATHS.add(relative_path)
        _logger.info("Spritesheet %s absent - falling back to procedural art",
                     relative_path)

    _SHEET_CACHE[relative_path] = surface
    return surface


def slice_spritesheet(sheet, index: int, frame_size, columns: int = None):
    """
    Extract one frame from a grid-layout spritesheet.

    @param sheet: Loaded spritesheet surface (or None)
    @param index: Zero based frame index counted row major
    @param frame_size: ``(frame_width, frame_height)`` of a single cell
    @param columns: Column count; defaults to sheet width / frame width
    @returns New SRCALPHA surface with the frame, or None when out of range
    """
    if sheet is None:
        return None
    frame_width = max(1, int(frame_size[0]))
    frame_height = max(1, int(frame_size[1]))
    columns = int(columns) or max(1, sheet.get_width() // frame_width)
    if index < 0:
        return None
    column = index % columns
    row = index // columns
    source = pygame.Rect(column * frame_width, row * frame_height,
                         frame_width, frame_height)
    if source.right > sheet.get_width() or source.bottom > sheet.get_height():
        return None
    frame = _new_surface((frame_width, frame_height))
    frame.blit(sheet, (0, 0), source)
    return frame


def get_font(size: int = 24):
    """
    Return a cached scalable font, or ``None`` when fonts cannot initialise.

    @param size: Requested font height in pixels
    @returns :class:`pygame.font.Font` instance or None
    """
    size = max(6, int(size))
    font = _FONT_CACHE.get(size)
    if font is not None:
        return font
    try:
        if not pygame.font.get_init():
            pygame.font.init()
        font = pygame.font.Font(None, size)
    except pygame.error:
        font = None
    if font is not None:
        _FONT_CACHE[size] = font
    return font


def render_text(text: str, size: int = 24, color=(255, 255, 255),
                shadow_color=None, shadow_offset: int = 2):
    """
    Render antialiased text onto a transparent surface with a drop shadow.

    @param text: String to draw
    @param size: Font height in pixels
    @param color: Foreground colour
    @param shadow_color: Shadow colour; defaults to translucent black
    @param shadow_offset: Shadow offset in pixels, 0 disables the shadow
    @returns SRCALPHA surface (1x1 transparent when fonts are unavailable)
    """
    font = get_font(size)
    text = "" if text is None else str(text)
    if font is None:
        return _new_surface((1, 1))
    foreground = font.render(text, True, color)
    if shadow_offset <= 0:
        return foreground
    shadow = shadow_color or (0, 0, 0, 150)
    surface = _new_surface((foreground.get_width() + shadow_offset * 2 + 2,
                            foreground.get_height() + shadow_offset * 2 + 2))
    surface.blit(font.render(text, True, shadow),
                 (1 + shadow_offset, 1 + shadow_offset))
    surface.blit(foreground, (1, 1))
    return surface


def _blit_centered(target, source, area=None) -> None:
    """
    Blit *source* centred inside *area*, defaulting to the whole target.

    @param target: Surface receiving the draw
    @param source: Surface to place (ignored when None)
    @param area: Indexable ``(x, y, w, h)`` area to centre within
    """
    if source is None:
        return
    if area is None:
        area = (0, 0, target.get_width(), target.get_height())
    rect = pygame.Rect(int(area[0]), int(area[1]), int(area[2]), int(area[3]))
    target.blit(source, source.get_rect(center=rect.center))


def _rounded_surface(size, radius: int, fill, border=None,
                     border_width: int = 2, highlight=None):
    """
    Paint a rounded panel with an optional bevel highlight and border.

    @param size: ``(width, height)`` of the panel
    @param radius: Corner radius in pixels
    @param fill: Interior colour, which may carry alpha
    @param border: Outline colour, None for no outline
    @param border_width: Outline thickness in pixels
    @param highlight: Optional top bevel colour
    @returns New SRCALPHA surface
    """
    width, height = max(4, int(size[0])), max(4, int(size[1]))
    radius = max(1, min(int(radius), width // 2, height // 2))
    surface = _new_surface((width, height))
    rect = pygame.Rect(0, 0, width, height)
    pygame.draw.rect(surface, fill, rect, border_radius=radius)
    if highlight is not None:
        top = pygame.Rect(border_width, border_width,
                          max(2, width - border_width * 2),
                          max(2, height // 3))
        overlay = _new_surface((top.width, top.height))
        pygame.draw.rect(overlay, _with_alpha(highlight, 60),
                         (0, 0, top.width, top.height), border_radius=radius)
        surface.blit(overlay, (border_width, border_width))
    if border is not None and border_width > 0:
        pygame.draw.rect(surface, border, rect.inflate(-2, -2),
                         max(1, int(border_width)), border_radius=radius)
    return surface


def _soft_shadow(surface, rect, alpha: int = 90) -> None:
    """
    Stamp a soft elliptical ground shadow under an object.

    @param surface: Target surface painted in local sprite coordinates
    @param rect: ``(x, y, w, h)`` footprint the object stands on
    @param alpha: Peak shadow opacity
    """
    footprint = pygame.Rect(int(rect[0]), int(rect[1]) + 3,
                            int(rect[2]), max(4, int(rect[3])))
    for step in (3, 2, 1):
        pygame.draw.ellipse(surface,
                            _with_alpha(config.COLORS['shadow'], alpha // (step + 1)),
                            footprint.inflate(step * 3, step * 2))
    pygame.draw.ellipse(surface, _with_alpha(config.COLORS['shadow'], alpha),
                        footprint)


def _sheet_backed(relative_path: str, index: int, sheet_frame_size, target_size,
                  columns: int = None):
    """
    Return a scaled spritesheet frame when the sheet exists on disk.

    @param relative_path: Sheet asset path, e.g. ``config.TERRAIN_SPRITESHEET``
    @param index: Frame index to slice out of the sheet
    @param sheet_frame_size: ``(w, h)`` of one cell inside the sheet
    @param target_size: ``(w, h)`` the frame is scaled to for in-game use
    @param columns: Column count inside the sheet, None to auto-detect
    @returns Sized surface holding the sheet art, or None when unavailable
    """
    frame = slice_spritesheet(load_spritesheet(relative_path), index,
                              sheet_frame_size, columns)
    if frame is None:
        return None
    surface = _new_surface(target_size)
    surface.blit(pygame.transform.scale(frame, (int(target_size[0]),
                                                int(target_size[1]))), (0, 0))
    return surface


def create_ground_tile(size=(64, 64), seed: int = 7) -> pygame.Surface:
    """
    Generate one grassy ground tile used to paint the forest floor.

    @param size: ``(width, height)`` of the tile
    @param seed: Deterministic variation seed for speckle placement
    @returns SRCALPHA surface carrying the grass texture
    """
    width, height = int(size[0]), int(size[1])

    def paint():
        surface = _new_surface((width, height))
        base = config.COLORS['grass_green']
        surface.fill(_with_alpha(base, 255))
        for y in range(height):
            ratio = y / max(1, height - 1)
            band = _mix(base, config.COLORS['forest_green'], 0.10 + 0.12 * ratio)
            pygame.draw.line(surface, _with_alpha(band, 80), (0, y), (width, y))
        rng = _rnd(seed)
        dark = _shade(base, 0.82)
        light = _mix(base, config.COLORS['snow_white'], 0.25)
        for _ in range(width * height // 26):
            x = rng.randrange(0, width)
            y = rng.randrange(0, height)
            pygame.draw.line(surface, dark if rng.random() < 0.5 else light,
                             (x, y),
                             (x + rng.choice((-1, 0, 1)), y - rng.randint(2, 5)), 1)
        flowers = [config.COLORS['sun_yellow'], config.COLORS['pink'],
                   config.COLORS['white'], config.COLORS['purple']]
        for _ in range(max(1, width * height // 900)):
            x = rng.randrange(2, max(3, width - 2))
            y = rng.randrange(2, max(3, height - 2))
            pygame.draw.circle(surface, flowers[rng.randrange(len(flowers))], (x, y), 2)
            pygame.draw.circle(surface, config.COLORS['earth_brown'], (x, y), 1)
        for _ in range(max(1, width * height // 1400)):
            x = rng.randrange(1, max(2, width - 1))
            y = rng.randrange(1, max(2, height - 1))
            pygame.draw.circle(surface, config.COLORS['stone_gray'], (x, y),
                               rng.randint(1, 2))
        return surface

    return _cached_render(cache_key('ground', size, seed), paint)


def _paint_canopy(surface, width, height, canopy_top, variant, rng):
    """
    Paint the leafy crown of a tree above ``canopy_top``.

    Variant 0 is a plain broadleaf, 1 a three tier conifer and 2 a blossom tree
    with pink leaves; each layer is drawn back to front for volume.

    @param surface: Tree sprite being painted
    @param width: Sprite width in pixels
    @param height: Sprite height in pixels
    @param canopy_top: Y coordinate where trunk and canopy meet
    @param variant: Species index 0-2
    @param rng: Deterministic RNG used for scatter details
    """
    canopy = config.COLORS['forest_green']
    canopy_dark = config.COLORS['canopy_dark']
    canopy_light = config.COLORS['canopy_light']

    if variant == 1:
        for layer in range(3):
            spread = int(width * (0.95 - layer * 0.20))
            layer_bottom = canopy_top + int(height * 0.28) - layer * int(height * 0.15)
            layer_top = max(2, layer_bottom - int(height * 0.26))
            half = max(4, spread // 2)
            pygame.draw.polygon(surface, canopy_dark, [
                (width // 2, layer_top),
                (width // 2 + half, layer_bottom),
                (width // 2 - half, layer_bottom)])
            pygame.draw.polygon(surface, canopy, [
                (width // 2, layer_top + 3),
                (width // 2 + half - 4, layer_bottom - 2),
                (width // 2 - half + 4, layer_bottom - 2)])
        pygame.draw.circle(surface, canopy_light,
                           (width // 2, max(2, canopy_top - height // 14)),
                           max(2, width // 14))
        return

    blossom = variant == 2
    blobs = [(0.50, 0.30, 0.34), (0.30, 0.40, 0.24), (0.70, 0.40, 0.24),
             (0.38, 0.20, 0.20), (0.62, 0.20, 0.20), (0.50, 0.50, 0.22)]
    for offset_x, offset_y, radius_ratio in blobs:
        centre = (int(width * offset_x),
                  int(canopy_top - height * (0.26 - offset_y * 0.40)))
        pygame.draw.circle(surface, canopy_dark, centre,
                           max(4, int(width * radius_ratio)))
    for offset_x, offset_y, radius_ratio in blobs:
        centre = (int(width * offset_x),
                  int(canopy_top - height * (0.26 - offset_y * 0.40)))
        pygame.draw.circle(surface, canopy, centre,
                           max(3, int(width * radius_ratio) - 3))
    highlight = (_mix(canopy_light, config.COLORS['pink'], 0.55) if blossom
                 else canopy_light)
    for offset_x, offset_y, radius_ratio in blobs[:3]:
        centre = (int(width * offset_x) - width // 40,
                  int(canopy_top - height * (0.30 - offset_y * 0.40)))
        pygame.draw.circle(surface, highlight, centre,
                           max(2, int(width * radius_ratio) - 8))
    treat = config.COLORS['pink'] if blossom else config.COLORS['sun_yellow']
    for _ in range(max(4, width // 9)):
        x = rng.randrange(max(2, width // 6), max(3, width - width // 6))
        y = rng.randrange(2, max(3, int(max(4, canopy_top) * 0.85)))
        pygame.draw.circle(surface, treat, (x, y), 2)


def create_tree_sprite(size=config.TREE_SIZE, variant: int = 0,
                       seed: int = 0) -> pygame.Surface:
    """
    Generate a tree sprite with a tapered trunk and layered foliage.

    Colours come from the palette: ``earth_brown`` and ``bark_dark`` for the
    trunk, ``forest_green``, ``canopy_dark`` and ``canopy_light`` for leaves.
    Variant 0 is a broadleaf, 1 a conifer, 2 a blossom tree.

    @param size: ``(width, height)`` of the finished sprite
    @param variant: Species index (0-2), wrapped when out of range
    @param seed: Deterministic variation seed for bark and foliage detail
    @returns Surface containing the rendered tree
    """
    width, height = max(12, int(size[0])), max(12, int(size[1]))
    variant = int(variant) % 3

    def paint():
        surface = _new_surface((width, height))
        sheet_art = _sheet_backed(config.TERRAIN_SPRITESHEET, variant,
                                  (32, 32), (width, height))
        if sheet_art is not None:
            surface.blit(sheet_art, (0, 0))
            return surface

        rng = _rnd(seed * 7919 + variant * 31 + 11)
        trunk_colour = config.COLORS['earth_brown']
        trunk_width = max(6, width // 8)
        trunk_height = max(10, int(height * (0.30 if variant == 1 else 0.40)))
        trunk_left = width // 2 - trunk_width // 2
        trunk_top = height - trunk_height - max(2, height // 24)

        _soft_shadow(surface, (trunk_left - trunk_width // 2, height - 9,
                               trunk_width * 2, 7), alpha=80)

        top_inset = max(1, trunk_width // 6)
        pygame.draw.polygon(surface, trunk_colour, [
            (trunk_left + top_inset, trunk_top),
            (trunk_left + trunk_width - top_inset, trunk_top),
            (trunk_left + trunk_width + 2, height - 3),
            (trunk_left - 2, height - 3)])
        pygame.draw.polygon(surface, _shade(trunk_colour, 0.70), [
            (trunk_left + trunk_width - top_inset - 2, trunk_top),
            (trunk_left + trunk_width - top_inset, trunk_top),
            (trunk_left + trunk_width + 2, height - 3),
            (trunk_left + trunk_width - 3, height - 3)])
        for _ in range(max(3, trunk_height // 7)):
            bark_y = trunk_top + rng.randrange(0, max(1, trunk_height - 4))
            bark_x = trunk_left + 1 + rng.randrange(0, max(1, trunk_width - 2))
            pygame.draw.line(surface, config.COLORS['bark_dark'], (bark_x, bark_y),
                             (bark_x + rng.choice((-1, 0, 1)),
                              bark_y + rng.randint(3, 6)), 1)
        pygame.draw.ellipse(surface, _shade(trunk_colour, 0.8),
                            (trunk_left - 3, height - 8, trunk_width + 6, 8))

        _paint_canopy(surface, width, height, trunk_top + 2, variant, rng)
        return surface

    return _cached_render(cache_key('tree', size, variant, seed), paint)


def create_road_sprite(width: int = config.ROAD_TILE_SIZE[0],
                       height: int = config.ROAD_TILE_SIZE[1],
                       orientation: str = "horizontal",
                       seed: int = 3) -> pygame.Surface:
    """
    Generate a compacted-dirt road segment with bordered edges.

    @param width: Segment length in pixels (along the travel axis)
    @param height: Segment thickness in pixels
    @param orientation: ``"horizontal"`` or ``"vertical"``
    @param seed: Deterministic seed for gravel placement
    @returns Surface containing the rendered road segment
    """
    horizontal = str(orientation).lower() != "vertical"
    length = max(8, int(width if horizontal else height))
    thickness = max(8, int(height if horizontal else width))

    def paint():
        surface = _new_surface((length, thickness))
        rng = _rnd(seed * 104729 + 17)
        base = config.COLORS['road_dirt']
        dark = config.COLORS['road_dirt_dark']
        edge = config.COLORS['road_edge']
        marking = config.COLORS['road_marking']

        pygame.draw.rect(surface, _with_alpha(base, 255), (0, 0, length, thickness))
        # Softer, worn edges so the road blends into the grass.
        for step in range(3):
            colour = _with_alpha(edge, 90 - step * 25)
            pygame.draw.line(surface, colour, (0, step), (length, step))
            pygame.draw.line(surface, colour, (0, thickness - 1 - step),
                             (length, thickness - 1 - step))
        # Wheel ruts running along the road.
        rut_one = max(2, thickness // 4)
        rut_two = max(rut_one + 2, thickness * 3 // 4)
        pygame.draw.line(surface, _with_alpha(dark, 130), (0, rut_one),
                         (length, rut_one), 2)
        pygame.draw.line(surface, _with_alpha(dark, 130), (0, rut_two),
                         (length, rut_two), 2)
        # Dashed centre markers.
        dash = max(6, length // 8)
        gap = max(4, length // 14)
        x = 2
        centre = thickness // 2
        while x < length - 2:
            pygame.draw.rect(surface, _with_alpha(marking, 190),
                             (x, centre - 1, min(dash, length - x - 2), 2))
            x += dash + gap
        # Gravel and pebbles.
        for _ in range(length * thickness // 60):
            x = rng.randrange(1, length - 1)
            y = rng.randrange(2, thickness - 2)
            surface.set_at((x, y), dark if rng.random() < 0.6 else marking)
        for _ in range(length * thickness // 900):
            x = rng.randrange(2, max(3, length - 2))
            y = rng.randrange(3, max(4, thickness - 3))
            pygame.draw.circle(surface, config.COLORS['stone_gray'], (x, y),
                               rng.randint(1, 2))
        return surface

    key = cache_key('road', length, thickness, horizontal, seed)
    surface = _cached_render(key, paint)
    if horizontal:
        return surface
    return pygame.transform.rotate(surface, 90)


def create_river_sprite(width: int = config.RIVER_TILE_SIZE[0],
                        height: int = config.RIVER_TILE_SIZE[1],
                        frame: int = 0,
                        top_bank: bool = False,
                        bottom_bank: bool = False) -> pygame.Surface:
    """
    Generate an animated water tile for rivers and ponds.

    Painted with the ``water_blue``/``sky_blue`` family: a depth gradient,
    travelling sine crests, drifting foam flecks and sparkle highlights.
    ``frame`` advances the animation so a strip of tiles reads as flowing water.

    @param width: Tile width in pixels
    @param height: Tile height in pixels
    @param frame: Animation frame index (wraps every eight frames)
    @param top_bank: Draw a grassy bank along the top edge
    @param bottom_bank: Draw a grassy bank along the bottom edge
    @returns Surface containing the rendered water tile
    """
    width, height = max(4, int(width)), max(4, int(height))
    frame = int(frame) % 8
    top_bank = bool(top_bank)
    bottom_bank = bool(bottom_bank)

    def paint():
        surface = _new_surface((width, height))
        deep = config.COLORS['water_deep']
        mid = config.COLORS['water_mid']
        shallow = config.COLORS['water_blue']
        foam = config.COLORS['water_foam']

        surface.fill(_with_alpha(mid, 255))
        for y in range(height):
            ratio = abs((y + 0.5) / height - 0.5) * 2.0
            colour = _mix(shallow, deep, 0.35 + 0.45 * ratio)
            pygame.draw.line(surface, _with_alpha(colour, 255), (0, y), (width, y))

        rng = _rnd(733 * (frame + 1) + width * 31 + height * 17)
        crest_rows = max(2, height // 12)
        for row in range(crest_rows):
            base_y = int((row + 0.5) * height / crest_rows)
            phase = frame * (math.pi / 4.0) + row * 0.7
            previous = None
            for x in range(0, width + 1, 2):
                offset = math.sin(x * 0.25 + phase) * max(1.0, height * 0.05)
                point = (x, int(base_y + offset))
                if previous is not None:
                    pygame.draw.line(surface, _with_alpha(foam, 120),
                                     previous, point, 1)
                previous = point
        for _ in range(max(3, width * height // 160)):
            x = rng.randrange(0, width)
            y = rng.randrange(1, max(2, height - 1))
            length = rng.randint(2, max(3, width // 6))
            pygame.draw.line(surface, _with_alpha(foam, rng.choice((70, 110, 150))),
                             (x, y), ((x + length) % width, y), 1)
        for _ in range(max(2, width * height // 500)):
            x = rng.randrange(0, width)
            y = rng.randrange(0, height)
            pygame.draw.line(surface, _with_alpha(config.COLORS['snow_white'], 160),
                             (x, y), (x + 2, y), 1)

        bank = config.COLORS['grass_green']
        reed = config.COLORS['canopy_dark']
        band = max(3, height // 6)
        if top_bank:
            pygame.draw.rect(surface, _with_alpha(bank, 255), (0, 0, width, band))
            pygame.draw.line(surface, _with_alpha(config.COLORS['sand_yellow'], 220),
                             (0, band - 1), (width, band - 1), 2)
            for x in range(0, width, 6):
                pygame.draw.line(surface, reed, (x, band), (x + 2, band - 4), 1)
        if bottom_bank:
            pygame.draw.rect(surface, _with_alpha(bank, 255),
                             (0, height - band, width, band))
            pygame.draw.line(surface, _with_alpha(config.COLORS['sand_yellow'], 220),
                             (0, height - band), (width, height - band), 2)
            for x in range(0, width, 6):
                pygame.draw.line(surface, reed, (x, height - band),
                                 (x + 2, height - band + 4), 1)
        return surface

    return _cached_render(cache_key('river', width, height, frame, top_bank,
                                    bottom_bank), paint)


def create_bridge_sprite(size=config.BRIDGE_SIZE, orientation: str = "horizontal",
                         seed: int = 5) -> pygame.Surface:
    """
    Generate a wooden footbridge that spans a river.

    ``wood_brown`` planks are laid perpendicular to the walking direction with
    ``earth_brown`` rails, corner posts and support piles; narrow transparent
    seams between planks keep the water below visible.

    @param size: ``(width, height)`` of the bridge sprite
    @param orientation: ``"horizontal"`` (walk west-east) or ``"vertical"``
    @param seed: Deterministic seed for plank tonal variation and grain
    @returns Surface containing the rendered bridge
    """
    width, height = max(16, int(size[0])), max(16, int(size[1]))
    horizontal = str(orientation).lower() != "vertical"

    def paint():
        deck_colour = config.COLORS['wood_brown']
        dark = config.COLORS['earth_brown']
        light = _mix(deck_colour, config.COLORS['snow_white'], 0.28)
        surface = _new_surface((width, height))
        rng = _rnd(seed * 7723 + 5)

        rail = max(3, height // 8)
        deck_top, deck_bottom = rail, height - rail

        pile = max(3, width // 16)
        pygame.draw.rect(surface, dark, (2, rail // 2, pile, height - rail))
        pygame.draw.rect(surface, dark, (width - 2 - pile, rail // 2, pile,
                                         height - rail))

        board = max(4, min(10, width // 10))
        x = 0
        while x < width:
            rect = pygame.Rect(x, deck_top, max(2, board - 1),
                               max(2, deck_bottom - deck_top))
            tone = _shade(deck_colour, 0.94 + 0.12 * rng.random())
            pygame.draw.rect(surface, _with_alpha(tone, 255), rect)
            pygame.draw.line(surface, _with_alpha(dark, 200),
                             (rect.right - 1, deck_top), (rect.right - 1, deck_bottom))
            pygame.draw.line(surface, _with_alpha(light, 150),
                             (rect.left + 1, deck_top + 1),
                             (rect.left + 1, deck_bottom - 1))
            for _ in range(2):
                grain_low = max(deck_top + 3, deck_bottom - 2)
                grain_y = rng.randrange(deck_top + 2, grain_low)
                pygame.draw.line(surface, _with_alpha(dark, 110),
                                 (rect.left + 1, grain_y), (rect.right - 2, grain_y), 1)
            x += board

        pygame.draw.rect(surface, _with_alpha(dark, 255), (0, 0, width, rail))
        pygame.draw.rect(surface, _with_alpha(dark, 255),
                         (0, deck_bottom, width, height - deck_bottom))
        pygame.draw.rect(surface, _with_alpha(light, 110), (0, 0, width, 2))
        pygame.draw.rect(surface, _with_alpha(light, 110),
                         (0, deck_bottom, width, 2))
        for post_x in range(0, width, max(10, width // 6)):
            pygame.draw.rect(surface, dark, (post_x, 0, 3, rail))
            pygame.draw.rect(surface, dark, (post_x, deck_bottom, 3,
                                             max(2, height - deck_bottom)))
        pygame.draw.line(surface, light, (0, rail - 1), (width, rail - 1), 1)
        pygame.draw.line(surface, light, (0, deck_bottom), (width, deck_bottom), 1)
        return surface

    key = cache_key('bridge', width, height, horizontal, seed)
    surface = _cached_render(key, paint)
    if horizontal:
        return surface
    return pygame.transform.rotate(surface, 90)


def create_boulder_sprite(size=config.BOULDER_SIZE, variant: int = 0,
                          seed: int = 2) -> pygame.Surface:
    """
    Generate a rocky boulder with facets, cracks, moss and a ground shadow.

    @param size: ``(width, height)`` of the sprite
    @param variant: Shape index: 0 round, 1 angular slab, 2 split rock
    @param seed: Deterministic seed for crack and moss placement
    @returns Surface containing the rendered boulder
    """
    width, height = max(10, int(size[0])), max(10, int(size[1]))
    variant = int(variant) % 3

    def paint():
        surface = _new_surface((width, height))
        rng = _rnd(seed * 6151 + variant * 101 + 7)
        rock = config.COLORS['stone_gray']
        dark = config.COLORS['rock_dark']
        light = config.COLORS['rock_light']
        moss = config.COLORS['moss_green']

        body = pygame.Rect(2, max(2, height // 8), width - 4,
                           max(4, height - max(3, height // 8) - 3))
        _soft_shadow(surface, (4, height - 9, width - 8, 7), alpha=95)

        if variant == 1:
            points = [(body.left + body.width // 5, body.top),
                      (body.right, body.top + body.height // 3),
                      (body.right - body.width // 6, body.bottom),
                      (body.left + 2, body.bottom - body.height // 5),
                      (body.left, body.top + body.height // 2)]
            pygame.draw.polygon(surface, rock, points)
            pygame.draw.polygon(surface, dark, [points[2], points[3], body.center])
            pygame.draw.polygon(surface, light, [points[0], points[1], body.center])
            pygame.draw.polygon(surface, dark, points, 2)
        elif variant == 2:
            pygame.draw.ellipse(surface, rock, body)
            pygame.draw.ellipse(surface, light,
                                (body.left + 3, body.top + 3,
                                 max(2, body.width // 2 - 4),
                                 max(2, body.height - 6)))
            pygame.draw.rect(surface, dark,
                             (body.centerx - 1, body.top + 2, 3, body.height - 4))
            pygame.draw.arc(surface, dark, body, 3.4, 6.0, 2)
        else:
            pygame.draw.ellipse(surface, rock, body)
            pygame.draw.ellipse(surface, light,
                                (body.left + body.width // 5, body.top + 2,
                                 max(2, body.width // 3), max(2, body.height // 3)))
            pygame.draw.ellipse(surface, _mix(rock, dark, 0.6),
                                (body.left + body.width // 3,
                                 body.top + body.height // 2,
                                 max(2, body.width // 2), max(2, body.height // 3)))
            pygame.draw.arc(surface, dark, body, 3.3, 6.1, 2)

        for _ in range(max(3, width // 6)):
            x = rng.randrange(body.left + 2, max(body.left + 3, body.right - 3))
            y = rng.randrange(body.top + 2, max(body.top + 3, body.bottom - 3))
            pygame.draw.line(surface, dark, (x, y),
                             (x + rng.randint(-4, 4), y + rng.randint(2, 5)), 1)
        for _ in range(max(2, width // 10)):
            x = rng.randrange(body.left + 3, max(body.left + 4, body.right - 4))
            y = rng.randrange(max(body.top, body.bottom - body.height // 3),
                              max(body.bottom - 2, body.bottom - 1))
            pygame.draw.circle(surface, moss, (x, y), rng.randint(2, 4))
        return surface

    return _cached_render(cache_key('boulder', size, variant, seed), paint)


def create_boat_sprite(size=config.BOAT_SIZE, frame: int = 0,
                       seed: int = 13) -> pygame.Surface:
    """
    Generate the sloop that carries the hero between islands.

    The boat is drawn riding to the right with its mainsail bellying aft and a
    jib running to the bow, sitting in a little collar of foam so that it reads
    as floating rather than as a sticker dropped on the sea.  *frame* bobs the
    hull over the swell - the foam stays at the waterline while the boat lifts
    and settles on it, which is what sells the movement at four pixels a wave.

    Every stroke is measured against the sprite's own box, so nothing flies off
    the edge of the surface the way a long neck or a spread wing once did.

    @param size: ``(width, height)`` of the sprite
    @param frame: Bob index; the hull rides two frames up and down on a four
        frame cycle while the sail breathes on a two frame one
    @param seed: Deterministic seed for the plank and stitch jitter
    @returns Surface containing the rendered boat
    """
    width = max(24, int(size[0]))
    height = max(24, int(size[1]))
    frame = int(frame)

    def paint():
        surface = _new_surface((width, height))
        rng = _rnd(seed * 7919 + frame * 37 + 11)
        hull = config.COLORS['wood_brown']
        hull_dark = config.COLORS['bark_dark']
        hull_light = config.COLORS['bark_light']
        canvas = config.COLORS['plaster']
        canvas_shadow = config.COLORS['plaster_dark']
        foam = config.COLORS['ocean_foam']
        pennant = config.COLORS['gold']

        # The bottom band belongs to the sea: the foam lives there and the hull
        # never dips below it, however far the swell drops the boat.
        water_top = height - max(4, height // 7)
        limit = height - 2
        bob = (0, 1, 2, 1)[frame % 4]
        deck = max(2, water_top - max(6, height // 4)) + bob
        mast_x = width * 9 // 20
        mast_top = max(2, height // 12) + bob
        billow = max(3, width // 16) + (2 if frame % 2 else 0)

        # --- foam collar: drawn first so the hull sits down into it -----------
        for index in range(4):
            spread = width // 3 + index * width // 14
            crest = water_top - 2 + index
            pygame.draw.ellipse(
                surface, foam,
                (width // 2 - spread // 2 + rng.randint(-2, 2), crest, spread,
                 max(2, min(height // 12, limit - crest))))
        swell = water_top + height // 14
        pygame.draw.ellipse(surface, _mix(foam, config.COLORS['ocean_shallow'],
                                          0.45),
                            (width // 2 - width * 2 // 5, swell,
                             width * 4 // 5,
                             max(2, min(height // 10, limit - swell))))

        # --- hull ------------------------------------------------------------
        bow = width - max(3, width // 12)
        stern = max(2, width // 12)
        keel = min(height - 1, water_top + max(2, height // 16))
        shell = [(stern, deck), (bow, deck - max(1, height // 26)),
                 (bow - width // 9, keel), (stern + width // 11, keel)]
        pygame.draw.polygon(surface, hull, shell)
        pygame.draw.polygon(surface, hull_dark, shell, max(1, width // 48))
        # A lighter gunwale along the top edge, and two plank seams below it,
        # so the boat reads as planks rather than as a brown wedge.
        pygame.draw.line(surface, hull_light, (stern + 1, deck + 1),
                         (bow - 1, deck), max(1, height // 40))
        for seam in range(1, 3):
            step = (keel - deck) * seam // 3
            pygame.draw.line(surface, _mix(hull, hull_dark, 0.45),
                             (stern + step // 3 + 1, deck + step),
                             (bow - step // 3 - 1, deck + step - 1), 1)

        # --- mast, boom and rigging -----------------------------------------
        pygame.draw.line(surface, hull_dark, (mast_x, mast_top),
                         (mast_x, deck), max(2, width // 48))
        pygame.draw.line(surface, hull_dark, (mast_x, deck - 1),
                         (mast_x - width // 4, deck + 1),
                         max(1, width // 60))
        # Mainsail: bellying aft off the mast, its foot on the boom.
        main_leech = [(mast_x - 1, mast_top + height // 20),
                      (mast_x - width // 5 - billow, deck - height // 12),
                      (mast_x - width // 4 - billow, deck + 1),
                      (mast_x - 2, deck + 1)]
        pygame.draw.polygon(surface, canvas, main_leech)
        pygame.draw.polygon(surface, canvas_shadow, main_leech, 1)
        for stitch in range(1, 4):
            drop = (deck - mast_top - height // 20) * stitch // 4
            pygame.draw.line(
                surface, canvas_shadow,
                (mast_x - 2, mast_top + height // 20 + drop),
                (mast_x - width // 6 - billow * stitch // 3,
                 mast_top + height // 20 + drop), 1)
        # Jib: from the masthead down to the bow, the triangle that pulls.
        jib = [(mast_x + 1, mast_top + height // 14),
               (bow - width // 14, deck - 1),
               (mast_x + 2, deck - 1)]
        pygame.draw.polygon(surface, _mix(canvas, canvas_shadow, 0.25), jib)
        pygame.draw.polygon(surface, canvas_shadow, jib, 1)
        # Pennant at the masthead, snapping aft.
        pygame.draw.polygon(
            surface, pennant,
            [(mast_x - 1, mast_top),
             (mast_x - width // 12 - billow // 2, mast_top + height // 34),
             (mast_x - 1, mast_top + height // 17)])
        return surface

    return _cached_render(cache_key('boat', size, frame, seed), paint)


def pier_deck_rect(rect, margin: int = 2) -> pygame.Rect:
    """
    The planks a hero may be carried along by a placed pier sprite.

    A jetty is the one piece of scenery the hero walks *over* rather than round,
    so its walkable band is the whole deck rather than the footprint trick the
    houses and the trees use.  The margin exists because the outermost row of
    pixels is the rail, and a body standing with its box on the rail is a body
    half over the water.

    @param rect: ``(x, y, w, h)`` box the pier sprite is drawn into
    @param margin: Pixels to draw off the rail side of the deck
    @returns :class:`pygame.Rect` of the deck in the same coordinates
    """
    box = pygame.Rect(int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3]))
    if box.width > box.height:
        box = box.inflate(0, -2 * max(0, int(margin)))
    else:
        box = box.inflate(-2 * max(0, int(margin)), 0)
    return box


def create_pier_sprite(size=config.PIER_SIZE, seed: int = 21,
                       head: bool = True) -> pygame.Surface:
    """
    Generate the jetty the hero walks out along to reach the moored boat.

    The pier is painted running east - shore at the left, mooring head at the
    right - and the world builder turns it through a right angle when the jetty
    has to run north or south, which is why the deck band is about as wide as
    the hero's body: a body walked out over the sea has to be carried by the
    plank from edge to edge, or the walk code reads the water under its shoulder
    and refuses to move it.

    Planks are laid across the walking direction, the approach carries a rail on
    both sides, and the far end widens into a head with two mooring bollards -
    the T-shape a real jetty ends in so a boat can lie up on either quarter.
    Below the deck the piles reach down into the sea with a ring of foam at their
    feet, and that foam is what tells the player the deck is over water rather
    than over wet sand.

    @param size: ``(width, height)`` of the sprite as it will be placed
    @param seed: Deterministic seed for plank tone, grain and foam speckles
    @param head: When False the mooring head is left off (a plain causeway)
    @returns Surface containing the rendered jetty
    """
    width = max(24, int(size[0]))
    height = max(24, int(size[1]))

    def paint():
        surface = _new_surface((width, height))
        rng = _rnd(seed * 6271 + 17)
        plank = config.COLORS['wood_brown']
        dark = config.COLORS['bark_dark']
        light = _mix(config.COLORS['bark_light'], config.COLORS['snow_white'],
                     0.18)
        foam = config.COLORS['ocean_foam']
        rope = config.COLORS['wattle_dark']

        rail = max(3, height // 12)
        deck_top, deck_bottom = rail, height - rail
        head_width = width * 3 // 10 if head else 0
        head_top = max(1, height // 12)
        head_bottom = height - head_top

        # --- piles and their foam: laid down first, the deck caps them -------
        span = max(1, width - head_width)
        step = max(14, span // 5)
        post = max(3, width // 40)
        for index in range(0, span + step, step):
            x = min(span - post, index)
            pygame.draw.rect(surface, dark, (x, deck_bottom - 2, post,
                                             height - deck_bottom + 1))
            splash = max(4, post * 3)
            pygame.draw.ellipse(
                surface, _with_alpha(foam, 210),
                (x + post // 2 - splash // 2 + rng.randint(-1, 1),
                 height - splash // 2 - 2, splash, max(2, splash // 3)))

        # --- the deck: planks across the walking direction -------------------
        board = max(4, min(9, height // 8))
        x = 0
        while x < span:
            rect = pygame.Rect(x, deck_top, max(2, board - 1),
                               max(2, deck_bottom - deck_top))
            tone = _shade(plank, 0.92 + 0.14 * rng.random())
            pygame.draw.rect(surface, _with_alpha(tone, 255), rect)
            pygame.draw.line(surface, _with_alpha(dark, 190),
                             (rect.right - 1, deck_top),
                             (rect.right - 1, deck_bottom), 1)
            pygame.draw.line(surface, _with_alpha(light, 120),
                             (rect.left + 1, deck_top + 1),
                             (rect.left + 1, deck_bottom - 1), 1)
            x += board
        # --- the mooring head: a platform wider than the approach ------------
        if head_width:
            for row in range(head_top, head_bottom, max(4, board)):
                tone = _shade(plank, 0.96 + 0.10 * rng.random())
                pygame.draw.rect(
                    surface, _with_alpha(tone, 255),
                    (width - head_width, row, max(2, head_width - 1),
                     max(2, min(board - 1, head_bottom - row))))
            pygame.draw.rect(surface, _with_alpha(dark, 255),
                             (width - head_width - 1, head_top, 2,
                              head_bottom - head_top))
            # A bollard at each corner of the head, so a rope has something to
            # be thrown round whichever side of the head the boat lies on.
            knob = max(3, width // 44)
            for post_y in (head_top + 1, head_bottom - 6):
                pygame.draw.rect(surface, dark, (width - knob * 2, post_y,
                                                 knob, 5))
                pygame.draw.rect(surface, light, (width - knob * 2 - 1, post_y,
                                                  knob + 1, 2))

        # --- rails along the approach only, leaving the head free to stand on -
        for rail_y in (0, deck_bottom):
            pygame.draw.rect(surface, _with_alpha(dark, 255),
                             (0, rail_y, max(2, width - head_width), rail))
            pygame.draw.line(surface, _with_alpha(light, 110),
                             (0, rail_y + 1), (width - head_width, rail_y + 1),
                             1)
        stride = max(12, width // 8)
        for post_x in range(0, max(2, width - head_width), stride):
            pygame.draw.rect(surface, dark, (post_x, 0, 2, rail))
            pygame.draw.rect(surface, dark, (post_x, deck_bottom, 2, rail))
            nxt = min(width - head_width, post_x + stride)
            # A rope slung between the posts, sagging, because rope always sags.
            pygame.draw.line(surface, rope, (post_x + 1, rail - 1),
                             (nxt - 1, rail - 1), 1)
            pygame.draw.line(surface, rope, (post_x + 1, deck_bottom),
                             (nxt - 1, deck_bottom), 1)
        return surface

    return _cached_render(cache_key('pier', width, height, seed, head), paint)


def create_plane_sprite(size=config.PLANE_SIZE, frame: int = 0,
                        seed: int = 5) -> pygame.Surface:
    """
    Generate the high-wing aeroplane that carries the hero to the next island.

    The plane is painted facing right so it reads as leaving the ground toward
    the horizon the crossing screen draws.  Everything is measured against the
    sprite's own box the way the boat's is: the fin stops short of the top edge,
    the wheels short of the bottom, and the propeller is a blur of the right
    *width* rather than a blade that would have to be drawn outside the surface
    it is painted on.

    *frame* turns the propeller through a four frame cycle - a disc that thickens
    and thins, which is what a spinning propeller looks like at this size - and
    lifts the plane a pixel off its shadow on the middle frame, so the machine
    parked on the apron stays parked while the one in the crossing bobs.

    @param size: ``(width, height)`` of the sprite
    @param frame: Propeller and bob index, four to the turn
    @param seed: Deterministic seed for the rivet lines
    @returns Surface containing the rendered aeroplane
    """
    width = max(32, int(size[0]))
    height = max(24, int(size[1]))
    frame = int(frame)

    def paint():
        surface = _new_surface((width, height))
        rng = _rnd(seed * 4093 + frame * 61 + 7)
        skin = config.COLORS['plaster']
        skin_shade = config.COLORS['plaster_dark']
        trim = config.COLORS['cloth_red']
        metal = config.COLORS['stone_gray']
        dark = config.COLORS['slate_dark']
        glass = config.COLORS['sky_blue']
        shadow = config.COLORS['shadow']

        frame_index = frame % 4
        bob = (0, 0, 1, 0)[frame_index]
        tail_x = max(2, width // 34)
        nose_x = width - max(3, width // 26)
        spine = max(6, height // 3) + bob
        belly = max(spine + 4, height * 2 // 3) + bob
        keel = height - max(4, height // 7)
        fin_top = max(2, spine - height // 5)
        radius = max(3, height // 12)

        # --- shadow on the apron: the plane is standing on something ---------
        # The shadow is clamped to the box the same way everything else is: at
        # large sprite sizes the naive ellipse would run off the bottom edge.
        drop = max(3, min(height // 10, height - 4 - (keel - 2)))
        pygame.draw.ellipse(surface, _with_alpha(shadow, 70),
                            (width // 8, keel - 2, width * 3 // 4, drop))

        # --- far wing first, so the fuselage laps over it --------------------
        pygame.draw.polygon(
            surface, skin_shade,
            [(width // 2, spine - 2), (width * 13 // 16, spine - 5),
             (width * 13 // 16, spine - 1), (width // 2, spine + 2)])

        # --- fuselage: tapered at both ends, deepest under the cabin ---------
        body = [(tail_x, spine + 4), (width // 3, spine - 1),
                (width * 3 // 4, spine - 2), (nose_x - width // 24, spine + 1),
                (nose_x, spine + 5), (nose_x - width // 16, belly - 2),
                (width * 2 // 3, belly), (width // 4, belly - 1),
                (tail_x, spine + 7)]
        pygame.draw.polygon(surface, skin, body)
        pygame.draw.polygon(surface, dark, body, 1)
        # A red stripe along the flank and shading beneath it, so the tube reads
        # as round rather than as a flat cut-out; a row of rivets above the
        # stripe is what sells the fact that it was built rather than grown.
        pygame.draw.line(surface, trim, (tail_x + 2, spine + 5),
                         (nose_x - width // 12, spine + 4),
                         max(2, height // 30))
        pygame.draw.line(surface, _with_alpha(skin_shade, 200),
                         (width // 4, belly - 2),
                         (nose_x - width // 10, belly - 3),
                         max(1, height // 34))
        for _ in range(max(3, width // 22)):
            pygame.draw.circle(
                surface, _with_alpha(dark, 120),
                (rng.randrange(width // 4, max(width // 4 + 1,
                                               width * 3 // 4)),
                 spine + max(1, height // 20)), 1)
        # --- fin, rudder and tailplane ----------------------------------------
        fin = [(tail_x + 2, spine + 2), (tail_x + 3, fin_top),
               (tail_x + max(5, width // 12), fin_top + 2),
               (tail_x + max(8, width // 7), spine + 1)]
        pygame.draw.polygon(surface, trim, fin)
        pygame.draw.polygon(surface, dark, fin, 1)
        pygame.draw.polygon(
            surface, skin,
            [(tail_x, spine + 6), (tail_x + max(6, width // 10), spine + 5),
             (tail_x + max(6, width // 10), spine + 8), (tail_x, spine + 9)])

        # --- cabin glazing: two panes and the windscreen ----------------------
        pane_w = max(4, width // 14)
        pane_h = max(3, height // 12)
        for index in range(2):
            pane = pygame.Rect(width // 2 + index * max(6, width // 9),
                               spine + 1, pane_w, pane_h)
            pygame.draw.rect(surface, glass, pane)
            pygame.draw.rect(surface, dark, pane, 1)
        pygame.draw.polygon(
            surface, glass,
            [(width * 5 // 8, spine + 1), (width * 2 // 3, spine + 1),
             (width * 2 // 3, spine + pane_h),
             (width * 5 // 8 + 2, spine + pane_h)])

        # --- near wing: a high wing swept down toward the viewer --------------
        # The wing is drawn as a parallelogram running from the shoulder of the
        # fuselage down and to the left, which is where a high wing goes when it
        # is seen from the side and slightly in front.  Drawn any flatter than
        # this it disappears into the fuselage and the plane reads as a tube
        # with wheels bolted on, which is exactly what it looked like first.
        sweep_x, sweep_y = max(10, width // 6), max(8, height // 5)
        root_left, root_right = width * 3 // 8, width * 5 // 8
        wing = [(root_right, spine - 4), (root_left, spine - 4),
                (root_left - sweep_x, spine - 4 + sweep_y),
                (root_right - sweep_x, spine - 4 + sweep_y)]
        pygame.draw.polygon(surface, skin, wing)
        pygame.draw.polygon(surface, dark, wing, 1)
        # The painted tip, so the wing's far end reads as an end rather than as
        # the start of another wing.
        pygame.draw.polygon(
            surface, trim,
            [(root_left - sweep_x, spine - 4 + sweep_y),
             (root_left - sweep_x + max(3, width // 24),
              spine - 4 + sweep_y),
             (root_left - sweep_x + max(2, width // 34),
              spine - 4 + sweep_y - max(3, height // 26)),
             (root_left - sweep_x, spine - 6 + sweep_y)])
        # The strut that holds the wing up off the belly.
        pygame.draw.line(surface, metal, (width * 3 // 5, belly - 1),
                         (root_right - sweep_x // 2,
                          spine - 4 + sweep_y - 2), max(1, width // 60))

        # --- undercarriage ----------------------------------------------------
        for wheel_x in (width // 2, width * 3 // 5):
            pygame.draw.line(surface, dark, (wheel_x, belly - 1),
                             (wheel_x - 2, keel - radius), max(2, width // 60))
            pygame.draw.circle(surface, dark, (wheel_x - 2, keel - radius),
                               radius)
            pygame.draw.circle(surface, metal, (wheel_x - 2, keel - radius),
                               max(1, radius // 2))
        pygame.draw.circle(surface, dark, (tail_x + 3, keel - 2), 2)

        # --- the propeller: a disc that thickens as it beats ------------------
        hub_x = nose_x - max(2, width // 30)
        hub_y = spine + 4
        reach = max(6, height // 4)
        blade = (1, 3, 5, 3)[frame_index]
        pygame.draw.ellipse(surface, _with_alpha(metal, 90),
                            (hub_x - blade, hub_y - reach, max(2, blade * 2),
                             reach * 2))
        pygame.draw.ellipse(
            surface, _with_alpha(skin, 150),
            (hub_x - max(1, blade // 2), hub_y - reach + 2, max(2, blade),
             max(2, reach * 2 - 4)))
        pygame.draw.circle(surface, dark, (hub_x, hub_y), max(2, width // 40))
        return surface

    return _cached_render(cache_key('plane', width, height, frame, seed), paint)


def create_windsock_sprite(size=config.WINDSOCK_SIZE,
                           frame: int = 0) -> pygame.Surface:
    """
    Generate the windsock that says which way the wind is off the water.

    The cone runs a four frame cycle - out full in a gust, drooping to limp at
    the end of it - because a windsock that always points the same way is
    scenery, and one that moves is information.  The droop is measured so the
    cone's tip stops inside the sprite box however flat it hangs, which is the
    same rule every other painter in this module works to.

    @param size: ``(width, height)`` of the sprite
    @param frame: Droop index, four to the gust
    @returns Surface containing the rendered windsock
    """
    width = max(16, int(size[0]))
    height = max(20, int(size[1]))
    frame = int(frame)

    def paint():
        surface = _new_surface((width, height))
        pole_x = max(2, width // 4)
        top_y = max(3, height // 12)
        base_y = height - max(2, height // 20)
        dark = config.COLORS['slate_dark']
        pole = config.COLORS['rock_light']
        bands = (config.COLORS['cloth_red'], config.COLORS['snow_white'],
                 config.COLORS['cloth_red'])

        # The cone goes down first: its root sits behind the pole it hangs off.
        droop = (0.10, 0.34, 0.62, 0.86)[frame % 4]
        reach = float(max(6, width - pole_x - 4))
        tip_x = int(min(width - 2, pole_x + round(reach * math.cos(droop))))
        tip_y = int(min(height - 3, top_y + round(reach * math.sin(droop))))
        root = max(4, height // 9)
        steps = len(bands)
        for index, colour in enumerate(bands):
            first = index / float(steps)
            second = (index + 1) / float(steps)
            left_x = pole_x + int(round((tip_x - pole_x) * first))
            left_y = top_y + int(round((tip_y - top_y) * first))
            right_x = pole_x + int(round((tip_x - pole_x) * second))
            right_y = top_y + int(round((tip_y - top_y) * second))
            wide = max(2, int(round(root * (1.0 - first * 0.62))))
            narrow = max(1, int(round(root * (1.0 - second * 0.62))))
            pygame.draw.polygon(
                surface, colour,
                [(left_x, max(1, left_y - wide)),
                 (right_x, max(1, right_y - narrow)),
                 (right_x, min(height - 2, right_y + narrow)),
                 (left_x, min(height - 2, left_y + wide))])
        pygame.draw.line(surface, dark, (pole_x, top_y - 1), (tip_x, tip_y), 1)

        # --- the pole, its cap and its footing --------------------------------
        pygame.draw.rect(surface, pole, (pole_x - 1, top_y, 3,
                                         max(2, base_y - top_y)))
        pygame.draw.rect(surface, dark, (pole_x - 1, top_y, 1,
                                         max(2, base_y - top_y)))
        pygame.draw.circle(surface, dark, (pole_x, top_y), 2)
        pygame.draw.ellipse(surface, dark,
                            (pole_x - max(3, width // 6), base_y - 2,
                             max(7, width // 3), max(2, height // 16)))
        return surface

    return _cached_render(cache_key('windsock', width, height, frame), paint)


#: Length of the hero's walk cycle in frames.  One full stride - stand, reach,
#: pass, reach - and the number of surfaces :func:`create_player_frames` builds
#: per facing, so a cycle of five would need five poses painted and a cycle of
#: four must not be handed three.
HERO_STEP_FRAMES = 4


def _paint_hero(surface, facing, frame, width, height):
    """
    Paint the hooded explorer onto *surface* for one facing/frame combination.

    @param surface: Hero sprite surface being painted
    @param facing: ``"up"``, ``"down"``, ``"left"`` or ``"right"``
    @param frame: Animation frame index; the four step phases below
    @param width: Sprite width in pixels
    @param height: Sprite height in pixels
    """
    cloak = config.COLORS['forest_green']
    cloak_dark = config.COLORS['canopy_dark']
    skin = (232, 190, 154)
    hair = config.COLORS['earth_brown']
    boot = config.COLORS['bark_dark']
    trim = config.COLORS['gold']
    trouser = _mix(config.COLORS['earth_brown'], cloak, 0.35)

    # Four phases, because a walk needs somewhere to put a foot down and
    # somewhere to take it up again.  Phase 0 doubles as the pose the hero holds
    # when standing still - :attr:`player.Player.sprite` asks for frame 0 the
    # moment movement stops - so it is a relaxed feet-apart stance rather than
    # part of the stride.  The cycle then runs 0 stand, 1 one leg reaching,
    # 2 feet brought back under the body, 3 the other leg reaching.  Phases 1
    # and 3 dip the body by a pixel, which is what a walk is actually recognised
    # by at this size; more than a pixel and the hero reads as bouncing.
    phase = frame % HERO_STEP_FRAMES
    bob = 1 if phase in (1, 3) else 0
    cx = width // 2
    _soft_shadow(surface, (cx - width // 4, height - 6, max(4, width // 2), 5),
                 alpha=85)

    head_r = max(4, width // 5)
    body_top = head_r * 2 + bob
    # The cloak used to run to ``height - 7``, which is to say to the floor, and
    # the legs painted underneath it were covered over before a pixel of them
    # could show.  Hemmed to the knee instead, leaving eleven pixels between hem
    # and shadow for a stride to be visible in.
    body_bottom = height - 15
    body_width = max(4, (width * 2) // 5)

    hip_top = body_bottom - 2
    foot_y = height - 4
    leg_width = max(3, width // 10)
    stride = max(2, width // 11)
    # How far each foot sits from the body's centre line, phase by phase: the
    # two contacts reach wide, the passing phase brings the feet back under the
    # body, and standing is a relaxed middle width.  The feet open and close
    # rather than trading sides, because two legs that cross one another at this
    # size overlap into a single column for half the cycle and the walk is lost.
    splay = (max(1, stride // 3), stride, max(1, stride // 4), stride)[phase]
    # Which foot leaves the ground, as (left foot, right foot).  The two contact
    # phases deliberately share a spread so that they mirror each other exactly,
    # and it is the lifted foot alternating that stops them being one stride
    # played twice.  A foot two pixels off the ground is a step; any higher and
    # the leg reads as broken rather than swinging.
    lifts = ((0, 0), (0, 2), (0, 3), (2, 0))[phase]
    # In profile the leg further from the eye is painted a shade darker, or the
    # two merge into one shape; from the front or behind both catch the light
    # equally and there is no further leg to darken.  The trailing leg stands in
    # for the further one, which is as much depth as a forty pixel hero can tell.
    profile = facing in ("left", "right")
    far = (0 if facing == "right" else 1) if profile else -1
    for index in ((far, 1 - far) if far >= 0 else (0, 1)):
        sign = -1 if index == 0 else 1
        lift = lifts[index]
        # Both legs hang from the centre line and angle out to their foot, which
        # is how a pair of trousers under a cloak actually behaves, and keeps the
        # hips from drifting apart as the stride turns over.
        _limb(surface, trouser if index != far else
              _mix(trouser, (0, 0, 0), 0.3), cx, hip_top, foot_y - lift,
              leg_width, sign * splay)
        pygame.draw.rect(surface, boot,
                         (cx + sign * splay - (leg_width + 2) // 2,
                          foot_y - lift - 2, leg_width + 2, 3))

    shoulder_left = cx - body_width // 2
    shoulder_right = cx + body_width // 2
    pygame.draw.polygon(surface, cloak, [
        (shoulder_left, body_top), (shoulder_right, body_top),
        (shoulder_right + 3, body_bottom), (shoulder_left - 3, body_bottom)])
    pygame.draw.line(surface, cloak_dark,
                     (shoulder_left - 3, body_bottom - 1),
                     (shoulder_right + 3, body_bottom - 1), 2)
    pygame.draw.line(surface, _mix(cloak, config.COLORS['snow_white'], 0.3),
                     (cx - body_width // 2 + 1, body_top + 1),
                     (cx - body_width // 2 + 1, body_bottom - 2), 1)
    pygame.draw.line(surface, trim, (cx - body_width // 3, body_top + 6),
                     (cx + body_width // 3, body_top + 6), 1)

    pygame.draw.line(surface, hair, (cx - body_width // 3, body_top + 2),
                     (cx + body_width // 3, body_bottom - 6), 2)
    pygame.draw.rect(surface, hair, (cx + body_width // 3 - 1, body_bottom - 8,
                                     max(3, width // 7), max(3, width // 7)))

    head_centre = (cx, body_top - head_r + 1 - bob)
    pygame.draw.circle(surface, cloak, head_centre, head_r + 1)
    pygame.draw.circle(surface, cloak_dark, head_centre, head_r + 1, 1)
    if facing == "up":
        pygame.draw.circle(surface, hair, head_centre, max(2, head_r - 1))
        return

    offset = {"down": 0, "left": -1, "right": 1}[facing]
    face_centre = (head_centre[0] + offset, head_centre[1] + 1)
    pygame.draw.circle(surface, skin, face_centre, max(2, head_r - 1))
    pygame.draw.arc(surface, cloak_dark,
                    (head_centre[0] - head_r, head_centre[1] - head_r - 1,
                     head_r * 2, head_r * 2), 3.4, 6.0, 2)
    eye_y = face_centre[1]
    if facing == "down":
        pygame.draw.circle(surface, config.COLORS['black'],
                           (face_centre[0] - max(1, head_r // 3), eye_y), 1)
        pygame.draw.circle(surface, config.COLORS['black'],
                           (face_centre[0] + max(1, head_r // 3), eye_y), 1)
    else:
        pygame.draw.circle(surface, config.COLORS['black'],
                           (face_centre[0] + offset, eye_y), 1)
        pygame.draw.circle(surface, hair,
                           (head_centre[0] - offset * (head_r - 1),
                            head_centre[1] + 2), max(2, head_r // 2))


def create_player_sprite(facing: str = "down", frame: int = 0,
                         size=config.PLAYER_SIZE) -> pygame.Surface:
    """
    Generate the hero sprite facing a direction in an animation frame.

    Prefers ``assets/images/hero_spritesheet.png`` laid out as
    ``idle_up, idle_down, idle_left, idle_right``; when that sheet is absent a
    hooded adventurer is painted procedurally with cloak, satchel, boots and a
    two frame walk bob.

    @param facing: One of ``"up"``, ``"down"``, ``"left"``, ``"right"``
    @param frame: Animation frame index (0 is the idle pose)
    @param size: ``(width, height)`` of the sprite
    @returns Surface containing the rendered hero
    """
    width, height = max(12, int(size[0])), max(12, int(size[1]))
    facing = str(facing).lower()
    if facing not in ("up", "down", "left", "right"):
        facing = "down"
    frame = max(0, int(frame))

    def paint():
        surface = _new_surface((width, height))
        directions = ("up", "down", "left", "right")
        base_index = directions.index(facing)
        column = base_index + 4 * (frame % max(1, config.ANIMATION_FRAMES))
        sheet_art = _sheet_backed(config.HERO_SPRITESHEET, column, (64, 64),
                                  (width, height), columns=4)
        if sheet_art is None:
            sheet_art = _sheet_backed(config.HERO_SPRITESHEET, base_index,
                                      (64, 64), (width, height), columns=4)
        if sheet_art is not None:
            surface.blit(sheet_art, (0, 0))
            return surface
        _paint_hero(surface, facing, frame, width, height)
        return surface

    return _cached_render(cache_key('player', facing, frame, size), paint)


def create_player_frames(size=config.PLAYER_SIZE) -> dict:
    """
    Build the hero animation table consumed by :class:`player.Player`.

    @param size: ``(width, height)`` of every frame
    @returns Dict keyed by ``(facing, frame_index)`` returning surfaces
    """
    frames = {}
    # The hero's own cycle rather than twice the generic two-frame creature
    # default: a walk four poses long cannot be played out of a table of two,
    # and the hero is the one entity in this game with a stride to show.
    total = max(HERO_STEP_FRAMES, max(1, config.ANIMATION_FRAMES) * 2)
    for facing in ("up", "down", "left", "right"):
        for frame_index in range(total):
            frames[(facing, frame_index)] = create_player_sprite(
                facing, frame_index, size)
    return frames


#: Per-species colours used by the creature painters in this module.  The order
#: of the keys also numbers the rows of ``assets/images/creature_spritesheet.png``,
#: so new species are appended rather than inserted.
#:
#: Each species carries the colours its own anatomy needs: a horse wants a mane
#: and hooves, a bird wants a beak and a belly, a kraken wants suckers.  The
#: painter for a species decides which of them it reads, so a palette may hold
#: colours another species would never use.
CREATURE_PALETTES = {
    "unicorn": {'body': (240, 238, 250), 'accent': (198, 208, 240),
                'detail': (255, 255, 255), 'mane': (168, 190, 244),
                'hoof': (204, 208, 226), 'horn': (255, 226, 120)},
    "dragon": {'body': (72, 160, 92), 'accent': (255, 165, 0),
               'detail': (34, 96, 52), 'belly': (206, 224, 148),
               'wing': (126, 190, 124), 'flame': (255, 120, 40)},
    "fairy": {'body': (255, 214, 224), 'accent': (255, 255, 180),
              'detail': (240, 240, 255), 'dress': (255, 158, 206),
              'hair': (255, 214, 96), 'wing': (226, 246, 255)},
    "goblin": {'body': (126, 158, 88), 'accent': (86, 66, 40),
               'detail': (72, 96, 52), 'cloth': (146, 108, 66),
               'tusk': (244, 240, 224)},
    "pegasus": {'body': (232, 236, 246), 'accent': (255, 255, 255),
                'detail': (206, 216, 236), 'mane': (255, 255, 255),
                'hoof': (192, 198, 214), 'wing': (246, 248, 254)},
    "griffin": {'body': (198, 152, 86), 'accent': (246, 232, 190),
                'detail': (150, 108, 54), 'feather': (240, 228, 198),
                'beak': (246, 190, 80), 'talon': (120, 96, 60)},
    "kraken": {'body': (108, 84, 168), 'accent': (196, 120, 200),
               'detail': (72, 52, 120), 'sucker': (230, 206, 244),
               'eye': (252, 240, 160)},
    "phoenix": {'body': (238, 108, 40), 'accent': (255, 214, 60),
                'detail': (188, 42, 42), 'flame': (255, 172, 60),
                'beak': (255, 226, 120)},
    "minotaur": {'body': (132, 96, 66), 'accent': (236, 226, 200),
                 'detail': (92, 62, 40), 'snout': (178, 142, 114),
                 'hoof': (58, 44, 34)},
    "rabbit": {'body': (244, 240, 232), 'accent': (212, 202, 192),
               'detail': (255, 192, 203), 'paw': (226, 218, 208)},
    "fox": {'body': (224, 122, 44), 'accent': (255, 240, 220),
            'detail': (150, 74, 20), 'sock': (74, 48, 34)},
    "bird": {'body': (76, 150, 226), 'accent': (255, 226, 120),
             'detail': (40, 96, 168), 'belly': (240, 234, 212)},
    "generic": {'body': (168, 172, 160), 'accent': (120, 124, 112),
                'detail': (200, 204, 192)},
}


def _blob(surface, colour, cx, cy, rx, ry) -> None:
    """
    Draw an ellipse from its centre rather than from its bounding box.

    Every creature is built outward from the middle of its own body, so thinking
    in centre-and-radius saves the arithmetic of converting to a top-left corner
    forty times a sprite, and keeps the artwork symmetrical by construction.

    @param surface: Surface being painted
    @param colour: ``(r, g, b[, a])`` fill
    @param cx: Centre x coordinate
    @param cy: Centre y coordinate
    @param rx: Half width
    @param ry: Half height
    """
    width = max(1, int(round(rx * 2)))
    height = max(1, int(round(ry * 2)))
    pygame.draw.ellipse(surface, colour, (int(round(cx - rx)),
                                          int(round(cy - ry)),
                                          width, height))


def _limb(surface, colour, x, top, bottom, width: int = 3, lean: int = 0) -> None:
    """
    Draw one straight leg, arm or neck between two heights.

    @param surface: Surface being painted
    @param colour: ``(r, g, b[, a])`` fill
    @param x: X coordinate at the top of the limb
    @param top: Y coordinate the limb starts at
    @param bottom: Y coordinate the limb ends at
    @param width: Thickness in pixels
    @param lean: Pixels the foot is offset by, which is how a stride reads
    """
    pygame.draw.line(surface, colour, (int(round(x)), int(round(top))),
                     (int(round(x + lean)), int(round(bottom))),
                     max(1, int(width)))


def _eye(surface, x, y, radius: int = 2, glance: int = 1) -> None:
    """
    Draw an eye with a highlight: the whole difference between a dot on a shape
    and a creature that is looking at you.

    @param surface: Surface being painted
    @param x: Centre x coordinate
    @param y: Centre y coordinate
    @param radius: Radius of the white of the eye
    @param glance: Pixels the pupil sits towards the viewer
    """
    radius = max(1, int(radius))
    centre = (int(round(x)), int(round(y)))
    pygame.draw.circle(surface, config.COLORS['snow_white'], centre, radius)
    pygame.draw.circle(surface, config.COLORS['black'],
                       (centre[0] + glance, centre[1]), max(1, radius - 1))
    if radius > 1:
        pygame.draw.circle(surface, _with_alpha(config.COLORS['white'], 210),
                           (centre[0] + glance - 1, centre[1] - 1), 1)


def _feather_wing(surface, colour, rib, span, lift, feathers: int = 4,
                  sweep: int = -1) -> None:
    """
    Paint a bird or angel wing as a fan of feathers growing from a shoulder.

    @param surface: Surface being painted
    @param colour: ``(r, g, b[, a])`` feather colour
    @param rib: ``(x, y)`` shoulder the wing grows from
    @param span: Length of the longest feather
    @param lift: How far above the shoulder the feathers reach
    @param feathers: Number of feathers in the fan
    @param sweep: -1 fans the wing backwards, 1 fans it forwards
    """
    base_x, base_y = int(round(rib[0])), int(round(rib[1]))
    count = max(1, int(feathers))
    for index in range(count):
        ratio = index / float(max(1, count - 1))
        tip_x = base_x + int(sweep * span * (0.30 + 0.70 * ratio))
        tip_y = base_y - int(lift * (1.0 - 0.78 * ratio))
        mid_x = (base_x + tip_x) // 2
        mid_y = (base_y + tip_y) // 2 - max(2, span // 7)
        pygame.draw.polygon(surface, colour, [(base_x, base_y),
                                              (mid_x, mid_y), (tip_x, tip_y)])


def _membrane_wing(surface, colour, rib, span, lift, bones: int = 3,
                   sweep: int = -1) -> None:
    """
    Paint a bat or dragon wing: stretched skin, scalloped along the bottom,
    with the finger bones showing through it.

    @param surface: Surface being painted
    @param colour: ``(r, g, b[, a])`` membrane colour
    @param rib: ``(x, y)`` shoulder the wing grows from
    @param span: Reach of the wing
    @param lift: How far above the shoulder the wing climbs
    @param bones: Number of fingers dividing the membrane
    @param sweep: -1 sweeps the wing backwards, 1 forwards
    """
    base_x, base_y = int(round(rib[0])), int(round(rib[1]))
    tip_x = base_x + int(sweep * span)
    tip_y = base_y - int(lift)
    count = max(1, int(bones))
    points = [(base_x, base_y),
              (int(base_x + (tip_x - base_x) * 0.55), tip_y - lift // 5),
              (tip_x, tip_y)]
    for step in range(count):
        ratio = (step + 1) / float(count + 1)
        points.append((int(base_x + (tip_x - base_x) * (1.0 - ratio)),
                       int(base_y - lift * 0.18 + lift * 0.30 * ratio)))
    points.append((base_x, base_y + max(2, lift // 5)))
    pygame.draw.polygon(surface, colour, points)
    for step in range(count):
        ratio = (step + 1) / float(count + 1)
        pygame.draw.line(surface, _shade(colour, 0.74), (base_x, base_y),
                         (int(base_x + (tip_x - base_x) * (1.0 - ratio * 0.7)),
                          int(tip_y + (base_y - tip_y) * ratio * 0.75)), 1)


def _paint_steed(surface, palette, frame, cx, cy, r, horn=False, wing=False):
    """
    Paint the horse that a unicorn and a pegasus are both built from.

    Four legs, a deep chest, a neck rising out of the front of the body rather
    than sitting on top of it, and a head with a muzzle long enough to be a
    horse's head.  None of that is decoration: at forty-eight pixels the
    silhouette is the only thing a player can read, and a horse is a body with a
    neck on it, not a round animal with a horn stuck on.

    @param surface: Surface being painted
    @param palette: Species colours from :data:`CREATURE_PALETTES`
    @param frame: Animation frame index, which swaps the leading legs
    @param cx: Body centre x coordinate
    @param cy: Body centre y coordinate
    @param r: Body radius in pixels
    @param horn: When True a spiralled horn is set in the forehead
    @param wing: When True a pair of feathered wings is set on the shoulder
    """
    body = palette['body']
    near = _shade(body, 0.94)
    far = _shade(body, 0.74)
    mane = palette.get('mane', palette['accent'])
    hoof = palette.get('hoof', _shade(body, 0.66))
    ground = cy + r + 3
    stride = max(1, r // 6) if frame % 2 else 0
    hip = cy + r // 3
    leg_w = max(3, r // 4)
    # The far legs go down first and darker, so the near pair reads in front of
    # them.  Four legs all in one tone is what makes an animal look a table.
    for offset, lean, tone in ((4 - r, -stride, far), (r - 6, stride, far),
                               (8 - r, stride, near), (r - 2, -stride, near)):
        x = cx + offset
        _limb(surface, tone, x, hip, ground, leg_w, lean)
        pygame.draw.rect(surface, hoof, (x + lean - 2, ground - 2, leg_w + 2, 3))
    # A tail that swishes one way and then the other.
    sway = 2 if frame % 2 else -2
    pygame.draw.lines(surface, mane, False, [
        (cx - r + 3, cy - 2), (cx - r - 3, cy + 5 + sway),
        (cx - r - 2, cy + 12 + sway)], max(2, r // 5))
    # Barrel, then the light along the top of it.
    _blob(surface, body, cx, cy, r, int(r * 0.60))
    _blob(surface, _mix(body, config.COLORS['snow_white'], 0.26),
          cx + 1, cy - r // 5, r * 5 // 8, r * 2 // 9)
    # Neck: a wedge from the front of the chest up to the head.
    pygame.draw.polygon(surface, body, [
        (cx + r * 2 // 5, cy - r // 4), (cx + r * 3 // 4, cy - r * 9 // 10),
        (cx + r * 11 // 10, cy - r * 4 // 5), (cx + r * 5 // 8, cy + r // 8)])
    head_x = cx + r * 7 // 8
    head_y = cy - r * 9 // 10
    _blob(surface, body, head_x, head_y, r * 2 // 5, r * 13 // 50)
    # The muzzle is the front half of the head, and it is what makes the head
    # read as a horse's rather than as a ball stuck on the end of a neck.
    pygame.draw.polygon(surface, body, [
        (head_x, head_y - r * 11 // 50),
        (head_x + r * 5 // 8, head_y + r // 50),
        (head_x, head_y + r * 13 // 50)])
    pygame.draw.circle(surface, _mix(body, config.COLORS['pink'], 0.5),
                       (head_x + r * 2 // 5, head_y + r // 12), 1)
    pygame.draw.polygon(surface, body, [
        (head_x - r // 5, head_y - r // 5),
        (head_x - r // 16, head_y - r * 5 // 8),
        (head_x + r // 8, head_y - r // 5)])
    # Mane along the crest of the neck, and a forelock over the eye.  The crest
    # stops short of the head so the mane never runs off the end of the sprite.
    for step in range(4):
        x = cx + r * (5 + 2 * step) // 10
        y = cy - r * (9 - step) // 10
        pygame.draw.polygon(surface, mane, [(x, y), (x + 3, y - 2), (x + 2, y + 5)])
    pygame.draw.polygon(surface, mane, [
        (head_x - r // 8, head_y - r // 3),
        (head_x + r // 4, head_y - r * 3 // 10),
        (head_x, head_y + r // 12)])
    _eye(surface, head_x + r // 6, head_y, max(1, r // 9))
    if horn:
        gold = palette.get('horn', config.COLORS['sun_yellow'])
        base_x = head_x + r // 8
        base_y = head_y - r // 3
        tip_x = base_x + r // 3
        tip_y = base_y - r * 3 // 5
        pygame.draw.polygon(surface, gold, [(base_x - 2, base_y + 2),
                                            (base_x + 3, base_y + 1),
                                            (tip_x, tip_y)])
        for rung in range(1, 4):
            ratio = rung / 4.0
            pygame.draw.line(surface, _shade(gold, 0.78),
                             (int(base_x - 2 + 5 * ratio),
                              int(base_y + 2 - (2 + r * 3 // 5) * ratio)),
                             (int(base_x + 3 + 2 * ratio),
                              int(base_y + 1 - 1 * ratio)), 1)
    if wing:
        lift = 4 if frame % 2 else -3
        feathers = palette.get('wing', palette['accent'])
        # The raised wing is measured against the top of the sprite, not against
        # the shoulder: a pegasus whose top two pixels of feather are cut off is
        # drawn as a horse with a stump on its back.
        _feather_wing(surface, _shade(feathers, 0.86), (cx + 1, cy - r // 3),
                      r + 2, r - 1 + lift, 4, -1)
        _feather_wing(surface, feathers, (cx - 1, cy - r // 4), r + 5,
                      r + 1 + lift, 5, -1)


def _paint_unicorn(surface, palette, frame, cx, cy, r):
    """
    Paint a unicorn: a white horse with a horn on its head, and nothing else.

    @param surface: Surface being painted
    @param palette: Species colours from :data:`CREATURE_PALETTES`
    @param frame: Animation frame index
    @param cx: Body centre x coordinate
    @param cy: Body centre y coordinate
    @param r: Body radius in pixels
    """
    _paint_steed(surface, palette, frame, cx, cy, r, horn=True)


def _paint_pegasus(surface, palette, frame, cx, cy, r):
    """
    Paint a pegasus: the same horse, with wings instead of a horn.

    @param surface: Surface being painted
    @param palette: Species colours from :data:`CREATURE_PALETTES`
    @param frame: Animation frame index, which beats the wings
    @param cx: Body centre x coordinate
    @param cy: Body centre y coordinate
    @param r: Body radius in pixels
    """
    _paint_steed(surface, palette, frame, cx, cy, r, wing=True)


def _paint_fairy(surface, palette, frame, cx, cy, r):
    """
    Paint a fairy: a small woman with wings, a dress and a glowing wand.

    A fairy is a person first and a pair of wings second.  The blob this replaces
    could have been anything luminous; this has a head, a waist, a skirt and a
    wand, which is what a fairy is actually made of.

    @param surface: Surface being painted
    @param palette: Species colours from :data:`CREATURE_PALETTES`
    @param frame: Animation frame index, which beats the wings and twinkles
    @param cx: Body centre x coordinate
    @param cy: Body centre y coordinate
    @param r: Body radius in pixels
    """
    skin = palette['body']
    dress = palette.get('dress', palette['accent'])
    hair = palette.get('hair', config.COLORS['sun_yellow'])
    wing = _with_alpha(palette.get('wing', config.COLORS['water_foam']), 165)
    glow = palette['accent']
    # The glow goes down first so the fairy stands inside her own light.
    pygame.draw.circle(surface, _with_alpha(glow, 46), (cx, cy - r // 6), r + 6)
    pygame.draw.circle(surface, _with_alpha(glow, 70), (cx, cy - r // 6),
                       max(2, r * 2 // 3))
    flap = 4 if frame % 2 else -3
    _feather_wing(surface, wing, (cx - r // 6, cy - r // 3), r + 3, r + flap,
                  3, -1)
    _feather_wing(surface, wing, (cx - r // 6, cy - r // 6), r, -(r // 2), 2, -1)
    _feather_wing(surface, _with_alpha(glow, 120), (cx + r // 6, cy - r // 3),
                  r - 2, r - 2 + flap, 3, 1)
    # Legs, then a skirt wide enough to read as cloth rather than as a cone.
    _limb(surface, _shade(skin, 0.86), cx - r // 5, cy + r // 3, cy + r, 2)
    _limb(surface, skin, cx + r // 5, cy + r // 3, cy + r + 1, 2)
    pygame.draw.polygon(surface, dress, [
        (cx - r * 2 // 5, cy + r * 2 // 5), (cx + r * 2 // 5, cy + r * 2 // 5),
        (cx + r * 7 // 10, cy + r * 3 // 4), (cx - r * 7 // 10, cy + r * 3 // 4)])
    pygame.draw.rect(surface, dress, (cx - r * 2 // 5, cy - r // 3,
                                      r * 4 // 5, r * 5 // 6), border_radius=2)
    _limb(surface, skin, cx - r * 2 // 5, cy - r // 5, cy + r // 6, 2, -2)
    _limb(surface, _shade(skin, 0.94), cx + r * 2 // 5, cy - r // 5,
          cy + r // 8, 2, 4)
    head_y = cy - r * 2 // 3
    _blob(surface, skin, cx, head_y, r * 11 // 50, r * 11 // 50)
    pygame.draw.circle(surface, hair, (cx, head_y - r * 2 // 5), r * 2 // 5)
    pygame.draw.circle(surface, _shade(hair, 0.86),
                       (cx - r // 5, head_y - r // 4), r // 5)
    _eye(surface, cx + r // 6, head_y + 1, max(1, r // 10))
    # A wand with a star on it, and sparks to prove that it is working.
    _limb(surface, config.COLORS['bark_light'], cx + r * 3 // 5, cy - r // 8,
          cy - r * 3 // 4, 2)
    star_x = cx + r * 3 // 5
    star_y = cy - r * 4 // 5
    for point in range(4):
        angle = math.pi / 4 + point * math.pi / 2
        pygame.draw.line(surface, config.COLORS['sun_yellow'], (star_x, star_y),
                         (star_x + int(math.cos(angle) * r // 3),
                          star_y + int(math.sin(angle) * r // 3)), 2)
    twinkle = r + 5 if frame % 2 else r + 2
    for point in range(3):
        angle = math.tau * (point + frame % 2) / 3.0
        pygame.draw.circle(surface, _with_alpha(glow, 150),
                           (cx + int(math.cos(angle) * twinkle * 0.8),
                            cy - r // 6 + int(math.sin(angle) * twinkle // 2)), 1)


def _paint_goblin(surface, palette, frame, cx, cy, r):
    """
    Paint a goblin: a squat green man with ears like knives and a big club.

    @param surface: Surface being painted
    @param palette: Species colours from :data:`CREATURE_PALETTES`
    @param frame: Animation frame index, which swings the club
    @param cx: Body centre x coordinate
    @param cy: Body centre y coordinate
    @param r: Body radius in pixels
    """
    skin = palette['body']
    shade = _shade(skin, 0.82)
    cloth = palette.get('cloth', palette['accent'])
    tusk = palette.get('tusk', config.COLORS['snow_white'])
    ground = cy + r + 3
    # Bow legs: a goblin never stands straight.
    for side in (-1, 1):
        x = cx + side * r * 2 // 5
        _limb(surface, shade if side < 0 else skin, x, cy + r * 2 // 5, ground,
              3, 3 * side)
        pygame.draw.ellipse(surface, _shade(skin, 0.6),
                            (x + 3 * side - 3, ground - 3, 7, 4))
    # A pot belly in a leather jerkin.
    _blob(surface, skin, cx, cy + r // 5, r * 3 // 5, r * 11 // 25)
    pygame.draw.polygon(surface, cloth, [
        (cx - r * 3 // 5, cy - r // 5), (cx + r * 3 // 5, cy - r // 5),
        (cx + r * 2 // 5, cy + r * 3 // 5), (cx - r * 2 // 5, cy + r * 3 // 5)])
    pygame.draw.line(surface, _shade(cloth, 0.7),
                     (cx - r * 2 // 5, cy + r // 4),
                     (cx + r * 2 // 5, cy + r // 4), 2)
    # One arm hangs, the other shoulders a club.
    _limb(surface, skin, cx - r * 3 // 5, cy - r // 8, cy + r * 3 // 5, 3, -2)
    swing = -2 if frame % 2 else 2
    _limb(surface, _shade(skin, 0.94), cx + r * 3 // 5, cy - r // 8,
          cy - r // 4, 3, swing)
    club_x = cx + r * 3 // 5 + swing
    club_y = cy - r // 4
    _limb(surface, config.COLORS['bark_light'], club_x, club_y,
          club_y - r * 3 // 4, 3, 2)
    _blob(surface, config.COLORS['bark_dark'], club_x + 2, club_y - r * 7 // 8,
          r // 4, r * 3 // 10)
    # The head is far too big for the body, which is exactly the goblin look.
    head_y = cy - r * 4 // 5
    _blob(surface, skin, cx, head_y, r * 17 // 50, r * 7 // 25)
    for side in (-1, 1):
        ear_x = cx + side * r * 17 // 50
        pygame.draw.polygon(surface, skin, [
            (ear_x, head_y - r // 12),
            (ear_x + side * r * 2 // 5, head_y - r * 3 // 5),
            (ear_x + side * r // 12, head_y + r // 4)])
        pygame.draw.line(surface, shade, (ear_x, head_y),
                         (ear_x + side * r // 3, head_y - r // 2), 1)
    # A flat face under a heavy brow, with two tusks in the grin.
    pygame.draw.polygon(surface, _shade(skin, 0.9), [
        (cx - r // 5, head_y + r // 12), (cx + r // 5, head_y + r // 12),
        (cx + r // 6, head_y + r * 11 // 50),
        (cx - r // 6, head_y + r * 11 // 50)])
    pygame.draw.line(surface, _shade(skin, 0.62),
                     (cx - r // 3, head_y - r // 6),
                     (cx + r // 3, head_y - r // 6), 2)
    _eye(surface, cx - r // 6, head_y + 1, max(1, r // 10))
    _eye(surface, cx + r // 6, head_y + 1, max(1, r // 10))
    pygame.draw.line(surface, config.COLORS['black'],
                     (cx - r // 6, head_y + r // 4),
                     (cx + r // 6, head_y + r // 4), 1)
    for side in (-1, 1):
        pygame.draw.polygon(surface, tusk, [
            (cx + side * r // 5, head_y + r // 5),
            (cx + side * r // 8, head_y + r // 5),
            (cx + side * r // 5, head_y - r // 12)])


def _paint_minotaur(surface, palette, frame, cx, cy, r):
    """
    Paint a minotaur: a bull stood up on its hind legs and given shoulders.

    @param surface: Surface being painted
    @param palette: Species colours from :data:`CREATURE_PALETTES`
    @param frame: Animation frame index
    @param cx: Body centre x coordinate
    @param cy: Body centre y coordinate
    @param r: Body radius in pixels
    """
    fur = palette['body']
    shade = _shade(fur, 0.82)
    snout = palette.get('snout', _shade(fur, 1.2))
    hoof = palette.get('hoof', config.COLORS['shadow'])
    horn = palette.get('accent', config.COLORS['snow_white'])
    ground = cy + r + 3
    stride = 2 if frame % 2 else 0
    # Digitigrade legs: knee forwards, hoof behind it, the way a bull's hind leg
    # bends.  Two straight sticks would have made it a man in a costume.
    for side in (-1, 1):
        x = cx + side * r * 2 // 5
        _limb(surface, shade, x, cy + r * 2 // 5, cy + r * 3 // 4, 5, 2)
        _limb(surface, fur, x + 2, cy + r * 3 // 4, ground - 2, 4,
              stride * side - 2)
        pygame.draw.rect(surface, hoof, (x + stride * side - 3, ground - 3,
                                         7, 4))
    # A chest wider than the head, and a hump of muscle behind the neck.
    pygame.draw.polygon(surface, fur, [
        (cx - r * 3 // 5, cy - r * 2 // 5), (cx + r * 3 // 5, cy - r * 2 // 5),
        (cx + r * 2 // 5, cy + r * 3 // 5), (cx - r * 2 // 5, cy + r * 3 // 5)])
    _blob(surface, _shade(fur, 1.08), cx - r // 8, cy - r * 3 // 10,
          r * 1 // 3, r * 1 // 4)
    _blob(surface, shade, cx, cy + r // 4, r * 2 // 5, r * 1 // 4)
    # Arms hanging off the shoulders, ending in hooves.
    _limb(surface, shade, cx - r * 3 // 5, cy - r // 4, cy + r // 2, 4, -2)
    _limb(surface, fur, cx + r * 3 // 5, cy - r // 4, cy + r * 2 // 5, 4, 3)
    pygame.draw.circle(surface, hoof, (cx - r * 3 // 5 - 2, cy + r // 2), 3)
    pygame.draw.circle(surface, hoof, (cx + r * 3 // 5 + 3, cy + r * 2 // 5), 3)
    # A tail with a tuft on the end, flicking from side to side.
    sway = 3 if frame % 2 else -2
    pygame.draw.lines(surface, shade, False, [
        (cx - r * 2 // 5, cy + r // 3), (cx - r * 5 // 6, cy + r * 2 // 3),
        (cx - r * 3 // 4 + sway, cy + r)], 2)
    pygame.draw.circle(surface, shade, (cx - r * 3 // 4 + sway, cy + r), 2)
    # The bull's head: broad skull, a wet muzzle, horns sweeping out and up.
    head_y = cy - r * 3 // 4
    _blob(surface, fur, cx, head_y, r * 13 // 50, r * 11 // 50)
    _blob(surface, snout, cx, head_y + r * 2 // 5, r * 11 // 50, r * 1 // 5)
    for side in (-1, 1):
        pygame.draw.polygon(surface, horn, [
            (cx + side * r * 1 // 5, head_y - r * 2 // 5),
            (cx + side * r * 3 // 5, head_y - r * 3 // 4),
            (cx + side * r * 1 // 4, head_y - r * 1 // 6)])
        pygame.draw.line(surface, _shade(horn, 0.78),
                         (cx + side * r * 1 // 5, head_y - r * 1 // 4),
                         (cx + side * r * 3 // 5, head_y - r * 3 // 4), 2)
        pygame.draw.ellipse(surface, shade,
                            (cx + side * r * 1 // 3 - 2, head_y - r * 1 // 12,
                             5, 4))
        pygame.draw.circle(surface, config.COLORS['black'],
                           (cx + side * r * 1 // 8, head_y + r * 2 // 5), 1)
    _eye(surface, cx - r * 1 // 5, head_y - r * 1 // 12, max(1, r // 10))
    _eye(surface, cx + r * 1 // 5, head_y - r * 1 // 12, max(1, r // 10))
    # A ring through the nose, because a bull that walks upright still wants one.
    pygame.draw.arc(surface, config.COLORS['gold'],
                    (cx - r * 1 // 5, head_y + r * 1 // 5, r * 2 // 5,
                     r * 1 // 3), 3.4, 6.0, 2)


def _paint_dragon(surface, palette, frame, cx, cy, r):
    """
    Paint a dragon: a lizard on four clawed legs, with a long neck, a horned
    head, a spined back, a curling tail and two membrane wings.

    @param surface: Surface being painted
    @param palette: Species colours from :data:`CREATURE_PALETTES`
    @param frame: Animation frame index, which beats the wings and breathes fire
    @param cx: Body centre x coordinate
    @param cy: Body centre y coordinate
    @param r: Body radius in pixels
    """
    hide = palette['body']
    shade = _shade(hide, 0.78)
    belly = palette.get('belly', _shade(hide, 1.3))
    spine = palette.get('accent', config.COLORS['orange'])
    membrane = palette.get('wing', _mix(hide, config.COLORS['snow_white'], 0.3))
    flame = palette.get('flame', config.COLORS['orange'])
    ground = cy + r + 3
    stride = 2 if frame % 2 else 0
    # Four clawed legs, the far pair darker, so the bulk of the body sits above
    # the ground rather than being the ground.
    for offset, lean, tone in ((-r * 3 // 4, -stride, shade),
                               (r * 3 // 4, stride, shade),
                               (-r * 2 // 5, stride, hide),
                               (r * 2 // 5, -stride, hide)):
        x = cx + offset
        _limb(surface, tone, x, cy + r // 2, ground - 2, max(3, r // 4), lean)
        # A foot with three toes on it.  Three separate lines would have read as
        # the teeth of a comb rather than as a clawed foot.
        foot_x = x + lean
        pygame.draw.ellipse(surface, tone, (foot_x - max(3, r // 5), ground - 3,
                                            max(6, r * 2 // 5), 4))
        for claw in range(3):
            pygame.draw.line(surface, config.COLORS['snow_white'],
                             (foot_x - max(3, r // 5) + claw * 2 + 1, ground - 1),
                             (foot_x - max(3, r // 5) + claw * 2, ground + 2), 1)
    # Tail: three segments curling up behind, and the curl moves with the frame.
    curl = 3 if frame % 2 else -2
    pygame.draw.lines(surface, hide, False, [
        (cx - r * 2 // 3, cy + r // 4), (cx - r * 6 // 5, cy + r // 2),
        (cx - r * 7 // 5, cy - r // 6 + curl), (cx - r * 5 // 4, cy - r * 2 // 3)],
        max(3, r // 3))
    pygame.draw.polygon(surface, spine, [
        (cx - r * 5 // 4 - 3, cy - r * 2 // 3),
        (cx - r * 5 // 4 + 4, cy - r * 2 // 3 - 1),
        (cx - r * 5 // 4, cy - r)])
    # Body, low and long, with the pale belly showing underneath it.
    _blob(surface, hide, cx, cy + r // 8, r, r * 3 // 5)
    _blob(surface, belly, cx + r // 8, cy + r * 2 // 5, r * 3 // 5, r * 1 // 5)
    for band in range(3):
        pygame.draw.line(surface, _shade(belly, 0.86),
                         (cx - r // 3 + band * r // 4, cy + r * 1 // 5),
                         (cx - r // 3 + band * r // 4, cy + r * 1 // 2), 1)
    # Spines down the back, from the tail root to the neck.
    for step in range(5):
        x = cx - r + r * step // 3
        y = cy - r * 1 // 4
        pygame.draw.polygon(surface, spine, [(x - 2, y + 2), (x + 2, y + 2),
                                             (x, y - r * 1 // 3)])
    # Wings off the shoulders, beating between a raised and a lowered sky.  The
    # raised wing is kept inside the surface: the gallop frame lifts the whole
    # animal two pixels, and a wing that needed those pixels was drawn cut off.
    lift = r + 1 if frame % 2 else r - 3
    _membrane_wing(surface, _shade(membrane, 0.84), (cx - r // 6, cy - r // 3),
                   r + 3, lift, 3, -1)
    _membrane_wing(surface, membrane, (cx + r // 5, cy - r // 4), r + 6,
                   lift + 2, 4, 1)
    # Neck arcing up out of the front of the body, then the horned head.  The
    # head sits a hand's breadth inside the right edge so the snout, and the fire
    # that comes out of it, are drawn rather than sliced off.
    pygame.draw.lines(surface, hide, False, [
        (cx + r * 2 // 3, cy), (cx + r * 5 // 6, cy - r * 2 // 3),
        (cx + r * 3 // 4, cy - r)], max(3, r // 3))
    head_x = cx + r * 3 // 4
    head_y = cy - r - r // 8
    _blob(surface, hide, head_x, head_y, r * 11 // 25, r * 17 // 50)
    pygame.draw.polygon(surface, hide, [
        (head_x + r * 1 // 12, head_y - r * 1 // 8),
        (head_x + r * 1 // 2, head_y - r * 1 // 12),
        (head_x + r * 1 // 12, head_y + r * 1 // 12)])
    # The jaw drops on one frame and shuts on the next, with fire in between: a
    # dragon that cannot breathe fire is only an iguana.
    drop = 3 if frame % 2 else 1
    pygame.draw.polygon(surface, shade, [
        (head_x, head_y + r * 1 // 12),
        (head_x + r * 1 // 2, head_y + r * 1 // 12 + drop),
        (head_x, head_y + r * 1 // 5 + drop)])
    if frame % 2:
        tip_x = head_x + r * 1 // 3
        tip_y = head_y + r * 1 // 6
        pygame.draw.polygon(surface, flame, [(tip_x, tip_y - 2),
                                             (tip_x + r * 3 // 5, tip_y + 1),
                                             (tip_x, tip_y + 3)])
        pygame.draw.polygon(surface, config.COLORS['sun_yellow'],
                            [(tip_x, tip_y - 1),
                             (tip_x + r * 1 // 3, tip_y + 1),
                             (tip_x, tip_y + 2)])
    for side in (-1, 1):
        pygame.draw.polygon(surface, shade, [
            (head_x - r * 1 // 8, head_y - r * 1 // 5),
            (head_x - r * 1 // 2, head_y - r * 2 // 3),
            (head_x + r * 1 // 8, head_y - r * 1 // 4)])
    _eye(surface, head_x + r * 1 // 8, head_y - r * 1 // 12, max(1, r // 8), 1)
    pygame.draw.circle(surface, flame,
                       (head_x + r * 1 // 8 + 1, head_y - r * 1 // 12), 1)


def _paint_griffin(surface, palette, frame, cx, cy, r):
    """
    Paint a griffin: a lion's haunch and tail behind, an eagle's breast, wings,
    head and hooked beak in front.

    @param surface: Surface being painted
    @param palette: Species colours from :data:`CREATURE_PALETTES`
    @param frame: Animation frame index, which beats the wings
    @param cx: Body centre x coordinate
    @param cy: Body centre y coordinate
    @param r: Body radius in pixels
    """
    fur = palette['body']
    shade = _shade(fur, 0.8)
    feather = palette.get('feather', palette['accent'])
    beak = palette.get('beak', config.COLORS['sun_yellow'])
    talon = palette.get('talon', _shade(fur, 0.6))
    ground = cy + r + 3
    stride = 2 if frame % 2 else 0
    # Lion hind legs with paw pads, and a tufted tail lifted off the ground the
    # way a cat holds its tail when it is pleased with itself.
    for side in (-1, 1):
        x = cx - r * 2 // 5 + side * r * 2 // 5
        _limb(surface, shade if side < 0 else fur, x, cy + r // 3, ground - 2,
              max(3, r // 4), stride * side)
        pygame.draw.ellipse(surface, _shade(fur, 0.66),
                            (x + stride * side - 3, ground - 3, 8, 4))
    sway = 4 if frame % 2 else 2
    pygame.draw.lines(surface, fur, False, [
        (cx - r * 3 // 4, cy), (cx - r * 9 // 8, cy - r * 1 // 3),
        (cx - r * 5 // 4, cy - r * 2 // 3 - sway)], 3)
    pygame.draw.circle(surface, shade, (cx - r * 5 // 4, cy - r * 2 // 3 - sway),
                       max(2, r // 6))
    # The lion's haunch and the eagle's feathered breast in one body.  The join is
    # the whole idea of the animal, so it is drawn rather than blended away.
    _blob(surface, fur, cx - r * 1 // 4, cy + r // 8, r * 3 // 4, r * 11 // 25)
    _blob(surface, feather, cx + r * 1 // 3, cy, r * 1 // 2, r * 3 // 5)
    _blob(surface, _mix(feather, config.COLORS['snow_white'], 0.4),
          cx + r * 1 // 3, cy + r * 1 // 5, r * 1 // 3, r * 1 // 5)
    # Eagle forelegs: thin, scaled, ending in a hooked talon instead of a paw.
    for side in (-1, 1):
        x = cx + r * 1 // 3 + side * r * 1 // 4
        _limb(surface, beak, x, cy + r * 1 // 3, ground - 4, 2, stride * side)
        for claw in range(3):
            pygame.draw.line(surface, talon, (x + stride * side, ground - 4),
                             (x + stride * side - 3 + claw * 3, ground + 1), 2)
    # Wings where the shoulders are: up on one frame, back on the next.  The
    # raised position is bounded by the top of the sprite, not by ambition.
    lift = r + 2 if frame % 2 else r - 2
    _feather_wing(surface, _shade(feather, 0.84), (cx + r * 1 // 8,
                                                   cy - r * 1 // 3),
                  r + 2, lift, 4, -1)
    _feather_wing(surface, feather, (cx + r * 1 // 4, cy - r * 1 // 4), r + 6,
                  lift + 1, 5, -1)
    # The eagle's head, a crown of ear tufts, and a beak hooked at the end.
    head_x = cx + r * 3 // 4
    head_y = cy - r * 5 // 6
    _blob(surface, feather, head_x, head_y, r * 13 // 50, r * 13 // 50)
    for side in (-1, 1):
        pygame.draw.polygon(surface, feather, [
            (head_x - r * 1 // 5, head_y - r * 1 // 4),
            (head_x - r * 1 // 12, head_y - r * 3 // 5),
            (head_x + r * 1 // 6, head_y - r * 1 // 4)])
    pygame.draw.polygon(surface, beak, [
        (head_x + r * 1 // 8, head_y - r * 1 // 8),
        (head_x + r * 17 // 25, head_y - r * 1 // 25),
        (head_x + r * 13 // 25, head_y + r * 1 // 12),
        (head_x + r * 1 // 8, head_y + r * 1 // 12)])
    pygame.draw.polygon(surface, _shade(beak, 0.78), [
        (head_x + r * 17 // 25, head_y - r * 1 // 25),
        (head_x + r * 11 // 25, head_y + r * 1 // 8),
        (head_x + r * 13 // 25, head_y + r * 1 // 12)])
    pygame.draw.polygon(surface, _shade(beak, 0.9), [
        (head_x + r * 1 // 8, head_y + r * 1 // 12),
        (head_x + r * 3 // 5, head_y + r * 1 // 8),
        (head_x + r * 1 // 8, head_y + r * 1 // 5)])
    _eye(surface, head_x + r * 1 // 12, head_y - r * 1 // 12, max(1, r // 8), 1)
    pygame.draw.circle(surface, config.COLORS['black'],
                       (head_x + r * 1 // 12 + 1, head_y - r * 1 // 12), 1)


def _paint_phoenix(surface, palette, frame, cx, cy, r):
    """
    Paint a phoenix: a bird wreathed in flame, with a long flame tail, a crest
    of fire feathers and wings whose feathers are licks of fire.

    @param surface: Surface being painted
    @param palette: Species colours from :data:`CREATURE_PALETTES`
    @param frame: Animation frame index, which flares the flame and beats wings
    @param cx: Body centre x coordinate
    @param cy: Body centre y coordinate
    @param r: Body radius in pixels
    """
    plumage = palette['body']
    gold = palette['accent']
    ember = palette.get('flame', config.COLORS['orange'])
    beak = palette.get('beak', config.COLORS['sun_yellow'])
    ground = cy + r + 3
    # The fire is drawn before the bird, so the bird stands inside the glow
    # rather than in front of a disc of it.  The licks are kept short and few: a
    # sunburst the width of the sprite swallows the animal it is supposed to be
    # burning, and a phoenix you cannot see is only a bonfire.
    flare = 2 if frame % 2 else 0
    pygame.draw.circle(surface, _with_alpha(ember, 34), (cx, cy - r * 1 // 10),
                       r + 5 + flare)
    pygame.draw.circle(surface, _with_alpha(gold, 46), (cx, cy - r * 1 // 10),
                       r * 4 // 5)
    for lick in range(5):
        angle = -math.pi / 2 + (lick - 2) * 0.62
        reach = r * 6 // 5 + flare + (2 if lick % 2 else 0)
        base = r * 1 // 3
        pygame.draw.polygon(surface, _with_alpha(ember, 150), [
            (cx + int(math.cos(angle - 0.22) * base),
             cy - r * 1 // 10 + int(math.sin(angle - 0.22) * base)),
            (cx + int(math.cos(angle) * reach),
             cy - r * 1 // 10 + int(math.sin(angle) * reach)),
            (cx + int(math.cos(angle + 0.22) * base),
             cy - r * 1 // 10 + int(math.sin(angle + 0.22) * base))])
    # A tail of three long flame feathers streaming behind and below.
    stream = 3 if frame % 2 else -2
    for feather in range(3):
        droop = r * (2 + feather) // 5
        pygame.draw.polygon(surface, (ember, gold, ember)[feather % 3], [
            (cx - r * 1 // 3, cy + r * 1 // 6),
            (cx - r * 6 // 5 - feather * 2, cy + droop + stream),
            (cx - r * 1 // 3, cy + r * 1 // 3 + feather * 2)])
    # Two thin legs, and the body of a bird sitting on them.
    for side in (-1, 1):
        x = cx + side * r * 1 // 5
        _limb(surface, beak, x, cy + r * 1 // 2, ground - 3, 2)
        for claw in range(3):
            pygame.draw.line(surface, beak, (x, ground - 3),
                             (x - 2 + claw * 2, ground), 1)
    _blob(surface, plumage, cx, cy + r * 1 // 8, r * 3 // 5, r * 11 // 25)
    _blob(surface, _mix(plumage, gold, 0.6), cx + r * 1 // 6, cy + r * 1 // 4,
          r * 1 // 3, r * 1 // 6)
    # Wings raised the way a bird rising holds them, each a fan of flame.  The
    # flame is allowed to glow past the bird but the wing itself is not allowed
    # past the surface, or the phoenix arrives with its wings chopped off.
    lift = r + 2 if frame % 2 else r - 2
    _feather_wing(surface, _shade(ember, 0.9), (cx - r * 1 // 8,
                                                cy - r * 1 // 4),
                  r + 1, lift, 4, -1)
    _feather_wing(surface, gold, (cx + r * 1 // 8, cy - r * 1 // 4), r + 4,
                  lift + 1, 5, 1)
    # Head with a crest of three fire plumes, and a short curved beak.
    head_x = cx + r * 1 // 4
    head_y = cy - r * 3 // 4
    _blob(surface, plumage, head_x, head_y, r * 11 // 50, r * 11 // 50)
    for plume in range(3):
        reach = r * (3 + plume) // 5
        pygame.draw.polygon(surface, (gold, ember, gold)[plume % 3], [
            (head_x - r * 1 // 12, head_y - r * 1 // 5),
            (head_x - r * 1 // 4 - plume * 2, head_y - reach),
            (head_x + r * 1 // 12, head_y - r * 1 // 6)])
    pygame.draw.polygon(surface, beak, [
        (head_x + r * 1 // 12, head_y - r * 1 // 12),
        (head_x + r * 17 // 50, head_y + r * 1 // 25),
        (head_x + r * 1 // 12, head_y + r * 1 // 8)])
    _eye(surface, head_x + r * 1 // 25, head_y - r * 1 // 25, max(1, r // 9), 1)
    # Embers drifting off the wings, on the frame that the fire flares.
    if frame % 2:
        for spark in range(4):
            angle = math.tau * (spark + 0.5) / 4.0
            pygame.draw.circle(surface, _with_alpha(gold, 200),
                               (cx + int(math.cos(angle) * (r + 7)),
                                cy - r // 6 + int(math.sin(angle) * (r + 5))), 1)


def _paint_kraken(surface, palette, frame, cx, cy, r):
    """
    Paint a kraken: a bulbous mantle with two great eyes, and tentacles with
    suckers along them, waving in water that is not there.

    @param surface: Surface being painted
    @param palette: Species colours from :data:`CREATURE_PALETTES`
    @param frame: Animation frame index, which swims the tentacles
    @param cx: Body centre x coordinate
    @param cy: Body centre y coordinate
    @param r: Body radius in pixels
    """
    skin = palette['body']
    shade = _shade(skin, 0.8)
    pale = palette.get('sucker', palette['accent'])
    eye_tone = palette.get('eye', config.COLORS['sun_yellow'])
    # Tentacles go down first, so the mantle covers where they join it and the
    # join reads as one animal rather than as eight things glued to a ball.
    crown = cy + r * 1 // 4
    for arm in range(6):
        # Six arms hanging from under the mantle.  They reach further down than
        # out, which is the whole difference between a cephalopod and a spider:
        # legs that splay sideways are a spider's, arms that dangle are a squid's.
        offset = arm - 2.5
        lean = offset / 2.5
        wave = 0.34 if (frame + arm) % 2 else -0.26
        sway = lean * 0.62 + wave * 0.5
        length = r * (1.42 - 0.16 * abs(lean))
        root_x = cx + int(offset * r * 1 // 6)
        mid_x = root_x + int(sway * length * 0.5)
        mid_y = crown + int(length * 0.55)
        tip_x = root_x + int(sway * length)
        tip_y = crown + int(length * 0.82)
        pygame.draw.lines(surface, shade if arm % 2 else skin, False,
                          [(root_x, crown), (mid_x, mid_y), (tip_x, tip_y)],
                          max(2, r * 1 // 5 - abs(int(lean)) // 2))
        pygame.draw.lines(surface, _shade(skin, 1.12), False,
                          [(root_x, crown), (mid_x, mid_y)],
                          max(1, r * 1 // 8))
        pygame.draw.circle(surface, _shade(skin, 1.12), (tip_x, tip_y),
                           max(1, r * 1 // 9))
        for sucker in range(3):
            ratio = (sucker + 1) / 4.0
            pygame.draw.circle(surface, pale,
                               (int(root_x + (tip_x - root_x) * ratio),
                                int(crown + (tip_y - crown) * ratio)),
                               max(1, r // 14))
    # The mantle: a heavy head, pointed at the crown, with a pale underside.
    _blob(surface, skin, cx, cy - r * 1 // 8, r * 4 // 5, r * 3 // 4)
    pygame.draw.polygon(surface, skin, [
        (cx - r * 1 // 2, cy - r * 3 // 5), (cx + r * 1 // 2, cy - r * 3 // 5),
        (cx, cy - r - r // 3)])
    _blob(surface, _mix(skin, pale, 0.45), cx, cy + r * 1 // 4, r * 1 // 2,
          r * 1 // 4)
    for bump in range(4):
        pygame.draw.circle(surface, _shade(skin, 1.16),
                           (cx - r * 1 // 2 + bump * r * 1 // 4,
                            cy - r * 3 // 5 + (bump % 2) * 3), max(1, r // 12))
    # Two eyes the size of a saucer with a slit pupil in them, and a brow over
    # each, because a cephalopod is clever and its face should say so.
    for side in (-1, 1):
        eye_x = cx + side * r * 11 // 50
        eye_y = cy - r * 1 // 8
        _blob(surface, eye_tone, eye_x, eye_y, r * 13 // 100, r * 11 // 100)
        pygame.draw.ellipse(surface, config.COLORS['black'],
                            (eye_x - r * 1 // 16, eye_y - r * 1 // 12,
                             max(2, r * 1 // 8), max(3, r * 1 // 5)))
        pygame.draw.circle(surface, _with_alpha(config.COLORS['white'], 220),
                           (eye_x - r * 1 // 12, eye_y - r * 1 // 8), 1)
        pygame.draw.line(surface, shade,
                         (eye_x - r * 1 // 6, eye_y - r * 1 // 5),
                         (eye_x + r * 1 // 6, eye_y - r * 2 // 5), 2)
    # The beak, showing between the tentacle roots the way it does on a real one.
    pygame.draw.polygon(surface, config.COLORS['snow_white'], [
        (cx - r * 1 // 12, cy + r * 1 // 4), (cx + r * 1 // 12, cy + r * 1 // 4),
        (cx, cy + r * 11 // 25)])


def _paint_rabbit(surface, palette, frame, cx, cy, r):
    """
    Paint a rabbit: a rounded haunch, a small wedge head, a cotton tail and two
    ears as long as its own body.

    @param surface: Surface being painted
    @param palette: Species colours from :data:`CREATURE_PALETTES`
    @param frame: Animation frame index, which hops and twitches the ears
    @param cx: Body centre x coordinate
    @param cy: Body centre y coordinate
    @param r: Body radius in pixels
    """
    fur = palette['body']
    shade = _shade(fur, 0.86)
    inner = palette['detail']
    paw = palette.get('paw', _shade(fur, 0.94))
    ground = cy + r + 3
    hop = 2 if frame % 2 else 0
    # The haunch is the biggest thing about a rabbit, and the foot is longer than
    # the leg that comes out of it.
    _blob(surface, fur, cx - r * 1 // 5, cy + r * 1 // 5, r * 3 // 5, r * 11 // 25)
    pygame.draw.ellipse(surface, paw, (cx - r * 4 // 5, ground - 4 - hop,
                                       r * 6 // 5, 5))
    _limb(surface, shade, cx + r * 1 // 4, cy + r * 1 // 3, ground - 2 - hop, 3)
    pygame.draw.ellipse(surface, paw, (cx + r * 1 // 4 - 2, ground - 3 - hop,
                                       r * 2 // 5, 4))
    # A cotton tail on the back, and the pale chest sloping down to the feet.
    pygame.draw.circle(surface, config.COLORS['snow_white'],
                       (cx - r * 4 // 5, cy + r * 1 // 8), max(2, r * 1 // 4))
    _blob(surface, _mix(fur, config.COLORS['snow_white'], 0.3),
          cx - r * 1 // 5, cy - r * 1 // 8, r * 1 // 2, r * 1 // 3)
    # The head, small and wedge-shaped, with a nose that twitches.  It sits low
    # enough that the ears above it, which are the tall thing about a rabbit, fit.
    head_x = cx + r * 1 // 2
    head_y = cy - r * 5 // 12 - hop
    _blob(surface, fur, head_x, head_y, r * 13 // 50, r * 11 // 50)
    pygame.draw.polygon(surface, fur, [
        (head_x + r * 1 // 8, head_y - r * 1 // 12),
        (head_x + r * 13 // 25, head_y + r * 1 // 25),
        (head_x + r * 1 // 8, head_y + r * 1 // 6)])
    pygame.draw.circle(surface, config.COLORS['pink'],
                       (head_x + r * 11 // 25, head_y + r * 1 // 25), 1)
    # Two ears, tall as the rabbit itself, one flicking on the hop frame.  They
    # are set apart from each other and the pink inside is narrower than the fur
    # around it: two ears drawn on the same line with a pink slab in each merge
    # into one wide pink thing, which is the one shape a rabbit never is.
    for index, side in enumerate((-1, 1)):
        lean = -3 if (frame % 2 and index == 0) else side * 2
        base_x = head_x + side * r * 1 // 5
        base_y = head_y - r * 1 // 5
        tip_x = base_x + lean
        tip_y = base_y - r * 9 // 8
        ear_left = min(base_x, tip_x) - max(2, r * 1 // 7)
        ear_width = max(4, r * 1 // 3) + abs(base_x - tip_x)
        ear_height = base_y - tip_y + max(2, r * 1 // 7)
        pygame.draw.ellipse(surface, fur, (ear_left, tip_y, ear_width,
                                           ear_height))
        pygame.draw.ellipse(surface, inner, (ear_left + 2, tip_y + 4,
                                             max(1, ear_width - 4),
                                             ear_height - 7))
        pygame.draw.line(surface, shade, (ear_left, tip_y + ear_height - 3),
                         (ear_left + ear_width, tip_y + ear_height - 3), 1)
    _eye(surface, head_x + r * 1 // 12, head_y - r * 1 // 25, max(1, r // 9), 1)
    # Whiskers, because a rabbit's face without them is a blank one.
    for side in (-1, 1):
        pygame.draw.line(surface, _shade(fur, 1.2),
                         (head_x + r * 1 // 4, head_y + r * 1 // 12),
                         (head_x + r * 1 // 4 + side * r * 1 // 3,
                          head_y + r * 1 // 12 + side * 2), 1)


def _paint_fox(surface, palette, frame, cx, cy, r):
    """
    Paint a fox: a slim dog on black socks, with a brush tail, pointed ears and
    a narrow muzzle.

    @param surface: Surface being painted
    @param palette: Species colours from :data:`CREATURE_PALETTES`
    @param frame: Animation frame index, which swishes the tail
    @param cx: Body centre x coordinate
    @param cy: Body centre y coordinate
    @param r: Body radius in pixels
    """
    coat = palette['body']
    shade = _shade(coat, 0.82)
    cream = palette['accent']
    sock = palette.get('sock', config.COLORS['shadow'])
    ground = cy + r + 3
    stride = 2 if frame % 2 else 0
    # Four slim legs, each ending in the black stocking that runs up to the ankle.
    for offset, lean, tone in ((-r * 3 // 4, -stride, shade),
                               (r * 3 // 4, stride, shade),
                               (-r * 1 // 4, stride, coat),
                               (r * 1 // 2, -stride, coat)):
        x = cx + offset
        _limb(surface, tone, x, cy + r * 1 // 3, ground - 3, 3, lean)
        pygame.draw.rect(surface, sock, (x + lean - 1, ground - 4, 4, 5))
    # The brush: bigger than the fox's own head, tipped in white, swishing.  It
    # reaches to the edge of the sprite and no further, because a brush that is
    # drawn past the edge is a stump.
    swish = 4 if frame % 2 else -3
    brush_x = cx - r * 5 // 4
    brush_y = cy + swish // 2
    pygame.draw.polygon(surface, coat, [
        (cx - r * 2 // 3, cy), (brush_x - 1, cy - r * 1 // 3 + swish),
        (brush_x, cy + r * 1 // 3 + swish // 2),
        (cx - r * 1 // 2, cy + r * 1 // 3)])
    pygame.draw.circle(surface, cream, (brush_x, brush_y),
                       max(2, r * 1 // 5))
    # A lean body with a cream chest, then the neck up to a wedge of a head.
    _blob(surface, coat, cx, cy + r * 1 // 8, r * 4 // 5, r * 11 // 25)
    _blob(surface, cream, cx + r * 1 // 4, cy + r * 1 // 4, r * 1 // 3,
          r * 11 // 50)
    head_x = cx + r * 3 // 4
    head_y = cy - r * 3 // 5
    _blob(surface, coat, head_x, head_y, r * 13 // 50, r * 12 // 50)
    pygame.draw.polygon(surface, cream, [
        (head_x + r * 1 // 12, head_y - r * 1 // 25),
        (head_x + r * 3 // 5, head_y + r * 1 // 12),
        (head_x + r * 1 // 12, head_y + r * 11 // 50)])
    pygame.draw.circle(surface, config.COLORS['black'],
                       (head_x + r * 3 // 5, head_y + r * 1 // 12), 1)
    # Ears like two triangles, with the black mask across a fox's cheeks.
    for side in (-1, 1):
        base_x = head_x + side * r * 1 // 5
        pygame.draw.polygon(surface, coat, [
            (base_x - r * 1 // 8, head_y - r * 1 // 5),
            (base_x + side * r * 1 // 12, head_y - r * 3 // 5),
            (base_x + r * 1 // 6, head_y - r * 1 // 6)])
        pygame.draw.polygon(surface, sock, [
            (base_x - r * 1 // 16, head_y - r * 1 // 5),
            (base_x + side * r * 1 // 16, head_y - r * 1 // 2),
            (base_x + r * 1 // 8, head_y - r * 1 // 6)])
    _eye(surface, head_x + r * 1 // 12, head_y - r * 1 // 25, max(1, r // 9), 1)


def _paint_bird(surface, palette, frame, cx, cy, r):
    """
    Paint a bird: a plump body on two thin legs, a round head, a conical beak,
    a folded wing and a fan of tail feathers.

    @param surface: Surface being painted
    @param palette: Species colours from :data:`CREATURE_PALETTES`
    @param frame: Animation frame index, which opens the wing a little
    @param cx: Body centre x coordinate
    @param cy: Body centre y coordinate
    @param r: Body radius in pixels
    """
    feather = palette['body']
    shade = _shade(feather, 0.8)
    belly = palette.get('belly', _mix(feather, config.COLORS['snow_white'], 0.5))
    beak = palette['accent']
    ground = cy + r + 3
    hop = 2 if frame % 2 else 0
    # Two spindly legs with three toes each, the way a bird's feet actually are.
    for side in (-1, 1):
        x = cx + side * r * 1 // 5
        _limb(surface, beak, x, cy + r * 2 // 5, ground - 3 - hop, 2)
        for toe in range(3):
            pygame.draw.line(surface, beak, (x, ground - 3 - hop),
                             (x - 3 + toe * 3, ground - hop), 1)
    # Tail feathers fanned out behind, lifted a little on the hop frame.
    lift = -2 if frame % 2 else 1
    for feather_index in range(3):
        spread = (feather_index - 1) * r * 1 // 8
        pygame.draw.polygon(surface, shade, [
            (cx - r * 1 // 3, cy),
            (cx - r * 4 // 3, cy + spread + lift),
            (cx - r * 1 // 3, cy + r * 1 // 4)])
    # A body wider at the bottom than at the top, which is how a plump bird sits,
    # and a pale breast on the front of it.
    _blob(surface, feather, cx, cy + r * 1 // 10, r * 3 // 5, r * 13 // 25)
    _blob(surface, belly, cx + r * 1 // 6, cy + r * 1 // 4, r * 11 // 50,
          r * 17 // 100)
    # The folded wing, which opens a fraction on the second frame so the sprite
    # is not a still image that happens to travel up and down.
    wing = _shade(feather, 1.12) if frame % 2 else shade
    _blob(surface, wing, cx - r * 1 // 8, cy + r * 1 // 12, r * 11 // 50,
          r * 13 // 50)
    for tip in range(3):
        pygame.draw.line(surface, _shade(feather, 0.66),
                         (cx - r * 1 // 4 + tip * 2, cy + r * 1 // 8),
                         (cx - r * 1 // 3 + tip * 2, cy + r * 1 // 3), 1)
    # Head, crest and conical beak.
    head_x = cx + r * 11 // 50
    head_y = cy - r * 3 // 4 - hop
    _blob(surface, feather, head_x, head_y, r * 11 // 50, r * 11 // 50)
    for crest in range(3):
        pygame.draw.line(surface, shade,
                         (head_x - r * 1 // 12, head_y - r * 1 // 5),
                         (head_x - r * 1 // 6 - crest * 2,
                          head_y - r * 1 // 3 - crest), 2)
    pygame.draw.polygon(surface, beak, [
        (head_x + r * 1 // 8, head_y - r * 1 // 25),
        (head_x + r * 17 // 50, head_y + r * 1 // 25),
        (head_x + r * 1 // 8, head_y + r * 1 // 8)])
    _eye(surface, head_x + r * 1 // 25, head_y - r * 1 // 25, max(1, r // 9), 1)


def _paint_generic(surface, palette, frame, cx, cy, r):
    """
    Paint the stand-in for a species the roster does not know yet.

    It is deliberately a small four-legged critter with round ears rather than an
    abstract blob: a player who meets an unknown species should still read it as
    an animal that lives somewhere, and the shape of a rodent is the cheapest one
    that says so.

    @param surface: Surface being painted
    @param palette: Species colours from :data:`CREATURE_PALETTES`
    @param frame: Animation frame index
    @param cx: Body centre x coordinate
    @param cy: Body centre y coordinate
    @param r: Body radius in pixels
    """
    fur = palette['body']
    shade = _shade(fur, 0.8)
    pale = palette.get('detail', _mix(fur, config.COLORS['snow_white'], 0.4))
    ground = cy + r + 3
    stride = 2 if frame % 2 else 0
    for offset, lean, tone in ((-r * 2 // 3, -stride, shade),
                               (r * 2 // 3, stride, shade),
                               (-r * 1 // 4, stride, fur),
                               (r * 1 // 2, -stride, fur)):
        x = cx + offset
        _limb(surface, tone, x, cy + r * 1 // 3, ground - 2, 3, lean)
        pygame.draw.ellipse(surface, _shade(fur, 0.64),
                            (x + lean - 3, ground - 3, 7, 4))
    pygame.draw.lines(surface, shade, False, [
        (cx - r * 3 // 4, cy + r * 1 // 8), (cx - r * 6 // 5, cy - r * 1 // 4),
        (cx - r * 6 // 5 + (2 if frame % 2 else -2), cy - r * 1 // 2)], 2)
    _blob(surface, fur, cx, cy + r * 1 // 8, r * 4 // 5, r * 11 // 25)
    _blob(surface, pale, cx + r * 1 // 6, cy + r * 1 // 4, r * 1 // 3, r * 1 // 6)
    head_x = cx + r * 2 // 3
    head_y = cy - r * 1 // 2
    _blob(surface, fur, head_x, head_y, r * 13 // 50, r * 12 // 50)
    for side in (-1, 1):
        pygame.draw.circle(surface, fur,
                           (head_x + side * r * 1 // 5, head_y - r * 11 // 50),
                           max(2, r * 1 // 6))
        pygame.draw.circle(surface, config.COLORS['pink'],
                           (head_x + side * r * 1 // 5, head_y - r * 11 // 50),
                           max(1, r * 1 // 12))
    pygame.draw.polygon(surface, _shade(fur, 1.1), [
        (head_x + r * 1 // 8, head_y),
        (head_x + r * 17 // 50, head_y + r * 1 // 12),
        (head_x + r * 1 // 8, head_y + r * 1 // 6)])
    pygame.draw.circle(surface, config.COLORS['pink'],
                       (head_x + r * 15 // 50, head_y + r * 1 // 12), 1)
    _eye(surface, head_x + r * 1 // 12, head_y - r * 1 // 25, max(1, r // 9), 1)


#: One painter per species.  What a creature is called decides what it is drawn
#: as, rather than deciding only which tint of the same blob it is tinted.
CREATURE_PAINTERS = {
    "unicorn": _paint_unicorn,
    "pegasus": _paint_pegasus,
    "fairy": _paint_fairy,
    "goblin": _paint_goblin,
    "minotaur": _paint_minotaur,
    "dragon": _paint_dragon,
    "griffin": _paint_griffin,
    "phoenix": _paint_phoenix,
    "kraken": _paint_kraken,
    "rabbit": _paint_rabbit,
    "fox": _paint_fox,
    "bird": _paint_bird,
    "generic": _paint_generic,
}


def paint_creature(surface, species: str, frame: int, cx: int, cy: int,
                   radius: int) -> bool:
    """
    Paint one species of creature, each with the anatomy its name promises.

    The painter is looked up by species, so a unicorn is a horse with a horn, a
    pegasus is a horse with wings, a griffin is half lion and half eagle, and a
    kraken is a head with tentacles on it - rather than all of them being the same
    round body with a different colour of paint on it.

    @param surface: Surface being painted
    @param species: Species key of :data:`CREATURE_PALETTES`
    @param frame: Animation frame index
    @param cx: Body centre x coordinate
    @param cy: Body centre y coordinate
    @param radius: Body radius in pixels
    @returns True when a painter was found, False for an unknown species
    """
    painter = CREATURE_PAINTERS.get(str(species or "").lower())
    if painter is None:
        return False
    palette = CREATURE_PALETTES.get(str(species).lower(),
                                    CREATURE_PALETTES["generic"])
    painter(surface, palette, max(0, int(frame)), int(cx), int(cy),
            max(4, int(radius)))
    return True


def create_creature_sprite(creature_type: str, frame: int = 0,
                           size=config.CREATURE_SIZE) -> pygame.Surface:
    """
    Generate a creature sprite by species in an animation frame.

    Prefers ``assets/images/creature_spritesheet.png`` (rows of 48x48 frames as
    described in the plan). When that sheet is absent the species is painted by
    its own painter in :data:`CREATURE_PAINTERS`; an unknown species falls back to
    a neutral rodent-like critter instead of raising.

    @param creature_type: Species name such as ``"unicorn"`` or ``"fox"``
    @param frame: Animation frame index (idle bob / wing flap)
    @param size: ``(width, height)`` of the sprite
    @returns Surface containing the rendered creature
    """
    width, height = max(12, int(size[0])), max(12, int(size[1]))
    creature_type = str(creature_type or "").lower()
    frame = max(0, int(frame))

    def paint():
        surface = _new_surface((width, height))
        species = list(CREATURE_PALETTES.keys())
        index = species.index(creature_type) if creature_type in species else -1
        if index >= 0:
            sheet_art = _sheet_backed(config.CREATURE_SPRITESHEET,
                                      index * 4 + frame % 4, (48, 48),
                                      (width, height), columns=4)
            if sheet_art is not None:
                surface.blit(sheet_art, (0, 0))
                return surface
        resolved = creature_type if index >= 0 else "generic"
        bounce = int(round(math.sin(frame * 0.7) * max(1.0, height * 0.05)))
        cx, cy = width // 2, height // 2 + 2 - bounce
        # Sized so that the widest thing a painter draws - a wing, a brush tail, a
        # neck stretched out to bite - still lands inside the sprite box.  The old
        # third-of-the-sprite radius was fine for a round blob and left nothing over
        # for the limbs, so the creatures with the most character were the ones
        # getting their wings cut off at the edge of their own surface.
        radius = max(4, min(width, height) * 13 // 48)
        _soft_shadow(surface, (cx - radius, cy + radius - 2, radius * 2, 5),
                     alpha=80)
        # The shadow is laid on the ground the creature stands on, which each
        # painter works out for itself: a kraken has no feet to put one under.
        paint_creature(surface, resolved, frame, cx, cy, radius)
        return surface

    return _cached_render(cache_key('creature', creature_type, frame, size), paint)


def create_creature_hint_sprite(radius: int = 14) -> pygame.Surface:
    """
    Generate the pulsing "something hides here" marker drawn over an object.

    @param radius: Marker radius in pixels
    @returns Surface with concentric gold rings and a white spark
    """
    radius = max(6, int(radius))
    diameter = radius * 2

    def paint():
        surface = _new_surface((diameter, diameter))
        centre = (radius, radius)
        for ring in range(3, 0, -1):
            pygame.draw.circle(surface,
                               _with_alpha(config.COLORS['gold'], 40 * ring),
                               centre, max(2, radius - ring + 1), 2)
        pygame.draw.circle(surface, _with_alpha(config.COLORS['gold'], 60),
                           centre, max(2, radius - 4))
        pygame.draw.line(surface, config.COLORS['white'],
                         (centre[0] - 3, centre[1]), (centre[0] + 3, centre[1]), 1)
        pygame.draw.line(surface, config.COLORS['white'],
                         (centre[0], centre[1] - 3), (centre[0], centre[1] + 3), 1)
        return surface

    return _cached_render(cache_key('hint', radius), paint)


def create_gradient_background(size, top_color=None, bottom_color=None,
                               vignette: bool = True) -> pygame.Surface:
    """
    Generate a vertical gradient backdrop for the menu screens.

    @param size: ``(width, height)`` of the backdrop
    @param top_color: Colour at the top edge; defaults to ``sky_blue``
    @param bottom_color: Colour at the bottom edge; defaults to ``forest_green``
    @param vignette: Darken the edges for a storybook frame effect
    @returns Opaque surface holding the gradient
    """
    width, height = max(2, int(size[0])), max(2, int(size[1]))
    top_color = tuple(top_color or config.COLORS['sky_blue'])
    bottom_color = tuple(bottom_color or config.COLORS['forest_green'])
    vignette = bool(vignette)

    def paint():
        surface = pygame.Surface((width, height))
        surface.fill(top_color)
        steps = max(1, height - 1)
        for y in range(height):
            ratio = y / steps
            pygame.draw.line(surface, _mix(top_color, bottom_color, ratio),
                             (0, y), (width, y))
        if not vignette:
            return surface
        overlay = _new_surface((width, height))
        frame = pygame.Rect(0, 0, width, height)
        for index in range(6, 0, -1):
            pygame.draw.rect(overlay, _with_alpha(config.COLORS['shadow'], 10),
                             frame.inflate(-index * width // 22,
                                           -index * height // 22),
                             border_radius=40)
        surface.blit(overlay, (0, 0))
        return surface

    return _cached_render(cache_key('gradient', size, top_color, bottom_color,
                                    vignette), paint)


def _fit_width(text_surface, max_width: int):
    """
    Scale *text_surface* down (uniformly) until it fits inside *max_width*.

    @param text_surface: Rendered text surface
    @param max_width: Available width in pixels
    @returns The same surface when it fits, otherwise a smoothly scaled copy
    """
    max_width = max(1, int(max_width))
    if text_surface.get_width() <= max_width:
        return text_surface
    ratio = max_width / float(text_surface.get_width())
    return pygame.transform.smoothscale(
        text_surface,
        (max_width, max(1, int(text_surface.get_height() * ratio))))


def _button_theme(state: str):
    """
    Return ``(fill, border)`` colours for a button in *state*.

    @param state: ``normal``, ``hover``, ``pressed``, ``disabled``,
        ``selected`` or ``listening``
    @returns Tuple of two RGB tuples
    """
    fill = config.COLORS['ui_panel']
    border = config.COLORS['ui_border']
    if state in ("hover", "selected"):
        return config.COLORS['ui_panel_light'], config.COLORS['gold']
    if state == "pressed":
        return (_mix(config.COLORS['ui_panel'], config.COLORS['black'], 0.25),
                config.COLORS['gold_dark'])
    if state == "disabled":
        return (_mix(config.COLORS['ui_panel'], config.COLORS['black'], 0.35),
                _mix(config.COLORS['ui_border'], config.COLORS['black'], 0.5))
    if state == "listening":
        return (_mix(config.COLORS['ui_panel'], config.COLORS['crimson'], 0.35),
                config.COLORS['crimson'])
    return fill, border


def create_menu_button(size=config.BUTTON_SIZE, text: str = "", state: str = "normal",
                       font_size: int = 26) -> pygame.Surface:
    """
    Generate a main menu button in one of four visual states.

    The plan lists ``assets/images/ui_menu_buttons.png``; when that sheet is
    present its states are sliced from it, otherwise the button is painted from
    the palette: rounded moss-green plate, gold rim, top bevel, ground shadow
    and a centred caption.

    @param size: ``(width, height)`` of the button
    @param text: Caption drawn centred on the button
    @param state: ``normal``, ``hover``, ``pressed`` or ``disabled``
    @param font_size: Caption height in pixels
    @returns Surface containing the rendered button
    """
    width, height = max(20, int(size[0])), max(20, int(size[1]))
    state = str(state).lower()
    if state not in ("normal", "hover", "pressed", "disabled"):
        state = "normal"
    text = "" if text is None else str(text)
    font_size = max(6, int(font_size))

    def paint():
        states = ("normal", "hover", "pressed", "disabled")
        sheet_art = _sheet_backed(config.UI_BUTTON_SPRITESHEET, states.index(state),
                                  config.BUTTON_SIZE, (width, height), columns=4)
        surface = _new_surface((width, height))
        if sheet_art is not None:
            surface.blit(sheet_art, (0, 0))
        else:
            fill, border = _button_theme(state)
            offset = 2 if state == "pressed" else 0
            if state != "pressed":
                _soft_shadow(surface, (4, height - 8, width - 8, 6), alpha=70)
            radius = min(14, height // 3)
            plate = _rounded_surface((width - 2, height - 2 - offset), radius,
                                     fill, border, 2,
                                     config.COLORS['snow_white'])
            surface.blit(plate, (1, 1 + offset))
            if state == "hover":
                glow = _new_surface((width, height))
                pygame.draw.rect(glow, _with_alpha(config.COLORS['gold'], 40),
                                 (1, 1 + offset, width - 2, height - 2 - offset),
                                 border_radius=radius)
                surface.blit(glow, (0, 0))

        caption_colour = (config.COLORS['ui_text_dim'] if state == "disabled"
                          else config.COLORS['ui_text'])
        caption = _fit_width(render_text(text, font_size, caption_colour),
                             max(1, width - 10))
        _blit_centered(surface, caption, (0, 0, width, height))
        return surface

    return _cached_render(cache_key('menu_button', size, text, state, font_size),
                          paint)


def create_option_button(size=config.OPTION_BUTTON_SIZE, text: str = "",
                         value: str = "", state: str = "normal",
                         font_size: int = 20) -> pygame.Surface:
    """
    Generate a settings row: label on the left, current value on the right.

    @param size: ``(width, height)`` of the row
    @param text: Setting label shown on the left
    @param value: Current value shown right aligned in gold
    @param state: ``normal``, ``hover``, ``selected`` or ``listening``
    @param font_size: Label height in pixels
    @returns Surface containing the rendered option row
    """
    width, height = max(24, int(size[0])), max(20, int(size[1]))
    state = str(state).lower()
    if state not in ("normal", "hover", "selected", "listening"):
        state = "normal"
    text = "" if text is None else str(text)
    value = "" if value is None else str(value)
    font_size = max(6, int(font_size))

    def paint():
        fill, border = _button_theme(state)
        surface = _rounded_surface((width, height), min(10, height // 3),
                                   _with_alpha(fill, 240), border, 2,
                                   config.COLORS['snow_white'])
        padding = max(6, height // 4)
        available = max(8, width - padding * 2)
        label = _fit_width(render_text(text, font_size, config.COLORS['ui_text']),
                           int(available * 0.55))
        surface.blit(label, (padding, (height - label.get_height()) // 2))
        if value:
            colour = (config.COLORS['white'] if state == "listening"
                      else config.COLORS['sun_yellow'])
            value_surface = _fit_width(render_text(value, font_size, colour),
                                       int(available * 0.42))
            surface.blit(value_surface,
                         (width - padding - value_surface.get_width() - 2,
                          (height - value_surface.get_height()) // 2))
        return surface

    return _cached_render(cache_key('option_button', size, text, value, state,
                                    font_size), paint)


def create_notification_sprite(text: str = "", size=config.NOTIFICATION_SIZE,
                               kind: str = "info",
                               font_size: int = 18) -> pygame.Surface:
    """
    Generate a floating "+1"/hint speech bubble for in-game feedback.

    ``kind`` selects the accent colour: ``info`` (panel grey), ``found`` (gold),
    ``hint`` (sky blue) and ``warn`` (crimson). A small tail points down at the
    object that triggered the message.

    @param text: Message drawn inside the bubble
    @param size: ``(width, height)`` of the bubble body
    @param kind: One of ``info``, ``found``, ``hint``, ``warn``
    @param font_size: Message height in pixels
    @returns Surface containing the bubble, tail included in the height
    """
    width, height = max(24, int(size[0])), max(20, int(size[1]))
    kind = str(kind).lower()
    if kind not in ("info", "found", "hint", "warn"):
        kind = "info"
    text = "" if text is None else str(text)
    font_size = max(6, int(font_size))

    def paint():
        accents = {'info': config.COLORS['ui_border'],
                   'found': config.COLORS['gold'],
                   'hint': config.COLORS['sky_blue'],
                   'warn': config.COLORS['crimson']}
        accent = accents[kind]
        tail = max(4, height // 4)
        surface = _new_surface((width, height + tail))
        body = _rounded_surface((width - 2, height - 2), min(12, height // 3),
                                _with_alpha(config.COLORS['ui_background'], 215),
                                accent, 2, config.COLORS['snow_white'])
        surface.blit(body, (1, 1))
        pygame.draw.polygon(surface, accent, [
            (width // 2 - tail, height - 2),
            (width // 2 + tail, height - 2),
            (width // 2, height - 2 + tail)])
        pygame.draw.polygon(surface, _with_alpha(config.COLORS['ui_background'], 215),
                            [(width // 2 - tail + 3, height - 3),
                             (width // 2 + tail - 3, height - 3),
                             (width // 2, height - 3 + tail - 3)])
        caption = _fit_width(render_text(text, font_size, config.COLORS['ui_text']),
                             max(1, width - 12))
        _blit_centered(surface, caption, (0, 0, width, height))
        return surface

    return _cached_render(cache_key('notification', size, text, kind, font_size),
                          paint)


def create_ui_panel(size, title: str = "", radius: int = 16,
                    title_size: int = 30, alpha: int = 225) -> pygame.Surface:
    """
    Generate a semi-transparent settings/pause panel with a titled header.

    The header is separated from the body by a gold rule, and the corners are
    rounded so the panel reads as a storybook card over the forest backdrop.

    @param size: ``(width, height)`` of the panel
    @param title: Header text drawn centred at the top (empty for no header)
    @param radius: Corner radius in pixels
    @param title_size: Header height in pixels
    @param alpha: Panel opacity, 0 transparent - 255 opaque
    @returns Surface containing the rendered panel
    """
    width, height = max(24, int(size[0])), max(24, int(size[1]))
    title = "" if title is None else str(title)
    radius = max(2, int(radius))
    title_size = max(6, int(title_size))
    alpha = int(max(0, min(255, alpha)))

    def paint():
        surface = _new_surface((width, height))
        body = _rounded_surface((width - 4, height - 4), radius,
                                _with_alpha(config.COLORS['ui_background'], alpha),
                                config.COLORS['ui_border'], 3,
                                config.COLORS['snow_white'])
        _soft_shadow(surface, (6, height - 10, width - 12, 8), alpha=60)
        surface.blit(body, (2, 2))
        inner = pygame.Rect(6, 6, width - 12, height - 12)
        pygame.draw.rect(surface, _with_alpha(config.COLORS['ui_panel'], 90),
                         inner, 1, border_radius=max(1, radius - 3))
        if title:
            header = _fit_width(render_text(title, title_size, config.COLORS['gold']),
                                max(1, width - 24))
            header_y = 10 + (max(28, title_size) - header.get_height()) // 2
            surface.blit(header, ((width - header.get_width()) // 2, header_y))
            rule_y = 14 + max(28, title_size)
            pygame.draw.line(surface, _with_alpha(config.COLORS['gold_dark'], 200),
                             (18, rule_y), (width - 18, rule_y), 2)
            for stud_x in (18, width - 20):
                pygame.draw.circle(surface, config.COLORS['gold'],
                                   (stud_x, rule_y), 3)
                pygame.draw.circle(surface, config.COLORS['gold_dark'],
                                   (stud_x, rule_y), 3, 1)
        return surface

    return _cached_render(cache_key('panel', size, title, radius, title_size, alpha),
                          paint)


def create_dropdown_sprite(size=config.DROPDOWN_SIZE, text: str = "",
                           state: str = "normal", open_state: bool = False,
                           font_size: int = 18) -> pygame.Surface:
    """
    Generate a dropdown control showing its current selection.

    @param size: ``(width, height)`` of the closed control
    @param text: Currently selected option shown inside the box
    @param state: ``normal``, ``hover``, ``selected`` or ``listening``
    @param open_state: When True the arrow flips up and the rim glows gold
    @param font_size: Text height in pixels
    @returns Surface containing the rendered dropdown
    """
    width, height = max(24, int(size[0])), max(16, int(size[1]))
    state = str(state).lower()
    if state not in ("normal", "hover", "selected", "listening"):
        state = "normal"
    text = "" if text is None else str(text)
    open_state = bool(open_state)
    font_size = max(6, int(font_size))

    def paint():
        fill, border = _button_theme("selected" if open_state else state)
        surface = _rounded_surface((width, height), min(8, height // 3),
                                   _with_alpha(fill, 245), border, 2,
                                   config.COLORS['snow_white'])
        arrow_w = max(6, height // 3)
        arrow_x = width - arrow_w - max(4, height // 4)
        mid_y = height // 2
        if open_state:
            points = [(arrow_x - arrow_w // 2, mid_y + arrow_w // 2),
                      (arrow_x + arrow_w // 2, mid_y + arrow_w // 2),
                      (arrow_x, mid_y - arrow_w // 2)]
        else:
            points = [(arrow_x - arrow_w // 2, mid_y - arrow_w // 3),
                      (arrow_x + arrow_w // 2, mid_y - arrow_w // 3),
                      (arrow_x, mid_y + arrow_w // 2)]
        pygame.draw.polygon(surface, config.COLORS['ui_text'], points)
        padding = max(5, height // 4)
        caption = _fit_width(render_text(text, font_size, config.COLORS['ui_text']),
                             max(1, width - padding * 2 - arrow_w - 6))
        surface.blit(caption, (padding, (height - caption.get_height()) // 2))
        return surface

    return _cached_render(cache_key('dropdown', size, text, state, open_state,
                                    font_size), paint)


def create_slider_sprite(size=config.SLIDER_SIZE, ratio: float = 0.5,
                         state: str = "normal", ticks: int = 0,
                         value_text: str = "") -> pygame.Surface:
    """
    Generate a volume slider with a gold knob and optional step ticks.

    @param size: ``(width, height)`` of the control
    @param ratio: Fill position of the knob, 0.0 (left) to 1.0 (right)
    @param state: ``normal``, ``hover``, ``selected`` or ``disabled``
    @param ticks: Number of discrete step marks to draw (0 for none)
    @param value_text: Optional percentage drawn to the right of the track
    @returns Surface containing the rendered slider
    """
    width, height = max(30, int(size[0])), max(12, int(size[1]))
    ratio = min(1.0, max(0.0, float(ratio)))
    state = str(state).lower()
    if state not in ("normal", "hover", "selected", "disabled"):
        state = "normal"
    ticks = max(0, int(ticks))
    value_text = "" if value_text is None else str(value_text)

    def paint():
        surface = _new_surface((width, height))
        disabled = state == "disabled"
        reserved = 42 if value_text else 0
        track_height = max(4, height // 3)
        track = pygame.Rect(0, (height - track_height) // 2,
                            max(10, width - reserved), track_height)
        groove = _mix(config.COLORS['ui_background'], config.COLORS['black'], 0.3)
        pygame.draw.rect(surface, _with_alpha(groove, 235), track,
                         border_radius=track_height // 2)
        pygame.draw.rect(surface, _with_alpha(config.COLORS['black'], 120),
                         track, 1, border_radius=track_height // 2)
        filled_width = int(track.width * ratio)
        if filled_width > 0:
            fill_colour = (config.COLORS['ui_text_dim'] if disabled
                           else config.COLORS['forest_green'])
            filled = pygame.Rect(track.x, track.y, filled_width, track.height)
            pygame.draw.rect(surface, _with_alpha(fill_colour, 235), filled,
                             border_radius=track_height // 2)
            pygame.draw.line(surface, _with_alpha(config.COLORS['snow_white'], 90),
                             (filled.left + 1, filled.top + 1),
                             (filled.right - 2, filled.top + 1))
        for step in range(1, ticks):
            tick_x = track.x + int(track.width * step / float(ticks))
            pygame.draw.line(surface, _with_alpha(config.COLORS['snow_white'], 70),
                             (tick_x, track.top - 2), (tick_x, track.bottom + 1), 1)

        knob_r = max(5, height // 2 - 1)
        knob_x = min(max(int(track.x + track.width * ratio), knob_r),
                     max(knob_r, track.right - knob_r))
        knob_centre = (knob_x, height // 2)
        knob_colour = (config.COLORS['silver'] if disabled
                       else config.COLORS['gold'])
        edge_colour = (config.COLORS['stone_gray'] if disabled
                       else config.COLORS['gold_dark'])
        if state in ("hover", "selected"):
            pygame.draw.circle(surface, _with_alpha(config.COLORS['gold'], 60),
                               knob_centre, knob_r + 3)
        pygame.draw.circle(surface, knob_colour, knob_centre, knob_r)
        pygame.draw.circle(surface, edge_colour, knob_centre, knob_r, 2)
        pygame.draw.circle(surface, _mix(knob_colour, config.COLORS['white'], 0.5),
                           (knob_centre[0] - knob_r // 3,
                            knob_centre[1] - knob_r // 3), max(1, knob_r // 3))
        if value_text:
            label = render_text(value_text, max(12, height - 6),
                                config.COLORS['ui_text_dim'])
            surface.blit(label, (track.right + 6,
                                 (height - label.get_height()) // 2))
        return surface

    return _cached_render(cache_key('slider', size, round(ratio, 4), state, ticks,
                                    value_text), paint)


def create_toggle_sprite(size=(72, 30), checked: bool = False,
                         state: str = "normal", on_text: str = "On",
                         off_text: str = "Off") -> pygame.Surface:
    """
    Generate an on/off switch used for the fullscreen and mute options.

    @param size: ``(width, height)`` of the switch
    @param checked: True renders the gold "on" position, False the grey "off"
    @param state: ``normal``, ``hover``, ``selected`` or ``disabled``
    @param on_text: Caption drawn inside the track when switched on
    @param off_text: Caption drawn inside the track when switched off
    @returns Surface containing the rendered switch
    """
    width, height = max(24, int(size[0])), max(14, int(size[1]))
    checked = bool(checked)
    state = str(state).lower()
    if state not in ("normal", "hover", "selected", "disabled"):
        state = "normal"

    def paint():
        disabled = state == "disabled"
        if checked and not disabled:
            track = _mix(config.COLORS['gold'], config.COLORS['black'], 0.15)
        else:
            track = _mix(config.COLORS['ui_background'], config.COLORS['black'], 0.2)
        border = (config.COLORS['gold'] if state in ("hover", "selected")
                  else config.COLORS['ui_border'])
        surface = _rounded_surface((width, height), height // 2,
                                   _with_alpha(track, 235), border, 2,
                                   config.COLORS['snow_white'])
        knob_r = max(4, height // 2 - 3)
        knob_x = (width - knob_r - 3) if checked else (knob_r + 3)
        knob_centre = (knob_x, height // 2)
        knob_colour = config.COLORS['silver'] if disabled else config.COLORS['white']
        if state in ("hover", "selected"):
            pygame.draw.circle(surface, _with_alpha(config.COLORS['gold'], 55),
                               knob_centre, knob_r + 3)
        pygame.draw.circle(surface, knob_colour, knob_centre, knob_r)
        pygame.draw.circle(surface, config.COLORS['shadow'], knob_centre, knob_r, 1)
        caption = on_text if checked else off_text
        label = render_text(caption, max(10, height - 12),
                            config.COLORS['ui_text_dim'] if disabled
                            else config.COLORS['ui_text'])
        label_x = 6 if checked else width - label.get_width() - 6
        surface.blit(label, (label_x, (height - label.get_height()) // 2))
        return surface

    return _cached_render(cache_key('toggle', size, checked, state, on_text,
                                    off_text), paint)


def create_hud_badge(size=(180, 44), label: str = "Creatures found",
                     value: str = "0 / 10",
                     icon: str = "creature") -> pygame.Surface:
    """
    Generate the in-game heads-up display card showing the discovery score.

    @param size: ``(width, height)`` of the card
    @param label: Small dim caption drawn above the value
    @param value: Bold gold value such as ``"3 / 10"``
    @param icon: ``"creature"`` draws a paw print, ``"star"`` a gold star
    @returns Surface containing the rendered HUD card
    """
    width, height = max(40, int(size[0])), max(24, int(size[1]))
    label = "" if label is None else str(label)
    value = "" if value is None else str(value)
    icon = str(icon).lower()

    def paint():
        surface = _new_surface((width, height))
        body = _rounded_surface((width - 2, height - 2), min(12, height // 3),
                                _with_alpha(config.COLORS['ui_background'], 190),
                                config.COLORS['ui_border'], 2,
                                config.COLORS['snow_white'])
        surface.blit(body, (1, 1))
        pad = max(6, height // 5)
        icon_box = pygame.Rect(pad, pad, max(8, height - pad * 2),
                               max(8, height - pad * 2))
        centre = icon_box.center
        if icon == "star":
            points = []
            for step in range(10):
                angle = -math.pi / 2 + step * math.pi / 5
                step_radius = (icon_box.width // 2 if step % 2 == 0
                               else max(2, icon_box.width // 5))
                points.append((centre[0] + int(math.cos(angle) * step_radius),
                               centre[1] + int(math.sin(angle) * step_radius)))
            pygame.draw.polygon(surface, config.COLORS['gold'], points)
            pygame.draw.polygon(surface, config.COLORS['gold_dark'], points, 1)
        else:
            pad_radius = max(2, icon_box.width // 5)
            pygame.draw.ellipse(surface, config.COLORS['gold'],
                                (centre[0] - pad_radius,
                                 centre[1] - pad_radius // 2,
                                 pad_radius * 2, pad_radius * 2 + 2))
            for toe_index in range(3):
                angle = math.pi + toe_index * (math.pi / 5) - math.pi / 10
                toe_x = centre[0] + int(math.cos(angle) * pad_radius * 1.7)
                toe_y = centre[1] + int(math.sin(angle) * pad_radius * 1.7) - 2
                pygame.draw.circle(surface, config.COLORS['gold'], (toe_x, toe_y),
                                   max(1, pad_radius // 2 + 1))
        text_x = icon_box.right + max(4, pad // 2)
        available = max(8, width - text_x - pad)
        caption = _fit_width(render_text(label, max(10, height // 4),
                                         config.COLORS['ui_text_dim']), available)
        value_text = _fit_width(render_text(value, max(14, height // 2),
                                            config.COLORS['gold']), available)
        top = (height - caption.get_height() - value_text.get_height()) // 2
        surface.blit(caption, (text_x, top))
        surface.blit(value_text, (text_x, top + caption.get_height()))
        return surface

    return _cached_render(cache_key('hud_badge', size, label, value, icon), paint)
