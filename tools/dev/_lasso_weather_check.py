"""Check the rope, the sky and the winged creatures against the real game.

Run with ``python tools/dev/_lasso_weather_check.py``.  Where the other dev
checks look at one module on its own, this one boots the actual application on
the dummy SDL drivers and asks the questions that only come true once the pieces
are bolted to the running game:

* the round grows a sky and hands the hero a rope, and the controls line names
  the key that throws it,
* pressing the lasso key sends the loop out, and a loop thrown over a hidden
  creature turns it up and banks its points,
* a creature that has beaten the hero into the air is still catchable, which is
  the entire reason the rope exists,
* the flush radius is shorter than the reach of the rope, so a startled flyer
  cannot escape a player who reacts in time,
* rain lands on the real island's roofs and canopies,
* snow lays down, holds once the cloud has passed, and then gives way,
* the day turns over and the dark actually darkens the picture,
* a whole frame paints with all of it switched on at once.

The player's real ``settings.json`` is never touched.  Exit code 0 means the
rope and the weather work in the game rather than only inside their own modules.
"""
import os
import sys
import tempfile

os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), "src")
sys.path.insert(0, SRC)

import pygame  # noqa: E402
import config  # noqa: E402
import creature as creature_module  # noqa: E402
import game_state  # noqa: E402
import input_manager as input_module  # noqa: E402
import lasso as lasso_module  # noqa: E402
import settings as settings_module  # noqa: E402
import app_core  # noqa: E402

#: Window size the check runs in.
WINDOW = (800, 600)
#: Seed chosen so a failure can be reproduced with ``python src/main.py --seed``.
SEED = 20260611
#: Creatures hidden on the island under test.
COUNT = 6

problems = []


def _expect(condition, message) -> bool:
    """
    Record a failure without stopping the run.

    @param condition: Whether the expectation held
    @param message: Human readable description of what was expected
    @returns True when the expectation held
    """
    if not condition:
        problems.append(message)
    return bool(condition)


def _key_of(app, action):
    """
    The pygame key code the player currently uses for *action*.

    @param app: Application to read the binding from
    @param action: Action name such as ``"check"``
    @returns Key code, or None when the action resolves to nothing usable
    """
    name = app.input.binding_for(action)
    try:
        return int(input_module.key_code_for(name))
    except (ValueError, TypeError):
        pass
    try:
        return int(pygame.key.key_code(name))
    except (ValueError, AttributeError, TypeError):
        return None


def _press(app, action) -> bool:
    """
    Post a key press and release for *action* through the pygame queue.

    @param app: Application to read the binding from
    @param action: Action the player pressed
    @returns True when the event reached the queue
    """
    code = _key_of(app, action)
    if code is None:
        return False
    pygame.event.post(pygame.event.Event(
        pygame.KEYDOWN, {"key": code, "mod": 0, "scancode": 0, "unicode": ""}))
    pygame.event.post(pygame.event.Event(
        pygame.KEYUP, {"key": code, "mod": 0, "scancode": 0}))
    return True


def _run(app, frames: int = 1) -> bool:
    """
    Step the application *frames* times.

    @param app: Application to drive
    @param frames: How many frames to run
    @returns False when the application asked to stop along the way
    """
    for _ in range(max(1, int(frames))):
        if not app.step(17):
            return False
    return True


def _boot():
    """
    Build the application the check drives, on a throw-away settings file.

    @returns The ready :class:`app_core.GameApp`, already inside a live round
    """
    scratch = tempfile.mkdtemp(prefix="lasso_weather_check_")
    config.SETTINGS_FILE = os.path.join(scratch, "settings.json")
    store = settings_module.load_settings()
    store.set("resolution_label", "%dx%d" % WINDOW)
    store.set("fullscreen", False)
    store.set("creature_count", COUNT)
    store.set("muted", True)
    store.set("seed", None)
    store.stage()
    app = app_core.GameApp(settings_obj=store, seed=SEED, screen_size=WINDOW,
                           fullscreen=False, audio=False)
    app.start_game(seed=SEED, island=1)
    _run(app, 2)
    _expect(app.state.current_state == game_state.GameStateEnum.PLAYING,
            "the round did not start (state %s)" % app.state.current_state)
    return app


def _check_wired(app) -> None:
    """
    The round must hand the hero a rope and put a sky over the island.

    @param app: Application in a live round
    """
    _expect(app.lasso is not None, "the hero has no rope")
    _expect(app.weather is not None, "the island has no sky")
    if app.weather is None or app.lasso is None:
        return
    _expect(app.lasso.ready and app.lasso.state == lasso_module.IDLE,
            "a fresh round should start with the rope coiled, not %r"
            % app.lasso.state)
    _expect(app.weather.condition in config.WEATHER_KINDS,
            "the sky opened on an unknown condition %r" % app.weather.condition)
    summary = app.controls_summary()
    key = input_module.display_key_name(app.input.binding_for('check'))
    _expect(key.lower() in summary.lower(),
            "the controls line %r never mentions the %s key" % (summary, key))
    # The rope is not a key of its own - it rides on the verb key, and the verb
    # key is the one the settings promise.  A "lasso" action creeping back into
    # the bindable set would mean the rope had been given a key behind the
    # player's back, which is precisely the mistake this used to assert for.
    _expect('lasso' not in config.BINDABLE_ACTIONS,
            "the rope has its own bindable action again; it is meant to share "
            "the look key")
    _expect(app.input.binding_for('check')
            == config.DEFAULT_KEY_BINDINGS['check'],
            "the verb key is %r, not the %r the settings promise"
            % (app.input.binding_for('check'),
               config.DEFAULT_KEY_BINDINGS['check']))
    print("wired               : rope %s, sky %s, thrown with the %s key"
          % (app.lasso.status()['state'], app.weather.condition, key))


def _clear_ground(app, radius: int) -> int:
    """
    Push every creature out of arm's reach so a key press has nothing to look at.

    The verb key looks before it throws, so a rope test has to be standing in
    genuinely empty grass or it is testing the looking instead.

    @param app: Application in a live round
    @param radius: Anything closer than this to the hero is moved off
    @returns How many creatures were sent away
    """
    centre = app.player.rect.center
    moved = 0
    for critter in app.manager.creatures:
        if critter.state == creature_module.GONE:
            continue
        if critter.distance_to(centre) <= radius:
            critter._place((centre[0] + radius * 6, centre[1] + radius * 4))
            moved += 1
    return moved


def _check_throwing(app) -> None:
    """
    Pressing the verb key in empty grass must put the loop in the air and bring
    it back.

    @param app: Application in a live round
    """
    before = app.lasso.throws
    _clear_ground(app, int(app.manager.check_range) + 8)
    if not _press(app, 'check'):
        problems.append("the verb key could not be resolved to a key code")
        return
    _run(app, 2)
    _expect(app.lasso.throws > before,
            "pressing the look key out in the open did not throw the rope")
    _expect(app.lasso.flying, "the rope is not in the air after being thrown")
    _run(app, 90)
    _expect(app.lasso.ready, "the rope never came back home after a throw")
    print("throwing            : %s over empty grass pays the rope out to %dpx"
          % (input_module.display_key_name(app.input.binding_for('check')),
             int(app.lasso.reach)))


def _check_catch_hidden(app) -> None:
    """
    A loop thrown over something hidden must turn it over and score it.

    @param app: Application in a live round
    """
    hero = app.player
    critter = None
    for candidate in app.manager.creatures:
        if candidate.state == creature_module.HIDDEN and not candidate.can_fly:
            critter = candidate
            break
    if critter is None:
        print("catch hidden        : skipped, no grounded hider on this island")
        return
    hero.facing = "right"
    hero.direction = (0.0, 0.0)
    centre = hero.rect.center
    critter._place((centre[0] + 74, centre[1]))
    found_before = app.manager.get_found_creatures()
    score_before = app.manager.get_score()
    if not _press(app, 'check'):
        problems.append("the verb key could not be resolved to a key code")
        return
    caught = False
    for _ in range(40):
        if not _run(app, 1):
            break
        if app.manager.get_found_creatures() > found_before:
            caught = True
            break
    _expect(caught, "a loop thrown straight over a hidden %s never turned it up"
            % critter.creature_type)
    _expect(app.manager.get_score() > score_before,
            "the loop found a creature but the score never moved")
    print("catch hidden        : %s at 74px, score %d -> %d"
          % (critter.creature_type, score_before, app.manager.get_score()))


def _check_look_wins_up_close(app) -> None:
    """
    Standing on top of something, the shared key must look and not throw.

    This is the half of the one-key arrangement that is easy to get wrong.  The
    rope reaches further than the eye, so if the rope answered first there would
    be no way to turn over a creature at your feet without stepping away from it
    first, and every press in thick bush would cast a rope through the thing you
    were trying to find.  Looking has to win close, and lose far.

    @param app: Application in a live round
    """
    hero = app.player
    critter = None
    for candidate in app.manager.creatures:
        if (candidate.state == creature_module.HIDDEN
                and not candidate.found):
            critter = candidate
            break
    if critter is None:
        print("look beats throw    : skipped, nothing left hidden to stand on")
        return
    app.lasso.reset()
    centre = hero.rect.center
    critter._place((centre[0] + 12, centre[1]))
    found_before = app.manager.get_found_creatures()
    thrown_before = app.lasso.throws
    if not _press(app, 'check'):
        problems.append("the verb key could not be resolved to a key code")
        return
    _run(app, 2)
    _expect(app.manager.get_found_creatures() > found_before,
            "the verb key was pressed standing on a hidden %s and did not turn "
            "it over" % critter.creature_type)
    _expect(app.lasso.throws == thrown_before,
            "the rope left the hand while there was something to look at, so "
            "looking and throwing are the wrong way round on the shared key")
    print("look beats throw    : %s at 12px found by hand, rope stayed coiled"
          % critter.creature_type)


def _check_catch_airborne(app) -> None:
    """
    A creature already on the wing must still come down on the end of a rope.

    This is the whole reason the rope exists: a winged creature that heard the
    hero coming is still unfound, and without the rope it stays unfound for good.

    @param app: Application in a live round
    """
    critter = None
    for candidate in app.manager.creatures:
        if (candidate.can_fly and not candidate.found
                and candidate.state != creature_module.GONE):
            critter = candidate
            break
    if critter is None:
        # The checks before this one turn over every creature they can walk up to,
        # and the winged ones are the easiest to find - they are found by looking,
        # long before the rope is thrown.  The rope still has to be able to bring
        # one down, so one is put back on the board rather than give up on the only
        # thing this check exists to prove.
        for candidate in app.manager.creatures:
            if candidate.can_fly and candidate.state != creature_module.GONE:
                candidate.found = False
                critter = candidate
                break
    if critter is None:
        problems.append("this world keeps no winged creature for the rope to catch, "
                        "so the air catch could not be checked")
        return
    app.lasso.reset()
    centre = app.player.rect.center
    critter._place((centre[0] + 70, centre[1]))
    critter.take_off(centre)
    critter.altitude = 26.0
    critter.state = creature_module.AIRBORNE
    found_before = app.manager.get_found_creatures()
    box = pygame.Rect(0, 0, 44, 44)
    box.center = critter.ground_rect.center
    event = app.manager.lasso_catch(box)
    _expect(bool(event), "the loop went over a flying %s and was told there "
                        "was nothing there" % critter.creature_type)
    if event:
        _expect(event.get("type") == "caught",
                "taking a flyer off the rope gave %r, expected caught"
                % event.get("type"))
        _expect(event.get("airborne"),
                "an air catch was not flagged as one, so the message shown to "
                "the player would read as a catch made on the ground")
    _expect(app.manager.get_found_creatures() > found_before,
            "a flyer taken out of the air did not count as found")
    print("catch airborne      : %s taken out of the air for %s points"
          % (critter.creature_type, (event or {}).get("points")))


def _check_reach_beats_flush() -> None:
    """The rope must out-reach the radius that startles a flyer off the ground."""
    _expect(config.FLUSH_RADIUS < config.LASSO_RANGE,
            "a flushed flyer (%dpx) outruns the rope (%dpx), so winged "
            "creatures can become uncatchable"
            % (config.FLUSH_RADIUS, config.LASSO_RANGE))
    rope = lasso_module.Lasso()
    _expect(abs(rope.reach - config.LASSO_RANGE) < 0.5,
            "the rope reaches %dpx, the settings asked for %d"
            % (rope.reach, config.LASSO_RANGE))
    print("reach vs flush      : rope %dpx, flush %dpx"
          % (config.LASSO_RANGE, config.FLUSH_RADIUS))


def _check_flight_is_drawn(app) -> None:
    """
    Paint a creature that is actually airborne, for as long as it is aloft.

    A flyer is drawn somewhere the ground creature never is: above its own box,
    with a shadow left down on the grass.  That offset and that shadow are both
    new code, and a crash in either would only ever show up on a frame where
    something happened to be in the air, which is why this is walked through
    here rather than left to the ordinary drawing pass.

    @param app: Application in a live round
    """
    critter = None
    for candidate in app.manager.creatures:
        if candidate.can_fly and candidate.state != creature_module.GONE:
            critter = candidate
            break
    if critter is None:
        print("flight drawing      : skipped, no winged creature left to fly")
        return
    # Coiled before anything else: a rope still flying out from an earlier
    # check would snag this creature mid-air on one of the frames below and
    # quietly mark it found, which is a mistake in this script, not in the game.
    app.lasso.reset()
    centre = app.player.rect.center
    critter._place((centre[0] + 40, centre[1]))
    critter.take_off(centre)
    critter.state = creature_module.AIRBORNE
    critter.altitude = 30.0
    app.camera.center_on(app.player.rect)
    lifted = 0
    for _ in range(60):
        critter.state = creature_module.AIRBORNE
        critter.altitude = max(critter.altitude, 18.0)
        if not _run(app, 1):
            problems.append("the round stopped while a creature was in the air")
            return
        lifted = max(lifted, int(round(critter.altitude)))
    _expect(critter.ground_rect.top > critter.rect.top or lifted == 0,
            "the ground box of a flyer is no lower than its drawn box, so the "
            "rope and the shadow are aiming at the wrong place")
    _expect(isinstance(critter.ground_point, tuple),
            "the point a flyer's shadow is dropped onto is no longer a plain "
            "point; reading it as a method is what crashed the drawing pass")
    print("flight drawing      : %s painted at up to %dpx of lift for 60 frames"
          % (critter.creature_type, lifted))


def _check_weather_on_the_island(app) -> None:
    """
    Rain and snow must fall on the real island and land on its real surfaces.

    @param app: Application in a live round
    """
    sky = app.weather
    forest = app.forest
    world = pygame.Rect(0, 0, forest.width, forest.height)
    sky.set_condition('rain', hold_seconds=600.0)
    for _ in range(240):
        sky.update(1.0, world, forest)
    _expect(sky.impacts > 0, "rain fell over the whole island and never once "
                            "landed on anything")
    _expect(len(sky._caps) > 0,
            "nothing on the island caught any weather at all")
    screen = pygame.Surface(WINDOW)
    sky.draw_ground_cover(screen, None)
    sky.draw_precipitation(screen, None)
    for obj in forest.objects[:20]:
        sky.draw_cap(screen, None, obj)
    sky.draw_veil(screen)
    print("rain on the island  : %d impacts, %d surfaces, %d splash(es) live"
          % (sky.impacts, len(sky._caps), len(sky._splashes)))

    sky.set_condition('snow', hold_seconds=600.0)
    for _ in range(int(20 * config.FPS)):
        sky.update(1.0, world, forest)
    peak = sky.ground_depth
    _expect(peak > 0.05, "twenty seconds of snow laid nothing down")
    sky.set_condition('clear', hold_seconds=600.0)
    for _ in range(int(8 * config.FPS)):
        sky.update(1.0, world, forest)
    _expect(abs(sky.ground_depth - peak) < 0.01,
            "the snow began to give way before it had been allowed to lie there")
    for _ in range(int(40 * config.FPS)):
        sky.update(1.0, world, forest)
    _expect(sky.ground_depth < peak,
            "the snow never gave way: still sitting at %.3f" % sky.ground_depth)
    print("snow on the island  : peak %.2f, after the thaw %.2f"
          % (peak, sky.ground_depth))


def _check_the_day_turns(app) -> None:
    """
    The island must actually get dark, and the dark must darken the picture.

    @param app: Application in a live round
    """
    sky = app.weather
    samples = {}
    for label, hour in (("midnight", 0.0), ("dawn", 0.27), ("midday", 0.50),
                        ("dusk", 0.72)):
        sky.clock = hour * sky.day_length
        samples[label] = sky.darkness
    _expect(samples["midnight"] > samples["midday"],
            "the island is no darker at midnight (%.3f) than at midday (%.3f)"
            % (samples["midnight"], samples["midday"]))
    _expect(samples["midday"] < 0.05,
            "midday is already dim (%.3f), so nothing would ever look bright"
            % samples["midday"])
    screen = pygame.Surface(WINDOW)
    readings = {}
    for label, hour in (("night", 0.0), ("noon", 0.50)):
        sky.clock = hour * sky.day_length
        screen.fill((255, 255, 255))
        sky.draw_veil(screen)
        readings[label] = pygame.transform.scale(screen, (16, 16)).get_at((8, 8))
    _expect(sum(readings["night"][:3]) < sum(readings["noon"][:3]),
            "the veil left a white screen equally bright at midnight (%s) and "
            "at midday (%s)" % (readings["night"], readings["noon"]))
    print("the day turns       : darkness %s"
          % ", ".join("%s %.2f" % pair for pair in samples.items()))


def _check_a_whole_frame(app) -> None:
    """
    Paint real frames with rain falling and snow lying, and survive it.

    @param app: Application in a live round
    """
    for kind in ("clear", "rain", "snow"):
        app.weather.set_condition(kind, hold_seconds=600.0)
        if not _run(app, 150):
            problems.append("the round stopped while it was %sing" % kind)
            return
    _expect(app.state.current_state == game_state.GameStateEnum.PLAYING,
            "the round did not survive the weather")
    print("whole frames        : 450 frames painted through clear, rain and snow")


def main() -> int:
    """
    Run every expectation and report.

    @returns Process exit code
    """
    pygame.init()
    pygame.display.set_mode(WINDOW)
    app = _boot()
    _check_wired(app)
    _check_throwing(app)
    _check_catch_hidden(app)
    _check_look_wins_up_close(app)
    # Before the air catch, because a caught creature is retired and there is
    # then nothing left in the air to paint.
    _check_flight_is_drawn(app)
    _check_catch_airborne(app)
    _check_reach_beats_flush()
    _check_weather_on_the_island(app)
    _check_the_day_turns(app)
    _check_a_whole_frame(app)
    pygame.quit()
    print()
    print("lasso and weather check: %d problem(s)" % len(problems))
    for problem in problems:
        print("  - %s" % problem)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())