"""
WHIMSICAL FOREST - Input Manager

Turns the textual key names stored in ``config.KEY_BINDINGS`` /
``settings.GameSettings`` (``{'up': 'w', 'check': 'space', ...}``) into pygame
key constants, so the options menu can re-bind movement without any module
except this one ever touching pygame's key table.

Responsibilities:

* resolve key names both ways (``"space"`` <-> ``pygame.K_SPACE``),
* expose ``is_action_pressed`` / ``get_direction`` for the player controller,
* report single-shot actions from ``KEYDOWN`` events (Space to check, ESC to
  pause) so those presses are not repeated every frame while the key is held,
* keep the alternative arrow keys wired up so WASD players still get arrows and
  arrow-first players still get WASD (``config.FALLBACK_MOVEMENT_KEYS``),
* reject impossible bindings (unknown key names) and log what happened instead
  of raising.
"""
import pygame

import config
import logging_config

_logger = logging_config.get_logger("input")

#: Screen-space vector applied for each movement action.
DIRECTION_VECTORS = {
    'up': (0, -1),
    'down': (0, 1),
    'left': (-1, 0),
    'right': (1, 0),
}

#: Keys the player may assign to an action in the options menu.
KEY_NAMES = [chr(code) for code in range(ord('a'), ord('z') + 1)]
KEY_NAMES += [str(digit) for digit in range(0, 10)]
KEY_NAMES += ['up', 'down', 'left', 'right', 'space', 'escape', 'return',
              'tab', 'shift', 'ctrl']
KEY_NAMES = list(dict.fromkeys(KEY_NAMES))

#: Keys that may never be captured by the re-binding widget because the window
#: manager or pygame itself needs them.
PROTECTED_KEY_NAMES = ()

#: Hard-coded name -> constant pairs used when ``pygame.key.key_code`` cannot
#: resolve a name (older SDL builds, exotic keyboard layouts).
_FALLBACK_CODES = {
    'space': pygame.K_SPACE,
    'escape': pygame.K_ESCAPE,
    'esc': pygame.K_ESCAPE,
    'return': pygame.K_RETURN,
    'enter': pygame.K_RETURN,
    'tab': pygame.K_TAB,
    'backspace': pygame.K_BACKSPACE,
    'delete': pygame.K_DELETE,
    'shift': pygame.K_LSHIFT,
    'ctrl': pygame.K_LCTRL,
    'alt': pygame.K_LALT,
    'up': pygame.K_UP,
    'down': pygame.K_DOWN,
    'left': pygame.K_LEFT,
    'right': pygame.K_RIGHT,
}


def key_code_for(name: str) -> int:
    """
    Translate a textual key name into a pygame key constant.

    @param name: Key name such as ``"w"``, ``"space"`` or ``"escape"``
    @returns pygame key constant
    @raises ValueError: When the name does not map onto a keyboard key
    """
    text = str(name or '').strip().lower()
    if not text:
        raise ValueError("Empty key name")
    if text in _FALLBACK_CODES:
        return int(_FALLBACK_CODES[text])
    reason = None
    try:
        code = int(pygame.key.key_code(text))
    except Exception as exc:  # pragma: no cover - depends on SDL version
        code = 0
        reason = exc
    if not code and len(text) == 1:
        # SDL numbers letters and digits by their *lowercase* ASCII value, so a
        # single character is already its own keycode.  Uppercasing here used to
        # hand back 87 for "w" while pygame listens on 119, which silently
        # killed every letter binding - arrows kept working because they come
        # from _FALLBACK_CODES above.
        code = ord(text)
    if not code:
        raise ValueError("Unknown key name %r%s"
                         % (name, "" if reason is None else " (%s)" % reason))
    return code


def key_name_for(keycode: int) -> str:
    """
    Human readable name of a pygame key constant, ready for the UI.

    @param keycode: pygame key constant coming from a ``KEYDOWN`` event
    @returns Lowercase key name, e.g. ``"w"`` or ``"space"``
    """
    try:
        name = pygame.key.name(int(keycode))
    except (ValueError, TypeError, pygame.error):
        name = ''
    if name:
        return name.lower()
    for candidate, code in _FALLBACK_CODES.items():
        if code == int(keycode):
            return candidate
    if 32 <= int(keycode) < 127:
        return chr(int(keycode)).lower()
    return "key%d" % int(keycode)


def display_key_name(name: str) -> str:
    """
    Pretty-print a key name for a button label (``space`` -> ``Space``).

    @param name: Internal lowercase key name
    @returns Capitalised label suitable for the options menu
    """
    text = str(name or '').strip()
    if not text:
        return "???"
    if len(text) == 1:
        return text.upper()
    return text.replace('_', ' ').title()


class InputManager(object):
    """
    Action based keyboard input built from a re-configurable binding map.

    @ivar bindings: ``{action: key name}`` mapping currently in force
    """

    def __init__(self, key_bindings: dict = None):
        """
        Create a manager, defaulting to :data:`config.DEFAULT_KEY_BINDINGS`.

        @param key_bindings: Optional ``{action: key name}`` overrides
        """
        self.bindings = dict(config.DEFAULT_KEY_BINDINGS)
        #: Set while the options menu waits for the player to press a key.
        self.listening_action = None
        #: Action that lost its key during the last :meth:`rebind` call.
        self.last_conflict = None
        self._code_to_action = {}
        self.set_bindings(key_bindings)

    def __repr__(self):
        """Debug representation listing the configured actions."""
        return "<InputManager %s>" % (", ".join(
            "%s=%s" % (action, self.bindings.get(action, '?'))
            for action in config.BINDABLE_ACTIONS))

    # -- binding management ---------------------------------------------------
    def set_bindings(self, key_bindings: dict = None) -> dict:
        """
        Replace bindings entry by entry, ignoring names pygame cannot resolve.

        @param key_bindings: ``{action: key name}`` values (None keeps current)
        @returns The resulting binding dictionary
        """
        for action, name in dict(key_bindings or {}).items():
            if action not in config.BINDABLE_ACTIONS:
                _logger.warning("Ignoring unknown action binding %r", action)
                continue
            try:
                key_code_for(name)
            except ValueError as exc:
                _logger.warning("Ignoring binding %s=%r (%s)", action, name, exc)
                continue
            self.bindings[action] = str(name).strip().lower()
        self._rebuild_lookup()
        return self.snapshot()

    def _rebuild_lookup(self) -> None:
        """Recompute the ``keycode -> action`` table after a binding change."""
        self._code_to_action = {}
        for action, name in self.bindings.items():
            try:
                code = key_code_for(name)
            except ValueError as exc:
                _logger.warning("Unbindable key %r for %s (%s)", name, action, exc)
                continue
            self._code_to_action.setdefault(code, action)
        # Arrow keys remain wired to movement even when the player binds WASD.
        for action, fallbacks in config.FALLBACK_MOVEMENT_KEYS.items():
            for name in fallbacks:
                try:
                    code = key_code_for(name)
                except ValueError:
                    continue
                self._code_to_action.setdefault(code, action)

    def reset_defaults(self) -> dict:
        """
        Restore :data:`config.DEFAULT_KEY_BINDINGS`.

        @returns The restored binding dictionary
        """
        self.bindings = dict(config.DEFAULT_KEY_BINDINGS)
        self.last_conflict = None
        self._rebuild_lookup()
        _logger.info("Key bindings reset to defaults")
        return self.snapshot()

    def rebind(self, action: str, name: str):
        """
        Point *action* at a new key, swapping with whoever already holds it.

        @param action: One of :data:`config.BINDABLE_ACTIONS`
        @param name: Key name typed/pressed by the player
        @returns Name of the action that had to give the key up - it is handed
            the key *action* used to hold, so no action is ever left without a
            key - or None when there was no conflict
        @raises ValueError: When the action or key name is unknown
        """
        if action not in config.BINDABLE_ACTIONS:
            raise ValueError("Cannot bind unknown action %r" % (action,))
        text = str(name or '').strip().lower()
        if text in PROTECTED_KEY_NAMES:
            raise ValueError("Key %r is reserved by the system" % (name,))
        try:
            key_code_for(text)
        except ValueError as exc:
            raise ValueError("Cannot bind %s to %r (%s)" % (action, name, exc))
        stolen_from = None
        previous = str(self.bindings.get(action, '')).strip().lower()
        for other, other_name in list(self.bindings.items()):
            if other != action and other_name == text:
                stolen_from = other
                break
        self.bindings[action] = text
        if stolen_from is not None:
            if previous and previous != text:
                # Swap the two keys over: stealing one action's key outright
                # would leave it unreachable - including the pause action,
                # which would lock the player out of the options screen.
                self.bindings[stolen_from] = previous
                _logger.info("Keys swapped between %s and %s (%s <-> %s)",
                             action, stolen_from, text, previous)
            else:
                self.bindings[stolen_from] = config.DEFAULT_KEY_BINDINGS.get(
                    stolen_from, text)
                _logger.info("Key %r moved from %s to %s", text, stolen_from,
                             action)
        self.last_conflict = stolen_from
        self._rebuild_lookup()
        return stolen_from

    def snapshot(self) -> dict:
        """
        Copy of the current bindings, safe to store in the settings draft.

        @returns ``{action: key name}`` dictionary
        """
        return dict(self.bindings)

    def binding_for(self, action: str) -> str:
        """
        Key name currently bound to *action*.

        @param action: Action name
        @returns Key name, or the default when the action is unbound
        """
        return self.bindings.get(action,
                                 config.DEFAULT_KEY_BINDINGS.get(action, ''))


    def describe(self, action: str) -> str:
        """
        Short label describing an action's binding, used by HUD help text.

        @param action: Action name
        @returns Label such as ``"W / Up"``
        """
        name = display_key_name(self.binding_for(action))
        fallbacks = config.FALLBACK_MOVEMENT_KEYS.get(action, ())
        if fallbacks:
            return "%s / %s" % (name, "/".join(display_key_name(item)
                                               for item in fallbacks))
        return name

    # -- state queries ---------------------------------------------------------
    def _key_state(self, keys, code: int) -> bool:
        """
        Read one key out of a keyboard snapshot.

        @param keys: pygame key sequence (None polls pygame right now)
        @param code: pygame key constant to look up
        @returns True when the key is held
        """
        if keys is None:
            keys = pygame.key.get_pressed()
        try:
            return bool(keys[code])
        except (IndexError, TypeError, KeyError):
            return code in keys

    def is_action_pressed(self, action: str, keys=None) -> bool:
        """
        Report whether *action* is currently held.

        Accepts three snapshot styles: a pygame key sequence indexed by key
        constant, a ``{action: bool}`` map (handy for tests and replays), or
        ``None`` which polls pygame immediately.

        @param action: Action name from :data:`config.BINDABLE_ACTIONS`
        @param keys: Keyboard snapshot
        @returns True when the action's key (or a fallback key) is down
        """
        if isinstance(keys, dict):
            if action in keys:
                return bool(keys[action])
            name = self.binding_for(action)
            held = bool(keys.get(name, False))
            fallbacks = config.FALLBACK_MOVEMENT_KEYS.get(action, ())
            return held or any(bool(keys.get(item, False)) for item in fallbacks)
        codes = [code for code, bound in self._code_to_action.items()
                 if bound == action]
        if not codes:
            try:
                codes = [key_code_for(self.binding_for(action))]
            except ValueError:
                return False
        return any(self._key_state(keys, code) for code in codes)

    def pressed_actions(self, keys=None) -> list:
        """
        All actions currently held, in :data:`config.BINDABLE_ACTIONS` order.

        @param keys: Keyboard snapshot (None polls pygame)
        @returns List of action names, possibly empty
        """
        return [action for action in config.BINDABLE_ACTIONS
                if self.is_action_pressed(action, keys)]

    def get_direction(self, keys=None) -> tuple:
        """
        Un-normalised movement vector required by the input contract.

        @param keys: Keyboard snapshot (None polls pygame)
        @returns ``(dx, dy)`` integer tuple with components in ``-1..1``
        """
        delta_x = 0
        delta_y = 0
        for action in config.MOVEMENT_ACTIONS:
            if self.is_action_pressed(action, keys):
                step_x, step_y = DIRECTION_VECTORS[action]
                delta_x += step_x
                delta_y += step_y
        return (max(-1, min(1, delta_x)), max(-1, min(1, delta_y)))

    def movement_vector(self, keys=None) -> tuple:
        """
        Normalised movement vector so diagonals are not faster than straights.

        @param keys: Keyboard snapshot (None polls pygame)
        @returns ``(dx, dy)`` float tuple
        """
        delta_x, delta_y = self.get_direction(keys)
        if delta_x == 0 and delta_y == 0:
            return (0.0, 0.0)
        magnitude = (delta_x * delta_x + delta_y * delta_y) ** 0.5
        return (delta_x / magnitude, delta_y / magnitude)

    # -- single shot events ------------------------------------------------------
    def handle_keydown(self, event):
        """
        Map a ``KEYDOWN`` event onto the action it is bound to.

        Space and ESC must fire once per press rather than every frame they
        are held, so the game loop routes key events through this method.

        @param event: pygame event to inspect
        @returns Action name, or None when the key is unbound/not a key event
        """
        if event is None or getattr(event, 'type', None) != pygame.KEYDOWN:
            return None
        return self._code_to_action.get(int(event.key))

    def was_pressed(self, action: str, event) -> bool:
        """
        Report whether *event* is the single-shot press of *action*.

        @param action: Action name
        @param event: pygame event to test
        @returns True when this exact event triggers *action*
        """
        return self.handle_keydown(event) == action

    # -- re-binding capture ------------------------------------------------------

    def capture_key(self, event):
        """
        Consume a key press while re-binding and apply it to the live map.

        @param event: pygame event (only ``KEYDOWN`` is consumed)
        @returns ``{'action', 'key', 'conflict'}`` dict when a key was
            captured, or None when nothing was captured
        """
        if not self.listening_action:
            return None
        if getattr(event, 'type', None) != pygame.KEYDOWN:
            return None
        action = self.listening_action
        self.listening_action = None
        name = key_name_for(getattr(event, 'key', 0))
        try:
            conflict = self.rebind(action, name)
        except ValueError as exc:
            _logger.warning("Re-binding %s to %r failed: %s", action, name, exc)
            return {'action': action, 'key': None, 'conflict': str(exc)}
        return {'action': action, 'key': name, 'conflict': conflict}
