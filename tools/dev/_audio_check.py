"""Play real sound through the real output device and report what happened.

Run with ``python tools/dev/_audio_check.py``.  The dummy driver is
deliberately *not* set: the smoke suite runs muted (``smoke_app`` sets
``muted=True`` so CI stays quiet), so this is the check that the generated WAV
files actually reach a speaker.  It plays one click and about a second and a
half of the main theme at 20% volume.
"""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "src"))

import pygame  # noqa: E402
import audio_generator  # noqa: E402


def wait_busy(seconds: float) -> bool:
    """
    Watch the mixer for *seconds* and report whether anything was playing.

    @param seconds: How long to poll the device
    @returns True when the mixer reported busy at least once
    """
    deadline = time.time() + seconds
    busy = False
    while time.time() < deadline:
        busy = busy or bool(pygame.mixer.get_busy())
        time.sleep(0.05)
    return busy


def main():
    """
    Open the real mixer, play one effect and some music, and report both.

    @returns Process exit code (0 when the device accepted the audio)
    """
    print("SDL_AUDIODRIVER    :", os.environ.get("SDL_AUDIODRIVER", "(unset)"))
    sound = audio_generator.SoundManager(
        {"music_volume": 0.2, "sfx_volume": 0.2, "muted": False}, preload=True)
    print("mixer available    :", sound.available)
    print("mixer init         :", pygame.mixer.get_init())
    if not sound.available:
        print("RESULT             : no output device (the game is meant to go silent)")
        return 1
    clicked = sound.play_sfx("click")
    print("play_sfx('click')  :", clicked)
    print("busy right after   :", bool(pygame.mixer.get_busy()))
    music = sound.play_music("main_theme", fade_ms=120, restart=True)
    print("play_music(theme)  :", music)
    heard = wait_busy(1.5)
    print("busy during music  :", heard)
    print("status             :", str(sound.status())[:220])
    sound.stop_music(fade_ms=120)
    time.sleep(0.4)
    print("busy after stop    :", bool(pygame.mixer.get_busy()))
    ok = bool(clicked) and bool(music) and heard
    print("RESULT             :", "audio reached the device" if ok
          else "NO AUDIO OUTPUT")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
