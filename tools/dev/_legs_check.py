"""Check the hero has legs, and that they walk.

The hero used to be a cloak that reached the floor: two boot nubs were painted
underneath it and covered again before a pixel of them showed, and the whole
"walk cycle" was a one pixel jitter between two poses.  This asserts the
opposite - that legs hang below the hem, that the two contact frames of the
stride put the feet visibly apart, and that all four frames of the cycle are
different pictures.
"""
import os
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__),
                                                os.pardir, os.pardir, "src")))

import pygame

import config
import sprites


def row_runs(surface, y0, y1):
    """Count separate horizontal runs of solid pixels on each row."""
    out = []
    for y in range(y0, y1):
        runs, inside, solid = 0, False, 0
        for x in range(surface.get_width()):
            if surface.get_at((x, y)).a > 40:
                solid += 1
                if not inside:
                    runs += 1
                    inside = True
            else:
                inside = False
        out.append((runs, solid))
    return out


def fingerprint(surface):
    return bytes(surface.get_view("2").raw)


def foot_span(surface, y0, y1):
    """
    Measure how far apart the feet are, in pixels.

    Counting separate runs of solid pixels is the obvious test and the wrong
    one: mid-stride a profile hero's legs cross over each other, which is what
    walking looks like, and merges the two legs into one run even though they
    are painted in two tones.  How wide a footprint the legs cover says the same
    thing without that false negative - a reaching stride is wider than a
    passing one, and that difference is the whole animation.

    @param surface: One hero frame
    @param y0: First row of the band below the cloak hem
    @param y1: Last row of that band, exclusive
    @returns Width in pixels of the solid pixels found in the band
    """
    left, right = None, None
    for y in range(y0, y1):
        for x in range(surface.get_width()):
            if surface.get_at((x, y)).a > 40:
                left = x if left is None else min(left, x)
                right = x if right is None else max(right, x)
    return 0 if left is None else right - left + 1


def main():
    pygame.init()
    width, height = config.PLAYER_SIZE
    hem = height - 15                     # must match the cloak hem painted
    frames = sprites.create_player_frames(config.PLAYER_SIZE)
    total = sprites.HERO_STEP_FRAMES
    problems = []
    print("hero %dx%d, cloak hem at y%d, %d step frames"
          % (width, height, hem, total))

    for facing in ("up", "down", "left", "right"):
        poses = [frames[(facing, index)] for index in range(total)]
        distinct = len({fingerprint(pose) for pose in poses})
        # Frames 1 and 3 are the contact phases: a foot is reaching and a foot
        # is being left behind, so the feet must be apart on those two.  Frame 2
        # is the passing phase, where the feet are deliberately together.
        spans = [foot_span(pose, hem + 1, height - 5) for pose in poses]
        below = [index for index, pose in enumerate(poses)
                 if any(solid for _, solid in row_runs(pose, hem + 1, height - 5))]
        print("  %-5s distinct=%d/%d  leg span per frame=%s  "
              "legs below hem on frames=%s"
              % (facing, distinct, total, spans, below))
        if distinct < total:
            problems.append("%s: only %d of %d poses differ"
                            % (facing, distinct, total))
        # Frames 1 and 3 are the contacts, where a foot is reaching and a foot
        # is being left behind, so they must stand wider than frame 2, where the
        # feet are deliberately brought under the body.
        for index in (1, 3):
            if spans[index] <= spans[2] + 1:
                problems.append("%s: frame %d reaches no wider than the "
                                "passing pose" % (facing, index))
        if spans[1] != spans[3]:
            problems.append("%s: the two steps of the stride are not mirror "
                            "images (%d vs %d)" % (facing, spans[1], spans[3]))
        if len(below) < total:
            problems.append("%s: a frame has nothing below the cloak hem"
                            % facing)
        for index, pose in enumerate(poses):
            box = pygame.mask.from_surface(pose).get_bounding_rects()
            if box and box[0].bottom > height:
                problems.append("%s f%d: foot leaves the sprite" % (facing, index))

    # Frame 0 is what the hero is drawn as while standing still, so it must be a
    # planted stance and not one of the strides.
    if fingerprint(frames[("down", 0)]) == fingerprint(frames[("down", 2)]):
        problems.append("standing pose and passing pose are the same picture")
    print()
    print("PROBLEMS:", problems if problems else "none")
    print("RESULT:", "PASS" if not problems else "FAIL")
    pygame.quit()
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
