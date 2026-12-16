"""
WHIMSICAL FOREST - Game State Management

Finite state machine that owns the current screen of the game (main menu,
exploration, pause overlay, options screen, victory screen) and the rules for
moving between them.  Everything else in the project asks this object what is
running instead of tracking booleans of its own, which keeps the transition
table documented in the design in one place:

    MENU      -> PLAYING    (New Game)
    MENU      -> OPTIONS    (Options opened from the menu)
    PLAYING   -> PAUSED     (ESC pressed)
    PAUSED    -> PLAYING    (Continue)
    PAUSED    -> OPTIONS    (Options opened while paused)
    PAUSED    -> MENU       (Quit to menu)
    OPTIONS   -> MENU / PLAYING / PAUSED (Back / Apply - returns to the caller)
    PLAYING   -> GAME_OVER  (every creature discovered)
    GAME_OVER -> PLAYING    (close the report and go and find the vessel)
    PLAYING   -> TRAVEL     (clad aboard the boat or plane at the end of the island)
    TRAVEL    -> PLAYING    (Land on the new island)
    TRAVEL    -> MENU       (Abandon the crossing)
    GAME_OVER -> MENU       (Back to menu)

    PAUSED, OPTIONS and GAME_OVER are *overlays*: opening one remembers the
    state it interrupted and :meth:`GameState.resume_previous_state` unwinds
    them in that order, so the options screen always hands control back to
    whoever opened it - the menu, the forest, or the pause card.

State values are plain strings (``"menu"``, ``"playing"``, ...) so they can be
written to disk, printed in logs and compared without importing this module.
"""
import logging_config

_logger = logging_config.get_logger("game_state")


class GameStateEnum(object):
    """String constants for every state the game can be in."""

    MENU = "menu"
    PLAYING = "playing"
    PAUSED = "paused"
    OPTIONS = "options"
    GAME_OVER = "game_over"
    TRAVEL = "travel"

    #: Every valid state, used for validation and iteration.
    ALL = (MENU, PLAYING, PAUSED, OPTIONS, GAME_OVER, TRAVEL)

    #: Human readable captions used by the pause/victory overlays.
    LABELS = {
        MENU: "Main Menu",
        PLAYING: "Exploring",
        PAUSED: "Paused",
        OPTIONS: "Options",
        GAME_OVER: "Forest Mapped",
        TRAVEL: "Setting Sail",
    }

    @staticmethod
    def coerce(value, default=None):
        """
        Convert *value* into one of the known state strings.

        @param value: A state string, a ``GameStateEnum`` attribute, or any
            object whose ``state``/``value`` attribute holds one of those
        @param default: Returned when *value* cannot be interpreted; when None
            a :class:`ValueError` is raised instead
        @returns Canonical state string
        """
        candidate = value
        for attribute in ("value", "state"):
            if hasattr(candidate, attribute):
                candidate = getattr(candidate, attribute)
                break
        if isinstance(candidate, str):
            normalised = candidate.strip().lower()
            if normalised in GameStateEnum.ALL:
                return normalised
        if default is not None:
            return default
        raise ValueError("Unknown game state: %r" % (value,))


#: Allowed destinations for each state, matching the transition table above.
TRANSITION_TABLE = {
    GameStateEnum.MENU: (GameStateEnum.PLAYING, GameStateEnum.OPTIONS),
    # The crossing hangs off the round and not off the victory card: an island is
    # left by walking to its vessel and asking it to go, and the hero is standing
    # in the forest by the time they do that.
    GameStateEnum.PLAYING: (GameStateEnum.PAUSED, GameStateEnum.OPTIONS,
                            GameStateEnum.GAME_OVER, GameStateEnum.TRAVEL,
                            GameStateEnum.MENU),
    GameStateEnum.PAUSED: (GameStateEnum.PLAYING, GameStateEnum.OPTIONS,
                           GameStateEnum.MENU),
    GameStateEnum.OPTIONS: (GameStateEnum.MENU, GameStateEnum.PLAYING,
                            GameStateEnum.PAUSED),
    GameStateEnum.GAME_OVER: (GameStateEnum.PLAYING, GameStateEnum.MENU),
    # The crossing is not an overlay: the forest behind it has already been
    # handed over, so the only ways out of it are to arrive somewhere.
    GameStateEnum.TRAVEL: (GameStateEnum.PLAYING, GameStateEnum.MENU),
}

#: States that cover the game instead of replacing it.  Opening one remembers
#: what it interrupted so :meth:`GameState.resume_previous_state` can hand
#: control straight back: the options screen returns to the pause card when
#: that is where the player pressed "Options", and back to the menu when the
#: menu is where it was opened from.
OVERLAY_STATES = (GameStateEnum.PAUSED, GameStateEnum.OPTIONS,
                  GameStateEnum.GAME_OVER)


class GameState(object):
    """
    Manages the current state and transitions between game states.

    The five contract constants are exposed both as class attributes (so callers
    can write ``GameState.PLAYING``) and through :class:`GameStateEnum`.
    """

    #: Contract constants (macro_architecture.md "Game State Contract").
    MENU = GameStateEnum.MENU
    PLAYING = GameStateEnum.PLAYING
    PAUSED = GameStateEnum.PAUSED
    OPTIONS = GameStateEnum.OPTIONS
    GAME_OVER = GameStateEnum.GAME_OVER
    #: Not part of the original contract: the voyage between two islands, which
    #: the victory screen offers once an island has been mapped.
    TRAVEL = GameStateEnum.TRAVEL

    #: Every valid state string.
    ALL = GameStateEnum.ALL

    #: Captions for overlays and log lines.
    LABELS = GameStateEnum.LABELS

    #: Longest the debugging visit log is ever allowed to grow.
    HISTORY_LIMIT = 32

    def __init__(self, initial_state: str = None):
        """
        Initialize with MENU (or *initial_state*) as the starting state.

        @param initial_state: Optional alternate boot state, e.g. ``"playing"``
        """
        self._current_state = (GameStateEnum.MENU if initial_state is None
                               else GameStateEnum.coerce(initial_state))
        self._previous_state = None
        #: States to hand control back to, newest last: one entry per overlay
        #: that is currently covering the game.
        self._resume_stack = []
        #: Bounded log of the states recently left behind, oldest first.
        self._history = []

    @property
    def current_state(self) -> str:
        """The active state string."""
        return self._current_state

    @property
    def previous_state(self):
        """The state recorded before the current one, or None."""
        return self._previous_state


    def can_change_state(self, new_state) -> bool:
        """
        Report whether a transition from the current state is legal.

        @param new_state: Proposed destination state
        @returns True when the transition table permits it
        """
        try:
            target = GameStateEnum.coerce(new_state)
        except ValueError:
            return False
        return target == self._current_state or target in TRANSITION_TABLE.get(
            self._current_state, ())

    def change_state(self, new_state, force: bool = False) -> None:
        """
        Transition to a new game state.

        Every transition records the state it leaves, so an overlay hands
        control straight back through :meth:`resume_previous_state`: the pause
        card remembers the forest it interrupted, and the options screen
        remembers whoever opened it (the menu, the forest, or the pause card).

        @param new_state: The target game state to transition to
        @param force: Allow transitions missing from the transition table
        @raises ValueError: When *new_state* is unknown, or when it is illegal
            and *force* is False
        """
        target = GameStateEnum.coerce(new_state)
        if target == self._current_state:
            return
        if target not in TRANSITION_TABLE.get(self._current_state, ()):
            if not force:
                raise ValueError("Illegal state transition: %s -> %s"
                                 % (self._current_state, target))
            _logger.warning("Forcing illegal transition %s -> %s",
                            self._current_state, target)

        origin = self._current_state
        self._remember(origin)
        if target in OVERLAY_STATES:
            # The overlay can be resumed back to whatever it interrupts.
            self._resume_stack.append(origin)
        elif origin in OVERLAY_STATES:
            # The overlay was abandoned (Quit to Menu, Search Again) instead of
            # resumed, so nothing underneath it may be handed control back to.
            del self._resume_stack[:]
        self._previous_state = origin
        self._current_state = target
        _logger.info("State %s -> %s", origin, target)

    def _remember(self, state: str) -> None:
        """
        Append *state* to the bounded visit log kept for the log file.

        @param state: State being left behind
        """
        self._history.append(state)
        excess = len(self._history) - int(self.HISTORY_LIMIT)
        if excess > 0:
            del self._history[:excess]

    def overlay_open(self) -> bool:
        """
        Report whether an overlay is covering the game right now.

        @returns True while PAUSED, OPTIONS or GAME_OVER is showing
        """
        return self._current_state in OVERLAY_STATES

    def resume_stack(self) -> list:
        """
        Overlays waiting to be handed back, oldest first.

        @returns Copy of the resume stack, one entry per open overlay
        """
        return list(self._resume_stack)

    def resume_previous_state(self) -> None:
        """
        Leave the current overlay state, returning to the state it interrupted.

        Used by the pause overlay (PAUSED -> PLAYING) and by the options screen,
        which hands control back to whoever opened it (MENU, PLAYING or PAUSED).
        Overlays stack, so closing the options screen that was opened from the
        pause card lands back on the pause card, and a second call from there
        returns to the forest.  Any state that is not an overlay is left alone.
        """
        origin = self._current_state
        if origin not in OVERLAY_STATES:
            _logger.warning("resume_previous_state() ignored while in %s "
                            "(only %s can be resumed)", origin,
                            "/".join(OVERLAY_STATES))
            return
        if self._resume_stack:
            target = self._resume_stack.pop()
        else:
            target = (self._previous_state
                      if self._previous_state not in OVERLAY_STATES else None)
        if target is None or target == origin:
            target = (GameStateEnum.PLAYING if origin == GameStateEnum.PAUSED
                      else GameStateEnum.MENU)
            _logger.warning("resume_previous_state() had nowhere to return to "
                            "from %s; falling back to %s", origin, target)
        self._remember(origin)
        self._current_state = GameStateEnum.coerce(target, GameStateEnum.MENU)
        self._previous_state = origin
        _logger.info("Resumed %s -> %s", origin, self._current_state)

    def reset(self, state: str = MENU) -> None:
        """
        Forget the history and restart in *state* (used when starting a new run).

        @param state: State to boot into
        """
        self._current_state = GameStateEnum.coerce(state)
        self._previous_state = None
        del self._resume_stack[:]
        self._history = []
        _logger.info("State machine reset to %s", self._current_state)

    def history(self) -> list:
        """
        Return a copy of the recent visit log, oldest first.

        The log is capped at :attr:`HISTORY_LIMIT` entries and exists to make
        the log file readable; handing control back uses :meth:`resume_stack`.

        @returns List of state strings
        """
        return list(self._history)
