"""Check that an overlay card never loses its buttons off the bottom of the screen.

Run with ``python tools/dev/_rosterfit_check.py``.

The victory card lists every species found on the island, one to a line, each with
its own portrait beside it - and the worst case is a line for every species the
island can spawn.  The window is resizable, so a player can drag it shorter than the
card wants to be, and a card that cannot have its height clamps to the window while
its contents carry on regardless.  What used to fall off the bottom was the row of
buttons, and on the victory card the middle one of those is the only way on to the
next island: a victory nobody can dismiss is a game that has ended without ending.

Two things have to hold at every window size, on a card with no roster and on one
carrying every species there is:

* the card itself sits inside the window;
* every button sits inside the card, and no painted line of body text runs into a
  button or past the card's lower edge.

The card is allowed to give content up in order to stay honest - the roster shortens
to a tally, and lines that will not fit above the buttons go unpainted - so this
reports what was given up rather than insisting that nothing ever is.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "src"))
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame  # noqa: E402
import sprites  # noqa: E402
import settings as settings_module  # noqa: E402
import app_core  # noqa: E402

#: Window sizes to try, from a window dragged down small to a full screen.  The
#: smallest is well under the 800x600 the options menu offers, because the window
#: can be dragged to any size at all.
SIZES = ((640, 360), (900, 420), (1024, 640), (1280, 720), (1920, 1080))

#: Every species the world can spawn a creature of, in the order they are defined.
SPECIES = tuple(sprites.CREATURE_PALETTES)

#: How many species to show the card, from an island where nothing was found to
#: one where every kind there is was found twice over.
def rosters(count):
    """
    A found-list of *count* distinct species, each met twice.

    @param count: Number of distinct species the card is asked to list
    @returns Species names, repeats included, in the order they were found
    """
    names = []
    for index in range(count):
        names.append(SPECIES[index % len(SPECIES)])
        names.append(SPECIES[index % len(SPECIES)])
    return names


class FakeManager(object):
    """Just enough of the creature manager for the victory card to read."""

    def __init__(self, names):
        self._names = list(names)

    def get_found_creatures(self):
        return len(self._names)

    def get_spawned_creatures(self):
        return len(self._names)

    def get_score(self):
        return 1234

    def found_names(self):
        return list(self._names)


def boot():
    """
    Build an application with no sound and no real window to draw into.

    @returns A ready :class:`app_core.GameApp`
    """
    store = settings_module.load_settings()
    store.set("fullscreen", False)
    store.set("muted", True)
    store.set("seed", None)
    store.stage()
    return app_core.GameApp(settings_obj=store, seed=7,
                            screen_size=(1280, 720), fullscreen=False,
                            audio=False)


def probe(app, names):
    """
    Draw the real victory card at the window's current size and inspect it.

    The card is drawn through the code the game itself uses; only the layout step
    is watched, so that the rect it settled on can be measured afterwards.

    @param app: The application to draw with
    @param names: Species names to show on the card
    @returns ``(problems, painted, offered)`` - what fell outside the card, how
             many lines were painted, and how many the card was handed
    """
    app.manager = FakeManager(names)
    seen = {}
    real_layout = app._layout_overlay

    def watch(buttons, lines, title_size=34, button_height=44):
        rect = real_layout(buttons, lines, title_size, button_height)
        seen["rect"], seen["lines"] = rect, lines
        seen["title_size"] = title_size
        return rect

    app._layout_overlay = watch
    app._draw_victory_overlay(pygame.Surface(app.screen_size, pygame.SRCALPHA))
    rect, lines = seen["rect"], seen["lines"]
    title_size = seen["title_size"]
    width, height = app.screen_size
    problems = []
    if not (rect.left >= 0 and rect.top >= 0
            and rect.right <= width and rect.bottom <= height):
        problems.append("card %s lies outside a %dx%d window"
                        % (rect, width, height))
    for button in app.win_buttons:
        if not rect.contains(button.rect):
            problems.append("button %r %s lies outside the card %s"
                            % (button.label, button.rect, rect))
    ceiling = min((button.rect.top for button in app.win_buttons),
                  default=rect.bottom)
    top, painted = rect.top + title_size + 34, 0
    for surface in lines:
        if top + surface.get_height() > ceiling:
            break
        if top < rect.top or top + surface.get_height() > rect.bottom:
            problems.append("body line %d-%d lies outside the card %s"
                            % (top, top + surface.get_height(), rect))
        painted += 1
        top += surface.get_height() + app.OVERLAY_LINE_GAP
    if app.win_buttons:
        last = max(button.rect.bottom for button in app.win_buttons)
        if last > rect.bottom:
            problems.append("buttons end at %d, past the card's bottom edge %d"
                            % (last, rect.bottom))
    return problems, painted, len(lines)


def main():
    """
    Try the victory card at every window size and every roster length.

    @returns Process exit code: ``0`` when every card kept its buttons
    """
    problems = []
    app = boot()
    print("victory card fit - %d species exist" % len(SPECIES))
    for width, height in SIZES:
        if tuple(app.resize((width, height))) != (width, height):
            print("  skipping %dx%d - the window would not open" % (width, height))
            continue
        for count in (0, 1, 3, 6, 12, len(SPECIES)):
            bad, painted, offered = probe(app, rosters(count))
            for problem in bad:
                problems.append("%dx%d with %d species: %s"
                                % (width, height, count, problem))
            print("  %4dx%-4d %2d species -> %d of %d line(s)%s"
                  % (width, height, count, painted, offered,
                     "" if painted == offered else "   (given up to fit)"))
    print()
    if problems:
        print("PROBLEMS (%d):" % len(problems))
        for problem in problems:
            print("  -", problem)
        return 1
    print("ROSTER FIT OK - the victory card kept every button inside itself at "
          "every size")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
