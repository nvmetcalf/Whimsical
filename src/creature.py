"""
WHIMSICAL FOREST - Creature Module

Nine mythological creatures (plus the odd ordinary rabbit) are hidden around the
forest before every round: behind tree trunks, under boulders, in the shadows
under the bridge and - for the water dwellers - just below the surface of the
river.  This module owns those creatures and everything the game needs to know
about them:

* :class:`Creature` - one animal: where it is concealed, how it wanders or flees,
  what it is worth and which frame of its little bob to draw right now.
* :class:`CreatureManager` - the roster for a single round: it claims hiding
  spots from the :class:`forest.Forest`, hands out the "something rustles in the
  leaves..." hints, reveals creatures when the hero presses the check key, keeps
  the score and knows when the forest has been fully mapped.

The hiding rules come from Section C of ``macro_architecture.md``:

    Inside trees (behind trunk), under boulders (partially visible), under
    bridges (hanging from structure), in rivers (water creatures only)

:mod:`forest` already registers a :class:`forest.TerrainObject` for every spot
and stores the exact crouch point in ``hide_offset``, so a creature simply sits
at ``spot.hide_point`` and the renderer's layering does the concealing.
"""
import math
import random

import pygame

import config
import logging_config
import sprites
from forest import HIDING_WEIGHTS

_logger = logging_config.get_logger("creature")

#: Sitting in a hiding spot, out of the hero's sight.
HIDDEN = "hidden"
#: Walking the forest floor of its own accord (used when a creature has no spot).
WANDER = "wander"
#: Just discovered: scampering for the edge of the world.
FLEEING = "fleeing"
#: On the wing.  Only creatures with wings reach this, and only by being
#: startled: a flushed creature circles off and comes down again somewhere else,
#: because a creature that left the world unfound would take the win with it.
AIRBORNE = "airborne"
#: Left the forest; no longer part of the round.
GONE = "gone"


#: Water dwellers - the only species allowed to hide in the river.
WATER_SPECIES = ("kraken",)
#: Species that perch high up, so trees suit them best.
CANOPY_SPECIES = ("fairy", "phoenix", "pegasus", "griffin", "bird")
#: Ground dwellers that squeeze under boulders and props.
GROUND_SPECIES = ("goblin", "minotaur", "rabbit", "fox", "dragon", "unicorn")

#: Species that answer a close approach by taking to the air rather than by
#: waiting to be found, read from :data:`config.FLYING_SPECIES`.  A dragon is
#: listed among the ground dwellers because that is where it squeezes into a
#: boulder nook, not because it has no wings.
FLYING_SPECIES = tuple(config.FLYING_SPECIES)


def can_fly(species) -> bool:
    """
    Report whether a species has wings and will use them when startled.

    @param species: Species name, any case
    @returns True when the creature should take off rather than be walked up to
    """
    return str(species or "").lower() in FLYING_SPECIES

#: Species that may be concealed in each kind of hiding spot.  An empty pool is
#: replaced by :data:`config.CREATURE_TYPES` so a stripped-down species list
#: still produces creatures instead of an empty forest.
SPOT_SPECIES = {
    "tree": CANOPY_SPECIES + GROUND_SPECIES,
    "boulder": GROUND_SPECIES,
    "bridge": GROUND_SPECIES + CANOPY_SPECIES,
    "river": WATER_SPECIES,
}

#: Order in which one creature of every habitat is guaranteed at spawn time, so
#: a round always contains at least one river and one bridge creature.
HABITAT_ORDER = ("river", "bridge", "boulder", "tree")

#: Frames in a creature's little idle/walk bob (matches the 4 wide sprite sheet).
ANIM_CYCLE = 4

#: A revealed creature that runs off is worth this much extra when it is caught
#: while escaping - quick fingers earn a bonus for the second press.
ESCAPE_BONUS = 2


def species_for_spot(kind: str, rng=None) -> str:
    """
    Pick a species that is comfortable hiding in a spot of *kind*.

    @param kind: Hiding spot kind: ``tree``, ``boulder``, ``bridge`` or ``river``
    @param rng: Random source, defaults to :func:`random.choice`
    @returns Species name found in :data:`config.CREATURE_SCORE_VALUES`
    """
    pool = [name for name in SPOT_SPECIES.get(str(kind), ())
            if name in config.CREATURE_SCORE_VALUES]
    if not pool:
        pool = [name for name in list(config.CREATURE_TYPES)
                + list(config.ANIMAL_TYPES)
                if name in config.CREATURE_SCORE_VALUES]
    if not pool:
        return "goblin"
    return (rng or random).choice(pool)


def score_for(creature_type: str) -> int:
    """
    Points a species is worth, falling back to :data:`config.DEFAULT_SCORE_VALUE`.

    @param creature_type: Species name
    @returns Integer score between 5 and 30 for the listed species
    """
    try:
        return int(config.CREATURE_SCORE_VALUES[str(creature_type).lower()])
    except (KeyError, TypeError, ValueError):
        return int(config.DEFAULT_SCORE_VALUE)


def _read_point(target) -> tuple:
    """
    Read an ``(x, y)`` pair out of just about anything the game passes around.

    Accepts plain points, rect-like sequences, :class:`pygame.Rect` objects and
    objects that name their own centre (``center``, ``position``,
    ``centerx``/``centery`` or ``rect``), which lets the creature code treat a
    :class:`player.Player`, a camera offset and a raw tuple identically.

    @param target: Point-like object to interpret
    @returns ``(x, y)`` as integers
    @raises ValueError: When no coordinates can be found
    """
    centre_x = getattr(target, "centerx", None)
    centre_y = getattr(target, "centery", None)
    if centre_x is not None and centre_y is not None:
        return (int(centre_x), int(centre_y))
    for attribute in ("center", "position", "ground_point", "rect"):
        candidate = getattr(target, attribute, None)
        if candidate is None:
            continue
        if attribute == "rect":
            return (int(candidate.centerx), int(candidate.centery))
        try:
            return (int(candidate[0]), int(candidate[1]))
        except (TypeError, IndexError, KeyError, ValueError):
            continue
    try:
        return (int(target[0]), int(target[1]))
    except (TypeError, IndexError, KeyError, ValueError):
        raise ValueError("Cannot read a point from %r" % (target,))


class Creature(object):
    """
    A single whimsical animal hidden somewhere in the forest.

    Most of a round is spent :data:`HIDDEN` inside a
    :class:`forest.TerrainObject`: the spot's ``hide_point`` marks the exact
    crouch position, and the renderer draws scenery after the creature so the
    trunk or boulder does the concealing.  When the hero presses the check key
    close by, :meth:`reveal` pops the creature out and it goes
    :data:`FLEEING` for :data:`config.FLEE_LIFETIME` frames until the budget
    runs out or it runs off the edge of the world - either way it becomes
    :data:`GONE` and stops being drawn.

    Creatures born without a spot - which happens when the forest has run out of
    free hiding places - live in the :data:`WANDER` state instead and pick a new
    heading every ``move_interval`` frames, matching the documented random-wander
    AI.

    @ivar rect: Draw/collision box in world coordinates
    @ivar creature_type: Species name, a key of
        :data:`config.CREATURE_SCORE_VALUES`
    @ivar state: Current entry of :data:`STATES`
    @ivar active: False once the creature has left the forest
    @ivar found: True once the hero discovered it
    @ivar spot: Hiding spot the creature occupies, or None
    """

    #: Frames spent scampering away after being revealed.
    flee_lifetime = config.FLEE_LIFETIME

    def __init__(self, creature_type: str = "goblin", spot=None, position=None,
                 size=None, speed=None, move_interval=None, rng=None,
                 frames=None, bounds=None):
        """
        Create a creature, tucked into *spot* when one is supplied.

        @param creature_type: Species name from :data:`config.CREATURE_TYPES`
        @param spot: :class:`forest.TerrainObject` to conceal the creature in
        @param position: ``(x, y)`` centre used when no spot is given
        @param size: ``(w, h)`` sprite size, defaults to CREATURE_SIZE
        @param speed: Pixels per 60 Hz frame while wandering
        @param move_interval: Frames between wander heading changes
        @param rng: Random source used for headings (defaults to :mod:`random`)
        @param frames: Pre-rendered ``{index: Surface}`` animation frames
        @param bounds: ``(width, height)`` of the world in pixels
        """
        self.creature_type = str(creature_type or "goblin").lower()
        self.rng = rng if rng is not None else random
        resolved = tuple(size or config.CREATURE_SIZE)
        self.size = (max(8, int(resolved[0])), max(8, int(resolved[1])))
        self.speed = float(config.CREATURE_SPEED if speed is None else speed)
        self.flee_speed = float(config.CREATURE_FLEE_SPEED)
        self.move_interval = max(1.0, float(config.MOVE_INTERVAL
                                            if move_interval is None
                                            else move_interval))
        self.move_timer = self.move_interval
        self.direction = (0.0, 0.0)
        self.score_value = score_for(self.creature_type)
        self.frames = dict(frames) if frames else {}
        self.animation_ms = 0.0
        self.frame_index = 0
        self.state = HIDDEN if spot is not None else WANDER
        self.active = True
        self.found = False
        self.bonus_awarded = False
        self.spot = None
        self.flee_timer = 0
        #: Pixels the creature is drawn above its own feet; zero on the ground.
        self.altitude = 0.0
        #: Frames left on the wing before it looks for somewhere to come down.
        self.air_timer = 0.0
        #: True once a flushed creature has decided to settle again.
        self.landing = False
        #: The tile chosen to come down on, as ``(x, y, spot)``; None to look.
        self._landing = None
        #: How many landings have gone looking for a tile and come back empty.
        self._landing_tries = 0
        #: Pixels per frame spent on the wing, where a walk is not enough.
        self.cruise_speed = float(config.FLY_CRUISE_SPEED)
        self.bounds = (int(bounds[0]), int(bounds[1])) if bounds else None
        self.rect = pygame.Rect(0, 0, self.size[0], self.size[1])
        point = position
        if point is None and spot is not None:
            point = spot.hide_point
        if point is None:
            point = (self.size[0] // 2, self.size[1] // 2)
        self._place(point)
        if spot is not None:
            self.hide_in(spot)

    # -- presentation ---------------------------------------------------------
    def load_frames(self) -> dict:
        """
        Render (and cache) the four frame bob for this species.

        @returns Mapping of frame index to :class:`pygame.Surface`
        """
        if not self.frames:
            self.frames = dict(
                (index, sprites.create_creature_sprite(self.creature_type,
                                                      index, self.size))
                for index in range(ANIM_CYCLE))
        return self.frames

    @property
    def sprite(self) -> pygame.Surface:
        """Current animation frame of this creature."""
        frames = self.load_frames()
        return frames.get(self.frame_index) or frames.get(0)

    @property
    def position(self) -> tuple:
        """``(x, y)`` centre of the creature in world pixels."""
        return (self.rect.centerx, self.rect.centery)

    @position.setter
    def position(self, point) -> None:
        """
        Move the creature so that its centre lands on ``point``.

        @param point: ``(x, y)`` centre in world pixels
        """
        self._place(point)

    @property
    def ground_point(self) -> tuple:
        """``(x, y)`` point where the creature's feet touch the grass."""
        return (self.rect.centerx, self.rect.bottom - 2)

    @property
    def hiding(self) -> bool:
        """True while the creature is concealed in a hiding spot."""
        return self.state == HIDDEN

    @property
    def fleeing(self) -> bool:
        """True while the creature is sprinting away from the hero."""
        return self.state == FLEEING

    @property
    def can_fly(self) -> bool:
        """True when this species has wings and startles into the air."""
        return can_fly(self.creature_type)

    #: How far, in world pixels, a creature on the wing will go to find ground
    #: worth coming down on.  Deliberately generous: coming down in the middle of
    #: a river costs the round a creature the hero can look at and never touch,
    #: so it is worth flying a few hundred pixels further to avoid that.
    LANDING_REACH = 520
    #: How far outside a creature's own box the hero counts as standing beside it.
    #: A hiding spot is allowed to put a creature half inside a trunk, where the
    #: hero's body will not fit, so "on the island the hero can walk" is judged
    #: from the ground just around its feet rather than from the exact square it
    #: occupies.  The margin is small on purpose: ground clean cut off behind a
    #: wall the hero cannot pass stays off limits.
    MAINLAND_MARGIN = 24
    #: How many times a creature will search for somewhere worth landing on
    #: before it gives up and comes down wherever it is.  A round has to be able
    #: to end, and an animal that stays aloft forever over a flooded island is a
    #: creature nobody can catch rather than a creature nobody can find.
    LANDING_TRIES = 6

    @property
    def airborne(self) -> bool:
        """True while the creature is on the wing and out of foot-chase reach."""
        return self.state == AIRBORNE

    @property
    def ground_rect(self) -> pygame.Rect:
        """
        The creature's box as though it were standing, ignoring its altitude.

        Depth sorting and the lasso both want the patch of ground a creature
        owns, not the place its sprite happens to be painted while aloft, so
        everything that reasons about the world reads this instead of :attr:`rect`.

        @returns Copy of :attr:`rect` with the lift taken back out
        """
        box = self.rect.copy()
        box.top += int(round(self.altitude))
        return box

    @property
    def visible(self) -> bool:
        """True while the creature still takes part in the round."""
        return self.state != GONE

    def _place(self, point) -> None:
        """
        Snap the draw box onto *point*.

        @param point: ``(x, y)`` world centre
        """
        self.rect.center = (int(round(float(point[0]))),
                            int(round(float(point[1]))))

    def distance_to(self, target) -> float:
        """
        Distance from the creature's centre to a point, rect or object.

        @param target: ``(x, y)`` point, rect-like box, or an object naming its
            own centre such as :class:`player.Player`
        @returns Distance in pixels
        """
        point = _read_point(target)
        return math.hypot(self.rect.centerx - point[0],
                          self.rect.centery - point[1])


    # -- hiding ---------------------------------------------------------------
    def hide_in(self, spot) -> None:
        """
        Conceal the creature inside *spot* and claim it for this round.

        @param spot: :class:`forest.TerrainObject` exposing ``hide_point``
        """
        if spot is None:
            return
        if self.spot is not None and self.spot is not spot:
            self.leave_spot()
        self.spot = spot
        spot.occupied_by = self
        self.state = HIDDEN
        self.flee_timer = 0
        self.direction = (0.0, 0.0)
        self.move_timer = self.move_interval
        self._place(spot.hide_point)

    def leave_spot(self, release: bool = True) -> None:
        """
        Give up the hiding spot so another creature can use it.

        @param release: False to leave the spot marked as occupied
        """
        spot = self.spot
        self.spot = None
        if spot is not None and release and spot.occupied_by is self:
            spot.occupied_by = None
        if self.state == HIDDEN:
            self.state = WANDER

    def reveal(self, from_point=None) -> bool:
        """
        Pop out of the hiding spot and bolt away from the hero.

        Every uncovered creature leaves the same way, wings or none, because the
        round is built to end when the last creature the hero found has vanished
        from sight.  Wings are what a creature uses to avoid being found in the
        first place - see :meth:`take_off` - not an escape from a catch that has
        already happened.

        @param from_point: Where the hero was standing; the creature runs the
            other way.  A random heading is used when it is omitted.
        @returns True when the creature was still in the forest
        """
        if self.state == GONE:
            return False
        self.leave_spot()
        self.found = True
        self.state = FLEEING
        self.flee_timer = max(1, int(self.flee_lifetime))
        self.altitude = 0.0
        self.landing = False
        self.air_timer = 0.0
        self._aim_away(from_point)
        return True

    def take_off(self, from_point=None) -> bool:
        """
        Leave the ground in a hurry and stay on the wing for a while.

        Being startled is not being found.  A creature that takes off because
        the hero walked up to it has not been uncovered and banks nothing, so it
        stays :attr:`found` False - and it never leaves the world while aloft,
        because a creature that flew away unfound would take the end of the
        round away with it.  That is the whole difference between this and
        :meth:`reveal`.  A flushed creature can still be caught by hand once the
        hero runs it down - it cruises at 2.4px a frame against the hero's 4 -
        so what the rope buys is the skipping of that errand, taking the
        creature down from a distance it has not yet objected to being at, and
        taking it down before it has abandoned the nook it would otherwise be
        found in again.

        @param from_point: Position to fly away from, or None for any heading
        @returns True when the creature left the ground
        """
        if self.state == GONE or not self.can_fly:
            return False
        self.leave_spot()
        self.state = AIRBORNE
        self.landing = False
        self.air_timer = max(1.0, float(config.FLY_RECOVER))
        self._aim_away(from_point)
        return True

    def land(self, spot=None) -> bool:
        """
        Come back down, into *spot* when there is a free one to drop into.

        A creature that has already been found does not get to hide again - it
        was uncovered once and the round remembers that - so it walks off into
        the same open life as any creature born without a nook.

        @param spot: Hiding spot to settle into, or None to stand its ground
        @returns True when the creature reached the ground
        """
        if self.state != AIRBORNE:
            return False
        self.altitude = 0.0
        self.landing = False
        self.air_timer = 0.0
        if spot is not None and not self.found:
            self.hide_in(spot)
            self.move_timer = self.move_interval
        else:
            self.state = WANDER
            self.move_timer = self.move_interval
        return True

    def retire(self) -> None:
        """Take the creature out of the forest for good."""
        self.leave_spot()
        self.state = GONE
        self.active = False
        self.direction = (0.0, 0.0)
        self.flee_timer = 0
        self.altitude = 0.0
        self.air_timer = 0.0
        self.landing = False

    def respawn(self, spot=None, position=None) -> None:
        """
        Put the creature back into play for a fresh round.

        @param spot: Hiding spot to settle into, or None to wander freely
        @param position: ``(x, y)`` to stand at when no spot is given
        """
        self.state = WANDER
        self.active = True
        self.found = False
        self.bonus_awarded = False
        self.flee_timer = 0
        self.altitude = 0.0
        self.air_timer = 0.0
        self.landing = False
        self.move_timer = self.move_interval
        self.frame_index = 0
        self.direction = (0.0, 0.0)
        if spot is not None:
            self.hide_in(spot)
        elif position is not None:
            self._place(position)

    def get_score_value(self) -> int:
        """
        Points this creature is worth, per :data:`config.CREATURE_SCORE_VALUES`.

        @returns Integer score
        """
        return int(self.score_value)

    # -- movement helpers -----------------------------------------------------
    def _uniform(self, low: float, high: float) -> float:
        """
        Draw a float from the creature's random source, whatever it provides.

        @param low: Lower bound
        @param high: Upper bound
        @returns Float in ``[low, high)``
        """
        draw = getattr(self.rng, "uniform", None)
        if callable(draw):
            return float(draw(low, high))
        draw = getattr(self.rng, "random", None)
        if not callable(draw):
            return (low + high) / 2.0
        return low + (high - low) * float(draw())

    def _choose_random_direction(self) -> None:
        """Roll a fresh wander heading and restart the wander timer."""
        angle = self._uniform(0.0, math.tau)
        self.direction = (math.cos(angle), math.sin(angle))
        self.move_timer = self.move_interval

    def _aim_away(self, from_point) -> None:
        """
        Point the creature away from *from_point* with a little scatter.

        @param from_point: Position to flee from, or None for any heading
        """
        if from_point is None:
            self._choose_random_direction()
            return
        point = _read_point(from_point)
        delta_x = self.rect.centerx - point[0]
        delta_y = self.rect.centery - point[1]
        if math.hypot(delta_x, delta_y) < 1.0:
            self._choose_random_direction()
            return
        angle = math.atan2(delta_y, delta_x) + self._uniform(-0.35, 0.35)
        self.direction = (math.cos(angle), math.sin(angle))
        self.move_timer = self.move_interval

    def _on_hero_ground(self, forest, centre_x: float, centre_y: float) -> bool:
        """
        Report whether the hero could stand where this creature is standing.

        Stranded ground - a pocket of grass the flood fill from the spawn cannot
        reach, walled either by water or by ground too narrow for the hero's body -
        is impassable to creatures.  Not "avoid where convenient": the spot is not
        offered to a flyer, and a walker will not step into it.  A creature has a
        smaller body than the hero, so a gap it can slip through is no proof the
        hero can follow, which is how a round ends up with a creature on ground
        nobody can arrive at.  Swimmers are the exception by nature: open water is
        never ground the hero can stand on, and their rule is the rope's reach,
        which keeps them off the far side of the channel and near the bank the hero
        is standing on.

        @param forest: World consulted through its ``reachable_in`` method
        @param centre_x: Position x in world pixels
        @param centre_y: Position y in world pixels
        @returns True when the hero could stand on or beside the creature
        """
        ashore = getattr(forest, "reachable_in", None)
        if not callable(ashore) or self.creature_type in WATER_SPECIES:
            return True
        probe = pygame.Rect(0, 0, self.size[0], self.size[1])
        probe.center = (int(round(centre_x)), int(round(centre_y)))
        probe.inflate_ip(self.MAINLAND_MARGIN * 2, self.MAINLAND_MARGIN * 2)
        return bool(ashore(probe))

    def _clear_at(self, centre_x: float, centre_y: float, forest) -> bool:
        """
        Report whether the creature could occupy a position.

        @param centre_x: Proposed centre x in world pixels
        @param centre_y: Proposed centre y in world pixels
        @param forest: Forest consulted through its ``is_blocked`` method;
            anything without one (including None) lets the creature through
        @returns True when nothing solid is in the way and the hero could still
            stand where the creature is standing
        """
        is_blocked = getattr(forest, "is_blocked", None)
        if not callable(is_blocked):
            return True
        probe = pygame.Rect(0, 0, self.size[0], self.size[1])
        probe.center = (int(round(centre_x)), int(round(centre_y)))
        if bool(is_blocked(probe)):
            return False
        return self._on_hero_ground(forest, centre_x, centre_y)

    def _step(self, distance: float, forest=None, clamp: bool = True) -> bool:
        """
        Slide along the current heading, one axis at a time.

        Separating the axes is what stops a fleeing creature from snagging on a
        tree trunk: it slides along the obstacle instead of stalling.

        @param distance: Pixels to travel this step
        @param forest: Forest used for collision tests
        @param clamp: False to let the creature leave the world (fleeing)
        @returns True when the creature actually moved
        """
        vector = self.direction
        if distance <= 0.0 or not (vector[0] or vector[1]):
            return False
        centre_x = float(self.rect.centerx)
        centre_y = float(self.rect.centery)
        moved = False
        delta_x = vector[0] * distance
        if delta_x and self._clear_at(centre_x + delta_x, centre_y, forest):
            centre_x += delta_x
            moved = True
        delta_y = vector[1] * distance
        if delta_y and self._clear_at(centre_x, centre_y + delta_y, forest):
            centre_y += delta_y
            moved = True
        if clamp and self.bounds:
            half_w = self.size[0] / 2.0
            half_h = self.size[1] / 2.0
            limit_x = max(half_w, self.bounds[0] - half_w)
            limit_y = max(half_h, self.bounds[1] - half_h)
            centre_x = min(max(centre_x, half_w), limit_x)
            centre_y = min(max(centre_y, half_h), limit_y)
        self.rect.center = (int(round(centre_x)), int(round(centre_y)))
        return moved

    def _flee_headings(self):
        """
        The headings a fleeing creature may try, its own heading first.

        @returns Iterator of ``(dx, dy)`` unit vectors, in the order to try them
        """
        base = math.atan2(self.direction[1], self.direction[0])
        for turn in (0.0, math.pi / 2.0, -math.pi / 2.0, math.pi * 0.75,
                     -math.pi * 0.75, math.pi):
            yield (math.cos(base + turn), math.sin(base + turn))

    def _flee_step(self, distance: float, forest) -> bool:
        """
        Move a fleeing creature, keeping a swimmer inside the rope's reach.

        Everything with legs runs a straight line for the horizon and leaves the
        island, which is the round's way of punishing a hero who was too slow.  A
        swimmer is a different case: it is already standing in the one element the
        hero cannot follow it into, so a kraken that bolts up the middle of a wide
        river has escaped in a way no player can answer - visible from the bank,
        uncatchable, for the rest of the round.  A water creature therefore flees
        only as far as the shore still reaches, turning to run along the bank when
        straight ahead would carry it out of the rope; it keeps swimming, and it
        stays catchable.

        @param distance: Pixels to travel this step
        @param forest: World the rope is measured against, None for no rule
        @returns True when the creature moved
        """
        if forest is None or self.creature_type not in WATER_SPECIES:
            return self._step(distance, forest=None, clamp=False)
        for heading in self._flee_headings():
            ahead = (self.rect.centerx + heading[0] * distance,
                     self.rect.centery + heading[1] * distance)
            if not self._ground_is_valid(forest, ahead):
                continue
            self.direction = heading
            return self._step(distance, forest=None, clamp=True)
        return False

    def _off_world(self) -> bool:
        """
        Report whether the creature has completely left the known world.

        @returns True when it is beyond every edge of :attr:`bounds`
        """
        if not self.bounds:
            return False
        width, height = self.bounds
        return (self.rect.right < 0 or self.rect.bottom < 0
                or self.rect.left > width or self.rect.top > height)

    # -- simulation -----------------------------------------------------------
    def _advance_animation(self, dt: float) -> None:
        """
        Tick the idle/walk bob, which keeps going even while the creature sits.

        @param dt: Step size in 60 Hz frames
        """
        self.animation_ms += float(dt) * (1000.0 / max(1, int(config.FPS)))
        total = max(1, len(self.load_frames()) or ANIM_CYCLE)
        step = max(1, int(config.ANIMATION_STEP_MS))
        self.frame_index = int(self.animation_ms // step) % total

    def update(self, width: int = None, height: int = None, forest=None,
               dt: float = 1.0, target=None) -> pygame.Rect:
        """
        Advance one step of the creature's quiet life.

        Hidden creatures only bob in place, wandering creatures take a random
        walk that respects terrain, fleeing creatures tear a straight line for
        the horizon, and winged creatures on the wing steer off the ground and
        away from *target* - the one state that does not end in the creature
        leaving, because the hero still has to be allowed to catch it.

        @param width: World width in pixels, keeps the creature indoors
        @param height: World height in pixels
        @param forest: :class:`forest.Forest` consulted for collisions
        @param dt: Step size in 60 Hz frames
        @param target: The hero, used as the thing to get away from while aloft
        @returns The creature's rect after the update
        """
        if self.state == GONE:
            return self.rect
        if width is not None and height is not None:
            self.bounds = (int(width), int(height))
        self._advance_animation(dt)
        if self.state == HIDDEN:
            return self.rect
        if self.state == AIRBORNE:
            self._update_flight(dt, target, forest)
            return self.rect
        if self.state == FLEEING:
            self.flee_timer -= float(dt)
            self._flee_step(self.flee_speed * float(dt), forest)
            if self.flee_timer <= 0.0 or self._off_world():
                self.retire()
            return self.rect
        self.move_timer -= float(dt)
        if self.move_timer <= 0.0:
            self._choose_random_direction()
        if not self._step(self.speed * float(dt), forest=forest):
            self._choose_random_direction()
        return self.rect

    def _aim_towards(self, point) -> None:
        """
        Turn to head for *point*: the counterpart of :meth:`_aim_away`.

        @param point: ``(x, y)`` in world pixels to steer toward
        """
        over = float(point[0]) - self.rect.centerx
        down = float(point[1]) - self.rect.centery
        length = math.hypot(over, down)
        if length < 1.0:
            self.direction = (0.0, 0.0)
            return
        self.direction = (over / length, down / length)

    def _ground_is_valid(self, forest, point=None) -> bool:
        """
        Report whether *point* is ground this creature could be set down on.

        Open water is the disqualification.  A creature standing in it is out of
        reach of the hero's feet and out of reach of the rope, which is paid out
        from the bank, so it spends the rest of the round visible and uncatchable
        - a worse outcome for the player than a creature they never found at all.
        The ground also has to be within reach of the rope, or the creature has
        hidden somewhere unwinnable rather than merely secret.  Scenery is no
        bar: a creature is meant to stand behind a trunk, and being half a tree is
        the entire point of a hiding spot.

        @param forest: World to ask, or None when there is nothing to ask
        @param point: ``(x, y)`` to test; the creature's own feet by default
        @returns True when a creature could be put there and still be catchable
        """
        if forest is None:
            return True
        point = self.ground_point if point is None else point
        probe = pygame.Rect(0, 0, self.size[0], self.size[1])
        probe.center = (int(round(point[0])), int(round(point[1])))
        in_water = getattr(forest, "in_water", None)
        if (callable(in_water) and self.creature_type not in WATER_SPECIES
                and in_water(probe)):
            return False
        if not self._on_hero_ground(forest, point[0], point[1]):
            # Dry ground is not enough: it has to be ground the hero can walk to.
            # `reachable_in` is judged against the flood fill from the spawn point,
            # so this is the same island mass the hero started on, and a pocket of
            # grass behind a wall the hero's body cannot fit through is off limits
            # however near the rope could reach.  A creature the player can look at
            # and never walk to is a worse outcome than one they never find.
            return False
        standing = getattr(forest, "standing_distance", None)
        if not callable(standing):
            return True
        # Measured the way the rope is measured: the hero has to be able to stand
        # somewhere the loop can reach, which is the rope's reach plus the radius
        # around the creature that counts as having hold of it.  Asking whether
        # the hero can stand on the creature's own square would be both stricter
        # than the game and wrong, since a hero stands beside a thing, never
        # inside it.
        try:
            return standing((point[0], point[1]),
                            limit=(config.LASSO_RANGE
                                   + int(config.LASSO_GRAB_RADIUS))) is not None
        except TypeError:      # a forest that wants the point another way
            return False        # and stay up: an unreachable landing is the worse
                                # outcome, and this is the bug case, not the stub

    def _find_landing(self, forest, reach: int = None):
        """
        Choose the tile to come down on, out of tiles fit to spawn a creature.

        Hiding spots are the tiles the world's own builder was willing to put a
        creature on, so the nearest one that is dry and walkable to settles the
        question outright whenever one is within reach.  When none is, dry ground
        is searched outward in rings, which asks the same question of the terrain
        rather than of the scenery.

        @param forest: World to ask, or None for no opinion at all
        @param reach: How far to look, defaulting to :attr:`LANDING_REACH`; a
            caller that has run out of nearer choices may hand it the world
        @returns ``(x, y, spot)`` where *spot* may be None, or None to stay up
        """
        if forest is None:
            return None
        reach = int(self.LANDING_REACH if reach is None else reach)
        best, best_gap = None, None
        spots = getattr(forest, "free_hiding_spots", None)
        if callable(spots):
            for spot in spots():
                hide = getattr(spot, "hide_point", None)
                if hide is None:
                    continue
                gap = math.hypot(hide[0] - self.rect.centerx,
                                 hide[1] - self.rect.centery)
                if gap > reach:
                    continue
                if best_gap is not None and gap >= best_gap:
                    continue
                if not self._ground_is_valid(forest, (hide[0], hide[1])):
                    continue
                best, best_gap = (hide[0], hide[1], spot), gap
        if best is not None:
            return best
        step = max(24, int(self.size[0]))
        for radius in range(step, reach + step, step):
            for spoke in range(8):
                angle = spoke * math.tau / 8.0
                over = self.rect.centerx + radius * math.cos(angle)
                down = self.rect.centery + radius * math.sin(angle)
                if self.bounds and not (0 <= over <= self.bounds[0]
                                        and 0 <= down <= self.bounds[1]):
                    continue
                if self._ground_is_valid(forest, (over, down)):
                    return (over, down, None)
        return None

    def _world_reach(self) -> int:
        """
        How far a landing may be hunted for when nothing nearer will do.

        A flyer that cannot find anywhere fit to land on within
        :attr:`LANDING_REACH` used to come down wherever its nerve ran out, and
        the ground it settled on was then its own business - which is how a
        creature spent the rest of the round standing in a river, visible from the
        bank and uncatchable.  Searching the whole island once is the cheaper
        outcome: a phoenix that has to cross the world to find a dry, walkable
        shore is a little theatre, while a creature the hero can never reach is a
        broken round.

        @returns The island's diagonal in pixels, so the search is the world
        """
        if not self.bounds:
            return int(self.LANDING_REACH) * 4
        return int(math.hypot(self.bounds[0], self.bounds[1])) + int(self.size[0])

    def _over_landing(self) -> bool:
        """
        Report whether the creature is above the tile it chose to land on.

        @returns True when close enough to let go of the air and arrive on it
        """
        if not self._landing:
            return False
        gap = math.hypot(self._landing[0] - self.rect.centerx,
                         self._landing[1] - self.rect.centery)
        return gap <= max(18.0, self.cruise_speed * 3.0)

    def _update_flight(self, dt: float, target=None, forest=None) -> None:
        """
        Stay on the wing: climb, keep the hero at arm's length, then settle on
        ground a creature could actually have been put on.

        Wings go over things rather than round them, so the forest is not
        consulted for collisions here the way it is on foot - a phoenix does not
        shoulder past a trunk.  It is consulted for the landing, which is the one
        moment a flyer has to agree with the ground.  This used to touch down
        wherever the creature's nerve ran out, and a creature that came down in a
        river could be looked at from the bank for the rest of the round without
        ever being caught.  So a creature coming down picks a tile, flies to it,
        and only then lets go of the air.

        @param dt: Step size in 60 Hz frames
        @param target: The hero to keep away from, when known
        @param forest: World consulted for the landing; None to land anywhere
        """
        step = max(0.0, float(dt))
        self.air_timer -= step
        if self.air_timer <= 0.0 and not self.landing:
            self.landing = True
            # A fresh attempt.  The count of searches that came back empty is
            # deliberately not reset here: it is the only thing standing between a
            # creature and circling a flooded island forever, and handing it a new
            # allowance every time it looked up would be a very polite way of
            # never coming down.
            self._landing = None
        if self.landing:
            if self._landing is None:
                if (self._landing_tries >= self.LANDING_TRIES
                        and forest is not None):
                    # Out of patience, and nothing within reach of where it is
                    # flying.  Hunting the whole island once beats the old habit
                    # of coming down wherever the nerve ran out.
                    self._landing = self._find_landing(forest,
                                                       self._world_reach())
                else:
                    self._landing = self._find_landing(forest)
                if self._landing is None and forest is not None:
                    self._landing_tries += 1
            if (self._landing is None and forest is not None
                    and self._landing_tries < self.LANDING_TRIES):
                # Nothing worth landing on is within reach, so stay up and look
                # again shortly.  The looking is capped, because an island that
                # offers no dry ground anywhere has to end somehow, and a wet
                # creature still beats a creature that never comes down at all.
                self.air_timer = max(self.air_timer,
                                     float(config.FLY_RECOVER) * 0.5)
                self.landing = False
            elif self._landing is not None:
                self._aim_towards(self._landing)
            elif target is not None:
                self._aim_away(target)
        elif target is not None:
            self._aim_away(target)
        elif not (self.direction[0] or self.direction[1]):
            self._choose_random_direction()
        # The height eases in and out over a few frames rather than snapping,
        # so a creature is seen to climb and to settle instead of blinking
        # between two altitudes.
        glide = max(1.0, float(config.FLY_GLIDE_FRAMES))
        rate = float(config.FLY_ALTITUDE) / glide * step
        goal = float(config.FLY_ALTITUDE)
        if self.landing:
            # Coming down is two moves rather than one: hold the height until the
            # chosen tile is underneath, then let go.  Dropping the instant the
            # creature decided to land would set it down a long way short of the
            # bank it had its eye on, which is the very thing being avoided.
            if (self._over_landing() or forest is None
                    or (self._landing_tries >= self.LANDING_TRIES
                        and self._landing is None)):
                # The height is given up short of the chosen tile only when the
                # whole world has been searched and offers nowhere at all, which
                # is the one case where coming down anywhere beats staying up.
                goal = 0.0
            else:
                goal = float(self.altitude)
        if self.altitude < goal:
            self.altitude = min(goal, self.altitude + rate)
        elif self.altitude > goal:
            self.altitude = max(goal, self.altitude - rate)
        self._step(self.cruise_speed * step, forest=None, clamp=True)
        if self.landing and self.altitude <= 0.5:
            spot = self._landing[2] if self._landing else None
            self._landing = None
            # Touching down is the only thing that clears the count: the next time
            # this creature is startled it gets a full allowance of looking again.
            self._landing_tries = 0
            # Coming down onto the chosen tile is the creature's own business.
            # Where it goes from bare ground afterwards is the manager's, since
            # the manager is what owns the hiding spots.
            self.land(spot)

    # -- drawing --------------------------------------------------------------
    def draw(self, screen, camera=None) -> None:
        """
        Blit the current frame, lifting it when the creature is on the wing.

        A flying creature is drawn where it really is while its shadow stays on
        the grass where its feet would be.  That gap is what tells the player the
        creature has left the earth, and it is what makes a rope passing
        underneath one read as passing underneath rather than into.

        @param screen: Destination display surface
        @param camera: :class:`forest.Camera` mapping world to window space
        """
        image = self.sprite
        if image is None:
            return
        lift = int(round(self.altitude))
        box = self.rect if lift <= 0 else self.rect.move(0, -lift)
        if lift > 0:
            self._draw_shadow(screen, camera)
        if camera is not None:
            screen.blit(image, camera.to_screen(box))
        else:
            screen.blit(image, box)

    def _draw_shadow(self, screen, camera) -> None:
        """
        Drop a soft ellipse on the ground beneath a creature in the air.

        The patch shrinks as the creature climbs, which is the one cue a player
        reads while something is moving overhead.

        @param screen: Destination display surface
        @param camera: :class:`forest.Camera` mapping world to window space
        """
        lift = max(1, int(round(self.altitude)))
        ceiling = max(1, int(config.FLY_ALTITUDE))
        scale = max(0.35, 1.0 - 0.55 * min(1.0, lift / float(ceiling)))
        width = max(6, int(round(self.size[0] * 0.52 * scale)))
        height = max(3, int(round(width * 0.42)))
        point = self.ground_point
        if camera is not None:
            point = camera.world_to_screen(point)
        shadow = pygame.Surface((width, height), pygame.SRCALPHA)
        pygame.draw.ellipse(shadow, (18, 24, 16, 92), shadow.get_rect())
        screen.blit(shadow, (int(round(point[0] - width / 2.0)),
                             int(round(point[1] - height / 2.0))))

    def draw_hint(self, screen, camera=None, time_ms: int = 0) -> None:
        """
        Draw the pulsing marker telling the hero a spot is worth a look.

        @param screen: Destination display surface
        @param camera: Optional camera used to place the marker
        @param time_ms: Animation clock in milliseconds
        """
        marker = sprites.create_creature_hint_sprite()
        pulse = 0.5 + 0.5 * math.sin(float(time_ms) / 260.0)
        marker.set_alpha(int(80 + 130 * pulse))
        top_left = (self.rect.centerx - marker.get_width() // 2,
                    self.rect.top - marker.get_height() - 2)
        if camera is not None:
            top_left = camera.world_to_screen(top_left)
        screen.blit(marker, top_left)

    # -- introspection --------------------------------------------------------
    def status(self) -> dict:
        """
        Summarise the creature for logs and the debug overlay.

        @returns Dict of species, state, score, position and hiding spot kind
        """
        return {'type': self.creature_type, 'state': self.state,
                'found': self.found, 'score': int(self.score_value),
                'position': self.position,
                'spot': self.spot.kind if self.spot is not None else None}

    def __repr__(self):
        return "<Creature %s %s at (%d, %d)%s>" % (
            self.creature_type, self.state, self.rect.centerx,
            self.rect.centery, " found" if self.found else "")


class CreatureManager(object):
    """
    Every creature hidden in one forest, plus the rules that uncover them.

    The manager owns a single round: it claims hiding spots from the forest,
    places a creature in each, and then answers the three questions the game
    loop asks each frame - what does the hero notice right now
    (:meth:`hint_for`), what happens when they press the check key
    (:meth:`check`), and when is the forest completely mapped
    (:meth:`all_found`).

    Scoring follows the design document: each species is worth its
    :data:`config.CREATURE_SCORE_VALUES` entry the first time it is discovered,
    and :data:`ESCAPE_BONUS` extra if the hero catches it a second time while it
    is still in full flight.

    @ivar creatures: Every creature placed for the current round
    @ivar spawned_creatures: How many creatures the round started with
    @ivar found_creatures: How many have been discovered
    @ivar score: Points collected so far
    """

    #: Pixels at which an environmental hint starts being shown.
    HINT_RANGE = max(110, int(config.CHECK_RANGE) * 2)
    #: Pixels the check key reaches; matches :data:`config.CHECK_RANGE`.
    CHECK_RANGE = int(config.CHECK_RANGE)
    #: Creatures allowed to wander in the open when the forest has no free spot.
    MAX_LOOSE = 3
    #: Loose creatures dive for the nearest free spot when the hero gets this close.
    SETTLE_RANGE = 150
    #: Flavour text for a creature that is out in the open rather than hidden.
    OPEN_HINT_TEXT = "Something is padding about in the open..."
    #: Box used to probe for grass clear enough for a loose creature to stand on.
    CREATURE_SIZE = config.CREATURE_SIZE

    def __init__(self, forest=None, settings=None, count: int = None,
                 seed: int = None, rng=None, bounds=None):
        """
        Build a roster, hiding creatures straight away when a forest is given.

        @param forest: :class:`forest.Forest` providing the hiding spots
        @param settings: :class:`settings.GameSettings` read for creature count
            and difficulty (wander cadence)
        @param count: Override the number of creatures to hide
        @param seed: Seed for the manager's own random source
        @param rng: Existing random source, wins over *seed*
        @param bounds: ``(width, height)`` override for the world size
        """
        self.rng = rng if rng is not None else (random.Random(seed)
                                                if seed is not None
                                                else random.Random())
        self.settings = settings
        self.forest = forest
        self.creatures = []
        self.spawned_creatures = 0
        self.found_creatures = 0
        self.score = 0
        self.emptied_spots = set()
        self.total = self._resolve_count(count)
        self.hint_range = int(self._setting("hint_range", self.HINT_RANGE))
        self.check_range = int(self._setting("check_range", self.CHECK_RANGE))
        self.move_interval = self._resolve_move_interval(settings)
        self.speed = self._resolve_speed(settings)
        self.bounds = (int(bounds[0]), int(bounds[1])) if bounds else None
        if self.bounds is None:
            self.bounds = self._forest_bounds(forest)
        if forest is not None:
            self.spawn(forest, self.total)

    # -- configuration --------------------------------------------------------
    def _resolve_count(self, count=None) -> int:
        """
        Work out how many creatures to hide, clamped to the settings range.

        @param count: Explicit override, may be None
        @returns Creature count between MIN and MAX_CREATURE_COUNT
        """
        low = int(config.MIN_CREATURE_COUNT)
        high = max(low, int(config.MAX_CREATURE_COUNT))
        if count is None:
            count = getattr(self.settings, "creature_count", None) \
                if self.settings is not None else None
        if count is None:
            count = config.DEFAULT_CREATURE_COUNT
        try:
            count = int(count)
        except (TypeError, ValueError):
            count = int(config.DEFAULT_CREATURE_COUNT)
        return max(low, min(high, count))

    def _resolve_move_interval(self, settings=None) -> float:
        """
        Wander cadence for this round, taken from the difficulty setting.

        @param settings: :class:`settings.GameSettings`, may be None
        @returns Frames between wander heading changes
        """
        interval = getattr(settings, "move_interval", None) if settings else None
        if interval is None and settings is not None:
            getter = getattr(settings, "get", None)
            difficulty = getter("difficulty") if callable(getter) else None
            table = getattr(config, "MOVE_INTERVAL_BY_DIFFICULTY", {})
            interval = table.get(str(difficulty)) if difficulty is not None \
                else None
        if interval is None:
            interval = config.MOVE_INTERVAL
        try:
            interval = float(interval)
        except (TypeError, ValueError):
            interval = float(config.MOVE_INTERVAL)
        return max(1.0, interval)

    def _resolve_speed(self, settings=None) -> float:
        """
        Roaming speed for this round, taken from the spawn rate setting.

        @param settings: :class:`settings.GameSettings`, may be None
        @returns Pixels per 60 Hz frame while a creature wanders
        """
        rate = getattr(settings, "spawn_rate", None) if settings else None
        if rate is None and settings is not None:
            getter = getattr(settings, "get", None)
            rate = getter("spawn_rate") if callable(getter) else None
        table = getattr(config, "CREATURE_SPEED_BY_SPAWN_RATE", {})
        factor = table.get(str(rate)) if rate is not None else None
        if factor is None:
            factor = 1.0
        try:
            factor = float(factor)
        except (TypeError, ValueError):
            factor = 1.0
        return max(0.2, float(config.CREATURE_SPEED) * factor)

    @staticmethod
    def _forest_bounds(forest):
        """
        Read the world size off a forest-like object.

        @param forest: Object with ``width``/``height`` attributes, may be None
        @returns ``(width, height)`` or None when unavailable
        """
        if forest is None:
            return None
        try:
            return (int(forest.width), int(forest.height))
        except (AttributeError, TypeError, ValueError):
            return None

    def _setting(self, name, default):
        """
        Read an optional attribute from the settings object.

        @param name: Attribute name such as ``hint_range``
        @param default: Value used when the settings object lacks the attribute
        @returns The stored value, or *default*
        """
        value = getattr(self.settings, name, default) if self.settings else default
        try:
            return float(value)
        except (TypeError, ValueError):
            return float(default)

    # -- spawning -------------------------------------------------------------
    def spawn(self, forest=None, count: int = None) -> int:
        """
        Hide a fresh set of creatures, dropping anything from a previous round.

        One creature of every habitat the forest actually offers is placed first,
        so a round always contains the full menu of hiding places; the remaining
        slots are drawn by habitat weight.  When the forest runs out of free
        spots the last few creatures are left to wander in the open - at most
        :data:`MAX_LOOSE` of them, so the hero is never chased by a stampede.

        @param forest: Forest to hide creatures in, defaults to :attr:`forest`
        @param count: How many creatures to place, defaults to the settings value
        @returns Number of creatures now in play
        """
        forest = forest if forest is not None else self.forest
        if forest is None:
            _logger.warning("No forest available - nothing to hide")
            return 0
        self.forest = forest
        bounds = self._forest_bounds(forest)
        if bounds:
            self.bounds = bounds
        self.clear()
        wanted = self._resolve_count(count)
        self.total = wanted
        available = self._spots_by_kind(forest)
        taken = set()
        loose = 0
        for kind in self._plan_kinds(available, wanted):
            spot = self._claim_spot(forest, available, kind, taken)
            if spot is None:
                if loose >= self.MAX_LOOSE:
                    continue
                loose += 1
            creature = self._make_creature(spot, forest)
            if spot is not None:
                taken.add(id(spot))
            self.creatures.append(creature)
        self.found_creatures = 0
        self.score = 0
        self.spawned_creatures = len(self.creatures)
        _logger.info("Hid %d creatures (%d in the open) among %d hiding spots",
                     self.spawned_creatures, loose,
                     len(getattr(forest, "hiding_spots", []) or []))
        return self.spawned_creatures

    def set_count(self, count: int) -> int:
        """
        Remember a new creature count, used when the options menu is confirmed.

        The roster of a round in progress is left alone - hiding or removing
        creatures mid-run would make the progress shown on the HUD untrue. The
        new count is picked up by the next :meth:`spawn`.

        @param count: Requested creatures per round
        @returns The clamped count now stored
        """
        self.total = self._resolve_count(count)
        return self.total

    def apply_rules(self, move_interval: float = None, speed: float = None,
                    creatures: list = None) -> int:
        """
        Push fresh cadence settings into the creatures already in play.

        Called when the options screen is confirmed mid-round: difficulty and
        spawn rate should be felt straight away, so every creature re-reads how
        fast it pads about and how often it re-rolls its heading.

        @param move_interval: Frames between wander heading changes, or None
        @param speed: Pixels per 60 Hz frame while wandering, or None
        @param creatures: Roster to update, defaults to :attr:`creatures`
        @returns Number of creatures touched
        """
        roster = self.creatures if creatures is None else list(creatures)
        interval = None if move_interval is None else max(1.0,
                                                          float(move_interval))
        pace = None if speed is None else max(0.2, float(speed))
        touched = 0
        for critter in roster:
            if interval is not None:
                critter.move_interval = interval
                critter.move_timer = min(float(critter.move_timer), interval)
            if pace is not None:
                critter.speed = pace
            touched += 1
        if interval is not None:
            self.move_interval = interval
        if pace is not None:
            self.speed = pace
        _logger.debug("Applied cadence to %d creature(s): interval=%s speed=%s",
                      touched, interval, pace)
        return touched

    def apply_settings(self, settings=None) -> dict:
        """
        Re-read every creature-related setting and push the cadence live.

        Used when the options screen is confirmed: the settings object is shared,
        so the manager only has to re-derive what difficulty and spawn rate mean
        and hand the results to the creatures already in play.

        @param settings: Fresh :class:`settings.GameSettings`, defaulting to the
            object this manager was built with
        @returns Dict describing the rules now in force
        """
        store = settings if settings is not None else self.settings
        if store is not None:
            self.settings = store
        self.apply_rules(self._resolve_move_interval(store),
                         self._resolve_speed(store))
        rules = {"move_interval": self.move_interval, "speed": self.speed,
                 "count": self.total}
        _logger.info("Creature rules refreshed: %s", rules)
        return rules

    def spawn_creatures(self, forest=None, count: int = None) -> int:
        """
        Hide the round's creatures - the name the module docstring promises.

        @param forest: Forest to hide creatures in, defaults to :attr:`forest`
        @param count: How many creatures to place
        @returns Number of creatures now in play
        """
        return self.spawn(forest, count)

    def ai_movement(self, target=None, dt: float = 1.0, forest=None) -> None:
        """
        Let the roster react to the hero, the AI half of the update loop.

        Only creatures caught in the open change course, and only to dive into
        the nearest free hiding spot as the hero walks up.

        @param target: Hero position source, None skips the reaction
        @param dt: Step size in 60 Hz frames, accepted for symmetry
        @param forest: Forest offering the hiding spots
        """
        if target is None:
            return
        self._settle_loose_creatures(
            target, forest if forest is not None else self.forest)

    def clear(self) -> None:
        """Remove every creature and hand the hiding spots back to the forest."""
        for creature in self.creatures:
            creature.leave_spot()
        self.creatures = []
        self.spawned_creatures = 0
        self.emptied_spots = set()

    def reset(self, forest=None, count: int = None) -> int:
        """
        Start a brand new round, optionally in a freshly generated forest.

        @param forest: Forest to use, defaults to the current one
        @param count: Creature count override for the new round
        @returns Number of creatures hidden by the new round
        """
        self.found_creatures = 0
        self.score = 0
        self.emptied_spots = set()
        return self.spawn(forest, count)

    def _spot_is_findable(self, forest, spot) -> bool:
        """
        Report whether the hero could ever reveal a creature hidden on *spot*.

        @param forest: Forest offering the spot
        @param spot: Candidate hiding spot
        @returns True when a creature hidden here can still be found
        """
        tester = getattr(forest, "checkable", None)
        if not callable(tester):
            return True  # a forest that cannot say is taken at its word
        return bool(tester(spot, self.check_range))

    def _spots_by_kind(self, forest) -> dict:
        """
        Snapshot the hiding spots on offer, bucketed by habitat kind.

        Spots the hero could never walk to are dropped here as a second line of
        defence: the generator already refuses to register them, but a forest
        built elsewhere must still not be able to hand out a creature that
        nobody can find.

        @param forest: Forest to query
        @returns ``{kind: [spot, ...]}`` covering :data:`config.HIDING_SPOT_TYPES`
        """
        bucketed = {}
        lister = getattr(forest, "hiding_spots_for", None)
        if not callable(lister):
            return bucketed
        for kind in config.HIDING_SPOT_TYPES:
            try:
                found = lister([kind]) or []
            except TypeError:  # a forest that cannot filter by kind
                found = [spot for spot in (lister() or [])
                         if getattr(spot, "kind", None) == kind]
            bucketed[kind] = [spot for spot in found
                              if self._spot_is_findable(forest, spot)]
        return bucketed

    def _plan_kinds(self, available, wanted: int) -> list:
        """
        Choose a habitat for every creature, guaranteeing variety first.

        @param available: ``{kind: [spot, ...]}`` from :meth:`_spots_by_kind`
        @param wanted: Number of creatures the round wants
        @returns List of habitat kinds, one entry per creature to place
        """
        wanted = max(0, int(wanted))
        plan = [kind for kind in HABITAT_ORDER if available.get(kind)][:wanted]
        while len(plan) < wanted:
            kind = self._draw_kind(available)
            if kind is None:
                break
            plan.append(kind)
        return plan

    def _draw_kind(self, available) -> str:
        """
        Roll a habitat weighted like :data:`forest.HIDING_WEIGHTS`.

        @param available: ``{kind: [spot, ...]}`` snapshot of spots on offer
        @returns Habitat kind, or None when the forest has nothing left
        """
        kinds = [kind for kind in config.HIDING_SPOT_TYPES
                 if available.get(kind)]
        if not kinds:
            return None
        weights = [max(1, int(HIDING_WEIGHTS.get(kind, 1))) for kind in kinds]
        roll = float(self.rng.random()) * float(sum(weights))
        cursor = 0.0
        for kind, weight in zip(kinds, weights):
            cursor += float(weight)
            if roll <= cursor:
                return kind
        return kinds[-1]

    def _claim_spot(self, forest, available, kind, taken):
        """
        Reserve a free hiding spot, preferring the requested habitat.

        @param forest: Forest consulted when the wanted habitat is full
        @param available: ``{kind: [spot, ...]}`` snapshot taken this spawn
        @param kind: Preferred habitat kind
        @param taken: Set of ``id(spot)`` values already claimed this round
        @returns The chosen spot, or None when nothing is free
        """
        pool = [spot for spot in (available.get(kind) or [])
                if id(spot) not in taken
                and getattr(spot, "occupied_by", None) is None]
        if pool:
            choice = getattr(self.rng, "choice", None)
            return choice(pool) if callable(choice) else pool[0]
        picker = getattr(forest, "pick_hiding_spot", None)
        if callable(picker):
            return picker(self.rng, taken)
        return None

    def _make_creature(self, spot, forest=None) -> Creature:
        """
        Build one creature for *spot*, or loose when no spot is left.

        @param spot: Hiding spot to claim, or None to wander in the open
        @param forest: Forest consulted for a walkable open position
        @returns The freshly created :class:`Creature`
        """
        kind = getattr(spot, "kind", "") if spot is not None else ""
        species = species_for_spot(kind, self.rng)
        if spot is not None:
            _logger.debug("Hiding a %s in a %s at %s", species, kind,
                          spot.hide_point)
            return Creature(species, spot=spot, rng=self.rng,
                            move_interval=self.move_interval,
                            speed=self.speed, bounds=self.bounds)
        return Creature(species, position=self._open_position(forest),
                        rng=self.rng, move_interval=self.move_interval,
                        speed=self.speed, bounds=self.bounds)

    def _open_position(self, forest=None) -> tuple:
        """
        Find a stretch of grass a creature with no hiding spot can stand on.

        Walkable is not enough - the hero has to be able to walk there too, or the
        creature would sit in a pocket behind a wall of trunks and the round could
        never be finished. Candidates are therefore taken from ground the forest
        reports as reachable, falling back to anything walkable when the forest
        cannot answer that question.

        @param forest: Forest consulted through its walkability queries
        @returns ``(x, y)`` world centre, falling back to the world's spawn point
        """
        width, height = self.bounds or (config.FOREST_WIDTH,
                                        config.FOREST_HEIGHT)
        blocked = getattr(forest, "is_blocked", None)
        reachable = getattr(forest, "reachable", None)
        probe = pygame.Rect(0, 0, max(8, self.CREATURE_SIZE[0]),
                            max(8, self.CREATURE_SIZE[1]))
        walkable = None
        for _ in range(60):
            x = int(self._uniform(width * 0.06, width * 0.94))
            y = int(self._uniform(height * 0.06, height * 0.94))
            probe.center = (x, y)
            if callable(blocked) and blocked(probe):
                continue
            if not callable(reachable) or reachable((x, y)):
                return (x, y)
            if walkable is None:
                walkable = (x, y)
        if walkable is not None:
            return walkable
        spawn = getattr(forest, "spawn_point", None)
        if spawn is not None:
            return (int(spawn[0]), int(spawn[1]))
        return (width // 2, height // 2)

    def _uniform(self, low: float, high: float) -> float:
        """
        Draw a float from the manager's random source, whatever it provides.

        @param low: Lower bound
        @param high: Upper bound
        @returns Float in ``[low, high)``
        """
        draw = getattr(self.rng, "uniform", None)
        if callable(draw):
            return float(draw(low, high))
        draw = getattr(self.rng, "random", None)
        if not callable(draw):
            return (low + high) / 2.0
        return low + (high - low) * float(draw())

    # -- simulation -----------------------------------------------------------
    def update(self, player=None, dt: float = 1.0, forest=None) -> None:
        """
        Step every creature one tick, startle the winged ones, settle the rest.

        A creature with wings will not wait to be found: it objects to the
        company long before the hero is close enough to do anything about it,
        which is the entire reason the hero carries a rope.  Everything that
        takes off this way comes back down somewhere on the same island, because
        a flushed creature that left the world would leave the round impossible
        to finish.

        @param player: Hero, used to scare creatures without a spot into cover;
            accepts a :class:`player.Player`, a rect or a plain ``(x, y)`` point
        @param dt: Step size in 60 Hz frames
        @param forest: Forest to consult, defaults to :attr:`forest`
        """
        forest = forest if forest is not None else self.forest
        bounds = self._forest_bounds(forest)
        if bounds:
            self.bounds = bounds
        width, height = self.bounds or (config.FOREST_WIDTH,
                                        config.FOREST_HEIGHT)
        if player is not None:
            self._flush_winged_creatures(player)
        for creature in self.creatures:
            creature.update(width, height, forest=forest, dt=dt, target=player)
        if player is not None:
            self._settle_loose_creatures(player, forest)

    def _flush_winged_creatures(self, player) -> None:
        """
        Put every startled winged creature in the air.

        Only creatures still sitting in a nook are asked, since one already out
        in the open has made its peace with being seen.  A flush banks nothing
        and marks nothing found: it is the animal leaving, not the hero
        succeeding, and the difference is what keeps the round winnable.

        @param player: Hero position source
        """
        try:
            point = _read_point(player)
        except ValueError:
            return
        reach = float(config.FLUSH_RADIUS)
        for creature in self.creatures:
            if creature.state != HIDDEN or not creature.can_fly:
                continue
            if creature.distance_to(point) > reach:
                continue
            if creature.take_off(point):
                _logger.info("A %s takes wing before the hero can reach it",
                             creature.creature_type)

    def _settle_loose_creatures(self, player, forest) -> None:
        """
        Send creatures in the open diving for the nearest free hiding spot.

        Only creatures with no spot of their own move towards the hero, and only
        to hide - exactly the flinching behaviour the design document asks for.
        A creature the hero has already turned over is left in the open: it
        cannot be un-found, and dropping it back behind a trunk would offer the
        same points a second time.

        @param player: Hero position source
        @param forest: Forest offering the hiding spots
        """
        try:
            point = _read_point(player)
        except ValueError:
            return
        for creature in self.creatures:
            if creature.state != WANDER or creature.spot is not None:
                continue
            if creature.found:
                continue
            if creature.distance_to(point) > self.SETTLE_RANGE:
                continue
            spot = self._nearest_free_spot(point, forest, creature)
            if spot is not None:
                _logger.debug("A %s dives into cover as the hero approaches",
                              creature.creature_type)
                creature.hide_in(spot)

    def _nearest_free_spot(self, point, forest, creature=None):
        """
        Closest unoccupied hiding spot within :data:`SETTLE_RANGE` of *point*.

        @param point: ``(x, y)`` world position to search around
        @param forest: Forest offering the hiding spots
        @param creature: Creature whose own spot should not be rejected
        @returns The nearest free spot, or None when there is none in range
        """
        lister = getattr(forest, "free_hiding_spots", None)
        if callable(lister):
            spots = lister()
        else:
            spots = list(getattr(forest, "hiding_spots", []) or [])
        best = None
        best_distance = self.SETTLE_RANGE + 1.0
        for spot in spots:
            occupant = getattr(spot, "occupied_by", None)
            if occupant is not None and occupant is not creature:
                continue
            hide = getattr(spot, "hide_point", None)
            if hide is None:
                continue
            distance = math.hypot(hide[0] - point[0], hide[1] - point[1])
            if distance < best_distance:
                best = spot
                best_distance = distance
        return best if best_distance <= self.SETTLE_RANGE else None

    # -- roster queries -------------------------------------------------------

    def hidden_creatures(self) -> list:
        """
        Creatures currently concealed in a hiding spot.

        @returns Every creature in the ``HIDDEN`` state
        """
        return [creature for creature in self.creatures
                if creature.state == HIDDEN]


    @property
    def remaining(self) -> int:
        """Creatures nobody has discovered yet."""
        return sum(1 for creature in self.creatures if not creature.found)

    @property
    def escaped(self) -> int:
        """Creatures that have left the forest for good."""
        return sum(1 for creature in self.creatures
                   if creature.state == GONE)

    @property
    def in_flight(self) -> int:
        """Creatures still loose about the island, running or on the wing."""
        return sum(1 for creature in self.creatures
                   if creature.state in (FLEEING, AIRBORNE))

    @property
    def airborne(self) -> list:
        """The creatures currently on the wing, in no particular order."""
        return [creature for creature in self.creatures
                if creature.state == AIRBORNE]

    def get_score(self) -> int:
        """
        Points collected this round.

        @returns Integer score
        """
        return int(self.score)

    def get_spawned_creatures(self) -> int:
        """
        Creatures the round started with.

        @returns Integer count
        """
        return int(self.spawned_creatures)

    def get_found_creatures(self) -> int:
        """
        Creatures discovered so far.

        @returns Integer count
        """
        return int(self.found_creatures)

    def increment_found_creatures(self) -> None:
        """Count one more creature as discovered (kept for external callers)."""
        self.found_creatures += 1

    def all_found(self) -> bool:
        """
        Report whether the forest has been fully mapped.

        @returns True when every creature of the round was discovered
        """
        return bool(self.creatures) and all(creature.found
                                            for creature in self.creatures)

    def settled(self) -> bool:
        """
        Report whether the last revealed creature has vanished from sight.

        The win screen waits for this so the hero gets to watch the final critter
        scamper off.

        @returns True when nothing is still running around
        """
        return self.in_flight == 0

    # -- hints and discovery --------------------------------------------------
    def _nearest(self, target, reach: float, states=(HIDDEN,)) -> tuple:
        """
        Find the closest creature in one of *states* to *target*.

        @param target: Point, rect or hero to search around
        @param reach: Radius in pixels
        @param states: Creature states that qualify
        @returns ``(creature, distance)`` pair, ``(None, None)`` when nothing
            is close enough
        """
        best = None
        best_distance = None
        for creature in self.creatures:
            if creature.state not in states:
                continue
            distance = creature.distance_to(target)
            if distance > reach:
                continue
            if best_distance is None or distance < best_distance:
                best = creature
                best_distance = distance
        return (best, best_distance)

    def _emptied_spot_near(self, target, radius: int = None) -> tuple:
        """
        Locate the closest hiding spot the hero already cleared out.

        @param target: Hero position source
        @param radius: Search radius, defaults to :attr:`check_range`
        @returns ``(spot, distance)`` pair, ``(None, None)`` when there is none
        """
        if not self.emptied_spots:
            return (None, None)
        try:
            point = _read_point(target)
        except ValueError:
            return (None, None)
        reach = float(self.check_range if radius is None else radius)
        best = None
        best_distance = None
        for spot in (getattr(self.forest, "hiding_spots", []) or []):
            if id(spot) not in self.emptied_spots:
                continue
            if getattr(spot, "occupied_by", None) is not None:
                continue
            hide = getattr(spot, "hide_point", None)
            if hide is None:
                continue
            distance = math.hypot(hide[0] - point[0], hide[1] - point[1])
            if distance > reach:
                continue
            if best_distance is None or distance < best_distance:
                best = spot
                best_distance = distance
        return (best, best_distance)

    def hint_for(self, target, radius: int = None):
        """
        Describe what the hero notices right now, if anything.

        A hidden creature produces the flavour text of its habitat ("Something
        rustles in the leaves..."), a creature caught out in the open gets its
        own line, and standing next to a spot the hero already emptied politely
        reminds them of it.  ``checkable`` says whether pressing the check key
        from here would actually reach.

        @param target: Hero position source (player, rect or point)
        @param radius: Hint radius override in pixels
        @returns Dict with ``kind``, ``text``, ``creature``, ``spot``,
            ``species``, ``checkable`` and ``distance``, or None when nothing
            is near
        """
        reach = float(self.hint_range if radius is None else radius)
        creature, distance = self._nearest(target, reach, (HIDDEN, WANDER))
        if creature is not None:
            spot = creature.spot
            kind = spot.kind if spot is not None else "creature"
            if spot is not None:
                text = config.HINT_TEXTS.get(
                    kind, config.HINT_TEXTS[config.HIDING_SPOT_TYPES[0]])
            else:
                text = self.OPEN_HINT_TEXT
            return {"kind": kind, "text": text, "creature": creature,
                    "spot": spot, "species": creature.creature_type,
                    "checkable": distance <= self.check_range,
                    "distance": distance}
        spot, spot_distance = self._emptied_spot_near(target, self.check_range)
        if spot is not None:
            return {"kind": "lost", "text": config.EMPTY_HINT_TEXT,
                    "creature": None, "spot": spot, "species": None,
                    "checkable": False, "distance": spot_distance}
        return None

    def check(self, target, radius: int = None):
        """
        Reveal the nearest creature the hero can reach - the check key.

        Finding a creature for the first time banks its species score and sends
        it fleeing; pressing again while it is still in earshot counts as a
        cheeky :data:`ESCAPE_BONUS` catch, once per creature.

        A winged creature that flushed itself off the ground on the hero's
        approach is uncovered here too, on the same footing as one still in its
        nook: the hero is standing on top of it.  What the flush costs is the
        nook and the standing still - the creature has to be run down first,
        and :meth:`lasso_catch` does that from four times further off without
        ever startling it.

        @param target: Hero position source (player, rect or point)
        @param radius: Reach override in pixels
        @returns Event dict with ``type`` (``found``, ``caught`` or ``empty``),
            ``creature``, ``points``, ``kind`` and ``text``, or None when the
            hero is not standing next to anything worth checking
        """
        reach = float(self.check_range if radius is None else radius)
        creature, distance = self._nearest(target, reach, (HIDDEN,))
        if creature is not None and not creature.found:
            return self._discover(creature, target)
        creature, distance = self._nearest(target, reach, (AIRBORNE, FLEEING))
        if creature is not None and not creature.found:
            # A winged creature that has just flushed is still within arm's
            # reach, and something the hero is standing next to has to be
            # catchable by hand.  Sending it past here would put the end of the
            # round behind the rope alone: a flushed creature drifts away from
            # its hiding spot, and a player who never thinks to look for a rope
            # would be left circling a forest they cannot empty.  The rope is
            # the better tool - it reaches three times as far and it works on a
            # creature that is still hidden - but it is not the only one.
            return self._discover(creature, target)
        if creature is not None and not creature.bonus_awarded:
            return self._bonus(creature)
        spot, spot_distance = self._emptied_spot_near(target, reach)
        if spot is not None:
            return {"type": "empty", "creature": None, "points": 0,
                    "kind": "lost", "text": config.EMPTY_HINT_TEXT,
                    "species": None, "spot": spot}
        return None

    def _discover(self, creature, target) -> dict:
        """
        Reveal *creature*, bank its points and note the emptied hiding spot.

        @param creature: Creature the hero has just found
        @param target: Where the hero is standing, used as the flee direction
        @returns Event dict describing the discovery
        """
        spot = creature.spot
        spot_kind = spot.kind if spot is not None else "creature"
        points = int(creature.score_value)
        creature.reveal(target)
        self.found_creatures += 1
        self.score += points
        if spot is not None:
            self.emptied_spots.add(id(spot))
        _logger.info("Found a %s worth %d points (%d of %d)",
                     creature.creature_type, points, self.found_creatures,
                     self.spawned_creatures)
        return {"type": "found", "creature": creature, "points": points,
                "kind": "found", "text": config.FOUND_TEXT,
                "spot_kind": spot_kind, "species": creature.creature_type,
                "spot": spot, "all_found": self.all_found()}

    def _bonus(self, creature) -> dict:
        """
        Bank the quick-fingers bonus for taking the same creature a second time.

        @param creature: Creature already turned over once
        @returns Event dict describing the catch
        """
        creature.bonus_awarded = True
        bonus = max(1, int(ESCAPE_BONUS))
        self.score += bonus
        _logger.info("Snagged the %s mid-flight for %d extra",
                     creature.creature_type, bonus)
        return {"type": "caught", "creature": creature, "points": bonus,
                "kind": "found", "text": "+%d" % bonus,
                "species": creature.creature_type, "spot": None}

    # -- the lasso --------------------------------------------------------------
    def _creatures_in_box(self, box, states) -> list:
        """
        Creatures standing where *box* is, nearest to its centre first.

        A loop of rope goes over a creature's head as easily as through it, so
        what is tested is the patch of ground the creature owns rather than the
        place its sprite happens to be painted while it is on the wing.

        @param box: :class:`pygame.Rect` in world coordinates
        @param states: Creature states that qualify
        @returns Matching creatures, nearest first
        """
        centre_x, centre_y = box.center
        hits = []
        for creature in self.creatures:
            if creature.state not in states:
                continue
            if not box.colliderect(creature.ground_rect):
                continue
            hits.append((math.hypot(creature.rect.centerx - centre_x,
                                    creature.rect.centery - centre_y),
                         creature))
        hits.sort(key=lambda pair: pair[0])
        return [critter for _distance, critter in hits]

    def lasso_catch(self, box):
        """
        Take whatever the flying loop of the rope went over.

        The loop is asked in the order a player expects it to be answered:
        something still concealed is turned over, something on the wing is
        pulled down and kept, and something already loosed off earns the
        quick-fingers bonus for the second catch.  A creature taken out of the
        air is retired on the spot - it is on the end of a rope, and letting it
        shake free to scamper off again would be a strange sort of catching.

        @param box: :class:`pygame.Rect` the loop covers, in world pixels
        @returns Event dict shaped like :meth:`check`, or None when the loop
            sailed over empty ground
        """
        if box is None:
            return None
        for critter in self._creatures_in_box(box, (HIDDEN,)):
            if critter.found:
                continue
            return self._discover(critter, box.center)
        for critter in self._creatures_in_box(box, (AIRBORNE,)):
            if not critter.found:
                return self._take_from_air(critter)
            if not critter.bonus_awarded:
                return self._bonus(critter)
        for critter in self._creatures_in_box(box, (WANDER, FLEEING)):
            if not critter.found:
                return self._discover(critter, box.center)
            if not critter.bonus_awarded:
                return self._bonus(critter)
        spot, distance = self._emptied_spot_near(box.center,
                                                 max(1, box.width // 2))
        if spot is not None:
            return {"type": "empty", "creature": None, "points": 0,
                    "kind": "lost", "text": config.EMPTY_HINT_TEXT,
                    "species": None, "spot": spot}
        return None

    def _take_from_air(self, creature) -> dict:
        """
        Land a winged creature with the rope round it and bank its full worth.

        This is the payoff the rope exists for: a creature that flushed itself
        off the ground before the hero could uncover it is still unfound, and
        taking it out of the air is what turns that back into a discovery.

        @param creature: Creature the loop went over while it was aloft
        @returns Event dict describing the catch
        """
        points = int(creature.score_value)
        creature.found = True
        creature.retire()
        self.found_creatures += 1
        self.score += points
        _logger.info("Lassoed a %s out of the air for %d points (%d of %d)",
                     creature.creature_type, points, self.found_creatures,
                     self.spawned_creatures)
        return {"type": "caught", "creature": creature, "points": points,
                "kind": "found", "text": config.FOUND_TEXT,
                "species": creature.creature_type, "spot": None,
                "airborne": True, "all_found": self.all_found()}

    # -- drawing --------------------------------------------------------------
    def draw(self, screen, camera=None, states=None) -> int:
        """
        Draw creatures bottom-up so the ones nearest the foot of the screen
        overlap the ones further away.

        @param screen: Destination display surface
        @param camera: :class:`forest.Camera` mapping world to window space
        @param states: Optional iterable of states to restrict the drawing to
        @returns Number of creatures blitted
        """
        wanted = set(states) if states is not None else None
        keeper = getattr(camera, "visible", None) if camera is not None else None
        drawn = 0
        for creature in sorted(self.creatures,
                               key=lambda critter: critter.ground_point[1]):
            if creature.state == GONE:
                continue
            if wanted is not None and creature.state not in wanted:
                continue
            if callable(keeper) and not keeper(creature.rect):
                continue
            creature.draw(screen, camera)
            drawn += 1
        return drawn

    def draw_hidden(self, screen, camera=None) -> int:
        """
        Draw the concealed creatures - call this below the scenery.

        @param screen: Destination display surface
        @param camera: Optional camera mapping world to window space
        @returns Number of creatures drawn
        """
        return self.draw(screen, camera, (HIDDEN,))

    def draw_exposed(self, screen, camera=None) -> int:
        """
        Draw the creatures in plain sight - call this above the scenery.

        Creatures on the wing belong here too: they are the most visible things
        in the forest, and they are drawn above the trees rather than between
        them because they are over them.

        @param screen: Destination display surface
        @param camera: Optional camera mapping world to window space
        @returns Number of creatures drawn
        """
        return self.draw(screen, camera, (WANDER, FLEEING, AIRBORNE))

    def draw_all(self, screen, camera=None) -> int:
        """
        Draw every creature in one pass, ignoring the hiding layering.

        @param screen: Destination display surface
        @param camera: Optional camera mapping world to window space
        @returns Number of creatures drawn
        """
        return self.draw(screen, camera)

    def draw_hints(self, screen, camera=None, time_ms: int = 0, target=None,
                   radius: int = None) -> int:
        """
        Put a soft pulsing ring over the hiding spot worth checking.

        Only the one spot nearest the hero is marked; the game nudges rather than
        hands out the answer.

        @param screen: Destination display surface
        @param camera: Optional camera mapping world to window space
        @param time_ms: Animation clock used for the pulse
        @param target: Hero position source; nothing is drawn without one
        @param radius: Hint radius override in pixels
        @returns Number of markers drawn (0 or 1)
        """
        if target is None:
            return 0
        hint = self.hint_for(target, radius)
        if not hint or hint.get("creature") is None:
            return 0
        hint["creature"].draw_hint(screen, camera, time_ms)
        return 1

    # -- introspection --------------------------------------------------------
    def found_names(self) -> list:
        """
        Species the hero has discovered.

        @returns Creature type names in the order they were found
        """
        return [creature.creature_type for creature in self.creatures
                if creature.found]

    def summary(self) -> str:
        """
        One line about the round, reused by the log and the win screen.

        @returns Text such as ``"7 of 10 creatures found - 96 points"``
        """
        return "%d of %d creatures found - %d points" % (
            self.found_creatures, self.spawned_creatures, self.score)

    def status(self) -> dict:
        """
        Snapshot of the round for the debug overlay and the log.

        @returns Dict of counts, score and how many creatures are still afoot
        """
        return {'spawned': int(self.spawned_creatures),
                'found': int(self.found_creatures),
                'remaining': self.remaining,
                'hidden': len(self.hidden_creatures()),
                'fleeing': self.in_flight,
                'escaped': self.escaped,
                'score': int(self.score),
                'all_found': self.all_found()}

    def __repr__(self):
        return "<CreatureManager %s>" % self.summary()

    def __len__(self):
        return len(self.creatures)

    def __iter__(self):
        return iter(self.creatures)
