"""
WHIMSICAL FOREST - Application Core

The real entry point behind ``main.py``: it owns the window, the audio mixer,
the settings, the state machine and one round of hide-and-seek through the
generated forest.

Structure of a single frame (:meth:`GameApp.run`):

1. :meth:`GameApp.handle_events` - quit, menu clicks, pause key, the check key,
2. :meth:`GameApp.update_state`  - hero, creatures, camera, hint and win checks,
3. :meth:`GameApp.render_frame`  - terrain, creatures, hero, HUD, overlays.

Time is handed to the subsystems as *frames* (``1.0`` == one 60 Hz tick) because
that is the unit :class:`player.Player` and :class:`creature.CreatureManager`
work in; :meth:`GameApp.tick_delta` converts the millisecond clock into it and
clamps the result so an alt-tab pause cannot teleport anybody through a tree.

Audio is procedural: the two soundtracks and every effect are rendered by
:mod:`audio_generator` into ``assets/audio`` on first use, and the game keeps
running happily when the machine has no output device at all.
"""
import argparse
import math
import os
import random
import sys

import pygame

import audio_generator
import config
import creature
import forest
import game_state
import input_manager
import lasso
import logging_config
import menu
import player as player_module
import settings as settings_module
import sprites
import terrain
import weather

#: Logging levels the ``--log-level`` switch accepts.
LOG_LEVEL_CHOICES = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")


class GameApp(object):
    """
    The whole application: window, audio, settings, state machine and round.

    @ivar state: :class:`game_state.GameState` deciding which screen owns input
    @ivar forest: The generated world of the current round (None on the menu)
    @ivar player: The hero of the current round
    @ivar manager: :class:`creature.CreatureManager` hiding the creatures
    @ivar camera: :class:`forest.Camera` framing the world inside the window
    """

    #: Longest single frame translated into movement, in 60 Hz frames. Guards
    #: the simulation against a debugger stop or an alt-tab stall.
    MAX_DELTA_FRAMES = 4.0
    #: Size of the HUD cards.
    HUD_BADGE_SIZE = (186, 46)
    #: Frames a toast stays on screen.
    MESSAGE_FRAMES = 200
    #: Buttons offered by the pause overlay, in draw order.
    PAUSE_BUTTONS = ((menu.ACTION_CONTINUE, "Continue Search"),
                     (menu.ACTION_OPTIONS, "Options"),
                     (menu.ACTION_MENU, "Quit to Menu"))
    #: Buttons the victory card offers below the one that hands control back.
    #: The card is a report and not a launch pad - nothing leaves an island until
    #: the hero has walked to the vessel and asked it to - so its first button
    #: only closes the card. That first button is labelled for whichever vessel is
    #: waiting on the shore, so the whole row is built per island by
    #: :meth:`_win_button_specs`.
    WIN_EXTRA_BUTTONS = ((menu.ACTION_RESTART, "Search Again"),
                         (menu.ACTION_MENU, "Back to Menu"))
    #: Toast shown when a round starts.
    START_MESSAGE = "A new forest has grown - find them all"
    #: Toast shown when a voyage ends and a bigger island begins.
    LANDFALL_MESSAGE = "Island %d has risen out of the sea - find them all"
    #: Toast shown when the archipelago has reached its ceiling.
    NO_MORE_ISLANDS_MESSAGE = "The charted sea holds no more land to sail to"
    #: Frames of the crossing that swallow input, so the click that rang the
    #: bell for departure cannot also land the boat before it has sailed.
    VOYAGE_SKIP_GRACE = 12.0
    #: Seed stride between islands: island two is never island one again.
    ISLAND_SEED_STRIDE = 7919

    def __init__(self, settings_obj=None, seed: int = None, screen_size=None,
                 fullscreen: bool = None, audio: bool = True,
                 max_frames: int = None, auto_start: bool = False,
                 desktop_size=None):
        """
        Bring up every subsystem and drop the player on the main menu.

        @param settings_obj: Existing :class:`settings.GameSettings`, or None to
            load ``settings.json`` (falling back to the config defaults)
        @param seed: World seed override; None honours the saved setting
        @param screen_size: Window size override, e.g. ``(1280, 720)``
        @param fullscreen: Force windowed (False) or fullscreen (True)
        @param audio: When False the mixer is not preloaded (faster startup)
        @param max_frames: Stop after this many frames (used by the test-suite)
        @param auto_start: Jump straight into a round instead of the menu
        @param desktop_size: Desktop size used to resolve the fullscreen option
        """
        logging_config.configure_logging(config.LOG_LEVEL, config.LOG_FILE)
        self.log = logging_config.get_logger("app")
        self.settings = settings_obj if settings_obj is not None \
            else settings_module.load_settings()
        self.seed_override = seed
        self.max_frames = int(max_frames) if max_frames else None
        self.auto_start = bool(auto_start)
        pygame.init()
        self._desktop = tuple(desktop_size or self._query_desktop_size())
        self.fullscreen = self.settings.fullscreen if fullscreen is None \
            else bool(fullscreen)
        requested = tuple(screen_size
                          or self.settings.screen_size(self._desktop))
        self.sound = audio_generator.SoundManager(self.settings, preload=audio)
        self.screen = self._create_window(requested)
        self.clock = pygame.time.Clock()
        self.state = game_state.GameState(game_state.GameStateEnum.MENU)
        self.input = input_manager.InputManager(self.settings.key_bindings)
        self.main_menu = menu.MenuSystem(self.settings, on_sound=self._play_sfx)
        self.options = menu.OptionsMenu(self.settings, on_sound=self._play_sfx,
                                       on_rebind=self._rebind_key)
        self.pause_buttons = menu.make_button_row(self.PAUSE_BUTTONS,
                                                 kind="option")
        #: The world has to exist as a name before the victory row is built,
        #: because the caption of that row's first button names the vessel that
        #: is standing somewhere inside it.
        self.forest = None
        self.win_buttons = menu.make_button_row(self._win_button_specs(),
                                                kind="option")
        self._overlay_panels = {}
        self.player = None
        self.manager = None
        self.camera = None
        #: The rope the hero carries.  It belongs to the hero rather than to the
        #: island, so it survives a voyage with whatever is hanging off the end
        #: of it; see :class:`lasso.Lasso`.
        self.lasso = lasso.Lasso()
        #: The sky over the island being crossed.  Grown fresh with every island,
        #: because the weather is seeded from the island's own seed.  See
        #: :class:`weather.Weather`.
        self.weather = None
        self.seed = None
        self.runs = 0
        #: Which island of the archipelago the hero is standing on right now.
        self.island = 1
        #: Frames spent at sea; see :meth:`begin_voyage`.
        self.voyage_frame = 0.0
        #: Size the next island will be grown to, worked out on setting sail.
        self._next_size = None
        #: How the island now being crossed was left - ``"harbour"`` or
        #: ``"airfield"`` - remembered because the forest that held the vessel has
        #: been thrown away by the time the crossing is drawn.  See
        #: :meth:`begin_voyage`.
        self._voyage_kind = None
        self.hint = None
        self.hint_frames = 0
        self.won = False
        self.message = ""
        self.message_frames = 0
        self.running = True
        self.frame_count = 0
        self.last_delta_ms = 0
        self._hud_cache = {}
        #: Button currently under the pointer inside an overlay, or None.
        self._overlay_hover = None
        self._was_in_water = False
        #: Whether the hero was at the vessel's gangway last frame, so that
        #: arriving can be noticed as an edge rather than as a state.  See
        #: :meth:`_update_playing`.
        self._was_at_vessel = False
        #: The exploration loop the current island is playing.  Chosen when the
        #: island is grown, and kept for as long as it lasts, so that walking
        #: into the pause menu and back out again does not change the tune.
        self.island_song = audio_generator.GAMEPLAY_SONGS[0]
        self.main_menu.layout(self.screen.get_size())
        self.options.layout(self.screen.get_size())
        if self.auto_start:
            self.start_game(self.seed_override)
            self.log.info("Auto-started a round on seed %s", self.seed)

    # -- window -----------------------------------------------------------------
    @staticmethod
    def _query_desktop_size() -> tuple:
        """
        Size of the primary desktop, used to satisfy the fullscreen option.

        @returns ``(width, height)``, falling back to the config window size
        """
        try:
            sizes = pygame.display.get_desktop_sizes()
            if sizes:
                return (int(sizes[0][0]), int(sizes[0][1]))
        except (pygame.error, AttributeError, IndexError):  # pragma: no cover
            pass
        return (config.SCREEN_WIDTH, config.SCREEN_HEIGHT)

    def _create_window(self, size: tuple) -> pygame.Surface:
        """
        Open (or re-open) the display window, degrading gracefully.

        @param size: ``(width, height)`` requested
        @returns The display surface
        @raises pygame.error: When no resolution can be opened at all
        """
        wanted = (max(320, int(size[0])), max(240, int(size[1])))
        attempts = [wanted]
        default = (config.SCREEN_WIDTH, config.SCREEN_HEIGHT)
        if default not in attempts:
            attempts.append(default)
        last_error = None
        index = 0
        while index < len(attempts):
            attempt = attempts[index]
            flags = pygame.FULLSCREEN if self.fullscreen else 0
            try:
                surface = pygame.display.set_mode(attempt, flags)
            except pygame.error as exc:
                last_error = exc
                if self.fullscreen:
                    self.log.warning("Fullscreen %s failed (%s); going windowed",
                                     attempt, exc)
                    self.fullscreen = False
                    if attempt not in attempts[index + 1:]:
                        attempts.append(attempt)
                else:
                    self.log.warning("Could not open a %s window (%s)", attempt,
                                     exc)
                index += 1
                continue
            pygame.display.set_caption(config.WINDOW_CAPTION)
            self.log.info("Display ready: %s fullscreen=%s",
                          surface.get_size(), self.fullscreen)
            return surface
        raise pygame.error("Could not open any display mode: %s" % (last_error,))

    @property
    def screen_size(self) -> tuple:
        """Current window size as ``(width, height)``."""
        return tuple(self.screen.get_size())

    def resize(self, size=None, fullscreen: bool = None) -> tuple:
        """
        Re-open the window, used when the options screen changes resolution.

        @param size: New ``(width, height)``, defaulting to the saved setting
        @param fullscreen: New fullscreen flag, defaulting to the current one
        @returns The window size now in force
        """
        was_fullscreen = self.fullscreen
        if fullscreen is not None:
            self.fullscreen = bool(fullscreen)
        wanted = tuple(size or self.settings.screen_size(self._desktop))
        same_window = (wanted == self.screen_size
                       and self.fullscreen == was_fullscreen)
        if same_window:
            return self.screen_size
        try:
            self.screen = self._create_window(wanted)
        except pygame.error as exc:
            self.log.error("Resize to %s failed (%s); keeping %s", wanted, exc,
                           self.screen_size)
            self.fullscreen = was_fullscreen
            return self.screen_size
        size = self.screen_size
        self.main_menu.layout(size)
        self.options.layout(size)
        if self.camera is not None:
            self.camera.resize(size)
        self._overlay_panels.clear()
        self._hud_cache.clear()
        self.log.info("Window resized to %s", size)
        return size

    # -- state machine ----------------------------------------------------------
    @property
    def current_state(self) -> str:
        """Name of the state the application is in right now."""
        return self.state.current_state

    def _enter(self, target: str, restart_music: bool = False,
               force: bool = False) -> bool:
        """
        Move the state machine to *target*, refusing illegal jumps.

        @param target: One of :data:`game_state.GameStateEnum.ALL`
        @param restart_music: Restart the soundtrack belonging to the new state
        @param force: Allow a transition missing from the transition table
        @returns True when the application ended up in *target*
        """
        if target != self.state.current_state:
            if not force and not self.state.can_change_state(target):
                self.log.warning("Refused transition %s -> %s",
                                 self.state.current_state, target)
                return False
            try:
                self.state.change_state(target, force=force)
            except ValueError as exc:
                self.log.error("Illegal transition refused (%s)", exc)
                return False
        self._sync_music(restart_music)
        return True

    def _sync_music(self, restart: bool = False) -> None:
        """
        Pick the soundtrack that belongs to the current state.

        The cheerful menu theme owns the menus and the victory screen, one of the
        exploration loops owns the forest itself, and both fall silent behind the
        pause and options overlays.

        The forest track is whatever this island was dealt rather than a fixed
        theme, but it is not re-drawn here: the draw happens when the island is
        grown.  Re-drawing on every transition would hand the player a new song
        every time they checked the options, which is a fast way to make four
        good tunes into an unpleasant amount of variety.

        @param restart: Start the chosen track from the top
        """
        if not getattr(self.sound, "available", False):
            return
        state = self.state.current_state
        if state in (game_state.GameStateEnum.PAUSED,
                     game_state.GameStateEnum.OPTIONS):
            self.sound.pause_music()
            return
        self.sound.resume_music()
        theme = (self.island_song if state == game_state.GameStateEnum.PLAYING
                 else 'main_theme')
        if restart or self.sound.current_theme() != theme:
            self.sound.play_music(theme, restart=restart)

    @classmethod
    def pick_island_song(cls, seed: int, island: int) -> str:
        """
        Which of the exploration loops an island is going to play.

        Drawn from the island's own seed rather than from the clock, because
        everything else about an island already comes out of that seed: a player
        who writes a seed down to sail to that shore again should hear that
        shore's tune again, and a check that grows the same island twice has to
        be handed the same song both times.  The island number goes into the
        draw as well, so that one archipelago does not play one loop on every
        one of its islands.

        @param seed: Seed the island was grown from
        @param island: Which island of the archipelago this is, counted from one
        @returns Key of :data:`audio_generator.MUSIC_TRACKS` to play in the forest
        """
        draw = random.Random(int(seed) * 1000003 + 9176 * int(island))
        return draw.choice(list(audio_generator.GAMEPLAY_SONGS))

    def _toast(self, text: str, frames: int = None) -> None:
        """
        Show a temporary message on the HUD.

        @param text: Message to display
        @param frames: How long to keep it, defaults to :attr:`MESSAGE_FRAMES`
        """
        self.message = "" if text is None else str(text)
        self.message_frames = int(self.MESSAGE_FRAMES if frames is None
                                  else frames)

    # -- round lifecycle --------------------------------------------------------
    def start_game(self, seed: int = None, size=None, island: int = 1) -> bool:
        """
        Grow a fresh forest, hide the creatures and start exploring.

        @param seed: World seed override, defaulting to the configured value
        @param size: ``(width, height)`` of the island, defaulting to the
            configured world size; a voyage hands over the grown size
        @param island: Which island of the archipelago this is, counted from one
        @returns True when the round is up and running
        """
        width, height = (size if size is not None
                         else (config.FOREST_WIDTH, config.FOREST_HEIGHT))
        island = max(1, int(island))
        self.seed = self.settings.resolve_seed(
            seed if seed is not None else self.seed_override)
        try:
            self.forest = forest.ForestGenerator(
                seed=self.seed).generate_forest(
                    int(width), int(height),
                    departure=self.departure_kind(island))
            self.player = player_module.Player(
                position=self.forest.spawn_point,
                world_size=(self.forest.width, self.forest.height))
            self.player.respawn(self.forest.spawn_point, self.forest)
            self.camera = forest.Camera(self.screen_size,
                                        (self.forest.width, self.forest.height))
            self.camera.center_on(self.player.position)
            self.manager = creature.CreatureManager(forest=self.forest,
                                                    settings=self.settings,
                                                    seed=self.seed)
            #: Every island is grown under its own sky, seeded from the same
            #: number as the trees so a remembered island is also a remembered
            #: afternoon.  The rope is shaken out empty, whatever was left
            #: dangling off the end of the last island having been dealt with
            #: before the hero walked away from it.
            self.weather = weather.Weather(seed=self.seed)
            self.lasso.reset()
        except (pygame.error, ValueError, OSError) as exc:
            self.log.error("Could not start a round on seed %s (%s)", self.seed,
                           exc)
            self._toast("The forest could not be grown")
            return False
        self.won = False
        self.hint = None
        self.hint_frames = 0
        self._was_in_water = False
        self._was_at_vessel = False
        self._hud_cache.clear()
        self.options.current_seed = self.seed
        self.island = island
        self.island_song = self.pick_island_song(self.seed, island)
        self.voyage_frame = 0.0
        self.runs += 1
        total = self.manager.get_spawned_creatures()
        self.log.info("Round %d on seed %s: %s creatures hidden in %s (island %d)",
                      self.runs, self.seed, total, self.forest, self.island)
        self._toast(self.START_MESSAGE if self.island <= 1 else
                    self.LANDFALL_MESSAGE % self.island)
        self.player.notify("%d creatures hidden" % total, "hint")
        return self._enter(game_state.GameStateEnum.PLAYING, restart_music=True)

    def restart_round(self) -> bool:
        """
        Begin another expedition with a brand new forest.

        The archipelago starts over: a fresh search is measured against the
        island the game was configured with, not against the one just mapped.

        @returns True when the new round started
        """
        return self.start_game()


    # -- island hopping ---------------------------------------------------------
    def next_island_size(self) -> tuple:
        """
        The size of the island that would grow out of the one just mapped.

        @returns ``(width, height)`` in pixels, five percent wider and taller
            than the current island unless the sea has run out of room
        """
        width = self.forest.width if self.forest else config.FOREST_WIDTH
        height = (self.forest.height if self.forest
                  else config.FOREST_HEIGHT)
        return terrain.grow_map_size(width, height)

    def can_sail(self) -> bool:
        """
        Report whether there is a bigger island left out in the sea.

        :func:`terrain.grow_map_size` hands back the size it was given once an
        axis has run into the ceiling the options menu offers, so an unchanged
        answer means the archipelago has finished growing and the voyage has
        nothing left to offer.

        @returns True when setting sail would reach new land
        """
        if self.forest is None:
            return False
        wanted = self.next_island_size()
        return wanted != (self.forest.width, self.forest.height)

    def begin_voyage(self) -> bool:
        """
        Weigh anchor for the next island, five percent larger than this one.

        The forest that was just mapped is kept until the boat arrives, so the
        crossing has something to leave and the player cannot be left standing
        in a world that was thrown away mid-voyage.

        @returns True when the voyage is under way
        """
        if not self.can_sail():
            self._toast(self.NO_MORE_ISLANDS_MESSAGE)
            self.log.info("No voyage offered: the island is at %dx%d already",
                          self.forest.width if self.forest else 0,
                          self.forest.height if self.forest else 0)
            return False
        wanted = self.next_island_size()
        self._next_size = wanted
        gone = self.departure()
        self._voyage_kind = gone.kind if gone is not None else "harbour"
        self.voyage_frame = 0.0
        self._overlay_hover = None
        self.log.info("Leaving %dx%d by %s for %dx%d",
                      self.forest.width, self.forest.height, self._voyage_kind,
                      wanted[0], wanted[1])
        self.play_sfx_sail()
        return self._enter(game_state.GameStateEnum.TRAVEL)

    def land_next_island(self) -> bool:
        """
        Run the boat aground on the next island and start the round there.

        The seed steps on by a fixed stride rather than being rolled afresh, so
        a run of islands can be replayed exactly - which is what makes a voyage
        testable without a random number generator in the middle of it.

        @returns True when the new island is being walked
        """
        wanted = self._next_size or self.next_island_size()
        seed = ((int(self.seed or 0) + self.ISLAND_SEED_STRIDE)
                % 1000000007)
        island = self.island + 1
        self._next_size = None
        if self.start_game(seed, wanted, island):
            return True
        self.log.error("The next island could not be grown; abandoning the voyage")
        self.voyage_frame = 0.0
        return self._enter(game_state.GameStateEnum.MENU, force=True)

    def _update_voyage(self, dt: float) -> None:
        """
        Sail the crossing on until it is time to run ashore.

        @param dt: Elapsed time measured in 60 Hz frames
        """
        self.voyage_frame = min(float(config.VOYAGE_FRAMES),
                                self.voyage_frame + max(0.0, float(dt)))
        if self.voyage_frame >= float(config.VOYAGE_FRAMES):
            self.land_next_island()


    def pause_game(self) -> bool:
        """
        Freeze the round and show the pause overlay.

        @returns True when the game is now paused
        """
        if self.state.current_state != game_state.GameStateEnum.PLAYING:
            return False
        self._overlay_hover = None
        return self._enter(game_state.GameStateEnum.PAUSED)

    def resume_game(self) -> bool:
        """
        Leave the pause overlay and carry on exploring.

        @returns True when the game is playing again
        """
        if self.state.current_state != game_state.GameStateEnum.PAUSED:
            return False
        return self._enter(game_state.GameStateEnum.PLAYING)

    def quit_to_menu(self) -> bool:
        """
        Abandon the round and return to the main menu.

        @returns True when the menu is showing
        """
        if not self._enter(game_state.GameStateEnum.MENU):
            return False
        self.main_menu.reset_hover()
        self._hud_cache.clear()
        return True

    def open_options(self) -> bool:
        """
        Stage a draft copy of the settings and show the options screen.

        @returns True when the options screen is showing
        """
        self.settings.stage()
        self.options.current_seed = self.seed or self.options.current_seed
        self.options.stage()
        self.options.reset_hover()
        return self._enter(game_state.GameStateEnum.OPTIONS)

    def close_options(self, apply: bool = True) -> dict:
        """
        Leave the options screen, applying or discarding the player's edits.

        @param apply: True to commit (and persist), False to revert
        @returns The settings dictionary now live
        """
        changed = self.options.changed() if apply else []
        if apply:
            applied = self.options.apply_settings()
            self.settings.save()
            self.apply_changes(changed)
        else:
            self.options.revert()
            self.input.set_bindings(self.settings.key_bindings)
            applied = self.settings.as_dict()
        origin = self.state.previous_state or game_state.GameStateEnum.MENU
        self.state.resume_previous_state()
        if self.state.current_state == game_state.GameStateEnum.OPTIONS:
            self.state.reset(origin)
        if (self.state.current_state == game_state.GameStateEnum.PLAYING
                and self.forest is None):
            self.state.reset(game_state.GameStateEnum.MENU)
        self._sync_music()
        self._hud_cache.clear()
        return applied

    # -- audio ------------------------------------------------------------------


    def play_sfx(self, name: str) -> bool:
        """
        Play one procedural effect, ignoring machines without an output device.

        @param name: Effect name from :data:`audio_generator.SFX_FILES`
        @returns True when the mixer accepted the effect
        """
        if not name or not getattr(self.sound, "available", False):
            return False
        try:
            return bool(self.sound.play_sfx(name))
        except pygame.error as exc:  # pragma: no cover - mixer hiccup
            self.log.debug("Effect %s failed (%s)", name, exc)
            return False

    def _play_sfx(self, name: str) -> bool:
        """
        Sound hook handed to the menu screens.

        @param name: Effect name such as ``"hover"`` or ``"click"``
        @returns True when the effect played
        """
        return self.play_sfx(name)

    def play_sfx_hover(self) -> None:
        """Play the button hover blip (:data:`config.SFX_HOVER_FILE`)."""
        self.play_sfx('hover')

    def play_sfx_click(self) -> None:
        """Play the button click (:data:`config.SFX_CLICK_FILE`)."""
        self.play_sfx('click')

    def play_sfx_happy_alert(self) -> None:
        """Play the discovery chime (:data:`config.SFX_HAPPY_ALERT_FILE`)."""
        self.play_sfx('happy_alert')

    def play_sfx_rustle(self) -> None:
        """Play the leaf rustle that accompanies a habitat hint."""
        self.play_sfx('rustle')

    def play_sfx_splash(self) -> None:
        """Play the water splash heard when the hero wades in."""
        self.play_sfx('splash')

    def play_sfx_fanfare(self) -> None:
        """Play the victory fanfare (:data:`config.SFX_FANFARE_FILE`)."""
        self.play_sfx('fanfare')

    def play_sfx_sail(self) -> None:
        """Play the vessel's departure call (:data:`config.SFX_SAIL_FILE`)."""
        self.play_sfx('sail')

    def play_sfx_deny(self) -> None:
        """Play the flat refusal (:data:`config.SFX_DENY_FILE`)."""
        self.play_sfx('deny')


    # -- settings feedback ------------------------------------------------------
    def apply_changes(self, changed_keys=None) -> dict:
        """
        Push freshly applied settings into every subsystem that cares.

        @param changed_keys: Names of the settings that changed, defaulting to
            every setting (the "screen just opened" case)
        @returns Summary of what was refreshed
        """
        keys = set(changed_keys if changed_keys is not None
                   else self.settings.keys())
        summary = {'volumes': False, 'bindings': False, 'window': None,
                   'creatures': False}
        if keys & {'music_volume', 'sfx_volume', 'muted'}:
            self.sound.sync_from_settings(self.settings)
            summary['volumes'] = True
        if 'key_bindings' in keys:
            self.input.set_bindings(self.settings.key_bindings)
            summary['bindings'] = True
        if keys & {'resolution_label', 'fullscreen'}:
            summary['window'] = self.resize(
                self.settings.screen_size(self._desktop),
                self.settings.fullscreen)
        if keys & {'creature_count', 'difficulty', 'spawn_rate'}:
            summary['creatures'] = self.refresh_creature_rules()
        self.log.info("Settings refreshed: %s", summary)
        return summary

    def refresh_creature_rules(self) -> bool:
        """
        Re-read the creature settings (count and wander cadence) mid-round.

        Difficulty and spawn rate are felt immediately; changing how many
        creatures a round hides only makes sense for the next forest, because
        removing creatures mid-run would invalidate the HUD progress.

        @returns True when there is a round to refresh rules for
        """
        if self.manager is None:
            return False
        rules = self.manager.apply_settings(self.settings)
        wanted = self.settings.creature_count
        if wanted != self.manager.total:
            self.manager.set_count(wanted)
            if self.state.current_state == game_state.GameStateEnum.PLAYING:
                self._toast("The next forest will hide %d creatures" % wanted)
        self.won = self.manager.all_found()
        self.log.debug("Creature rules in force: %s", rules)
        return True

    def _rebind_key(self, action: str, key_name: str) -> None:
        """
        Keep the live input map in step with a re-bind made in the options menu.

        @param action: Bindable action name
        @param key_name: Key name the action was pointed at
        """
        self.input.rebind(action, key_name)
        self.log.info("Re-bound %s to %s", action, key_name)

    # -- input ------------------------------------------------------------------
    def handle_events(self) -> bool:
        """
        Drain the pygame queue, routing every event to whoever owns the screen.

        @returns False when the player asked to close the window
        """
        for event in pygame.event.get():
            if not self._dispatch_event(event):
                return False
        return True

    def _dispatch_event(self, event) -> bool:
        """
        Send a single event to the screen that currently owns the keyboard.

        @param event: pygame event to interpret
        @returns False when the event means "quit the application"
        """
        if event.type == pygame.QUIT:
            self.log.info("Window close requested after %d frame(s)",
                          self.frame_count)
            return False
        if event.type == pygame.VIDEORESIZE:
            self.resize((event.w, event.h))
            return True
        state = self.state.current_state
        if state == game_state.GameStateEnum.MENU:
            return self._dispatch_menu(event)
        if state == game_state.GameStateEnum.OPTIONS:
            return self._dispatch_options(event)
        if state == game_state.GameStateEnum.PLAYING:
            return self._dispatch_playing(event)
        if state == game_state.GameStateEnum.PAUSED:
            return self._dispatch_paused(event)
        if state == game_state.GameStateEnum.GAME_OVER:
            return self._dispatch_victory(event)
        if state == game_state.GameStateEnum.TRAVEL:
            return self._dispatch_voyage(event)
        return True

    def _dispatch_menu(self, event) -> bool:
        """
        Route an event while the main menu is up.

        @param event: pygame event to interpret
        @returns False when the player quit
        """
        action = self.main_menu.handle_event(event)
        if action == menu.ACTION_START:
            self.start_game()
        elif action == menu.ACTION_OPTIONS:
            self.open_options()
        elif action == menu.ACTION_EXIT:
            return False
        return True

    def _dispatch_options(self, event) -> bool:
        """
        Route an event while the options screen is up.

        @param event: pygame event to interpret
        @returns False when the player quit
        """
        action = self.options.handle_event(event)
        if action == menu.ACTION_APPLY:
            self.close_options(apply=True)
        elif action == menu.ACTION_BACK:
            self.close_options(apply=False)
        return True

    def _dispatch_playing(self, event) -> bool:
        """
        Route an event during exploration: the pause key and the look key.

        The look key is asked of the vessel first, because standing at a gangway
        and pressing it should mean "get aboard" and not "is there a fox in this
        bush".  The ground around a vessel is kept free of hiding spots for
        exactly that reason, so nothing is lost by testing it first.

        @param event: pygame event to interpret
        @returns False when the player quit (nothing else stops the round)
        """
        if event.type != pygame.KEYDOWN:
            return True
        if self.input.was_pressed('pause', event):
            self.pause_game()
            return True
        if self.input.was_pressed('check', event):
            # One verb key, arbitrated in the order a player means it.
            # The vessel is asked first, because standing at a gangway and
            # pressing the look key should mean "get aboard" and not "is there a
            # fox in this bush"; the ground around a vessel is kept free of
            # hiding spots for exactly that reason.  The ground is searched
            # next, because a creature within arm's reach is found by looking
            # and there is nothing better to do with the press.  Only when
            # there is nothing to look at does the key become the rope: Space
            # casts at exactly the distance where looking runs out, which is
            # where a rope is wanted, and a press that used to do nothing at all
            # now throws.
            if self.attempt_boarding():
                return True
            if self.perform_check() is None:
                self.throw_lasso()
            return True
        return True

    def _dispatch_paused(self, event) -> bool:
        """
        Route an event while the pause overlay is up.

        @param event: pygame event to interpret
        @returns False when the player quit
        """
        action = self._overlay_action(self.pause_buttons, event)
        if action == menu.ACTION_CONTINUE:
            self.resume_game()
        elif action == menu.ACTION_OPTIONS:
            self.open_options()
        elif action == menu.ACTION_MENU:
            self.quit_to_menu()
        elif event.type == pygame.KEYDOWN and self.input.was_pressed('pause',
                                                                    event):
            self.resume_game()
        return True

    def _dispatch_victory(self, event) -> bool:
        """
        Route an event while the victory overlay is up.

        Nothing here leaves the island any more. The card is a report on the
        search, and the only forward it offers is the one that closes it and puts
        the hero back on their own two feet, with a vessel to walk to.

        @param event: pygame event to interpret
        @returns False when the player quit
        """
        action = self._overlay_action(self.win_buttons, event)
        if action == menu.ACTION_RETURN:
            self.return_to_search()
        elif action == menu.ACTION_RESTART:
            self.restart_round()
        elif action == menu.ACTION_MENU:
            self.quit_to_menu()
        elif event.type == pygame.KEYDOWN and self.input.was_pressed('check',
                                                                     event):
            self.return_to_search()
        return True

    def _dispatch_voyage(self, event) -> bool:
        """
        Route an event while the boat is crossing to the next island.

        The crossing is short and has nothing to do on it, so any key or click
        cuts it short - except for the first few frames, which belong to the
        click or key that ordered the ship away from the victory card.

        @param event: pygame event to interpret
        @returns False when the player quit
        """
        if self.voyage_frame < self.VOYAGE_SKIP_GRACE:
            return True
        if event.type in (pygame.KEYDOWN, pygame.MOUSEBUTTONDOWN):
            self.land_next_island()
        return True

    def _overlay_action(self, buttons, event) -> str:
        """
        Hover/click bookkeeping shared by the pause and victory overlays.

        @param buttons: Buttons the overlay offers
        @param event: pygame event to interpret
        @returns The action of the button that was clicked, else empty string
        """
        if event.type == pygame.MOUSEMOTION:
            self._overlay_hover = self._button_at(buttons, event.pos)
            return menu.ACTION_NONE
        if event.type != pygame.MOUSEBUTTONDOWN or getattr(event, "button",
                                                           1) != 1:
            return menu.ACTION_NONE
        hit = self._button_at(buttons, event.pos)
        if hit:
            self.play_sfx_click()
        return hit or menu.ACTION_NONE

    @staticmethod
    def _button_at(buttons, pos) -> str:
        """
        Action of the button under *pos*, or an empty string.

        @param buttons: Buttons to test
        @param pos: ``(x, y)`` screen coordinate
        @returns Matching action name, or ""
        """
        for button in buttons:
            if button.contains(pos):
                return button.action
        return ""

    # -- simulation -------------------------------------------------------------
    def tick_delta(self, milliseconds: int) -> float:
        """
        Convert a clock reading into the 60 Hz frame units the game runs on.

        @param milliseconds: Milliseconds since the previous frame
        @returns Delta time in frames, capped at :attr:`MAX_DELTA_FRAMES`
        """
        return min(self.MAX_DELTA_FRAMES, float(milliseconds)
                   * config.FPS / 1000.0)

    def update_state(self, delta_time: float = 1.0) -> None:
        """
        Advance the world by *delta_time* frames (1.0 == one 60 Hz tick).

        Menus only age their widgets; the forest simulation runs while
        :data:`game_state.GameStateEnum.PLAYING`, and every other state leaves
        the world frozen behind its overlay.

        @param delta_time: Elapsed time measured in 60 Hz frames
        """
        dt = max(0.0, float(delta_time))
        state = self.state.current_state
        if self.message_frames > 0:
            self.message_frames = max(0, int(self.message_frames - dt))
            if not self.message_frames:
                self.message = ""
        if state == game_state.GameStateEnum.MENU:
            self.main_menu.update(dt)
            return
        if state == game_state.GameStateEnum.OPTIONS:
            self.options.update(dt)
            return
        if state == game_state.GameStateEnum.TRAVEL:
            self._update_voyage(dt)
            return
        if state == game_state.GameStateEnum.PLAYING:
            self._update_playing(dt)

    def _update_playing(self, dt: float) -> None:
        """
        Walk the hero, step the creatures, follow the camera, look for a win.

        @param dt: Elapsed time measured in 60 Hz frames
        """
        if self.player is None or self.forest is None:
            return
        try:
            keys = pygame.key.get_pressed()
        except pygame.error:  # pragma: no cover - keyboard unavailable
            keys = ()
        self.player.handle_input(keys, self.input)
        self.player.update(dt, self.forest)
        if self.player.in_water and not self._was_in_water:
            self.play_sfx_splash()
        self._was_in_water = bool(self.player.in_water)
        # Arriving at the vessel retires the directions that were sent the hero
        # there.  A toast is a message with a lifetime rather than a status line,
        # and nothing reads worse than "the harbour is 1175 paces west of here"
        # painted above a hero already standing on the jetty.
        at_vessel = self.at_vessel()
        if at_vessel and not self._was_at_vessel and self.message:
            self._toast("", 0)
        self._was_at_vessel = at_vessel
        if self.camera is not None:
            self.camera.follow(self.player.rect, dt)
        if self.manager is not None:
            self.manager.update(self.player, dt, self.forest)
        # The rope is stepped after the creatures rather than before them so
        # that a loop arriving this frame meets a creature standing where it
        # now stands rather than where it was when the frame began.
        self._step_lasso(dt)
        # The sky is told where the camera got to, so that rain is only drawn
        # where it can be seen and a roof two islands away is not asked every
        # frame whether anything landed on it.
        if self.weather is not None:
            self.weather.update(dt, self._view_rect(), self.forest)
        self._refresh_hint()
        self._check_victory()

    def _refresh_hint(self) -> None:
        """
        Re-read what the hero can sense, cueing a rustle when it changes.

        The hint is what tells the player that a hiding spot is worth pressing
        the check key on, so it is refreshed every frame and played as soon as a
        new creature comes into earshot.
        """
        if self.manager is None:
            return
        hint = self.manager.hint_for(self.player)
        previous = self.hint.get("creature") if self.hint else None
        current = hint.get("creature") if hint else None
        if hint and current is not previous and current is not None:
            self.play_sfx_rustle()
        self.hint = hint

    def _view_rect(self) -> pygame.Rect:
        """
        The slice of the island currently on screen, in world coordinates.

        Asked of the camera, which is the thing that knows where the island has
        been slid to.  Falls back to the whole screen when there is no camera
        yet, which is the state a round is in for the frame between the forest
        being grown and the hero being put into it.

        @returns The visible world rectangle
        """
        if self.camera is None:
            return pygame.Rect(0, 0, *self.screen_size)
        return self.camera.view_rect()

    def _lasso_anchor(self) -> tuple:
        """
        Where the hero's hand is, which is where the rope is held.

        The hand is pushed out from the centre of the hero towards the direction
        they are facing, so that the loop leaves from the front of them rather
        than from the middle of their body.

        @returns ``(x, y)`` in world coordinates
        """
        if self.player is None:
            return (0.0, 0.0)
        centre = self.player.rect.center
        vector = player_module.FACING_VECTORS.get(
            self.player.facing, (1.0, 0.0))
        return (centre[0] + vector[0] * self.LASSO_HAND_REACH,
                centre[1] + vector[1] * self.LASSO_HAND_REACH)

    #: How far forward of the hero's centre the rope is held, in pixels.
    LASSO_HAND_REACH = 14

    def throw_lasso(self) -> bool:
        """
        Cast the rope at whatever the hero is facing.

        Throwing is aimed along the way the hero is walking if they are walking,
        and along the way they are turned otherwise; a hero who stops dead still
        keeps the direction they were heading, which is what a throw meant to
        land somewhere actually wants.

        @returns True when the rope left the hand
        """
        if self.player is None:
            return False
        vector = self.player.direction
        if not vector or not (vector[0] or vector[1]):
            vector = player_module.FACING_VECTORS.get(
                self.player.facing, (1.0, 0.0))
        thrown = self.lasso.throw(self._lasso_anchor(), vector)
        if thrown:
            # The rope through the air is the same brush of leaves the habitat
            # hint uses; there is no separate whoosh in the generated palette,
            # and inventing one is not worth a new synthesiser recipe.
            self.play_sfx_rustle()
        return thrown

    def _step_lasso(self, dt: float) -> None:
        """
        Fly the rope and take whatever the loop passes over on its way out.

        The loop is tested against the island on every frame it is travelling
        outward, rather than only once at the end of the throw.  A rope that
        sailed straight over a creature, carried on to its full three tiles and
        came back empty would read as the game having missed, and on this island
        it is the creature that is hard to hit rather than the player.

        @param dt: Elapsed time measured in 60 Hz frames
        """
        self.lasso.update(dt, self._lasso_anchor())
        if self.manager is None or self.lasso.state != lasso.OUT:
            # Only the outward flight catches anything.  A loop already being
            # hauled home is spoken for, and a coiled rope is not a hoop.
            return
        event = self.manager.lasso_catch(self.lasso.capture_rect())
        if not event:
            return
        if event.get("type") == "caught":
            # Something is on the end of it.  The rope goes taut and comes home
            # rather than carrying on out, and that change is the whole of the
            # wordless feedback that tells the player the loop closed on something.
            self.lasso.snag(event.get("creature"))
        self._announce_catch(event)

    def _announce_catch(self, event: dict) -> None:
        """
        Say out loud what the loop just did, and put a noise on the end of it.

        The points were banked by the manager the moment the loop closed; this is
        only the island telling the player what just happened to their throw.

        @param event: The event :meth:`creature.CreatureManager.lasso_catch` gave back
        """
        kind = event.get("type")
        if kind not in ("caught", "found"):
            # The loop went over a hiding place the hero has already turned over.
            # The honest answer to that is silence: any noise at all would read
            # as something having happened, and nothing did.
            return
        species = event.get("species") or "creature"
        points = int(event.get("points") or 0)
        self.play_sfx_happy_alert()
        if event.get("airborne"):
            # The one the rope exists for: a winged creature that beat the hero
            # into the sky, taken back out of it.
            message = "Snatched a %s out of the air! +%s" % (species, points)
        elif kind == "caught":
            message = "Lassoed a %s! +%s" % (species, points)
        else:
            message = "The loop turned up a %s! +%s" % (species, points)
        self._toast(message, 150)
        self.player.notify(message, "found")
        self._hud_cache.clear()

    def perform_check(self) -> dict:
        """
        Press the check key: reveal whatever is close enough to be found.

        @returns The discovery event, or None when nothing was in reach
        """
        if self.manager is None or self.player is None:
            return None
        result = self.manager.check(self.player)
        if not result:
            return None
        kind = result.get("type")
        text = result.get("text") or ""
        if kind == "found":
            species = result.get("species") or "creature"
            self.play_sfx_happy_alert()
            message = "Found a %s! +%s" % (species, result.get("points", 0))
            self._toast(message, 150)
            self.player.notify(message, "found")
        elif kind == "caught":
            self.play_sfx_happy_alert()
            message = "Snatched it mid-flight +%s" % result.get("points", 0)
            self._toast(message, 120)
            self.player.notify(message, "found")
        else:
            self._toast(text, 90)
            self.player.notify(text, "hint")
        self._hud_cache.clear()
        return result

    # -- leaving the island -----------------------------------------------------
    def departure_kind(self, island: int = None) -> str:
        """
        The vessel the island being grown should be left by.

        Alternating by island number rather than leaving the choice to the terrain
        is what guarantees a run of islands shows the player both a harbour and an
        airfield.  It is only a request: the generator falls back to the other kind
        when the coast or the flat ground is not where the preferred vessel has to
        stand, because an island the player cannot leave is not an island.

        @param island: Which island of the archipelago this is, defaulting to the
            one currently being played
        @returns ``"harbour"`` on odd islands, ``"airfield"`` on even ones
        """
        kinds = tuple(config.DEPARTURE_KINDS)
        wanted = max(1, int(self.island if island is None else island))
        return kinds[(wanted - 1) % len(kinds)]

    def departure(self):
        """
        The vessel waiting to carry the hero off this island, or None.

        @returns The current island's :class:`forest.Departure`, or None on an
            island that was grown before departures existed
        """
        return getattr(self.forest, "departure", None)

    def _word(self, key: str, fallback: str) -> str:
        """
        One piece of wording from the vessel standing on this island.

        @param key: Key of :data:`config.DEPARTURE_SITES`'s per-kind wording
        @param fallback: Word to fall back to when there is no vessel at all
        @returns The word to build a sentence out of
        """
        gone = self.departure()
        if gone is None:
            return fallback
        return getattr(gone, key, fallback)

    def site_name(self) -> str:
        """
        ``"harbour"`` or ``"airfield"``; ``"shore"`` when there is neither.

        @returns The word the place is talked about by
        """
        return self._word("site_name", "shore")

    def vessel_name(self) -> str:
        """
        ``"boat"`` or ``"plane"``; ``"vessel"`` when there is neither.

        @returns The word the thing to be climbed into is called
        """
        return self._word("vessel_name", "vessel")

    def board_word(self) -> str:
        """
        The verb the boarding prompt leads with.

        @returns ``"Board"`` or ``"Climb into"``
        """
        return self._word("board_word", "Board")

    def at_vessel(self) -> bool:
        """
        Report whether the hero is standing at the gangway.

        @returns True when the look key would mean "get aboard"
        """
        gone = self.departure()
        if gone is None or self.player is None:
            return False
        return gone.near(self.player.rect.center)

    def search_finished(self) -> bool:
        """
        Report whether every creature on the island has been found.

        This is asked of the manager rather than read off :attr:`won`, because
        :attr:`won` records that the *card* was shown, and the card is shown a few
        frames before the last creature has finished scampering off.

        @returns True when there is nothing left to look for
        """
        if self.manager is None:
            return False
        return bool(self.manager.all_found())

    def attempt_boarding(self) -> bool:
        """
        Ask the vessel to leave, and take the hero off if it will.

        The vessel is the only way off an island now, so it answers whenever the
        hero is standing at it - including with a "no".  A hero who turns up with
        creatures still unfound is turned away, which is the whole point of making
        them walk: the errand is the last act of the search rather than a click on
        a card.

        @returns True when the vessel answered, whether or not it said yes
        """
        gone = self.departure()
        if gone is None or self.player is None:
            return False
        if not gone.near(self.player.rect.center):
            return False
        if not self.search_finished():
            self._toast(config.DEPARTURE_LOCKED_TEXT
                        % (gone.site_name, gone.leave_word), 170)
            self.play_sfx_deny()
            return True
        if not self.can_sail():
            self._toast(config.DEPARTURE_FINAL_TEXT % (gone.site_name,), 220)
            self.play_sfx_deny()
            return True
        return self.begin_voyage()

    def return_to_search(self) -> bool:
        """
        Close the victory card and put the hero back on the ground.

        The card has told them everything it knows; the rest of the island is
        spent walking to the vessel, so the toast that follows is a set of
        directions rather than a congratulation.

        @returns True when the round is being played again
        """
        if self.state.current_state != game_state.GameStateEnum.GAME_OVER:
            return False
        self._overlay_hover = None
        if not self._enter(game_state.GameStateEnum.PLAYING):
            return False
        self._toast(self.wayfinding_text(), 260)
        return True

    def bearing_to(self, target) -> str:
        """
        The compass word that points from the hero to ``(x, y)``.

        Screen y runs downwards, so the top of the world is north - which is also
        how the map reads, since the islands are drawn with the sea at the top.

        @param target: ``(x, y)`` in world coordinates
        @returns One of eight compass words, e.g. ``"north-east"``
        """
        if self.player is None or target is None:
            return "ahead"
        dx = float(target[0]) - self.player.rect.centerx
        dy = float(target[1]) - self.player.rect.centery
        east_west = "east" if dx >= 0 else "west"
        north_south = "south" if dy >= 0 else "north"
        if abs(dx) >= abs(dy) * 2.0:
            return east_west
        if abs(dy) >= abs(dx) * 2.0:
            return north_south
        return "%s-%s" % (north_south, east_west)

    def distance_to_vessel(self) -> int:
        """
        How far the hero has left to walk, in world pixels.

        @returns Distance to the gangway, or 0 when there is nowhere to go
        """
        gone = self.departure()
        if gone is None or self.player is None:
            return 0
        return int(round(gone.distance_from(self.player.rect.center)))

    def wayfinding_text(self) -> str:
        """
        The sentence that tells a finished hero where the vessel got to.

        @returns Text such as ``"The harbour is 412 paces north-east of here"``
        """
        gone = self.departure()
        if gone is None:
            return config.WIN_BODY_TEXT
        return config.DEPARTURE_WAYFIND_TEXT % (gone.site_name,
                                                self.distance_to_vessel(),
                                                self.bearing_to(gone.board_point))

    def _check_victory(self) -> bool:
        """
        Move to the victory screen once the forest is fully mapped.

        The overlay waits for :meth:`creature.CreatureManager.settled` so the
        player watches the last creature scamper off before the fanfare.

        @returns True when the victory screen is now showing
        """
        if self.won or self.manager is None:
            return self.won
        if not self.manager.all_found():
            return False
        if not self.manager.settled():
            return False
        self.won = True
        self._overlay_hover = None
        self.log.info("Victory: %s", self.manager.summary())
        self.play_sfx_fanfare()
        return self._enter(game_state.GameStateEnum.GAME_OVER)

    # -- rendering --------------------------------------------------------------
    @staticmethod
    def _text(value: str, size: int = 20, color_name: str = "ui_text"):
        """
        Render a caption with the project's drop shadow.

        @param value: Text to draw
        @param size: Glyph height in pixels
        @param color_name: Key of :data:`config.COLORS`
        @returns Surface containing the rendered text
        """
        shadow = config.COLORS.get("shadow", config.COLORS["black"])
        return sprites.render_text(str(value), int(size),
                                   config.COLORS.get(color_name,
                                                     config.COLORS["ui_text"]),
                                   shadow, 2)

    def _labelled_text(self, cache_key: str, value: str, size: int = 20,
                       color_name: str = "ui_text"):
        """
        Cached :meth:`_text` so static HUD captions are rendered once per value.

        @param cache_key: Identity of the slot being cached
        @param value: Text to draw
        @param size: Glyph height in pixels
        @param color_name: Key of :data:`config.COLORS`
        @returns Surface containing the rendered text
        """
        signature = (value, size, color_name)
        surface = self._hud_cache.get(cache_key)
        cached = self._hud_cache.get(cache_key + "_sig")
        if cached != signature or surface is None:
            surface = self._text(value, size, color_name)
            self._hud_cache[cache_key] = surface
            self._hud_cache[cache_key + "_sig"] = signature
        return surface

    def render_frame(self, screen) -> None:
        """
        Paint one frame: the world, the HUD, then whichever overlay is open.

        @param screen: Pygame display surface
        """
        state = self.state.current_state
        if state == game_state.GameStateEnum.MENU:
            self.main_menu.draw(screen, pygame.mouse.get_pos())
            pygame.display.flip()
            return
        if state == game_state.GameStateEnum.OPTIONS:
            self.options.draw(screen, pygame.mouse.get_pos())
            pygame.display.flip()
            return
        if state == game_state.GameStateEnum.TRAVEL:
            self._draw_voyage(screen, pygame.time.get_ticks())
            pygame.display.flip()
            return
        if self.forest is None or self.player is None:
            screen.fill(config.COLORS["forest_green"])
            pygame.display.flip()
            return
        time_ms = pygame.time.get_ticks()
        self._draw_world(screen, time_ms)
        # The day/night veil and the gloom of a downpour sit over the world and
        # under the furniture.  A player standing in a dark wood still needs to
        # be able to read their score, and a sky that darkened the menus too would
        # turn every island into the same dim room.
        if self.weather is not None:
            self.weather.draw_veil(screen)
        self._draw_hud(screen)
        if state == game_state.GameStateEnum.PAUSED:
            self._draw_pause_overlay(screen)
        elif state == game_state.GameStateEnum.GAME_OVER:
            self._draw_victory_overlay(screen)
        pygame.display.flip()

    def _draw_world(self, screen, time_ms: int) -> None:
        """
        Draw terrain, creatures and the hero, bottom-up for correct overlaps.

        Concealed creatures go under the scenery (they are meant to be spotted
        by eye), the hero and the creatures in plain sight are interleaved with
        the trees by the height of their feet.

        @param screen: Destination surface
        @param time_ms: Clock value driving the water and hint animations
        """
        camera = self.camera
        sky = self.weather
        self.forest.draw_ground(screen, camera, time_ms)
        self.forest.draw_bridge_decks(screen, camera)
        # Snow lies on the grass before anything is stood on it, and the drifts
        # are pulled out of the visible slice of ground rather than a stored
        # list, so panning back to a clearing shows the same white that was
        # there when the hero last walked through it.
        if sky is not None:
            sky.draw_ground_cover(screen, camera)
        if self.manager is not None:
            self.manager.draw_hidden(screen, camera)
        hero_box = self.player.rect
        layers = [(obj.sprite_rect.bottom, 0, obj, None)
                  for obj in self.forest.objects
                  if obj.kind in forest.SOLID_KINDS
                  and (camera is None or camera.visible(obj.sprite_rect))]
        layers.append((hero_box.bottom, 1, None, None))
        for critter in (self.manager.creatures if self.manager else []):
            if critter.hiding or critter.state == creature.GONE:
                continue
            if camera is not None and not camera.visible(critter.rect):
                continue
            layers.append((critter.rect.bottom, 2, None, critter))
        layers.sort(key=lambda entry: (entry[0], entry[1]))
        for _bottom, _order, obj, critter in layers:
            if obj is not None:
                obj.draw(screen, camera)
                # The white on a roof or a canopy belongs to the thing it landed
                # on, so it is painted the instant that thing is - which puts it
                # under whatever stands in front, and stops a cap on a far tree
                # from being drawn over a nearer one.
                if sky is not None:
                    sky.draw_cap(screen, camera, obj)
            elif critter is not None:
                critter.draw(screen, camera)
            else:
                self.player.draw(screen, camera)
        # The rope goes over everyone it is flying past: it is in the air, and
        # the player has to be able to follow where the loop has got to.
        self.lasso.draw(screen, camera, time_ms)
        if self.manager is not None:
            self.manager.draw_hints(screen, camera, time_ms, self.player)
        anchor = (camera.to_screen(hero_box) if camera is not None else hero_box)
        self.player.draw_notifications(screen, anchor)
        # Rain and snow fall in front of the whole world.  Nothing on this island
        # has a roof it can shelter under and be expected to stay dry behind, and
        # precipitation drawn between the trees would read as more scenery rather
        # than as weather.
        if sky is not None:
            sky.draw_precipitation(screen, camera)

    # -- heads-up display -------------------------------------------------------
    def _draw_hud(self, screen) -> None:
        """
        Paint the discovery badges, the sensory hint and the toast message.

        Once the search is over the hint gives way to the way off: the distance
        and bearing of the vessel, and an arrow pinned to the rim of the view
        pointing at it.  Being told the harbour is four hundred paces north-east
        is only useful if the player can tell which way north-east is.

        @param screen: Destination surface
        """
        width, height = self.screen_size
        found = self.manager.get_found_creatures() if self.manager else 0
        total = self.manager.get_spawned_creatures() if self.manager else 0
        score = self.manager.get_score() if self.manager else 0
        left = sprites.create_hud_badge(self.HUD_BADGE_SIZE, "Creatures found",
                                        "%d / %d" % (found, total), "creature")
        screen.blit(left, (12, 12))
        right = sprites.create_hud_badge(self.HUD_BADGE_SIZE, "Score",
                                         str(score), "star")
        screen.blit(right, (width - right.get_width() - 12, 12))
        island = self._labelled_text("island", config.ISLAND_LABEL_FORMAT
                                     % (self.island,), 17, "ui_text_dim")
        screen.blit(island, (width - island.get_width() - 12,
                             12 + right.get_height() + 4))
        if self.weather is not None:
            # The sky earns a line because it changes how the island is read:
            # snow on the ground hides the shape you are looking for, rain puts a
            # hiss in place of a rustle, and dusk costs you the far half of the
            # view.  Both halves of this line change a handful of times an
            # island, so the text cache is not thrashed by drawing it.
            sky = self.weather
            sky_line = "%s - %s" % (sky.condition, sky.daylight_label())
            surface = self._labelled_text("weather", sky_line, 16, "ui_text_dim")
            screen.blit(surface, (width - surface.get_width() - 12,
                                  12 + right.get_height() + 4
                                  + island.get_height() + 2))
        y = 12 + left.get_height() + 6
        hint_line = str(self.hint.get("text") or "") if self.hint else ""
        if hint_line and self.hint.get("checkable"):
            hint_line += "  [press %s]" % input_manager.display_key_name(
                self.input.binding_for('check'))
        if hint_line:
            surface = self._labelled_text("hint", hint_line, 19, "gold")
            screen.blit(surface, (12, y))
            y += surface.get_height() + 4
        if self.won and not self.at_vessel():
            surface = self._labelled_text("wayfind", self.wayfinding_text(), 19,
                                          "gold")
            screen.blit(surface, (12, y))
        if self.message:
            surface = self._labelled_text("toast", self.message, 22, "gold")
            screen.blit(surface, ((width - surface.get_width()) // 2,
                                  height - surface.get_height() - 58))
        surface = self._labelled_text("controls", self.controls_summary(), 17,
                                      "ui_text_dim")
        screen.blit(surface, (12, height - surface.get_height() - 8))
        self._draw_vessel_prompt(screen)
        if self.won:
            self._draw_vessel_marker(screen)

    def _draw_vessel_prompt(self, screen) -> None:
        """
        Float the boarding prompt over the gangway while the hero stands on it.

        The prompt belongs in the world and not on the HUD because the thing it
        refers to - a jetty, an aeroplane - is somewhere in the world, and a player
        reading it should be able to see what they are being asked to climb into.

        @param screen: Destination surface
        """
        gone = self.departure()
        if gone is None or self.camera is None or not self.at_vessel():
            return
        text = config.BOARD_PROMPT_TEXT % (
            gone.board_word, gone.vessel_name,
            input_manager.display_key_name(self.input.binding_for('check')))
        surface = self._text(text, 20, "gold")
        anchor = self.camera.to_screen(self._board_box(gone))
        # The prompt is centred on the gangway, and a gangway can be at the edge of
        # the world - a jetty is, by definition, out where the land runs out.  A
        # centred caption that hangs off the side of the window is not a prompt, so
        # it is pulled back inside it and simply stops pointing at the exact middle.
        left = anchor.centerx - surface.get_width() // 2
        left = max(6, min(self.screen_size[0] - surface.get_width() - 6, left))
        top = anchor.bottom - surface.get_height() - 34
        top = max(6, min(self.screen_size[1] - surface.get_height() - 6, top))
        screen.blit(surface, (left, top))

    def _draw_vessel_marker(self, screen) -> None:
        """
        Point at the vessel from the rim of the view, with the distance on it.

        Drawn while the search is over and only while the hero is not standing at
        the vessel, because once they are close enough to board, the prompt says
        everything an arrow could.

        @param screen: Destination surface
        """
        gone = self.departure()
        if gone is None or self.camera is None or self.player is None:
            return
        board = self._board_box(gone)
        if gone.near(self.player.rect.center):
            return
        dx = float(board.centerx) - self.player.rect.centerx
        dy = float(board.centery) - self.player.rect.centery
        length = math.hypot(dx, dy) or 1.0
        ux, uy = dx / length, dy / length
        width, height = self.screen_size
        margin = 54
        if self.camera.visible(board):
            spot = self.camera.to_screen(board)
            point = (spot.centerx, max(margin, spot.top - 26))
        else:
            span = min((width // 2 - margin) / abs(ux) if abs(ux) > 1e-6 else 1e9,
                       (height // 2 - margin) / abs(uy) if abs(uy) > 1e-6 else 1e9)
            point = (int(width // 2 + ux * span), int(height // 2 + uy * span))
        arrow = pygame.transform.rotate(self._arrow_surface(),
                                        -math.degrees(math.atan2(uy, ux)))
        rect = arrow.get_rect(center=point)
        screen.blit(arrow, rect)
        label = self._text("%d paces" % int(round(length)), 17, "gold")
        screen.blit(label, (rect.centerx - label.get_width() // 2,
                            rect.bottom + 2))

    @staticmethod
    def _arrow_surface():
        """
        A plain gold chevron pointing east, ready to be turned to any bearing.

        @returns Surface of the unrotated arrow
        """
        side = 15
        arrow = pygame.Surface((side * 2, side * 2), pygame.SRCALPHA)
        pygame.draw.polygon(arrow, config.COLORS["shadow"],
                            [(side * 2, side), (2, 1), (side, side),
                             (2, side * 2 - 1)])
        pygame.draw.polygon(arrow, config.COLORS["gold"],
                            [(side * 2 - 3, side), (6, 5), (side + 1, side),
                             (6, side * 2 - 5)])
        return arrow

    @staticmethod
    def _board_box(gone) -> pygame.Rect:
        """
        A two pixel box sitting on the gangway, for the camera to project.

        @param gone: The :class:`forest.Departure` being pointed at
        @returns :class:`pygame.Rect` centred on the gangway point
        """
        return pygame.Rect(int(gone.board_point[0]) - 1,
                           int(gone.board_point[1]) - 1, 2, 2)

    def controls_summary(self) -> str:
        """
        One-line reminder of the current key bindings, shown above the grass.

        @returns Text such as
            ``"WASD/arrows move  -  Space look or lasso  -  Esc pause"``
        """
        move_keys = "/".join(input_manager.display_key_name(
            self.input.binding_for(action)) for action in config.MOVEMENT_ACTIONS)
        named = input_manager.display_key_name
        return "%s move  -  %s look or lasso  -  %s pause" % (
            move_keys, named(self.input.binding_for('check')),
            named(self.input.binding_for('pause')))

    # -- overlays ---------------------------------------------------------------
    def _overlay_panel(self, key: str, size, title: str,
                       title_size: int = 34):
        """
        Fetch (or build) a cached overlay card.

        @param key: Cache identity of the card
        @param size: ``(w, h)`` of the card
        @param title: Caption painted at the top of the card
        @param title_size: Height of the caption glyphs
        @returns Surface containing the painted panel
        """
        signature = (tuple(size), title, int(title_size))
        if self._overlay_panels.get(key + "_sig") != signature:
            self._overlay_panels[key] = sprites.create_ui_panel(size, title,
                                                               18, title_size)
            self._overlay_panels[key + "_sig"] = signature
        return self._overlay_panels[key]

    #: Pixels between stacked buttons on an overlay card.
    OVERLAY_BUTTON_GAP = 12
    #: Pixels between the lines of an overlay card's body text.
    OVERLAY_LINE_GAP = 6

    @classmethod
    def _overlay_chrome(cls, buttons, title_size: int = 34,
                        button_height: int = 44) -> int:
        """
        What an overlay card spends on everything except its body text.

        The card is sized from this figure, and anything that has to fit a body
        inside the card has to be measured against the same one. The two
        agreeing is what stops a long roster from pushing the card's own buttons
        past its lower edge, where they would sit out on the grass unreachable.

        @param buttons: Buttons the overlay offers
        @param title_size: Height of the caption glyphs
        @param button_height: Height of each button plate
        @returns Pixels of card given to the caption, the spacing and the buttons
        """
        return int(title_size + 46
                   + (button_height + cls.OVERLAY_BUTTON_GAP) * len(buttons)
                   + 26)

    def _layout_overlay(self, buttons, lines, title_size: int = 34,
                        button_height: int = 44) -> pygame.Rect:
        """
        Size the overlay card and stack its buttons inside it.

        @param buttons: Buttons the overlay offers
        @param lines: Body text surfaces drawn under the caption
        @param title_size: Height of the caption glyphs
        @param button_height: Height of each button plate
        @returns The card's rect in screen coordinates
        """
        width, height = self.screen_size
        button_width = int(max(240, min(330, width * 0.34)))
        gap = self.OVERLAY_BUTTON_GAP
        body_height = sum(surface.get_height() + self.OVERLAY_LINE_GAP
                          for surface in lines)
        card_width = int(max(button_width + 90, min(width - 40, 480)))
        card_height = int(min(height - 20,
                              self._overlay_chrome(buttons, title_size,
                                                   button_height)
                              + body_height))
        panel_rect = pygame.Rect((width - card_width) // 2,
                                 (height - card_height) // 2,
                                 card_width, card_height)
        # The buttons hang off the bottom of the card rather than trailing the
        # body. When the card is short enough to be the height it wanted, the
        # two land in the same place; when the window is too short for the body
        # the card is clamped, and only hanging off the bottom keeps every
        # button inside it. A control drawn past the edge of the card is a
        # control nobody can click, and on the victory card that is the one
        # button that starts the next island.
        top = (panel_rect.bottom
               - (button_height + gap) * len(buttons) - 12)
        left = panel_rect.centerx - button_width // 2
        for button in buttons:
            button.place(left, top, (button_width, button_height))
            top += button_height + gap
        return panel_rect

    def _draw_overlay(self, screen, key: str, title: str, lines: list,
                      buttons: list, title_size: int = 34) -> None:
        """
        Dim the world, then paint a card of body text and stacked buttons.

        @param screen: Destination surface
        @param key: Cache identity of the card
        @param title: Caption painted at the top
        @param lines: Pre-rendered body surfaces, top to bottom
        @param buttons: Buttons offered by the overlay
        @param title_size: Height of the caption glyphs
        """
        width, height = self.screen_size
        panel_rect = self._layout_overlay(buttons, lines, title_size)
        veil = pygame.Surface((width, height), pygame.SRCALPHA)
        veil.fill((10, 14, 10, 165))
        screen.blit(veil, (0, 0))
        screen.blit(self._overlay_panel(key, panel_rect.size, title,
                                        title_size), panel_rect)
        # The body is painted from the top of the card and the buttons hang from
        # the bottom, so on a window too short for both they meet in the middle.
        # The lines that would run into a button are left unpainted rather than
        # painted over a control the player still has to be able to reach.
        ceiling = min((button.rect.top for button in buttons),
                      default=panel_rect.bottom)
        y = panel_rect.top + title_size + 34
        for surface in lines:
            if y + surface.get_height() > ceiling:
                break
            screen.blit(surface, (panel_rect.centerx - surface.get_width() // 2,
                                  y))
            y += surface.get_height() + self.OVERLAY_LINE_GAP
        pointer = pygame.mouse.get_pos()
        pressed = menu.pointer_pressed()
        hovered = self._button_at(buttons, pointer)
        if hovered and hovered != self._overlay_hover:
            self._overlay_hover = hovered
            self.play_sfx_hover()
        for button in buttons:
            button.draw(screen, pointer, pressed)

    # -- the crossing -----------------------------------------------------------
    def _draw_voyage(self, screen, time_ms: int) -> None:
        """
        Paint the crossing: an empty sea, the vessel, land growing ahead.

        The island being sailed to is drawn as a smudge on the horizon that
        thickens as the frames run out, sized by the *area* the new island will
        have rather than by its width or height alone - a five percent island is
        a ten percent bigger place to walk, and the horizon should say so.

        The vessel that carries the hero is the one they walked up to, so an
        island left by air is crossed by a plane climbing over its own wake of
        cloud rather than by a boat that never left the harbour.

        @param screen: Destination surface
        @param time_ms: Milliseconds since pygame started, for the swell
        """
        width, height = self.screen_size
        frames = max(1.0, float(config.VOYAGE_FRAMES))
        ratio = min(1.0, max(0.0, self.voyage_frame / frames))
        horizon = max(24, int(height * 0.42))
        screen.blit(sprites.create_gradient_background(
            (width, horizon), config.COLORS['sky_blue'],
            config.COLORS['ocean_shallow'], vignette=False), (0, 0))
        self._draw_voyage_clouds(screen, width, horizon, time_ms)
        self._draw_distant_island(screen, width, horizon, ratio)
        screen.blit(sprites.create_gradient_background(
            (width, height - horizon + 1), config.COLORS['ocean_mid'],
            config.COLORS['ocean_deep'], vignette=False), (0, horizon))
        if self._voyage_kind == "airfield":
            self._draw_voyage_plane(screen, width, horizon, time_ms)
        else:
            self._draw_voyage_boat(screen, width, height, horizon, time_ms)
        self._draw_voyage_text(screen, width, height, horizon, ratio)

    def _draw_voyage_boat(self, screen, width: int, height: int, horizon: int,
                          time_ms: int) -> None:
        """
        Run the boat across the swell with a wake fanning out behind it.

        @param screen: Destination surface
        @param width: Window width in pixels
        @param height: Window height in pixels
        @param horizon: Y coordinate of the horizon line
        @param time_ms: Milliseconds since pygame started
        """
        boat_y = horizon + (height - horizon) // 2
        boat = sprites.create_boat_sprite(config.BOAT_SIZE,
                                          int(time_ms // 220) % 4)
        boat_x = width // 2 - boat.get_width() // 2 + int(
            round(math.sin(time_ms / 900.0) * 6))
        self._draw_wake(screen, boat_x, boat_y, boat.get_width(), time_ms)
        screen.blit(boat, (boat_x, boat_y - boat.get_height() // 2))

    def _draw_voyage_plane(self, screen, width: int, horizon: int,
                           time_ms: int) -> None:
        """
        Fly the plane over the water, climbing as the new island grows nearer.

        The plane gains height across the crossing and trails puff after puff of
        condensation where a boat would leave foam, so the two crossings read as
        two different journeys even though the horizon underneath them is the same
        piece of sea.

        @param screen: Destination surface
        @param width: Window width in pixels
        @param horizon: Y coordinate of the horizon line
        @param time_ms: Milliseconds since pygame started
        """
        frames = max(1.0, float(config.VOYAGE_FRAMES))
        ratio = min(1.0, max(0.0, self.voyage_frame / frames))
        plane = sprites.create_plane_sprite(config.PLANE_SIZE,
                                           int(time_ms // 260) % 4)
        span = max(60, int(width * 0.16))
        x = int(width * 0.18 + span * ratio * 2.2)
        y = int(horizon * (0.86 - 0.34 * ratio)
                + math.sin(time_ms / 620.0) * 5)
        for puff in range(7):
            trail_x = x - plane.get_width() // 2 - puff * 26
            if trail_x < -30:
                continue
            size = max(4, 16 - puff * 2)
            pygame.draw.ellipse(screen, config.COLORS['cloud_white'],
                                (trail_x, y + puff - size // 2, size * 2, size))
        screen.blit(plane, (x - plane.get_width() // 2,
                            y - plane.get_height() // 2))

    def _draw_voyage_clouds(self, screen, width: int, horizon: int,
                            time_ms: int) -> None:
        """
        Drift three soft clouds across the sky above the horizon.

        @param screen: Destination surface
        @param width: Window width in pixels
        @param horizon: Y coordinate of the horizon line
        @param time_ms: Milliseconds since pygame started
        """
        cloud = config.COLORS['cloud_white']
        for index in range(3):
            span = width + 160
            x = ((index * span // 3 + time_ms // (34 + index * 9)) % span) - 80
            y = max(6, horizon // 5 + index * horizon // 7)
            for puff in range(3):
                size = max(8, horizon // 4) - puff * 2
                pygame.draw.ellipse(
                    screen, cloud,
                    (x + puff * size // 2, y - size // 4 + (puff % 2) * 3,
                     size * 2, size))

    def _draw_distant_island(self, screen, width: int, horizon: int,
                             ratio: float) -> None:
        """
        Draw the island being approached, growing out of the horizon.

        @param screen: Destination surface
        @param width: Window width in pixels
        @param horizon: Y coordinate of the horizon line
        @param ratio: How far through the crossing the boat is, 0.0 to 1.0
        """
        wanted = self._next_size or self.next_island_size()
        current = ((self.forest.width, self.forest.height) if self.forest
                   else (config.FOREST_WIDTH, config.FOREST_HEIGHT))
        scale = 1.0
        if current[0] > 0 and current[1] > 0:
            scale = math.sqrt((wanted[0] * wanted[1])
                              / float(current[0] * current[1]))
        span = int(width * (0.08 + 0.40 * ratio) * max(1.0, min(2.0, scale)))
        rise = max(3, span // 6)
        mound = pygame.Rect(width // 2 - span // 2, horizon - rise, span,
                            rise * 2)
        pygame.draw.ellipse(screen, config.COLORS['canopy_dark'], mound)
        pygame.draw.ellipse(screen, config.COLORS['cliff_top'],
                            (mound.x + span // 7, mound.y + rise // 2,
                             max(2, span * 5 // 7), max(2, rise)))
        if ratio > 0.4:
            # The beach comes into view long before the trees do: it is the pale
            # line of a shore, and the eye reads it as "land, that way".
            pygame.draw.rect(screen, config.COLORS['sand_light'],
                             (mound.x + span // 12, horizon - 3,
                              max(2, span * 5 // 6), 4))

    def _draw_wake(self, screen, boat_x: int, boat_y: int, boat_width: int,
                   time_ms: int) -> None:
        """
        Trail foam astern of the boat so the sea looks like it is moving.

        @param screen: Destination surface
        @param boat_x: X coordinate of the boat's left edge
        @param boat_y: Y coordinate of the boat's waterline
        @param boat_width: Width of the boat sprite in pixels
        @param time_ms: Milliseconds since pygame started
        """
        foam = config.COLORS['ocean_foam']
        for index in range(6):
            drift = (time_ms // 9 + index * 41) % (boat_width * 3)
            x = boat_x - drift
            if x < -40:
                continue
            size = max(2, 10 - index)
            pygame.draw.ellipse(screen, foam,
                                (x, boat_y + index * 2 - 2, size * 3,
                                 max(2, size)))

    def _voyage_caption(self) -> tuple:
        """
        The crossing's own title and subtitle, worded for the vessel in use.

        @returns ``(title, body)`` text pair
        """
        if self._voyage_kind == "airfield":
            return (config.FLIGHT_TITLE_TEXT, config.FLIGHT_BODY_TEXT)
        return (config.VOYAGE_TITLE_TEXT, config.VOYAGE_BODY_TEXT)

    def _draw_voyage_text(self, screen, width: int, height: int, horizon: int,
                          ratio: float) -> None:
        """
        Caption the crossing and show how much of it is left.

        @param screen: Destination surface
        @param width: Window width in pixels
        @param height: Window height in pixels
        @param horizon: Y coordinate of the horizon line
        @param ratio: How far through the crossing the boat is, 0.0 to 1.0
        """
        wanted = self._next_size or self.next_island_size()
        title_text, body_text = self._voyage_caption()
        title = self._labelled_text("voyage_title", title_text, 30)
        title_y = max(8, horizon // 2 - title.get_height())
        screen.blit(title, ((width - title.get_width()) // 2, title_y))
        body = self._labelled_text(
            "voyage_body",
            "%s  -  Island %d: %d x %d" % (body_text, self.island + 1,
                                           wanted[0], wanted[1]),
            20, "ui_text_dim")
        screen.blit(body, ((width - body.get_width()) // 2,
                           title_y + title.get_height() + 6))
        bar = pygame.Rect(0, 0, max(80, int(width * 0.4)), 8)
        bar.center = (width // 2, height - 52)
        pygame.draw.rect(screen, config.COLORS['ocean_deep'], bar,
                         border_radius=4)
        pygame.draw.rect(screen, config.COLORS['ocean_shallow'], bar, 1,
                         border_radius=4)
        filled = bar.copy()
        filled.width = max(6, int(bar.width * ratio))
        pygame.draw.rect(screen, config.COLORS['gold'], filled, border_radius=4)
        hint = self._labelled_text("voyage_hint", "Press any key to land", 18,
                                   "gold")
        screen.blit(hint, ((width - hint.get_width()) // 2,
                           height - hint.get_height() - 16))

    def _draw_pause_overlay(self, screen) -> None:
        """
        Show the pause card on top of the frozen forest.

        @param screen: Destination surface
        """
        lines = [self._text("The forest is holding its breath", 20,
                            "ui_text_dim")]
        if self.hint and self.hint.get("text"):
            lines.append(self._text(self.hint.get("text"), 18, "gold"))
        self._draw_overlay(screen, "pause",
                           game_state.GameStateEnum.LABELS[
                               game_state.GameStateEnum.PAUSED], lines,
                           self.pause_buttons)

    def _win_button_specs(self) -> tuple:
        """
        The victory card's buttons, the first labelled for the way off this island.

        "Go to the harbour" and "Go to the airfield" are two different sentences
        about two different islands, and a caption that promised a boat and
        delivered a plane is a small lie told by the only button on the card.

        @returns ``(action, caption)`` pairs in draw order
        """
        return ((menu.ACTION_RETURN,
                 config.RETURN_BUTTON_TEXT % (self.site_name(),)),
                ) + self.WIN_EXTRA_BUTTONS

    def _sync_win_buttons(self) -> None:
        """
        Keep the victory row's captions in step with the island just finished.

        The row is built once at start-up, but which vessel is waiting on the
        shore is a fact about the island that was just searched, so the row is
        rebuilt whenever the caption changes.  Rebuilding rather than relabelling
        matters: a caption is baked into the surface it is drawn from, and a
        button that is not drawn but still hit-tests is a trap for the next click.
        """
        wanted = self._win_button_specs()
        if [(button.action, button.label) for button in self.win_buttons] \
                != list(wanted):
            self.win_buttons = menu.make_button_row(wanted, kind="option")

    def _roster_rows(self, names) -> list:
        """
        One row per species, its portrait standing beside its own name.

        The species keep the order they were found in, because that is the order
        the player remembers meeting them in; a sorted list would be tidier and
        tell them nothing at all.

        @param names: Species names, repeats included, in the order they were found
        @returns One surface per distinct species, portrait first then caption
        """
        counts = []
        for name in names:
            for index, entry in enumerate(counts):
                if entry[0] == name:
                    counts[index] = (entry[0], entry[1] + 1)
                    break
            else:
                counts.append((name, 1))
        rows = []
        side = int(config.ROSTER_PORTRAIT_SIZE)
        for species, seen in counts:
            caption = "%s x%d" % (species, seen) if seen > 1 else str(species)
            text = self._text(caption, 19, "ui_text")
            portrait = sprites.create_creature_sprite(species, 0, (side, side))
            row = pygame.Surface((side + 12 + text.get_width(),
                                  max(side, text.get_height())), pygame.SRCALPHA)
            row.blit(portrait, (0, (row.get_height() - side) // 2))
            row.blit(text, (side + 12,
                            (row.get_height() - text.get_height()) // 2))
            rows.append(row)
        return rows

    def _fitted_roster(self, names, header_lines) -> list:
        """
        The roster rows that fit on the victory card, the rest counted off.

        One row per species with its own portrait beside it is the nicest way to
        remember an island, and the worst case is a row for every species the
        island can spawn - which on a short window is taller than the window.
        A card taller than the screen pushes its own buttons below its edge and
        off the bottom, and a victory card whose buttons cannot be clicked is a
        dead end. So the rows are taken until the card is full, and whatever is
        left over is counted on a single line instead.

        @param names: Species names, repeats included, in the order they were found
        @param header_lines: The card's lines above the roster, already rendered
        @returns Roster surfaces, ending in a tally when rows had to be dropped
        """
        rows = self._roster_rows(names)
        line_gap = self.OVERLAY_LINE_GAP
        # The card closes with the line naming the vessel, which has to fit as
        # well; and a row that does not fit is replaced by a tally line, so room
        # is held back for that extra line whether or not anything is dropped.
        closing = self._text(config.DEPARTURE_READY_TEXT
                             % (self.vessel_name(), self.site_name(), 0),
                             18, "gold").get_height()
        tally = self._text(config.WIN_ROSTER_MORE_TEXT % (0,), 18,
                           "ui_text_dim").get_height()
        room = (self.screen_size[1] - 20
                - self._overlay_chrome(self.win_buttons)
                - sum(surface.get_height() + line_gap
                      for surface in header_lines)
                - closing - tally - 2 * line_gap)
        used, kept = 0, []
        for row in rows:
            if used + row.get_height() + line_gap > max(0, room):
                break
            kept.append(row)
            used += row.get_height() + line_gap
        if len(kept) == len(rows):
            return kept
        return kept + [self._text(config.WIN_ROSTER_MORE_TEXT
                                  % (len(rows) - len(kept),), 18,
                                  "ui_text_dim")]

    def _draw_victory_overlay(self, screen) -> None:
        """
        Show the victory card: the island's roster, each species with its portrait.

        The card used to carry the button that grew the next island. It no longer
        sends anyone anywhere - it reports what was found, in the order it was
        found, with each creature's own face beside its name so the list is a
        memory of the search rather than a receipt, and then it points at the
        vessel the hero now has to walk to.

        @param screen: Destination surface
        """
        self._sync_win_buttons()
        manager = self.manager
        found = manager.get_found_creatures() if manager else 0
        total = manager.get_spawned_creatures() if manager else 0
        score = manager.get_score() if manager else 0
        lines = [self._text(config.WIN_BODY_TEXT, 22, "gold"),
                 self._text("Creatures found: %d of %d  -  Score: %d"
                            % (found, total, score), 19),
                 self._text(config.WIN_ROSTER_TEXT, 18, "ui_text_dim")]
        lines.extend(self._fitted_roster(
            manager.found_names() if manager else [], lines))
        lines.append(self._text(config.DEPARTURE_READY_TEXT
                                % (self.vessel_name(), self.site_name(), found),
                                18, "gold"))
        self._draw_overlay(screen, "victory", config.WIN_TITLE_TEXT, lines,
                           self.win_buttons)

    # -- main loop --------------------------------------------------------------
    def step(self, delta_ms: int = 17) -> bool:
        """
        Run exactly one frame: events, simulation, render. Used by the tests.

        @param delta_ms: Milliseconds to hand the simulation for this frame
        @returns False when the application should stop
        """
        self.last_delta_ms = int(delta_ms)
        self.frame_count += 1
        if not self.handle_events():
            return False
        self.update_state(self.tick_delta(delta_ms))
        self.render_frame(self.screen)
        return True

    def run(self) -> int:
        """
        Enter the main loop until the player quits or the frame budget is spent.

        @returns Process exit code: 0 after a clean exit, 130 on Ctrl+C
        """
        self.running = True
        self._sync_music(True)
        self.log.info("Entering the main loop at %d fps in %s", config.FPS,
                      self.screen_size)
        try:
            while self.running:
                delta_ms = self.clock.tick(config.FPS)
                if not self.step(max(1, int(delta_ms))):
                    self.running = False
                    break
                if self.max_frames and self.frame_count >= self.max_frames:
                    self.log.info("Frame budget of %d exhausted", self.max_frames)
                    break
        except KeyboardInterrupt:  # pragma: no cover - interactive only
            self.log.info("Interrupted by the keyboard")
            self.shutdown()
            return 130
        self.shutdown()
        return 0

    def shutdown(self) -> None:
        """Stop the soundtrack, close the window and release pygame."""
        try:
            self.sound.shutdown()
        except Exception as exc:  # pragma: no cover - shutdown must not raise
            self.log.debug("Audio shutdown reported %s", exc)
        try:
            pygame.display.quit()
        except pygame.error as exc:  # pragma: no cover - display already gone
            self.log.debug("Display shutdown reported %s", exc)
        pygame.quit()
        self.log.info("Closed down after %d frame(s)", self.frame_count)

    def status(self) -> dict:
        """
        Snapshot of the running application, handy in logs and in tests.

        @returns Dict describing the state, seed, progress and audio
        """
        return {"state": self.state.current_state,
                "seed": self.seed,
                "runs": self.runs,
                "island": self.island,
                "frames": self.frame_count,
                "window": self.screen_size,
                "fullscreen": self.fullscreen,
                "found": (self.manager.get_found_creatures() if self.manager
                          else 0),
                "total": (self.manager.get_spawned_creatures() if self.manager
                          else 0),
                "score": self.manager.get_score() if self.manager else 0,
                "hero": self.player.status() if self.player else None,
                "hint": (self.hint or {}).get("text"),
                "audio": self.sound.status()}

    def __repr__(self):
        """Debug representation showing the state, seed and window size."""
        return "<GameApp %s seed=%s window=%s>" % (self.state.current_state,
                                                   self.seed, self.screen_size)


def build_settings(arguments) -> settings_module.GameSettings:
    """
    Take the stored settings and overlay anything given on the command line.

    Command line values apply to the live session only; the file on disk keeps
    whatever the player chose in the options screen.

    @param arguments: Parsed :func:`argparse` namespace (or None)
    @returns Ready-to-use :class:`settings.GameSettings`
    """
    store = settings_module.load_settings()
    if arguments is None:
        return store
    log = logging_config.get_logger("app")
    overrides = {"resolution_label": getattr(arguments, "resolution", None),
                 "creature_count": getattr(arguments, "creatures", None),
                 "difficulty": getattr(arguments, "difficulty", None),
                 "spawn_rate": getattr(arguments, "spawn_rate", None),
                 "music_volume": getattr(arguments, "music_volume", None),
                 "sfx_volume": getattr(arguments, "sfx_volume", None)}
    fullscreen = getattr(arguments, "fullscreen", None)
    if fullscreen is not None:
        overrides["fullscreen"] = bool(fullscreen)
        if fullscreen:
            overrides["resolution_label"] = config.FULLSCREEN_LABEL
    for key, value in overrides.items():
        if value is None:
            continue
        if not store.set(key, value):
            log.warning("Ignored command line %s=%r", key, value)
    if getattr(arguments, "mute", False):
        store.set("muted", True)
    return store


def parse_args(argv=None) -> argparse.Namespace:
    """
    Parse the command line the game boots from.

    @param argv: Argument list, defaulting to the process arguments
    @returns Parsed namespace
    """
    parser = argparse.ArgumentParser(
        prog="python -m src.main",
        description="Whimsical Forest - explore a hand-lit procedural forest "
                    "and find every creature hiding in it.")
    parser.add_argument("--seed", type=int, default=None,
                        help="regrow this forest for the session")
    parser.add_argument("--fixed-seed", dest="fixed_seed", action="store_true",
                        help="keep replaying this forest every launch")
    parser.add_argument("--resolution", default=None, metavar="WIDTHxHEIGHT",
                        help="window size, e.g. 1280x720, or \"Fullscreen\"")
    display = parser.add_mutually_exclusive_group()
    display.add_argument("--fullscreen", dest="fullscreen", action="store_true",
                         default=None, help="open borderless fullscreen")
    display.add_argument("--windowed", dest="fullscreen", action="store_false",
                         help="force a windowed display")
    parser.add_argument("--creatures", type=int, default=None,
                        help="creatures hidden per run (%d-%d)"
                             % (config.MIN_CREATURE_COUNT,
                                config.MAX_CREATURE_COUNT))
    parser.add_argument("--difficulty", choices=list(config.DIFFICULTIES),
                        default=None,
                        help="how often creatures change nook")
    parser.add_argument("--spawn-rate", dest="spawn_rate",
                        choices=sorted(config.CREATURE_SPAWN_RATES),
                        default=None, help="how quickly creatures roam")
    parser.add_argument("--music-volume", dest="music_volume", type=float,
                        default=None, help="music level, 0.0 - 1.0")
    parser.add_argument("--sfx-volume", dest="sfx_volume", type=float,
                        default=None, help="effect level, 0.0 - 1.0")
    parser.add_argument("--mute", action="store_true",
                        help="start with the audio silenced")
    parser.add_argument("--frames", type=int, default=None,
                        help="render this many frames then exit (self-test)")
    parser.add_argument("--auto-start", dest="auto_start", action="store_true",
                        help="skip the main menu and start exploring")
    parser.add_argument("--no-audio", dest="audio", action="store_false",
                        help="start without touching the sound device")
    parser.add_argument("--regenerate-audio", dest="regenerate_audio",
                        action="store_true",
                        help="re-render every procedural asset before playing")
    parser.add_argument("--assets-only", dest="assets_only", action="store_true",
                        help="render the audio assets and exit")
    parser.add_argument("--log-level", choices=list(LOG_LEVEL_CHOICES),
                        default=None, help="override the logging level")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    """
    Entry point: parse arguments, boot the application and run the main loop.

    @param argv: Argument list, defaulting to the process arguments
    @returns Process exit code
    """
    arguments = parse_args(argv)
    if arguments.log_level:
        logging_config.configure_logging(arguments.log_level, config.LOG_FILE)
    log = logging_config.get_logger("app")
    if arguments.assets_only or arguments.regenerate_audio:
        ready = audio_generator.generate_all(
            force=bool(arguments.regenerate_audio))
        log.info("Rendered %d procedural asset(s)", len(ready))
        if arguments.assets_only:
            return 0
    store = build_settings(arguments)
    seed = arguments.seed
    if arguments.fixed_seed:
        seed = store.resolve_seed() if seed is None else int(seed)
        store.set("seed", seed)
        store.save()
        log.info("Locked to forest seed %d for this install", seed)
    try:
        app = GameApp(settings_obj=store, seed=seed,
                      fullscreen=arguments.fullscreen, audio=arguments.audio,
                      max_frames=arguments.frames,
                      auto_start=arguments.auto_start)
    except (pygame.error, OSError, ValueError) as exc:
        log.critical("Could not start the game: %s", exc)
        return 1
    if seed is not None or arguments.fixed_seed:
        app.seed_override = app.seed
    try:
        return app.run()
    except Exception:  # pragma: no cover - last resort crash reporter
        logging_config.log_exception(log, "The game stopped unexpectedly")
        app.shutdown()
        return 1
