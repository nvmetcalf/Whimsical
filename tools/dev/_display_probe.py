"""Report what display and audio hardware this machine actually offers.

Run with ``python tools/dev/_display_probe.py``.  Nothing here is stubbed: the
dummy drivers are deliberately *not* set, so SDL will try to open a real window
and a real audio device exactly like ``python -m src.main`` does.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pygame  # noqa: E402


def main():
    """
    Open a real window and mixer and describe what came back.

    @returns Process exit code (0 when both a window and audio worked)
    """
    print("SDL_VIDEODRIVER env :", os.environ.get("SDL_VIDEODRIVER", "(unset)"))
    print("SDL_AUDIODRIVER env :", os.environ.get("SDL_AUDIODRIVER", "(unset)"))
    pygame.display.init()
    print("display driver      :", pygame.display.get_driver())
    print("desktop sizes       :", pygame.display.get_desktop_sizes())
    window = pygame.display.set_mode((960, 600))
    window.fill((30, 90, 40))
    pygame.display.flip()
    print("window              :", window.get_size(), "flipped ok")
    ok_window = True
    try:
        pygame.mixer.init()
        print("mixer               :", pygame.mixer.get_init())
        print("mixer channels      :", pygame.mixer.get_num_channels())
        print("mixer device        :", pygame.mixer.get_device() if hasattr(pygame.mixer, "get_device") else "(n/a)")
    except pygame.error as exc:
        print("mixer               : UNAVAILABLE (%s)" % exc)
        ok_window = False
    pygame.display.quit()
    pygame.mixer.quit()
    print("RESULT              :", "real window + audio available" if ok_window
          else "window ok, audio missing")
    return 0 if ok_window else 1


if __name__ == "__main__":
    sys.exit(main())
