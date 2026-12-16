"""Render every creature species in isolation, to a PNG in ``logs``.

A creature is 48 pixels tall and is meant to be recognised at a glance by the
shape of it, not by a label.  Judging that inside a forest means judging it
against trunks, roofs and water at the same time, so this draws each species on
a plain grass field in all four animation frames, next to the hero for scale, and
once more at the size it is actually drawn in the game.

Run it with::

    python tools/dev/_creature_preview.py [--zoom 3]
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))), "src"))

import config                      # noqa: E402
import sprites                     # noqa: E402


def build_sheet(zoom: int = 3):
    """
    Compose every species and every frame into one picture.

    @param zoom: Integer scale applied to the finished sheet
    @returns Path of the PNG written
    """
    import pygame

    pygame.init()
    species = list(sprites.CREATURE_PALETTES.keys())
    cell_w, cell_h = 76, 76
    columns = 4
    rows = len(species)
    width = 40 + columns * cell_w
    height = 46 + rows * (cell_h + 10) + 130
    sheet = pygame.Surface((width, height))
    sheet.fill(config.COLORS.get('terrain_grass', (104, 152, 84)))
    title = sprites.render_text("Every species, four frames, beside the hero",
                                20, config.COLORS['snow_white'],
                                config.COLORS['shadow'], 1)
    sheet.blit(title, (16, 12))

    top = 46
    for row, name in enumerate(species):
        y = top + row * (cell_h + 10)
        label = sprites.render_text(name, 17, config.COLORS['snow_white'],
                                    config.COLORS['shadow'], 1)
        sheet.blit(label, (16, y + cell_h // 2 - label.get_height() // 2))
        for frame in range(columns):
            sprite = sprites.create_creature_sprite(name, frame)
            sheet.blit(sprite, (52 + frame * cell_w, y + cell_h - sprite.get_height()))
        hero = sprites.create_player_sprite("down", frame % 2)
        sheet.blit(hero, (52 + columns * cell_w + 10,
                          y + cell_h - hero.get_height()))

    # The roster at the size it is really drawn, so the sheet cannot flatter it.
    strip_y = height - 118
    pygame.draw.rect(sheet, config.COLORS['shadow'],
                     (12, strip_y - 8, width - 24, 118), border_radius=8)
    caption = sprites.render_text("actual size, as hidden in the leaves", 16,
                                  config.COLORS['ui_text_dim'],
                                  config.COLORS['shadow'], 1)
    sheet.blit(caption, (24, strip_y))
    x = 24
    for name in species:
        sprite = sprites.create_creature_sprite(name, 0)
        sheet.blit(sprite, (x, strip_y + 24))
        x += sprite.get_width() + 6
    hero = sprites.create_player_sprite("down", 0)
    sheet.blit(hero, (x + 14, strip_y + 24 - hero.get_height() + sprite.get_height()))

    if zoom > 1:
        sheet = pygame.transform.scale_by(sheet, max(1, int(zoom)))
    path = os.path.join(os.path.dirname(os.path.dirname(
        os.path.dirname(os.path.abspath(__file__)))), "logs",
        "_creature_sheet.png")
    pygame.image.save(sheet, path)
    pygame.quit()
    return path


def main(argv=None) -> int:
    """
    Write the creature sheet and report where it went.

    @param argv: Argument list, defaulting to the process arguments
    @returns Process exit code
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--zoom", type=int, default=3,
                        help="integer scale of the finished sheet")
    args = parser.parse_args(argv)
    path = build_sheet(max(1, args.zoom))
    print("written  :", path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
