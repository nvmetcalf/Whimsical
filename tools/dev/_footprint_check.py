"""Check that only the hero's feet collide, and that islands pick their own song.

Run with ``python tools/dev/_footprint_check.py``.

Two things the game now promises, and neither is proved by anything else:

* **Only the feet collide.**  The hero's upper half is drawn, and it is still
  where the hero is for the camera and for every radius measured from them, but
  it is not solid - which is what lets the hero stand behind a tree instead of
  being turned away by the square of air the trunk was painted inside.  The risk
  in that is the opposite of the usual one: shrink a collision box too far and
  the hero walks through walls, so this checks both halves of the bargain, that
  the top half passes and that the feet still do not.
* **An island draws its own exploration loop.**  There are four, drawn from the
  island's own seed, so the same shore plays the same tune every time it is
  grown and one archipelago does not play one loop on every shore.  The four also
  have to be four different pieces of music - worth saying out loud, because they
  are all rendered by one function from one kind of arrangement dict, and an
  arrangement copied twice would be silent, invisible breakage.
"""
import array
import math
import os
import sys
import wave

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "src"))
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame  # noqa: E402
import app_core  # noqa: E402  (the draw itself lives on the app, not on the audio)
import audio_generator  # noqa: E402
import config  # noqa: E402
import player as player_module  # noqa: E402

#: How many seconds of each rendered loop to compare when proving they are
#: different pieces of music.  Long enough that two arrangements which share a
#: first bar and diverge after it cannot pass for different songs.
COMPARE_SECONDS = 6.0
#: How alike two loops may measure before they are called the same tune.  Two
#: arrangements in different keys at different tempos correlate far below this;
#: the same arrangement rendered twice correlates at 1.0.
SAME_SONG_CORRELATION = 0.6
#: The arrangement choices that, taken together, are what make one exploration
#: loop a different piece of music from another.
SONG_FIELDS = ('tempo_bpm', 'key_midi', 'scale', 'progression', 'accompaniment',
               'bass_pattern', 'drums', 'seed')


class OneWall(object):
    """A forest in which one rectangle is solid, and wet in the same place."""

    def __init__(self, wall):
        """
        Build a world with exactly one thing in it.

        @param wall: Rect-like box that is both solid and flooded
        """
        self.wall = pygame.Rect(wall)
        self.water = pygame.Rect(wall)

    def is_blocked(self, box):
        """@param box: Box to test @returns True when it overlaps the wall"""
        return bool(self.wall.colliderect(box))

    def in_water(self, box):
        """@param box: Box to test @returns True when it overlaps the water"""
        return bool(self.water.colliderect(box))


def hero(size=None):
    """
    A hero in an empty field, away from anything that could matter.

    @param size: ``(w, h)`` override, defaulting to the configured hero
    @returns A :class:`player.Player` standing at ``(500, 500)`` in a wide world
    """
    return player_module.Player(position=(500, 500), size=size,
                                world_size=(1000, 1000))


def check_footprint(problems):
    """
    Prove the top half of the hero passes through things and the feet do not.

    @param problems: List of problems collected so far
    @returns Number of checks made
    """
    size = tuple(config.PLAYER_SIZE)
    checks = 0

    # The box itself: the feet are the bottom FOOTPRINT of the sprite, and they
    # stay on the same patch of ground the sprite is standing on.
    walker = hero(size)
    feet = walker.collision_rect
    expected = int(round(size[1] * player_module.FOOTPRINT))
    checks += 1
    if feet.height != expected:
        problems.append("the feet box is %d px tall, expected %d of %d"
                        % (feet.height, expected, size[1]))
    checks += 1
    if feet.bottom != walker.rect.bottom:
        problems.append("the feet box ends at %d but the hero's feet are at %d"
                        % (feet.bottom, walker.rect.bottom))
    checks += 1
    if feet.width != walker.rect.width:
        problems.append("the feet box is %d px wide but the hero is %d px"
                        % (feet.width, walker.rect.width))
    checks += 1
    if not walker.rect.contains(feet):
        problems.append("the feet box %r is not even inside the hero's own box "
                        "%r - it has been shifted rather than shortened"
                        % (feet, walker.rect))

    # A trunk whose canopy hangs down over the hero: the solid part ends above
    # the feet, so the sprite is inside it and the feet are not.
    trunk = OneWall((100, 50, 40, 40))         # occupies y 50..90
    walker.rect.topleft = (100, 70)            # y 70..110, feet 90..110
    checks += 1
    if not walker.rect.colliderect(trunk.wall):
        problems.append("the test is not testing anything: the whole box misses "
                        "the trunk, so passing it would prove nothing")
    checks += 1
    if walker.blocked(walker.rect, trunk):
        problems.append("the hero was stopped by a trunk only the top half of "
                        "them is inside (%r against %r)"
                        % (walker.rect, trunk.wall))

    # ...and the same trunk, once the feet have actually gone into it.
    walker.rect.topleft = (100, 55)            # y 55..95, feet 75..95
    checks += 1
    if not walker.blocked(walker.rect, trunk):
        problems.append("the hero walked straight through a trunk their feet "
                        "were inside")

    # Water follows the feet too: leaning over a bank is not yet wading.
    pool = OneWall((100, 50, 40, 40))
    walker.rect.topleft = (100, 70)
    checks += 1
    if walker._refresh_water(pool):
        problems.append("the hero was told they had waded in while their feet "
                        "were still dry")
    walker.rect.topleft = (100, 55)
    checks += 1
    if not walker._refresh_water(pool):
        problems.append("the hero stood in water up to their knees and was "
                        "never told so")

    # The edge of the world: the feet have to stay on the island, nothing else.
    edge = hero(size)
    edge.rect.topleft = (400, -15)             # head 15 px off the map, feet at 5
    checks += 1
    if edge.blocked(edge.rect):
        problems.append("the hero could not stand with their head past the top "
                        "edge of the world while their feet were on it")
    edge.rect.topleft = (400, -25)             # feet at -5..15: off the island
    checks += 1
    if not edge.blocked(edge.rect):
        problems.append("the hero's feet left the world through the top edge "
                        "and nothing stopped them")
    return checks


def check_songs(problems):
    """
    Prove there are several loops, that an island keeps the one it drew, and
    that the loops really are different music.

    @param problems: List of problems collected so far
    @returns Number of checks made
    """
    songs = tuple(audio_generator.GAMEPLAY_SONGS)
    checks = 0
    checks += 1
    if len(songs) < 4:
        problems.append("there are only %d exploration loop(s) (%s)"
                        % (len(songs), ", ".join(songs)))
    checks += 1
    if 'main_theme' in songs:
        problems.append("the menu theme is in the list of exploration loops")
    checks += 1
    if any(name not in audio_generator.MUSIC_TRACKS for name in songs):
        problems.append("an exploration loop is missing from MUSIC_TRACKS: %s"
                        % (", ".join(songs),))

    # The same island has to be dealt the same loop every time it is grown.
    dealt = app_core.GameApp.pick_island_song(20260607, 3)
    checks += 1
    if dealt != app_core.GameApp.pick_island_song(20260607, 3):
        problems.append("the same seed and island drew two different loops")
    checks += 1
    if dealt not in songs:
        problems.append("an island was dealt %r, which is not one of the loops"
                        % (dealt,))

    # ...and across a spread of islands every loop has to actually turn up, or
    # three of the four are decoration that nobody ever hears.
    seen = set()
    for island in range(1, 25):
        for offset in (0, 101, 202):
            seen.add(app_core.GameApp.pick_island_song(20260607 + offset,
                                                       island))
    missing = [name for name in songs if name not in seen]
    checks += 1
    if missing:
        problems.append("%d exploration loop(s) never came up across 72 "
                        "islands: %s" % (len(missing), ", ".join(missing)))

    # Different arrangements, not one arrangement written out several times.
    signatures = {}
    for name in songs:
        spec = audio_generator.MUSIC_TRACKS[name][0]
        signatures[name] = tuple(repr(spec.get(field)) for field in SONG_FIELDS)
    checks += 1
    if len(set(signatures.values())) != len(songs):
        twice = sorted(set(name for name in songs
                           if list(signatures.values()).count(
                               signatures[name]) > 1))
        problems.append("two exploration loops are the same arrangement: %s"
                        % ", ".join(twice))

    # And the audio on disk really is different, which is the only proof that
    # counts, since the arrangement is not the thing anybody hears.
    windows = {}
    for name in songs:
        relative = audio_generator.MUSIC_TRACKS[name][1]
        path = config.asset_path(relative)
        checks += 1
        if not os.path.isfile(path):
            problems.append("exploration loop %s was never rendered (%s)"
                            % (name, relative))
            continue
        windows[name] = read_window(path, COMPARE_SECONDS)
    names = sorted(windows)
    for index, left in enumerate(names):
        for right in names[index + 1:]:
            checks += 1
            if len(windows[left]) != len(windows[right]):
                problems.append("%s and %s are different lengths of audio"
                                % (left, right))
                continue
            alike = correlation(windows[left], windows[right])
            print("  %-18s vs %-18s correlation %+.3f" % (left, right, alike))
            if alike > SAME_SONG_CORRELATION:
                problems.append("%s and %s correlate at %+.2f - that is the "
                                "same tune twice" % (left, right, alike))
    return checks


def read_window(path, seconds):
    """
    Read the first *seconds* of a mono 16 bit WAV as samples in ``-1..1``.

    @param path: Path of the WAV file to read
    @param seconds: How much of it to take
    @returns List of normalised samples, empty when the file holds nothing
    """
    with wave.open(path, "rb") as handle:
        count = int(handle.getframerate() * seconds)
        raw = handle.readframes(count)
    samples = array.array('h')
    samples.frombytes(raw[:len(raw) - len(raw) % samples.itemsize])
    if not samples:
        return []
    peak = max(1, max(abs(value) for value in samples))
    return [value / float(peak) for value in samples]


def correlation(left, right):
    """
    How alike two equal windows of audio are, ignoring how loud each one is.

    Both are taken to zero mean first, so two loops of different volume still
    compare fairly, and the answer is divided back out, so it lands between -1
    and 1 instead of depending on how loud the track happens to be.  Two renders
    of one arrangement come out at 1.0; two arrangements in different keys at
    different tempos come out near zero, because the samples line up by accident
    rather than by design.

    @param left: Samples of the first window
    @param right: Samples of the second window
    @returns Correlation in ``-1..1``; 1.0 means the same recording twice
    """
    count = len(left)
    if not count or count != len(right):
        return 1.0
    mean_left = sum(left) / count
    mean_right = sum(right) / count
    both = sum((left[i] - mean_left) * (right[i] - mean_right)
               for i in range(count))
    left_power = sum((value - mean_left) ** 2 for value in left)
    right_power = sum((value - mean_right) ** 2 for value in right)
    divisor = math.sqrt(left_power * right_power)
    if divisor <= 0.0:
        return 1.0
    return both / divisor


def main():
    """
    Run both checks and report what was found.

    @returns Process exit code: ``0`` when everything held
    """
    problems = []
    print("hero footprint")
    footprint_checks = check_footprint(problems)
    print("  the feet are the bottom %d%% of the hero: %d px of %d"
          % (int(round(player_module.FOOTPRINT * 100)),
             int(round(config.PLAYER_SIZE[1] * player_module.FOOTPRINT)),
             config.PLAYER_SIZE[1]))
    print("exploration loops - %d to choose between"
          % len(audio_generator.GAMEPLAY_SONGS))
    for name in audio_generator.GAMEPLAY_SONGS:
        spec = audio_generator.MUSIC_TRACKS[name][0]
        print("  %-18s %3d bpm  %-17s %s"
              % (name, int(spec['tempo_bpm']), spec['scale'],
                 spec['accompaniment']))
    song_checks = check_songs(problems)
    print()
    if problems:
        print("PROBLEMS (%d):" % len(problems))
        for problem in problems:
            print("  -", problem)
        return 1
    print("FOOTPRINT OK - %d checks: the hero's feet collide and their head does "
          "not, and each of %d islands' worth of draws got one of %d loops"
          % (footprint_checks + song_checks, 72,
             len(audio_generator.GAMEPLAY_SONGS)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
