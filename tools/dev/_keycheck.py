"""Reproduce the reported bug: the bound letter keys do not move the hero.

Run with ``python tools/dev/_keycheck.py``; it exits non-zero while the bug
lives.

The smoke tests hand the input manager a ``{action: bool}`` dictionary, which
short-circuits straight to the action names and never converts a key *name*
into a pygame keycode.  The real game hands it ``pygame.key.get_pressed()``,
and that is the only path where ``key_code_for`` decides which physical key an
action listens to.  This script walks that second path with a fake key state
sequence laid out the way SDL's really is.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "src"))

import pygame  # noqa: E402
import config  # noqa: E402
import input_manager  # noqa: E402

#: What each movement action should hand back, fully normalised.
VECTORS = {'up': (0.0, -1.0), 'down': (0.0, 1.0),
           'left': (-1.0, 0.0), 'right': (1.0, 0.0)}


def scancode_of(code: int) -> int:
    """
    Scancode pygame uses to store *code*, the way ``get_pressed`` does.

    pygame keeps the keyboard state indexed by scancode but lets callers read
    it with a keycode, translating special keys such as ``K_UP`` (which is
    ``0x40000052``, far outside the array) on the fly.  A plain list cannot do
    that, so the fake below borrows pygame's own mapping.

    @param code: pygame keycode, e.g. ``pygame.K_w`` or ``pygame.K_UP``
    @returns Scancode number used as the storage index
    """
    try:
        scan = int(pygame.key.key_to_scancode(int(code)))
    except (Exception, OverflowError):
        return int(code)
    return scan if scan else int(code)


class KeyState(object):
    """
    Stand-in for ``pygame.key.get_pressed()`` that reads back by keycode.

    @ivar held: Set of scancodes currently marked down
    """

    def __init__(self, *codes):
        """
        Mark *codes* as pressed.

        @param codes: Keycodes to report as held down
        """
        self.held = set(scancode_of(code) for code in codes)

    def __getitem__(self, code: int) -> int:
        """
        Read one key the way pygame's sequence does.

        @param code: Keycode the caller asked about
        @returns 1 when held, 0 otherwise
        """
        return 1 if scancode_of(int(code)) in self.held else 0


def check(action, vector, failures, label):
    """
    Compare a measured movement vector with what the action should produce.

    @param action: Movement action name that was supposed to fire
    @param vector: ``(dx, dy)`` the input manager reported
    @param failures: List collecting human-readable failures
    @param label: Description of the key press used, for the report
    @returns True when the hero would have moved as expected
    """
    wanted = VECTORS[action]
    ok = (abs(vector[0] - wanted[0]) < 1e-6 and abs(vector[1] - wanted[1]) < 1e-6)
    print("  %-22s -> (%.1f, %.1f) expected (%.1f, %.1f)  %s"
          % (label, vector[0], vector[1], wanted[0], wanted[1],
             "ok" if ok else "NO MOVEMENT"))
    if not ok:
        failures.append("%s produced (%.2f, %.2f) instead of (%.2f, %.2f)"
                        % (label, vector[0], vector[1], wanted[0], wanted[1]))
    return ok


def main():
    """
    Compare every binding's resolved keycode with SDL's own answer.

    @returns Process exit code (0 when every bound key actually moves the hero)
    """
    pygame.init()
    manager = input_manager.InputManager(dict(config.DEFAULT_KEY_BINDINGS))
    failures = []

    print("resolved keycodes (the code the game listens for)")
    for action in config.BINDABLE_ACTIONS:
        name = config.DEFAULT_KEY_BINDINGS[action]
        resolved = input_manager.key_code_for(name)
        wanted = pygame.key.key_code(name)
        print("  %-6s = %-7s -> %4d   sdl says %4d   %s"
              % (action, name, resolved, wanted,
                 "ok" if resolved == wanted else "MISMATCH"))
        if resolved != wanted:
            failures.append("%s is bound to %r but listens on keycode %d, "
                            "not %d" % (action, name, resolved, wanted))

    print("holding the bound key")
    for action in config.MOVEMENT_ACTIONS:
        name = config.DEFAULT_KEY_BINDINGS[action]
        vector = manager.movement_vector(KeyState(pygame.key.key_code(name)))
        check(action, vector, failures, "hold %r" % name)

    print("holding the arrow fallback")
    for action in config.MOVEMENT_ACTIONS:
        arrow = config.FALLBACK_MOVEMENT_KEYS[action][0]
        vector = manager.movement_vector(KeyState(pygame.key.key_code(arrow)))
        check(action, vector, failures, "hold %r" % arrow)

    print("re-binding up to j, then holding j")
    manager.rebind("up", "j")
    vector = manager.movement_vector(KeyState(pygame.key.key_code("j")))
    check("up", vector, failures, "hold 'j' (re-bound)")

    print()
    if failures:
        print("RESULT: %d failure(s)" % len(failures))
        for line in failures:
            print("  - %s" % line)
        return 1
    print("RESULT: every bound key moves the hero")
    return 0


if __name__ == "__main__":
    sys.exit(main())
