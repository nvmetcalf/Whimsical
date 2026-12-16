"""
WHIMSICAL FOREST - Player Module

The hero the player walks through the forest: keyboard movement with terrain
collision, four-direction animation, and the floating notification bubbles the
design document asks for ("+1", "Something is hiding here!").

Contract (``macro_architecture.md``, "Player Contract"):

    ``sprite``          current animation frame, a surface
    ``rect``            pygame.Rect sized PLAYER_SIZE, bottom edge = ground line
    ``speed``           pixels per 60 Hz frame (``config.PLAYER_SPEED``)
    ``direction``       normalised ``(dx, dy)`` movement vector
    ``facing``          ``"up"``, ``"down"``, ``"left"`` or ``"right"``
    ``notifications``   ``[[text, frames_remaining], ...]``

    ``handle_input(keys)``       WASD/arrow key handling
    ``update()``                 apply direction to the rect
    ``add_notification(text)``   queue a "+1" or hint bubble
    ``update_notifications()``   decrement the frame counters
    ``get_notifications()``      copy of the live notifications
    ``draw(screen)``             render hero and bubbles

Two conveniences were added on top of the bare contract because the real game
scrolls a 2000x1500 forest instead of moving a sprite around one static screen:

* ``update(dt, forest)`` takes a frame time measured in 60 Hz frames and the
  :class:`forest.Forest` to collide with, so movement feels identical at any
  frame rate and the hero can no longer walk through a trunk or swim;
* ``draw(screen, camera)`` accepts the camera that maps world coordinates onto
  the window.

Everything still works when called exactly the documented way - ``handle_input
(keys)`` followed by ``update()`` and ``draw(screen)``.
"""
import math

import pygame

import config
import logging_config
import sprites

_logger = logging_config.get_logger("player")

#: Unit vector of every facing direction.
FACING_VECTORS = {"up": (0.0, -1.0), "down": (0.0, 1.0),
                  "left": (-1.0, 0.0), "right": (1.0, 0.0)}
#: Facing names in the order the animation table is built.
FACING_NAMES = ("down", "up", "left", "right")
#: Pixels a notification bubble drifts upward over its whole lifetime.
NOTIFICATION_RISE = 16
#: Pixels each extra bubble in a stack sits above the previous one.
NOTIFICATION_STACK = 22
#: At most this many bubbles float above the hero at once.
MAX_NOTIFICATIONS = 3
#: How many times a blocked step is halved before the hero gives up; this is
#: what lets the hero slide along a wall instead of sticking to it.
STEP_HALVINGS = 4
#: Search radii used when the hero has to be nudged out of solid scenery.
RESPAWN_RADII = (0, 8, 16, 24, 36, 50, 70, 96)
#: Fraction of the hero's height that counts as standing on the ground.  The
#: rest of the sprite is the body rising above those feet: it is still drawn, and
#: it is still where the hero is for every purpose that is not a wall, but it is
#: not solid.  A hero whose whole box was solid could never step behind anything,
#: because the canopy of a tree reaches up a great deal further than the trunk
#: reaches down, and the box drawn around a tree is mostly air.
FOOTPRINT = 0.5


class Player(object):
    """
    The forest explorer, driven by the keyboard and stopped by the terrain.

    @ivar rect: The hero's box in world coordinates, bottom edge on the ground
    @ivar collision_rect: The part of that box which is solid - the feet
    @ivar facing: Direction the sprite is drawn towards
    @ivar direction: Normalised ``(dx, dy)`` vector currently being applied
    @ivar notifications: Live bubbles as ``[text, frames_remaining]`` pairs
    """

    def __init__(self, position=None, size=None, speed=None, frames=None,
                 facing: str = "down", world_size=None):
        """
        Create the hero, standing in the middle of the forest by default.

        @param position: ``(x, y)`` centre of the hero, defaults to world centre
        @param size: ``(w, h)`` of the sprite, defaults to PLAYER_SIZE
        @param speed: Pixels per 60 Hz frame, defaults to PLAYER_SPEED
        @param frames: Animation table ``{(facing, index): surface}``; built
            with :func:`sprites.create_player_frames` when omitted
        @param facing: Initial facing name
        @param world_size: ``(w, h)`` of the walkable world, used for the
            fallback boundary clamp when ``update`` gets no forest
        """
        self.size = (int(size[0]), int(size[1])) if size else tuple(config.PLAYER_SIZE)
        self.speed = float(config.PLAYER_SPEED if speed is None else speed)
        self.frames = (dict(frames) if frames
                       else sprites.create_player_frames(self.size))
        self.facing = facing if facing in FACING_VECTORS else "down"
        self.direction = (0.0, 0.0)
        self.moving = False
        self.rect = pygame.Rect(0, 0, self.size[0], self.size[1])
        world = world_size or (config.FOREST_WIDTH, config.FOREST_HEIGHT)
        self.world_rect = pygame.Rect(0, 0, int(world[0]), int(world[1]))
        if position is None:
            self.rect.center = self.world_rect.center
        else:
            self.rect.center = (int(position[0]), int(position[1]))
        #: Live bubbles, ``[text, frames_remaining]`` pairs as documented.
        self.notifications = []
        #: Bubble accent per text: ``info``, ``found``, ``hint`` or ``warn``.
        self.notification_kinds = {}
        #: Full lifetime per text, remembered so the fade can be normalised.
        self.notification_ttl = {}
        self.animation_ms = 0.0
        self.frame_index = 0
        #: True while the hero's box overlaps open (unbridged) water.
        self.in_water = False
        #: True when the water test in the last frame put the hero in the river.
        self.stood_in_water = False
        self._carry = [0.0, 0.0]
        self._bubbles = {}

    # -- look ------------------------------------------------------------------
    @property
    def sprite(self) -> pygame.Surface:
        """Current frame: the walking cycle while moving, otherwise idle."""
        return self.frame(self.facing, self.frame_index if self.moving else 0)

    @property
    def position(self) -> tuple:
        """``(x, y)`` centre of the hero in world coordinates."""
        return (self.rect.centerx, self.rect.centery)

    @property
    def ground_point(self) -> tuple:
        """``(x, y)`` point where the hero's feet touch the world."""
        return (self.rect.centerx, self.rect.bottom)

    @classmethod
    def collision_box(cls, rect) -> pygame.Rect:
        """
        Shrink a proposed position to the part of the hero that is solid.

        Only the feet collide.  Everything above them is still drawn and still
        marks where the hero is - for the camera, for the radius a hint is
        measured from, for the vessel the hero has to climb into - but it no
        longer shoves scenery out of the way.  That is what lets the hero walk up
        behind a tree and be hidden by the canopy instead of being stopped by the
        square of air the canopy was painted inside, and the depth sort already
        draws by the height of the feet, so the overlap reads as standing behind
        a trunk rather than stuck inside one.

        @param rect: Rect-like box the hero is proposed to occupy
        @returns The lowest :data:`FOOTPRINT` of that box, where the feet are
        """
        source = pygame.Rect(rect)
        height = max(1, int(round(source.height * FOOTPRINT)))
        # Built from the bottom edge up, because that is where the feet are.  It
        # is also the only way to do it: assigning to a pygame rect's top moves
        # the rect instead of resizing it, which would put this box underneath
        # the hero rather than at the bottom of them.
        return pygame.Rect(source.left, source.bottom - height,
                           source.width, height)

    @property
    def collision_rect(self) -> pygame.Rect:
        """Where the hero actually touches the world: the feet, not the sprite."""
        return self.collision_box(self.rect)

    def frame(self, facing: str = None, index: int = 0) -> pygame.Surface:
        """
        Look up one animation frame, tolerating a partial frame table.

        @param facing: Facing name, defaults to the current one
        @param index: Frame index inside that facing's cycle
        @returns Surface to draw for that pose
        """
        name = self.facing if facing is None else str(facing)
        if name not in FACING_VECTORS:
            name = "down"
        surface = self.frames.get((name, max(0, int(index))))
        if surface is None:
            surface = self.frames.get((name, 0))
        if surface is None:
            surface = self.frames.get(name)
        if surface is None:
            surface = sprites.create_player_sprite(name, 0, self.size)
            self.frames[(name, 0)] = surface
        return surface


    # -- input -----------------------------------------------------------------
    @staticmethod
    def _legacy_vector(keys) -> tuple:
        """
        Read WASD/arrow movement straight out of a pygame key state sequence.

        This is the documented contract path: ``handle_input(keys)`` has to work
        without an :class:`input_manager.InputManager`, so the default layout is
        duplicated here as a safety net.

        @param keys: Sequence returned by :func:`pygame.key.get_pressed`
        @returns ``(dx, dy)`` in the -1 to 1 range
        """
        def held(*codes):
            for code in codes:
                try:
                    if keys[code]:
                        return 1
                except (IndexError, TypeError):
                    return 0
            return 0

        dx = held(pygame.K_d, pygame.K_RIGHT) - held(pygame.K_a, pygame.K_LEFT)
        dy = held(pygame.K_s, pygame.K_DOWN) - held(pygame.K_w, pygame.K_UP)
        return (dx, dy)

    def handle_input(self, keys=None, input_manager=None) -> tuple:
        """
        Turn held keys into a movement vector and a facing direction.

        @param keys: Key state, defaults to :func:`pygame.key.get_pressed`
        @param input_manager: Optional :class:`input_manager.InputManager` so
            controls rebound in the options menu take effect
        @returns The normalised ``(dx, dy)`` vector now stored in
            :attr:`direction`
        """
        if input_manager is not None and hasattr(input_manager, 'movement_vector'):
            vector = input_manager.movement_vector(keys)
        else:
            if keys is None:
                try:
                    keys = pygame.key.get_pressed()
                except pygame.error:  # pragma: no cover - display never opened
                    keys = ()
            vector = self._legacy_vector(keys)
        return self.set_direction(vector)

    def set_direction(self, vector) -> tuple:
        """
        Store a movement vector, normalising diagonals and picking a facing.

        Diagonals are scaled to the length of a straight walk so the hero never
        travels 41% faster with two keys held, and the facing flips to the
        dominant axis - the axis the player is most likely aiming at.

        @param vector: ``(dx, dy)`` raw input vector, usually -1/0/1 per axis
        @returns The normalised vector now stored in :attr:`direction`
        """
        try:
            dx, dy = float(vector[0]), float(vector[1])
        except (TypeError, ValueError, IndexError):
            dx = dy = 0.0
        if dx or dy:
            length = math.sqrt(dx * dx + dy * dy)
            self.direction = (dx / length, dy / length)
            if abs(dx) >= abs(dy):
                self.facing = "right" if dx > 0 else "left"
            else:
                self.facing = "down" if dy > 0 else "up"
        else:
            self.direction = (0.0, 0.0)
        return self.direction

    def stop(self) -> None:
        """Cut all movement at once (used when the game pauses or loses focus)."""
        self.direction = (0.0, 0.0)
        self.moving = False
        self._carry = [0.0, 0.0]

    # -- movement ----------------------------------------------------------------
    def blocked(self, rect, forest=None) -> bool:
        """
        Report whether the hero may not stand at *rect*.

        The feet decide it rather than the whole sprite, which is what lets the
        hero's upper half lean into a bush, a trunk or the far bank of a stream
        without being turned away from it.  See :meth:`collision_box`.

        @param rect: Proposed position in world coordinates
        @param forest: Forest to collide with; without one only the world
            boundary is enforced
        @returns True when the position is not walkable
        """
        feet = self.collision_box(rect)
        if forest is not None:
            return forest.is_blocked(feet)
        return not self.world_rect.contains(feet)

    def _step_axis(self, distance: float, axis: int) -> int:
        """
        Convert a fractional distance into whole pixels, carrying the rest.

        At four pixels per frame this is exact, but a frame-rate dip makes the
        step fractional; without the carry the hero would quietly lose ground
        every time the monitor and the clock disagreed.

        @param distance: Distance to travel on this axis in pixels
        @param axis: 0 for horizontal, 1 for vertical
        @returns Whole pixels to move this frame
        """
        total = float(distance) + self._carry[axis]
        whole = int(total)
        self._carry[axis] = total - whole
        return whole

    def _try_move(self, step_x: int, step_y: int, forest) -> bool:
        """
        Move along one axis, halving the step until the way is clear.

        Trying smaller and smaller steps is what turns a wall into a slide: when
        the hero walks diagonally into a tree the blocked axis gives up while the
        free axis keeps carrying them past the trunk.

        @param step_x: Horizontal displacement in whole pixels
        @param step_y: Vertical displacement in whole pixels
        @param forest: Forest to collide with, or None to only clamp the bounds
        @returns True when the hero ended up moving
        """
        for _ in range(max(1, STEP_HALVINGS + 1)):
            if not step_x and not step_y:
                break
            proposed = self.rect.move(step_x, step_y)
            if not self.blocked(proposed, forest):
                self.rect.topleft = proposed.topleft
                return True
            step_x = int(step_x / 2) if step_x else 0
            step_y = int(step_y / 2) if step_y else 0
        return False

    def walk(self, dt: float = 1.0, forest=None) -> tuple:
        """
        Apply :attr:`direction` to the rect, sliding around anything in the way.

        The two axes are resolved one after the other instead of as a single
        diagonal move, which is the standard trick that lets a player slide along
        a corridor instead of jamming into the corner.

        @param dt: Elapsed time measured in 60 Hz frames
        @param forest: Forest to collide with, or None for boundary clamping
        @returns ``(dx, dy)`` whole pixels actually gained on each axis
        """
        dt = max(0.0, float(dt))
        step_x = self._step_axis(self.direction[0] * self.speed * dt, 0)
        step_y = self._step_axis(self.direction[1] * self.speed * dt, 1)
        moved_x = self._try_move(step_x, 0, forest)
        moved_y = self._try_move(0, step_y, forest)
        return (step_x if moved_x else 0, step_y if moved_y else 0)

    def _advance_animation(self, dt: float) -> None:
        """
        Cycle the walk frames while moving, snap back to idle when standing.

        @param dt: Elapsed time measured in 60 Hz frames
        """
        if not self.moving:
            self.animation_ms = 0.0
            self.frame_index = 0
            return
        self.animation_ms += dt * (1000.0 / max(1, int(config.FPS)))
        total = max(1, int(config.ANIMATION_FRAMES) * 2)
        step = max(1, int(config.ANIMATION_STEP_MS))
        self.frame_index = int(self.animation_ms // step) % total

    def _refresh_water(self, forest) -> bool:
        """
        Re-test whether the hero is standing in open, unbridged water.

        The feet answer for the hero, as they do for every other wall: wading is
        something that happens to the part of you that is in the river, and the
        hero who leans over the bank from a dry bank is not yet wet.

        @param forest: Forest to test against, or None to clear the flag
        @returns True on the frame the hero waded in (used to cue the splash)
        """
        now = bool(forest is not None
                   and forest.in_water(self.collision_rect))
        entered = now and not self.in_water
        self.in_water = now
        return entered

    def update(self, dt: float = 1.0, forest=None) -> pygame.Rect:
        """
        Walk, animate and age the bubbles: one frame of the hero's life.

        @param dt: Elapsed time measured in 60 Hz frames; a forest may also be
            passed on its own as ``update(forest)``
        @param forest: Forest to collide with, or None to clamp to the world box
        @returns The hero's rect after moving
        """
        if hasattr(dt, 'is_blocked') and forest is None:
            dt, forest = 1.0, dt
        dt = max(0.0, float(dt))
        self.moving = bool(self.direction[0] or self.direction[1])
        if self.moving:
            self.walk(dt, forest)
        self._advance_animation(dt)
        self._refresh_water(forest)
        self.update_notifications()
        return self.rect

    # -- placement -----------------------------------------------------------------
    @staticmethod
    def _ring(radius: int) -> list:
        """
        Offsets on a square ring of *radius* pixels, sampled every half radius.

        @param radius: Ring radius in pixels; 0 yields only ``(0, 0)``
        @returns List of ``(dx, dy)`` offsets around a centre
        """
        radius = max(0, int(radius))
        if not radius:
            return [(0, 0)]
        stride = max(1, radius // 2)
        offsets = []
        for delta_x in range(-radius, radius + 1, stride):
            offsets.append((delta_x, -radius))
            offsets.append((delta_x, radius))
        for delta_y in range(-radius + stride, radius, stride):
            offsets.append((-radius, delta_y))
            offsets.append((radius, delta_y))
        return offsets

    def respawn(self, position, forest=None) -> bool:
        """
        Drop the hero on *position*, edging out of terrain when it is occupied.

        A hiding spot or a boulder can legitimately end up almost touching the
        spawn clearing, so the hero is nudged outward ring by ring instead of
        being left stuck inside a tree trunk at the start of every round.

        @param position: ``(x, y)`` centre to place the hero on
        @param forest: Forest used to test walkability
        @returns True when a walkable spot was found
        """
        centre = (int(position[0]), int(position[1]))
        for radius in RESPAWN_RADII:
            for delta_x, delta_y in self._ring(radius):
                probe = self.rect.copy()
                probe.center = (centre[0] + delta_x, centre[1] + delta_y)
                if not self.blocked(probe, forest):
                    self.rect.center = probe.center
                    self.stop()
                    return True
        self.rect.center = centre
        _logger.warning("No walkable spot found near %r, placing hero anyway",
                        centre)
        return False

    # -- notifications -------------------------------------------------------------
    def add_notification(self, text: str, kind: str = "info",
                         frames: int = None) -> list:
        """
        Queue a bubble above the hero, refreshing a matching one already live.

        Showing "A fairy is hiding here!" three times in a row would bury the
        hero under identical bubbles, so re-adding the same text simply pushes
        that bubble's remaining time back up instead of stacking another copy.

        @param text: Message to show, for example ``"+1"``
        @param kind: Bubble accent: ``info``, ``found``, ``hint`` or ``warn``
        @param frames: Lifetime in frames, defaults to NOTIFICATION_LIFETIME
        @returns The live ``[text, frames_remaining]`` entry, or None if the
            message was blank
        """
        text = "" if text is None else str(text)
        if not text.strip():
            return None
        lifetime = max(1, int(config.NOTIFICATION_LIFETIME if frames is None
                              else frames))
        for entry in self.notifications:
            if entry[0] == text:
                entry[1] = max(entry[1], lifetime)
                break
        else:
            entry = [text, lifetime]
            self.notifications.append(entry)
            while len(self.notifications) > max(1, MAX_NOTIFICATIONS):
                oldest = self.notifications.pop(0)
                self.notification_kinds.pop(oldest[0], None)
                self.notification_ttl.pop(oldest[0], None)
        self.notification_kinds[text] = str(kind)
        self.notification_ttl[text] = lifetime
        return entry

    def notify(self, text: str, kind: str = "info", frames: int = None) -> list:
        """
        Friendly alias of :meth:`add_notification` used by the game code.

        @param text: Message to show
        @param kind: Bubble accent name
        @param frames: Lifetime in frames
        @returns The live notification entry
        """
        return self.add_notification(text, kind, frames)

    def update_notifications(self) -> None:
        """Age every live bubble by one frame and drop the expired ones."""
        alive = []
        for entry in self.notifications:
            entry[1] -= 1
            if entry[1] > 0:
                alive.append(entry)
            else:
                self.notification_kinds.pop(entry[0], None)
                self.notification_ttl.pop(entry[0], None)
        self.notifications = alive

    def get_notifications(self) -> list:
        """
        Snapshot the bubbles so a caller cannot mutate the live list.

        @returns List of ``[text, frames_remaining]`` copies
        """
        return [list(entry) for entry in self.notifications]

    def clear_notifications(self) -> None:
        """Remove every bubble at once (used when a round starts or ends)."""
        del self.notifications[:]
        self.notification_kinds.clear()
        self.notification_ttl.clear()

    def notification_age(self, entry) -> float:
        """
        How far through its life a bubble is, for the rise and fade animation.

        @param entry: ``[text, frames_remaining]`` pair
        @returns 0.0 when queued, climbing to 1.0 as it expires
        """
        lifetime = float(self.notification_ttl.get(entry[0],
                                                   config.NOTIFICATION_LIFETIME))
        remaining = max(0.0, float(entry[1]))
        if lifetime <= 0.0:
            return 1.0
        return min(1.0, max(0.0, 1.0 - remaining / lifetime))

    # -- rendering -------------------------------------------------------------------
    def bubble(self, text: str, kind: str = "info") -> pygame.Surface:
        """
        Render one notification bubble, caching the surface per message.

        Bubbles are text-heavy: re-rendering the font every frame would eat a
        noticeable slice of the frame budget, so one surface per message is kept
        and reused, and only the fade is animated.

        @param text: Message drawn inside the bubble
        @param kind: Bubble accent name understood by the sprite factory
        @returns Surface containing the rendered bubble
        """
        key = (text, str(kind))
        surface = self._bubbles.get(key)
        if surface is None:
            if len(self._bubbles) > 32:  # keep the cache from growing forever
                self._bubbles.clear()
            surface = sprites.create_notification_sprite(text, kind=str(kind))
            self._bubbles[key] = surface
        return surface

    def draw_notifications(self, screen, anchor) -> None:
        """
        Float the live bubbles over the hero's head, rising and fading out.

        @param screen: Destination surface in window coordinates
        @param anchor: Where the hero is being drawn, in window coordinates
        """
        area = pygame.Rect(int(anchor[0]), int(anchor[1]),
                           max(1, int(anchor[2])), max(1, int(anchor[3])))
        for index, entry in enumerate(self.notifications):
            text = entry[0]
            surface = self.bubble(text, self.notification_kinds.get(text, "info"))
            age = self.notification_age(entry)
            faded = surface.copy()
            faded.set_alpha(max(0, min(255, int(255 * (1.0 - 0.85 * age)))))
            rise = int(round(NOTIFICATION_RISE * age))
            left = area.centerx - faded.get_width() // 2
            top = (area.top - faded.get_height() - rise
                   - NOTIFICATION_STACK * index)
            screen.blit(faded, (left, top))

    def draw(self, screen, camera=None) -> None:
        """
        Draw the hero and their bubbles, optionally through a camera.

        @param screen: Destination surface
        @param camera: Camera translating world coordinates into window space
        """
        target = self.rect if camera is None else camera.to_screen(self.rect)
        surface = self.sprite
        screen.blit(surface, target)
        self.draw_notifications(screen, target)

    # -- gameplay helpers --------------------------------------------------------------


    def distance_to(self, target) -> float:
        """
        Distance from the hero's centre to a rectangle or a point.

        @param target: Rect-like box or ``(x, y)`` point in world coordinates
        @returns Distance in pixels
        """
        centre_x = getattr(target, 'centerx', None)
        centre_y = getattr(target, 'centery', None)
        if centre_x is None:
            centre_x, centre_y = float(target[0]), float(target[1])
        delta_x = float(centre_x) - self.rect.centerx
        delta_y = float(centre_y) - self.rect.centery
        return math.sqrt(delta_x * delta_x + delta_y * delta_y)

    def status(self) -> dict:
        """
        Debug snapshot of where the hero is and what they are doing.

        @returns Dictionary of position, facing, movement and bubble state
        """
        return {'position': self.position, 'facing': self.facing,
                'direction': tuple(round(value, 2) for value in self.direction),
                'moving': self.moving, 'in_water': self.in_water,
                'frame': self.frame_index,
                'notifications': self.get_notifications()}

    def __repr__(self):
        """Debug representation showing position, facing and movement."""
        return '<Player at (%d, %d) facing %s %s>' % (
            self.rect.centerx, self.rect.centery, self.facing,
            'walking' if self.moving else 'idle')
