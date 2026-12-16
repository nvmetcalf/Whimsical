"""
WHIMSICAL FOREST - Weather Module

The island is not a still photograph of an afternoon.  Light crosses the sky
while the hero is walking about in it, and the sky changes its mind: rain comes
on, stops, and later snow takes its place, all in the middle of a single level.
This module owns that turning world above the trees:

* the **day** - a clock that runs dawn to dawn and asks the renderer to lay a
  blue veil over the island as the light goes, warming it at dawn and dusk;
* the **weather** - a seeded state machine over :data:`config.WEATHER_KINDS`
  that holds each spell for a while and then reconsiders, fading in and out
  rather than snapping between them;
* the **falling** - raindrops and snowflakes, each of which falls until it meets
  something: a canopy, a roof, a boulder's shoulder, or the ground;
* the **aftermath** - rain leaves a spreading splash where it landed, and snow
  lies.  Snow keeps lying after the sky has cleared, holds for a while, and only
  then gives way, dripping as it goes.

:class:`Weather` is given the slice of world currently on screen and the forest
that stands in it, and it does the rest.  Everything it draws is in world
coordinates, so splashes stay glued to the roof that caught them and the snow on
a boulder stays on that boulder as the camera moves away from it.

Nothing here is loaded from disk.  Rain, snow, splash rings and drip drops are
all drawn to order, which is the only way a splash can be any size the impact
happens to need.
"""
import math
import random

import pygame

import config
import logging_config

_logger = logging_config.get_logger("weather")

#: Open sky, nothing falling out of it.
CLEAR = config.WEATHER_CLEAR
#: Rain: drops, and a splash wherever one of them lands.
RAIN = config.WEATHER_RAIN
#: Snow: flakes that settle and stay settled.
SNOW = config.WEATHER_SNOW

#: How far above the ground a drop may start, in world pixels.  Tall enough
#: that a canopy has something to intercept well before the grass does.
DROP_HEIGHT = (220.0, 420.0)
#: Pixels per 60 Hz frame a drop falls, and the sideways drift riding with it.
RAIN_FALL = (11.0, 17.0)
SNOW_FALL = (1.1, 2.3)
#: Sideways sway a snowflake carries, in pixels per frame at full swing.
SNOW_SWAY = (0.35, 1.15)
#: Wind, in pixels per frame, shared by everything loose in the air.  It wanders
#: rather than holding still, which is what makes a squall feel like one.
WIND_RANGE = (-1.4, 1.4)

#: How long a splash ring takes to open and fade, in frames.
SPLASH_FRAMES = float(config.SPLASH_LIFETIME)
#: Widest a splash ring gets, as a fraction of the drop's own scale.
SPLASH_SPREAD = 2.6
#: Drips that let go of a melting surface, in frames of falling before they join
#: the puddle below.
DRIP_FRAMES = 26.0

#: Objects worth catching a drop.  Water does not catch anything: a drop that
#: reaches the river is simply gone into it.
CATCH_KINDS = ("tree", "boulder", "house", "prop", "bridge", "boat", "plane")
#: How much of a surface an object's snow cap covers at full depth.
CAP_COVERAGE = 0.34
#: Edge length of the ground cell a drift is placed within, in world pixels.
#: Drifts are hashed out of the ground rather than stored, so this sets how
#: crowded the white gets.
DRIFT_CELL = 150
#: Most objects examined for a landing surface, so a busy village corner cannot
#: turn a single frame into a survey of the whole ward.
MAX_CATCHERS = 72

#: The colour the sky is painted with, and how heavily, at each point of a day.
#: Each entry is ``(hour of the day, red, green, blue, alpha)``; the veil is
#: blended between the two entries either side of the moment it is read at, so
#: nothing about a sunset has a hard edge to it.
DAYLIGHT_VEIL = (
    (0.00, (14, 20, 52), 150),      # midnight
    (0.22, (16, 22, 54), 142),      # the last of the night
    (0.28, (96, 62, 44), 96),       # dawn, warm and low
    (0.36, (210, 168, 120), 22),    # morning, all but gone
    (0.50, (255, 250, 230), 0),     # midday, no veil at all
    (0.66, (236, 176, 108), 26),    # afternoon going gold
    (0.74, (128, 74, 58), 92),      # dusk
    (0.82, (22, 28, 62), 138),      # night come down again
    (1.00, (14, 20, 52), 150),      # midnight, closing the ring
)

#: What the rain and the snow are made of, colourwise.
RAIN_COLOUR = (176, 204, 228)
SNOW_COLOUR = (246, 250, 255)
SNOW_CAP_COLOUR = (238, 244, 252)
SPLASH_COLOUR = (214, 232, 246)
DRIP_COLOUR = (196, 220, 240)


def _blend_veil(hour: float) -> tuple:
    """
    Read the sky's veil at *hour*, mixing between the two that bracket it.

    @param hour: Point in the day as a fraction, 0.0 being midnight
    @returns ``(rgb, alpha)`` pair for the veil to lay over the island
    """
    point = hour % 1.0
    marks = DAYLIGHT_VEIL
    for index in range(len(marks) - 1):
        low_hour, low_colour, low_alpha = marks[index]
        high_hour, high_colour, high_alpha = marks[index + 1]
        if low_hour <= point <= high_hour:
            span = high_hour - low_hour
            step = 0.0 if span <= 0.0 else (point - low_hour) / span
            mixed = tuple(
                int(round(low_colour[channel]
                          + (high_colour[channel] - low_colour[channel]) * step))
                for channel in range(3))
            alpha = int(round(low_alpha + (high_alpha - low_alpha) * step))
            return (mixed, alpha)
    return (marks[0][1], marks[0][2])


class Weather(object):
    """
    The state of the sky, and everything that has come down out of it.

    One instance belongs to one island and lives exactly as long as it does, so
    a level can open under rain and finish under stars.  Both the clock and the
    forecast come off the island's own seed, which is what makes two visits to
    the same island weather the same way.

    @ivar condition: The kind of sky worn right now, an entry of
        :data:`config.WEATHER_KINDS`
    @ivar intensity: How hard it is falling, 0.0 to 1.0, faded in and out
    @ivar snow_depth: How white the island is, 0.0 bare to 1.0 buried
    """

    def __init__(self, seed: int = None, day_length: float = None):
        """
        Open a sky over a fresh island.

        The day opens mid-morning rather than at midnight: a hero arriving on an
        island should be able to see it, and the first nightfall should still
        come round inside a visit worth making.

        @param seed: Island seed, so the same island gets the same weather
        @param day_length: Seconds per dawn-to-dawn cycle, defaults to
            :data:`config.DAY_LENGTH_SECONDS`
        """
        self.rng = random.Random(seed)
        self.day_length = max(10.0, float(
            config.DAY_LENGTH_SECONDS if day_length is None else day_length))
        #: Seconds into the current day, wrapping every :attr:`day_length`.
        self.clock = self.day_length * 0.34
        self.condition = CLEAR
        self.intensity = 0.0
        #: Seconds left before the current spell is reconsidered.
        self._spell = self._draw(*config.WEATHER_SPELL_SECONDS)
        #: Seconds the white has been lying without anything adding to it.
        self._melt_wait = 0.0
        self.snow_depth = 0.0
        self.ground_depth = 0.0
        #: Snow lying on each object, keyed by the object's identity.
        self._caps = {}
        #: Where each of those objects sits, so a thaw can drip from the right roof.
        self._cap_anchor = {}
        #: White silhouettes cut from each object's artwork, to clip snow to it.
        self._silhouettes = {}
        #: The scratch surface the veils are painted on, made once per size.
        self._overlays = {}
        #: Where the ground has piled up into drifts, keyed by ground cell.
        self._drift_cache = {}
        #: The slice of world last seen, remembered for the drawing passes.
        self._view = pygame.Rect(0, 0, 960, 540)
        self.wind = 0.0
        self._wind_target = 0.0
        self._drops = []
        self._splashes = []
        self._drips = []
        #: Counted so a check can prove impacts are actually happening.
        self.impacts = 0
        self.settled_snow = 0

    def _draw(self, low: float, high: float) -> float:
        """
        Draw a float from the island's own random source.

        @param low: Lower bound
        @param high: Upper bound
        @returns Float in ``[low, high)``
        """
        return float(self.rng.uniform(float(low), float(high)))

    # -- the day ----------------------------------------------------------------
    @property
    def time_of_day(self) -> float:
        """``0.0`` to ``1.0`` around the clock, midnight at zero."""
        return (self.clock % self.day_length) / self.day_length

    @property
    def is_night(self) -> bool:
        """True while the sun is below the horizon."""
        return self.darkness > 0.5

    @property
    def darkness(self) -> float:
        """
        How far the light has gone, 0.0 at noon and 1.0 at midnight.

        Read from the veil's own alpha rather than from a second curve, so the
        number a check reads and the veil a player sees cannot drift apart.

        @returns Fraction between 0.0 and 1.0
        """
        _colour, alpha = _blend_veil(self.time_of_day)
        ceiling = max(1.0, float(max(mark[2] for mark in DAYLIGHT_VEIL)))
        return min(1.0, alpha / ceiling)

    def veil(self) -> tuple:
        """
        The veil to lay over the world right now.

        @returns ``(rgb, alpha)`` pair, the alpha zero in the middle of the day
        """
        return _blend_veil(self.time_of_day)

    def daylight_label(self) -> str:
        """
        Name the time of day for the heads-up display.

        @returns One of ``dawn``, ``morning``, ``midday``, ``afternoon``,
            ``dusk``, ``night`` or ``midnight``
        """
        hour = self.time_of_day
        for name, low, high in (("dawn", 0.24, 0.31), ("morning", 0.31, 0.44),
                                ("midday", 0.44, 0.56),
                                ("afternoon", 0.56, 0.68), ("dusk", 0.68, 0.78),
                                ("night", 0.78, 0.97)):
            if low <= hour < high:
                return name
        return "midnight"

    # -- the forecast -----------------------------------------------------------
    def _next_condition(self) -> str:
        """
        Decide what the sky wears next once the current spell has run its course.

        Clear is weighted so the island gets dry stretches to enjoy; the two
        kinds of falling weather are drawn against each other so a mild island
        rains and a hard one snows, rather than the forecast alternating like a
        metronome.

        @returns One of :data:`config.WEATHER_KINDS`
        """
        roll = self.rng.random()
        if roll < config.RAIN_CHANCE:
            return RAIN
        if roll < config.RAIN_CHANCE + config.SNOW_CHANCE:
            return SNOW
        return CLEAR

    def set_condition(self, kind: str, hold_seconds: float = None) -> bool:
        """
        Put the island under *kind* of sky straight away.

        The spell can be pinned for as long as the caller likes.  Without that,
        a check that wants to watch a whole thaw has to hope the sky does not
        change its own mind halfway through, which is not a thing a check should
        have to hope about.

        @param kind: One of :data:`config.WEATHER_KINDS`
        @param hold_seconds: How long to wear it before reconsidering; defaults
            to the ordinary spell length drawn from the forecast
        @returns True when the sky changed
        """
        wanted = str(kind).lower()
        if wanted not in config.WEATHER_KINDS:
            _logger.warning("Unknown weather kind %r ignored", kind)
            return False
        if hold_seconds is not None:
            self._spell = max(0.0, float(hold_seconds))
        else:
            self._spell = self._draw(*config.WEATHER_SPELL_SECONDS)
        if wanted == self.condition:
            return False
        self.condition = wanted
        _logger.info("The sky turns to %s", wanted)
        return True

    def _advance_forecast(self, seconds: float) -> None:
        """
        Run the clock on the current spell and change over when it expires.

        @param seconds: Real time elapsed
        """
        self._spell -= seconds
        if self._spell > 0.0:
            return
        previous = self.condition
        self.condition = self._next_condition()
        self._spell = self._draw(*config.WEATHER_SPELL_SECONDS)
        if self.condition == SNOW:
            # A fresh fall resets the thaw: the white has something new holding
            # it up again, so the clock on melting starts over from this flake.
            self._melt_wait = 0.0
        if self.condition != previous:
            _logger.info("The weather turns from %s to %s for %.0f seconds",
                         previous, self.condition, self._spell)

    def _advance_intensity(self, seconds: float) -> None:
        """
        Fade the falling weather in and out instead of snapping it on and off.

        @param seconds: Real time elapsed
        """
        goal = 1.0 if self.condition in (RAIN, SNOW) else 0.0
        rate = 1.0 / 3.5
        if self.intensity < goal:
            self.intensity = min(goal, self.intensity + rate * seconds)
        elif self.intensity > goal:
            self.intensity = max(goal, self.intensity - rate * seconds)

    def _advance_wind(self, seconds: float) -> None:
        """
        Let the wind wander towards a target it changes its mind about.

        @param seconds: Real time elapsed
        """
        if abs(self.wind - self._wind_target) < 0.05:
            self._wind_target = self._draw(*WIND_RANGE)
        gap = self._wind_target - self.wind
        self.wind += gap * min(1.0, seconds * 0.6)

    # -- the snow lying ---------------------------------------------------------
    def _advance_snow(self, seconds: float) -> None:
        """
        Lay the white down while it snows, hold it, then let it go.

        Snow does not vanish the instant the sky clears, which is the mistake
        almost every game makes: the island keeps the weather that just passed
        for a while, and only then begins to give it back.  The thaw is slow
        enough to watch, and each surface lets go of its own white at its own
        pace, dripping as it does.

        @param seconds: Real time elapsed
        """
        snowing = self.condition == SNOW and self.intensity > 0.05
        if snowing:
            self._melt_wait = 0.0
            gain = config.SNOW_FALL_RATE * seconds * self.intensity
            self.ground_depth = min(config.SNOW_DEPTH_MAX,
                                    self.ground_depth + gain)
            for key in list(self._caps):
                self._caps[key] = min(config.SNOW_DEPTH_MAX,
                                      self._caps[key] + gain)
        else:
            self._melt_wait += seconds
            if self._melt_wait >= config.SNOW_MELT_DELAY_SECONDS:
                if self.ground_depth > 0.0 or self._caps:
                    self._melt(config.SNOW_MELT_RATE * seconds)
        self.snow_depth = self.ground_depth
        for depth in self._caps.values():
            self.snow_depth = max(self.snow_depth, depth)

    def _melt(self, loss: float) -> None:
        """
        Take the white back off the island, one slow drip at a time.

        @param loss: Fraction of full cover to give up this step
        """
        self.ground_depth = max(0.0, self.ground_depth - loss)
        for key in list(self._caps):
            depth = self._caps[key] - loss * self._draw(0.85, 1.35)
            if depth <= 0.004:
                del self._caps[key]
                self._cap_anchor.pop(key, None)
            else:
                self._caps[key] = depth
        # Melting surfaces let go of water, which says "this is thawing" better
        # than the white simply getting smaller.
        if self._caps and self.rng.random() < min(0.9, loss * 26.0):
            key = self.rng.choice(list(self._caps))
            self._drip_from(key)

    def _touch_cap(self, obj) -> int:
        """
        Note that *obj* is on screen, and open a place for its white if needs be.

        A surface only ever holds snow while the island can see it: the depth of
        a roof three islands over is nobody's business, and remembering it would
        mean a dict that only ever grows.

        @param obj: :class:`forest.TerrainObject` now inside the view
        @returns The object's key in :attr:`_caps`
        """
        key = id(obj)
        rect = obj.sprite_rect
        self._cap_anchor[key] = (rect.centerx, rect.top + 2)
        if key not in self._caps:
            # A surface starts with whatever the ground already has, so a tree
            # that walks into view mid-snowfall is not mysteriously bare while
            # the grass beside it is white.
            self._caps[key] = self.ground_depth
        return key

    def _cap_depth(self, obj) -> float:
        """
        How much white is lying on *obj*, whether or not it has been seen before.

        @param obj: :class:`forest.TerrainObject` to ask
        @returns Fraction between 0.0 and :data:`config.SNOW_DEPTH_MAX`
        """
        return float(self._caps.get(id(obj), 0.0))

    # -- the falling --------------------------------------------------------------
    def _catchers(self, forest, view) -> list:
        """
        The surfaces in view that a drop may be intercepted by.

        @param forest: The island being rained on, or None for open country
        @param view: World rectangle currently on screen
        @returns List of :class:`forest.TerrainObject`, capped so a busy corner
            of a village cannot turn one frame into a survey of the whole ward
        """
        catchers = []
        for obj in (getattr(forest, "objects", None) or ()):
            if obj.kind not in CATCH_KINDS:
                continue
            if not view.colliderect(obj.sprite_rect):
                continue
            self._touch_cap(obj)
            catchers.append(obj)
            if len(catchers) >= MAX_CATCHERS:
                break
        return catchers

    def _landing_height(self, x: float, y: float, catchers) -> tuple:
        """
        Where a drop aimed at ground point *x, y* actually meets something.

        A drop's ground point is where it would have landed had nothing stood
        there.  Anything that does stand there is taller than the ground, so the
        drop finds its artwork first - the top edge of a canopy, a roof's ridge,
        a boulder's shoulder - and the splash belongs up there rather than in the
        grass underneath.  The tallest thing at that spot wins, being the first
        one the drop arrives at on the way down.

        @param x: Ground point x in world pixels
        @param y: Ground point y in world pixels
        @param catchers: Objects standing inside the view
        @returns ``(z_land, surface_y)``: the height above the ground the drop
            stops at, and the world y its splash should be drawn at
        """
        best_z = 0.0
        best_y = float(y)
        for obj in catchers:
            rect = obj.sprite_rect
            if x < rect.left or x > rect.right:
                continue
            if y < rect.top or y > rect.bottom:
                continue
            height = float(y - rect.top)
            if height > best_z:
                best_z = height
                best_y = float(rect.top)
        return (best_z, best_y)

    def _spawn_drop(self, view, catchers, snowing: bool) -> dict:
        """
        Put one more drop in the air somewhere the hero can see it.

        @param view: World rectangle currently on screen
        @param catchers: Objects that might intercept it
        @param snowing: True to make a flake rather than a raindrop
        @returns The new drop, ready to be added to the live list
        """
        snowing = bool(snowing)
        x = self._draw(view.left - 40, view.right + 40)
        y = self._draw(view.top - 40, view.bottom + 40)
        z_land, surface_y = self._landing_height(x, y, catchers)
        fall = self._draw(*(SNOW_FALL if snowing else RAIN_FALL))
        return {'x': x, 'y': y, 'z': z_land + self._draw(*DROP_HEIGHT),
                'z_land': z_land, 'surface_y': surface_y, 'fall': fall,
                'sway': self._draw(*SNOW_SWAY) if snowing else 0.0,
                'phase': self._draw(0.0, math.tau),
                'scale': self._draw(0.7, 1.3), 'snow': snowing}

    def _wanted_drops(self) -> int:
        """
        How many drops belong in the air for the weather and the fade so far.

        @returns Integer count of live drops to aim for
        """
        if self.condition == SNOW:
            base = int(config.SNOW_FLAKE_COUNT)
        elif self.condition == RAIN:
            base = int(config.RAIN_DROP_COUNT)
        else:
            return 0
        return int(round(base * self.intensity))

    def _update_falling(self, dt: float, view, forest) -> None:
        """
        Step every drop, and make a splash with each one that reaches something.

        @param dt: Step size in 60 Hz frames
        @param view: World rectangle currently on screen
        @param forest: The island standing under the sky
        """
        step = max(0.0, float(dt))
        snowing = self.condition == SNOW
        catchers = self._catchers(forest, view) if self._wanted_drops() else []
        live = []
        for drop in self._drops:
            if self._step_drop(drop, step, catchers):
                live.append(drop)
        self._drops = live
        margin = pygame.Rect(view.left - 260, view.top - 260,
                             view.width + 520, view.height + 520)
        self._drops = [drop for drop in self._drops
                       if margin.collidepoint(int(drop['x']), int(drop['y']))]
        wanted = self._wanted_drops()
        while len(self._drops) < wanted:
            self._drops.append(self._spawn_drop(view, catchers, snowing))

    def _step_drop(self, drop: dict, step: float, catchers) -> bool:
        """
        Move one drop down through the air, and land it when it meets something.

        @param drop: The drop to move
        @param step: Step size in 60 Hz frames
        @param catchers: Objects that might be under it
        @returns False when the drop has landed and should be let go of
        """
        drop['phase'] += step * (0.06 if drop['snow'] else 0.2)
        drift = self.wind * (0.35 if drop['snow'] else 1.0)
        if drop['snow']:
            drift += math.sin(drop['phase']) * drop['sway']
        drop['x'] += drift * step
        drop['z'] -= drop['fall'] * step
        if drop['z'] > drop['z_land']:
            return True
        self._impact(drop, catchers)
        return False

    def _impact(self, drop: dict, catchers) -> None:
        """
        Land a drop: a splash where it is rain, a settling flake where it is snow.

        @param drop: The drop that has reached its surface
        @param catchers: Objects that might be under it
        """
        self.impacts += 1
        x = drop['x']
        y = drop['surface_y']
        if not drop['snow']:
            self._add_splash(x, y, drop['scale'], 'ring')
            return
        self._add_splash(x, y, drop['scale'] * 0.8, 'puff')
        self.settled_snow += 1
        # A flake that found a surface adds to that surface's own white, which
        # is what lets a roof be buried while the grass beside it is only dusted.
        for obj in catchers:
            rect = obj.sprite_rect
            if x < rect.left or x > rect.right:
                continue
            if y < rect.top - 2 or y > rect.bottom:
                continue
            key = self._touch_cap(obj)
            self._caps[key] = min(config.SNOW_DEPTH_MAX,
                                  self._caps[key] + 0.02 * drop['scale'])
            break

    def _add_splash(self, x: float, y: float, scale: float, kind: str) -> None:
        """
        Open an impact animation on the surface a drop has just reached.

        @param x: World x of the impact
        @param y: World y of the impact, already lifted to the surface's height
        @param scale: How big the drop was, which sizes the ring it leaves
        @param kind: ``ring`` for water spreading, ``puff`` for snow settling
        """
        if len(self._splashes) >= int(config.SPLASH_COUNT) * 3:
            return
        self._splashes.append({'x': x, 'y': y, 'age': 0.0,
                               'life': SPLASH_FRAMES, 'scale': scale,
                               'kind': kind})

    def _drip_from(self, key) -> None:
        """
        Let go of one drop of meltwater from the surface named by *key*.

        @param key: Object identity of the surface that is thawing
        """
        anchor = self._cap_anchor.get(key)
        if anchor is None or len(self._drips) >= 64:
            return
        self._drips.append({'x': float(anchor[0]) + self._draw(-8.0, 8.0),
                            'y': float(anchor[1]), 'fall': self._draw(1.6, 3.4),
                            'age': 0.0, 'life': DRIP_FRAMES,
                            'reach': self._draw(6.0, 16.0)})

    def _update_splashes(self, dt: float) -> None:
        """
        Age every impact animation and let the finished ones go.

        @param dt: Step size in 60 Hz frames
        """
        step = max(0.0, float(dt))
        self._splashes = [splash for splash in self._splashes
                          if splash['age'] < splash['life']]
        for splash in self._splashes:
            splash['age'] += step

    def _update_drips(self, dt: float) -> None:
        """
        Fall every drop of meltwater, and splash it when it has run out of rope.

        @param dt: Step size in 60 Hz frames
        """
        step = max(0.0, float(dt))
        live = []
        for drip in self._drips:
            drip['age'] += step
            drip['y'] += drip['fall'] * step
            drip['fall'] += 0.22 * step
            if drip['age'] < drip['life']:
                live.append(drip)
            else:
                self._add_splash(drip['x'], drip['y'], 0.7, 'ring')
        self._drips = live

    # -- the turning of the day ---------------------------------------------------
    def update(self, dt: float = 1.0, view=None, forest=None) -> None:
        """
        Run the sky forward one step.

        @param dt: Step size in 60 Hz frames
        @param view: World rectangle currently on screen, needed to place the
            falling weather where the hero can actually see it
        @param forest: The island standing under the sky, for surfaces to fall on
        """
        step = max(0.0, float(dt))
        seconds = step / float(config.FPS)
        self.clock = (self.clock + seconds) % self.day_length
        self._advance_forecast(seconds)
        self._advance_intensity(seconds)
        self._advance_wind(seconds)
        self._advance_snow(seconds)
        if view is not None:
            self._view = view
            self._update_falling(step, view, forest)
        self._update_splashes(step)
        self._update_drips(step)

    def reset(self) -> None:
        """Clear the sky's luggage for a fresh island, keeping the clock alone."""
        self._drops = []
        self._splashes = []
        self._drips = []
        self._caps = {}
        self._cap_anchor = {}
        self._drift_cache = {}
        self.ground_depth = 0.0
        self.snow_depth = 0.0
        self.intensity = 0.0
        self._melt_wait = 0.0

    # -- drawing ------------------------------------------------------------------
    def _overlay(self, size) -> pygame.Surface:
        """
        The scratch surface the veils are painted on, made once and reused.

        Allocating a screen-sized surface every frame is the sort of cost that
        never shows up in a review and always shows up in a frame time.

        @param size: ``(width, height)`` of the destination
        @returns A cleared :class:`pygame.Surface` with per-pixel alpha
        """
        key = (int(size[0]), int(size[1]))
        surface = self._overlays.get(key)
        if surface is None:
            surface = pygame.Surface(key, pygame.SRCALPHA)
            self._overlays = {key: surface}
        surface.fill((0, 0, 0, 0))
        return surface

    def _screen_point(self, point, camera) -> tuple:
        """
        Map a world point to the window, or hand it back when there is no camera.

        @param point: ``(x, y)`` world position
        @param camera: :class:`forest.Camera`, or None for a fixed world
        @returns ``(x, y)`` in window pixels
        """
        if camera is None:
            return (float(point[0]), float(point[1]))
        return camera.world_to_screen(point)

    def _silhouette(self, obj) -> pygame.Surface:
        """
        The white shape of *obj*'s own artwork, used to clip snow to it.

        Snow lies on a canopy in the shape of that canopy, not in the shape of
        the box around it.  Rather than guess each species' outline, the cap is
        cut with the artwork's own alpha, so a fir gets a fir-shaped white top
        and a cottage gets a roof-shaped one, with no per-kind artwork to draw.

        @param obj: :class:`forest.TerrainObject` to take the shape of
        @returns A white surface carrying the object's alpha, cached per object
        """
        key = id(obj)
        cached = self._silhouettes.get(key)
        if cached is not None:
            return cached
        sprite = getattr(obj, "sprite", None)
        if sprite is None:
            return None
        mask = pygame.mask.from_surface(sprite, 24)
        shape = mask.to_surface(setcolor=(255, 255, 255, 255),
                                unsetcolor=(0, 0, 0, 0))
        if len(self._silhouettes) > 240:
            self._silhouettes.clear()
        self._silhouettes[key] = shape
        return shape

    def _drifts(self, view) -> list:
        """
        The banks of white the ground has piled into, in world coordinates.

        Drifts are placed from a mix of the ground cell they sit on rather than
        out of a list, so the same bank is in the same place every time the hero
        walks past it and a long ramble does not grow a table of them.

        @param view: World rectangle currently on screen
        @returns List of ``(x, y, width, weight)`` tuples
        """
        spots = []
        x_first = int(view.left) // DRIFT_CELL - 1
        x_last = int(view.right) // DRIFT_CELL + 1
        y_first = int(view.top) // DRIFT_CELL - 1
        y_last = int(view.bottom) // DRIFT_CELL + 1
        for cell_x in range(x_first, x_last + 1):
            for cell_y in range(y_first, y_last + 1):
                key = (cell_x, cell_y)
                spot = self._drift_cache.get(key)
                if spot is None:
                    mix = ((cell_x * 73856093) ^ (cell_y * 19349663)) & 0x7fffffff
                    roll = random.Random(mix)
                    spot = (cell_x * DRIFT_CELL
                            + roll.uniform(0.1, 0.9) * DRIFT_CELL,
                            cell_y * DRIFT_CELL
                            + roll.uniform(0.1, 0.9) * DRIFT_CELL,
                            roll.uniform(26.0, 74.0), roll.uniform(0.4, 1.0))
                    if len(self._drift_cache) > 3000:
                        self._drift_cache.clear()
                    self._drift_cache[key] = spot
                spots.append(spot)
        return spots

    def draw_ground_cover(self, screen, camera) -> None:
        """
        Lay the white over the grass, below everything that walks on it.

        Called straight after the ground and before the creatures, so the hero
        wades across the top of it rather than being buried by a number.

        @param screen: Destination display surface
        @param camera: :class:`forest.Camera` mapping world to window space
        """
        depth = self.ground_depth
        if depth <= 0.004:
            return
        size = screen.get_size()
        overlay = self._overlay(size)
        tint = (SNOW_CAP_COLOUR[0], SNOW_CAP_COLOUR[1], SNOW_CAP_COLOUR[2],
                int(round(74 * depth)))
        overlay.fill(tint)
        for x, y, width, weight in self._drifts(self._view):
            spread = max(6, int(round(width * depth * weight)))
            height = max(3, int(round(spread * 0.42)))
            point = self._screen_point((x, y), camera)
            bank = pygame.Rect(0, 0, spread, height)
            bank.center = (int(round(point[0])), int(round(point[1])))
            pygame.draw.ellipse(
                overlay,
                (SNOW_CAP_COLOUR[0], SNOW_CAP_COLOUR[1], SNOW_CAP_COLOUR[2],
                 int(round(150 * depth * weight))), bank)
        screen.blit(overlay, (0, 0))

    def draw_cap(self, screen, camera, obj) -> None:
        """
        Pile the white on top of one object, in the shape of that object.

        The cap is cut from the artwork's own silhouette, so it follows a canopy
        or a roof ridge instead of squatting over it in a rectangle, and it
        shrinks back down the artwork as it thaws - which is the thaw.

        @param screen: Destination display surface
        @param camera: :class:`forest.Camera` mapping world to window space
        @param obj: :class:`forest.TerrainObject` to snow on
        """
        depth = self._cap_depth(obj)
        if depth <= 0.012:
            return
        shape = self._silhouette(obj)
        if shape is None:
            return
        rect = obj.sprite_rect
        band = max(4, int(round(rect.height * CAP_COVERAGE * depth)))
        cap = pygame.Surface(shape.get_size(), pygame.SRCALPHA)
        ellipse = pygame.Rect(0, 0, rect.width, int(round(band * 2.35)))
        ellipse.center = (rect.width // 2, band // 2 + 1)
        alpha = int(round(196 * min(1.0, depth * 1.35)))
        pygame.draw.ellipse(cap, (SNOW_CAP_COLOUR[0], SNOW_CAP_COLOUR[1],
                                  SNOW_CAP_COLOUR[2], alpha), ellipse)
        cap.blit(shape, (0, 0), special_flags=pygame.BLEND_RGBA_MULT)
        box = rect if camera is None else camera.to_screen(rect)
        screen.blit(cap, (box.left, box.top))

    def draw_precipitation(self, screen, camera) -> None:
        """
        Draw what is falling, what has just landed, and what is thawing off.

        @param screen: Destination display surface
        @param camera: :class:`forest.Camera` mapping world to window space
        """
        self._draw_drops(screen, camera)
        self._draw_splashes(screen, camera)
        self._draw_drips(screen, camera)

    def _draw_drops(self, screen, camera) -> None:
        """
        Draw every live drop, each one above the place it is falling to.

        Rain is a streak and snow is a dot: rain wants to read as fast and
        directionless, snow as slow enough to watch land.

        @param screen: Destination display surface
        @param camera: :class:`forest.Camera` mapping world to window space
        """
        if not self._drops:
            return
        for drop in self._drops:
            point = self._screen_point((drop['x'], drop['y'] - drop['z']),
                                       camera)
            if drop['snow']:
                radius = max(1, int(round(1.6 * drop['scale'])))
                pygame.draw.circle(screen, SNOW_COLOUR,
                                   (int(point[0]), int(point[1])), radius)
                continue
            length = max(4, int(round(9 * drop['scale'])))
            tail = (int(point[0] - self.wind * 2.0),
                    int(point[1] + length))
            pygame.draw.line(screen, RAIN_COLOUR,
                             (int(point[0]), int(point[1])), tail, 1)

    def _draw_splashes(self, screen, camera) -> None:
        """
        Open every impact animation: a ring for water, a puff for settling snow.

        A ring is what makes rain land rather than simply stop, and it is drawn
        flat on the surface it was dropped on, so a splash on a roof sits on that
        roof and one on the grass sits in the grass.

        @param screen: Destination display surface
        @param camera: :class:`forest.Camera` mapping world to window space
        """
        for splash in self._splashes:
            life = max(1.0, float(splash['life']))
            step = min(1.0, splash['age'] / life)
            point = self._screen_point((splash['x'], splash['y']), camera)
            fade = 1.0 - step
            if splash['kind'] == 'puff':
                radius = max(1, int(round(3.0 * splash['scale'] * (0.5 + step))))
                alpha = int(round(150 * fade))
                puff = pygame.Surface((radius * 2 + 2, radius * 2 + 2),
                                      pygame.SRCALPHA)
                pygame.draw.circle(puff, (SNOW_COLOUR[0], SNOW_COLOUR[1],
                                          SNOW_COLOUR[2], alpha),
                                   puff.get_rect().center, radius)
                screen.blit(puff, (int(point[0]) - radius - 1,
                                   int(point[1]) - radius - 1))
                continue
            spread = max(3, int(round(5.0 * splash['scale']
                                      * (0.35 + SPLASH_SPREAD * step))))
            height = max(2, int(round(spread * 0.42)))
            alpha = int(round(176 * fade))
            sheet = pygame.Surface((spread * 2 + 4, height * 2 + 4),
                                   pygame.SRCALPHA)
            ring = sheet.get_rect().inflate(-3, -3)
            # Drawn as an outline rather than a filled disc: a splash is a ring
            # of water thrown up by the impact, and whatever caught it has to
            # stay visible through the middle of it.
            pygame.draw.ellipse(sheet, (SPLASH_COLOUR[0], SPLASH_COLOUR[1],
                                        SPLASH_COLOUR[2], alpha), ring, 2)
            screen.blit(sheet, (int(round(point[0])) - spread - 2,
                                int(round(point[1])) - height - 2))

    def _draw_drips(self, screen, camera) -> None:
        """
        Draw the meltwater letting go of a thawing surface.

        @param screen: Destination display surface
        @param camera: :class:`forest.Camera` mapping world to window space
        """
        for drip in self._drips:
            point = self._screen_point((drip['x'], drip['y']), camera)
            tail = max(2, int(round(drip['fall'] * 1.6)))
            pygame.draw.line(screen, DRIP_COLOUR,
                             (int(point[0]), int(point[1])),
                             (int(point[0]), int(point[1]) + tail), 1)
            pygame.draw.circle(screen, DRIP_COLOUR,
                               (int(point[0]), int(point[1]) + tail), 1)

    def draw_veil(self, screen) -> None:
        """
        Lay the light of the hour over the whole world.

        Drawn after the world and before the heads-up display, so the hero walks
        into a darkening island without the menus going dark with them.

        @param screen: Destination display surface
        """
        colour, alpha = self.veil()
        if alpha <= 0:
            return
        overlay = self._overlay(screen.get_size())
        overlay.fill((colour[0], colour[1], colour[2], alpha))
        screen.blit(overlay, (0, 0))

    # -- introspection ------------------------------------------------------------
    def status(self) -> dict:
        """
        Summarise the sky for logs, the debug overlay and the checks.

        @returns Dict of condition, intensity, snow depth, hour and live counts
        """
        return {'condition': self.condition,
                'intensity': round(self.intensity, 3),
                'snow_depth': round(self.snow_depth, 3),
                'ground_depth': round(self.ground_depth, 3),
                'hour': round(self.time_of_day, 3),
                'daylight': self.daylight_label(),
                'darkness': round(self.darkness, 3),
                'drops': len(self._drops),
                'splashes': len(self._splashes),
                'drips': len(self._drips),
                'impacts': int(self.impacts),
                'settled_snow': int(self.settled_snow),
                'caps': len(self._caps)}

    def __repr__(self):
        return "<Weather %s at %.0f%% - snow %.2f - %s>" % (
            self.condition, self.intensity * 100.0, self.snow_depth,
            self.daylight_label())
