"""Render the village art and layout in isolation, to a PNG in ``logs``.

The world generator composes houses, props and villagers onto ground it has already
shaped, so judging any one of them inside a finished map means judging all of them at
once and being unable to tell which one is wrong.  This draws every house shape under
every style roof, every prop and every villager tint on a plain grass field, and then
one whole village laid out by :func:`village.layout_village`, so the art and the
placement can be checked separately.

Run it with::

    python tools/dev/_village_preview.py [--zoom 2]
"""
import argparse
import math
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))), "src"))

import config                      # noqa: E402
import village                     # noqa: E402


def build_sheet(zoom: int = 1):
    """
    Compose the whole village vocabulary into one picture.

    @param zoom: Integer scale applied to the finished sheet
    @returns Path of the PNG written
    """
    import pygame

    pygame.init()
    grass = config.COLORS.get('terrain_grass', (104, 152, 84))
    width, height = 1180, 900
    sheet = pygame.Surface((width, height))
    sheet.fill(grass)

    # --- houses: every shape under every style's roofs -------------------------
    label_y = 14
    row = 0
    for name in village.VILLAGE_STYLE_NAMES:
        recipe = village.style_of(name)
        x = 16
        for index, shape in enumerate(village.HOUSE_SHAPES):
            sprite = village.create_house_sprite(
                shape=shape, roof=recipe["roof"][index % len(recipe["roof"])],
                wall=recipe["wall"][index % len(recipe["wall"])],
                seed=17 + row * 31 + index, lit=index % 3 == 0)
            sheet.blit(sprite, (x, label_y + 150 - sprite.get_height()))
            x += sprite.get_width() + 14
        label_y += 170
        row += 1

    # --- props -----------------------------------------------------------------
    x = 16
    y = label_y + 10
    for kind in village.PROP_SIZES:
        sprite = village.create_prop_sprite(kind, seed=5)
        sheet.blit(sprite, (x, y + 44 - sprite.get_height()))
        x += sprite.get_width() + 18
    x += 30
    for tint in range(len(village.VILLAGER_TINTS) * 2):
        sprite = village.create_villager_sprite(tint=tint, seed=tint * 7 + 1,
                                                hat=tint % 2 == 0)
        sheet.blit(sprite, (x, y + 46 - sprite.get_height()))
        x += sprite.get_width() + 8

    # --- a whole village, laid out the way the generator will lay one out ------
    rng = random.Random(4242)
    centre = (width // 2, height - 150)
    radius = 205
    items = village.layout_village(rng, centre, radius, style="mill", houses=9)
    # The green itself, so an empty middle reads as deliberate rather than as
    # buildings that failed to place.
    pygame.draw.ellipse(sheet, config.COLORS.get('plaza_dirt', (168, 142, 106)),
                        (centre[0] - int(radius * village.GREEN_FRACTION),
                         centre[1] - int(radius * village.GREEN_FRACTION * 0.72),
                         int(radius * village.GREEN_FRACTION * 2),
                         int(radius * village.GREEN_FRACTION * 1.44)))
    for item in items:
        rect = item["rect"]
        if item["kind"] == "house":
            sprite = village.create_house_sprite(
                size=(rect.width, rect.height), shape=item["shape"],
                roof=item["roof"], wall=item["wall"], seed=item["seed"],
                lit=item["lit"])
        else:
            sprite = village.create_prop_sprite(item["prop"], seed=item["seed"])
        sheet.blit(sprite, (rect.left, rect.bottom - sprite.get_height()))
    for index in range(5):
        angle = rng.uniform(0.0, math.tau)
        distance = radius * rng.uniform(0.1, 0.34)
        sprite = village.create_villager_sprite(tint=index, seed=index * 13 + 3,
                                                hat=index % 2 == 0)
        sheet.blit(sprite,
                   (int(centre[0] + math.cos(angle) * distance)
                    - sprite.get_width() // 2,
                    int(centre[1] + math.sin(angle) * distance * 0.72)
                    - sprite.get_height() + 6))

    if zoom > 1:
        sheet = pygame.transform.scale_by(sheet, max(1, int(zoom)))
    path = os.path.join(os.path.dirname(os.path.dirname(
        os.path.dirname(os.path.abspath(__file__)))), "logs",
        "_village_sheet.png")
    pygame.image.save(sheet, path)
    pygame.quit()
    return path


def main(argv=None) -> int:
    """
    Write the village sheet and report where it went.

    @param argv: Argument list, defaulting to the process arguments
    @returns Process exit code
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--zoom", type=int, default=1,
                        help="integer scale of the finished sheet")
    args = parser.parse_args(argv)
    path = build_sheet(max(1, args.zoom))
    print("written  :", path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
