"""
WHIMSICAL FOREST - Lasso Module

The hero carries a rope.  Pressing the look key coils it and throws: the loop
skims out along the grass for :data:`config.LASSO_RANGE` pixels - three tiles,
measured the way a player measures them - and whatever the loop passes over is
caught.  That reach is the whole point of the rope, because the creatures with
wings will not stand still to be found: they take off the moment the hero gets
inside :data:`config.FLUSH_RADIUS`, which is a shorter distance than the rope
reaches.  The lasso is therefore the answer to the wings, and the two numbers
are tuned against each other on purpose.

:class:`Lasso` owns one rope and nothing else.  It does not know what a creature
is and never scores anything; the caller asks it where the loop currently is
(:attr:`tip`, :meth:`capture_rect`) and tells it when something has been taken
(:meth:`snag`).  Keeping the arithmetic here and the consequences out of it is
what lets the same rope be tested without a forest.

The rope is drawn rather than loaded: it changes length and angle every frame,
so a sprite would have to be regenerated anyway, and a coil of hemp is three
lines and an ellipse.
"""
import math

import pygame

import config
import logging_config

_logger = logging_config.get_logger("lasso")

#: The rope is coiled at the hero's hip, ready to be thrown.
IDLE = "idle"
#: The loop is away and still travelling outward.
OUT = "out"
#: The loop has spent its reach and is being snatched back.
BACK = "back"
#: Something is on the end of the rope and is being hauled in.
CINCH = "cinch"

#: Every state the rope passes through, for the debug overlay and the checks.
STATES = (IDLE, OUT, BACK, CINCH)

#: Hemp of a working rope, and the darker twist wound under it.
ROPE_COLOUR = (196, 154, 96)
ROPE_SHADE = (126, 92, 52)
#: The loop catches the light along the top of its arc.
ROPE_HIGHLIGHT = (232, 202, 150)
#: Thrown into the grass under the loop so it reads against any ground colour.
LOOP_SHADOW = (28, 34, 24)


def _unit(vector) -> tuple:
    """
    Normalise *vector*, refusing to invent a heading out of nothing.

    @param vector: ``(x, y)`` pair of any numeric type, or None
    @returns Unit ``(x, y)`` tuple, or None when the vector has no length
    """
    if vector is None:
        return None
    try:
        delta_x = float(vector[0])
        delta_y = float(vector[1])
    except (TypeError, ValueError, IndexError, KeyError):
        return None
    length = math.hypot(delta_x, delta_y)
    if length <= 1e-6:
        return None
    return (delta_x / length, delta_y / length)


def _read_point(target) -> tuple:
    """
    Read ``(x, y)`` off a point, a rect or anything naming its own centre.

    @param target: Point-like or rect-like object
    @returns ``(x, y)`` floats
    @raises ValueError: When nothing usable was offered
    """
    if target is None:
        raise ValueError("no position given")
    centre = getattr(target, "center", None)
    if centre is not None and not callable(centre):
        return (float(centre[0]), float(centre[1]))
    try:
        return (float(target[0]), float(target[1]))
    except (TypeError, ValueError, IndexError, KeyError):
        raise ValueError("cannot read a position from %r" % (target,))


class Lasso(object):
    """
    The hero's rope: a loop that flies out, grabs, and comes back.

    The rope is anchored to the hero for its whole flight, so the caller hands
    the hand's position to :meth:`update` every frame and the loop tracks a
    moving thrower instead of remembering where it was let go.  Distance is the
    one number that matters: it grows to :attr:`reach` and then shrinks again,
    and the loop's world position falls out of it.

    @ivar state: Current entry of :data:`STATES`
    @ivar distance: Pixels of rope currently paid out
    @ivar caught: The creature riding the rope in the :data:`CINCH` state
    """

    def __init__(self, reach: float = None, speed: float = None,
                 retract_speed: float = None, grab_radius: int = None,
                 cooldown: int = None, cinch_frames: int = None):
        """
        Build a coiled rope.

        @param reach: Pixels the loop may travel, defaults to
            :data:`config.LASSO_RANGE` (three tiles)
        @param speed: Pixels per 60 Hz frame the loop flies outward
        @param retract_speed: Pixels per frame the rope comes back
        @param grab_radius: Radius around the loop that counts as a catch
        @param cooldown: Frames of lock-out after a throw finishes
        @param cinch_frames: Frames a caught creature is hauled in for
        """
        self.reach = float(config.LASSO_RANGE if reach is None else reach)
        self.speed = float(config.LASSO_SPEED if speed is None else speed)
        self.retract_speed = float(
            config.LASSO_RETRACT_SPEED if retract_speed is None
            else retract_speed)
        self.grab_radius = int(
            config.LASSO_GRAB_RADIUS if grab_radius is None else grab_radius)
        self.cooldown_frames = max(0, int(
            config.LASSO_COOLDOWN if cooldown is None else cooldown))
        self.cinch_length = max(1, int(
            config.LASSO_CINCH if cinch_frames is None else cinch_frames))
        self.state = IDLE
        self.distance = 0.0
        self.direction = (0.0, 1.0)
        self.origin = (0.0, 0.0)
        self.caught = None
        #: Frames left before the rope may be thrown again.
        self.cooldown = 0.0
        self._cinch_timer = 0.0
        #: Drives the spin of the loop, which is what sells a thrown rope.
        self.spin = 0.0
        #: Counted so the checks can prove a keypress became a throw.
        self.throws = 0

    # -- asking ---------------------------------------------------------------
    @property
    def ready(self) -> bool:
        """True when the rope is coiled and the hero could throw it again."""
        return self.state == IDLE and self.cooldown <= 0.0

    @property
    def flying(self) -> bool:
        """True while the loop is away from the hero, catch or no catch."""
        return self.state in (OUT, BACK, CINCH)

    @property
    def tip(self) -> tuple:
        """``(x, y)`` world position of the loop right now."""
        return (self.origin[0] + self.direction[0] * self.distance,
                self.origin[1] + self.direction[1] * self.distance)

    def capture_rect(self) -> pygame.Rect:
        """
        The box the loop is currently able to take in.

        @returns Square :class:`pygame.Rect` centred on :attr:`tip`
        """
        radius = max(1, int(self.grab_radius))
        point = self.tip
        return pygame.Rect(int(round(point[0])) - radius,
                           int(round(point[1])) - radius,
                           radius * 2, radius * 2)


    # -- acting ---------------------------------------------------------------
    def throw(self, origin, direction) -> bool:
        """
        Let the rope go, if the hero is holding it free.

        @param origin: ``(x, y)`` the loop leaves the hand from
        @param direction: Heading to throw along; a zero vector is refused
        @returns True when the throw started, False when the rope was busy
        """
        if not self.ready:
            return False
        vector = _unit(direction)
        if vector is None:
            return False
        try:
            self.origin = _read_point(origin)
        except ValueError:
            return False
        self.direction = vector
        self.distance = 0.0
        self.caught = None
        self.state = OUT
        self.throws += 1
        _logger.debug("Threw the lasso toward (%.2f, %.2f)",
                      vector[0], vector[1])
        return True

    def snag(self, creature) -> bool:
        """
        Put *creature* on the end of the rope and start hauling it in.

        @param creature: Whatever the loop went over
        @returns True when the creature was taken, which needs the rope flying
        """
        if not self.flying or creature is None:
            return False
        self.caught = creature
        self.state = CINCH
        self._cinch_timer = float(self.cinch_length)
        return True

    def update(self, dt: float = 1.0, origin=None) -> None:
        """
        Pay the rope out or reel it in, following the hero's hand as it goes.

        @param dt: Step size in 60 Hz frames
        @param origin: Current hand position in world pixels, when known
        """
        step = max(0.0, float(dt))
        if origin is not None:
            try:
                self.origin = _read_point(origin)
            except ValueError:
                pass
        self.spin += step * 0.42
        if self.state == IDLE:
            if self.cooldown > 0.0:
                self.cooldown = max(0.0, self.cooldown - step)
            return
        if self.state == OUT:
            self.distance += self.speed * step
            if self.distance >= self.reach:
                self.distance = self.reach
                self.state = BACK
            return
        if self.state == BACK:
            self.distance -= self.retract_speed * step
            if self.distance <= 0.0:
                self._finish()
            return
        self._cinch_timer -= step
        self.distance = max(
            0.0, self.distance - self.retract_speed * 0.7 * step)
        if self._cinch_timer <= 0.0 or self.distance <= 0.0:
            self._finish()

    def _finish(self) -> None:
        """Run the rope back into the hand and start the lock-out."""
        self.distance = 0.0
        self.caught = None
        self.state = IDLE
        self.cooldown = float(self.cooldown_frames)

    def reset(self) -> None:
        """Coil the rope and clear the lock-out, for the start of an island."""
        self.state = IDLE
        self.distance = 0.0
        self.caught = None
        self.cooldown = 0.0
        self._cinch_timer = 0.0

    # -- drawing --------------------------------------------------------------
    def _screen(self, point, camera) -> tuple:
        """
        Map a world point into window space.

        @param point: ``(x, y)`` world position
        @param camera: :class:`forest.Camera`, or None for a fixed world
        @returns ``(x, y)`` in window pixels
        """
        if camera is None:
            return (float(point[0]), float(point[1]))
        return camera.world_to_screen(point)

    def draw(self, screen, camera=None, time_ms: int = 0) -> None:
        """
        Paint the rope: a sagging strand out to a spinning loop.

        @param screen: Destination display surface
        @param camera: :class:`forest.Camera` mapping world to window space
        @param time_ms: Animation clock, unused but kept for a shared signature
        """
        if not self.flying:
            return
        hand = self._screen(self.origin, camera)
        loop = self._screen(self.tip, camera)
        delta_x = loop[0] - hand[0]
        delta_y = loop[1] - hand[1]
        length = math.hypot(delta_x, delta_y)
        if length <= 1.0:
            return
        along_x = delta_x / length
        along_y = delta_y / length
        # A rope in the air still sags, and the sag is deepest mid-span.  A
        # cinched rope is pulled taut instead, which is what tells the player
        # without any words that something is on the end of it.
        sag = 0.0 if self.state == CINCH else max(3.0, length * 0.07)
        mid_x = (hand[0] + loop[0]) / 2.0
        mid_y = (hand[1] + loop[1]) / 2.0 + sag
        strand = [(hand[0], hand[1]),
                  (mid_x - along_x * length * 0.18,
                   mid_y - along_y * length * 0.18 + sag * 0.3),
                  (mid_x, mid_y),
                  (loop[0], loop[1])]
        points = [(int(round(x)), int(round(y))) for x, y in strand]
        pygame.draw.lines(screen, ROPE_SHADE, False, points, 4)
        pygame.draw.lines(screen, ROPE_COLOUR, False, points, 2)

        # The loop is a ring of rope seen edge-on and flat-on by turns, and that
        # turning is the spin: the axis along the throw breathes with it.
        flat = abs(math.sin(self.spin))
        tight = 0.55 if self.state == CINCH else 1.0
        radius_x = max(4, int(round(self.grab_radius * 0.62 * tight)))
        radius_y = max(2, int(round(radius_x * (0.22 + 0.78 * flat))))
        centre = (int(round(loop[0])), int(round(loop[1])))
        shadow = pygame.Rect(0, 0, radius_x * 2 + 2, radius_y * 2 + 2)
        shadow.center = (centre[0], centre[1] + 2)
        pygame.draw.ellipse(screen, LOOP_SHADOW, shadow, 2)
        ring = pygame.Rect(0, 0, radius_x * 2, radius_y * 2)
        ring.center = centre
        pygame.draw.ellipse(screen, ROPE_SHADE, ring, 4)
        pygame.draw.ellipse(screen, ROPE_COLOUR, ring, 2)
        pygame.draw.arc(screen, ROPE_HIGHLIGHT, ring, math.pi * 0.15,
                        math.pi * 0.85, 2)

    # -- introspection --------------------------------------------------------
    def status(self) -> dict:
        """
        Summarise the rope for logs and the debug overlay.

        @returns Dict of state, paid-out distance, reach and tip position
        """
        return {'state': self.state, 'distance': int(round(self.distance)),
                'reach': int(round(self.reach)), 'tip': self.tip,
                'ready': self.ready, 'caught': self.caught is not None,
                'throws': int(self.throws)}

    def __repr__(self):
        return "<Lasso %s %d/%d px>" % (self.state, int(round(self.distance)),
                                        int(round(self.reach)))
